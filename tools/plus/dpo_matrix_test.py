"""DPOS350P Auto acquisition and FIFO regression. --matrix tests every horizontal pixel."""
import argparse
import struct

from plus.armtest import SYS
from plus.dpo_test import CH
from plus.dpo_window_test import RegisterBus
from plus.extend import EXT, loadpart
from plus.pack import PLUS_SHA, sha
from plus.paths import OUT

# These are independent reference values for the 31 factory timebases.
PS_DIV = [5000] + [m * 10**e for e in range(4, 14) for m in (1, 2, 5)]
SEGMENTS = {
    1: (24, 24, 24, 24, 24, 16, 8, 8, 8, 4, 4, 4, 4, 4, 4, 3, 2),
    2: (24, 24, 24, 24, 24, 24, 16, 8, 6, 4, 4, 4, 4, 4, 4, 3, 2),
}
LAYOUTS = ((1, 0, 12), (2, 1, 17), (3, 0, 18), (3, 1, 20))  # mask, source, short test row
GUARD = b"\x5a\xa5" * 201000


def trunc(x, y):
    return x // y if x >= 0 else -((-x) // y)


class AcrossInputs(RegisterBus):
    def __init__(self, image, mask, source):
        super().__init__(image)
        self.mask = mask
        self.channels = mask.bit_count()
        self.lanes = 8 // self.channels
        self.cancel = False
        self.trigger = 0
        self.w(SYS + 0x3E, "B", mask & 1)
        self.w(SYS + 0x102, "B", mask >> 1)
        self.w(SYS + 0x27C, "B", source)

    def configure(self, tb, pan, requested, *, yt=False):
        self.deadlines.clear()
        self.w(SYS + 0x2A9, "B", 43 if yt else 33)
        self.call(0x3BE50, tb)
        self.div = PS_DIV[tb - 12]
        self.w(SYS + 0x570, "q", pan * self.div)
        self.call(0x3E708)
        assert self.r(SYS + 0x590, "Q") == self.div
        assert self.r(SYS + 0x570, "q") == pan * self.div
        self.blocks = SEGMENTS[self.channels][tb - 12] if tb <= 28 else 1
        assert self.r(SYS + 0x550, "H") == self.blocks
        assert self.r(requested, "I") == (self.blocks if self.blocks > 1 else 0)
        assert self.r(SYS + 0x1B0, "B") == self.channels
        assert self.r(SYS + 0x1B1, "B") == self.lanes
        self.step = self.r(SYS + 0x558, "I")
        self.scale = self.r(SYS + 0x560, "I")
        self.zoom = self.r(SYS + 0x564, "I")
        self.n = (950 * self.step // self.lanes + 1) * self.lanes
        self.bank = self.n // self.lanes + 200
        assert self.r(SYS + 0x2B0, "I") == self.n <= 51000
        assert self.r(SYS + 0x2BC, "I") == self.bank < 6140
        assert self.r(SYS + 0x2B4, "I") == self.bank * self.lanes
        assert self.r(SYS + 0x2C0, "I") == self.n * self.blocks <= 201000
        adc = min(950_000_000_000, 4750 * 10**15 // self.div) // self.channels
        if tb == 18 and self.channels == 2:
            adc = 380_000_000_000  # 500 ns/div, two inputs
        assert self.r(SYS + 0x538, "Q") == adc
        self.rate = adc // self.lanes  # mHz per bank before display interpolation
        assert self.r(SYS + 0x528, "Q") == self.rate
        self.ring = self.r(SYS + 0x520, "I")
        self.lag = self.r(SYS + 0x6F2, "H")
        self.ordinary = self.r(SYS + 0x30, "Q")
        assert self.deadlines == [self.ordinary] and self.regs[14] + 2 == self.ordinary
        roll = not yt and tb >= 33
        assert self.r(SYS + 0x28, "B") == roll
        if roll:
            assert self.regs[27] == self.regs[28] == 0 and self.ordinary == self.ring
        else:
            assert self.ordinary >= 2 * self.bank
            self.check_pan(pan)

    def check_pan(self, pan):
        self.delta = trunc(pan, self.zoom) * self.scale * self.step
        self.pre = self.bank // 2 + trunc(self.delta, self.lanes)
        self.post = self.bank - self.pre
        assert self.regs[27] == self.pre > 0 and self.regs[28] == self.post > 0

    def check_address(self, end):
        assert self.r(SYS + 0x290, "I") == (end - self.post) % self.ring
        assert self.r(SYS + 0x63C, "I") == (end - self.bank - 1) % self.ring + 1
        assert self.regs[32] == (end - self.bank - self.lag) % self.ring
        assert self.r(SYS + 0x2A0, "I") == self.bank * self.lanes // 2 + self.delta

    def sample(self, *_):
        super().sample()
        self.check_address(self.starts[-1])
        # A marker inside the plateau and a different last sample detect a
        # shift, truncation or replacement, including a one-channel capture.
        pair = []
        for k, raw in enumerate(self.source[-1]):
            data = bytearray(raw)
            struct.pack_into("<H", data, 2 * (23 + k + len(self.source)), 13000 + k)
            struct.pack_into("<H", data, len(data) - 2, 12000 + k)
            self.m.mem_write(self.r(SYS + 0x7B4 + 4 * k, "I"), bytes(data))
            pair.append(bytes(data))
        self.source[-1] = tuple(pair)

    def no_trigger(self):
        for base in CH:
            self.m.mem_write(base, GUARD)
        a = 0x42C62AF4 + 51000 - self.n
        self.w(SYS + 0x7B4, "III", a, a + 102000, self.n)
        self.w(SYS + 0x644, "H", 0)
        self.w(SYS + 0x86E, "HHBB", 1, 1, 0, 0)
        self.call(0x413C8)
        assert self.r(SYS + 0x7B4, "I") == a and self.r(SYS + 0x7B8, "I") == a + 102000
        assert self.r(SYS + 0x550, "H") == self.blocks == len(self.source) == len(self.pairs)
        assert self.r(SYS + 0x2C0, "I") == self.n * self.blocks
        for k, base in enumerate(CH):
            used = 0
            if self.mask & (1 << k):
                assert [v[k] for v in self.pairs] == [v[k] for v in self.source]
                used = 2 * self.n * self.blocks
            assert self.m.mem_read(base + used, len(GUARD) - used) == GUARD[used:]
        assert self.regs[14] + 2 == self.r(SYS + 0x30, "Q") == self.ordinary
        assert self.loads == [(i, n, n) for i, n in enumerate(self.starts, 1)]
        if self.blocks == 1:
            assert self.starts == self.deadlines == [self.ordinary]
            assert not any(self.report()[1:])
            return
        ticks = self.rate // 40000 + self.bank
        assert self.starts == [self.ordinary] * (self.blocks - 1) + [ticks]
        assert self.deadlines == [self.ordinary, ticks, self.ordinary]
        us = (ticks * 10**9 + self.rate // 2) // self.rate
        assert self.report()[3:] == (self.blocks, self.blocks, 0, self.blocks, us)

    def receive_byte(self, *_):
        if self.reg == 20:
            self.bytes.append(0)
            return self.end >> 8 if len(self.bytes) == 1 else self.end & 255
        return super().receive_byte()

    def positions(self):
        # Isolate FIFO arithmetic from the controller checks above. Use Y-T
        # even on slow rows normally assigned to Roll. Load the known deadline
        # and run actual ARM pre/post, trigger read and positioning routines.
        ticks = self.rate // 40000 + self.bank if self.blocks > 1 else self.ordinary
        self.w(SYS + 0x30, "I", ticks)
        self.call(0x3F948, ticks)
        self.starts = [ticks]
        triggered = 0
        for x in range(-475, 476):
            self.w(SYS + 0x570, "q", x * self.div)
            self.call(0x3FAE8)
            self.check_pan(x)
            self.trigger = 0
            self.call(0x3FAE4)
            self.call(0x3FB90)
            self.check_address(ticks)
            if x in (-475, -474, -237, -95, -1, 0, 1, 95, 237, 474, 475):
                self.trigger = 1
                for self.end in (0, 1, self.post - 1, self.post, self.post + 1,
                                 self.bank - 1, self.bank, self.bank + 1, self.ring - 1):
                    self.call(0x3FAE4)
                    self.call(0x3FB90)
                    self.check_address(self.end)
                    triggered += 1
        assert self.loads == [(1, ticks, ticks)] * 951
        return len(self.loads), triggered


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--matrix", action="store_true", help="Run the full CPU matrix (several minutes)")
    args = parser.parse_args()
    image = OUT.read_bytes()
    assert sha(image) == PLUS_SHA
    _, symbols = loadpart("panel", EXT)
    requested = symbols["requestedDpo"]
    frames = banks = words = forced = triggered = configs = 0
    for mask, source, quick_row in LAYOUTS:
        for tb in range(12, 43):
            for dx in ((0, -475, 475) if args.matrix else (0,)):
                device = AcrossInputs(image, mask, source)
                device.configure(tb, dx, requested)
                configs += 1
                if tb < 33 and (args.matrix or tb == quick_row):
                    device.no_trigger()
                    frames += 1
                    banks += device.blocks
                    words += device.blocks * device.n * device.channels
            if args.matrix:
                device = AcrossInputs(image, mask, source)
                device.configure(tb, 0, requested, yt=True)
                a, b = device.positions()
                forced += a
                triggered += b
        print(f"Mask {mask}, trigger CH{source + 1}: 31 timebases OK", flush=True)
    print(f"{configs} configurations, {frames} timeout frames, {banks} segments, {words} Q6 words OK")
    if args.matrix:
        print(f"FIFO addresses: {forced} forced and {triggered} hardware-selected positions OK")


if __name__ == "__main__":
    main()
