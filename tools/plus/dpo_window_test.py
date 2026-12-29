"""Verify Auto timeout, FPGA FIFO addressing and restoration using the actual ARM routines."""
import struct

from unicorn import UC_HOOK_CODE

from plus.armtest import BASE, SYS, TOUCH
from plus.dpo_test import LateEdges
from plus.pack import PLUS_SHA, sha
from plus.paths import OUT


class RegisterBus(LateEdges):
    """Keep 0x413c8, the deadline writer, trigger poll and FIFO positioning in ARM."""

    def fake(self, pc, fn):
        if pc in (0x3F948, 0x3FA10, 0x3FCC0, 0x3FAE4, 0x3FB90, 0x63328, 0x6338C):
            return
        if pc == 0x4927C:
            fn = self.select
        elif pc == 0x49214:
            fn = self.send
        super().fake(pc, fn)

    def __init__(self, image):
        self.regs = {}
        self.starts, self.loads, self.results = [], [], []
        super().__init__(image)
        self.fake(0x491B8, self.receive_byte)
        self.fake(0x1302C, self.touch)
        # 0x637f8 is the actual LDRD of SYS+30 in the no-trigger path.
        for pc, fn in ((0x637F8, self.read_deadline), (0x41544, self.sample)):
            self.m.hook_add(UC_HOOK_CODE, fn, begin=BASE + pc, end=BASE + pc)

    def select(self, reg, *_):
        self.reg, self.bytes = reg, []

    def send(self, value, *_):
        self.bytes.append(value & 255)
        self.regs[self.reg] = int.from_bytes(self.bytes, "big")
        if self.reg == 14 and len(self.bytes) == 4:
            self.deadlines.append(self.regs[14] + 2)
        if self.reg == 15 and value == 1:  # arm the selected bank
            self.starts.append(self.regs[14] + 2)

    def receive_byte(self, *_):
        if self.reg == 10:
            return int(not self.cancel or len(self.starts) != self.blocks)
        if self.reg == 24:
            return int(len(self.starts) == self.trigger)
        if self.reg == 20:
            # A triggered bank has its own end pointer in register 0x14.
            self.bytes.append(0)
            return (0x12, 0x34)[len(self.bytes) - 1]
        raise AssertionError(self.reg)

    def touch(self, *_):
        assert self.cancel and len(self.starts) == self.blocks
        self.w(TOUCH + 21, "B", 1)

    def read_deadline(self, *_):
        self.loads.append((len(self.starts), self.regs[14] + 2, self.r(SYS + 0x30, "Q")))

    def before_filter(self, *args):
        if self.cancel:
            assert not self.r(SYS + 0x38, "B")  # no complete bank table
            return
        super().before_filter(*args)

    def sample(self, *_):
        i = len(self.starts)
        assert self.r(SYS + 0x279, "B") == int(i == self.trigger)
        pre, post = self.regs[27], self.regs[28]
        assert pre + post == self.r(SYS + 0x2BC, "I")  # centred Y-T
        ring, lag = self.r(SYS + 0x520, "I"), self.r(SYS + 0x6F2, "H")
        end = 0x1234 if i == self.trigger else self.starts[-1]
        expected = ((end - post) % ring, (end - post - pre - lag) % ring)
        actual = (self.r(SYS + 0x290, "I"), self.regs[32])
        self.results.append((i, expected, actual))
        # Only the ADC data are synthetic. Distinct DC values must survive
        # all forced banks. A rising edge belongs only to a triggered CH1.
        n = self.r(SYS + 0x2B0, "I")
        pair = []
        for k in (0, 1):
            low = 6020 + i * 251 + k
            high = 25000 if not k and i == self.trigger else low
            raw = struct.pack("<H", low) * (n // 2) + struct.pack("<H", high) * (n - n // 2)
            self.m.mem_write(self.r(SYS + 0x7B4 + 4 * k, "I"), raw)
            pair.append(raw)
        self.source.append(tuple(pair))

    def verify(self, tb, blocks, trigger=0, cancel=False):
        self.trigger, self.blocks, self.cancel = trigger, blocks, cancel
        ordinary = self.arm(tb)
        assert self.r(SYS + 0x550, "H") == blocks
        n = self.r(SYS + 0x2B0, "I")
        a = 0x42C62AF4 + (51000 - n)
        self.w(SYS + 0x7B4, "III", a, a + 102000, n)
        self.w(SYS + 0x644, "H", 0)
        self.w(SYS + 0x86E, "HHBB", 1, 1, 0, 0)
        self.call(0x413C8)
        assert self.starts[:-1] == [ordinary] * (blocks - 1)
        # The last deadline includes the pre- and post-trigger regions.
        rate = self.r(SYS + 0x528, "Q")
        assert self.starts[-1] == rate // 40000 + self.r(SYS + 0x2BC, "I") > ordinary, self.starts
        assert self.deadlines == [ordinary, self.starts[-1], ordinary]
        assert self.r(SYS + 0x30, "Q") == self.regs[14] + 2 == ordinary
        finished = blocks - int(cancel)
        assert len(self.results) == finished
        assert len(self.loads) == finished - int(bool(trigger))
        for i, hw, sw in self.loads:
            assert hw == sw == self.starts[i - 1], (tb, i, hw, sw, self.results[i - 1])
        for i, expected, actual in self.results:
            assert expected == actual, (tb, i, expected, actual)
        if cancel:
            assert self.report()[1:] == (0,) * 7
        else:
            assert self.pairs == ([self.source[trigger - 1]] if trigger else self.source)
            assert self.report()[7] == round(self.starts[-1] * 1e9 / rate)
            assert self.report()[3:7] == (blocks, blocks, int(bool(trigger)), 1 if trigger else blocks)
        print(f"tb={tb}, segments={blocks}, last={self.starts[-1]}, trigger={trigger}, cancel={cancel} OK")


def main():
    image = OUT.read_bytes()
    assert sha(image) == PLUS_SHA
    for tb, count in ((27, 3), (12, 24), (28, 2)):
        RegisterBus(image).verify(tb, count)
        RegisterBus(image).verify(tb, count, count)
        RegisterBus(image).verify(tb, count, cancel=True)


if __name__ == "__main__":
    main()
