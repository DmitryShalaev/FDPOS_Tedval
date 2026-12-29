"""Direct waveform calculations vs the native generator and the FPGA bus."""

from fractions import Fraction
import math
import struct

from plus.armtest import SYS
from plus.gen_signal_test import G, GEN, GATE, Generator, loadpart
from plus.paths import OUT

LIMITS = (50, 10, 5, 5, 5, 5, 10, 10, 3, 5, 3, 5, 5, 5, 3)
TABLE, LCD, RAW = GEN + 0xFB6, GEN + 14, GEN + 0x1F56
PHASE = {2: math.pi / 2, 4: 0.5, 5: 0.2, 6: 0.4}


def levels(kind, n, mid, span, duty, points, preview=False):
    """Use Python's libm for every sample. No oscillator recurrences."""
    u = [j / n for j in range(n)]
    t = [math.tau*x for x in u]
    if kind == 0:
        phi = 0 if preview else PHASE.get(n, 0)
        return [mid + span * math.sin(x + phi) for x in t]
    if kind == 1:
        high = (duty * n + 500) // 1000
        high = max(1, min(n - 1, high)) if preview else max(3, min(n - 3, high))
        return [mid+span]*high + [mid-span]*(n-high)
    if kind == 5:
        steps = points // 5 if 25 <= points < 50 else 10
        if points < 200 and points % steps > 5:
            steps += 1
        return [mid-span+(j*steps//n)*(2*span//(steps-1)) for j in range(n)]
    if kind == 13:
        return [mid] * n
    if kind == 2:
        split = n // 2
        y = [j/split if j < split else (n-j)/(n-split) for j in range(n)]
    elif kind in (3, 4):
        y = list(range(n))[::1 if kind == 3 else -1]
    elif kind == 6:
        y = [max(0, math.sin(x)) for x in t]
    elif kind == 7:
        y = [abs(math.sin(x/2)) for x in t]
    elif kind == 8:
        y = [math.exp(5.995 * i / (n - 1)) for i in range(n)]
    elif kind == 9:
        y = [x*x * math.sin(5 * math.tau * x) for x in u]
    elif kind == 10:
        y = [math.sqrt(min(j, n-j)) for j in range(n)]
    elif kind == 11:
        y = [sum(math.sin(k*x) for k in range(1, 6)) for x in t]
    elif kind == 12:
        y = [sum(a*math.sin(k*x+(k-1)*4.72) for k, a in enumerate((1, 1, 1, .7), 1)) for x in t]
    else:
        raise AssertionError(kind)
    low, high = min(y), max(y)
    return [mid - span + (v-low)*2*span/(high-low) for v in y]


def sequence(scope, address, n):
    return struct.unpack(f"<{n}H", scope.m.mem_read(address, 2*n))


def setup(t, kind, requested, amp=1000, off=0, duty=500):
    t.w(G - 2, "B", kind)
    t.w(G, "4i", requested, amp, off, duty)
    t.call(0x4CF34)
    t.call(0x4D1B4)
    t.call(0x4D880)
    f = min(LIMITS[kind]*1000000, requested)
    assert t.r(G, "I") == f
    n = min(2000, 125000000 // f) if f else 2000
    if kind == 0:
        for threshold, p in ((17, 6), (20, 5), (22, 4), (25, 2)):
            if f >= threshold*1000000:
                n = p
    assert t.r(G-6, "H") == n
    return n


def builtins(t):
    err = 0
    cases = 0
    for kind in range(14):
        tests = (1, 1907, 62500, 74121, 1000000, 3000000, 5000000, 10000000, 50000000)
        if not kind:
            tests += (16999999, 17000000, 19999999, 20000000, 21999999, 22000000, 24999999, 25000000)
        for f in tests:
            n = setup(t, kind, f)
            duty = t.r(G + 12, "I")
            for addr, k, mid, span in ((TABLE, n, 8192, 8000), (LCD, 112, 47, 47)):
                values = sequence(t, addr, k)
                expected = levels(kind, k, mid, span, duty, n, addr == LCD)
                delta = max(abs(a - b) for a, b in zip(values, expected))
                assert delta < 1.1, (kind, f, k, delta, min(values), max(values))
                assert mid-span <= min(values) and max(values) <= mid+span
                err = max(err, delta)
                cases += 1
            if kind == 2:
                assert abs(sum(sequence(t, TABLE, n))/n - 8192) < 0.51
        for amplitude in (0, 1, 9, 100, 1000, 5000):
            n = setup(t, kind, 1000, amplitude)
            span = t.r(G + 52, "I")
            values = sequence(t, TABLE, n)
            assert max(abs(x - 8192) for x in values) <= span <= 8191
            if amplitude == 0 or kind == 13:
                assert set(values) == {8192}
    for sign in (-1, 1):
        setup(t, 13, 1, 5000, sign * 2500)
        assert t.r(G+8, "i") == sign * 2500
        setup(t, 0, 1, 4999, sign * 2500)
        assert t.r(G+8, "i") == sign * 500
    print(cases, "DAC and preview tables vs direct equations, maximum code error", err)


def pwm(t):
    for f in (1, 1000, 67132, 111191, 1000000, 3000000, 10000000):
        for duty in (1, 2, 5, 10, 153, 241, 400, 500, 696, 990, 999):
            n = setup(t, 1, f, duty=duty)
            shown = t.r(G + 12, "I")
            words = sequence(t, TABLE, n)
            actual = sum(x > 8192 for x in words)
            assert 3 <= actual <= n - 3
            assert abs(shown - 1000*actual/n) <= 0.5
            assert abs(actual - max(3, min(n - 3, duty*n/1000))) <= 1
            t.call(0x4D880)
            assert t.r(G + 12, "I") == shown and sequence(t, TABLE, n) == words
    print("77 square wave settings, minimum clocks, rounded duty and stability OK")


def playback(t):
    values = [31000 if i == 377 else 15000 + i % 3 for i in range(946)]
    t.w(RAW, "946H", *values)
    for m, n in ((0, 1024), (1, 10), (67, 2000), (946, 946), (946, 79), (946, 2), (2001, 25)):
        t.w(G-6, "HHB", n, m, 14)
        t.w(G, "I", 450000)
        t.w(G+52, "I", 8000)
        guard = values[0] if n == 2000 else 0xBEEF
        t.w(TABLE + 2*n, "H", guard)
        t.call(0x4D880)
        assert t.r(TABLE + 2*n, "H") == guard
        actual = sequence(t, TABLE, n)
        if m not in range(2, 2001):
            assert set(actual) == {8192}
            continue
        lo, hi = min(values[:m]), max(values[:m])
        # Exact rational integration of piecewise constant source cells.
        if n <= m:
            sums = [0]*n
            for j, v in enumerate(values[:m]):
                for i in range(j*n//m, ((j+1)*n-1)//m+1):
                    sums[i] += v*(min((j+1)*n,(i+1)*m) - max(j*n,i*m))
            y = [Fraction(a, m) for a in sums]
            assert sum(y)/n == Fraction(sum(values[:m]), m)
        else:
            y = []
            for i in range(n):
                u = Fraction(i*(m-1), n-1)
                j = int(u)
                y.append(values[j] + (u - j) * (values[min(j + 1, m - 1)] - values[j]))
        expected = [192 + 16000*(hi-v)/(hi-lo) for v in y]
        delta = max(abs(a - b) for a, b in zip(actual, expected))
        assert delta <= Fraction(1, 2), (m, n, float(delta))
    for bad in (2001, 65535, 65536+100):
        t.w(SYS+0x3DA53C, "I", bad)
        t.w(RAW, "H", 0xCAFE)
        t.call(0x4D12C)
        assert t.r(G-4, "H") == 0 and t.r(RAW, "H") == 0xCAFE
    print("CAP endpoints, area of a one-word pulse, empty and oversized source OK")


def gpio(t):
    _, gate = loadpart("gate", GATE)
    t.w(gate["gen_enabled"], "I", 1)
    t.w(G-4, "H", 946)
    for kind in range(15):
        for hz in (1000, 50000000):
            t.commands.clear()
            t.w(G - 2, "B", kind)
            t.w(G, "4I", hz, 1000, 0, 500)
            t.call(0x4D18C)
            n, f = t.r(G-6, "H"), t.r(G, "I")
            assert 2 <= n <= 2000 and 0 < n*f <= 125000000
            assert t.r(G+68, "I") == n*f
            words = [int.from_bytes(c[1:], "big") for c in t.commands if c[0] == 0x40]
            assert [int.from_bytes(c[1:], "big") for c in t.commands if c[0] == 0x41] == [n-2]
            assert len(words) == n and tuple(words) == sequence(t, TABLE, n)
            assert 0 <= min(words) and max(words) < 16384
            assert (min(words) == max(words)) == (kind == 13)
    t.w(gate["gen_enabled"], "I", 0)
    t.w(G-2, "B", 1)
    t.w(G, "4I", 10000000, 1000, 0, 1)
    t.update()
    print("15 waveforms from native GEN to every FPGA DAC word and clock request OK")


if __name__ == "__main__":
    scope = Generator(OUT.read_bytes())
    scope.call(0x4D164)
    builtins(scope)
    pwm(scope)
    playback(scope)
    gpio(scope)
