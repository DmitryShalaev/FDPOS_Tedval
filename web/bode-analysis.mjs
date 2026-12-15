// All frequencies here are in Hz. Display units and generator settling belong to the caller.
const TAU = 2 * Math.PI;
const finite = Number.isFinite;

function checkFrequency(hz) {
  if (!finite(hz) || hz < 10 || hz > 30_000_000) {
    throw new RangeError("Frequency must be between 10 Hz and 30 MHz.");
  }
}

function wrap(degrees) {
  const d = degrees % 360;
  return d > 180 ? d - 360 : d < -180 ? d + 360 : d;
}

function accepted(p) {
  return p?.code === 0 && finite(p.hz) && p.hz > 0 && finite(p.gain) && finite(p.phase);
}

// Display only. The first valid point after a gap defines its own branch.
// Keep the acquired points unchanged for comparisons and file exports.
export function unwrapPhase(points) {
  let previous, offset = 0;
  return points.map(p => {
    if (!accepted(p)) {
      previous = undefined;
      offset = 0;
      return p;
    }
    if (previous !== undefined) {
      const step = p.phase - previous;
      offset += wrap(step) - step;
    }
    previous = p.phase;
    return { ...p, phase: p.phase + offset };
  });
}

export function frequencyGrid({ from, to = from, points, spacing = "log" }) {
  checkFrequency(from);
  checkFrequency(to);
  if (from === to) return [Math.round(from)];
  if (from > to) throw new RangeError("The end frequency must be at least the start frequency.");
  if (!Number.isInteger(points) || points < 2 || points > 501) {
    throw new RangeError("Choose 2 to 501 points.");
  }
  if (spacing !== "log" && spacing !== "linear") throw new RangeError("Unknown frequency spacing.");
  const grid = [];
  for (let i = 0; i < points; ++i) {
    // Multiply the integer interval before dividing: 165 * (7 / 10) can
    // round below a half-Hz tie, while 165 * 7 / 10 is exact.
    const f = i === points - 1 ? to :
      spacing === "linear" ? from + (to - from) * i / (points - 1) : from * (to / from) ** (i / (points - 1));
    const hz = Math.round(f);
    if (grid.at(-1) !== hz) grid.push(hz);
  }
  return grid;
}

// One pass over the original grid. At the point limit spend the remaining
// captures on the largest changes, then visit the new frequencies in order.
export function refinement(points, limit = 501, spacing = "log") {
  if (spacing !== "log" && spacing !== "linear") throw new RangeError("Unknown frequency spacing.");
  const extra = [];
  for (let i = 1; i < points.length; ++i) {
    const a = points[i - 1], b = points[i];
    if (!accepted(a) || !accepted(b)) continue;
    const score = Math.max(Math.abs(b.gain - a.gain) / 0.75, Math.abs(wrap(b.phase - a.phase)) / 8);
    if (score <= 1 + 1e-12) continue;
    const hz = Math.round(spacing === "linear" ? (a.hz + b.hz) / 2 : Math.sqrt(a.hz * b.hz));
    if (hz > a.hz && hz < b.hz) extra.push({ hz, score });
  }
  const room = Math.max(0, Math.min(501, limit) - points.length);
  if (extra.length > room) extra.sort((a, b) => b.score - a.score);
  return extra.slice(0, room).map(p => p.hz).sort((a, b) => a - b);
}

function empty(hz, code, count) {
  return {
    hz, code, count, measuredHz: null, gain: null, phase: null,
    vpp1: null, vpp2: null, dc1: null, dc2: null, gainSd: null, phaseSd: null
  };
}

// Estimate the period from a regression through interpolated rising crossings.
// Rearm below midscale to avoid counting the same noisy edge more than once.
function statistics(data, scale) {
  let min = Infinity, max = -Infinity, sum = 0;
  const n = data.length;
  for (let i = 0; i < n; ++i) {
    const x = data[i];
    min = Math.min(min, x);
    max = Math.max(max, x);
    sum += x;
  }
  const mean = sum / n;
  const mid = (max + min) / 2, arm = (min + mid) / 2;
  // Starting above midscale, a noisy first falling edge can cross back up
  // before ever reaching the lower threshold. Discard that partial cycle.
  let energy = 0, armed = false, edges = 0, times = 0, moment = 0;
  for (let i = 0; i < n; ++i) {
    const x = data[i], centered = x - mean;
    energy += centered * centered;
    if (x < arm) armed = true;
    if (armed && x >= mid && i && data[i - 1] < mid) {
      const t = i - (x - mid) / (x - data[i - 1]);
      times += t;
      moment += edges++ * t;
      armed = false;
    }
  }
  const period = edges < 2 ? null :
    12 * (moment - 0.5 * (edges - 1) * times) / (edges * (edges * edges - 1));
  // Match the R41 Q6 rails and its two-pixel minimum excursion.
  return { min, max, vpp: (max - min) * scale, center: mean, period, energy,
    usable: min > 0 && max <= 32191 && max - min >= 129 };
}

// Fit y = DC + a*cos(w*t) + b*sin(w*t) over the actual record, including
// fractional periods. With t centered, sin is orthogonal to both 1 and cos.
// The oscillator recurrence avoids trigonometric calls in the sample loop.
function fit(ch1, ch2, a, b, step) {
  const n = ch1.length, mid = (n - 1) / 2;
  const dc = Math.cos(step), ds = Math.sin(step);
  let c = Math.cos(-mid * step), s = Math.sin(-mid * step);
  let sumC = 0, sumCC = 0, xc = 0, xs = 0, yc = 0, ys = 0;
  let ts = 0, tcs = 0, ttss = 0, xtc = 0, xts = 0;
  for (let i = 0; i < n; ++i) {
    const x = ch1[i] - a.center, y = ch2[i] - b.center, t = i - mid;
    sumC += c;
    sumCC += c * c;
    xc += x * c;
    xs += x * s;
    yc += y * c;
    ys += y * s;
    const u = t * s;
    ts += u;
    tcs += u * c;
    ttss += u * u;
    xtc += x * t * c;
    xts += x * u;
    const next = c * dc - s * ds;
    s = s * dc + c * ds;
    c = next;
  }
  const cc = sumCC - sumC * sumC / n, ss = n - sumCC;
  const c1 = xc / cc, s1 = xs / ss, c2 = yc / cc, s2 = ys / ss;
  // One least-squares frequency correction from CH1. Remove the fitted DC
  // and quadratures from d(model)/dw = t * (s1*cos - c1*sin) as well.
  const tc = tcs - sumC * ts / n;
  const slope = s1 * xtc - c1 * xts + c1 * c1 * tc - s1 * s1 * tcs;
  const curvature = c1 * c1 * (ttss - ts * ts / n - tc * tc / cc) +
    s1 * s1 * (n * (n * n - 1) / 12 - ttss - tcs * tcs / ss);
  // The average of the cosine term need not be zero when the captured
  // window contains a fractional cycle. Subtract it to recover the intercept.
  return { c1, s1, c2, s2, dc1: a.center - c1 * sumC / n, dc2: b.center - c2 * sumC / n,
    correction: slope / curvature,
    power1: c1 * xc + s1 * xs, power2: c2 * yc + s2 * ys };
}

function refineTone(ch1, ch2, a, b, step) {
  for (let pass = 1; ; ++pass) {
    const result = fit(ch1, ch2, a, b, step);
    const change = Math.abs(result.correction) * ch1.length;
    if (pass === 4 || !(change >= 1e-7 && change <= Math.PI)) return { ...result, step };
    step += result.correction;
  }
}

// One synchronous, contiguous capture. zero is in raw Q6 counts and scale
// in volts per Q6 count, with probe compensation already included. The
// boxcar response correction applies to the sine amplitude only, never DC.
export function analyzeCapture({ ch1, ch2, rate, zero1, zero2, scale1, scale2, correction = 1 }, setHz) {
  checkFrequency(setHz);
  if (!(ch1 instanceof Uint16Array && ch2 instanceof Uint16Array) ||
      ch1.length !== ch2.length || !ch1.length) {
    throw new TypeError("Expected paired Q6 arrays of equal, nonzero length.");
  }
  if (![rate, zero1, zero2, scale1, scale2, correction].every(finite) ||
      rate <= 0 || scale1 <= 0 || scale2 <= 0 || correction <= 0) {
    throw new RangeError("Invalid sample rate or channel calibration.");
  }
  const n = ch1.length;
  const a = statistics(ch1, scale1 * correction), b = statistics(ch2, scale2 * correction);
  const point = { ...empty(setHz, 0, 1),
    min1: a.min, max1: a.max, min2: b.min, max2: b.max, vpp1: a.vpp, vpp2: b.vpp };
  if (n < 16 || rate < 4 * setHz || n * setHz < 2 * rate) return { ...point, code: 3 };
  if (!a.usable) {
    // Still show CH2 diagnostics when CH1 is clipped or absent. Never
    // substitute CH2 for the reference in a transfer measurement.
    if (b.usable) {
      const alt = refineTone(ch2, ch1, b, a, TAU / (b.period || rate / setHz));
      if (alt.power1 >= 0.96 * b.energy && Math.abs(alt.step * rate / TAU - setHz) <= 0.02 * setHz) {
        point.dc2 = (alt.dc1 - zero2) * scale2;
        point.vpp2 = 2 * Math.hypot(alt.c1, alt.s1) * scale2 * correction;
      }
    }
    return { ...point, code: 1 };
  }
  const { c1, s1, c2, s2, dc1, dc2, power1, power2, step } =
    refineTone(ch1, ch2, a, b, TAU / (a.period || rate / setHz));
  // Reject distortion, noise and nonstationary captures if more than 20%
  // of either channel's AC RMS is left unexplained by the common sine fit.
  // In particular, random threshold crossings do not measure a frequency.
  if (!(power1 >= 0.96 * a.energy)) return { ...point, code: 1 };
  point.measuredHz = step * rate / TAU;
  if (Math.abs(point.measuredHz - setHz) > 0.02 * setHz) return { ...point, code: 2 };
  point.dc1 = (dc1 - zero1) * scale1;
  point.vpp1 = 2 * Math.hypot(c1, s1) * scale1 * correction;
  if (!b.usable) return { ...point, code: 1 };
  // A short record can contain just one armed CH2 crossing. Even two or
  // three crossings can bias the interpolated period at four samples/cycle.
  // Verify short or borderline records with an independent CH2 fit.
  if (!b.period || n * setHz < 8 * rate || Math.abs(rate / b.period - setHz) > 0.01 * setHz) {
    const alt = refineTone(ch2, ch1, b, a, TAU / (b.period || rate / setHz));
    if (alt.power1 >= 0.96 * b.energy && Math.abs(alt.step * rate / TAU - setHz) > 0.02 * setHz) {
      return { ...point, code: 2 };
    }
  }
  if (!(power2 >= 0.96 * b.energy)) return { ...point, code: 1 };
  point.dc2 = (dc2 - zero2) * scale2;
  point.vpp2 = 2 * Math.hypot(c2, s2) * scale2 * correction;
  point.gain = 20 * Math.log10(point.vpp2 / point.vpp1);
  // The positive-frequency phasor is c - i*s. CH2 lag has negative sign.
  point.phase = Math.atan2(s1 * c2 - c1 * s2, c1 * c2 + s1 * s2) * 360 / TAU;
  return point;
}

export function averagePoint(readings, averages = 4) {
  const auto = averages === "auto", n = readings.length;
  if (!auto && ![1, 2, 4, 8, 16, 32].includes(averages)) throw new RangeError("Invalid averaging count.");
  if (!n) return { ...empty(null, 0, 0), done: false };
  const hz = readings[0].hz;
  let re = 0, im = 0, sumHz = 0, sum1 = 0, sum2 = 0, dc1 = 0, dc2 = 0;
  let gainMean = 0, phaseMean = 0, gainSquares = 0, phaseSquares = 0;
  for (let i = 0; i < n; ++i) {
    const p = readings[i];
    if (p.hz !== hz) throw new RangeError("Repeats must use the same set frequency.");
    if (!accepted(p)) return { ...p, code: p.code || 1, count: n, done: true };
    const mag = 10 ** (p.gain / 20), angle = p.phase * TAU / 360;
    re += mag * Math.cos(angle);
    im += mag * Math.sin(angle);
    // A missing value in an older record must not become a measured zero.
    sumHz += p.measuredHz ?? NaN;
    sum1 += p.vpp1 ?? NaN;
    sum2 += p.vpp2 ?? NaN;
    dc1 += p.dc1 ?? NaN;
    dc2 += p.dc2 ?? NaN;
    // Sample SD in dB and degrees. Center on the first reading so that
    // +179.9 and -179.9 describe a small spread across the phase wrap.
    const phase = wrap(p.phase - readings[0].phase);
    const dg = p.gain - gainMean, dp = phase - phaseMean;
    gainMean += dg / (i + 1);
    phaseMean += dp / (i + 1);
    gainSquares += dg * (p.gain - gainMean);
    phaseSquares += dp * (phase - phaseMean);
  }
  if (n === 1) return { ...readings[0], count: 1, done: averages === 1, gainSd: null, phaseSd: null };
  const gainSd = Math.sqrt(gainSquares / (n - 1));
  const phaseSd = Math.sqrt(phaseSquares / (n - 1));
  const stable = gainSd < 0.1 && phaseSd < 0.5;
  const precise = gainSd <= 0.02 * Math.sqrt(n) && phaseSd <= 0.1 * Math.sqrt(n);
  const done = auto ? n >= 32 || (stable && precise && [4, 8, 16].includes(n)) : n >= averages;
  const code = !done ? 0 : auto && !precise ? 5 : !stable ? 4 : 0;
  const gain = 20 * Math.log10(Math.hypot(re, im) / n);
  return { hz, code, count: n, done, gain: finite(gain) ? gain : null,
    phase: Math.atan2(im, re) * 360 / TAU, gainSd, phaseSd,
    dc1: finite(dc1) ? dc1 / n : null, dc2: finite(dc2) ? dc2 / n : null,
    measuredHz: finite(sumHz) ? sumHz / n : null,
    vpp1: finite(sum1) ? sum1 / n : null, vpp2: finite(sum2) ? sum2 / n : null };
}

function band(points, reference, peak, db) {
  const result = { db, crossings: [], left: null, right: null, bw: null };
  if (reference === null) return result;
  const target = reference + db;
  // Process each uninterrupted segment separately. The reported bandwidth
  // belongs to the segment containing the measured maximum.
  for (let start = 0; start < points.length;) {
    if (!accepted(points[start])) {
      ++start;
      continue;
    }
    let end = start + 1;
    while (end < points.length && accepted(points[end])) ++end;
    const containsPeak = start <= peak && peak < end;
    for (let i = start; i < end; ++i) {
      const a = points[i];
      let hz;
      if (a.gain === target) {
        // A plateau contributes one edge when it changes sides. A tangent
        // touching the threshold within a passband does not split the band.
        const before = i > start && points[i - 1].gain > target;
        while (i + 1 < end && points[i + 1].gain === target) ++i;
        const after = i + 1 < end && points[i + 1].gain > target;
        if (before === after) continue;
        hz = before ? a.hz : points[i].hz;
      } else {
        if (i + 1 >= end) continue;
        const b = points[i + 1];
        if (b.gain === target || (a.gain > target) === (b.gain > target)) continue;
        const t = (target - a.gain) / (b.gain - a.gain);
        hz = a.hz * (b.hz / a.hz) ** t;
      }
      result.crossings.push(hz);
      if (containsPeak) {
        if (hz < points[peak].hz) result.left = hz;
        else if (result.right === null) result.right = hz;
      }
    }
    start = end;
  }
  if (result.left !== null && result.right !== null) result.bw = result.right - result.left;
  return result;
}

export function markers(points, mode = "peak", cursor = 0) {
  let peak = -1;
  const lf = [];
  for (let i = 0; i < points.length; ++i) {
    if (!accepted(points[i])) continue;
    if (lf.length < 3) lf.push(points[i].gain);
    if (peak < 0 || points[i].gain > points[peak].gain) peak = i;
  }
  let reference = null;
  if (mode === "peak") reference = peak < 0 ? null : points[peak].gain;
  else if (mode === "cursor") reference = accepted(points[cursor]) ? points[cursor].gain : null;
  else if (mode === "lf") {
    if (lf.length === 3 && Math.max(...lf) - Math.min(...lf) <= 0.5) {
      reference = (lf[0] + lf[1] + lf[2]) / 3;
    }
  } else throw new RangeError("Unknown gain reference.");
  const levels = [-3, -6, -10, -20].map(db => band(points, reference, peak, db));
  const { bw, crossings } = levels[0];
  const q = mode === "peak" && crossings.length === 2 && bw > 0 ? points[peak].hz / bw : null;
  // A local maximum alone also occurs on a nearly flat through connection.
  // Only label candidates bracketed by both -3 dB edges of the peak itself.
  const peakBand = mode === "peak" || peak < 0 ? levels[0] : band(points, points[peak].gain, peak, -3);
  const resonance = peakBand.bw > 0 && points[peak - 1].gain < points[peak].gain &&
    points[peak + 1].gain < points[peak].gain;
  return { mode, cursor, reference, peak, resonance, levels, q };
}

// Interpret the measured transfer as loop gain for negative feedback.
// Only report crossings bracketed on both sides. A tangent, an interval
// on the level, or an endpoint alone does not determine a crossover.
export function loopMargins(points, native = false) {
  const series = native ? points : unwrapPhase(points);
  const results = [];
  const side = v => Math.abs(v) < 1e-9 ? 0 : Math.sign(v);
  const usable = (a, b) => accepted(a) && accepted(b) && a.hz < b.hz &&
    Math.abs(b.phase - a.phase) < 180;
  for (let i = 1; i < series.length; ++i) {
    const a = series[i - 1], b = series[i], prev = series[i - 2];
    if (!usable(a, b)) continue;
    // At most one odd multiple of 180° can lie in this interval.
    const halfTurn = 180 + 360 * Math.round(((a.phase + b.phase) / 2 - 180) / 360);
    for (const [key, level] of [["gain", 0], ["phase", halfTurn]]) {
      const after = side(b[key] - level);
      if (!after) continue;
      const before = side(a[key] - level);
      if (before ? before === after : !usable(prev, a) || side(prev[key] - level) !== -after) continue;
      const t = before ? (level - a[key]) / (b[key] - a[key]) : 0;
      const hz = a.hz * (b.hz / a.hz) ** t;
      if (key === "gain") {
        const phase = a.phase + t * (b.phase - a.phase);
        results.push({ hz, phaseMargin: wrap(phase + 180) });
      } else {
        results.push({ hz, gainMargin: -(a.gain + t * (b.gain - a.gain)) });
      }
    }
  }
  return results.sort((a, b) => a.hz - b.hz);
}

function referenceAt(hz, reference, unwrapped) {
  // Binary search the whole grid, keeping rejected rows in place as gaps.
  let lo = 0, hi = reference.length;
  while (lo < hi) {
    const mid = (lo + hi) >>> 1;
    if (reference[mid].hz < hz) lo = mid + 1;
    else hi = mid;
  }
  const a = reference[lo - 1], b = reference[lo];
  if (!accepted(b)) return null;
  if (hz === b.hz) return b;
  if (!accepted(a)) return null;
  const t = Math.log(hz / a.hz) / Math.log(b.hz / a.hz);
  return {
    gain: a.gain + t * (b.gain - a.gain),
    phase: a.phase + t * (unwrapped ? b.phase - a.phase : wrap(b.phase - a.phase))
  };
}

// Correct subtraction roundoff at inclusive limits (e.g. 0.4 - 0.3 dB).
// Return the same delta to the display and report. An exact-match request
// with zero tolerance never admits a nonzero delta.
function difference(value, reference, tolerance, circular = false) {
  const delta = circular ? wrap(value - reference) : value - reference;
  const excess = Math.abs(delta) - tolerance;
  const rounding = 2 * Number.EPSILON * Math.max(Math.abs(value), Math.abs(reference));
  return tolerance > 0 && excess > 0 && excess <= rounding ? Math.sign(delta) * tolerance : delta;
}

export function compare(points, referencePoints, { gainTol, phaseTol, referenceUnwrapped = false }) {
  if (!finite(gainTol) || !finite(phaseTol) || gainTol < 0 || phaseTol < 0) {
    throw new RangeError("Gain and phase tolerances must be nonnegative.");
  }
  let last = 0;
  for (const p of referencePoints) {
    if (!finite(p.hz) || p.hz <= last) throw new RangeError("Reference frequencies must increase.");
    if (accepted(p) && Math.abs(p.phase) > 180) referenceUnwrapped = true;
    last = p.hz;
  }
  let comparable = 0;
  const rows = points.map(p => {
    const valid = accepted(p);
    const ref = valid && referenceAt(p.hz, referencePoints, referenceUnwrapped);
    if (!ref) {
      return { referenceGain: null, referencePhase: null, gainDelta: null, phaseDelta: null,
        status: valid ? "NO_REFERENCE" : "REJECTED" };
    }
    ++comparable;
    const gainDelta = difference(p.gain, ref.gain, gainTol);
    const phaseDelta = difference(p.phase, ref.phase, phaseTol, true);
    const pass = Math.abs(gainDelta) <= gainTol && Math.abs(phaseDelta) <= phaseTol;
    return { referenceGain: ref.gain, referencePhase: referenceUnwrapped ? ref.phase : wrap(ref.phase),
      gainDelta, phaseDelta, status: pass ? "PASS" : "FAIL" };
  });
  const pass = comparable > 0 && rows.every(r => r.status === "PASS");
  return { rows, comparable, referenceCount: referencePoints.length, status: pass ? "PASS" : "FAIL" };
}
