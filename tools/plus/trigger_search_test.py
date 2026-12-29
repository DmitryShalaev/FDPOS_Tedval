"""Post-selection on a single bank. Oracle made from exact edge times."""
from fractions import Fraction as F
import random
import struct

from plus.armtest import BASE, SYS
from plus.dpo_test import CH
from plus.events_test import Capture
from plus.extend import EXT, loadpart
from plus.paths import OUT
from plus.pc_usb_test import Bus
from plus.plus_test import T, rig

NS = 10**12                  # mHz times ns
PS = 10**15
FACTORS = (10**6, 1000, 10**9, 10**12)
TIMES = (1, 2, 4, 5, 8, 10, 16, 20, 32, 48, 50, 64, 100, 128, 200, 256, 500, 512)
DIVS = (5, 10, 20, 50, 100, 200, 500)


def oracle(edges, mode, rise, skip, duration, mhz, center):
    """edges contains assigned (time in samples, direction) pairs."""
    wanted = [t for t, up in edges if up == rise]
    threshold = duration * mhz/PS
    hits = []
    if mode == 1:
        prior = [0] + [e[0] for e in edges]
        hits = [t for (t, up), start in zip(edges, prior) if up == rise and t-start >= threshold]
    if mode == 2 and wanted:
        last = wanted[0]
        for t in wanted[1:]:
            if t-last >= threshold:
                hits.append(t)
                last = t
    if mode == 3:
        hits = wanted[skip::skip+1]
    if mode >= 4:
        for (t, up), (end, _) in zip(edges, edges[1:]):
            if mode == 4:
                if not up and end-t >= 2 and 3500 <= (end-t)*NS/mhz <= 5800:
                    hits.append(t)
            elif up == rise and ((end-t < threshold) if mode == 5 else (end-t > threshold)):
                hits.append(t)
    return min(hits, key=lambda x: abs(x-center), default=None)


def pulse_train(n, edges, level=250):
    """Plant crossings at quarter-sample phases, independently of fitting.
    At integer times the threshold is held for three points before a
    confirmation. A half-sample edge uses bracket values symmetric about it.
    """
    base = level*64
    step = min(8000, base, 32192-base)
    assert step >= 256 and not step % 4
    sign = -1 if edges[0][1] else 1
    row = [base+sign*step]*n
    start = 0
    for t, up in edges:
        assert up == (sign < 0)
        left = int(t)
        assert left >= start
        row[start:left] = [base+sign*step]*(left-start)
        fraction = t-left
        if not fraction:
            row[left:left+3] = [base]*3
            start = left+3
        else:
            row[left] = base + sign*int(fraction*step)
            row[left+1] = base - sign*int((1-fraction)*step)
            start = left+2
        sign = -sign
    row[start:] = [base+sign*step]*(n-start)
    assert len(row) == n
    return row


class Match(Bus):
    def __init__(self, img):
        super().__init__(img)
        self.symbols = loadpart("panel", EXT)[1]
        self.w(SYS+0x550, "H", 1)
        self.w(SYS+0x2c4, "I", 0)
        self.w(SYS+0x1c0, "I", 64)
        self.w(SYS+0x3e, "B", 1)
        self.w(SYS+0x102, "B", 1)

    def inputs(self, ch, row, center, level=250):
        self.w(SYS+0x27c, "B", ch)
        self.w(SYS+0x27e, "H", level)
        self.w(SYS+0x454, "I", len(row))
        self.w(SYS+0x38c, "I", center)
        self.m.mem_write(CH[1-ch], bytes(2*len(row)))
        self.m.mem_write(CH[ch], struct.pack(f"<{len(row)}H", *row))

    def test(self, edges, center, mode, high, mhz, n=50, unit=0, skip=2, div=1_000_000_000):
        self.w(SYS+0x27b, "B", int(not high))
        self.w(SYS+0x530, "Q", mhz)
        self.w(SYS+0x590, "Q", div)
        self.w(SYS+0x570, "q", -123)
        self.w(T, "8I", mode, n, skip, 0, 0, 1, 0, unit)
        time = F(div, 100)*n if unit == 4 else F(n*FACTORS[unit])
        best = oracle(edges, mode, high, skip, time, mhz, center)
        result = self.call(self.symbols["triMatch"]-BASE)
        fields = mode, high, mhz, n, unit, skip, center, best, edges[:5]
        assert result == self.r(T+20, "I") == int(best is not None), fields
        if best is not None:
            pos = (best.numerator+best.denominator-1)//best.denominator
            ps = (center-best)*PS/mhz
            assert self.r(T+24, "I") == pos, (self.r(T+24, "I"), fields)
            assert abs(self.r(SYS+0x570, "q")-ps) <= 1, fields
        else:
            assert self.r(T+24, "I") == 0xffffffff and self.r(SYS+0x570, "q") == -123


def verify(image):
    b = Match(image)
    randomizer = random.Random(490517)
    rates = (47500, 1187500, 2375000, 1000000000, 10**10, 475000000000, 950000000000, 19*10**12)
    total = 0
    for row in range(72):
        times = []
        t = 0
        while t < 1800:
            t += randomizer.randrange(7, 86)
            times.append(F(4*t+randomizer.randrange(4), 4))
        edges = [(x, bool((i+row)%2)) for i, x in enumerate(times)]
        center = randomizer.randrange(2000)
        level = (8, 250, 482)[row%3]
        b.inputs(row%2, pulse_train(2000, edges, level), center, level)
        for mode in range(1, 7):
            for high in (False, True):
                for rate in (rates[row%len(rates)], 10000000000):
                    n, unit = ((5, 0) if rate == 10000000000 else
                               (20, 4) if row%3 == 2 else (1 if row%3 else 32, row%4))
                    b.test(edges, center, mode, high, rate, n, unit, 1+row%5, 5000 if row%2 else 10**10)
                    total += 1
    for width in (34, 35, 36, 47, 49, 50, 51, 57, 58, 59):
        for high in (False, True):
            edges = [(F(85), high), (F(85+width), not high)]
            b.inputs(0, pulse_train(500, edges), 250)
            for mode in (4, 5, 6):
                b.test(edges, 250, mode, high, 10**10, 5, 0)
                total += 1
    for ch in (0, 1):
        for start in (1, 41000, 47502):
            edges = [(F(start)-F(1, 2), True)]
            b.inputs(ch, pulse_train(47504, edges), 23752)
            b.test(edges, 23752, 1, True, 47500000000, 1, 1)
            total += 1
    # Threshold reached at sample 49, confirmation deferred past 50.
    for delay in range(1, 36):
        wave = [8000]*49+[16000]*delay+[24000]*(100-delay)
        b.inputs(1, wave, 50)
        b.test([(F(49), True)], 50, 1, True, 10**9, 50)
        total += 1
    print(f"TRI: {total} reference comparisons, Q16 pulse edges, 47.5 Hz to 19 GHz grid clocks OK")


def thresholds(image):
    b = Match(image)
    steps = 0
    for ps in (5000, 10000, 2000000, 500000000, 50000000000000):
        b.w(SYS+0x590, "Q", ps)
        choices = [
            [(n, unit, F(n*FACTORS[unit])) for unit in (1, 0, 2, 3) for n in TIMES],
            [(n, 4, F(n*ps, 100)) for n in DIVS]
        ]
        for d in (0, 1):
            values = choices[d]
            for i, (n, unit, target) in enumerate(values):
                for up in (0, 1):
                    b.w(T, "8I", 1, n, 2, 0, 0, 0, 0, unit)
                    b.call(b.symbols["triStep"]-BASE, up)
                    expected = values[min(max(i+2*up-1, 0), len(values)-1)]
                    assert (b.r(T+4, "I"), b.r(T+28, "I")) == expected[:2]
                    steps += 1
                b.w(T, "8I", 6, n, 2, 0, 0, 0, 0, unit)
                b.call(b.symbols["triChoose"]-BASE, 1-d, 0)
                expected = min(choices[1-d], key=lambda v: abs(target-v[2]))
                actual = b.r(T+4, "I"), b.r(T+28, "I")
                assert actual == expected[:2], (ps, n, unit, actual, expected)
                steps += 1
    for up in (0, 1):
        for i in range(1, 256):
            b.w(T, "3I", 3, 0, i)
            b.call(b.symbols["triStep"]-BASE, up)
            assert b.r(T+8, "I") == min(255, max(1, i+2*up-1))
            steps += 1
    # Actual A32 long-press dispatch, 4 s with a timer wrap.
    m = rig()
    m.scene(5)
    m.w(SYS+0x3c, "B", 1)     # the legacy shortcut is available in STOP
    m.w(T, "8I", 1, 5, 2, 0xfffffe00, 1, 0, 0, 4)
    m.w(0x42e68cd8, "I", 3600)
    m.w(0x42e61ff8+0x70, "B", 2)
    m.run(0x52280)
    assert m.r(T+4, "I") == 10 and not m.r(T+16, "I")
    print(f"TRI: {steps} step and nearest-time tests, 0.05 div at 5 ns/div and long press OK")


class Continuous(Capture):
    def inject(self, *args):
        super().inject(*args)
        # Capture normally adds deliberately contrasting guard samples.
        # With one isolated pulse, a realignment would expose a fictitious
        # second pulse at the right boundary. Continue both plateaus.
        raw = self.r(SYS+0x7bc, "I")
        for k, row in enumerate(self.source[-1]):
            addr = self.r(SYS+0x7b4+k*4, "I")
            pad = (raw-len(row))//2
            self.m.mem_write(addr, struct.pack("<H", row[0])*pad)
            self.m.mem_write(addr+2*(raw-pad), struct.pack("<H", row[-1])*pad)


def singles(image):
    b = Continuous(image)
    tests = 0
    # Execute the entire acquisition into the installed Single STOP guard.
    for ch in (0, 1):
        for mode in (5, 6):
            for slope in (0, 1):
                for negative in (False, True):
                    for width in (12, 80):
                        b.w(T, "8I", mode, 100, 2, 0, 0, 0, 0xffffffff, 1)
                        b.w(SYS+0x27a, "3B", 1, slope, ch)
                        b.w(SYS+0x3c, "B", 0)
                        b.w(SYS+0x570, "q", 0)
                        b.wave = lambda i, k, n: [
                            24000 if ((k == ch and n//2 <= j < n//2+width) != negative) else 8000
                            for j in range(n)]
                        b.capture(19, flags=[1])
                        expected = int(slope == negative and ((mode == 5) == (width == 12)))
                        assert b.r(SYS+0x3c, "B") == b.r(T+20, "I") == expected
                        tests += 1
    # No mode may declare a match from a constant level. Disabling
    # qualification leaves the original hardware Single behavior intact.
    b.wave = lambda i, k, n: [8000]*n
    for mode in range(7):
        b.w(T, "8I", mode, 50, 2, 0, 0, 1, 0, 4)
        b.w(SYS+0x3c, "B", 0)
        b.w(SYS+0x570, "q", 0)
        b.capture(19, flags=[1])
        assert b.r(SYS+0x3c, "B") == int(not mode)
        tests += 1
    print(f"TRI: {tests} full Single paths, CH1/2, both slopes, both polarities and DC OK")


if __name__ == "__main__":
    image = OUT.read_bytes()
    verify(image)
    thresholds(image)
    singles(image)
