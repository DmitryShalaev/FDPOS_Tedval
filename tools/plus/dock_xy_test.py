"""Check both XY pointers and live Roll with latched cursor controls."""
import argparse
import struct
from pathlib import Path

from plus.gesture_test import Surface
from plus.paths import OUT
from plus.cursor_cards_test import ACTIVE, BASE, MATH, MODE, PANEL, SIZE, STRIDE, SYS, VRAM, bench, p, photo


def lower_rows(m, folder):
    """Match the visible CH2 arrow and the native XY gesture in every split row."""
    ids = list(range(1, 13))+list(range(-1, -13, -1))
    m.w(SYS+0x802, "BB", 0, 0)
    m.w(SYS+0x652, "B", 1)
    count = 0

    def pixels(raw, x, y, w, h):
        return b"".join(raw[2*(r*STRIDE+x):2*(r*STRIDE+x+w)] for r in range(y, y+h))

    for n in (1, 2, 6, 7, 8, 12, 24):
        m.w(SYS+0x880, "24h", *ids[:n], *([0]*(24-n)))
        baseline = None
        for v in (402, 438, 439, 486, 487, 501, 510, 511, 517, 525, 530, 543, 546, 402):
            m.w(SYS+0x120, "i", 550-v)
            m.m.mem_write(VRAM, bytes(SIZE))
            m.run(0x6DE90)
            before = bytes(m.m.mem_read(VRAM, SIZE))
            m.run(0x1DA44)
            raw = bytes(m.m.mem_read(VRAM, SIZE))
            y = min(v, 543)
            ref = pixels(before, 224, y-7, 19, 15)
            assert any(ref) and pixels(raw, 224, y-7, 19, 15) == ref, (n, v)
            if baseline is None:
                baseline = raw
            for i in range(0, n, 6):
                top = 518-4*i
                touched = n-i >= 2 and y+7 >= top and y-7 < top+24
                if touched:
                    assert pixels(raw, 224, top, 19, 24) == pixels(before, 224, top, 19, 24)
                    for x in (223, 243):
                        assert pixels(raw, x, top, 1, 24) != pixels(before, x, top, 1, 24)
                else:
                    # An isolated last label and every unaffected row retain their layout.
                    width = 200 if n-i == 1 else 930
                    assert pixels(raw, 11, top, width, 24) == pixels(baseline, 11, top, width, 24)
            if n == 24 and v == 530:
                photo(raw, folder, "xy-bottom")
            count += 1
    m.w(SYS+0x880, "24h", *([0]*24))
    t = Surface(OUT.read_bytes())
    for stop in (0, 1):
        for x, y, move in ((223, 530, False), (224, 530, True), (242, 530, True),
                           (243, 530, False), (228, 500, False), (228, 541, True)):
            t.start()
            t.w(SYS+0x3C, "B", stop)
            t.w(SYS+0x652, "B", 1)
            t.w(SYS+0x120, "i", 20)
            t.w(SYS+0x880, "24h", *ids)
            pos = t.position()
            t.event(1, x, y)
            t.event(0, x+20, y-25)
            wanted = pos[:2]+(pos[2]+20, pos[3]+25, pos[4]) if move else pos
            assert t.position() == wanted, (stop, x, y, t.position())
            t.event(2, x, y)
            assert t.position() == pos and not t.taps
    print(f"{count} lower XY frames and 12 XY contact/return checks passed")


def main(folder):
    m = bench()
    m.w(MATH, "B", 0)
    m.w(SYS+0x652, "B", 1)
    m.w(SYS+0x580, "B", 1)
    m.w(SYS+0x27E, "h", 251)
    m.w(SYS+0x60, "i", 148)
    m.w(SYS+0x120, "i", 148)
    m.w(ACTIVE, "I", 4)
    m.w(MODE, "I", 1)
    m.w(p["rfOptions"], "I", 15)

    def card(k):
        assert m.r(p["cardMask"], "H") & (1 << k)
        return struct.unpack("<4H", m.m.mem_read(p["cards"]+8*(k-2), 8))

    def markers():
        m.m.mem_write(VRAM, bytes(SIZE))
        m.run(0x6DE90)
        return bytes(m.m.mem_read(VRAM, SIZE))

    def cursors():
        m.run(0x3117C)
        m.run(PANEL)
        return bytes(m.m.mem_read(VRAM, SIZE))

    def display():
        m.run(p["renderFrame"]-BASE)
        return bytes(m.m.mem_read(VRAM, SIZE))

    # From the 32-xy capture, left=224 and CH1 at x373, CH2 at y402.
    # Check both sides of each card, clipping and return after a drag.
    count = 0
    for enable in (0, 3):
        m.w(SYS+0x802, "BB", enable & 1, enable >> 1)
        for stop in (0, 1):
            m.w(SYS+0x3C, "B", stop)
            first = None
            for x, y in ((373, 402), (362, 402), (361, 402), (343, 402),
                         (654, 402), (655, 402), (669, 402), (373, 106),
                         (373, 105), (373, 74), (250, 56), (714, 543), (373, 402)):
                m.w(SYS+0x60, "i", x-225)
                m.w(SYS+0x120, "i", 550-y)
                before = markers()
                assert cursors() == before
                final = display()
                for l, t, w, h in ((x-7, 49, 15, 19), (224, y-7, 19, 15)):
                    def region(raw):
                        return b"".join(raw[2*(r*STRIDE+l):2*(r*STRIDE+l+w)] for r in range(t, t+h))
                    assert any(region(before)) and region(final) == region(before), (enable, stop, x, y)
                assert card(7) == (298, 68 if 291 <= x <= 658 else 49, 354, 50)
                if x == 373 and y == 402:
                    if first is not None:
                        assert first == final
                    first = final
                if enable and stop and (x, y) in ((343, 402), (669, 402), (373, 74)):
                    photo(final, folder, f"xy-{x}-{y}")
                count += 1

    lower_rows(m, folder)
    # Roll suspends both the column and the X/Y pointers during RUN.
    m.w(SYS+0x652, "B", 0)
    m.w(SYS+0x28, "B", 1)
    m.w(SYS+0x802, "BB", 1, 1)
    for stop in (0, 1, 0):
        m.w(SYS+0x3C, "B", stop)
        before = markers()
        assert (cursors() != before) == bool(stop)
        final = display()
        assert card(2)[0] == (146 if stop else 1)
        photo(final, folder, f"roll-{stop}")
    print(f"{count} XY comparisons and Roll RUN/STOP/RUN keep native pointers and exact panel origin")


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--screenshots", type=Path)
    main(args.parse_args().screenshots)
