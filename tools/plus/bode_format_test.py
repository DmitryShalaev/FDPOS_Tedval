"""Verify the ARM numeric entry points and the values passed to the stock glyphs."""
import math
import struct
from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_D0, UC_ARM_REG_R0, UC_ARM_REG_SP

from plus.armtest import BASE
from plus.pack import START
from plus.paths import OUT, ORIG
from plus.screen import FB, screen


def branches():
    # The replaced routines have one public ARM entry each. A branch into
    # their former bodies, or a reference to an embedded literal, is unsafe.
    src = ORIG.read_bytes()[START:]
    for i in range(0x19AF4, 0x957E0, 4):
        word, = struct.unpack_from("<I", src, i)
        for start, end in [(0x38C00, 0x38DAC), (0x38E40, 0x39238), (0x39C08, 0x39EAC)]:
            if start <= i < end:
                continue
            if (word >> 25) & 7 == 5:
                dest = i + 8 + (((word & 0xFFFFFF) ^ 0x800000) - 0x800000) * 4
                assert not start < dest < end, (hex(i), hex(dest))
                if start == dest == 0x39C08:
                    # Calibration and measurement are both redirected.
                    assert i in (0x39FB4, 0x3A51C)
            if (word & 0x0F7F0000) == 0x051F0000:
                target = i + 8 + (word & 4095) * (1 if word & (1 << 23) else -1)
                assert not start <= target < end, (hex(i), hex(target))
            assert not BASE + start + 2 <= word < BASE + end
    print("Bode stock public entry points, no branches into replaced routine bodies OK")


def numbers():
    m = screen(OUT.read_bytes())
    m.run(0x2CCCC, 0x42E658D8)
    m.run(0x2DC40, 1)
    m.run(0x2EA38, 0xFFFFFF)
    nums, text = [], []

    def watch(cpu, pc, _size, _user):
        x, y, lo, hi = [cpu.reg_read(UC_ARM_REG_R0 + j) for j in range(4)]
        if pc == BASE + 0x2CE7C:
            text.append((x, y, bytes(cpu.mem_read(lo, 16)).split(b"\0")[0].decode()))
        else:
            n, = struct.unpack("<q", struct.pack("<II", lo, hi))
            nums.append((pc == BASE + 0x2D6D4, n, m.r(cpu.reg_read(UC_ARM_REG_SP), "I")))

    for entry in [0x2D6D4, 0x2D6F8, 0x2CE7C]:
        m.m.hook_add(UC_HOOK_CODE, watch, begin=BASE + entry, end=BASE + entry)

    def call(pc, v, arg):
        nums.clear()
        text.clear()
        m.m.reg_write(UC_ARM_REG_D0, struct.unpack("<Q", struct.pack("<d", v))[0])
        m.m.reg_write(UC_ARM_REG_R0 + 1, 200)
        m.m.reg_write(UC_ARM_REG_R0 + 2, arg)
        m.run(pc, 100)
        return m.m.reg_read(UC_ARM_REG_R0)

    for mag, expected, decimals in [
        (0, 0, 2), (.004999, 0, 2), (.005, 1, 2), (.0092, 1, 2), (.125, 13, 2),
        (3.199999999, 320, 2), (6.399999999, 640, 2), (9.9949, 999, 2),
        (9.995, 100, 1), (10.08, 101, 1), (26 + 2/3, 267, 1), (99.95, 100, 0),
        (123.5, 124, 0), (999, 999, 0)
    ]:
        for sign in (-1, 1):
            for signed in (0, 1):
                call(0x38C00, sign * mag, signed)
                assert nums == [(bool(signed), sign * expected, decimals)], (mag, sign, signed, nums)

    for bad in [math.inf, -math.inf, math.nan, -32768]:
        call(0x38C00, bad, 1)
        assert not nums and text == [(100, 200, "--")], (bad, nums, text)
    for hz, expected, decimals, unit in [
        (0, 0, 0, "Hz"), (10.5, 11, 0, "Hz"), (62.75, 63, 0, "Hz"),
        (999.49, 999, 0, "Hz"), (999.5, 100, 2, "KHz"), (1005, 101, 2, "KHz"),
        (1051, 105, 2, "KHz"), (8676.1, 868, 2, "KHz"), (9995, 100, 1, "KHz"),
        (10555, 106, 1, "KHz"), (99950, 100, 0, "KHz"), (999500, 100, 2, "MHz"),
        (1234567.89, 123, 2, "MHz"), (29108612, 291, 1, "MHz"), (50e6, 500, 1, "MHz")
    ]:
        start = FB + (190 * 1022 + 96) * 2
        m.m.mem_write(start, bytes(1022 * 40 * 2))
        before = m.m.mem_read(start, 1022 * 40 * 2)
        width = call(0x38E40, hz, 1)
        assert before == m.m.mem_read(start, len(before)) and not nums and not text
        assert call(0x38E40, hz, 0) == 0
        assert nums == [(False, expected, decimals)], (hz, nums)
        assert text[-1][2] == unit and text[-1][1] == 200 and 0 < width < 100
        # Measure actual ink, excluding the stock 2 px trailing advance.
        ink = [i % 1022 - 4 for i, pixel in enumerate(
            struct.unpack("<40880H", m.m.mem_read(start, len(before)))) if pixel]
        assert min(ink) == 0 and max(ink) + 1 == width, (hz, text, width, max(ink))
    print("Bode 56 signed and unsigned numbers, four invalids, 15 frequencies, width-only pixels OK")


if __name__ == "__main__":
    branches()
    numbers()
