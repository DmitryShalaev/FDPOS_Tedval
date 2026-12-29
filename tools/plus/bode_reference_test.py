"""Known-frequency sine fit and calibration tests, independent of the ARM estimator."""

import cmath
import math

from unicorn.arm_const import UC_ARM_REG_R1

from plus.armtest import B, GEN
from plus.bode_precision_test import CAL, MISSING, Replay, frame
from plus.lowfreq import LF
from plus.paths import OUT


def least_squares(row, hz):
    """Fit c*cos(w*t) + s*sin(w*t) + d to ALL banks, also the fractional cycles.

    Eliminate the offset by centering the columns, then solve the normal
    equations. No crossing detector, DFT bin, Goertzel or firmware limits.
    """
    n = len(row["ch1"])
    omega = math.tau * hz / row["rate"]

    def center(v):
        mean = math.fsum(v) / n
        return [x - mean for x in v]

    def dot(u, v):
        return math.fsum(x * y for x, y in zip(u, v))

    c = center([math.cos(omega * j) for j in range(n)])
    s = center([math.sin(omega * j) for j in range(n)])
    cc, cs, ss = dot(c, c), dot(c, s), dot(s, s)
    det = cc * ss - cs * cs
    assert det > 0.1 * n * n

    def fit(ch):
        y = center(row[f"ch{ch}"])
        cy, sy = dot(y, c), dot(y, s)
        return complex(cy * ss - sy * cs, cy * cs - sy * cc) * row[f"scale{ch}"] / det

    h = fit(2) / fit(1)
    return 20 * math.log10(abs(h)), math.degrees(cmath.phase(h))


def sweep_reference():
    scope = Replay()
    errors = []
    for i in range(72):
        hz = (17, 137, 12011, 350000, 999999, 30000000)[i % 6]
        step = (1, 2, 5)[(i // 3) % 3]
        period = (8.5, 10.37, 15.95, 31.32, 63.1, 97.7, 126.23, 154.7)[i // 9]
        if hz >= 1000000:
            step, period = 1, 9.5 + (i % 13) / 3
        row = frame(hz, (200000, 300000), dc=(0.16, -0.22), phi=(i * 43) % 357 - 178,
                    period=period, step=step, off=i * 0.371, noise=0.0007, seed=312 + i)
        db, phi = least_squares(row, hz)
        a, b = scope.point(hz, lambda *_: row)
        assert (a, b) != MISSING and scope.phi is not None, (i, hz, period)
        # Existing high-band tables correct the peak-to-peak ratio.
        if hz >= 1000000:
            db = scope.vpp_db()
        delta = abs(a - db), abs(math.remainder(scope.phi - phi, 360))
        assert delta[0] < 0.012 and delta[1] < 0.08, (i, delta)
        errors.append(delta)
    print("Bode vs full-record least squares (high-band gain vs Vpp),",
          len(errors), "triples, worst dB and degrees", *(max(x) for x in zip(*errors)))


def calibration():
    # Let the original timebase and channel selection determine actual geometry.
    setup = LF(OUT.read_bytes())
    for hz in range(1000000, 50000001, 200000):
        setup.run(0x3A044, hz)
    assert len(setup.records) == 246

    for fault in ("none", "clip", "wrong_rate", "harmonics", "missing", "abort"):
        scope = Replay()
        scope.lock, scope.amps, saves = True, [], []
        scope.fake(0x43D54, lambda *_: saves.append(len(scope.amps)))
        before = scope.m.mem_read(CAL + 0x4C0, 4800)
        expected = []

        def capture(i, gains):
            hz, _, step, n, rate = setup.records[i]
            assert hz == scope.r(GEN + 0x2EFC, "I") == 1000000 + 200000 * i
            phi = (-10, 23, -35, 7, -3, 10)[i % 6]
            # Fail after some good points. The existing live table must survive.
            bad = fault if i == 2 else "none"
            row = frame(hz, phi=phi, step=step, period=rate / (step * hz),
                        off=i * 0.71, dc=(0.1, -0.2), harmonic=0.42 if bad == "harmonics" else 0)
            for k in ("ch1", "ch2"):
                row[k] = row[k][:n]
                assert len(row[k]) == n
            if bad == "clip":
                assert step > 1
                row["ch2"][51 * step + 1] = 32192
            elif bad == "wrong_rate":
                row["rate"] *= 1.05
            elif bad == "missing":
                row["ch1"] = [16000] * n
            elif bad == "abort":
                scope.w(B + 0x47, "B", 0)
            if fault == "none":
                _, fit = least_squares(row, hz)
                assert abs(fit - phi) < 0.003
                expected.append(-round(fit))
            return row

        scope.source = capture
        scope.run(0x39EB8)
        if fault == "none":
            assert len(scope.amps) == 246 and saves == [246], (len(scope.amps), saves)
            for i, (a, b) in enumerate(scope.amps):
                assert scope.r(CAL + 0x4C0 + i * 8, "d") == b / a
                assert scope.r(CAL + 0xE20 + i * 8, "d") == expected[i]
        else:
            assert len(scope.amps) == 3 and not saves and not scope.r(B + 0x47, "B"), fault
            assert scope.m.mem_read(CAL + 0x4C0, 4800) == before
    print("All 246 ADC geometries, signed phase and all-or-nothing factory calibration OK")


def phase_spike():
    """Mask a gross isolated phase correction, never a DUT phase or its gain."""
    b, slot = Replay(), 218
    p, a = CAL + 0xE20, CAL + 0x4C0
    b.w(p + 8 * slot, "d", -154)
    b.w(a + 8 * slot, "d", 0.8)
    old = bytes(b.m.mem_read(CAL, 0xE20 + 246 * 8))
    hz = 44607935
    for f in (44499999, 44500000, hz, 44699999, 44700000):
        row = frame(f, period=475000000 / f, phi=2)
        db, value = b.point(f, lambda *_: row)
        in_bin = 44500000 <= f < 44700000
        assert value == (-32768 if in_bin else 2), (f, db, value)
        assert abs(db - b.vpp_db(0.8 if in_bin else 1)) < 0.001
        assert abs(b.phi - 2) < 0.02 and b.m.mem_read(CAL, len(old)) == old

    def lookup(f):
        b.m.reg_write(UC_ARM_REG_R1, f)
        b.run(b.syms["lookup"] | 1, CAL)
        return b.r(B + 0xAD08, "d"), b.r(B + 0xAD10, "d")

    b.w(B + 0xAD18, "B", 1)
    assert lookup(hz) == (1, 0) and b.m.mem_read(CAL, len(old)) == old
    b.w(B + 0xAD18, "B", 0)
    # A nonstandard/fractional calibration grid has no known timebase cuts.
    b.w(CAL, "4I", 1000000, 50000000, 250000, 197)
    b.w(p + 8 * 174, "d", -154)
    assert lookup(44500000) == (1, -154)
    b.w(CAL, "4I", 1000000, 50000000, 200000, 246)
    b.w(p, "246d", *([0] * 246))
    b.w(a + 8 * slot, "d", 1)
    for i in range(246):
        f = 1000000 + 200000 * i
        b.w(p + 8 * i, "d", 151)
        # Actual timebase changes at 1.6, 4, 8, 16, 40 MHz.
        edge = f in (1000000, 50000000) or any(t - 200000 <= f <= t for t in
                                               (1600000, 4000000, 8000000, 16000000, 40000000))
        assert lookup(f) == (1, 151 if edge else -32768), f
        b.w(p + 8 * i, "d", 0)
    for left, center, right, keep in (
        (-178, 179, 177, True), (179, 1, -179, False), (0, 120, 0, True),
        (0, 121, 0, False), (0, 155, 20, True), (0, -154, -154, True),
        (math.nan, -154, 0, True), (0, -154, 181, True), (math.inf, 154, 0, True),
    ):
        b.w(p + 8 * (slot - 1), "3d", left, center, right)
        assert lookup(hz) == (1, center if keep else -32768)
    b.w(p + 8 * (slot - 1), "3d", 0, 0, 0)
    for true_phase in (-152, 151, -179, 179):
        row = frame(hz, period=475000000 / hz, phi=true_phase)
        db, value = b.point(hz, lambda *_: row)
        assert value == true_phase and abs(db - b.vpp_db()) < 0.001

    # A phase gap must not blank gain, join the two flanks or allow the
    # cursor to display a phase interpolated through an invalid point.
    b.fake(0x38374, lambda *_: None)
    b.w(B, "4H", 70, 50, 88, 100)
    b.w(B + 0x45, "B", 0)
    b.w(B + 0x5C, "I", 4)
    b.w(B + 0x3EE8, "5d", 0, 0, 0, 0, 0)
    b.w(B + 0x7D68, "5h", 1, 2, -32768, 3, 4)
    b.w(B + 0x8D08, "3d", 6, 7, 1)
    b.run(b.syms["plot"] | 1)
    for x in range(88):
        assert (b.r(B + 0x9CC0 + 2 * x, "H") == 0) == (22 < x < 66), x
        assert b.r(B + 0x8D20 + 2 * x, "H") > 0
    b.w(B + 0xAC60, "B", 1)
    b.w(B + 0xAC64, "II", 44, 66)
    b.run(b.syms["cursors"] | 1)
    assert [b.r(B + 0xACA0 + i * 8, "d") for i in range(3)] == [-32768, 3, -32768]
    assert [b.r(B + 0xAC88 + i * 8, "d") for i in range(3)] == [0, 0, 0]
    print("Bode 246 bins, calibration outlier, true phase, gain, cursor and plot gap OK")


def rejection():
    b = Replay()
    hz = 1000000
    base = frame(hz, period=12.53, step=5)
    for k in ("ch1", "ch2"):
        for rail in (0, 32192, 65535):
            bad = {**base, k: base[k].copy()}
            bad[k][51 * 5 + 1] = rail
            assert b.point(hz, lambda *_: bad) == MISSING
            gain, phase = b.point(hz, lambda i, _: bad if i == 1 else base)
            assert abs(gain + 6.02) < 0.01 and phase == -35
    for gain, delay in ((0, 0), (math.inf, 0), (math.nan, 0), (1e-250, 0),
                        (1, math.nan), (1, math.inf), (1, 181), (1, -721)):
        b.w(CAL + 0x4C0, "d", gain)
        b.w(CAL + 0xE20, "d", delay)
        assert b.point(hz, lambda *_: base) == MISSING
        assert b.r(B + 0xAD08, "d") == -1 and b.r(B + 0xAD10, "d") == 0
    b.w(CAL + 0x4C0, "d", 1.0)
    b.w(CAL + 0xE20, "d", 0.0)
    for value in (0, 1, 245, 247, 301, 0xFFFFFFFF):
        b.w(CAL + 12, "I", value)
        assert b.point(hz, lambda *_: base) == MISSING
    b.w(CAL, "4I", hz, 50000000, 200000, 246)
    b.w(B + 0x7D68, "h", 145)
    b.source, b.amps = lambda *_: base, []
    b.run(b.syms["take"] | 1, hz)
    b.run(b.syms["measure"] | 1, 1)
    assert b.r(B + 0x7D6A, "h") == -32768 and abs(b.r(B + 0x3EF0, "d") + 6.02) < 0.01
    print("Off-stride clipping, damaged coefficients and exactly ambiguous 180 degrees OK")


def alias_rejection():
    # A digital stride is not an anti-alias filter. These tones alias
    # precisely to +f or -f only if the intervening Q6 samples are lost.
    scope = Replay()
    for hz, step in ((1000, 25), (500000, 10), (1000000, 5), (2000000, 2)):
        for ratio in ((94, 96) if step > 2 else (94,)):
            row = frame(hz, period=95, step=step, detune=ratio)
            assert hz * ratio < row["rate"] / 2
            assert least_squares(row, hz)[0] < -70
            assert scope.point(hz, lambda *_: row) == MISSING, (hz, step, ratio)
    print("Off-stride aliases rejected at 25, 10, 5 and 2 samples per group")


def detuned_reference():
    # The fixture contains equal-frequency sinusoids on both inputs,
    # offset together from the nominal generator setting.
    rig = Replay()
    errors = []
    for hz, step, count, rate in ((3900, 25, 23752, 4750000),
                                  (500000, 10, 9504, 475000000),
                                  (30000000, 1, 952, 1900000000)):
        for mismatch in (-0.019, 0.018, 0.025):
            actual = hz * (1 + mismatch)
            for phase in (-90, 45):
                row = frame(actual, period=rate / (step * actual), step=step, phi=phase)
                row["adc"] = min(rate, 475000000)
                for k in ("ch1", "ch2"):
                    row[k] = row[k][:count]
                gain, value = rig.point(hz, lambda *_: row)
                if mismatch > 0.02:
                    assert (gain, value) == MISSING
                    continue
                db, angle = least_squares(row, actual)
                assert rig.phi is not None
                if hz >= 1000000:
                    db = rig.vpp_db()
                delta = abs(gain - db), abs(math.remainder(rig.phi - angle, 360))
                assert delta[0] < 0.018 and delta[1] < 0.1, (hz, mismatch, phase, delta)
                errors.append(delta)
    print("Paired tone drift within the frequency gate, worst dB and degrees",
          *(max(x) for x in zip(*errors)))


if __name__ == "__main__":
    sweep_reference()
    calibration()
    phase_spike()
    rejection()
    alias_rejection()
    detuned_reference()
