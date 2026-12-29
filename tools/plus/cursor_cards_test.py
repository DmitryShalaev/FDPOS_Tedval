"""Check native cursor digits, quantities and card overlap on the current Plus ISO.

Run from the repository with python -m plus.cursor_cards_test and tools on
PYTHONPATH. --full sweeps all 31 timebases and swapped cursor positions.
--screenshots DIR saves optional RGB565 snapshots with rise/fall off and on.
"""
import argparse
import struct
from fractions import Fraction
from itertools import product
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0

from plus.armtest import BASE, DATA, SYS, TOUCH
from plus.extend import DISK, END, EXT, PANEL_SLOTS
from plus.lab import VRAM, p
from plus.paths import OUT
from plus.screen import screen

STRIDE, HEIGHT = 1022, 600
SIZE = 2 * STRIDE * HEIGHT
MATH, M_GAIN, M_ZERO = 0x4001D314, 0x40076F30, 0x4007A8FC
MODE, FRAME, ACTIVE = 0x430606DC, 0x430606D0, 0x43BE1000
TEXT, PANEL = 0x4002CE7C, 0x31794
NORMAL = (190, 760, 125, 377)
REVERSED = (934, 5, 499, 4)
PS = {"pS": 1, "nS": 1000, "uS": 10**6, "mS": 10**9, "S": 10**12}
MILLIHZ = {"mHz": 1, "Hz": 1000, "KHz": 10**6, "MHz": 10**9, "GHz": 10**12}
UV = {"uV": 1, "mV": 1000, "V": 10**6, "kV": 10**9}


def bench():
    image = OUT.read_bytes()
    m = screen(image)
    m.m.mem_write(EXT, image[DISK:DISK+END-EXT])
    m.w(0x40095498, "I", VRAM)
    m.w(TOUCH+24, "9B", 5, 4, 1, 2, 3, 4, 5, 0, 0)
    m.run(p["extensionStartup"]-BASE)
    m.w(p["loaded"], "I", 1)
    m.w(SYS+0x38, "B", 1)
    m.w(SYS+0x3C, "B", 1)
    m.w(SYS+0x590, "Q", 500000000)
    m.w(SYS+0x530, "QQ", 95000000000, 95000000000)
    m.w(SYS+0x54F, "B", 0)
    m.w(SYS+0x550, "H", 1)
    m.w(SYS+0x802, "BB", 1, 1)
    m.w(SYS+0x808, "4i", *NORMAL)
    m.w(SYS+0x2B0, "II", 950, 950)
    m.w(SYS+0x454, "I", 950)
    m.w(SYS+0x7BC, "I", 950)
    m.w(M_GAIN, "I", 200000000)
    m.w(M_ZERO, "i", 301)
    for k in (0, 1):
        m.w(SYS+0x3E+196*k, "B", 1)
        m.w(SYS+0x50+192*k, "Q", 200000)
        m.w(SYS+0x60+192*k, "i", (350, 150)[k])
        m.w(SYS+0xE0+192*k, "I", 32)
        m.w(SYS+0x1BC+168*k, "II", 6, 64)
        # Simultaneous trapezoids with a five-sample lag. Feed both the
        # physical comparison buffers and the displayed Q6 records.
        phase = [(i-5*k) % 190 for i in range(950)]
        row = [64*(120+5*max(0, min(i-30, 40, 155-i))) for i in phase]
        addr = 0x42C62AF4 + 102000*k
        m.w(SYS+0x7B4+4*k, "I", addr)
        for dest in (addr, DATA+402000*k):
            m.w(dest, "950H", *row)
    m.w(ACTIVE, "I", 4)
    m.run(p["firstBank"]-BASE)
    m.w(FRAME, "I", m.r(FRAME, "I")+1)
    assert m.r(p["compare"]+84, "I") == 8
    return m


def stopped_banks(m, page, count):
    """Populate a current DSE1 report and paired DTR1, as a stopped capture would."""
    m.w(page+4, "II", 11, 10)
    m.w(page+68, "4B", count, count, count, 0)
    m.w(page+112, "3I2B", 11, 10, 4 << 16, 0, 67)
    m.w(page+896, "4sIIHH", b"DTR1", 11, 10, 0, 256)
    for off in [912, *(128+32*i for i in range(count))]:
        m.w(page+off, "8HIIIHH", 0, 67, 7000, 7000, 24000, 24000, 1, 1,
            4 << 16, 0, 125 << 16 | 32768, 0, 15500)
    lane = [7000]*126+[24000]*4+[7000]*126
    m.w(page+944, "512H", *lane, *lane)


def photo(raw, folder, name):
    if folder is not None:
        from PIL import Image

        folder.mkdir(parents=True, exist_ok=True)
        Image.frombytes("RGB", (STRIDE, HEIGHT), raw, "raw", "BGR;16").save(folder/(name+".png"))


def column(raw):
    # Native column and unit suffixes through the final pixel at x=145.
    return b"".join(raw[2*(r*STRIDE+1):2*(r*STRIDE+146)] for r in range(49, 543))


def native(m):
    m.m.mem_write(VRAM, bytes(SIZE))
    m.run(PANEL)
    raw = bytes(m.m.mem_read(VRAM, SIZE))
    # Check the measured gutter against the full native rendering, including
    # the longest signed strings. A cropped comparison alone could miss a unit.
    rest = bytes(2*(STRIDE-146))
    assert all(raw[2*(r*STRIDE+146):2*((r+1)*STRIDE)] == rest for r in range(49, 543)), (
        "cursor glyph escapes native column")
    return raw


def overlay(m, raw, mask, detail, name, folder):
    m.m.mem_write(VRAM, raw)
    m.w(p["rfOptions"], "I", mask)
    m.w(p["rfFocus"], "I", detail)
    m.run(p["renderFrame"]-BASE)
    drawn = bytes(m.m.mem_read(VRAM, SIZE))
    photo(drawn, folder, name)
    assert column(drawn) == column(raw), ("covered cursor column", name, mask, detail)
    return drawn


def drag(m, dest):
    # Start on the header. Current coordinates move, the pressed point stays
    # latched until the final (event 2) packet.
    x = m.r(p["xwin"], "I")+111
    y = m.r(p["ywin"], "I")+22
    a, b = dest[0]+111, dest[1]+22
    for event, coords in ((1, (x, y, x, y, 0, 0)), (0, (a, b, x, y, 0, 0)),
                          (2, (0, 0, x, y, a, b))):
        m.w(TOUCH, "6HBB", *coords, event, event != 2)
        m.run(m.r(EXT, "I")-BASE)
    m.w(TOUCH, "6HBB", *([0]*8))


def layouts(full, folder):
    m = bench()
    # Live measurements alone must respect the same column as the STOP
    # preview, the comparison card and the movable voltmeter.
    m.w(ACTIVE, "I", 0)
    m.w(MODE, "I", 0)
    m.w(SYS+0x3C, "B", 0)
    for xy in (1, 2, 3):
        m.w(SYS+0x802, "BB", xy & 1, xy >> 1)
        raw = native(m)
        shots = folder if xy == 3 else None
        before = overlay(m, raw, 0, 0, "rf-only-off", shots)
        after = overlay(m, raw, 15, 0, "rf-only-on", shots)
        assert after != before and m.r(p["cardMask"], "B") == 4, ("missing RF", xy)

    m.w(ACTIVE, "I", 4)
    m.w(SYS+0x3C, "B", 1)
    m.w(MODE, "I", 1)
    cases = product((1, 2, 3), (0, 1), (0, 1), (1, 2, 3), (0, 1), (0, 1, 2))
    if not full:
        cases = ((3, 0, 0, 3, 0, 0), (3, 1, 1, 3, 1, 0), (1, 0, 1, 1, 0, 0),
                 (2, 0, 0, 2, 1, 0), (2, 1, 1, 3, 0, 1), (3, 0, 0, 3, 0, 2))
    for i, (xy, math, zoom, channels, reverse, hide) in enumerate(cases, 1):
        m.w(SYS+0x802, "BB", xy & 1, xy >> 1)
        m.w(SYS+0x808, "4i", *(REVERSED if reverse else NORMAL))
        m.w(SYS+0x3E, "B", channels & 1)
        m.w(SYS+0x102, "B", channels >> 1)
        m.w(MATH, "B", math)
        m.w(SYS+0x2AA, "B", zoom)
        m.w(0x40017254, "B", 7 if hide == 1 else 0)
        m.w(SYS+0x29, "B", hide == 2)
        ids = [*range(1, 13), *range(-1, -13, -1), *range(13, 25)] if math else []
        m.w(0x40052CB8, "36b", *ids, *([0]*(36-len(ids))))
        raw = native(m)
        assert b"\xff\xff" in column(raw), ("empty cursor column", i)
        suffix = f"{i:03d}-X{xy&1}-Y{xy>>1}-M{math}-Z{zoom}"
        shots = folder if channels == 3 and not hide and xy == 3 else None
        before = overlay(m, raw, 0, 0, suffix+"-off", shots)
        after = overlay(m, raw, 15, 1 if channels & 1 else 3, suffix+"-on", shots)
        assert (after != before) == (hide != 2), ("unexpected RF visibility", i)
        assert m.r(p["cardMask"], "B") & 128, ("missing comparison", i)
        if hide != 2:
            assert m.r(p["cardMask"], "B") & 12 == 12, ("missing STOP preview", i)

    # Move the compact meter to the left before enabling the cursors.
    # A second move to a clear area must survive a repaint.
    m = bench()
    m.w(MODE, "I", 1)
    m.w(SYS+0x802, "BB", 0, 0)
    m.run(p["renderFrame"]-BASE)
    drag(m, (30, 115))
    assert m.r(p["xwin"], "I") == 30
    m.w(SYS+0x802, "BB", 1, 1)
    raw = native(m)
    overlay(m, raw, 15, 1, "manual-left", folder)
    drag(m, (475, 280))
    overlay(m, raw, 15, 1, "manual-clear", folder)
    assert (m.r(p["xwin"], "I"), m.r(p["ywin"], "I")) == (475, 280)
    print(f"{i+3} RF on/off pairs and two manual voltmeter placements preserve all cursor pixels")


def docked(folder):
    """Draw the native flags before the T10 cards, including the two Zoom panes."""
    from plus.module_test import example

    m = bench()

    def immutable(cpu, event, a, n, data, user):
        raise AssertionError(("write to dock code", hex(a), n, hex(cpu.reg_read(UC_ARM_REG_PC))))

    for section in (".dock_edges", ".dock_fit"):
        start, end = PANEL_SLOTS[section]
        m.m.hook_add(UC_HOOK_MEM_WRITE, immutable, begin=start, end=end-1)

    def invoke(symbol, *args):
        for i, value in enumerate(args):
            m.m.reg_write(UC_ARM_REG_R0+i, value)
        m.run(p[symbol]-BASE, args[0] if args else 0)
        return m.m.reg_read(UC_ARM_REG_R0)

    def card(index):
        assert m.r(p["cardMask"], "H") & (1<<index)
        return struct.unpack("<4H", m.m.mem_read(p["cards"]+8*(index-2), 8))

    def meter():
        return m.r(p["xwin"], "I"), m.r(p["ywin"], "I")

    def draw(*flags, name=None):
        m.m.mem_write(VRAM, bytes(SIZE))
        # Native markers, cursor flags, measurement rows and cursor panel.
        for entry in (0x6DE90, 0x3117C, 0x1DA44, PANEL):
            m.run(entry)
        original = bytes(m.m.mem_read(VRAM, SIZE))
        invoke("renderFrame")
        drawn = bytes(m.m.mem_read(VRAM, SIZE))
        if name:
            photo(drawn, folder, name)
        if m.r(SYS+0x802, "H"):
            assert column(original) == column(drawn)
        for x, y, w, h in flags:
            def rect(raw):
                return b"".join(raw[2*(r*STRIDE+x):2*(r*STRIDE+x+w)] for r in range(y, y+h))
            before = rect(original)
            assert any(before) and rect(drawn) == before, ("covered native flag", x, y)
        return drawn

    m.w(ACTIVE, "I", 0)
    m.w(SYS+0x802, "H", 0)
    m.w(SYS+0x580, "B", 1)
    m.w(SYS+0x27E, "h", 251)
    m.w(MODE, "I", 1)
    draw((468, 49, 15, 19), name="corners")
    assert card(2) == (1, 49, 250, 73) and meter() == (662, 49)
    # Keep CH2/CH1 on x=475 with no other box, rise/fall, and/or the
    # native cursor column. Check exact one-pixel contacts and the return.
    m.w(ACTIVE, "I", 4)
    for edges, cursors in product((0, 15), (0, 1)):
        m.w(p["rfOptions"], "I", edges)
        m.w(SYS+0x802, "BB", cursors, cursors)
        first = None
        for x in (475, 290, 291, 658, 659, 475):
            m.w(SYS+0x570, "q", (x-475)*500000000)
            name = f"compare-{edges}-{cursors}" if first is None else None
            picture = draw((x-7, 49, 15, 19), name=name)
            assert card(7) == (298, 68 if 291 <= x <= 658 else 49, 354, 50)
            if edges:
                l,t,w,h = card(2)
                assert l+w <= 298 or t >= card(7)[1]+50, (card(2), card(7))
            if first is None:
                first = picture
            elif x == 475:
                assert picture == first
    m.w(SYS+0x802, "H", 0)
    m.w(ACTIVE, "I", 0)
    for x in (258, 257, 190, 900, 475):
        m.w(SYS+0x570, "q", (x-475)*500000000)
        draw((x-7, 49, 15, 19))
        assert card(2)[:2] == (1, 68 if x < 258 else 49)
        assert meter() == (662, 68 if x == 900 else 49)
    m.w(SYS+0x60, "i", 460)
    m.w(SYS+0x27E, "h", 461)
    draw((1, 83, 19, 15), (931, 83, 19, 15), name="side-flags")
    assert card(2)[0] == 20 and meter() == (643, 49)
    m.w(SYS+0x60, "i", 350)
    m.w(SYS+0x27E, "h", 251)
    m.w(SYS+0x803, "B", 1)
    m.w(SYS+0x810, "2i", 41, 377)
    draw((926, 82, 24, 17))
    assert card(2)[0] == 146 and meter() == (638, 49)
    m.w(SYS+0x810, "i", 4)
    m.w(SYS+0x570, "q", 566*500000000)
    m.w(0x4305DCC0, "I", 1)
    draw((926, 49, 24, 16))
    m.w(0x4305DCC0, "I", 0)
    m.w(SYS+0x570, "q", 0)
    m.w(SYS+0x803, "B", 0)
    draw()
    assert card(2)[0] == 1 and meter() == (662, 49)
    drag(m, (30, 240))
    draw()
    assert meter() == (30, 240)
    m.w(SYS+0x802, "B", 1)
    draw()
    assert meter()[0] >= 146
    m.w(SYS+0x802, "B", 0)
    draw()
    assert meter() == (30, 240), "manual position lost"

    # X+Y in Zoom, Math, eighteen measurements, a four-row module and
    # three FPGA segments. H2 begins at the first pixel below the cards.
    m.w(MODE, "I", 0)
    m.w(MATH, "B", 1)
    m.w(M_ZERO, "i", 263)
    m.w(M_GAIN, "I", 1000000)
    m.w(SYS+0x2AA, "B", 1)
    m.w(SYS+0x802, "BB", 1, 1)
    m.w(SYS+0x808, "4i", 190, 760, 166, 375)
    m.w(SYS+0x27E, "h", 248)
    m.w(SYS+0x5A0, "Q", 2000000)
    m.w(SYS+0x588, "B", 18)
    ids = [*range(1, 7), *range(-1, -7, -1), *range(13, 19)]
    m.w(SYS+0x880, "24h", *ids[:12], *([0]*12))
    m.w(0x40052CB8, "36b", *ids, *([0]*18))
    m.w(ACTIVE+8, "II", 1, 1)
    m.m.mem_write(ACTIVE+616, example("ripple"))
    events = 0x43BE2000
    first = None
    for x, name in ((475, "zoom"), (782, "zoom-shift"), (475, "zoom-return")):
        m.w(SYS+0x570, "2q", (x-475)*500000000, 0)
        invoke("eventReset", 1, 100)
        page = invoke("beginEvents")
        stopped_banks(m, page, 3)
        m.w(events, "I", page)
        m.w(events+36, "I", 0)
        m.w(ACTIVE, "I", 3)
        assert invoke("eventAvailable") and invoke("eventCurrent", page)
        picture = draw((x-6, 49, 13, 16), (752, 217, 17, 25), (182, 217, 17, 25),
                       (926, 319, 24, 17), (926, 459, 24, 17),
                       (936, 127, 14, 13), (931, 378, 19, 15), name=name)
        assert card(6) == (700, 65 if x == 782 else 49, 236, 103)
        assert card(4) == (714, 242 if x == 782 else 152, 236, 65)
        if first is None:
            first = picture
        elif x == 475:
            assert picture == first, "return leaves stale pixels"
    # A long Math caption prevents horizontal packing. Even with both
    # details open, the compact meter must not cover the plot origin.
    m.w(SYS+0x802, "H", 0)
    m.w(SYS+0x570, "2q", 168*500000000, 442*2000000)
    m.w(SYS+0x27E, "h", 51)
    m.w(SYS+0x60, "i", 372)
    m.w(SYS+0x120, "i", 185)
    m.w(M_ZERO, "i", 81)
    m.w(M_GAIN, "I", 200000000)
    m.w(0x40018798, "B", 1)
    ids = [*range(1, 13), *range(-1, -13, -1), *range(13, 25)]
    m.w(SYS+0x880, "24h", *ids[:24])
    m.w(0x40052CB8, "36b", *ids)
    m.w(p["placed"], "I", 0)
    m.w(MODE, "I", 1)
    invoke("eventReset", 1, 100)
    page = invoke("beginEvents")
    stopped_banks(m, page, 4)
    m.w(events, "I", page)
    m.w(events+36, "I", 1)
    m.w(ACTIVE, "I", 7)
    m.w(p["rfFocus"], "I", 1)
    draw((1, 51, 60, 17), (1, 230, 60, 17), name="zoom-dense")
    trim = m.r(p["winTrim"], "I")
    occupied = [card(i) for i in range(2, 8)] + [(*meter(), 288-trim, 154 if trim else 163)]
    for i, (x, y, w, h) in enumerate(occupied):
        assert x >= 1 and y >= 49 and x+w <= 950 and y+h <= 398, occupied
        for l, t, width, height in occupied[:i]:
            assert x+w <= l or l+width <= x or y+h <= t or t+height <= y, occupied
    print("Corners, H/T, CH, X/Y, manual return, dual Zoom flags, 18 and 36 readings OK")


def cursor_flags(full, folder):
    """Compare native time arrows against the final frame, including the column itself."""
    m = bench()
    rows = []
    m.w(MODE, "I", 1)
    m.w(SYS+0x580, "B", 1)
    m.w(SYS+0x5A0, "q", 5000000)
    m.w(p["rfOptions"], "I", 15)
    m.w(p["rfFocus"], "I", 1)

    def geometry(cpu, pc, n, arg):
        x, y, w, h = (cpu.reg_read(UC_ARM_REG_R0+k) for k in range(4))
        if (x, w) in ((1, 145), (20, 126)):
            rows.append((1, y, w, h))
        elif 11 <= x < 145 and 120 <= w <= 155:
            rows.append((x, y, w, h))

    m.m.hook_add(UC_HOOK_CODE, geometry, begin=0x4002ECC4, end=0x4002ECC4)

    def draw(zoom, x, gap, *, cursors=(190, 760), axes=3, math=1, n=0, main=475, name=None):
        top = 217 if zoom else 49
        m.w(MATH, "B", math)
        m.w(SYS+0x2AA, "B", zoom)
        m.w(SYS+0x802, "BB", axes & 1, axes >> 1)
        m.w(SYS+0x808, "4i", *cursors, 166, 375)
        m.w(SYS+0x570, "2q", ((main if zoom else x)-475)*500000000, (x-475)*5000000)
        ids = [*range(1, 13), *range(-1, -13, -1), *range(13, 25)][:n]
        m.w(SYS+0x880, "24h", *ids[:24], *([0]*max(24-n, 0)))
        m.w(0x40052CB8, "36b", *ids, *([0]*(36-n)))
        m.m.mem_write(VRAM, bytes(SIZE))
        m.run(0x6DE90)
        m.run(0x3117C)
        native = bytes(m.m.mem_read(VRAM, SIZE))
        rows.clear()
        m.run(0x1DA44)
        m.run(PANEL)
        readouts = [(y, h) for l, y, w, h in rows if l == 1]
        assert len(readouts) == (5 if axes & 1 else 0) + (8+4*math if axes & 2 else 0)
        assert readouts[0][0] == top+gap, (zoom, x, gap, readouts)
        floor = min([550] + [y for l, y, w, h in rows if l >= 11])
        assert all(h >= 12 and y+h <= floor for y, h in readouts), (rows, floor)
        assert not n or floor < 550
        prior = bytes(m.m.mem_read(VRAM, SIZE))
        m.run(p["renderFrame"]-BASE)
        final = bytes(m.m.mem_read(VRAM, SIZE))
        assert column(prior) == column(final)
        if name:
            photo(final, folder, name)

        def flag(l, w, h):
            def rect(raw):
                return b"".join(raw[2*(r*STRIDE+l):2*(r*STRIDE+l+w)] for r in range(top, top+h))
            before = rect(native)
            assert any(before) and rect(final) == before, (zoom, x, cursors, l, w, h)
            return before

        h = flag(1, 19, 15) if x < 8 else flag(930, 19, 15) if x > 942 else flag(x-7, 15, 19)
        # When H1 or H2 coincides, its native glyph stays on top of H.
        assert h.count(b"\xe0\x07") == (0 if axes & 1 and x in cursors else 183)
        if axes & 1:
            for c in cursors:
                flag(c-8, 17, 25)
        return final

    for zoom in (0, 1):
        for x, gap in ((-920, 15), (7, 15), (8, 19), (45, 19), (152, 19),
                       (153, 0), (942, 0), (943, 0), (1480, 0)):
            draw(zoom, x, gap, name=f"left-H-{zoom}" if x == 45 else None)
        draw(zoom, 45, 19, axes=2)
        draw(zoom, 475, 0, cursors=(154, 760), axes=1, main=45)
        for math in (0, 1):
            counts = (0, 6, 12, 18, 24) if full else (24,)
            for n in counts:
                draw(zoom, 45, 25, cursors=(10, 760), math=math, n=n)
        draw(zoom, 45, 25, cursors=(760, 153), n=36, name=f"dense-H2-{zoom}")
        first = draw(zoom, 45, 25, cursors=(45, 760), n=18)
        draw(zoom, 45, 19, cursors=(190, 760), n=18)
        assert first == draw(zoom, 45, 25, cursors=(45, 760), n=18)
    # All three left pointers behind the native column, including the
    # longest Math style. Only the adjoining rows give up x=1..19.
    for zoom in (0, 1):
        m.w(SYS+0x2AA, "B", zoom)
        m.w(SYS+0x60, "i", 396 if zoom else 263)
        m.w(SYS+0x120, "i", 286 if zoom else 190)
        m.w(M_ZERO, "i", 207 if zoom else 323)
        m.w(0x40018798, "B", 2)
        m.w(SYS+0x802, "BB", 1, 1)
        m.w(SYS+0x808, "4i", 10, 760, 166, 375)
        m.m.mem_write(VRAM, bytes(SIZE))
        for entry in (0x6DE90, 0x3117C, 0x1DA44):
            m.run(entry)
        native = bytes(m.m.mem_read(VRAM, SIZE))
        m.run(PANEL)
        m.run(p["renderFrame"]-BASE)
        final = bytes(m.m.mem_read(VRAM, SIZE))
        photo(final, folder, f"left-arrows-{zoom}")
        for y, ink in ((287, 0xFFE0), (323, 0xBBCA), (360, 0x07FF)):
            def arrow(raw):
                return b"".join(raw[2*(r*STRIDE+1):2*(r*STRIDE+20)] for r in range(y-6, y+7))
            assert struct.pack("<H", ink) in arrow(native)
            assert arrow(final) == arrow(native), ("hidden left arrow", zoom, y)
    print("H, H1, H2 before and after the native column, left arrows and dense Zoom OK")



def nearest(n, d):
    """Integer nearest, with ties away from zero. No floating conversion."""
    v = Fraction(n, d)
    q, r = divmod(abs(v.numerator), v.denominator)
    return (q+(2*r >= v.denominator)) * (-1 if v < 0 else 1)


def recording():
    m = bench()
    words = []
    titles = {}

    def observe(cpu, pc, size, arg):
        # Observe the strings actually submitted to the LCD text renderer.
        # Row titles start at x=9 or x=20; digits and SI suffixes at x>=37.
        x = cpu.reg_read(UC_ARM_REG_R0)
        ptr = cpu.reg_read(UC_ARM_REG_R0+2)
        text = bytes(cpu.mem_read(ptr, 24)).split(b"\0")[0].decode("ascii")
        if x >= 37:
            words.append(text)
        else:
            y = cpu.reg_read(UC_ARM_REG_R0+1)
            titles[y] = titles.get(y, "")+text

    m.m.hook_add(UC_HOOK_CODE, observe, begin=TEXT, end=TEXT)
    return m, words, titles


def reading(words, expected, units, signed=False):
    number, unit = words[:2]
    del words[:2]
    assert unit in units, (number, unit, expected)
    if signed:
        assert number.startswith("-" if expected < 0 else "+"), (number, expected)
    else:
        assert number[0].isdigit(), (number, expected)
        expected = abs(expected)
    value = Fraction(number)*units[unit]
    digits = 3 if units is UV else 4
    quantum = 10**max(0, len(str(abs(expected)))-digits)
    # Time and reciprocal are rounded for display. The native voltage
    # formatter truncates to three significant digits. Exact multiples
    # of the last retained place must remain exact in both cases.
    error = abs(value-expected)
    if units is UV:
        assert error < quantum, (number, unit, expected)
    else:
        assert 2*error <= quantum, (number, unit, expected)
    assert expected % quantum or error == 0, (number, unit, expected)
    return number, unit


def times(full, folder):
    m, words, titles = recording()
    m.w(SYS+0x802, "BB", 1, 0)
    scales = [a*10**k for k in range(3, 14) for a in (5, 10, 20) if a*10**k <= 50*10**12]
    assert len(scales) == 31
    widths = (0, 1, 2, 3, 7, 9, 10, 49, 94, 95, 96, 189, 475, 749, 902, 947)
    cases = list(product(scales, widths)) if full else [
        (5000, 0), (5000, 1), (5000, 475), (20000, 96),
        (500000000, 570), (50*10**12, 947)]
    # Include exact half-ties as well as native 95-pixel divisions.
    trials = [(rate, 95, 1, 1+dx) for rate, dx in cases] + [
        (5000, 80, 474, 475), (5000, 80, 475, 476), (5000, 95, 1, 949)]
    for rate, div, first, last in trials:
        m.w(SYS+0x590, "Q", rate)
        m.w(SYS+0x1C, "H", div)
        prior = None
        for a, b in ((first, last), (last, first)):
            m.w(SYS+0x808, "ii", a, b)
            words.clear()
            titles.clear()
            raw = native(m)
            assert [titles[y] for y in sorted(titles)] == ["HOR", "H1", "H2", "D-T", "D-F"], titles
            h1, h2 = (nearest((x-475)*rate, div) for x in (a, b))
            ticks = (b-a)*rate
            dt = nearest(ticks, div)
            df = nearest(10**15*div, ticks) if ticks else 0
            actual = struct.unpack("<4q", m.m.mem_read(SYS+0x818, 32))
            assert actual == (h1, h2, df, dt), (rate, a, b, actual, (h1, h2, df, dt))
            left = reading(words, h1, PS, True)
            right = reading(words, h2, PS, True)
            if a+b == 950:
                assert (left[0][1:], left[1]) == (right[0][1:], right[1]), (left, right)
            if (a, b, rate) == (1, 949, 5000):
                photo(raw, folder, "signed-ends")
            duration = reading(words, dt, PS)
            if ticks:
                frequency = reading(words, df, MILLIHZ)
                assert not words
            else:
                assert words == ["--"], words
                frequency = words[0]
                # Two separate strokes on the last row, with no stale unit.
                pixels = memoryview(raw).cast("H")
                ink = [any(pixels[y*STRIDE+x] == 65535 for y in range(183, 212))
                       for x in range(40, 146)]
                assert sum(now and not prev for prev, now in zip([False]+ink, ink)) == 2
                if rate == 5000:
                    photo(raw, folder, "zero-interval")
            if prior is not None:
                assert prior == (right, left, duration, frequency), (rate, a, b, prior)
            prior = (left, right, duration, frequency)
    print(f"{2*len(trials)} timed frames, signed H1/H2, interval, reciprocal, order and zero OK")


def voltages(full):
    m, words, titles = recording()
    m.w(SYS+0x802, "BB", 0, 1)
    m.w(MATH, "B", 1)
    scales = [1000, 200000, 500000, 200000000]
    if full:
        scales = [a*10**k for k in range(3, 9) for a in (1, 2, 5) if a*10**k <= 500000000]
    trials = [(scale, 63, 125, 377) for scale in scales]
    trials += [(1000, 64, 147, 155), (200000, 63, 151, 351),
               (500000, 63, 151, 151), (500000000, 63, 2, 500)]
    for scale, div, first, last in trials:
        m.w(SYS+0x20, "H", div)
        m.w(SYS+0x50, "Q", scale)
        m.w(SYS+0x110, "Q", scale)
        prior = None
        for a, b in ((first, last), (last, first)):
            m.w(SYS+0x810, "ii", a, b)
            words.clear()
            titles.clear()
            native(m)
            rows = [label for ch in ("CH1", "CH2", "M") for label in (ch, "V1", "V2", "D-V")]
            assert [titles[y] for y in sorted(titles)] == rows, titles
            current = []
            for ch, (origin, gain) in enumerate(((151, scale), (351, scale), (252, 200000000))):
                v1 = nearest((origin-a)*gain, div)
                v2 = nearest((origin-b)*gain, div)
                dv = nearest((a-b)*gain, div)
                if ch < 2:
                    actual = (m.r(SYS+0x838+16*ch, "q"), m.r(SYS+0x840+16*ch, "q"),
                              m.r(SYS+0x858+8*ch, "q"))
                    assert actual == (v1, v2, dv), (ch, a, b, scale, actual, (v1, v2, dv))
                current.append((reading(words, v1, UV, True), reading(words, v2, UV, True),
                                reading(words, dv, UV)))
            assert not words
            if prior is not None:
                assert prior == [(v2, v1, dv) for v1, v2, dv in current], (prior, current)
            prior = current
    print(f"{2*len(trials)} voltage frames, signs, swapped CH1/CH2/Math and direct delta OK")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O")
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--full", action="store_true")
    args.add_argument("--screenshots", type=Path)
    opt = args.parse_args()
    layouts(opt.full, opt.screenshots)
    docked(opt.screenshots)
    cursor_flags(opt.full, opt.screenshots)
    times(opt.full, opt.screenshots)
    voltages(opt.full)
