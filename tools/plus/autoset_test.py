"""ARM test for the stock AUTO button, no ADC or instrument required.

By default only measured integer extrema are modelled. The range table, two-pass
search, final zero clamp, trigger selection and settings restore are ARM.
Add --matrix for 7400 differential cases with independent offsets.
Add --wave to feed synthetic Q6 samples through the measurement path.
"""

import random
import sys

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_SP

from plus.armtest import BASE, RET, SP, SYS
from plus.meter_precision_test import Precision
from plus.paths import ORIG, OUT
from plus.upstream import START, SLOTS
from plus.upstream_test import Bench

AUTO = 0x52310
PULSE = (0, 3.25)
AC = (-0.5, 0.5)
UI = (0x4C9D8, 0x4CE1C)


class Vertical(Bench):
    def __init__(self, image, *, fast=False):
        super().__init__(image)
        for pc in (0x3E738, 0x3A680, 0x4A550, 0x3EB40):
            self.call(pc)
        for pc in (0x3D74C, 0x34134, 0x3E708, 0x6382C, 0x63BC0):
            self.fake(pc, lambda *_: 0)
        self.fake(0x3D764, self.record)
        self.fake(0x419CC, self.record)
        for pc in UI:
            self.m.hook_add(UC_HOOK_CODE, self.skip, begin=BASE + pc, end=BASE + pc)
        if fast:
            # The optional large matrix copies only the SYS record.
            saved = 0x409223F0

            def copy(src, dst):
                def copied(*_):
                    self.m.mem_write(dst, bytes(self.m.mem_read(src, 0x1800)))
                return copied

            self.fake(0x3F0C0, copy(SYS, saved))
            self.fake(0x3F0E0, copy(saved, SYS))
        self.settings = bytes(self.m.mem_read(SYS, 0x1800))
        assert self.r(SYS + 10, "H") == 503 and self.r(SYS + 32, "H") == 63

    @staticmethod
    def skip(cpu, address, *_):
        # The real intermediate framebuffer is checked by auto_footer_test.
        cpu.reg_write(UC_ARM_REG_PC, address + 4)

    def channel(self, k):
        a = SYS + k * 196
        index = self.r(a + 0x41, "B")
        probe = 10 ** self.r(a + 0x40, "B")
        zero = self.r(SYS + 0x60 + 192 * k, "I")
        div = self.r(SYS + 0xEF0 + 8 * index, "Q") / 1e6 * probe
        return index, div, zero

    def record(self, *_):
        for k, signal in enumerate(self.signals):
            if signal is None:
                continue
            _, div, zero = self.channel(k)
            lo, hi = [max(0, min(501, round(zero + v * 63 / div))) for v in signal]
            self.w(SYS + 0xB28 + 28 * k, "5I", hi, lo, hi - lo, (hi + lo) // 2, 10)

    def auto(self, signals, probes=(1, 1), manual=(7, 7)):
        self.m.mem_write(SYS, self.settings)
        self.signals = signals
        self.w(SYS + 0x1B0, "B", sum(s is not None for s in signals))
        self.w(SYS + 0x27C, "B", int(signals[0] is None))
        for k, signal in enumerate(signals):
            self.w(SYS + 0x3E + 196 * k, "4B", int(signal is not None), 0, probes[k], manual[k])
            self.w(SYS + 0x60 + 192 * k, "I", 251)
        self.call(AUTO)
        assert tuple(self.r(SYS + 0x40 + 196 * k, "B") for k in (0, 1)) == probes
        return tuple(self.channel(k) for k in (0, 1))


def screen(channel, limits):
    _, div, zero = channel
    y = 551 - zero
    lo, hi = limits
    return y, round(y - hi * 63 / div), round(y - lo * 63 / div)


def exercise(old, new):
    # The source has a flat 3.25 V high level in the slow capture. On the
    # faster timebase a 3.61 V transient can cross the top of the ADC range.
    limits = (-0.022, 3.61)
    original = old.auto((PULSE, PULSE))
    assert [s[1] for s in original] == [0.5, 0.5]
    assert screen(original[0], limits)[1] < 53
    dual = new.auto((PULSE, PULSE))
    assert [s[1] for s in dual] == [1, 1]
    assert [screen(s, limits) for s in dual] == [(382, 155, 383), (422, 195, 423)]
    assert new.r(SYS + 0x27E, "H") == 271

    for k in (0, 1):
        for polarity in (1, -1):
            pulse = PULSE if polarity == 1 else (-3.25, 0)
            peak = limits if polarity == 1 else (-limits[1], -limits[0])
            pair = [None, None]
            pair[k] = pulse
            result = new.auto(pair, manual=(9, 9))
            assert result[1-k] == (9, 0.2, 251)
            assert result[k][1] == 1
            _, top, bottom = screen(result[k], peak)
            assert 53 < top < bottom < 518
            assert new.r(SYS + 0x27E, "H") == 251
            pair[1-k] = AC
            before, after = old.auto(pair), new.auto(pair)
            assert before[1-k] == after[1-k]
            assert after[k][1] == 1
            _, top, bottom = screen(after[k], peak)
            assert 53 < top < bottom < 518

    for x in (0.325, 3.25, 32.5):
        pair = ((0, x), (0, x))
        for sign in (1, -1):
            if sign < 0:
                pair = ((-x, 0), (-x, 0))
            probe = {0.325: 0, 3.25: 1, 32.5: 2}[x]
            result = new.auto(pair, probes=(probe, probe))
            assert [s[0] for s in result] == [7, 7]
            top, bottom = [screen(s, pair[k])[1:] for k, s in enumerate(result)]
            assert 53 < top[0] < bottom[0] < top[1] < bottom[1] < 518

    assert new.auto(((0, 2.8), (0, 2.9)))[0][1] == 0.5
    assert new.auto(((0, 2.8), (0, 2.9)))[1][1] == 1
    for signals in ((AC, AC), ((-1.625, 1.625), AC), ((2.75, 3.25), (0, 0)),
                    ((0, 0), None), (None, (-2, -2)), ((-0.8, 1.2), (-0.2, 0.2))):
        assert old.auto(signals) == new.auto(signals)
    print("AUTO: two polarities, 1x/10x/100x, single and dual, transient headroom and DC OK")


def matrix(old, new):
    rng = random.Random(67)
    for i in range(1, 1401):
        pair = [(-i / 200, i / 200)] * 2
        assert old.auto(pair) == new.auto(pair), pair
    for i in range(6000):
        pair = []
        for _ in range(2):
            v = 10 ** rng.uniform(-2.1, 1.35)
            dc = rng.uniform(-0.234, 0.234) * v
            pair.append((dc - v / 2, dc + v / 2))
        if i % 3 == 0:
            pair[(i // 3) % 2] = None
        assert old.auto(pair) == new.auto(pair), pair
    print("AUTO: 7400 cases, original V/div and zero positions for centred and offset sines OK")


class Capture(Precision):
    """Inject 3.26 V, 1 kHz Q6 waveforms with 50% and 25% duty via the FPGA fixture."""

    def __init__(self, image, enabled):
        super().__init__(image, tb=27, gains=(9, 9), prior=(0, 0))
        self.frequency = (1000, 1000)
        self.w(SYS + 0x1B0, "B", sum(enabled))
        self.w(SYS + 0x3E, "B", enabled[0])
        self.w(SYS + 0x102, "B", enabled[1])
        self.w(SYS + 0x27C, "B", int(not enabled[0]))
        for pc in (0x3D74C, 0x34134, 0x6382C, 0x63BC0, 0x2CC6C, 0x6DEA0,
                   0x6DE90, 0x1DA44, 0x28350):
            self.fake(pc, lambda *_: 0)
        # 0x3D764 paints the grid before tail-calling 0x346C0 via 0x1C348.
        for pc in (*UI, 0x3D764):
            self.m.hook_add(UC_HOOK_CODE, self.skip, begin=BASE + pc, end=BASE + pc)
        self.history = []
        pc = BASE + 0x4C9DC
        self.m.hook_add(UC_HOOK_CODE, self.measure, begin=pc, end=pc)

    @staticmethod
    def skip(cpu, pc, *_):
        cpu.reg_write(UC_ARM_REG_PC, BASE + 0x346C0 if pc == BASE + 0x3D764 else pc + 4)

    def measure(self, *_):
        self.history.append(tuple(self.r(SYS + 0xB28 + 28 * k + 4 * j, "I")
                                  for k in (0, 1) for j in range(4)))

    def action(self):
        self.m.reg_write(UC_ARM_REG_SP, SP)
        self.m.reg_write(UC_ARM_REG_LR, RET)
        self.m.emu_start(BASE + AUTO, RET, timeout=30_000_000)
        assert self.m.reg_read(UC_ARM_REG_PC) == RET
        assert self.m.reg_read(UC_ARM_REG_SP) == SP
        return [(self.r(SYS + 0x41 + k * 196, "B"), 551 - self.r(SYS + 0x60 + k * 192, "I"))
                for k in range(2)]


def wave(reference, image):
    for enabled in ((1, 1), (1, 0), (0, 1)):
        for label, blob in (("stock", reference), ("trial", image)):
            rig = Capture(blob, enabled)
            result = rig.action()
            hz = rig.r(SYS + 0x530, "Q") / 1000
            print(label, enabled, result, rig.records, "records, final sample rate", hz, flush=True)
            assert rig.r(SYS + 0x588, "B") == 27
            assert rig.r(SYS + 0x27C, "B") == int(not enabled[0])
            assert rig.records > len(rig.history) >= 8
            for k, on in enumerate(enabled):
                if not on:
                    assert result[k] == (9, 300), result
                    continue
                pos = 4 * k
                assert rig.history[7][pos:pos+4] == (455, 250, 205, 352)
                if label == "trial":
                    y = (382, 422)[k] if sum(enabled) == 2 else 402
                    assert result[k] == (7, y)
                else:
                    y = (488, 521)[k] if sum(enabled) == 2 else 505
                    assert result[k] == (8, y)


def main():
    image = OUT.read_bytes()
    offset, size = SLOTS[".autoset"]
    area = slice(START + offset, START + offset + size)
    reference = bytearray(image)
    original = ORIG.read_bytes()
    reference[area] = original[area]
    # The original range loop also occupies the new signal check's slot.
    gate = slice(START + 0x4CD4C, START + 0x4CD50)
    reference[gate] = original[gate]
    assert image[area] != reference[area]
    exercise(Vertical(bytes(reference)), Vertical(image))
    if "--wave" in sys.argv:
        wave(bytes(reference), image)
    if "--matrix" in sys.argv:
        matrix(Vertical(bytes(reference), fast=True), Vertical(image, fast=True))


if __name__ == "__main__":
    main()
