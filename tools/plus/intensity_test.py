"""Independent references for the Y-T, XY and Roll intensity planes and LCD.

python -B -m plus.intensity_test --baseline  # reproduce defects on base v0.2.7
python -B -m plus.intensity_test --matrix --profile  # check current ARM image
"""
import argparse
import hashlib
import math
import random
from array import array
from collections import Counter
from pathlib import Path

from plus.armtest import SYS
from plus.fft_numeric_test import count
from plus.paths import ORIG, OUT
from plus.upstream_test import Bench

XY, YT, ROLL = 0x5EDC0, 0x5E12C, 0x5E838
DRAW, SWEEP = 0x5DDD4, 0x5DF5C
PALETTE, THERMAL = 0x42E45864, 0x42E47B8C
PLOT, POINTS, SAMPLES = 0x400954A4, 0x411AF3E8, 0x413F92E8
FLAGS, LEVEL = 0x426BFF94, SYS + 0x7B0
SCENE, LCD = 0x41BFBF68, 0x41FB8FE8
X, Y, STRIDE = 6, 15, 1022
W, H = 950, 503
CANARY = b"\x1c\x32\x69\x5e\x31\x5e\x11\x73"


def words(values):
    return array("H", values).tobytes()


def compare(observed, expected, label, rows):
    assert len(observed) == len(expected), (label, len(observed), len(expected))
    if observed != expected:
        first = next(i for i, (a, b) in enumerate(zip(observed, expected)) if a != b)
        raise AssertionError((label, divmod(first, rows), observed[first], expected[first]))


class Plot(Bench):
    def __init__(self, data, baseline):
        super().__init__(data)
        self.baseline = baseline
        # The real sqrt, RGB565 tables, panel placement and Roll scanout all run
        # on the core. One cache operation has no effect on a flat RAM model.
        self.fake(0x632F8, lambda *_: None)
        self.fake(0x3E6F4, lambda *_: None)
        self.call(0x5DB9C)
        self.w(0x40095498, "I", SCENE)
        self.blank = words([0x6184]) * (STRIDE * 600)
        self.scanning = words([0xB073]) * (STRIDE * 600)

    def geometry(self, w=W, h=H, seg=1, z=1, x0=0, x1=None, tr=0, xy=False, split=False):
        self.wide, self.high = w, h
        self.x0, self.x1 = x0, w - 1 if x1 is None else x1
        self.trace = tr
        self.hits = PLOT + 0x12BE70 * tr
        self.source = POINTS + 0x927C0 * tr
        self.samples = SAMPLES + 0x927C0 * tr
        self.w(SYS + 4, "6H", X-1, Y, w, h, w // 2, h // 2)
        for offset in (0x10, 0x16):
            self.w(SYS + offset, "HHH", x0, self.x1, self.x1 - x0)
        self.w(SYS + 0x3C, "B", 0)
        self.w(SYS + 0x101, "B", 1)
        self.w(SYS + 0x1BC, "II", 6, 64)
        self.w(SYS + 0x2AA, "B", split)
        self.w(SYS + 0x550, "H", seg)
        self.w(SYS + 0x5F4, "H", seg)
        self.w(SYS + 0x5F8, "I", z)
        self.w(SYS + 0x610, "I", z)
        self.w(SYS + 0x5D4, "I", z)
        self.w(SYS + 0x6F8, "H", self.x1 - x0)
        self.w(SYS + 0x6FC, "IIII", 20, x0, 0, 10)
        self.w(SYS + 0x652, "BBB", xy, 0, 50)
        self.w(LEVEL, "I", 1)
        self.m.mem_write(self.hits - len(CANARY), CANARY + bytes(2*w*h) + CANARY)
        self.m.mem_write(SCENE, self.blank)
        self.m.mem_write(LCD, self.scanning)

    def read(self, addr, n):
        return array("H", self.m.mem_read(addr, n * 2))

    def plane(self):
        n = self.wide * self.high
        assert self.m.mem_read(self.hits - len(CANARY), len(CANARY)) == CANARY
        assert self.m.mem_read(self.hits + 2*n, len(CANARY)) == CANARY
        return self.read(self.hits, n)

    def xy_data(self, segments):
        n = len(segments[0]) + 20
        assert n * len(segments) <= 300000
        self.geometry(seg=len(segments), xy=True)
        self.w(SYS + 0x2B0, "I", n)
        for i, segment in enumerate(segments):
            assert len(segment) == n - 20
            for addr, samples in zip((POINTS, POINTS + 0x927C0), zip(*segment)):
                # Nonzero margins of a record must be ignored, even between banks.
                pad = [370 * 64] * 10
                self.m.mem_write(addr + 2*n*i, words([*pad, *samples, *pad]))

    def reset_flags(self):
        self.m.mem_write(FLAGS, bytes(STRIDE * 1200))


def rgb(index, channel, thermal):
    """The 32/64-level RGB565 ramps, independently from the ARM tables."""
    if thermal:
        # Blue -> cyan -> green -> yellow -> red.
        r = min(31, max(0, index - 96))
        g = max(0, min(index, 63, 191 - index))
        b = max(0, min(31, 95 - index))
    else:
        g = min(63, index)
        r, b = (g//2 if channel == 0 else 0), (g//2 if channel == 1 else 0)
    return (r << 11) + (g << 5) + b


def check_tables(t):
    for base, n in ((PALETTE, 1500), (THERMAL, 1000)):
        for tr in range(3):
            actual = t.read(base + 3000 * tr, n)
            expected = array("H", (rgb(j, tr, base == THERMAL) for j in range(n)))
            compare(actual, expected, ("palette", hex(base), tr), n)
    print("RGB565: 7500 initialized entries, three channels and two palettes")


def check_grid(t):
    """Match one-division Q6 steps to the actual 7x7 XY grid crossings,
    including display gain, acquisition buffers and RGB565 raster offsets."""
    t.call(0x3E738)
    t.w(SYS + 0x655, "B", 1)
    t.w(SYS + 0x652, "B", 1)
    t.call(0x2C5F8)
    grid = t.read(SCENE, STRIDE*600)
    steps = [(a, b) for a in range(-3, 4) for b in range(-3, 4)]
    centers = [(475 + a*63, 300 - b*63) for a, b in steps]
    points = [((251+a*63)*64, (251+b*63)*64) for a, b in steps]
    for x, y in centers:
        assert all(grid[(y+dy)*STRIDE + x+dx] == 0x3186
                   for dx, dy in ((0, 0), (1, 0), (0, 1)))
    n = len(points) + 20
    t.w(SYS + 0x5F4, "H", 1)
    t.w(SYS + 0x2B0, "I", n)
    t.w(SYS + 0x10, "HHH", 0, W-1, W-1)
    for tr, values in enumerate(zip(*points)):
        t.w(SYS + 0xE4 + tr*0xC0, "II", 1024, 0)
        pad = [9999] * 10
        t.m.mem_write(0x42AC7CF4 + tr*0x62250, words([*pad, *values, *pad]))
        t.call(0x5F778, tr, 0, n-1)
    t.call(0x5E10C, 0)
    t.call(XY, 0)
    t.call(DRAW, 0)
    visible = t.read(SCENE, STRIDE*600)
    changed = {i for i, (a, b) in enumerate(zip(grid, visible)) if a != b}
    expected = {(y+j)*STRIDE + x+i for x, y in centers for i in (-1, 0, 1)
                for j in (-1, 0, 1)}
    assert changed == expected, (len(changed), len(expected))
    print("XY raw Q6 to LCD: 49 grid crossings exactly aligned")


def check_screen(t, plane, thermal=0, roll=False, light=50, repeat=False):
    """Build the whole screen independently, including X offset and scan stride."""
    xy = t.r(SYS + 0x652, "B")
    tr = t.trace
    d = t.r(LEVEL, "I")
    if thermal and not xy and not roll:
        d //= 3
    if not t.baseline:
        d = max(1, d)
    bias = 2 + math.isqrt(light) * light * 22 // 1000
    expected = array("H", t.blank)
    palette = 2 if xy else tr % 2
    for i, value in enumerate(plane):
        if not value:
            continue
        x, y = divmod(i, t.high)
        if roll and not t.x0 <= x < t.x1:
            continue
        q = value // d if d else 0  # ARM UDIV in the baseline when d=0
        j = 16 + q * 1000 // 1333 if roll else bias + (q * 100 + 1) // 110
        expected[(Y+y) * STRIDE + X+x] = rgb(j, palette, thermal)
    t.w(SYS + 0x653, "BB", thermal, light)
    for k in range(2 if repeat and not t.baseline else 1):
        t.m.mem_write(SCENE, t.blank)
        t.call(SWEEP if roll else DRAW, tr)
        compare(t.read(SCENE, len(expected)), expected, ("LCD", tr, thermal, d, k), STRIDE)
    if roll:
        # Present(x0, y0, x1, y1) accepts inclusive x1 but exclusive y1.
        # Some versions refresh an extra column ahead of the visible sweep.
        front = t.read(LCD, len(expected))
        for advance in (0, 1):
            target = array("H", t.scanning)
            for y in range(Y, Y+t.high):
                a, b = y*STRIDE + X+t.x0, y*STRIDE + X+t.x1 + advance
                target[a:b] = expected[a:b]
            if target == front:
                break
        else:
            compare(front, target, "Roll scanout", STRIDE)


def xy_oracle(records, baseline):
    """2-D histogram, then a 3x3 convolution. No per-hit uint16 arithmetic."""
    centers = Counter()
    for pairs in records:
        centers.update(((W-H)//2 + x//64, H - math.ceil(y/64)) for x, y in pairs)
    counts = Counter()
    for (x, y), n in centers.items():
        for j in (-1, 0, 1):
            for i in (-1, 0, 1):
                if 0 <= x+i < W and 0 <= y+j < H:
                    counts[x+i, y+j] += (15 if i == 0 and j == 0 else 5) * n
    plane = array("H", [0]) * (W*H)
    for (x, y), total in counts.items():
        plane[x*H + y] = total % 65536 if baseline else min(total, 65535)
    return plane


def lissajous(n, a, b, phase, amplitude=170, origin=250):
    return [(round(64 * (origin + amplitude * math.cos(a*math.tau*i/n))),
             round(64 * (origin + amplitude * math.cos(b*math.tau*i/n + phase))))
            for i in range(n)]


def check_xy(t, matrix):
    records = [
        [lissajous(932, 1, 1, 0)],                         # y=x
        [lissajous(932, 1, 1, math.pi)],                   # y=-x
        [lissajous(932, 1, 1, math.pi / 2)],               # circle
        [lissajous(4730, 2, 3, 0.13)],                     # 2:3
        [lissajous(932, 3, 4, i/5) for i in range(24)],    # bank boundaries
    ]
    if matrix:
        records += [[lissajous(n, 1, 1, math.pi / 2)] for n in (4730, 47484)]
    totals = []
    for i, series in enumerate(records):
        t.xy_data(series)
        t.call(XY, 0)
        plane = t.plane()
        compare(plane, xy_oracle(series, t.baseline), ("XY", i), H)
        total = sum(map(len, series))
        assert sum(plane) == total*55
        d = t.r(LEVEL, "I")
        assert d >= 1 or t.baseline
        check_screen(t, plane, thermal=i % 2)
        if i == 2:
            lit = [divmod(j, H) for j, v in enumerate(plane) if v]
            error = max(abs(math.hypot(x - (W-H)//2 - 250, y - (H-250)) - 170)
                        for x, y in lit)
            assert error < 2 * math.sqrt(2) + 1/64
            colors = len(set(t.read(SCENE, STRIDE*600))) - 1
            if t.baseline:
                assert (max(plane), d, len(lit), colors) == (40, 0, 3692, 1)
            else:
                assert colors > 1
            print(f"XY circle: {len(lit)} lit, peak {max(plane)}, D={d}, "
                  f"{colors} colors, max radial error {error:.3f} px")
        totals.append(total)
    print(f"XY histogram: {sum(totals)} pairs including diagonals, circles and Lissajous")


def check_xy_edges(t):
    q = (250*64, 250*64)
    p = ((W-H)//2 + 250)*H + H-250
    readings = []
    for n in (1, 13, 14, 4369, 4370, 47484):
        banks = [[q]*n]
        t.xy_data(banks)
        t.call(XY, 0)
        plane = t.plane()
        compare(plane, xy_oracle(banks, t.baseline), ("XY plateau", n), H)
        readings.append(plane[p])
    assert readings == ([15, 195, 210, 65535, 14, 56900] if t.baseline
                        else [15, 195, 210, 65535, 65535, 65535])
    print("XY DC, 1/13/14/4369/4370/47484 pairs:", readings)

    # Reachable after the upstream 4..H-5 limiter. Previously the peak
    # was excluded from scaling, and the colour lookup missed its ramp.
    for thermal in (0, 1):
        banks = [[(250*64, (H-5)*64)]*918 + [q]*14]
        t.xy_data(banks)
        t.w(SYS + 0x653, "B", thermal)
        t.call(XY, 0)
        plane = t.plane()
        compare(plane, xy_oracle(banks, t.baseline), "XY edge", H)
        t.call(DRAW, 0)
        x = (W-H)//2 + 250
        hot = t.r(SCENE + 2*((Y+5)*STRIDE + X+x), "H")
        if t.baseline:
            assert hot == 0
        else:
            assert hot
            check_screen(t, plane, thermal=thermal)
        print(f"XY plateau at row 5: thermal={thermal}, RGB565={hot:04X}")

    # Defensive input right at the top. Do not copy pixels to y=H-1.
    t.xy_data([[(250*64, H*64)]])
    t.call(XY, 0)
    bottom = sum(1 for v in t.plane()[H-1::H] if v)
    assert bottom == (3 if t.baseline else 0)


def column(series, h, split, roll, baseline):
    """Fractional row weights + union of physical spans + direct convolution."""
    bins = [0] * h
    covered = [False] * h
    for samples in series:
        rows = []
        for value in samples:
            y, fraction = divmod(h*64 - value, 64)
            y = min(y, (h//2 if split else h) - 3)
            assert 0 < y < h-1
            rows.append(y)
            bins[y-1] += 64 - fraction
            bins[y] += 64
            bins[y+1] += fraction
        for y in range(min(rows)-1, max(rows)+2):
            covered[y] = True
    for y, visit in enumerate(covered):
        if visit:
            bins[y] += 20 + 5 * len(series)
    lo = covered.index(True)
    hi = h-1-covered[::-1].index(True)
    for radius in (8, 4, 2, 1):
        if not (baseline and roll) and 4*radius > hi-lo:
            continue
        original = bins[:]
        for y in range(lo+radius, hi+1-radius):
            left, right = y-radius, y+1+radius
            if all(covered[left:right]):
                total = sum(original[left:right])
                # Legacy includes both endpoints but counts only their distance.
                bins[y] = total//(2*radius) if baseline else (total+radius)//(2*radius+1)
    return bins


def line_case(t, name, banks, w, z, tr, roll=False, x0=0, x1=None, split=False, color=0):
    """Run the legacy gather stage only for the baseline. Both versions use
    expected columns computed directly from the source banks."""
    n = len(banks[0])
    t.geometry(w=w, seg=len(banks), z=z, tr=tr, x0=x0, x1=x1, split=split)
    t.w(SYS + 0x2B0, "I", n)
    assert n*len(banks) <= 300000
    for i, samples in enumerate(banks):
        assert len(samples) == n
        t.m.mem_write(t.source + 2*n*i, words(samples))
    stop = t.x1 if roll else t.x1-1
    if t.baseline:
        t.call(0x3C5CC, tr, x0, stop-x0-1)
    t.reset_flags()
    t.call(ROLL if roll else YT, tr)
    result = t.plane()
    expected = array("H", [0]) * (w*H)
    for x in range(x0, stop):
        spans = [s[x*z:(x+2)*z+1] for s in banks]
        assert all(len(s) == 2*z+1 for s in spans)
        expected[x*H:(x+1)*H] = array("H", column(
            spans, H, split and tr < 2, roll, t.baseline))
    compare(result, expected, (name, tr, z, len(banks)), H)
    if not t.baseline:
        assert t.r(LEVEL, "I") >= 1
    check_screen(t, expected, thermal=color, roll=roll)
    return result


def line_tests(t, matrix):
    # Alternating phase tests both odd/even sample starts. Kinks straddle
    # a boundary and influence every overlapping two-column interval.
    w, z = 27, 3
    n = (w+2)*z + 1
    dc = [250 * 64] * n
    opposite = [64 * (250 + (118 if i % 2 else -118)) for i in range(n)]
    kink = [64 * (105 + (210 if i == 30 else 0)) for i in range(n)]
    sharp = [64 * (105 if i < 30 else 110 + min(300, (i-30)*100)) for i in range(n)]
    reflected = [500*64 - v for v in kink]
    slope = [105*64 + i*195 for i in range(n)]
    zigzag = [64 * (8 if i % 6 < 3 else 493) for i in range(n)]
    half = [64 * (335 + (i*37) % 161) for i in range(n)]
    cases = (
        ("flat", [dc], 0, False),
        ("opposite", [opposite], 1, False),
        ("one spike", [kink], 0, False),
        ("sharp corner", [sharp], 3, False),
        ("two plateaus", [kink, reflected], 1, False),
        ("fractional", [slope], 2, False),
        ("near rails", [zigzag], 0, False),
        ("split upper", [half], 1, True),
        ("split lower", [slope], 2, True),
    )
    for i, (name, samples, tr, split) in enumerate(cases):
        plane = line_case(t, name, samples, w, z, tr, split=split, color=i % 2)
        if name == "one spike":
            assert [x for x in range(w) if plane[x*H + H-315]] == [8, 9, 10]
        if name == "two plateaus":
            assert not any(plane[x*H + H-250] for x in range(8))
        if name == "opposite":
            assert plane[0:H] == plane[2*H:3*H] and plane[0:H] != plane[H:2*H]
        if not t.baseline or len(samples) == 1:
            line_case(t, name, samples, w, z, tr, roll=True,
                      x0=9, x1=11, split=split, color=1-i%2)
    generated = 0
    if matrix:
        rng = random.Random(510175)
        for seg, z in ((1, 1), (2, 2), (6, 5), (24, 1), (1, 50)):
            for tr in range(4):
                banks = [[rng.randrange(4*64, (H-5)*64+1) for _ in range((w+2)*z+1)]
                         for _ in range(seg)]
                line_case(t, "dither", banks, w, z, tr, x0=2, x1=w-3, color=tr % 2)
                generated += 1
        for z in (1, 2, 5, 50):
            for start in (0, 1, 948, 949):
                width = 1 if start % 2 else 2
                banks = [[rng.randrange(4*64, (H-5)*64+1) for _ in range((W+2)*z+1)]]
                line_case(t, "full width Roll", banks, W, z, start % 2, roll=True,
                          x0=start, x1=start+width, color=(start//2)%2)
                generated += 1
    print(f"Y-T/Roll: {len(cases)} trace geometries, {generated} additional cases")


def roll_history(t):
    # Two real channels, one sample bank, one new column. No flags reset
    # between channels. Old y=253 must not brighten the second trace.
    def sweep(trace, value):
        t.geometry(w=W, seg=1, z=50, x0=10, x1=11, tr=trace)
        t.w(SYS + 0x2B0, "I", 47504)
        t.m.mem_write(t.source, words([value*64]) * 47504)
        if t.baseline:
            t.call(0x3C7A0, trace)
        t.call(ROLL, trace)
        return t.plane()

    t.reset_flags()
    clean = sweep(1, 251)
    t.reset_flags()
    sweep(0, 250)
    after = sweep(1, 251)
    off = 10*H+251
    changed = sum(a != b for a, b in zip(clean, after))
    if t.baseline:
        assert list(clean[off:off+4]) == [6489, 6501, 25, 0]
        assert list(after[off:off+4]) == [6489, 6501, 3269, 25]
        assert changed == 2
    else:
        compare(after, clean, "Roll history", H)
    print(f"Roll independent channel redraw: {changed} cells affected by CH1")


def distance(t, tr, x, y, radius=8):
    touch, drag = 0x42E68BB0, 0x42E68998
    t.w(touch+4, "HH", X+x, Y+y)
    t.w(drag+4, "I", radius)
    t.w(drag+0x38+4*tr, "I", 0xDEADBEEF)
    t.call(0x695D0 if tr < 2 else 0x69858, tr)
    answer = t.r(drag+0x38+4*tr, "I")
    assert answer != 0xDEADBEEF
    return answer


def picking(t):
    def build(tr, banks, split):
        seg = len(banks)
        t.geometry(seg=seg, z=1, tr=tr, split=split)
        t.w(SYS+0x550, "H", seg)
        t.w(SYS+0x2B0, "I", 952)
        t.w(0x40545990 + 28*(tr % 2), "II", 0, 0)
        for k, values in enumerate(banks):
            t.m.mem_write(t.source + k*952*2, words(values))
        if t.baseline:
            t.call(0x3C790, tr)
        t.call(YT, tr)
        return t.plane()

    # Scan at exactly the x and y of the rendered point, all four traces.
    # In split mode these samples have already been mapped to their pane.
    misses = []
    for tr in range(4):
        split = tr > 0
        base = 40 if tr != 1 else 350
        scale = .4 if tr == 0 else .13 if tr == 1 else .27
        ramp = [round(64*(base + scale*j)) for j in range(952)]
        plane = build(tr, [ramp]*24, split)
        y = H - round(base + scale*600)
        assert plane[600*H+y]
        delta = distance(t, tr, 600, y)
        if not t.baseline:
            assert delta == 0, (tr, y, delta)
        misses.append(delta)
        if split:
            wrong_y = 53 if tr >= 2 else 330
            assert distance(t, tr, 600, wrong_y) > 8

    # No interpolation across unrelated acquisitions.
    plane = build(0, [[103*64]*952, [403*64]*952], False)
    assert not any(plane[600*H+102:600*H+399])
    t.w(0x40545990, "II", 403, 103)
    gap = [distance(t, 0, 600, y) for y in (150, 225, 250, 275, 350)]
    if t.baseline:
        assert misses[0] == 74 and not any(gap)
    else:
        assert min(gap) > 8, gap
    print("Touch on slopes CH1/CH2/Zoom1/Zoom2:", misses, "between banks:", gap)


def stopped(t, channels, position, profile=False):
    """Retained 1 ms/div frame at original or slower sweep. All offsets are
    produced by the scope timebase and span code. Guard all four staging arrays
    and both input sweeps to ensure that no trace can overwrite another one."""
    t.call(0x3E738)
    t.call(0x3A680)
    t.geometry()
    n, step = 47504//channels, 50//channels
    for reg in (0x50, 0x58, 0x110, 0x118):
        t.w(SYS+reg, "Q", 200000)
    t.w(SYS+0x3C, "B", 1)
    t.w(SYS+0x38, "B", 0)
    t.w(SYS+0x101, "BB", 1, channels-1)
    t.w(SYS+0x3E, "B", 1)
    t.w(SYS+0x5B0, "B", 28)
    t.w(SYS+0x5B8, "Q", 1_000_000_000)
    t.w(SYS+0x5A8, "Q", 4_750_000_000//channels)
    t.w(SYS+0x5D0, "H", 1)
    t.w(SYS+0x5D4, "I", step)
    t.w(SYS+0x2B0, "I", n)
    t.w(SYS+0x2C0, "I", n)
    t.w(SYS+0x38C, "I", n//2)
    t.w(SYS+0x5E8, "ii", -475, 475)
    t.w(SYS+0x454, "I", n)
    t.w(SYS+0x550, "H", 1)
    t.w(SYS+0x588, "B", 28+position)
    t.call(0x3BCF0)
    t.call(0x3B834)
    z = t.r(SYS+0x5F8, "I")
    assert z == step*(1, 2, 5, 10)[position]
    marker = words([0xFAC7]) * 1200000
    inputs = []
    for tr in range(2):
        data = CANARY + words([(250+70*tr)*64]) * n + CANARY
        inputs.append(data)
        t.m.mem_write(0x42AC7CF4 + tr*0x62250 - len(CANARY), data)
    cpu = []
    overlaps = []
    for tr in range(channels):
        t.m.mem_write(SAMPLES, marker)
        t.m.mem_write(PLOT + tr*0x12BE70, bytes(2*W*H))
        other = POINTS + (1-tr)*600000
        previous = t.m.mem_read(other, 600000)
        # One legacy 10x sweep exceeds the 20M-instruction test limit when
        # run end-to-end. Call each unchanged stage of 0x3C7E4 separately.
        if channels == 1 and position == 3 and t.baseline:
            for pc in (0x5F90C, 0x3C0AC, 0x3C158, 0x3C314, 0x3BB6C, 0x3C790, YT, DRAW):
                t.call(pc, tr)
        elif profile:
            cpu.append(count(t, 0x3C7E4, tr))
        else:
            t.call(0x3C7E4, tr)
        assert t.m.mem_read(other, 600000) == previous
        assert t.baseline or t.m.mem_read(SAMPLES, 2400000) == marker
        for k, data in enumerate(inputs):
            assert t.m.mem_read(0x42AC7CF4 + k*0x62250 - len(CANARY), len(data)) == data
        start = SAMPLES + (tr+1)*600000
        adjacent = t.read(start, min(700000, 300000*(3-tr)))
        changed = len(adjacent) - adjacent.count(0xFAC7)
        expected = max(0, 951*(2*z+1) - 300000) if t.baseline else 0
        assert changed == expected, (position, tr, changed, expected)
        overlaps.append(changed)
        hist = t.read(PLOT + tr*0x12BE70, W*H)
        x0, x1 = t.r(SYS+0x10, "H"), t.r(SYS+0x12, "H")
        y = H-250-70*tr
        assert hist[475*H+y] == (2*z+1)*64+25
        assert not any(hist[:x0*H]) and not any(hist[x1*H:])
        assert all(hist[j*H+y] for j in range(x0, x1-1))
    timing = f", full rendering {cpu} = {sum(cpu)} instructions" if cpu else ""
    print(f"STOP {channels} CH, z={z}, overlap in words {overlaps}{timing}")


def palette_tests(t, matrix):
    # The legacy colours must be bit-exact on the useful part of the ramp.
    # A dense synthetic plane exercises adjacent values and 16-bit extremes.
    n = 0
    for roll in (False, True):
        for tr in range(4):
            for thermal in (0, 1):
                for light in ((0, 25, 49, 50, 81, 100) if matrix else (50,)):
                    t.geometry(24, 32, tr=tr, x0=2, x1=20)
                    d = (3 if thermal and not roll else 1)
                    t.w(LEVEL, "I", d)
                    data = [j % 351 for j in range(24*32)]
                    if not t.baseline:
                        data[431:435] = [999, 1500, 32768, 65535]
                    plane = array("H", data)
                    t.m.mem_write(t.hits, plane.tobytes())
                    check_screen(t, plane, thermal, roll, light, repeat=True)
                    n += 1
    print(f"Y-T/Roll: {n} synthetic palette checks against full LCD images")
    t.geometry(12, 40)
    t.w(SYS+0x653, "B", 1)
    t.w(LEVEL, "I", 27)
    t.w(t.hits+2*(5*40+12), "H", 108)
    rgb565 = []
    for _ in range(4):
        t.call(DRAW, 0)
        rgb565.append(t.r(SCENE+2*((Y+12)*STRIDE + X+5), "H"))
    assert rgb565 == ([0x027F, 0x053F, 0x5FE0, 0x013F] if t.baseline else [0x027F]*4)
    print("Thermal repaint:", " ".join(f"{v:04X}" for v in rgb565))


def uniform(t):
    # Each row of the central plateau gets 64 from two adjacent samples.
    # A normalized finite-impulse-response filter reproduces a constant.
    t.geometry(w=7, z=40)
    test = [j*64 for j in range(210, 291)]
    t.w(SYS+0x2B0, "I", 7*81)
    t.m.mem_write(t.source, words(test*7))
    if t.baseline:
        t.call(0x3C790, 0)
    t.call(YT, 0)
    center = t.plane()[249:260]
    expected = 340 if t.baseline else 2*64 + 25
    assert set(center) == {expected}
    print(f"Constant inner density: 153 before, {center[0]} after smoothing")


def empty_inputs(t):
    for pc in (XY, YT, ROLL):
        t.geometry(w=16, xy=pc == XY)
        t.w(SYS + 0x14, "H", 0)
        t.w(SYS + 0x2B0, "I", 24)
        t.call(pc, 0)
        assert not any(t.plane())
        if not t.baseline:
            t.geometry(w=16, xy=pc == XY, seg=0)
            t.call(pc, 0)
            assert not any(t.plane())
    for n in range(10 if t.baseline else 0, 21):
        t.geometry(xy=True)
        t.w(SYS + 0x2B0, "I", n)
        t.call(XY, 0)
        assert not any(t.plane())
    t.geometry(w=16, x0=2, x1=4)
    t.w(SYS + 0x6FC, "I", 9)
    t.call(ROLL, 0)
    t.call(SWEEP, 0)
    assert not any(t.plane())
    assert t.m.mem_read(SCENE, len(t.blank)) == t.blank
    assert t.m.mem_read(LCD, len(t.scanning)) == t.scanning
    print("Gates, short XY records and incomplete Roll windows OK")


def profile(t):
    def measure(label, pc):
        g = 0
        if t.baseline and pc != XY:
            g = count(t, 0x3C7A0 if pc == ROLL else 0x3C790, 0)
        a = count(t, pc, 0)
        b = count(t, SWEEP if pc == ROLL else DRAW, 0)
        print(f"{label:<19} {g:>9} + {a:>10} + {b:>10} = {g+a+b:>10} ARM instructions")

    for n in (932, 47484):
        t.xy_data([lissajous(n, 1, 1, math.pi / 2)])
        measure(f"XY circle {n+20}", XY)
    for z, seg, n in ((1, 1, 952), (50, 1, 47504), (1, 24, 952)):
        t.geometry(z=z, seg=seg)
        t.w(SYS + 0x2B0, "I", n)
        t.m.mem_write(t.source, words([250*64]) * (n*seg))
        measure(f"Y-T DC z{z} seg{seg}", YT)
    t.geometry(z=1)
    t.w(SYS + 0x2B0, "I", 952)
    t.m.mem_write(t.source, words(
        round(64*(250 + 150*math.cos(j*math.tau/95))) for j in range(952)))
    measure("Y-T sine z1 seg1", YT)
    t.reset_flags()
    t.geometry(z=50, x0=100, x1=102)
    t.w(SYS + 0x2B0, "I", 47504)
    t.m.mem_write(t.source, words([250*64]) * 47504)
    measure("Roll DC z50 step2", ROLL)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", action="store_true", help="reproduce legacy errors on v0.2.7")
    parser.add_argument("--image", type=Path, help="override selected image")
    parser.add_argument("--matrix", action="store_true", help="extra phases, scales and layouts")
    parser.add_argument("--profile", action="store_true", help="count ARM instructions")
    args = parser.parse_args()
    image = args.image or (ORIG if args.baseline else OUT)
    data = image.read_bytes()
    print(image.name, hashlib.sha256(data).hexdigest())
    t = Plot(data, args.baseline)
    check_tables(t)
    check_grid(t)
    check_xy(t, args.matrix)
    check_xy_edges(t)
    line_tests(t, args.matrix)
    roll_history(t)
    uniform(t)
    palette_tests(t, args.matrix)
    empty_inputs(t)
    picking(t)
    for channels in (1, 2):
        for position in range(4) if args.matrix else (0, 3):
            stopped(t, channels, position, args.profile and channels == 2 and position in (0, 3))
    if args.profile:
        profile(t)
    print("Reproduced legacy defects" if args.baseline else "Intensity checks passed")


if __name__ == "__main__":
    main()
