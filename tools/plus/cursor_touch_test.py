"""Cross-check actual cursor fills with held gestures through the native dispatcher."""
from itertools import product

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_R0

from plus.armtest import SYS
from plus.gesture_test import MATH, ZERO, Surface
from plus.paths import OUT


def main():
    t = Surface(OUT.read_bytes())
    rows = []

    def observe(cpu, pc, n, data):
        rect = tuple(cpu.reg_read(UC_ARM_REG_R0+j) for j in range(4))
        if rect[0]+rect[2] == 146:
            rows.append(rect)

    t.m.hook_add(UC_HOOK_CODE, observe, begin=0x4002ECC4, end=0x4002ECC4)

    def start(zoom, stop, axes=3, math=1):
        t.start()
        t.grid(split=zoom)
        t.w(SYS+0x3C, "B", stop)
        t.w(MATH, "B", math)
        t.w(SYS+0x802, "BB", axes & 1, axes >> 1)
        t.w(SYS+0x808, "4i", 30, 760, 166, 375)
        t.w(SYS+0x60, "i", 396 if zoom else 263)
        t.w(SYS+0x120, "i", 286 if zoom else 190)
        t.w(ZERO, "i", 207 if zoom else 323)
        t.w(0x40018798, "B", 2)
        ids = [*range(1, 13), *range(-1, -13, -1), *range(13, 25)]
        t.w(SYS+0x880, "24h", *ids[:24])
        t.w(0x40052CB8, "36b", *ids)
        rows.clear()
        t.call(0x31794)

    def state():
        return (*t.position(), t.r(ZERO, "i"), *(t.r(SYS+0x808+j, "i") for j in (0, 4, 8, 12)))

    def delta(before):
        return [b-a for a, b in zip(before, state())]

    corners = 0
    for z, stop, axes, math in product((0, 1), (0, 1), (1, 2, 3), (0, 1)):
        start(z, stop, axes, math)
        assert len(rows) == (5 if axes & 1 else 0)+(8+4*math if axes & 2 else 0)
        original = state()
        for x, y, w, h in rows:
            # At either end of every observed panel row the finger leaves
            # the column and crosses both cursor and plot positions.
            for a, b in ((x, y), (x+w-1, y+h-1)):
                t.event(1, a, b)
                t.event(0, 332, 307)
                t.event(2, 517, 341)
                assert state() == original and not t.taps, (z, stop, axes, math, a, b, delta(original))
                corners += 1
        t.event(1, 65, rows[0][1]+3)
        t.event(2, 65, rows[0][1]+3)
        assert state() == original and not t.taps

    for z, stop in product((0, 1), repeat=2):
        for x, y, target in ((7, 287, 2), (10, 323, 5), (7, 360, 3), (19, 287, 2)):
            start(z, stop)
            original = state()
            t.event(1, x, y)
            t.event(0, 132, y-17)
            v = delta(original)
            assert v[target] == (25 if z else 17)*(-1 if target == 5 else 1)
            assert all(a == 0 for i, a in enumerate(v) if i not in (target, 4))
            t.event(0, x, y)
            t.event(2, x, y)
            assert state() == original and not t.taps
        for x, target in ((30, 6), (760, 7)):
            start(z, stop)
            original = state()
            t.stroke((x, 224 if z else 56), (111, 287))
            assert delta(original) == [111-x if i == target else 0 for i in range(10)]
        for x, y in ((146, 287), (65, 471 if z else 397)):
            start(z, stop)
            original = state()
            t.stroke((x, y), (124, 311))
            assert state() != original, (x, y)
        # With no column the original 72px input target is immediately free.
        start(z, stop, axes=0)
        assert not rows
        original = state()
        t.stroke((72, 287), (138, 270))
        assert delta(original)[2] == (25 if z else 17) and delta(original)[:2] == [0, 0]
    print(f"{corners} measured row corners, marker priority, held drags and free grid OK")


if __name__ == "__main__":
    main()
