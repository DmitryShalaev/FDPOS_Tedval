"""Independent, file-only check of PA0/PA1 timing at a nominal 8 MHz HSE.

    python -B tools/stm32-pulse/verify_capture.py 10k-narrow path/to/capture
    python -B tools/stm32-pulse/verify_capture.py 1k-lag pulse.csv sweep-pairs.gz --json

No device access, Studio, firmware module or third-party packages are needed.
Input may be a bench directory or a list of FSE2, pulse.csv, sweep-pairs.gz,
DPW9 CSV/JSON, state.json, DHC3 or DPA9 files. The full report goes to stdout.
Only like edges have a common phase; positive delay means CH2 arrives later.
The sweep test checks complementary duty and common rises in each record.
It cannot establish the complete 6.4 s sweep trajectory from short records.
For mixed 10/50 Hz profiles, evaluate each period without a phase constraint.
Exit 0 = within the diagnostic limits, 1 = inconsistency, 2 = insufficient
evidence. The limits below are acceptance criteria for this fixture, not
instrument specifications or a traceable calibration of either oscillator.
"""
import argparse
import bisect
import csv
import gzip
import json
import math
from pathlib import Path
import statistics
import struct
import sys
import zlib

CLOCK = 8_000_000
U32 = (1 << 32) - 1
TRIGGER = ("sequence", "time_ms", "requested", "captured", "triggered", "displayed", "window_us")
# Independent timing oracle in HSE clocks. Store each *complete* period,
# including both timer wraps for Toggle, and the signed CH2 lag in clocks.
# For DC the period is zero and duty is a logical low or high.
PROFILES = {
    #                 periods           high fractions     rise lag
    "idle":          (0,       0,       0,    0,    None),
    "dc1":           (0,       0,       1,    0,    None),
    "dc2":           (0,       0,       0,    1,    None),
    "50":            (160000,  160000,  .5,   .5,   0),
    "100-asym":      (80000,   80000,   .1,   .9,   0),
    "953":           (8394,    8394,    .5,   .5,   0),
    "1k":            (8000,    8000,    .5,   .5,   0),
    "1k-asym":       (8000,    8000,    .25,  .75,  0),
    "1k-lag":        (8000,    8000,    .5,   .5,   2000),
    "10k":           (800,     800,     .5,   .5,   0),
    "10k-narrow":    (800,     800,     .01,  .99,  0),
    "10k-lag":       (800,     800,     .5,   .5,   200),
    "100k":          (80,      80,      .5,   .5,   0),
    "100k-asym":     (80,      80,      .25,  .75,  0),
    "100k-lead":     (80,      80,      .5,   .5,  -20),
    "1m":            (8,       8,       .5,   .5,   0),
    "1m-asym":       (8,       8,       .5,   .25,  0),
    "1k-low":        (8000,    0,       .5,   0,    None),
    "low-1k":        (0,       8000,    0,    .5,   None),
    "1k-high":       (8000,    0,       .5,   1,    None),
    "high-1k":       (0,       8000,    1,    .5,   None),
    "1m-low":        (8,       0,       .5,   0,    None),
    "low-1m":        (0,       8,       0,    .5,   None),
    "1m-50":         (8,       160000,  .5,   .5,   None),
    "50-1m":         (160000,  8,       .5,   .5,   None),
    "1k-50":         (8000,    160000,  .5,   .5,   None),
    "50-1k":         (160000,  8000,    .5,   .5,   None),
    "1k-sweep":      (8000,    8000,    None, None, 0),
    "single":        (0,       0,       None, None, None),
    "1m-toggle":     (8,       8,       .5,   .5,   0),
    "1m-inv1":       (8,       8,       .5,   .5,  -4),
    "1m-inv2":       (8,       8,       .5,   .5,   4),
    "10-1m":         (800000,  8,       .5,   .5,   None),
    "1m-10":         (8,       800000,  .5,   .5,   None),
    "10":            (800000,  800000,  .5,   .5,   0),
    "500k":          (16,      16,      .5,   .5,   0),
    "1m-3-5":        (8,       8,       .375, .625, 0),
    "1m-5-3":        (8,       8,       .625, .375, 0),
}


class Incomplete(ValueError):
    """Insufficient timing evidence, distinct from a measured failure."""


def require(ok, why):
    if not ok:
        raise ValueError(why)


def wrap(turns):
    return turns - math.floor(turns + .5)


def number(value):
    v = float(value)
    require(math.isfinite(v), "non-finite value")
    return v


def word(value):
    require(type(value) is int and 0 <= value <= U32, "invalid unsigned counter")
    return value


def reference(name):
    t1, t2, a, b, delta = PROFILES[name]
    result = {"profile": name, "clock_hz": CLOCK, "period_ticks": [t1, t2],
              "hz": [CLOCK / t if t else None for t in (t1, t2)],
              "duty_pct": [None if v is None else 100 * v for v in (a, b)]}
    if delta is not None:
        for edge, offset in [("rising", delta / t1),
                             ("falling", None if a is None else delta / t1 + b - a)]:
            if offset is not None:
                # Preserve the selected polarity's nominal sign at half
                # a cycle. Measurements can legitimately use either sign.
                turns = offset if abs(offset) == .5 and delta else wrap(offset)
                result[edge] = {"delay_s": turns * t1 / CLOCK,
                                "phase_deg": -360 * turns}
    if name == "single":
        result.update(width_s=[800 / CLOCK, 160 / CLOCK], rise_delay_s=640 / CLOCK)
    return result


def limits(hz, rate, cycles):
    # Allow 500 ppm combined clock offset, plus one sample across the fit.
    # Duty and edge lag use a 1.5-sample allowance with an analogue floor.
    points = rate / hz
    return {"ppm": 500 + 1e6 / (points * max(cycles, 1)),
            "duty_pp": max(.05, 150 / points),
            "phase_deg": max(.15, 540 / points)}


def where(row, level, up):
    """Fractional crossing positions, independent of the capture trigger."""
    out = []
    a = row[0]
    for i, b in enumerate(row):
        if ((a < level <= b) if up else (a > level >= b)):
            out.append(i - 1 + (level - a) / (b - a))
        a = b
    return out


def edge_counts(row, times, up, lo, hi, percent, opposite=()):
    """Use only the last entrance and first exit around the 50% event."""
    a = lo + percent * (hi - lo) / 100
    b = hi - percent * (hi - lo) / 100
    starts = where(row, a if up else b, up)
    ends = where(row, b if up else a, up)
    result = {"sparse": 0, "resolved": 0, "boundary": 0}
    for i, t in enumerate(times):
        j = bisect.bisect_right(starts, t) - 1
        k = bisect.bisect_left(ends, t)
        p = bisect.bisect_right(opposite, t)
        if (j < 0 or k == len(ends) or (i and starts[j] <= times[i - 1])
                or (i + 1 < len(times) and ends[k] >= times[i + 1])
                or (p and starts[j] <= opposite[p - 1])
                or (p < len(opposite) and ends[k] >= opposite[p])):
            result["boundary"] += 1
        else:
            result["sparse" if ends[k] - starts[j] < 5 else "resolved"] += 1
    return result


def slope(times):
    # Ordinary least-squares fit of event position against integer event ID.
    centre = (len(times) - 1) / 2
    return sum((i - centre) * v for i, v in enumerate(times)) * 12 / (
        len(times) * (len(times) ** 2 - 1))


def levels(row):
    # Interdecile span for ordinary duty cycles. Narrow pulses may leave
    # both deciles on the same rail. Compare against the outer 0.4% tails.
    data = sorted(row)
    n = len(data)
    lo, hi = data[n // 10], data[-1 - n // 10]
    a, b = data[n // 250], data[-1 - n // 250]
    if hi - lo < max(128, (b - a) / 2):
        lo, hi = a, b
    return lo, hi


def measure(row, rate, scale, zero, mode):
    """Return one measurement and the independent rising/falling time trains."""
    low, high = min(row), max(row)
    require(low > 0 and high < 503 * 64, "Q6 rail hit or clipping")
    if mode == "dc":
        return {"dc_v": (statistics.median(row) - zero) * scale,
                "span_v": (high - low) * scale}, None
    lo, hi = levels(row)
    if mode == "single" and hi - lo < .5 * (high - low):
        lo, hi = low, high
    require(hi - lo >= 128, "unresolved two-state signal")
    mid = (lo + hi) / 2
    rises, falls = where(row, mid, True), where(row, mid, False)
    out = {"levels_q6": [lo, hi], "rise_count": len(rises), "fall_count": len(falls),
           "edges": {f"{edge}{pct}": edge_counts(row, t, up, lo, hi, pct, falls if up else rises)
                     for edge, t, up in (("rise", rises, True), ("fall", falls, False))
                     for pct in (10, 20)}}
    if mode == "single":
        require(len(rises) == len(falls) == 1 and rises[0] < falls[0],
                "expected one complete high pulse")
        out["width_s"] = (falls[0] - rises[0]) / rate
        return out, (rises, falls)
    if min(len(rises), len(falls)) < 3:
        raise Incomplete("fewer than three like edges")
    periods = [slope(train) for train in (rises, falls)]
    period = periods[0] if mode == "sweep" else statistics.mean(periods)
    if period < 5:
        raise Incomplete("under-sampled period")
    for train in (rises, falls):
        require(all(abs(y - x - period) < max(2, period * .01)
                    for x, y in zip(train, train[1:])), "extra or missing edge")
    # Ignore partial pulses at either boundary. Use measured low widths as
    # well, because a fitted average period cannot bound the shortest low.
    def complete(starts, ends):
        return [ends[j] - t for t in starts if (j := bisect.bisect_right(ends, t)) < len(ends)]
    widths, gaps = complete(rises, falls), complete(falls, rises)
    require(len(widths) >= 2 and all(0 < w < period for w in widths), "incomplete high pulse")
    require(len(gaps) >= 2 and all(0 < w < period for w in gaps), "incomplete low pulse")
    duty = statistics.mean(widths) / period
    out.update(hz=rate / period, duty_pct=100 * duty, cycles=min(len(rises), len(falls)) - 1,
               min_state_samples=min(min(widths), min(gaps)),
               shortest_high=min(widths), shortest_low=min(gaps), pulses=len(widths)+len(gaps),
               width_range_pp=100 * (max(widths) - min(widths)) / period)
    return out, (rises, falls)


def alignment(trains, rate, hz):
    # Subtract a fitted common period. A partial first cycle may shift
    # either intercept by one period. The ambiguity at ±180° is circular.
    result = {}
    for kind, a, b in zip(("rising", "falling"), *trains):
        def intercept(t):
            return statistics.mean(t) * hz / rate - (len(t) - 1) / 2
        lag = wrap(intercept(b) - intercept(a))
        result[kind] = {"delay_s": lag / hz, "phase_deg": -360 * lag}
    return result


class Audit:
    def __init__(self, profile):
        self.ref = reference(profile)
        self.rows, self.health, self.triggers, self.frames = [], [], [], []
        self.errors, self.incomplete, self.notes = [], [], []
        self.identities, self.manifests, self.traces = set(), {}, {}
        self.comparisons = []
        self.source = ""
        self.previous = None

    def issue(self, message, bucket=None):
        target = self.errors if bucket is None else bucket
        target.append(f"{self.source}: {message}")

    def check(self, row):
        ref = self.ref
        rate = row["rate"]
        require(0 < rate <= 950_000_000, "invalid sample rate")
        bad = []
        for i, x in enumerate(row["channels"]):
            if x is None:
                continue
            prefix = f"CH{i+1} "
            nominal, duty = ref["hz"][i], ref["duty_pct"][i]
            if "error" in x:
                bad.append(prefix + x["error"])
                continue
            if ref["profile"] == "single":
                target = ref["width_s"][i]
                if abs(x["width_s"] - target) > 1.5 / rate + .0005 * target:
                    bad.append(prefix + "single width")
                continue
            if not nominal:
                if x["span_v"] > .5 or abs(x["dc_v"] - (3.3 if duty else 0)) > .5:
                    bad.append(prefix + "DC level")
                continue
            hz, measured = x["hz"], x["duty_pct"]
            require(0 < hz <= 1e9 and 0 < measured < 100 and x["cycles"] >= 1, "invalid period/duty")
            tol = x["tolerance"] = limits(nominal, rate, x["cycles"])
            x["ppm"] = 1e6 * (hz / nominal - 1)
            if abs(x["ppm"]) > tol["ppm"]:
                bad.append(prefix + "frequency")
            if duty is None:
                if not 10 - tol["duty_pp"] <= measured <= 90 + tol["duty_pp"]:
                    bad.append(prefix + "sweep duty")
            else:
                x["duty_error_pp"] = measured - duty
                # Relative to each measured period. A common oscillator
                # mismatch must not imitate a change of high time.
                x["high_bias_ns"] = x["duty_error_pp"] * 1e7 / hz
                if abs(x["duty_error_pp"]) > tol["duty_pp"]:
                    bad.append(prefix + "duty")
                if x.get("width_range_pp", 0) > 2 * tol["duty_pp"]:
                    bad.append(prefix + "width variation")
            if x.get("min_state_samples", rate / hz * min(measured, 100-measured) / 100) < 3:
                self.issue(row["id"] + " " + prefix + "state below 3 samples", self.incomplete)
        if ref["profile"] == "1k-sweep" and row.get("rising"):
            if abs(sum(x["duty_pct"] for x in row["channels"]) - 100) > 2 * limits(1000, rate, 1)["duty_pp"]:
                bad.append("non-complementary sweep")
        if "rise_delay_s" in row:
            if abs(row["rise_delay_s"] - ref["rise_delay_s"]) > 1.5/rate + .0005 * ref["rise_delay_s"]:
                bad.append("single rising lag")
            if abs(row["fall_delay_s"]) > 1.5/rate:
                bad.append("single falling lag")
        for edge in ("rising", "falling"):
            if edge not in ref or edge not in row:
                continue
            freq = ref["hz"][0]
            target, value = ref[edge], row[edge]
            phase, lag = value["phase_deg"], value["delay_s"]
            actual = statistics.mean(x["hz"] for x in row["channels"])
            tol = limits(freq, rate, 1)["phase_deg"]
            value["phase_error_deg"] = wrap((phase - target["phase_deg"]) / 360) * 360
            value["delay_error_s"] = wrap((lag - target["delay_s"]) * freq) / freq
            value["delay_limit_s"] = tol / (360 * freq) + .0005 * abs(target["delay_s"])
            if abs(phase) > 180.00001 or abs(value["phase_error_deg"]) > tol:
                bad.append(edge + " phase")
            if abs(lag) > .5 / actual + 1/rate or abs(value["delay_error_s"]) > value["delay_limit_s"]:
                bad.append(edge + " lag")
            if abs(wrap(phase / 360 + lag * actual) * 360) > .02:
                bad.append(edge + " phase/lag disagree")
        row["errors"] = bad
        if bad:
            self.issue(row["id"] + " " + ", ".join(bad))
        self.rows.append(row)

    def raw(self, label, rate, waves, scales, zeros):
        channels, trains = [], []
        require(0 < rate <= 950_000_000, "invalid sample rate")
        for k, row in enumerate(waves):
            try:
                hz = self.ref["hz"][k]
                if row is None:
                    raise Incomplete("channel disabled")
                require(2 <= len(row) <= 201000 and scales[k] > 0, "bad length or scale")
                mode = {"single": "single", "1k-sweep": "sweep"}.get(
                    self.ref["profile"], "pulse" if hz else "dc")
                if hz and rate / hz < 6:
                    raise Incomplete("alias or under-sampled period")
                if hz and (len(row) - 1) * hz < 2 * rate:
                    raise Incomplete("record shorter than two nominal periods")
                x, t = measure(row, rate, scales[k], zeros[k], mode)
            except Incomplete as e:
                self.issue(f"{label} CH{k+1} {e}", self.incomplete)
                x, t = None, None
            except ValueError as e:
                x, t = {"error": str(e)}, None
            channels.append(x)
            trains.append(t)
        result = dict(id=label, source=self.source, rate=rate, channels=channels)
        if all(trains):
            if self.ref["profile"] == "single":
                result["rise_delay_s"], result["fall_delay_s"] = (
                    (b[0] - a[0]) / rate for a, b in zip(*trains))
            elif "rising" in self.ref:
                align = alignment(trains, rate, statistics.mean(x["hz"] for x in channels))
                result.update({k: v for k, v in align.items() if k in self.ref})
        self.check(result)
        return result

    def fse(self, b):
        magic, size, crc, synthetic = struct.unpack_from("<4sIII", b)
        require(size == len(b) and zlib.crc32(b[12:]) == crc, "bad FSE length or CRC32")
        require(not synthetic, "synthetic input is not a hardware capture")
        if magic == b"FSE1":
            raise Incomplete("FSE1 preview has no full-depth samples")
        require(magic == b"FSE2" and b[16:20] == b"DME1" and b[160:164] == b"DSE1",
                "expected FSE2/DME1/DSE1")
        seq, frame = struct.unpack_from("<II", b, 164)
        (mhz, ps, n, g1, g2, z1, z2, ydiv, unit, mode, ch, mask, state, requested,
         captured, accepted, best) = struct.unpack_from("<QQIIIiiHH8B", b, 184)
        latched, kept = struct.unpack_from("<II", b, 232)
        clip, invalid = struct.unpack_from("<II", b, 256)
        saved, prev, _, index = struct.unpack_from("<IIIB", b, 272)
        require(seq and state & 4 and mask in (1, 2, 3) and ch < 2 and
                256 <= n <= 51000 and unit == 64 and ydiv and mhz and ps,
                "invalid frame or sampling parameters")
        require(2 <= requested <= 24 and 0 < captured <= requested and
                kept.bit_count() == accepted and not kept & ~latched and latched < 1 << captured,
                "inconsistent segment counts")
        require(not clip and not invalid, "clipped or invalid FSE segment")
        older = int(bool(saved) and (saved, prev) != (seq, frame))
        words = n * mask.bit_count()
        pos = 1056 + 1072 * (captured + bool(saved))
        require(captured * words <= 201000 and len(b) == pos + 2 * words * (captured + older),
                "bad FSE2 depth")
        if (len(b), crc) in self.identities:
            self.issue("duplicate FSE2 skipped", self.notes)
            return
        self.identities.add((len(b), crc))
        if captured < requested:
            self.issue(f"{requested-captured} missing FSE segments")
        self.frames.append(dict(source=self.source, sequence=seq, frame=frame, requested=requested,
                                captured=captured, accepted=accepted, misses=captured-accepted,
                                excluded_earlier=older, samples=n, rate=mhz/1000))
        for i in range(captured + bool(saved)):
            block = 1056 + i * 1072
            backup = i == captured
            ident = (saved, prev, index) if backup else (seq, frame, i)
            require(struct.unpack_from("<4sIIHH", b, block) == (b"DTR1", *ident, 256),
                    "DTR1 sequence/frame/index mismatch")
            desc = block + 16
            flags, *limits_q6 = struct.unpack_from("<5H", b, desc+2)
            if not backup:
                require(b[desc:desc+32] == b[288+32*i:320+32*i] and
                        flags & 3 == (latched >> i & 1) + 2 * (kept >> i & 1),
                        "inconsistent DTR1 flags or segment descriptor")
                if flags & 32:
                    self.issue(f"segment {i} pulse shorter than four samples", self.incomplete)
            elif not older:
                p = 1056 + 1072 * best
                require(index == best and b[p:p+1072] == b[block:block+1072],
                        "inconsistent saved segment copy")
                continue
            waves = [None, None]
            start = struct.unpack_from("<H", b, desc+28)[0]
            for k in range(2):
                if mask & (1 << k):
                    wave = waves[k] = struct.unpack_from(f"<{n}H", b, pos)
                    require((min(wave), max(wave)) == (limits_q6[k], limits_q6[k+2]),
                            "segment extrema disagree with samples")
                    require(wave[start:start+256] == struct.unpack_from("<256H", b, block+48+512*k),
                            "DTR1 preview disagrees with depth")
                    pos += n * 2
            if not backup:
                row = self.raw(f"FSE2 {seq}/{i}", mhz / 1000, waves,
                               [g / (unit * ydiv * 1e6) for g in (g1, g2)], [z1*unit, z2*unit])
                x = row["channels"][ch]
                if x and "pulses" in x:
                    # The DSE1 channel reports the minimum of each state,
                    # in 1/65536 sample units. Keep this comparison separate
                    # from TIM2 duty, which uses the mean complete high.
                    pulses, _, high, low = struct.unpack_from("<HHII", b, desc+12)
                    row["DSE1"] = dict(channel=ch+1, pulses=pulses,
                                      shortest_high=high / 65536, shortest_low=low / 65536)
                    if (pulses != x["pulses"] or abs(high / 65536 - x["shortest_high"]) > 1.5
                            or abs(low / 65536 - x["shortest_low"]) > 1.5):
                        row["errors"].append(f"CH{ch+1} DSE1 widths or pulse count")
                        self.issue(f"FSE2 {seq}/{i} DSE1 widths or count disagree with raw edges")


    def remember(self, path, kind, seq, rate, box):
        seen = self.traces.setdefault(path.parent, {}).setdefault(kind, {})
        require(1 <= box <= 50, "invalid boxcar")
        if seen:
            step = (seq - next(reversed(seen))) & U32
            require(0 < step < (1 << 31), f"{kind} duplicate or reversed sequence")
        require(seq not in seen, "duplicate sequence")
        seen[seq] = (rate, box)
        if box != 1:
            self.issue(f"{kind} {seq} averaged samples cannot rule out clipping", self.incomplete)

    def pairs(self, path):
        with gzip.open(path, "rb") as f:
            while line := f.readline(4 << 20):
                require(len(line) < 4 << 20, "oversize record")
                pair = json.loads(line)
                seq, rate, box = word(pair["sequence"]), number(pair["rate"]), word(pair["boxcar"])
                self.remember(path, "gz", seq, rate, box)
                waves = pair["ch1"], pair["ch2"]
                require(len(waves[0]) == len(waves[1]) and 16 <= len(waves[0]) <= 201000 // box
                        and all(type(q) is int for w in waves for q in w), "invalid Q6 arrays")
                self.raw(f"gz {seq}", rate, waves,
                         [number(pair[k]) for k in ("scale1", "scale2")],
                         [number(pair[k]) for k in ("zero1", "zero2")])

    def pulse(self, path, d):
        seq, rate = word(int(d["sequence"])), number(d["sample_rate_hz"])
        self.remember(path, "csv", seq, rate, int(d["boxcar"]))
        row = dict(id=f"csv {seq}", source=self.source, rate=rate, channels=[])
        edges = []
        for i, p in enumerate(("CH1_", "CH2_")):
            if self.ref["hz"][i] is None:
                self.issue("pulse.csv cannot validate single pulse or DC levels", self.incomplete)
                row["channels"].append(None)
                continue
            if d[p+"valid"] != "true":
                row["channels"].append({"error": d[p+"reason"] or "invalid measurement"})
                continue
            x = dict(hz=number(d[p+"hz"]), duty_pct=number(d[p+"duty"]), cycles=int(d[p+"cycles"]))
            high, low = number(d[p+"high_s"]), number(d[p+"low_s"])
            require(min(high, low) > 0 and abs((high+low)*x["hz"]-1) <= 1e-6 and
                    abs(high*x["hz"]*100-x["duty_pct"]) <= .0001, f"{seq} inconsistent width")
            if d[p+"reason"]:
                self.issue(f'{seq} {p}{d[p+"reason"]}', self.incomplete)
            edge = d.get(p+"timing_edge", "rising")
            require(edge in ("rising", "falling"), "bad edge name")
            edges.append(edge)
            row["channels"].append(x)
        if len(edges) == 2 and "rising" in self.ref:
            if edges[0] != edges[1] or edges[0] not in self.ref:
                self.issue(f"{seq} no applicable common edge", self.incomplete)
            elif int(d["matched"]) < 2 or not (d["delay_s"] and d["phase_deg"]):
                self.issue(f"{seq} missing phase/lag")
            else:
                row[edges[0]] = dict(delay_s=number(d["delay_s"]), phase_deg=number(d["phase_deg"]))
        elif "rising" not in self.ref and (d["phase_deg"] or d["delay_s"]):
            self.issue(f"{seq} phase reported for unrelated clocks")
        self.check(row)

    def pwm(self, seen, i, group, ps, mask, values):
        key = (i, group)
        if key in seen:
            require(seen[key] == values, f"inconsistent repeated DPW9 group {group}")
            return
        seen[key] = values
        require(i in (0, 1) and ps > 0 and mask & (1 << i), "invalid DPW9 configuration")
        # DPW9 carries time per division, not sample period. Physical ADC
        # samples per input (special row at 500 ns/div) bound resolution.
        rate = 380e6 if mask == 3 and ps == 500000 else min(950e6, 4750e12/ps) / mask.bit_count()
        f, period, high, low, pos, neg = values
        if not self.ref["hz"][i]:
            raise Incomplete("DPW9 does not identify DC levels or a single pulse")
        if (min(f, period, high, low, pos, neg) <= 0 or abs(high + low - period) > 1
                or pos + neg not in (9999, 10000)):
            x = {"error": "no valid period"}
        else:
            # One independent period is the conservative lower bound here.
            x = dict(hz=f / 1000, duty_pct=pos / 100, cycles=1)
            # Display groups can round both before and after averaging.
            # Allow two least significant units at each of the two scales.
            if (abs(f * period - 1e15) > 2 * (period + f) or
                    abs(pos * period - 10000 * high) > 2 * (period + 10000)):
                x["error"] = "inconsistent period or width"
        channels = [None, None]
        channels[i] = x
        self.check(dict(id=f"DPW9 {group}", source=self.source, rate=rate, channels=channels))

    def trigger(self, t, seen):
        if not t:
            return
        words = tuple(word(t[k]) for k in TRIGGER)
        if not any(words):
            self.issue("DPA9 has no recent capture", self.notes)
            return
        seq, _, n, taken, hits, shown, window = words
        require(seq and 2 <= n <= 24 and 1 <= taken <= n and hits <= taken
                and shown == (hits or taken) and window, "invalid DPA9")
        if seq in seen:
            require(seen[seq] == words, "inconsistent repeat DPA9")
            return
        seen[seq] = words
        self.triggers.append(dict(zip(TRIGGER, words), source=self.source,
                                  missing=n-taken, misses=taken-hits))
        if taken < n:
            self.issue(f"DPA9 {seq} missing {n-taken} requested segments")

    def dhc(self, h):
        if not h:
            return
        lanes = [word(x) for x in h["lanes"]]
        clocks = h["clocks"]
        require(len(lanes) == 8 and len(clocks) == 2 and h.get("lost", sum(lanes)) == sum(lanes),
                "bad DHC3 channels")
        errors = h["clock_faults"] if "clock_faults" in h else [c["errors"] for c in clocks]
        hz = [word(c["hz"] if isinstance(c, dict) else c) for c in clocks]
        jobs = h["jobs"]
        require(len(errors) == 2 and all(not n or 2605 <= n <= 200000000 for n in hz)
                and word(jobs["invalid"]) <= 0x7fff, "invalid DHC3 clocks or mask")
        counters = lanes + [word(h[k]) for k in ("recovered", "auto", "roll")] + [
            word(x) for x in errors] + [word(jobs[k]) for k in ("failures", "start", "ready")]
        entry = dict(source=self.source, lanes=lanes, lost=sum(lanes), recovered=h["recovered"],
                     auto=h["auto"], roll=h["roll"], clocks=hz, clock_faults=errors, jobs=jobs)
        if self.previous is None:
            if any(counters):
                self.issue("DHC3 initial counters nonzero, no earlier baseline", self.notes)
        else:
            change = [(x-y) & U32 for x, y in zip(counters, self.previous)]
            if max(change) >= (1 << 31):
                self.issue("DHC3 counters reset, loss delta unknown", self.incomplete)
            else:
                entry["delta"] = dict(lost=sum(change[:8]), lanes=change[:8], recovered=change[8],
                                      auto=change[9], roll=change[10], clocks=change[11:13],
                                      jobs=change[13:])
                if any(change[:8] + change[9:]):
                    self.issue(f'DHC3 counters increased {entry["delta"]}')
                elif change[8]:
                    self.issue(f"DHC3 recovered {change[8]}", self.notes)
        if jobs["invalid"]:
            self.issue(f'DHC3 invalid FPGA jobs 0x{jobs["invalid"]:04x}')
        self.previous = counters
        self.health.append(entry)

    def binary(self, b, seen):
        pos = 0
        while pos < len(b):
            if b[pos:pos+4] == b"DPA9":
                self.trigger(dict(zip(TRIGGER, struct.unpack_from("<7I", b, pos+4))), seen)
                pos += 32
            else:
                require(b[pos:pos+4] == b"DHC3", "unknown binary input")
                w = struct.unpack_from("<19I", b, pos+4)
                self.dhc(dict(lanes=w[:8], recovered=w[8], auto=w[9], roll=w[10],
                              clock_faults=w[11:13], clocks=w[13:15],
                              jobs=dict(zip(("failures", "start", "ready", "invalid"), w[15:]))))
                pos += 80

    def state(self, path, item, groups, seen):
        if isinstance(item, list):
            for entry in item:
                self.state(path, entry, groups, seen)
            return
        if item.get("mode") == "pulse":
            ids = [word(x["sequence"]) for x in item["points"]]
            self.manifests[path.parent] = ids
            require(not item["config"]["partial"] and item["captures"] == item["valid"] == len(ids)
                    and item.get("savedPairs", len(ids)) == len(ids), "incomplete pulse manifest")
            if item.get("savedPairs") and not (path.parent / "sweep-pairs.gz").is_file():
                self.issue("manifest names saved pairs but sweep-pairs.gz is missing")
        if isinstance(item.get("samples"), list):
            self.state(path, item["samples"], groups, seen)
        if isinstance(item.get("status"), dict):
            self.state(path, item["status"], groups, seen)
        if "rows" in item:
            require(len(item["rows"]) == 2, "expected two DPW9 channels")
            for k, row in enumerate(item["rows"]):
                if row is not None:
                    self.pwm(groups, k, row[0], item["ps"], item["flags"] & 3, row[12:18])
        self.trigger(item if "triggered" in item else item.get("trigger"), seen)
        self.dhc(item if "lanes" in item else item.get("health"))


    def read(self, path):
        self.source = str(path)
        self.previous = None
        seen, groups = {}, {}
        try:
            require(path.is_file() and path.stat().st_size, "missing or empty file")
            suffix = path.suffix.lower()
            if suffix == ".gz":
                self.pairs(path)
            elif suffix == ".csv":
                with path.open("r", encoding="utf-8-sig", newline="") as f:
                    pulse = ";" in f.readline()
                    f.seek(0)
                    count = 0
                    for d in csv.DictReader(f, delimiter=";" if pulse else ","):
                        if pulse:
                            self.pulse(path, d)
                        elif "triggered" in d:
                            self.trigger({k: int(d[k]) for k in TRIGGER}, seen)
                        else:
                            cols = ("frequency_mHz", "period_ps", "high_ps", "low_ps",
                                    "positive_0.01pct", "negative_0.01pct")
                            self.pwm(groups, int(d["channel"])-1, int(d["group_frame"]),
                                     int(d["ps_div"]), int(d["enabled_mask"]), [int(d[k]) for k in cols])
                        count += 1
                    require(count, "CSV contains no measurements")
            elif suffix == ".json":
                self.state(path, json.loads(path.read_text(encoding="utf-8-sig")), groups, seen)
            elif suffix == ".fse":
                self.fse(path.read_bytes())
            else:
                self.binary(path.read_bytes(), seen)
        except Incomplete as e:
            self.issue(str(e), self.incomplete)
        except (ValueError, KeyError, TypeError, IndexError, AttributeError, ArithmeticError,
                OSError, EOFError, struct.error, csv.Error, zlib.error) as e:
            self.issue(f"invalid capture ({e})")

    def compare_pairs(self):
        # Both views have identical sample clocks, so their comparison has
        # no 500 ppm clock term. Allow one sample over each fit or pulse.
        index = {(Path(r["source"]).parent, r["id"]): r for r in self.rows}
        for (folder, label), export in index.items():
            if not label.startswith("csv "):
                continue
            raw = index.get((folder, "gz " + label[4:]))
            if not raw or raw["errors"] or export["errors"]:
                continue
            diff = dict(source=str(folder), sequence=int(label[4:]))
            self.source = str(folder)
            for i, (x, y) in enumerate(zip(raw["channels"], export["channels"])):
                if not x or not y or "hz" not in x:
                    continue
                points = raw["rate"] / x["hz"]
                frequency = abs(y["hz"] / x["hz"] - 1) * 1e6
                duty = abs(y["duty_pct"] - x["duty_pct"])
                diff[f"CH{i+1}"] = dict(ppm=frequency, duty_pp=duty)
                if (frequency > 1e6 / (points * min(x["cycles"], y["cycles"]))
                        or duty > 100 / points):
                    self.issue(f"{label} CH{i+1} differs from raw period or duty")
            for key in ("rising", "falling"):
                if key in export and key in raw:
                    delta = export[key]["phase_deg"] - raw[key]["phase_deg"]
                    diff["phase_deg"] = abs(360 * wrap(delta / 360))
                    if diff["phase_deg"] > 360 * raw["channels"][0]["hz"] / raw["rate"]:
                        self.issue(f"{label} {key} phase differs from raw")
            self.comparisons.append(diff)

    def report(self):
        self.compare_pairs()
        for folder, sets in self.traces.items():
            self.source = str(folder)
            if set(sets) == {"csv", "gz"} and sets["csv"] != sets["gz"]:
                self.issue("pulse.csv and gzip sequences, rates or boxcars differ")
            if folder in self.manifests and any(list(s) != self.manifests[folder] for s in sets.values()):
                self.issue("pulse manifest and saved sequence list differ")
        summary = {}
        for row in self.rows:
            kind = row["id"].split()[0]
            s = summary.setdefault(kind, dict(records=0, failed=0, phase_checks=0, channels=[0, 0],
                                              failed_channels=[0, 0], edges={}))
            s["records"] += 1
            s["failed"] += bool(row["errors"])
            for i, x in enumerate(row["channels"]):
                if not x:
                    continue
                s["channels"][i] += 1
                s["failed_channels"][i] += any(err.startswith(f"CH{i+1} ") for err in row["errors"])
                for key in ("ppm", "duty_error_pp"):
                    if key in x:
                        s[key] = max(s.get(key, 0), abs(x[key]))
                for edge, counts in x.get("edges", {}).items():
                    totals = s["edges"].setdefault(edge, dict.fromkeys(counts, 0))
                    for key, n in counts.items():
                        totals[key] += n
            for edge in ("rising", "falling"):
                if edge in row:
                    s["phase_checks"] += 1
                    for key in ("phase_error_deg", "delay_error_s"):
                        s[key] = max(s.get(key, 0), abs(row[edge][key]))
        if not summary:
            self.incomplete.append("no timing records")
        if "rising" in self.ref and not any(s["phase_checks"] for s in summary.values()):
            self.incomplete.append("no paired phase/lag measurements")
        if not any(s["edges"] for s in summary.values()) and any(self.ref["hz"]):
            self.notes.append("no raw edge coverage, capture boundaries unknown")
        if not self.health:
            self.notes.append("no DHC3 data, transport loss unknown")
        elif not any("delta" in h for h in self.health):
            self.notes.append("DHC3 absolute snapshot only, no within-file delta")
        if not self.triggers:
            self.notes.append("no DPA9 reports")
        code = 1 if self.errors else 2 if self.incomplete else 0
        return dict(status=["PASS", "FAIL", "INCOMPLETE"][code], code=code, reference=self.ref,
                    summary=summary, frames=self.frames, health=self.health, triggers=self.triggers,
                    csv_vs_raw=self.comparisons,
                    errors=self.errors, incomplete=self.incomplete, notes=self.notes, rows=self.rows)


def verify(profile, paths):
    audit = Audit(profile)
    for path in map(Path, paths):
        if path.is_dir():
            for child in sorted(path.iterdir()):
                if child.suffix.lower() in (".fse", ".dhc3", ".dpa9") or child.name.lower() in (
                        "pulse.csv", "sweep-pairs.gz", "result.json", "state.json", "health.json",
                        "trigger.json", "trigger.csv", "health.bin", "trigger.bin"):
                    audit.read(child)
        else:
            audit.read(path)
    return audit.report()


def display(r):
    ref = r["reference"]
    print(f'{r["status"]} {ref["profile"]}  {ref["hz"]} Hz  {ref["duty_pct"]} %')
    if r["csv_vs_raw"]:
        print(f'  directly compared CSV and raw records {len(r["csv_vs_raw"])}')
    for kind, s in r["summary"].items():
        print(f'  {kind}  records {s["records"]}  failed {s["failed"]}  '
              f'CH1/CH2 failures {s["failed_channels"]}  phase checks {s["phase_checks"]}')
        keys = [("ppm", "ppm", 1), ("duty_error_pp", "pp", 1), ("phase_error_deg", "deg", 1),
                ("delay_error_s", "ns", 1e9)]
        maxima = [f"{s[k]*scale:.6g} {unit}" for k, unit, scale in keys if k in s]
        if maxima:
            print("    max absolute errors  " + "  ".join(maxima))
        for i in range(2):
            xs = [row["channels"][i] for row in r["rows"] if row["id"].startswith(kind)]
            valid = [x for x in xs if x and "hz" in x]
            if valid:
                frequency = statistics.median(x["hz"] for x in valid)
                duty = statistics.median(x["duty_pct"] for x in valid)
                bias = [x["high_bias_ns"] for x in valid if "high_bias_ns" in x]
                suffix = f"  high bias {statistics.median(bias):+.5g} ns" if bias else ""
                print(f"    CH{i+1} median  {frequency:.9g} Hz  {duty:.6g} %{suffix}")
        for name, stats in s["edges"].items():
            print(f'    {name}  <5 intervals {stats["sparse"]}  resolved {stats["resolved"]}  '
                  f'incomplete {stats["boundary"]}')
    for f in r["frames"]:
        print(f'  FSE2 {f["sequence"]}  segments {f["captured"]}/{f["requested"]}  '
              f'not accepted {f["misses"]}  excluded earlier {f["excluded_earlier"]}')
    for h in r["health"]:
        print(f'  DHC3  lost {h["lost"]}  recovered {h["recovered"]}  Auto {h["auto"]}  '
              f'Roll {h["roll"]}  new losses {h.get("delta", {}).get("lost", "?")}')
    if r["triggers"]:
        print(f'  DPA9  reports {len(r["triggers"])}  missing segments '
              f'{sum(t["missing"] for t in r["triggers"])}  '
              f'without trigger {sum(t["misses"] for t in r["triggers"])}')
    for group in ("errors", "incomplete", "notes"):
        for problem in r[group][:5]:
            print(f"  {group}  {problem}")
        if len(r[group]) > 5:
            print(f'  {len(r[group])-5} more {group} in --json')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("profile", choices=PROFILES)
    parser.add_argument("paths", nargs="+", type=Path, help="directories or files from one generator setting")
    parser.add_argument("--json", action="store_true", help="full structured report to stdout")
    args = parser.parse_args()
    result = verify(args.profile, args.paths)
    if args.json:
        print(json.dumps(result, allow_nan=False, indent=2))
    else:
        display(result)
    return result["code"]


if __name__ == "__main__":
    sys.exit(main())
