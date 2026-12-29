"""Compare the actual ARM spectrum raster with v0.2.7, and test FFT caption placement."""

import random
import struct

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_FPSCR, UC_ARM_REG_R2

from plus.armtest import BASE, SYS
from plus.paths import ORIG, OUT
from plus.performance_test import count
from plus.screen import FB, screen
from plus.upstream_test import Bench

if not __debug__:
    raise SystemExit("Tests require assertions")

FFT = 0x42E68668
Y = 0x42E5F010
COLOURS = 0x42E56C30
SIZE = 1022 * 600 * 2
PLOT, CAPTION = 0x62B1C, 0x62A18


def raster():
    rng = random.Random(350)
    pair = [Bench(p.read_bytes()) for p in (ORIG, OUT)]
    seed = rng.randbytes(SIZE + 16)
    colours = rng.randbytes(271 * 4)
    for t in pair:
        t.w(BASE + 0x95498, "I", FB)
        t.m.mem_write(COLOURS, colours)
    cases = 0
    for width, height in ((1, 1), (2, 7), (31, 8), (92, 81), (965, 241), (966, 480), (1022, 600)):
        for fill in range(3):
            off = (1022 - width if fill == 2 else 0, 600 - height if fill else 0)
            if fill == 0:
                bins = [0] * width
            elif fill == 1:
                bins = [height] * width
            else:
                bins = [rng.randrange(-25, height + 27) for _ in range(width)]
            results = []
            for t in pair:
                t.m.mem_write(FB - 8, seed)
                t.w(FFT + 0xB0, "3I4xI", *off, width, height)
                t.w(FFT + 0x160, "i", height // 2)
                t.w(FFT + 0x168, "i", min(bins))
                t.w(Y, f"{width}h", *bins)
                if width == 966 and fill == 2:
                    results.append(count(t, PLOT)[0])
                else:
                    t.call(PLOT)
                assert t.m.mem_read(FB - 8, 8) == seed[:8] and t.m.mem_read(FB + SIZE, 8) == seed[-8:]
            if results:
                assert results[1] < results[0]
                print("FFT 966x480, varied bins, ARM instructions v0.2.7 -> T10:", results)
            assert pair[0].m.mem_read(FB, SIZE) == pair[1].m.mem_read(FB, SIZE), (width, height, fill)
            cases += 1
    t = pair[-1]
    for rect in ((5, 0, 1018, 9), (0, 599, 7, 2), (1024, 8, 1, 1), (0, 65535, 4, 7),
                 (3, 5, 0xffffffff, 7), (0, 0, 100, 0)):
        t.w(FFT + 0xB0, "3I4xI", *rect)
        t.w(FFT + 0x168, "i", 0)
        t.m.mem_write(FB - 8, seed)
        t.call(PLOT)
        assert t.m.mem_read(FB - 8, SIZE + 16) == seed
    for threshold, start in ((80, 80), (80, 4), (30, 80)):
        t.w(FFT + 0xB0, "3I4xI", 0, 0, 42, 80)
        t.w(FFT + 0x160, "i", threshold)
        t.w(FFT + 0x168, "i", start)
        t.m.reg_write(UC_ARM_REG_FPSCR, 0x02000000)
        t.call(PLOT)
        assert t.m.reg_read(UC_ARM_REG_FPSCR) & 3 == 0
    print(f"FFT: {cases} full rasters identical, invalid bounds and empty gradients OK")


def labels():
    m = screen(OUT.read_bytes())
    m.w(FFT + 0xB0, "3I4xI", 52, 48, 966, 480)
    start = FB + 48 * 2044
    empty = bytes(2044 * 30)
    edges = (0, 8, 12, 189, 311, 312, 313, 315, 316, 626, 627, 628, 629, 633, 949, 965)
    checks = 0
    for f, db, v in ((183000, 62.1, 1.27), (1490000, -8.56, .1234),
                     (9999, -99.99, .0153), (500000000, 9.91, .00129)):
        m.w(FFT + 8, "I", f)
        m.w(FFT + 16, "dd", db, v)
        m.w(FFT + 0x58, "I", 0)
        m.m.mem_write(start, empty)
        m.run(CAPTION)
        base = m.m.mem_read(start, len(empty))
        width = max(i // 2 % 1022 for i, b in enumerate(base) if b) - 60 + 1
        assert 200 < width < 292
        for a in edges:
            for b in edges:
                m.w(FFT + 0x58, "3I", 1, a, b)
                m.m.mem_write(start, empty)
                m.run(CAPTION)
                row = m.m.mem_read(start, len(empty))
                slot = next((dx for dx in (0, 316, 632) if row[2 * dx:] == base[:len(base) - 2 * dx]), None)
                assert slot is not None, (a, b)
                for marker in (a, b):
                    assert 52 + marker + 8 < 60 + slot or 52 + marker - 8 >= 60 + slot + width
                checks += 1
    print(f"FFT Max caption: {checks} cursor pairs with identical readouts and clear handles")


def quality():
    """Observe the text actually passed to the stock ARM renderer."""
    m = screen(OUT.read_bytes())
    m.w(FFT+0xB0, "3I4xI", 52, 48, 966, 480)
    m.w(FFT+0x10, "dd", 60.3, 1040.)
    words = []

    def printed(cpu, *_):
        data = bytes(cpu.mem_read(cpu.reg_read(UC_ARM_REG_R2), 80))
        words.append(data.split(b"\0", 1)[0].decode("utf-8").strip())

    hook = m.m.hook_add(UC_HOOK_CODE, printed, begin=BASE+0x2CE7C, end=BASE+0x2CE7C)
    m.m.ctl_flush_tb()

    def draw(entry):
        words.clear()
        m.run(entry)
        assert words
        return words

    for language, low, outside in ((3, "Низкое разрешение БПФ", "Вне"),
                                   (0, "Low FFT resolution", "Out")):
        m.w(SYS+0x7AC, "B", language)
        for n in (4096, 8192, 16384, 32768):
            for ny in (475_000_000, 500_000_000):
                m.w(FFT+0xF8, "I", n)
                m.w(FFT+0x108, "Q", ny)
                m.w(FFT+0x120, "QQ", 0, ny)
                m.w(FFT+8, "I", 0)
                assert draw(CAPTION) == ["Max --"]
                for distance in (1, 2, 3):
                    delta = round(2*ny*distance/n)
                    for f in (delta, ny-delta):
                        m.w(FFT+8, "I", f)
                        text = draw(CAPTION)
                        if distance <= 2:
                            assert text == [low], (n, ny, f, text)
                        else:
                            assert text[0] == "Max =" and "dBmV" in text
        # A stopped capture can be panned without measuring a new peak.
        m.w(FFT+8, "I", 1_000_000)
        for lo, hi, label in ((0, 1_000_000, "Max ="), (0, 999_999, outside),
                              (1_000_001, 10_000_000, outside), (1_000_000, 10_000_000, "Max =")):
            m.w(FFT+0x120, "QQ", lo, hi)
            text = draw(CAPTION)
            assert text[0] == label and "dBmV" in text and "MHz" in text, text

        m.w(FFT+0x58, "3I", 1, 97, 290)
        m.w(FFT+0x68, "3Q", 1_000_000, 2_999_000, 1_999_000)
        m.w(FFT+0x80, "3d", 63., 53.3, 9.7)
        m.w(FFT+0x98, "3d", 1_413_000., 463_000., 950_000.)
        text = draw(0x606A0)
        delta = text.index("dC")
        assert text[:delta].count("dBmV") == 2, text
        assert text[delta:].count("dB") == 1 and "dBmV" not in text[delta:], text
        m.w(FFT+0x58, "I", 0)
    m.m.hook_del(hook)
    print("FFT caption: RU/EN, DC, both edges, stopped viewport, absolute dBmV and relative dB")


if __name__ == "__main__":
    raster()
    labels()
    quality()
