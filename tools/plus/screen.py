"""Run the linked firmware display functions with synthetic bandpass samples.
The output consists of raw RGB565 pixels drawn by the ARM code."""

import math
import sys

from plus.armtest import SYS, B, Machine
from plus.pack import elfparts
from plus.paths import BUILD, OUT

FB = 0x41000000
M = 0x42C2FE74


def screen(img):
    m = Machine(img)
    m.w(0x40095498, "I", FB)
    m.w(SYS + 0x7AC, "B", 3)
    for p in (0x4579C, 0x2CCD8, 0x19AF4, 0x3E738, 0x3CF88, 0x3A680, 0x37B48):
        m.run(p)
    m.w(B + 0x4C, "I", 1000)
    m.w(B + 0x54, "III", 50000, 500000, 200)
    m.run(0x37944)
    m.w(B + 0x44, "4B", 0, 0, 0, 1)
    m.w(B + 0xAD19, "BB", 1, 1)
    m.w(B + 0xAC64, "II", 451, 514)
    return m


def response(m):
    lo, hi, n = [m.r(B + k, "I") for k in (0x54, 0x58, 0x5C)]
    for k in range(n + 1):
        ratio = lo * (hi / lo) ** (k / n) / 180000
        d = 6 * (ratio - 1 / ratio)
        m.w(B + 0x3EE8 + 8 * k, "d", -10 * math.log10(1 + d * d))
        m.w(B + 0x7D68 + 2 * k, "h", round(-math.degrees(math.atan(d))))
    m.w(B + 0x8D08, "ddd", math.log10(lo), math.log10(hi), math.log10(hi / lo))


def render(m, syms):
    for p in (0x2A184, 0x2A7F4, syms["plot"] | 1, 0x39254, syms["cursors"] | 1, 0x37C28):
        m.run(p)


def export(m, name):
    from PIL import Image

    raw = m.m.mem_read(FB, 1022 * 600 * 2)
    Image.frombytes("RGB", (1022, 600), bytes(raw), "raw", "BGR;16").save(name)


if __name__ == "__main__":
    m = screen(OUT.read_bytes())
    _, syms = elfparts((BUILD / "bode.elf").read_bytes())
    response(m)
    for i in range(8):
        if i:
            m.run(syms["advance_page"] | 1)
        if len(sys.argv) > 1 and str(i) not in sys.argv[1:]:
            continue
        render(m, syms)
        export(m, BUILD / ("frame%d.png" % i))
        print("Page", i, "OK")
