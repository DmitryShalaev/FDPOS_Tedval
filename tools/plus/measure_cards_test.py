"""Check native lower readouts against painted markers, text and cursor rows."""
import argparse
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0

from plus.cursor_cards_test import BASE, MATH, M_GAIN, M_ZERO, PANEL, SIZE, STRIDE, SYS, VRAM, bench, photo
from plus.upstream import SLOTS

TILE = 0x40030AF8
DASH = 0x8C51


def main(folder):
    m = bench()

    def immutable(cpu, event, a, n, data, user):
        raise AssertionError(("write into row code", hex(a), n, hex(cpu.reg_read(UC_ARM_REG_PC))))

    for name in (".measure_edges", ".measure_rows"):
        a, n = SLOTS[name]
        m.m.hook_add(UC_HOOK_MEM_WRITE, immutable, begin=BASE+a, end=BASE+a+n-1)

    # The menu uses 0x4001dcb0 as a biased base for the twelve Math
    # descriptors. Only records 24..35 can use it, starting at 0x4001dda0.
    m.w(MATH, "B", 1)
    rects, tiles = [], []

    def observe(cpu, pc, size, arg):
        (tiles if pc == TILE else rects).append(tuple(
            cpu.reg_read(UC_ARM_REG_R0+k) for k in range(4)))

    for pc in (TILE, 0x4002ECC4):
        m.m.hook_add(UC_HOOK_CODE, observe, begin=pc, end=pc)

    m.run(0x1D6D0)
    m.run(0x529F0)
    ids = [*range(1, 13), *range(-1, -13, -1), *range(13, 25)]
    volts = (9999, -9999, 9999, 9876, 5000, 10000)
    long = volts+(99999999, 10**15, 10**15-1, 345678901234, 9999, 1)
    fast = (2000000000, -2500000000, -1234567, 1, 100000000, 5000000000,
            100*10**9, 10000, 3000, 7000, 0, 10000)
    for k, values in enumerate((long, fast)):
        m.w(SYS+0x9A8+96*k, "12q", *values)
    m.w(SYS+0x880, "24h", *ids[:24])
    m.w(0x40052CB8, "36b", *ids)
    m.w(M_GAIN, "I", 200000000)
    m.w(SYS+0x802, "BB", 1, 1)
    m.w(SYS+0x808, "2i", 10, 760)
    m.w(SYS+0x274, "BB", 1, 1)
    m.w(SYS+0x580, "B", 1)
    m.w(SYS+0x5A0, "q", 5000000)
    total = 0

    def snapshot():
        return bytes(m.m.mem_read(VRAM, SIZE))

    def band(raw, l, y, w, h):
        return b"".join(raw[2*(r*STRIDE+l):2*(r*STRIDE+l+w)] for r in range(y, y+h))

    for zoom in (0, 1):
        m.w(SYS+0x2AA, "B", zoom)

        def pos(y):
            return (y-217)*3//2 if zoom else y-49

        m.w(SYS+0x810, "2i", pos(539), pos(483))
        m.w(SYS+0x27E, "h", 502-pos(510))
        m.w(SYS+0x60, "i", 502-pos(535))
        m.w(SYS+0x120, "i", 502-pos(484))
        m.w(M_ZERO, "i", 48+pos(511))
        for math, hidden in ((0, 0), (1, 0), (1, 3)):
            m.w(MATH, "B", math)
            m.w(0x40017254, "B", hidden)
            n = 36 if math else 24
            m.m.mem_write(VRAM, bytes(SIZE))
            m.run(0x6DE90)
            m.run(0x3117C)
            before = snapshot()
            tiles.clear()
            rects.clear()
            m.run(0x1DA44)
            assert len(tiles) == len(rects) == n, (tiles, rects)
            data = list(zip(tiles, rects))
            measured = snapshot()
            m.run(PANEL)
            final = snapshot()
            photo(final, folder, f"rows-{zoom}-{math}-{hidden}")
            for l, w in ((1, 100), (926, 24)):
                a = memoryview(band(before, l, 473, w, 77)).cast("H")
                b = memoryview(band(final, l, 473, w, 77)).cast("H")
                pixels = [(u, v) for u, v in zip(a, b) if u not in (0, DASH)]
                assert pixels and all(u == v for u, v in pixels), (zoom, math, hidden, l)
            # Render each native tile again on black. This tests the real
            # glyph extent without inferring width from a filtered image.
            for i, ((x, y, ch, k), (l, t, w, h)) in enumerate(data):
                assert ids[i] == (k, -k, k+12)[ch]
                assert h >= 19 and l+w <= 926 and t+h <= 550
                assert band(final, l, t, w, h) == band(measured, l, t, w, h)
                origin = VRAM+2*STRIDE*(y-3)
                m.m.mem_write(origin, bytes(STRIDE*2*26))
                for j, v in enumerate((x, y, ch, k)):
                    m.m.reg_write(UC_ARM_REG_R0+j, v)
                m.run(TILE-BASE, x)
                ink = memoryview(m.m.mem_read(origin, STRIDE*2*26)).cast("H")
                used = [divmod(q, STRIDE) for q, u in enumerate(ink) if u]
                assert used and all(t <= r+y-3 < t+h and l <= c < l+w for r, c in used), (
                    zoom, math, i, data[i], min(used), max(used))
                total += 1
    print(f"{total} native tiles within their rows, side markers and panel slots intact")


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--screenshots", type=Path)
    main(args.parse_args().screenshots)
