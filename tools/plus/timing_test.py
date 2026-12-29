"""Exercise native F, T, T+/T- and duty counters on the installed ARM code.

Optional *-pairs.gz files are replayed at their stored (decimated) rate.
No hardware or archive is required for the deterministic test set.
"""

import gzip
import json
import math
import random
import statistics
import struct
import sys
from pathlib import Path

from plus.armtest import DATA, SYS
from plus.lowfreq import LF
from plus.measure_test import DISPLAY, INSTANT, LIMIT, MEASURE, instrument, read
from plus.pack import PLUS_SHA, sha
from plus.paths import ORIG, OUT

EMPTY = (0,) * 6


def record(t, samples, step=1, ticks=10**9, div=40, ch=0, trigger=250, ratio=10000, gate=0):
    """Feed the same 10-sample guard regions as the real capture window."""
    n = len(samples)
    assert 0 < step <= n <= 65515
    t.w(SYS + 0x7BC, "I", n + 20)
    t.w(SYS + 0x558, "II", step, ratio)
    t.w(SYS + 0x1C, "H", div)
    t.w(SYS + 0x590, "q", ticks)
    t.w(SYS + LIMIT + 2 * ch, "H", 1)
    t.w(SYS + 0x27E, "h", trigger)
    t.w(SYS + 0xB40 + 28 * ch, "I", gate)
    raw = struct.pack(f"<{n}H", *samples)
    t.m.mem_write(DATA + 0x80000 * ch, b"\xff" * 20 + raw + b"\xff" * 20)
    t.call(MEASURE, ch)
    values = read(t, INSTANT, ch)
    assert values == read(t, DISPLAY, ch)
    assert t.r(SYS + 0xB40 + 28 * ch, "I") == gate
    return values


def square(n, period, width, offset=0, hi=19200, lo=12800):
    return [hi if (i + offset) % period < width else lo for i in range(n)]


def full_energy(data, values):
    raw = [v - 16000 for v in data]
    factor = 10000 / 64
    assert abs(values[2] - factor * statistics.mean(raw)) <= 0.51
    rms = math.sqrt(sum(x * x for x in raw) / len(raw))
    assert abs(values[3] - factor * rms) <= 0.51


def examples(t):
    old = instrument(ORIG.read_bytes())
    for data, step, prev, expected in (
        (square(400, 4, 2), 1, (5000000, 6250), (10000000, 5000)),
        (square(400, 40, 1), 1, (994475, 745), (1000000, 250)),
        (square(120, 80, 40, 1), 2, (2000000, 5000), (1000000, 5000)),
        (square(121, 80, 40), 2, (0, 0), (1000000, 5000)),
    ):
        for m, target in ((old, prev), (t, expected)):
            r = record(m, data, step)
            assert (r[6], r[10]) == target, (r, target)
    rng = random.Random(35009)
    for i in range(500):
        p = rng.randint(2, 91)
        width = rng.randint(1, p - 1)
        step = rng.choice((1, 2, 5, 7, 10, 25, 50))
        n = max(4 * p, step + 1) + rng.randrange(step)
        ticks = rng.choice((5000, 200000, 10**9, 10**11, 5 * 10**13))
        div = rng.choice((40, 95))
        hi, lo = rng.choice(((19200, 12800), (65535, 32768), (65535, 0), (32768, 32767)))
        data = square(n, p, width, rng.randrange(p), hi, lo)
        f, period, up, down, pos, neg = record(t, data, step, ticks, div, i % 2, -1)[6:]
        assert abs(period - p * ticks / (step * div)) <= 0.51
        assert abs(up - width * ticks / (step * div)) <= 0.51
        assert abs(f - 10**15 * step * div / (ticks * p)) <= 0.51
        assert abs(pos - 10000 * width / p) <= 0.51
        assert up + down == period and pos + neg == 10000
    print("Short pulses, partial records and 500 interleaved timing fixtures OK")


def clock_rows(t, image):
    for active in ((1, 1), (1, 0), (0, 1)):
        m = LF(image)
        m.w(SYS + 0x3E, "B", active[0])
        m.w(SYS + 0x102, "B", active[1])
        for row in range(12, 43):
            m.run(0x3BE50, row)
            m.run(0x3E708)
            q6 = m.r(SYS + 0x530, "Q")
            adc = m.r(SYS + 0x538, "Q")
            step = m.r(SYS + 0x558, "I")
            ratio = m.r(SYS + 0x55C, "I")
            div = m.r(SYS + 0x1C, "H")
            ticks = m.r(SYS + 0x590, "Q")
            assert q6 * ticks == 10**15 * div * step
            assert ratio * adc == 10000 * q6
            boundary = 2 * ratio // 10000
            for period in (boundary - 1, boundary + 1):
                data = square(932, period, period // 2)
                r = record(t, data, step, ticks, div, ratio=ratio)
                if period < boundary:
                    assert r[6:] == EMPTY
                    full_energy(data, r)
                else:
                    assert abs(r[6] - q6 / period) <= 0.51
    print("Timebase rows 12..42 on one/two channels, physical Nyquist and full DC/RMS OK")


def noise(t):
    rng = random.Random(13509)
    for n, step in ((64, 1), (932, 1), (23732, 25), (65515, 50)):
        for a in (1, 2, 3, 32, 64, 128):
            data = [16000 + rng.randint(-a, a) for _ in range(n)]
            r = record(t, data, step)
            assert r[6:] == EMPTY
            full_energy(data, r)
        for amp in (16, 63, 128, 6400):
            p = n / 9.3
            data = [round(16000 + amp * math.sin(math.tau * j / p)) for j in range(n)]
            r = record(t, data, step)
            assert abs(r[7] * 40 * step / (p * 10**9) - 1) < 0.003, (n, amp, r)
            assert abs(r[10] - 5000) < 50
    for amp in (640, 1600, 3200, 6400):
        data = [round(16000 + (amp if i // 40 % 2 else 6400) * math.sin(math.tau * i / 40))
                for i in range(400)]
        r = record(t, data, gate=133)
        assert r[6:] == (1000000, 10**9, 500000000, 500000000, 5000, 5000)
        if amp in (640, 6400):
            assert (t.r(SYS + 0xB38, "I") >= 6) == (amp == 6400)
    # One rising edge with damped ringing and jitter is not a full period.
    for ticks, ratio in ((5000, 200000), (50000, 20000)):
        for ch in (0, 1):
            for _ in range(12):
                data = []
                for i in range(932):
                    x = (i - 466) * ticks / (95 * 7000)
                    ring = 0.12 * math.exp(-x) * math.sin(x * 5) if x > 0 else 0
                    data.append(round(16000 + 10080 * (math.tanh(x) + ring + rng.gauss(0, 0.015))))
                r = record(t, data, ticks=ticks, div=95, ratio=ratio, ch=ch)
                assert r[6:] == EMPTY
                full_energy(data, r)
    print("Noisy DC, weak sine, changing envelope, AutoSet and isolated edges OK")


def rail_ringing(t):
    """The 50% key can land on the overshoot of a single logic transition.

    Exercise both polarities and both trigger sources. A small packet near
    the rail is insufficient evidence of a period for the entire step.
    """
    for ch in (0, 1):
        t.w(SYS + 0x27C, "B", ch)
        for invert in (False, True):
            def run(samples, trigger=273):
                data = [32000 - v for v in samples] if invert else samples
                level = 500 - trigger if invert else trigger
                return data, record(t, data, 1, 10000, 95, ch, level, 200000)

            for decay, trigger in ((90, 267), (165, 273), (220, 273)):
                edge = [3840] * 465 + [
                    round(16950 + 1740 * math.exp(-i / decay) * math.sin(math.tau * i / 102))
                    for i in range(467)]
                data, r = run(edge, trigger)
                assert r[6:] == EMPTY, (ch, invert, decay, r)
                full_energy(data, r)
                assert abs(r[5] - (max(data) - min(data)) * (10000 / 64)) <= 1

            # A resolved periodic signal riding on the step for most of
            # the record, and a short train that returns to the other rail.
            tone = [3840] * 200 + [round(17472 + 850 * math.sin(math.tau * i / 95))
                                   for i in range(732)]
            _, r = run(tone)
            assert abs(r[6] / 1e11 - 1) < 0.001, r
            for width in (1, 50, 99):
                wave = square(300, 100, width, hi=18560, lo=3840)
                data, r = run([3840] * 250 + wave + [3840] * 382)
                assert r[6] == 95000000000, r
                assert r[10] == (100 - width if invert else width) * 100, r
            for level in (65, 280):
                wave = [round(16000 + 12500 * math.sin(math.tau * i / 100))
                        for i in range(932)]
                _, r = run(wave, level)
                assert r[6] == 95000000000, r
    t.w(SYS + 0x27C, "B", 0)
    print("Triggered ringing near either rail, full DC/RMS, short PWM trains and sustained tones OK")


def variable_width(t):
    """Count carrier cycles from the known clock, without detecting edges."""
    cases = 0
    for p, narrow in ((12, 1), (25, 4), (100, 20), (173, 46)):
        for period_count in (5, 6, 9):
            for start in range(0, p, max(1, p // 10)):
                for tail in (0, narrow + 1, p - narrow):
                    n = p * period_count + tail
                    base = [i % p < (p - narrow if (i // p) % 2 else narrow)
                            for i in range(start, start + n)]
                    # The carrier transitions are at multiples of p. Require a
                    # sample on each side, even at the boundaries of the record.
                    left = p - start
                    right = n - 1 - (start + n - 1) % p
                    for inv in (False, True):
                        data = [21760 if v != inv else 12800 for v in base]
                        step = (1, 2, 5, 10, 25)[cases % 5]
                        result = record(t, data, step, ch=cases % 2)
                        actual = result[6:]
                        f, period, up, down, pos, neg = actual
                        portion = data[left:right]
                        high = portion.count(21760) / len(portion)
                        exact = p * 1e9 / (step * 40)
                        assert abs(f - 1e15 / exact) <= .51, (p, start, n, inv, actual)
                        assert abs(period - exact) <= .51
                        assert abs(up - high * exact) <= .51
                        assert abs(pos - 10000 * high) <= .51
                        assert up + down == period and pos + neg == 10000
                        full_energy(portion, result)
                        cases += 1
    print(cases, "PWM carrier windows, variable widths, both polarities, DC and RMS OK")


def spikes(image):
    """Match the observed quiet-input level at 200 mV/div, 500 us/div."""
    t = instrument(image)
    t.w(SYS + 0x50, "Q", 200000)
    t.w(SYS + 0x20, "H", 63)
    factor = 200000 / (63 * 64)
    rng = random.Random(350)
    n = 47484
    for width in (1, 5, 20):
        # A few isolated outliers give 90 mVpp despite AC RMS of ~4 mV.
        x = [rng.gauss(0, 79 / math.sqrt(width)) for _ in range(n + width)]
        raw = [round(124 + sum(x[i:i + width])) for i in range(n)]
        raw[6], raw[n - 7] = -748, 1066
        data = [v + 16000 for v in raw]
        r = record(t, data, 50, 500000000, 95)
        assert r[:2] == (52877, -37103) and r[5] == 89980
        assert r[6:] == EMPTY
        assert abs(r[2] - factor * statistics.mean(raw)) <= 0.51
        assert abs(r[3] - factor * math.sqrt(sum(v * v for v in raw) / n)) <= 0.51
    for polarity in (1, -1):
        for pwm in (False, True):
            raw = [1066 if i % 100 < (99 if pwm and i // 100 % 2 else 1)
                   else -748 for i in range(n)]
            data = [16000 + polarity * v for v in raw]
            r = record(t, data, 50, 500000000, 95)
            assert r[6] == 95000000
            assert r[7] == r[8] + r[9] and r[10] + r[11] == 10000
            # The fixed edges at 100 .. 47400 enclose 473 full carrier
            # cycles. The alternating sequence contributes 237 long pulses
            # and 236 short ones, so the exact duty differs from 50%.
            high = (237 * 99 + 236) / 473 if pwm else 1
            if polarity < 0:
                high = 100 - high
            assert abs(r[10] - 100 * high) <= .51
            full = [v - 16000 for v in data[100:47400]]
            assert abs(r[2] - factor * statistics.mean(full)) <= .51
            assert abs(r[3] - factor * math.sqrt(statistics.mean(v*v for v in full))) <= .51
    print("Large irregular spikes, full-record DC/RMS, 1..99% PWM in both polarities OK")


def dpo(image):
    """Mix isolated edges and coherent ripple in a real 24-segment ARM group."""
    t = LF(image)
    t.w(SYS + 0x3E, "B", 1)
    t.w(SYS + 0x102, "B", 0)
    t.w(SYS + 0x54F, "B", 0)
    t.w(SYS + 0x27E, "H", 250)
    t.w(SYS + 0x27C, "B", 0)
    t.w(SYS + 0x60, "i", 250)
    t.w(SYS + 0x50, "Q", 200000)
    for index, missed, ripple in ((12, 4, 312240000), (13, 1, 401520000), (15, 1, 49560000)):
        t.run(0x3BE50, index)
        t.run(0x3E708)
        t.w(SYS + 0x570, "Q", 0)
        t.w(SYS + 0x29C, "hh", 0, 0)
        t.run(0x4003C)
        assert t.r(SYS + 0x550, "H") == 24 and t.r(SYS + 0x558, "I") == 1
        assert t.r(SYS + 0x7BC, "I") == 952
        start = t.r(SYS + 0x7B4, "I")
        assert start == 0x42C62AF4 + (51000 - 952)
        assert t.r(SYS + 0x7B8, "I") == start + 102000
        rate = t.r(SYS + 0x530, "Q") / 1000
        edge = [round(16000 + 10184 * math.tanh((j - 476) / (rate * 6.4e-9))) for j in range(952)]
        spurious = [round(5816 + 300 * math.sin(math.tau * j * ripple / rate)) for j in range(952)]
        wave = [round(16000 + 10000 * math.sin(math.tau * j * 100e6 / rate)) for j in range(952)]

        def group(rows, trigger=1, pan=0):
            t.w(SYS + 0x279, "B", trigger)
            t.w(SYS + 0x570, "Q", pan)
            t.w(SYS + 0x872, "BB", 0, 0)
            t.w(SYS + 0x86E, "HH", len(rows), len(rows))
            for samples in rows:
                t.m.mem_write(start, struct.pack("<952H", *samples))
                t.run(0x34058)
            assert t.r(SYS + 0x872, "B") == 1
            return read(t, DISPLAY, 0)

        assert group([edge] * 24)[6:] == EMPTY
        assert group([spurious])[6:] == EMPTY
        mixed = [spurious] * missed + [edge] * (24 - missed)
        for trigger in (0, 1):
            values = group(mixed, trigger)
            assert values[6:] == EMPTY and values[5] > 800000, (index, values)
        # With deliberate pan or an AUTO timeout retain midpoint fallback.
        assert group([spurious], 1, 1000000)[6] > 0
        assert group([spurious], 0)[6] > 0
        valid = group([wave] * 24)
        assert abs(valid[6] / 1e11 - 1) < 0.001 and valid[7] == valid[8] + valid[9]
        assert valid[10] + valid[11] == 10000
    print("DPO 24 segments, 5/10/50 ns/div, isolated edges, ripple, AUTO and real period OK")


def archive(t, path):
    errors = []
    with gzip.open(path, "rt", encoding="utf-8") as file:
        for line in file:
            row = json.loads(line)
            for k in (0, 1):
                ticks = round(95 * 10**12 / row["rate"])
                r = record(t, row[f"ch{k + 1}"][10:-10], 1, ticks, 95, k, -1)
                assert r[6] > 0
                errors.append(abs(r[6] / (row["hz"] * 1000) - 1) * 1e6)
    print(f"{Path(path).name}: {len(errors)} signals, absolute frequency delta vs GEN in ppm, "
          f"mean {statistics.mean(errors):.1f}, max {max(errors):.1f}")


if __name__ == "__main__":
    image = OUT.read_bytes()
    assert sha(image) == PLUS_SHA
    cpu = instrument(image)
    examples(cpu)
    clock_rows(cpu, image)
    variable_width(cpu)
    noise(cpu)
    rail_ringing(cpu)
    spikes(image)
    dpo(image)
    for name in sys.argv[1:]:
        archive(cpu, name)
    print("TIMING PASS")
