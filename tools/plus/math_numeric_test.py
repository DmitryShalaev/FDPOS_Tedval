"""Direct physical references for the Math sum and both differences."""
import math
import random
import struct
from fractions import Fraction

from plus.armtest import SYS
from plus.dpo_test import CH
from plus.fft_numeric_test import count
from plus.paths import ORIG, OUT
from plus.upstream_test import Bench

ENTRY, RESULT = 0x18DE8, 0x43200100
Q = 64
DIV = 63
FS = 95_000_000


def measure(b, a, c, op=0, ga=500000, gb=500000, za=250, zb=250, mask=3, ratio=10000):
    n = len(a)
    for off, fmt, val in (
        (8, "H", 951), (12, "H", 475), (0x1C, "H", 95), (0x20, "H", DIV),
        (0x1C0, "I", Q), (0x454, "I", n), (0x38C, "I", n//2-1),
        (0x3C, "B", 1), (0x3E, "B", mask&1), (0x102, "B", (mask&2)>>1),
        (0x530, "Q", FS*1000*(n//950)), (0x590, "Q", 1000000), (0x55C, "I", ratio),
    ):
        b.w(SYS + off, fmt, val)
    b.w(0x40076F30, "IIIII", 1_000_000, ga, za, gb, zb)
    b.w(0x4001D316, "B", op)
    for base, row in zip(CH, (a, c)):
        b.w(base, f"{len(row)}H", *row)
    b.call(ENTRY, RESULT)
    return struct.unpack("<12q", b.m.mem_read(RESULT, 96))


def square(p=50, d=10, lo=12000, hi=20000):
    return [hi if i%p < d else lo for i in range(950)]


def statistics(b):
    rng = random.Random(351)
    gains = (2000, 5000, 50000, 200000, 500000, 2_000_000, 1_000_000_000)
    for j in range(126):
        ga, gb = rng.choice(gains), rng.choice(gains)
        za, zb = rng.randrange(500), rng.randrange(500)
        mask, op = (j//3) % 3 + 1, j % 3
        # Both levels have complete cycles. Correlated and opposite signals
        # include exact cancellation, different baselines and very low RMS.
        d = j % 49 + 1
        a = square(d=d, lo=rng.randrange(31000), hi=rng.randrange(31000))
        c = square(d=d, lo=rng.randrange(31000), hi=rng.randrange(31000))
        if j == 1:
            a = c
            ga, za = gb, zb
            mask = 3
        if j == 2:
            ga, za, mask, d = 5000, 250, 1, 25
            a = square(d=d, lo=16000, hi=16001)
        v = measure(b, a, c, op, ga, gb, za, zb, mask)
        def voltage(i):
            x = ga * (a[i] - Q*za) if mask & 1 else 0
            y = gb * (c[i] - Q*zb) if mask & 2 else 0
            return Fraction((x+y, x-y, y-x)[op], DIV*Q)
        codes = [voltage(i) for i in range(50)]
        mean = sum(codes)/50
        rms = math.sqrt(sum(x*x for x in codes)/50)
        top, bottom = max(codes), min(codes)
        peak = top if abs(top) >= abs(bottom) else bottom
        for actual, expected in zip(v[:5], (top, bottom, mean, rms, peak)):
            assert abs(actual - float(expected)) <= .5001, (j, actual, float(expected))
        assert v[5] == v[0] - v[1]
        if top == bottom:
            assert not any(v[6:])
        else:
            assert v[6] == FS*1000//50
            assert v[10] == (d if voltage(0) > voltage(d) else 50-d) * 200
            assert v[7] == v[8]+v[9] and v[10]+v[11] == 10000
    print("Math: 126 exact rational references, both differences, cancellation, sign, DC/RMS and timing")


def edges(b):
    for p in (4, 9.5, 10, 19, 32.2, 47.5, 87.6, 100.3, 314.7, 440.8):
        for phase in (.001, .73, 1.03, 2.71, 3.25):
            a = [round(16000 + 12345*math.sin(math.tau*i/p + phase)) for i in range(950)]
            v = measure(b, a, a, mask=1)
            assert abs(v[6]*p / (FS*1000) - 1) < .00008, (p, phase, v)
            # Duty is defined at the half-range of the sampled signal.
            # An odd period may miss one analog peak. Invert the sine at
            # that measured threshold and separately bound the total error.
            threshold = ((max(a)+min(a))/2 - 16000)/12345
            expected = 5000 - 10000*math.asin(threshold)/math.pi
            assert abs(v[10]-expected) <= 4 and abs(v[10]-5000) <= 25, (p, phase, v)
            assert v[7] == v[8]+v[9] and v[10]+v[11] == 10000
    for p in (4, 8, 19):
        v = measure(b, square(p, 1), square(), mask=1, ratio=100000)
        assert not any(v[6:]), (p, v)
    rng = random.Random(350)
    for amplitude in (1, 5, 50, 128, 200, 1000, 10000):
        a = [16000+rng.randint(-amplitude, amplitude) for _ in range(950)]
        v = measure(b, a, a, mask=1)
        assert not any(v[6:]), (amplitude, v)
        assert abs(v[2]-sum(x-16000 for x in a)*500000/(950*Q*DIV)) <= .501
    pwm = [21000 if i%25 < (1 if (i//25)%2 else 24) else 11000 for i in range(950)]
    v = measure(b, pwm, pwm, mask=1)
    assert v[6] == FS*1000//25
    print("Math: 50 phase/period pairs, physical Nyquist, white noise, width-modulated pulses OK")


def delayed_crossings(b):
    """Keep energy on [100, 900) even if confirmation comes 47 samples later."""
    for late in (100, 500, 900):
        for hold in (1, 5, 20, 47):
            for delta in (0, 50):
                a = [22400 if (i-100) % 400 < 200 else 14400 for i in range(950)]
                for edge in (100, 500, 900):
                    a[edge - 1] = 18350
                    a[edge] = 18400 + delta
                a[late:late+hold] = [18400 + delta] * hold
                for op in (1, 2):
                    v = measure(b, a, [16000] * len(a), op=op)
                    codes = [(x-16000) * (1 if op == 1 else -1) for x in a[100:900]]
                    mean = Fraction(sum(codes) * 500000, 800 * Q * DIV)
                    energy = Fraction(sum(x*x for x in codes) * 500000**2, 800 * (Q*DIV)**2)
                    assert abs(v[2]-mean) <= .501
                    assert abs(v[3]-math.sqrt(energy)) <= .501
                    assert v[6] == FS*1000//400
    print("Math: 48 delayed confirmations, half-open DC/RMS at the physical crossings OK")


def performance():
    budgets = []
    a = square(d=25, lo=12000, hi=17000)*50
    for img in (ORIG, OUT):
        b = Bench(img.read_bytes())
        measure(b, a, a, ga=500000000)
        budgets.append(count(b, ENTRY, RESULT))
    print("Math: 47500 pairs, instructions v0.2.7 -> T10", budgets)
    assert budgets[1] < budgets[0]


if __name__ == "__main__":
    statistics(Bench(OUT.read_bytes()))
    edges(Bench(OUT.read_bytes()))
    delayed_crossings(Bench(OUT.read_bytes()))
    performance()
