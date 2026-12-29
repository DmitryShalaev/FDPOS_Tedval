"""Verify AutoSet's two-input choice on actual ARM, using calibrated Q6 records."""
import random
import struct
import time

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R4, UC_ARM_REG_R6, UC_ARM_REG_SP

from plus.armtest import BASE, SP, SYS, Machine
from plus.autoset_source_test import Source
from plus.meter_trigger_test import TriggerMeter
from plus.paths import OUT, ORIG
from plus.upstream import START

if not __debug__:
    raise SystemExit("Tests require assertions")


def boundary(image):
    """Compare exact 8:1, subthreshold by 1 uV, zero period, and high words."""
    m = Machine(image)
    for selected in (0, 1):
        alt = 1 - selected
        for mine, other, my_period, period, crossings, switch in (
            (100000, 800000, 0, 10**9, 6, True),
            (100000, 799999, 0, 10**9, 6, False),
            (100000, 800000, 0, 10**9, 5, False),
            (100000, 800000, 0, 0, 10, False),
            (100000, 800000, 0, 1 << 32, 10, True),
            (100000, 800000, 1 << 32, 10**9, 10, False),
            (100000, 800000, 500000000, 10**9, 10, False),
            (100000, (1 << 32) + 800000, 0, 10**9, 10, False),
            ((1 << 32) + 100000, 800000, 0, 10**9, 10, False),
        ):
            m.w(SYS + 0x27C, "B", selected)
            for k, amplitude, duration in ((selected, mine, my_period), (alt, other, period)):
                m.w(SYS + 0x910 + 96 * k, "Q", amplitude)
                m.w(SYS + 0x920 + 96 * k, "Q", duration)
            m.w(SYS + 0xB38 + 28 * alt, "I", crossings)
            m.w(SP + 4, "I", SYS + 0xB28 + 28 * selected)
            m.w(SP + 24, "I", 1)
            m.w(SP + 48, "I", 1)
            m.m.reg_write(UC_ARM_REG_R4, SYS)
            m.m.reg_write(UC_ARM_REG_R6, 1)
            m.m.reg_write(UC_ARM_REG_SP, SP)
            m.m.emu_start(BASE + 0x4CD4C, BASE + 0x4CD80, count=64)
            assert m.m.reg_read(UC_ARM_REG_PC) == BASE + 0x4CD80
            expected = alt if switch else selected
            assert m.r(SYS + 0x27C, "B") == expected
            assert m.r(SP + 4, "I") == SYS + 0xB28 + 28 * expected
            assert m.r(SP + 24, "I") == m.r(SP + 48, "I") == 1
    print("AUTO: 18 two-channel threshold, high-word and period boundaries OK")


class Pair(Source):
    def __init__(self, image, selected, signal, sigma):
        self.selected, self.signal, self.sigma = selected, signal, sigma
        super().__init__(image, (1, 1), selected, (1000, 1000), 0)
        self.grab = []
        pc = BASE + 0x4CD28  # after the original slow centred measurement
        self.m.hook_add(UC_HOOK_CODE, self.pick, begin=pc, end=pc)

    def pick(self, *_):
        self.grab.append(tuple(self.r(SYS + off + 96 * self.selected, "Q")
                               for off in (0x910, 0x918, 0x920, 0x938, 0x940)))

    def adc(self, *args):
        TriggerMeter.adc(self, *args)
        n = self.r(SYS + 0x2B0, "I")
        rate = self.r(SYS + 0x530, "Q") / 1000
        rng = random.Random(1601 + self.records)
        values = [[], []]
        for i in range(n):
            phase = ((i - 3) * 2000 / rate) % 2
            v = rng.gauss(0, self.sigma)
            if self.signal == "pickup" and phase % 1 < 2000 / rate:
                v -= .08  # unipolar pickup on each edge, period at 2 kHz
            elif self.signal == "pwm":
                v += .125 if phase < .02 else 0  # 125 mVpp at 1% duty
            elif self.signal == "dc":
                v += .125
            values[self.selected].append(v)
            values[1 - self.selected].append(3.26 if phase < 1 else 0)
        for k, volts in enumerate(values):
            offset = 192 * k
            scale = 63 * 64 * 1e6 / self.r(SYS + 0x50 + offset, "Q")
            zero = self.r(SYS + 0x60 + offset, "i") * 64
            points = [max(0, min(501 * 64, round(zero + v * scale))) for v in volts]
            self.m.mem_write(self.r(SYS + 0x7B4 + 4 * k, "I"), struct.pack(f"<{n}H", *points))


def main():
    start = time.monotonic()
    image = OUT.read_bytes()
    boundary(image)
    old = bytearray(image)
    site = slice(START + 0x4CD4C, START + 0x4CD50)
    old[site] = ORIG.read_bytes()[site]
    original = bytes(old)
    for selected, signal, sigma in ((0, "noise", .008), (1, "noise", .010),
                                    (0, "dc", .008), (1, "pwm", 0), (0, "pickup", .008)):
        before, after = (Pair(blob, selected, signal, sigma) for blob in (original, image))
        a, b = before.run_auto(), after.run_auto()
        assert before.grab == after.grab and len(after.grab) == 1
        vpp, f, period, pos, neg = after.grab[0]
        print("AUTO", selected + 1, signal, sigma, vpp, f, pos, neg,
              "TB", a[4], "->", b[4], "source", a[2] + 1, "->", b[2] + 1, flush=True)
        assert a[:2] == b[:2] and a[2] == selected
        if signal in ("noise", "dc"):
            assert not period and b[2] == 1 - selected and b[4] == 27
        else:
            target = 1000000 if signal == "pwm" else 2000000
            assert period and abs(f - target) < 5000 and min(pos, neg) < 150
            assert a == b and before.trace == after.trace
    print(f"AUTO priority Q6 tests passed in {time.monotonic()-start:.1f} s")


if __name__ == "__main__":
    main()
