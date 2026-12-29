"""Cross-check ACQ against the ADC clock per active input on RUN and STOP."""
from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_SP

from plus.armtest import BASE, GEN, SP, SYS
from plus.dpo_matrix_test import AcrossInputs, PS_DIV
from plus.lab import VRAM, args
from plus.paths import OUT


def check(image, mask):
    b = AcrossInputs(image, mask, int(mask == 2))
    b.w(0x40095498, "I", VRAM)
    b.w(GEN + 4, "I", GEN + 2)
    b.w(SYS + 0x7AC, "B", 3)
    for p in (0x4579C, 0x2CCD8, 0x19AF4, 0x3CF88):
        b.run(p)

    points = {}
    def draw(cpu, pc, *_):
        x, y, a, hi = args(cpu)
        assert y == 581
        if pc == BASE + 0x1B910:
            points["unit"] = x, bytes(cpu.mem_read(a, 8)).split(b"\0")[0]
        else:
            assert not hi
            points["rate" if pc == BASE + 0x1B8E0 else "bits"] = (
                x, a, b.r(cpu.reg_read(UC_ARM_REG_SP), "I")
            )

    for pc in (0x1B8E0, 0x1B910, 0x1B97C):
        b.m.hook_add(UC_HOOK_CODE, draw, begin=BASE + pc, end=BASE + pc)
    scales = {b"S/s": 1000, b"kS/s": 10**6, b"MS/s": 10**9, b"GS/s": 10**12}
    space = 130
    for tb, div in enumerate(PS_DIV, 12):
        # Expected values use sweep duration, acquisition depth and lane count.
        expected = min(950 * 10**9, 4750 * 10**15 // div) // mask.bit_count()
        if tb == 18 and mask == 3:
            expected = 380 * 10**9
        for stop in (0, 1):
            b.w(SYS + 0x3C, "B", stop)
            b.w(SYS + 0x660, "B", 8 * stop)
            b.call(0x3BE50, tb if not stop else (18 if tb != 18 else 24))
            b.call(0x3E708)
            if not stop:
                b.call(0x3BEA8)
            assert b.r(SYS + 0x538, "Q") == expected
            assert b.r(SYS + 0x530, "Q") == b.r(SYS + 0x5A8, "Q")
            points.clear()
            b.call(0x1AD50)
            left, value, digits = points["rate"]
            ux, unit = points["unit"]
            bx, bits, fraction = points["bits"]
            assert value * scales[unit] == expected * 10**digits, (mask, tb, stop, points, expected)
            assert bits == 8 + stop * 8 and not fraction
            assert 402 <= left < ux < bx < 532
            # The next footer tile reuses the ACQ string's stack slot.
            b.m.mem_write(SP + 4096, unit + b"\0")
            width = b.call(0x2D164, SP + 4096)
            assert 10 < width < 50
            space = min(space, bx - ux - width)
    assert space >= 2, space
    return space


def main():
    image = OUT.read_bytes()
    gap = min(check(image, mask) for mask in (1, 2, 3))
    print("ACQ: exact rate in 186 ARM footers (CH1/CH2/both, 31 scales, RUN/STOP), gap", gap, "px")


if __name__ == "__main__":
    main()
