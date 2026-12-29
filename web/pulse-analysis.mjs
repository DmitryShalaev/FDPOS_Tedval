// Timing from simultaneous Q6 records. Use the actual post-decimation rate.
// This is an edge measurement. The nominal Hz requested for acquisition
// never participates in interpolation, duty cycle or channel alignment.
// Exact integer order statistics. The escape codes at either rail are
// tested on every sample, before trimming the tails for level estimation.
function pulseLevels(raw, counts) {
  const n = raw.length, tail = Math.max(1, Math.floor(n / 1000));
  if (!counts) {
    const sorted = raw.slice().sort();
    if (!sorted[0] || sorted[n - 1] > 32191) return null;
    const split = (sorted[tail] + sorted[n - 1 - tail]) * 0.5;
    let m = 0;
    while (m < n && sorted[m] <= split) ++m;
    return { m, lo: sorted[m >> 1], hi: sorted[(m + n) >> 1] };
  }
  counts.fill(0);
  let min = 32191, max = 1;
  for (let i = 0; i < n; ++i) {
    const x = raw[i];
    if (!x || x > 32191) return null;
    ++counts[x];
    if (x < min) min = x;
    if (x > max) max = x;
  }
  // Cumulative counts let one binary search select any zero-based rank,
  // including either side of a run of equal samples at the split.
  for (let x = min + 1; x <= max; ++x) counts[x] += counts[x - 1];
  function select(index) {
    let a = min, b = max;
    while (a < b) {
      const mid = (a + b) >> 1;
      if (counts[mid] <= index) a = mid + 1;
      else b = mid;
    }
    return a;
  }
  const m = counts[(select(tail) + select(n - 1 - tail)) >> 1];
  return { m, lo: select(m >> 1), hi: select((m + n) >> 1) };
}

function input(raw, rate, zero, scale, counts, fraction = .5, levels = pulseLevels(raw, counts)) {
  const n = raw.length;
  const fail = reason => ({ valid: false, reason });
  if (!levels) return fail("clipping");
  const { m, lo, hi } = levels;
  if (m < 3 || n - m < 3) return fail("no-levels");
  const span = hi - lo;
  if (span < 256) return fail("low-signal");
  // Keep the 35/65% state machine fixed. Only the interpolated crossing
  // time inside that band moves, so every row uses the same transitions.
  const center = (lo + hi) / 2, lower = center - span * 0.15, upper = center + span * 0.15;
  const mid = lo + span * fraction;
  let state = 0, pending = null, low = 0, high = 0;
  const rises = [], falls = [];
  for (let i = 0; i < n; ++i) {
    const x = raw[i];
    low += Math.abs(x - lo) < 0.12 * span;
    high += Math.abs(x - hi) < 0.12 * span;
    const next = x <= lower ? -1 : x >= upper ? 1 : 0;
    if (!state) {
      state = next;
      continue;
    }
    const a = raw[i - 1];
    if (state < 0 ? x >= mid && a < mid : x <= mid && a > mid)
      pending = i - (x - mid) / (x - a);
    if (next === state) pending = null;
    if (next === -state) {
      if (pending === null) return fail("ambiguous-edge");
      (next > 0 ? rises : falls).push(pending);
      state = next;
      pending = null;
    }
  }
  const plateau = low + high >= 0.72 * n && low >= 0.60 * m && high >= 0.60 * (n - m) && low >= 3 && high >= 3;
  return { rises, falls, plateau, rate, levels, low_v: (lo - zero) * scale, high_v: (hi - zero) * scale };
}

function measure(ch, falling) {
  const fail = reason => ({ valid: false, reason });
  if (ch.reason) return ch;
  const { rises, falls, rate, low_v, high_v } = ch;
  const times = falling ? falls : rises, other = falling ? rises : falls;
  if (times.length < 3) return fail("short-record");
  if (!ch.plateau) return fail("no-plateau");
  const cycles = times.length - 1;
  // Subtracting fractional crossings at different sample indices can
  // shorten an exact interval by a few ulps. Bound the error in sample
  // units by the last edge, independent of the requested frequency.
  const roundoff = 2 * Number.EPSILON * (times[cycles] + 1);
  const elapsed = times[cycles] - times[0];
  const complete = Math.abs(elapsed - 8 * cycles) <= roundoff ? 8 * cycles : elapsed;
  const period = complete / cycles;
  let narrowest = Infinity, widest = 0;
  let jitter = 0, sum = 0, shortest = Infinity;
  for (let i = 0, j = +(other[0] < times[0]); i < cycles; ++i, ++j) {
    const dt = times[i + 1] - times[i];
    // T+ always describes the high level, even for a fall-to-fall period.
    const width = falling ? times[i + 1] - other[j] : other[j] - times[i];
    if (!(width > 0 && width < dt)) return fail("edge-order");
    shortest = Math.min(shortest, width, dt - width);
    narrowest = Math.min(narrowest, width);
    widest = Math.max(widest, width);
    jitter = Math.max(jitter, Math.abs(dt - period));
    sum += width;
  }
  if (period < 8 || jitter > Math.max(1.5, 0.03 * period) + roundoff) return fail("unstable-period");
  const highTicks = sum / cycles;
  if (shortest < 1.5 - roundoff) return fail("unresolved-pulse");
  const spread = Math.max(widest - highTicks, highTicks - narrowest);
  return {
    valid: true, reason: shortest < 4 - roundoff ? "few-samples" : "",
    cycles, hz: rate / period, duty: 100 * sum / complete,
    high_s: highTicks / rate, low_s: (period - highTicks) / rate,
    low_v, high_v, periodDeviation_s: jitter <= roundoff ? 0 : jitter / rate,
    widthDeviation_s: spread <= roundoff ? 0 : spread / rate, times
  };
}

function thresholdRows(pair, k, signal, reference) {
  if (!reference.valid) return { rows: [], reason: reference.reason, spread_s: null };
  const { low_v, high_v, levels } = signal;
  const falling = reference.edge === "falling";
  const rows = [40, 50, 60].map(percent => {
    const fraction = percent / 100;
    const volts = low_v + (high_v - low_v) * fraction;
    const m = percent === 50 ? reference : measure(input(pair["ch" + k], pair.rate,
      pair["zero" + k], pair["scale" + k], null, fraction, levels), falling);
    if (!m.valid || m.cycles !== reference.cycles)
      return { percent, volts, reason: m.reason || "edge-order", high_s: null, duty: null };
    return { percent, volts, reason: m.reason, high_s: m.high_s, duty: m.duty };
  });
  const spread_s = rows.every(r => r.high_s !== null) ? rows[0].high_s - rows[2].high_s : null;
  return { rows, spread_s, cycles: reference.cycles, edge: falling ? "falling" : "rising" };
}

function analyze(pair, edge, enabled, thresholds = false) {
  if (!["rising", "falling", "auto"].includes(edge)) throw new TypeError("Invalid pulse timing edge");
  const { rate, zero1, zero2, scale1, scale2, ch1, ch2 } = pair;
  const n = ch1?.length ?? ch2?.length;
  const valid = (mask, raw, zero, scale) => (enabled & mask) ?
    raw instanceof Uint16Array && raw.length === n && Number.isFinite(zero) && Number.isFinite(scale) && scale > 0 :
    raw == null;
  if (!([1, 2, 3].includes(enabled) && valid(1, ch1, zero1, scale1) && valid(2, ch2, zero2, scale2) &&
        n >= 16 && Number.isFinite(rate) && rate > 0 &&
        (pair.boxcar === undefined || (Number.isInteger(pair.boxcar) && pair.boxcar >= 1 && pair.boxcar <= 50)) &&
        n * (pair.boxcar ?? 1) <= 201000)) throw new TypeError("Invalid paired Q6 samples");
  const counts = n >= 4096 ? new Uint32Array(32192) : null;
  const disabled = { valid: false, reason: "disabled" };
  const x = ch1 ? input(ch1, rate, zero1, scale1, counts) : disabled;
  const y = ch2 ? input(ch2, rate, zero2, scale2, counts) : disabled;
  const falling = ch => ch === disabled ? ch : { ...measure(ch, true), edge: "falling" };
  let u = edge === "falling" ? falling(x) : measure(x, false);
  let v = edge === "falling" ? falling(y) : measure(y, false);
  // An inverted PWM train can have fixed falling edges and moving rises.
  // Never retry on clipping, insufficient resolution or missing plateaus.
  if (edge === "auto" && (u.reason === "unstable-period" || v.reason === "unstable-period")) {
    const p = u.valid || u.reason === "unstable-period" ? falling(x) : null;
    const q = v.valid || v.reason === "unstable-period" ? falling(y) : null;
    if (p?.valid && (!u.valid || q?.valid)) u = p;
    if (q?.valid && (!v.valid || p?.valid)) v = q;
  }
  if (thresholds) return { step_s: 1 / rate, ch1: thresholdRows(pair, 1, x, u), ch2: thresholdRows(pair, 2, y, v) };
  const { times: first, ...a } = u, { times: second, ...b } = v;
  const result = { rate, boxcar: pair.boxcar ?? 1, sequence: pair.sequence,
    ch1: a, ch2: b, delay_s: null, phase_deg: null, matched: 0 };
  if (!a.valid || !b.valid || a.edge !== b.edge) return result;
  // No common phase for unrelated frequencies. Combine only like edges
  // inside the same captured period, circularly across the +/-180 boundary.
  if (Math.abs(a.hz - b.hz) > 0.002 * a.hz) return result;
  let re = 0, im = 0;
  for (let k = 0, i = 0; k < second.length; ++k) {
    const t = second[k];
    while (i + 1 < first.length && first[i+1] <= t) ++i;
    if (t < first[i] || i + 1 >= first.length) continue;
    const angle = 2 * Math.PI * (t - first[i]) / (first[i+1] - first[i]);
    re += Math.cos(angle);
    im += Math.sin(angle);
    ++result.matched;
  }
  if (result.matched >= 2 && Math.hypot(re, im) > 0.995 * result.matched) {
    const turns = Math.atan2(im, re) / (2 * Math.PI);
    result.delay_s = turns / a.hz;
    result.phase_deg = -360 * turns;
  }
  return result;
}

// Live acquisition and archived T9 pairs always require BOTH channels.
// Only decoded scope records can explicitly declare an inactive input.
export function analyzePulses(pair, edge = "rising") {
  return analyze(pair, edge, 3);
}

export function analyzePulseRecord(pair, edge = "rising") {
  return analyze(pair, edge, pair.enabled);
}

// Opt-in for the selected record only. Exports, acquisition, phase and
// the normal 50% results are unaffected by opening the diagnostics.
export function pulseThresholds(pair, edge = "auto") {
  return analyze(pair, edge, pair.enabled ?? 3, true);
}

export function pulseCsv(points) {
  const fields = ["valid", "reason", "cycles", "hz", "duty", "high_s", "low_s", "low_v", "high_v",
    "periodDeviation_s", "widthDeviation_s"];
  const header = ["sequence", "sample_rate_hz", "boxcar", "matched", "delay_s", "phase_deg",
    ...["CH1_", "CH2_"].flatMap(prefix => fields.map(f => prefix + f))];
  const lines = points.map(p => [p.sequence, p.rate, p.boxcar, p.matched, p.delay_s, p.phase_deg,
    ...[p.ch1, p.ch2].flatMap(c => fields.map(f => c[f]))]);
  // Keep archived rising-only CSV files byte-for-byte reproducible.
  if (points.some(p => p.ch1.edge || p.ch2.edge)) {
    header.push("CH1_timing_edge", "CH2_timing_edge");
    const edge = ch => ch.reason === "disabled" ? "" : ch.edge ?? "rising";
    points.forEach((p, i) => lines[i].push(edge(p.ch1), edge(p.ch2)));
  }
  return [header, ...lines].map(row => row.join(";")).join("\r\n") + "\r\n";
}
