"""Independent period support and STOP clipping checks on a local ARM image.

Only the binary ABI helpers are shared with other tests. The references come
from the generating clock, exact point moments and two-node Gauss quadrature.
"""
import argparse
from hashlib import sha256
import math
import random
import struct

from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from plus.armtest import SYS
from plus.independent_math import CH, VALUES, computed, native, setup
from plus.meter_numeric_test import meter
from plus.meter_precision_test import Precision
from plus.paths import OUT
from plus.upstream_test import Bench

N = 950
RATE = 95_000_000
ZERO = 16000
GAIN = 200000
MICRO = GAIN / (64 * 63)


def moments(q):
    """Use unbounded integers up to the final normalization."""
    centred = [x-ZERO for x in q]
    n = len(q)
    total = sum(centred)
    power = sum(z*z for z in centred)
    return (MICRO * total/n, MICRO * math.sqrt(power/n),
            MICRO * math.sqrt(n*power-total*total)/n, MICRO * (max(q)-min(q)))


class Readings:
    def __init__(self, image):
        self.scope = Bench(image)
        self.fast = Precision(image, prior=(0, 0))

    def measure(self, q, k=0, guard=False):
        assert len(q) == N
        a = native(self.scope, q, ch=k)
        b = computed(self.scope, q, q, mask=1 << k)
        state, volts, hz = meter(self.fast, q, scale=GAIN, zero=250, k=k,
                                 rate=RATE, offset=k, guard=guard)
        assert state == 1
        return (a, b), tuple(1e6*v for v in volts), hz

    def check(self, q, k, period=None, guard=False):
        """A missing period must leave all samples in DC, total and AC RMS."""
        ab, fast, hz = self.measure(q, k, guard)
        reference = moments(q if period is None else period)
        for actual, expected in zip(fast, reference):
            assert abs(actual-expected) < 1e-6, (k, actual, expected)
        for values in ab:
            assert abs(values[2]-reference[0]) < .51, (k, reference, values)
            assert abs(values[3]-reference[1]) < .51, (k, reference, values)
            assert values[7] == values[8]+values[9]
            if period is None:
                assert not any(values[6:]), (k, values)
            else:
                high = period.count(max(period))
                assert abs(values[6]-RATE*1000/len(period)) < .51
                assert abs(values[10]-10000*high/len(period)) < .51
        assert abs(hz-(RATE/len(period) if period else 0)) < 1e-6, hz


def isolated(readings, matrix):
    rng = random.Random(351024)
    count = 0
    for distance in (190, 200, 300, 317, 350, 380, 400, 440, 450):
        for width in ((1, 2, 7, 23) if matrix else (1, 7)):
            for sign in (-1, 1):
                for noise in ((0, 7, 40) if matrix else (0, 20)):
                    q = [ZERO+rng.randint(-noise, noise) for _ in range(N)]
                    for start in (10, 10+distance):
                        for i in range(start, start+width):
                            q[i] += sign*4000
                    # An entire third pulse was due before the last sample.
                    assert 10+2*distance+width < N-1
                    for row in (q, q[::-1]):
                        readings.check(row, count%2, guard=count < 4)
                        count += 1
    for amplitude in (40, 100, 400, 6000):
        for _ in range(8 if matrix else 2):
            q = [ZERO+rng.randint(-amplitude, amplitude) for _ in range(N)]
            readings.check(q, count%2)
            count += 1
    print("Nonperiodic pairs at both ends and noise,", count, "records in all three paths")


def carriers(readings, matrix):
    single = many = missing = 0
    for p in (4, 19, 50, 95, 190, 315, 317, 350, 400, 440, 475, 500, 600, 700, 880, 940):
        widths = {1, p//2, p-1}
        if matrix:
            widths.update((p//4, 3*p//4))
        for width in sorted(widths):
            phases = {0, 1, p//3, p//2, p-1}
            if matrix:
                phases.update(range(0, p, max(1, p//23)))
            for phase in sorted(phases):
                period = [20000 if i < width else ZERO for i in range(p)]
                q = [period[(i-phase) % p] for i in range(N)]
                # Count the known clock instants with observed samples on both
                # sides. No threshold or hysteresis is used by this reference.
                rise, fall = (len(range((x-1) % p + 1, N, p)) for x in (phase, phase+width))
                if max(rise, fall) < 2:
                    missing += 1
                    ref = None
                else:
                    ref = period
                    if max(rise, fall) == 2:
                        single += 1
                    else:
                        many += 1
                try:
                    readings.check(q, (single+many+missing)%2, ref)
                except AssertionError as error:
                    raise AssertionError((p, width, phase, rise, fall, error)) from error
    # Three pulses establish two independent intervals even in a short packet.
    for width in (1, 50, 99):
        for sign in (1, -1):
            period = [ZERO+sign*4000 if i < width else ZERO for i in range(100)]
            q = [ZERO]*260 + period*3 + [ZERO]*390
            readings.check(q, width%2, period)
    print("PWM with no, one and several observed periods", missing, single, many,
          "and six short trains of three pulses")


def analogue(readings, matrix):
    rng = random.Random(30254)
    count, worst = 0, 0
    for p in (95, 190, 317, 350, 400, 440, 475, 500):
        for triangle in (False, True):
            for noise in (0, 24):
                phases = 36 if matrix else 5
                for j in range(phases):
                    def signal(i):
                        x = (i/p+j/phases) % 1
                        return 1-4*abs(x-.5) if triangle else math.sin(math.tau*x)
                    q = [ZERO+round(6000*signal(i))+rng.randint(-noise, noise) for i in range(N)]
                    ab, _, hz = readings.measure(q, count%2)
                    error = max(abs(f*p/RATE-1) for f in (ab[0][6]/1000, ab[1][6]/1000, hz))
                    assert error < (.006 if noise else .0001), (p, triangle, noise, j, error)
                    worst = max(worst, error)
                    count += 1
    print("Sine and triangle, clean and noisy,", count, "records, max relative frequency error", worst)


def centres(rate, div, shift, centre, n):
    # Independently enumerate the displayed column centres, including the
    # integer Q16 timing step and Q12 renderer phase. Avoid floating ceil.
    step = (rate*div*65536 + 95*10**12//2)//(95*10**12)
    xs = [(centre*65536+(j-474+shift)*step)//16 for j in range(950)]
    return [v/4096 for v in xs if 0 <= v < n*4096]


def gaussian(q, xs):
    def value(x):
        i = int(x)
        return MICRO*(q[i]-ZERO+(x-i)*(q[min(i+1, len(q)-1)]-q[i]))

    if xs[0] == xs[-1]:
        v = value(xs[0])
        return v, v, v, abs(v)
    knots = [xs[0], *range(math.floor(xs[0])+1, math.ceil(xs[-1])), xs[-1]]
    ys = [value(x) for x in knots]
    area = energy = 0
    for a, b in zip(knots, knots[1:]):
        mid, half = (b+a)/2, (b-a)/2
        for sign in (-1, 1):
            y = value(mid + sign*half/math.sqrt(3))
            area += half*y
            energy += half*y*y
    duration = xs[-1]-xs[0]
    return max(ys), min(ys), area/duration, math.sqrt(energy/duration)


def stop(image, matrix):
    b = Bench(image)
    count = three = empty = 0

    def one(rate, div, shift, q, centre, offset=0, ratio=10000):
        nonlocal count, three, empty
        xs = centres(rate, div, shift, centre, len(q))
        setup(b, len(q), rate=rate, div=div, shift=shift, mask=1, centre=offset+centre, ratio=ratio)
        b.w(SYS+0x2C4, "I", offset)
        for base in CH:
            b.m.mem_write(base+2*offset, struct.pack(f"<{len(q)}H", *q))

        def access(cpu, kind, addr, size, *_):
            raise AssertionError(("outside STOP record", hex(addr), size, len(q), offset))

        hooks = []
        # Hooks cover forbidden addresses only. The two Q6 arrays are adjacent.
        for base in CH:
            lo, hi = base+2*offset, base+2*(offset+len(q))
            for a, z in ((base, lo), (hi, base+402000)):
                if a < z:
                    hooks.append(b.m.hook_add(UC_HOOK_MEM_READ, access, begin=a, end=z-1))
            hooks.append(b.m.hook_add(UC_HOOK_MEM_WRITE, access, begin=base, end=base+401999))
        b.m.ctl_flush_tb()
        try:
            b.call(0x18DE8, VALUES)
        finally:
            for hook in hooks:
                b.m.hook_del(hook)
            b.m.ctl_flush_tb()
        v = struct.unpack("<12q", b.m.mem_read(VALUES, 96))
        if not xs:
            assert not any(v)
            empty += 1
            return
        assert xs[-1]-xs[0] < 4
        if math.floor(xs[-1])-math.ceil(xs[0])+1 == 3:
            three += 1
        ref = gaussian(q, xs)
        assert not any(v[6:])
        assert max(abs(x-y) for x, y in zip(v[:4], ref)) < .76, (rate, div, shift, v, ref)
        count += 1

    for r, div, shift, peak, ratio in (
        (475_000_000, 5000, -19280, 2, 10000),
        (475_000_000, 5000, -19288, 2, 10000),
        (475_000_000, 5000, 19480, 949, 10000),
        (380_000_000, 200000, 1064, 948, 10000),
        (1_900_000_000, 5000, -5175, 2, 40000),
        (40_000_000, 10000, -238, 474, 10000),
        (40_000_000, 10000, 237, 474, 10000),
    ):
        for sign in (-1, 1):
            q = [ZERO]*N
            q[peak] += sign*4000
            one(r, div, shift, q, 474, ratio=ratio)
    for n in (1, 2, 3):
        q = [19801, 12817, 13771][:n]
        for offset in (0, 72001, 201000-n):
            for shift in (-10**9, -500, 0, 500, 10**9):
                one(RATE, 5000, shift, q, n//2, offset)
    if matrix:
        for i in range(120):
            for shift in (-19280-i, 19360+i):
                q = [ZERO + (k if shift < 0 else k-949)*12 for k in range(N)]
                one(475_000_000, 5000, shift, q, 474)
    print("STOP Q12 line vs Gauss quadrature", count, "including", three,
          "views with three visible knots and", empty, "empty views")


def run(image, matrix=False):
    print("Analysing", sha256(image).hexdigest())
    readings = Readings(image)
    isolated(readings, matrix)
    carriers(readings, matrix)
    analogue(readings, matrix)
    stop(image, matrix)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--matrix", action="store_true", help="more phases, noise levels and panning")
    run(OUT.read_bytes(), parser.parse_args().matrix)
