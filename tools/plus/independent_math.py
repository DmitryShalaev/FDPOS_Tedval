"""Cross-check Math, both channel meters and magnified traces on the installed ARM."""

import argparse
import math
import struct
from hashlib import sha256

from plus.armtest import DATA, SYS
from plus.paths import OUT
from plus.upstream_test import Bench

CH = (0x42AC7CF4, 0x42B29F44)
VALUES = 0x43200100
Q = 64
DIV = 63
RATE = 95_000_000


def setup(b, n, gain=(200000, 200000), zero=(250, 250), mask=3, op=0,
          trigger=-1, ratio=10000, rate=None, div=1_000_000, shift=0, centre=None):
    banks = max(1, n//950)
    for j in (0, 1):
        b.w(SYS+(0x3E, 0x102)[j], "B", mask >> j & 1)
        b.w(SYS+0x50+0xC0*j, "Q", gain[j])
        b.w(SYS+0x60+0xC0*j, "i", zero[j])
        b.w(SYS+0x86E+2*j, "H", 1)
        b.w(SYS+0xB40+28*j, "I", 0)
    b.w(SYS+8, "H", 951)
    b.w(SYS+12, "H", 475)
    b.w(SYS+0x1C, "H", 95)
    b.w(SYS+0x20, "H", DIV)
    b.w(SYS+0x1C0, "I", Q)
    b.w(SYS+0x7B4, "3I", DATA, DATA+0x80000, n+20)
    b.w(SYS+0x558, "II", banks, ratio)
    b.w(SYS+0x590, "Q", div)
    b.w(SYS+0x570, "q", -shift*div)
    b.w(SYS+0x27E, "h", trigger)
    b.w(SYS+0x454, "I", n)
    b.w(SYS+0x2C4, "I", 0)
    b.w(SYS+0x38C, "I", 474*banks+banks//2 if centre is None else centre)
    b.w(SYS+0x3C, "B", 1)
    b.w(SYS+0x530, "Q", (RATE*banks if rate is None else rate)*1000)
    b.w(0x40076F30, "IIiIi", 200000, gain[0], zero[0], gain[1], zero[1])
    b.w(0x4001D316, "B", op)


def native(b, row, ch=0, **options):
    setup(b, len(row), **options)
    b.w(SYS+0x27C, "B", ch)
    data = struct.pack("<%dH" % len(row), *row)
    b.m.mem_write(DATA+0x80000*ch, b"\xff"*20 + data + b"\xff"*20)
    b.call(0x32E0C, ch)
    return struct.unpack("<12q", b.m.mem_read(SYS+0x8E8+96*ch, 96))


def computed(b, a, c, **options):
    assert len(a) == len(c)
    setup(b, len(a), **options)
    for p, samples in zip(CH, (a, c)):
        b.m.mem_write(p, struct.pack("<%dH" % len(samples), *samples))
    b.call(0x18DE8, VALUES)
    return struct.unpack("<12q", b.m.mem_read(VALUES, 96))


def compare(values, numerators):
    """The reference uses exact integer moments before conversion to microvolts."""
    n = len(numerators)
    slope = Q*DIV
    ref = (max(numerators)/slope, min(numerators)/slope,
           sum(numerators)/(n*slope), math.sqrt(sum(x*x for x in numerators)/n)/slope)
    for j, value in enumerate(ref):
        assert abs(values[j]-value) <= .51, (j, value, values)
    assert values[5] == values[0]-values[1]
    assert abs(values[4]) == max(abs(values[0]), abs(values[1]))
    assert values[7] == values[8]+values[9]
    assert values[10]+values[11] == (10000 if values[7] else 0)


def coherent(image, matrix=False):
    b = Bench(image)
    count = 0
    scales = [((2000, 2000), (248, 248)), ((200000, 500000), (190, 310)),
              ((2_000_000_000, 1_000_000_000), (270, 230))]
    for n in ((950, 1900, 4750, 47500) if matrix else (950, 1900)):
        rate = RATE*(n//950)
        for gain, zero in scales:
            for period in (19, 50):
                def sinusoid(ch, magnitude, phase):
                    return [round(zero[ch]*Q + magnitude*math.sin(math.tau*j/period+phase))
                            for j in range(period)]
                a = sinusoid(0, 8800, .34)
                for angle in ((0, math.pi/2, math.pi, -.87) if matrix else (0, .87)):
                    c = sinusoid(1, 8800 if not angle else 5100, .34+angle)
                    x, y = [[(v-zero[i]*Q)*gain[i] for v in q]
                            for i, q in enumerate((a, c))]
                    for op, (sa, sc) in enumerate(((1, 1), (1, -1), (-1, 1))):
                        expected = [sa*i+sc*j for i, j in zip(x, y)]
                        v = computed(b, a*(n//period), c*(n//period),
                                     gain=gain, zero=zero, op=op)
                        compare(v, expected)
                        if max(expected) == min(expected):
                            assert not any(v[6:])
                        else:
                            assert abs(v[6]-rate*1000/period) < .51, (period, op, v)
                        count += 1
                    for j, (row, expected) in enumerate(((a, x), (c, y))):
                        raw = row*(n//period)
                        v = native(b, raw, j, gain=gain, zero=zero)
                        compare(v, expected)
                        single = computed(b, raw, raw, gain=gain, zero=zero, mask=1<<j)
                        assert v[:6] == single[:6] and abs(v[6]-single[6]) < 2, (j, v, single)
                        count += 1
    print("Math and CH1/CH2", count, "phase, sum, both differences, exact moments and probe settings")


def pulses(image, matrix=False):
    b = Bench(image)
    for ch in (0, 1):
        for p in (4, 19, 50, 95, 190):
            for d in (1, p//2, p-1):
                for shift in ((0, 1, p//3, p-1) if matrix else (p//3,)):
                    row = [23000 if (j+shift)%p < d else 11000 for j in range(950)]
                    for v in (native(b, row, ch), computed(b, row, row, mask=1<<ch)):
                        compare(v, [(x-16000)*200000 for x in row[:p]])
                        assert abs(v[6]-RATE*1000/p) <= .51
                        assert abs(v[7]-p*1e12/RATE) <= .51
                        assert abs(v[8]-d*1e12/RATE) <= .51
                        assert abs(v[10]-10000*d/p) <= .51
        for sign in (-1, 1):
            for ix in ((1,), (10, 12), (21, 42), (500, 520)):
                row = [16000]*950
                for j in ix:
                    row[j] += sign*4000
                for v in (native(b, row, ch), computed(b, row, row, mask=1<<ch)):
                    compare(v, [(x-16000)*200000 for x in row])
                    assert not any(v[6:]), (ix, v)
            # Tiny ripple around the manual trigger and one independent
            # outlier. Neither edge polarity has a stable time interval.
            row = [16000]*20
            row[1] += 4000*sign
            while len(row) < 950:
                for p in (10, 10, 60, 60):
                    row.extend([16001]*(p//2)+[15999]*(p//2))
            row = row[:950]
            v = native(b, row, ch, trigger=250)
            compare(v, [(x-16000)*200000 for x in row])
            assert not any(v[6:])
    print("Narrow PWM, isolated events and manual-trigger ripple, both polarities")


def near_nyquist(image, matrix=False):
    b = Bench(image)
    phases = 32 if matrix else 6
    accepted = []
    worst = 0
    for p in (2, 2.01, 2.05, 2.10, 2.2, 2.5, 2.8, 3.2, 5.6, 12):
        count = 0
        for j in range(phases):
            phi = math.tau*j/phases+.015
            row = [round(16000 + 8300*math.sin(math.tau*i/p+phi)) for i in range(950)]
            result = native(b, row, trigger=250)
            if result[6]:
                err = abs(result[6]*p/(RATE*1000)-1)
                assert err < .001, (p, phi, result)
                worst = max(worst, err)
                count += 1
            else:
                assert p < 2.2
                compare(result, [(x-16000)*200000 for x in row])
        accepted.append((p, count))
    print("Native near Nyquist, accepted by period", accepted, "max relative deviation", round(worst, 7))


def abscissae(rate, div, shift, centre, n=950):
    increment = round(rate*div*65536/(95*10**12))
    cols = [((centre << 16)+(j-474+shift)*increment)//16/4096 for j in range(950)]
    return [x for x in cols if 0 <= x < n]


def line(data, x):
    i = int(x)
    return data[i]+(x-i)*(data[min(i+1, len(data)-1)]-data[i])


def integrals(data, xs):
    """Simpson quadrature is exact for each affine span and its square."""
    start, stop = xs[0], xs[-1]
    if start == stop:
        v = line(data, start)
        return v, v, v, abs(v)
    knots = [start]+list(range(math.floor(start)+1, math.ceil(stop)))+[stop]
    values = [line(data, x) for x in knots]
    area = power = 0
    for a, b in zip(knots, knots[1:]):
        p, q, r = (line(data, x) for x in (a, (a+b)/2, b))
        area += (b-a)*(p+4*q+r)/6
        power += (b-a)*(p*p+4*q*q+r*r)/6
    return max(values), min(values), area/(stop-start), math.sqrt(power/(stop-start))


def zoom(image, matrix=False):
    b = Bench(image)
    plots = []

    def paint(x, low, high, _):
        assert low == high
        plots.append((x, low-2**32 if low >= 2**31 else low))

    b.fake(0x6DEB0, paint)
    rate = 19_000_000
    ramp = [max(0, min(32000, 16000+(i-474)*3200)) for i in range(950)]
    for op in range(3):
        for shift in (-450, -50, 0, 50, 450):
            v = computed(b, ramp, [16000]*950, op=op, rate=rate, div=10000, shift=shift)
            xs = abscissae(rate, 10000, shift, 474)
            expected = [(x-16000)*200000*(1 if op != 2 else -1)/(Q*DIV) for x in ramp]
            ref = integrals(expected, xs)
            assert max(abs(y-z) for y, z in zip(v[:4], ref)) < .76, (op, shift, v, ref)
            plots.clear()
            b.call(0x76E80, 0x43200000)
            assert len(plots) == 950
            for (x, y), pos in zip(plots, xs):
                assert abs(y-line(expected, pos)*DIV/200000) <= .51, (x, y, pos)
    if matrix:
        phases = 12
        offsets = (-440, -260, -80, 0, 50, 180, 360, 470)
        periods = (4, 8, 12, 16, 24, 40, 64, 100)
    else:
        phases = 3
        offsets = (-80, 0, 50)
        periods = (4, 8, 40)
    amp = 6400
    scale = amp*200000/(Q*DIV)
    worst = {}
    count = 0
    for p in periods:
        omega = math.tau/p
        for j in range(phases):
            phi = math.tau*j/phases+.19
            row = [round(16000+amp*math.sin(omega*(i-474)+phi)) for i in range(950)]
            volts = [(x-16000)*200000/(Q*DIV) for x in row]
            for div in (5000, 10000, 20000):
                for shift in offsets:
                    v = computed(b, row, row, rate=rate, div=div, shift=shift, mask=1)
                    if v[6]:
                        # Full cycles retain their raw-sample statistics.
                        continue
                    xs = abscissae(rate, div, shift, 474)
                    ref = integrals(volts, xs)
                    assert max(abs(y-z) for y, z in zip(v[:4], ref)) < .76, (p, div, shift, v, ref)
                    count += 1
                    if div == 10000:
                        # Continuous analogue sine, separately from the line on the LCD.
                        a, d = (omega*(x-474)+phi for x in (xs[0], xs[-1]))
                        true = math.sqrt(.5-(math.sin(2*d)-math.sin(2*a))/(4*(d-a)))
                        error = abs(v[3]/scale-true)
                        worst[p] = max(error, worst.get(p, 0))
    print("Math STOP", count, "analytical line intervals and 15 rendered ramps")
    print("1.90-sample crop, maximum sine RMS error / peak (%)",
          {p: round(100*v, 3) for p, v in worst.items()})


def run(image, matrix=False):
    print("Analysing", sha256(image).hexdigest())
    coherent(image, matrix)
    pulses(image, matrix)
    near_nyquist(image, matrix)
    zoom(image, matrix)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--matrix", action="store_true", help="more banks, offsets and phases")
    run(OUT.read_bytes(), parser.parse_args().matrix)
