"""Exercise individual measurement keys and unused header space in the linked ARM image."""
import argparse
import struct
from itertools import product
from pathlib import Path

from plus.armtest import BASE, SYS, TOUCH
from plus.cursor_cards_test import MATH, SIZE, STRIDE, photo
from plus.lab import Rig, VRAM, p
from plus.ui_test import gt911

CH_ORDER, MERGED = SYS + 0x880, BASE + 0x52CB8
PICK, KEY, BACKGROUND = 0x045F, 0x4228, 0x2104


def fixture(math):
    m = Rig()
    assert m.start()
    m.waves()
    for pc in (0x4927C, 0x49B08, 0x42CF0, 0x419CC, 0x4A448, 0x3A654):
        m.stub(pc, m.service)
    m.w(TOUCH+22, "B", 1)
    m.w(SYS+0x3C, "B", 1)
    m.w(MATH, "B", math)
    m.run(0x1D6D0)
    m.run(0x529F0)
    m.scene(11)
    return m


def lists(order):
    physical = [v for v in order if v <= 12]
    return (struct.pack("<24h", *physical, *([0]*(24-len(physical)))),
            struct.pack("<36b", *order, *([0]*(36-len(order)))))


def verify(m, order):
    physical, merged = lists(order)
    assert m.mem.mem_read(CH_ORDER, 48) == physical, order
    assert m.mem.mem_read(MERGED, 36) == merged, order
    counts = (sum(0 < v <= 12 for v in order), sum(v < 0 for v in order))
    assert m.mem.mem_read(SYS+0x800, 2) == bytes(counts)
    assert m.r(TOUCH+24, "B") == 11 and not m.writes


def headers():
    # Probe the former PWM buttons through the actual press and release
    # paths. A blank rectangle must not intercept either event.
    for math in (0, 1):
        m = fixture(math)
        for k, top in enumerate((54, 207) if math else (60, 290)):
            for x, y in product((487, 527, 566), (top, top+20, top+39)):
                assert not m.event(x, y, 1)
                assert not m.event(x, y, 2)
                verify(m, [])
            for j, left in enumerate((572, 657)):
                flag = 1 << (2*k+j)
                assert m.tap(left, top)
                assert m.r(p["rfOptions"], "I") == 15 ^ flag
                assert m.tap(left+79, top+39)
                assert m.r(p["rfOptions"], "I") == 15
                verify(m, [])


def screen(math, language, folder):
    m = fixture(math)
    m.w(SYS+0x7AC, "B", language)
    m.run(0x457B0)
    upper, lower = (54, 207) if math else (60, 290)
    sample = gt911(m)
    rows = (149, 302) if math else (214, 444)

    def press(x, y, ids):
        for point in [(x, y), None]:
            sample(point, 20)
            m.action("poll")
        verify(m, ids)

    def paint(ids, stage):
        m.run(0x3CDC0)
        m.run(0x3CF58)
        verify(m, ids)
        raw = bytes(m.mem.mem_read(VRAM, SIZE))
        blank = struct.pack("<H", BACKGROUND)*80
        for k, top in enumerate((upper, lower)):
            for y in range(top, top+40):
                start = 2*(STRIDE*y+487)
                assert raw[start:start+160] == blank, (stage, math, language, k, y)
            for j in range(6):
                offset = 2*(STRIDE*(rows[k]+1)+235+85*j)
                color = struct.unpack_from("<H", raw, offset)[0]
                active = (1-2*k)*(7+j) in ids
                assert color == (PICK if active else KEY), (stage, k, j, ids)
        photo(raw, folder, f"measure-{language}-math{math}-{stage}")

    def check_blank(ids, stage):
        for top in (upper, lower):
            press(527, top+20, ids)
        assert m.r(p["rfOptions"], "I") == 15
        assert m.r(MATH, "B") == math
        paint(ids, stage)

    check_blank([], "empty")
    # Keep voltage selections and the optional Math reading interleaved.
    press(441, 119 if math else 149, [3])
    press(441, rows[0]+20, [3, 9])
    ids = [3, 9, -6]
    press(695, 272 if math else 379, ids)
    if math:
        ids.append(21)
        press(441, 475, ids)
    check_blank(ids, "partial")

    # Remove T+ again. Select and deselect each timing measurement through
    # GT911, checking both firmware lists and the selection counters per tap.
    ids.remove(9)
    press(441, rows[0]+20, ids)
    for select in (True, False):
        for j, k in product(range(6), range(2)):
            value = (1-2*k)*(7+j)
            if select:
                ids.append(value)
            else:
                ids.remove(value)
            press(272+85*j, rows[k]+20, ids)
        check_blank(ids, "all" if select else "cleared")


def main(folder):
    headers()
    for math, lang in product((0, 1), (2, 3)):
        screen(math, lang, folder)
    print("Measurements: no PWM hit areas or pixels, individual CH1/CH2 keys, GT911 RU/EN and Math OK")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", type=Path)
    main(parser.parse_args().screenshots)
