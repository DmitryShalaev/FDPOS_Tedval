"""Offline T10 metrology. Use --matrix to include a 246-point RAW8 calibration.

The oracle fits a sinusoid plus a DC term to the entire record by QR.
The instrument code sees either a synthesized Q6 pair or eight simulated
CSI banks. Nothing here opens a connection to an instrument.
"""

import argparse
import cmath
import math
import random
import struct
from typing import NamedTuple

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP

from plus.adc_test import CAL as ADC, configure
from plus.armtest import B, BASE, DATA, GEN, RET, SP, SYS, TOUCH
from plus.bode_precision_test import CAL, MISSING, Replay
from plus.csi_test import Analog
from plus.pack import PLUS_SHA, elfparts, sha
from plus.paths import BUILD, OUT

BINS = range(1_000_000, 50_000_001, 200_000)
TABLE_BYTES = 0xE20 + len(BINS) * 8
RAD = math.pi / 180


def db(h):
    return 20 * math.log10(abs(h))


def angle(h):
    return math.degrees(cmath.phase(h))


def fit(pair, hz):
    """Modified Gram-Schmidt on 1, cos(wt), sin(wt), no cycle selection."""
    n = len(pair["ch1"])
    w = math.tau * hz / pair["rate"]

    def inner(x, y):
        return math.fsum(a * b for a, b in zip(x, y))

    def center(x):
        mean = math.fsum(x) / n
        return [v - mean for v in x]

    c = center([math.cos(w * j) for j in range(n)])
    s = center([math.sin(w * j) for j in range(n)])
    norm = math.sqrt(inner(c, c))
    u = [x / norm for x in c]
    us = inner(u, s)
    v = [y - us * x for x, y in zip(u, s)]
    vv = inner(v, v)
    assert min(norm * norm, vv) > 0.1 * n

    def solve(k):
        y = center(pair[f"ch{k}"])
        yc, ys = inner(y, u), inner(y, v)
        b = ys / vv
        a = (yc - us * b) / norm
        quality = (yc * yc + ys * b) / inner(y, y)
        return complex(a, -b) * pair[f"scale{k}"], quality

    ref, qa = solve(1)
    out, qb = solve(2)
    return out / ref, min(qa, qb)


class Geometry(NamedTuple):
    tb: int
    step: int
    count: int
    grid: int
    adc: int
    advance: int


def geometry(hz):
    # The analyzer aims for eight periods across ten divisions, using
    # a rounded-up timebase from the 2, 5, 10 series. At 10..15 Hz the
    # slowest available setting limits the record to fewer periods.
    times = (v * 10**exp for exp in range(4, 11) for v in (2, 5, 10))
    for tb, ps in enumerate(times, 14):
        if 8 * (10**12 // hz) <= 10 * ps or tb == 33:
            break
    step = (1 if tb <= 17 else 2 if tb == 18 else 5 if tb == 19 else
            10 if tb == 20 else 25)
    samples = 950 * step
    grid = samples * 10**12 // (10 * ps)
    advance = {14: 4, 15: 2, 16: 1}.get(tb, 0)
    return Geometry(tb, step, (samples + 7) & ~7, grid, min(grid, 475_000_000), advance)


def model(hz, h, *, step=1, n=1013, rate=None, adc=None, noise=0, third=0, seed=7):
    """Voltages, differing ranges and offsets, non-integer observation time."""
    rng = random.Random(seed)
    rate = rate or 73.465 * hz * step
    out = dict(step=step, rate=rate, adc=rate if adc is None else adc)
    for k, (response, division, bias) in enumerate(((1, 0.2, 0.061), (h, 0.3, -0.084)), 1):
        scale = out[f"scale{k}"] = division / (63 * 64)
        zero = out[f"zero{k}"] = 16000
        data = out[f"ch{k}"] = []
        for i in range(n):
            t = math.tau * hz * i / rate + 0.173
            ac = (response * cmath.exp(1j * t)).real
            if k == 2:
                ac += third * abs(response) * math.cos(3 * t + 0.21)
            if noise:
                ac += noise * rng.gauss(0, 1)
            data.append(round(zero + (bias + 0.4 * ac) / scale))
        assert 64 <= min(data) <= max(data) < 32192
    return out


def circuits():
    f0 = 12_000
    for hz in (2400, 7541, f0, 20117, 57000):
        x = 1j * hz / f0
        yield hz, 1 / (1 + x)             # RC, voltage across C
        yield hz, x / (1 + x)             # RL, voltage across L
        yield hz, -0.64                    # Inversion
        yield hz, cmath.exp(-math.tau * 1j * hz * 33.2e-6)
    for q in (0.25, 1 / math.sqrt(2), 1, 3, 10, 50, 100):
        inductance = 0.001
        capacitance = 1 / ((math.tau * f0) ** 2 * inductance)
        resistance = math.tau * f0 * inductance / q
        a = 0.5 / q
        for sign in (-1, 0, 1):
            hz = f0 if not sign else round(f0 * (math.hypot(1, a) + sign * a))
            omega = math.tau * hz
            reactance = omega * inductance - 1 / (omega * capacitance)
            h = resistance / complex(resistance, reactance)
            if sign:
                assert abs(db(h) + 10 * math.log10(2)) < 0.05
            yield hz, h


def q6_response():
    rig, errors = Replay(), []
    for i, (hz, expected) in enumerate(circuits()):
        step = (1, 2, 5, 10, 25)[i % 5]
        row = model(hz, expected, step=step, n=1013 * step, noise=0.0007, seed=i)
        measured, quality = fit(row, hz)
        assert quality > 0.999 and abs(measured - expected) < 0.0002
        gain, phase = rig.point(hz, lambda *_: row)
        assert (gain, phase) != MISSING and rig.phi is not None, (hz, expected)
        delta = abs(gain - db(measured)), abs(math.remainder(rig.phi - angle(measured), 360))
        assert delta[0] < 0.004 and delta[1] < 0.04, (hz, expected, delta)
        assert abs(math.remainder(phase - angle(expected), 360)) < 0.55
        errors.append(delta)
    print("Q6 circuits and noisy fractional cycles", len(errors), "worst vs QR (dB, deg)",
          *(max(x) for x in zip(*errors)))


def autoranging():
    """Let the stock range selector see both overloads and weak first attempts."""
    rig = Replay()
    attempts, errors = [], []

    def next_repeat(*_):
        attempts.append([])

    pc = BASE + (rig.syms["take"] & ~1)
    rig.m.hook_add(UC_HOOK_CODE, next_repeat, begin=pc, end=pc)
    anchor = (1000, 0.4, 0.5, -35, 1, 1)
    sweep = [anchor, (10, 0.03, 0.5, 20, 1, 1), (39, 1.9, 0.3, -95, 1, 1),
             (40, 0.3, 2, 12, 1, 1), (50_000_000, 0.5, 0.5, -35, 1, 1),
             anchor, (999999, 0.08, 0.51, -35, 0, 1), (1000000, 0.5, 0.7, -35, 1, 0)]
    for cut in (1599998, 3999985, 7999937, 15999745, 39998401):
        sweep.extend((cut + d, 0.45, 0.5, -35, 2, 1) for d in (-1, 0))
    # Finally force a distinct range inside each of the three repeats.
    moving = [(hz, (0.4, 0.03, 1.9), 0.5, -35, 1, 1)
              for hz in (1000, 10, 40, 999999, 1000000, 50000000)]
    snapshots, captures = [], 0
    for args in [*sweep, *reversed(sweep), *moving]:
        hz, amplitude, ratio, phase, probe1, probe2 = args
        g = geometry(hz)
        # Keep the ranges left by the preceding point, change probes only.
        rig.w(SYS + 0x40, "B", probe1)
        rig.w(SYS + 0x104, "B", probe2)
        attempts.clear()
        changing = isinstance(amplitude, tuple)
        waves = [[math.cos(math.tau * i * hz / g.grid + 0.18 + k * math.radians(phase))
                  for i in range(g.count)] for k in (0, 1)]

        def capture(_, ranges):
            amp = amplitude[len(attempts) - 1] if changing else amplitude
            pair = dict(step=g.step, rate=g.grid, adc=g.adc)
            for k, scale_uv in enumerate(ranges):
                scale = pair[f"scale{k + 1}"] = scale_uv / (63 * 64 * 1e6)
                zero = pair[f"zero{k + 1}"] = 16000
                counts = amp * (ratio if k else 1) / scale
                pair[f"ch{k + 1}"] = [min(32192, max(0, round(zero + counts * x))) for x in waves[k]]
            attempts[-1].append((tuple(ranges), pair))
            return pair

        gain, measured = rig.point(hz, capture, lock=False)
        captures += len(rig.amps)
        assert len(attempts) == 3 and measured == phase and rig.phi is not None, args
        assert rig.r(SYS + 0x588, "B") == g.tb and rig.r(GEN + 0x2EFC, "I") == hz
        if changing:
            assert len({batch[-1][0] for batch in attempts}) == 3
        for batch in attempts:
            h, quality = fit(batch[-1][1], hz)
            assert quality > 0.999 and abs(h - ratio * cmath.exp(1j * math.radians(phase))) < 0.0002
        error = abs(gain - db(ratio)), abs(rig.phi - phase)
        assert error[0] < 0.003 and error[1] < 0.01, (args, error)
        errors.append(error)
        if args == anchor:
            snapshots.append((gain, measured, attempts[-1][-1][0]))
    assert len(snapshots) == 4 and len(set(snapshots)) == 1
    print("Forward/reverse, probe and range changes", len(errors), "points", captures,
          "captures, worst errors (dB, deg)", *(max(x) for x in zip(*errors)))


def phase_path():
    rig = Replay()
    # Fixed delay, increasing frequency, loss past +/-800, then restart.
    for i, target in enumerate((-120, -240, -360, -480, -600, -720, -840, -960)):
        hz = 1000 * (i + 1)
        row = model(hz, cmath.exp(-math.tau * 1j * hz / 3000))
        rig.source, rig.amps, rig.lock = lambda *_: row, [], True
        rig.run(rig.syms["take"] | 1, hz)
        rig.run(rig.syms["measure"] | 1, i)
        phase = rig.r(B + 0x7D68 + 2 * i, "h")
        assert phase == (-32768 if i == 6 else 120 if i == 7 else target), (i, phase)
        assert abs(rig.r(B + 0x3EE8 + 8 * i, "d")) < 0.001
    print("Signed phase unwrap, display range and restart after gap OK")


def reliability():
    rig = Replay()
    for hz, step in ((1000, 25), (500000, 10), (1000000, 5), (2000000, 2)):
        row = model(hz, 0.62, step=step, n=950 * step, rate=95 * step * hz)
        for k in ("ch1", "ch2"):
            data = row[k]
            pos = 378 * step + 1
            keep = data[pos]
            for sample in (0, 1, 63, 64, 32191, 32192, 65535):
                data[pos] = sample
                # The full-Q6 peak detector truncates to integer pixels.
                missing = rig.point(hz, lambda *_: row) == MISSING
                assert missing == (sample < 64 or sample >= 32192), (hz, k, sample)
            data[pos] = keep
    for adc in (0, 199_999_999, 200_000_000, 475_000_000):
        hz = 50_000_000
        row = model(hz, 0.66, n=952, rate=4_750_000_000, adc=adc)
        assert (rig.point(hz, lambda *_: row) == MISSING) == (adc < 4 * hz), adc
    for noise, third, good in ((0.09, 0, True), (0.2, 0, False),
                               (0, 0.18, True), (0, 0.23, False)):
        row = model(1000, 0.83, n=9500, rate=950000, step=10, noise=noise, third=third)
        assert (fit(row, 1000)[1] > 0.96) == good
        assert (rig.point(1000, lambda *_: row) != MISSING) == good
    print("Off-stride rails, independent ADC floor and AC-energy rejection OK")


def table_input(i, interpolated):
    hz = BINS[i]
    g = geometry(hz)
    h = (0.73 + 0.00052 * i) * cmath.exp(1j * RAD * (i % 23 - 13))
    # Distinct known corrections in the two saved tables. Legacy fixtures
    # had synthetically sampled the final pair on the ADC grid itself.
    if interpolated:
        h *= 1.09 * cmath.exp(-7j * RAD)
    return model(hz, h, n=g.count, rate=g.grid if interpolated else g.adc,
                 step=g.step, adc=g.adc)


def save_curve(interpolated):
    rig = Replay()
    rig.lock, rig.amps = True, []
    snapshots, predictions = [], []

    def capture(i, _):
        assert rig.r(GEN + 0x2EFC, "I") == BINS[i]
        row = table_input(i, interpolated)
        h, quality = fit(row, BINS[i])
        assert quality > 0.99999
        predictions.append(-round(angle(h)))
        return row

    def save(*_):
        assert len(rig.amps) == len(BINS)
        snapshots.append(bytes(rig.m.mem_read(CAL, TABLE_BYTES)))

    rig.source = capture
    rig.fake(0x43D54, save)
    rig.run(0x39EB8)
    assert len(snapshots) == 1
    table = snapshots[0]
    assert struct.unpack_from("<4I", table) == (BINS.start, BINS[-1], BINS.step, len(BINS))
    for i, (a, b) in enumerate(rig.amps):
        assert struct.unpack_from("<d", table, 0x4C0 + i * 8)[0] == b / a
        assert struct.unpack_from("<d", table, 0xE20 + i * 8)[0] == predictions[i]
    return table


def saved_curves():
    curves = [save_curve(grid) for grid in (False, True)]
    assert curves[0] != curves[1]
    for stored, table in enumerate(curves):
        for grid in (False, True):
            rig = Replay()
            rig.m.mem_write(CAL, table)
            for i, hz in enumerate(BINS):
                row = table_input(i, grid)
                gain, phase = rig.point(hz, lambda *_: row)
                coeff = struct.unpack_from("<d", table, 0x4C0 + i * 8)[0]
                correction = struct.unpack_from("<d", table, 0xE20 + i * 8)[0]
                assert abs(gain - rig.vpp_db(coeff)) < 1e-10
                assert phase == round(angle(fit(row, hz)[0]) + correction), (hz, phase)
                if stored == grid:
                    assert abs(gain) < 1e-10 and phase == 0
            assert bytes(rig.m.mem_read(CAL, TABLE_BYTES)) == table
            print("Saved curve", ("ADC", "Q6")[stored], "reloaded on",
                  ("ADC", "Q6")[grid], len(BINS), "frequencies OK")


class RawBode(Analog):
    """Drive eight simulated CSI banks through the real T10 acquisition code."""

    def __init__(self, shift=-0.3):
        image = OUT.read_bytes()
        assert sha(image) == PLUS_SHA
        super().__init__(image)
        _, self.syms = elfparts((BUILD / "bode.elf").read_bytes())
        self.shift, self.mask, self.tb = shift, 3, 19
        self.record, self.checked, self.clip = None, 0, None
        self.w(ADC, "16i", *([4096] * 8 + [0] * 8))
        for k in range(2):
            # Identical virtual front-ends, fixed linear RAW8 to Q6 gain.
            for slot in range(13):
                configure(self, slot, k, 2000, 4096, 0, 20, 250, 32, 6, 64, 503)
            self.w(SYS + 0x41 + 196 * k, "B", 6)
        self.w(TOUCH + 24, "B", 36)
        self.w(B + 0x47, "B", 1)
        self.w(B + 0x4C, "I", 1000)
        self.w(B + 0xAD08, "d", 1.0)
        self.w(0x42E42898, "6i", 50000000, 5000, 2500, 999, 3000, -3000)
        self.call(0x37B48)
        self.w(CAL + 0x4C0, "246d", *([1.0] * 246))
        self.w(CAL + 0xE20, "246d", *([0.0] * 246))
        self.w(SYS + 0x644, "H", 0)
        self.w(SYS + 0x86E, "HHBB", 1, 1, 0, 0)
        self.flags = [1] * 10000

    def payload(self, i, record, n):
        hz = self.r(GEN + 0x2EFC, "I")
        g = geometry(hz)
        if record != self.record:
            assert self.r(SYS + 0x588, "B") == g.tb
            assert self.r(SYS + 0x538, "Q") == g.adc * 1000
            self.record = record
            self.samples = []
            for ch in range(2):
                raw = bytearray(round(145 + 70 * math.sin(math.tau * j * hz / g.adc + ch * self.shift))
                                for j in range(4 * n))
                if ch and self.clip:
                    start, width = self.clip
                    raw[start:start + width] = bytes(width)
                self.samples.append(bytes(raw))
        # Dual-channel ADC order is 1,0,3,2 per group of four.
        return self.samples[i // 4][(i % 4) ^ 1::4]

    def raw(self, *_):
        # Hook immediately after linear calibration, before smoothing.
        for ch, samples in enumerate(self.samples):
            n = len(samples)
            assert self.r(SYS + 0x7BC, "I") == n
            ptr = self.r(SYS + 0x7B4 + 4 * ch, "I")
            observed = struct.unpack(f"<{n}H", self.m.mem_read(ptr, 2 * n))
            assert observed == tuple(max(0, v - 20) * 128 for v in samples)
        self.checked += 1

    def pair(self, hz):
        g = geometry(hz)
        assert self.r(GEN + 0x2EFC, "I") == hz
        assert self.r(SYS + 0x530, "Q") == g.grid * 1000
        assert self.r(SYS + 0x538, "Q") == g.adc * 1000
        assert self.r(SYS + 0x558, "I") == g.step
        assert self.r(SYS + 0x2B0, "I") == g.count
        row = dict(rate=g.grid)
        for k in range(2):
            ptr = DATA + 402000 * k
            row[f"ch{k + 1}"] = struct.unpack(f"<{g.count}H", self.m.mem_read(ptr, 2 * g.count))
            row[f"scale{k + 1}"] = self.r(SYS + 0x50 + 192 * k, "Q")
        return row

    def point(self, hz):
        previous = self.checked
        self.call(self.syms["take"] | 1, hz)
        pair = self.pair(hz)
        self.call(self.syms["measure"] | 1, 0)
        assert self.checked >= previous + 3 and len(self.banks) == self.checked * 8
        return pair, self.r(B + 0x3EE8, "d"), self.r(B + 0x7D68, "h")


def raw_path():
    rig = RawBode()
    for hz in (10, 1000, 100000, 500000, 1000000, 1599998, 4000000, 7999936,
               7999937, 10000000, 15999745, 20000000, 39998401, 50000000):
        row, gain, phase = rig.point(hz)
        h, quality = fit(row, hz)
        g = geometry(hz)
        # At 50 MHz the input phase is already quantized by a coherent
        # 9.5-sample RAW8 cycle. Separate that error from interpolation.
        raw = dict(rate=g.adc, ch1=rig.samples[0], ch2=rig.samples[1], scale1=1, scale2=1)
        input_angle = angle(fit(raw, hz)[0])
        assert abs(input_angle - math.degrees(rig.shift)) < 0.2
        expected = input_angle + 360 * hz * g.advance / g.grid
        assert quality > 0.999 and abs(angle(h) - expected) < 0.09, (hz, h, quality)
        assert abs(gain) < 0.03 and abs(phase - angle(h)) < 0.54, (hz, gain, phase)
        print(f"RAW8 {hz:8d} Hz, ADC/Q6 {g.adc}/{g.grid} Hz, {gain:+.5f} dB {phase:+d} deg")
    # The filtered record contains one clipped region that falls between
    # stride positions. The independent all-sample meter must still reject it.
    rig.clip = (12001, 256)
    row, gain, phase = rig.point(1000)
    assert min(row["ch2"]) == 0 < min(row["ch2"][::25])
    assert (gain, phase) == MISSING
    print("RAW8 off-stride overload rejected after filtering")


def raw_calibration():
    rig = RawBode(-0.06)
    snapshots, predictions = [], []

    def calibrating(cpu, pc, size, data):
        i = cpu.reg_read(UC_ARM_REG_R0)
        assert i == len(predictions)
        h, quality = fit(rig.pair(BINS[i]), BINS[i])
        assert quality > 0.999
        predictions.append((db(h), -angle(h)))

    def save(*_):
        assert len(predictions) == len(BINS)
        snapshots.append(bytes(rig.m.mem_read(CAL, TABLE_BYTES)))

    pc = BASE + (rig.syms["cal_point"] & ~1)
    rig.m.hook_add(UC_HOOK_CODE, calibrating, begin=pc, end=pc)
    rig.fake(0x43D54, save)
    for reg, value in ((UC_ARM_REG_R0, 0), (UC_ARM_REG_SP, SP), (UC_ARM_REG_LR, RET)):
        rig.m.reg_write(reg, value)
    rig.m.emu_start(BASE + 0x39EB8, RET, timeout=300_000_000, count=1_800_000_000)
    assert rig.m.reg_read(UC_ARM_REG_PC) == RET and len(snapshots) == 1
    assert rig.checked == len(BINS)
    table = snapshots[0]
    for i, (gain, delay) in enumerate(predictions):
        stored = struct.unpack_from("<d", table, 0x4C0 + i * 8)[0]
        phase = struct.unpack_from("<d", table, 0xE20 + i * 8)[0]
        assert abs(db(stored) - gain) < 0.05, (i, db(stored), gain)
        assert abs(phase - delay) < 0.58, (i, phase, delay)

    fresh = RawBode(rig.shift)
    fresh.m.mem_write(CAL, table)
    errors = []
    checks = (1000000, 1499999, 1500000, 1599997, 1599998, 1600000,
              3800000, 3899999, 3900000, 3999984, 3999985, 4000000,
              7800000, 7899999, 7900000, 7950000, 7999936, 7999937, 8000000,
              15800000, 15900000, 15999744, 15999745, 16000000,
              39800000, 39899999, 39900000, 39950000, 39998400, 39998401,
              40000000, 50000000)
    # Include the return trip and transitions in and out of calibration.
    for hz in (*checks, *reversed(checks), 999999, 1000000, 40, 10000000):
        _, gain, phase = fresh.point(hz)
        expected = 0 if hz >= 1000000 else round(math.degrees(rig.shift))
        assert abs(gain) < 0.03 and phase == expected, (hz, gain, phase)
        errors.append(abs(gain))
    assert bytes(fresh.m.mem_read(CAL, TABLE_BYTES)) == table
    print("RAW8 calibration, single save and", len(errors), "reload checks, worst dB", max(errors))


def compact_quality():
    """Test firmware transport choice against full-record least squares."""
    import numpy as np
    from plus.extend import PC, loadpart
    from plus.pc_usb_test import Bus

    b = Bus(OUT.read_bytes())
    _, symbols = loadpart("pc", PC)
    frame = symbols["result"] + 16
    snapshot = next(v for k, v in symbols.items() if k.startswith("snapshot"))
    b.w(symbols["compact"], "I", 1)
    rng = random.Random(310311)
    # First six geometries occur during ordinary sweeps. The remaining
    # four exercise the minimum block count, maximum stride and capacity.
    geometries = (
        (47500, 12, 10, 23752), (47500, 12, 39, 23752), (4750000, 12, 3900, 23752),
        (475000000, 12, 399999, 23752), (475000000, 5, 500000, 9504),
        (475000000, 3, 1550000, 4752), (128000, 2, 1000, 2049),
        (3200000, 50, 1000, 102399), (10000000, 50, 1000, 200999), (640000, 10, 1000, 19187),
    )
    compact = full = below = clean = 0
    worst = 1.0
    for rate, group, hz, n in geometries:
        idx = np.arange(n)
        t = math.tau * hz / rate * idx
        basis = np.column_stack((np.ones(n), np.sin(t), np.cos(t)))
        reference = np.round(16000 + 9800 * np.cos(t + .71))
        for k in range(60):
            phase = rng.uniform(-3.14, 3.14)
            detune = 1 if k < 30 else 1 + rng.uniform(-.019, .019)
            third = rng.uniform(0, .27) if k >= 12 and k % 3 else 0
            folded = rng.uniform(0, .27) if k >= 12 and k % 4 else 0
            amp = rng.choice([75, 150, 520, 1800, 4444, 8500])
            x = np.round(16000 + amp * (np.cos(t * detune + phase) +
                         third * np.cos(3 * t) + folded * np.cos(math.tau * idx / group - t)))
            assert x.min() > 0 and x.max() < 32192
            rows = (reference, x) if k % 2 else (x, reference)
            b.w(frame - 8, "I", hz)
            b.m.mem_write(frame, struct.pack("<IIIIQ", 123, 0, n, 1, rate * 1000))
            for ch, row in enumerate(rows):
                b.m.mem_write(DATA + ch * 0x62250, row.astype("<u2").tobytes())
            b.call(snapshot - BASE)
            count, step = struct.unpack("<II", b.m.mem_read(frame + 8, 8))
            assert step in (1, group) and count == n // step
            for ch, row in enumerate(rows):
                avg = row[:count * step].reshape(count, step).mean(axis=1)
                got = b.m.mem_read(0x43B00000 + ch * 0x64000, count * 2)
                assert got == np.floor(avg + .5).astype("<u2").tobytes()
            _, residual, *_ = np.linalg.lstsq(basis, x, rcond=None)
            fraction = float(1 - residual[0] / np.sum((x - x.mean()) ** 2))
            if step > 1:
                compact += 1
                worst = min(worst, fraction)
                assert fraction >= .96, (rate, group, hz, n, k, fraction)
            else:
                full += 1
            below += fraction < .96
            if k < 12:
                clean += 1
                assert step == group, (rate, group, hz, n, k)
    assert below > 0 and clean == 120 and compact + full == 600
    print("PC quality at nominal frequency", dict(compact=compact, full=full, below=below,
                                                   clean=clean, worst=worst))


def main():
    if not __debug__:
        raise SystemExit("Run without -O so that all numerical checks are active.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--matrix", action="store_true", help="include full RAW8 calibration")
    parser.add_argument("--compact", action="store_true", help="run only the 600 USB quality cases (NumPy)")
    options = parser.parse_args()
    if options.compact:
        if options.matrix:
            parser.error("Choose either --compact or --matrix.")
        compact_quality()
        return
    q6_response()
    autoranging()
    phase_path()
    reliability()
    saved_curves()
    raw_path()
    if options.matrix:
        raw_calibration()
    print("FREQUENCY REFERENCE PASS")


if __name__ == "__main__":
    main()
