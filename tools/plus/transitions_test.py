"""Check each physical LCD cache flush while FNIRSI opens a menu."""

import struct

from plus.armtest import BASE, SYS
from plus.lab import Rig, VRAM, g

if not __debug__:
    raise SystemExit("Tests require assertions")

LAYERS = 0x4233CBBC
FRONT = 0x41FB8FE8
STRIDE = 2044
SIZE = 600 * STRIDE
MENU = {
    6: 0x3D794, 10: 0x3D7CC, 11: 0x3D81C, 12: 0x3D86C, 13: 0x3D8A4,
    14: 0x3D8DC, 15: 0x3D914, 16: 0x3D950, 17: 0x3D98C, 18: 0x3D9C8,
}
SIDE = {6: (390, 49, 342, 262), 11: (8, 49, 200, 465),
        16: (56, 219, 342, 332), 17: (164, 49, 332, 502), 18: (32, 358, 269, 126)}
PROGRESS = (2173, 3896, 5309, 6418, 7898, 9176, 10000)


class LCD(Rig):
    record = False

    def service(self, f, *args):
        if self.record and f == 0x3E6F4:
            self.frames.append(self.mem.mem_read(FRONT, SIZE))
        return super().service(f, *args)


def compose(layer, screen, rect, progress, up):
    x, y, w, h = rect
    height = h * progress // 10000
    top = STRIDE * y + x * 2
    delta = (h - height) * STRIDE
    for start in range(top, top + height * STRIDE, STRIDE):
        src = start + (0 if up else delta)
        dst = start + (delta if up else 0)
        screen[dst:dst + 2 * w] = layer[src:src + 2 * w]


def transitions():
    m = LCD()
    assert m.start()
    m.waves()
    m.ui()
    redraw = []
    m.stub(0x3CA88, lambda *_: redraw.append(len(m.frames)))
    before = bytes(range(250)) * (SIZE // 250) + bytes(SIZE % 250)
    guard = b"-guard!!"
    runs = 0
    for lang in (3, 1, 0, 2):
        m.w(SYS + 0x7AC, "B", lang)
        for menu, pc in MENU.items():
            if lang != 3 and menu not in (*SIDE, 11):
                continue
            m.scene(menu)
            m.w(BASE + 0x1D314, "B", int(menu == 11 and lang in (0, 1)))
            for addr in (LAYERS, FRONT, VRAM):
                m.mem.mem_write(addr - 8, guard + before + guard)
            redraw.clear()
            m.frames = []
            m.record = True
            m.run(pc, 1)  # includes the native painter, layer selection and tail branch
            m.record = False
            assert redraw == [7] and len(m.frames) == 7, (menu, redraw)
            assert m.r(BASE + 0x95498, "I") == VRAM
            layer = m.mem.mem_read(LAYERS, SIZE)
            rect = struct.unpack("<4H", m.mem.mem_read(0x42E64520 + menu * 14 + 6, 8))
            for progress, front in zip(PROGRESS, m.frames):
                expected = bytearray(before)
                compose(layer, expected, rect, progress, menu > 12)
                if menu in SIDE:
                    compose(layer, expected, SIDE[menu], progress, menu > 12)
                assert front == expected, (menu, lang, progress)
            # Stock Functions / Measure painters also accent the selected
            # tab on the scene at rows 44..48, independently of the layer.
            scene = m.mem.mem_read(VRAM, SIZE)
            if menu in (10, 11):
                assert scene[:44 * STRIDE] == expected[:44 * STRIDE]
                assert scene[49 * STRIDE:] == expected[49 * STRIDE:]
            else:
                assert scene == expected
            for addr in (LAYERS, FRONT, VRAM):
                assert m.mem.mem_read(addr - 8, 8) == m.mem.mem_read(addr + SIZE, 8) == guard
            # The next normal repaint must not add anything in these regions.
            # This catches a correct slide of an incomplete native-only layer.
            m.ui()
            final = m.mem.mem_read(VRAM, SIZE)
            check = bytearray(before)
            compose(final, check, rect, 10000, False)
            if menu in SIDE:
                compose(final, check, SIDE[menu], 10000, False)
            assert check == expected, (menu, lang, "late overlay")
            runs += 1
    print(f"Menu openings: {runs} runs, {runs * 7} LCD frames, 10 menus, both directions, no late keys")


def fallback():
    m = LCD()
    m.flash = False
    assert not m.start() and not m.r(g["ready"], "I")
    calls = []
    for pc in (0x3D46C, 0x3D594):
        m.stub(pc, lambda a, descriptor, *_: calls.append((a, descriptor)))
    for menu, pc in MENU.items():
        m.scene(menu)
        m.run(pc, 1)
        assert calls.pop() == (0x3D594 if menu <= 12 else 0x3D46C, 0x42E64520 + 14 * menu)
    print("Menu CRC fallback: all 10 stock tail calls preserved")


if __name__ == "__main__":
    transitions()
    fallback()
