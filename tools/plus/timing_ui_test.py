"""Run the native measurement panel with and without the missing-period hook."""

import struct

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_SP

from plus.armtest import BASE, SYS, TOUCH
from plus.pack import PLUS_SHA, SHA, START, sha
from plus.paths import ORIG, OUT
from plus.screen import FB, screen
from plus.upstream_test import Bench

TILE, PANEL = 0x30AF8, 0x30F8C
HOOK = START + 0x30DB4
BODY = 0x338BC
AREA = 1022 * 600 * 2
VOLTS = (510000, -500000, 1500, 350000, 510000, 1010000)
EMPTY = VOLTS + (0,) * 6
VALID = VOLTS + (1000000, 10**9, 500000000, 500000000, 5000, 5000)
DUTY0 = VOLTS + (233, 2**32, 0, 2**32, 0, 10000)
LONG = VOLTS + (1, 10**15, 25 * 10**13, 75 * 10**13, 2500, 7500)
FAST = VOLTS + (100 * 10**9, 10000, 3000, 7000, 3000, 7000)


def setup(image):
    m = screen(image)
    m.w(TOUCH + 0x17, "B", 0)
    m.w(SYS + 0x29, "B", 0)
    m.w(SYS + 0x880, "24h", *range(7, 13), *range(-7, -13, -1), *range(1, 7), *range(-1, -7, -1))
    m.events = []

    def trace(cpu, pc, size, data):
        x, y, lo, hi = [cpu.reg_read(UC_ARM_REG_R0 + j) for j in range(4)]
        if pc == BASE + 0x2CE7C:
            m.events.append(("text", x, y, bytes(cpu.mem_read(lo, 32)).split(b"\0")[0]))
        elif pc == BASE + 0x2D6F8:
            digits = m.r(cpu.reg_read(UC_ARM_REG_SP), "I")
            m.events.append(("number", x, y, lo | hi << 32, digits))
        else:
            m.events.append((pc, x))

    for pc in (0x2CE7C, 0x2D6F8, 0x2EA38, 0x2CCCC, 0x2DC40):
        m.m.hook_add(UC_HOOK_CODE, trace, begin=BASE + pc, end=BASE + pc)
    return m


def panel(m, first, second):
    m.events.clear()
    m.m.mem_write(FB, b"\x04\x21" * (AREA // 2))
    m.w(SYS + 0x9A8, "12q", *first)
    m.w(SYS + 0xA08, "12q", *second)
    m.run(PANEL)
    return bytes(m.m.mem_read(FB, AREA))


def main():
    image = OUT.read_bytes()
    base = ORIG.read_bytes()
    assert sha(image) == PLUS_SHA and sha(base) == SHA
    assert struct.unpack_from("<I", base, HOOK)[0] == 0xE59D0014
    branch = struct.unpack_from("<I", image, HOOK)[0]
    assert branch >> 24 == 0xEA and 0x30DBC + 4 * (branch & 0xFFFFFF) == BODY
    # Compare against this very build, restoring only the replaced instruction.
    previous = image[:HOOK] + base[HOOK:HOOK + 4] + image[HOOK + 4:]
    old, new = setup(previous), setup(image)
    for first, second in ((VALID, FAST), (LONG, DUTY0), (DUTY0, VALID), (FAST, LONG)):
        assert panel(old, first, second) == panel(new, first, second)
        assert old.events == new.events
        assert sum(x[0] == "number" for x in new.events) == 24
        assert any(x[0] == "text" and x[3] == b"%" for x in new.events)
    print("All 24 native CH tiles, numbers, labels, fonts and RGB565 match, including zero duty")

    for first, second in ((EMPTY, VALID), (DUTY0, EMPTY), (EMPTY, EMPTY)):
        a, b = panel(old, first, second), panel(new, first, second)
        numbers = [x for x in old.events if x[0] == "number"]
        expected = [n[1:3] for i, n in enumerate(numbers[:12])
                    if (first, second)[i // 6] == EMPTY]
        dashes = [n[1:3] for n in new.events if n[0] == "text" and n[3] == b"--"]
        assert dashes == expected
        assert sum(x[0] == "number" for x in new.events) + len(dashes) == 24
        # The label and every unaffected pixel must stay where they were.
        for row in range(600):
            start = row * 1022 * 2
            end = start + 1022 * 2
            if a[start:end] == b[start:end]:
                continue
            for col in range(1022):
                k = start + 2 * col
                if a[k:k + 2] != b[k:k + 2]:
                    assert any(x <= col < x + 96 and y <= row < y + 22 for x, y in expected)
        for x, y in expected:
            ink = 0xFFE0 if y == 520 else 0x07FF
            assert any(new.r(FB + 2 * (row * 1022 + col), "H") == ink
                       for row in range(y, y + 22) for col in range(x, x + 24))
    print("Absent period: six native placeholders per missing channel at original numeric origins")

    # The existing Math hooks redirect the pointer and ink for index 2.
    math_data = struct.unpack_from("<I", base, START + 0x1D64C)[0]
    for values in (EMPTY, VALID, DUTY0):
        for m in (old, new):
            m.m.mem_write(FB, bytes(AREA))
            m.events.clear()
            m.w(math_data, "12q", *values)
            for k in range(1, 13):
                Bench.call(m, TILE, 16 + 162 * ((k - 1) % 6), 521 - 24 * ((k - 1) // 6), 2, k)
        assert old.events == new.events
        assert old.m.mem_read(FB, AREA) == new.m.mem_read(FB, AREA)
    print("Unchanged Math measurements and ink. TIMING UI PASS")


if __name__ == "__main__":
    main()
