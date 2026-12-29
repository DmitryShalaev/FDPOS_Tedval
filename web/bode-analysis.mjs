import { frequencyGap, gainOnly, hasGain, resolvedPhaseStep } from "./bode-point.mjs";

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

// A rejected reference-only midpoint leaves two individually valid rows.
// Such a gap and an ambiguous phase branch both invalidate a phase slope.
function phaseInterval(a, b, native = false) {
  return accepted(a) && accepted(b) && a.hz < b.hz && !b.phaseBreak && !b.extraTurns &&
    !(native ? b.gapBefore : frequencyGap(a, b));
}

// Display only. The first valid point after a gap defines its own branch.
// Keep the acquired points unchanged for comparisons and file exports.
export function unwrapPhase(points) {
  let previous, offset = 0;
  return points.map(p => {
    const valid = accepted(p);
    if (!valid || frequencyGap(previous, p) || p.phaseBreak) {
      previous = undefined;
      offset = 0;
      if (!valid) return p;
    }
    if (previous !== undefined) {
      const step = p.phase - previous.phase;
      const arc = wrap(step);
      if (!resolvedPhaseStep(arc)) {
        offset = 0;
        previous = p;
        return { ...p, phaseBreak: true };
      }
      // H/H₀ can turn by more than 180° even when each trace individually
      // resolves its direction. Preserve those turns for display only.
      offset += arc - step + 360 * (p.extraTurns ?? 0);
    }
    previous = p;
    return { ...p, phase: p.phase + offset };
  });
}

// Group delay in seconds: -(1/360) d(phase in degrees)/d(f in Hz).
// Differentiate a local quadratic on the actual, possibly uneven frequency
// grid. Do not mix measured and commanded frequencies within a stencil.
// PC angles are principal values. Native tables preserve unwrapped turns.
export function groupDelay(points, native = false) {
  const delays = Array(points.length).fill(null);
  for (let i = 1; i + 1 < points.length; ++i) {
    const a = points[i - 1], b = points[i], c = points[i + 1];
    if (!phaseInterval(a, b, native) || !phaseInterval(b, c, native)) continue;
    const measured = !native && (a.measuredHz != null || b.measuredHz != null || c.measuredHz != null);
    const key = measured ? "measuredHz" : "hz";
    const left = b[key] - a[key], right = c[key] - b[key];
    if (measured && !(finite(a[key]) && finite(b[key]) && finite(c[key]) && a[key] > 0)) continue;
    if (!(left > 0 && right > 0)) continue;
    const p = b.phase - a.phase, q = c.phase - b.phase;
    const before = native ? p : wrap(p), after = native ? q : wrap(q);
    if (!resolvedPhaseStep(before) || !resolvedPhaseStep(after)) continue;
    const seconds = -(right * (before / left) + left * (after / right)) / (360 * (left + right));
    if (finite(seconds)) delays[i] = seconds || 0;
  }
  return delays;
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
    if (!phaseInterval(a, b)) continue;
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

// Scan both channels together. Compute centered energy after finding the
// mean so a large DC component never has to be subtracted from total power.
function statistics(ch1, ch2, scale1, scale2) {
  let min1 = Infinity, max1 = -Infinity, sum1 = 0, min2 = Infinity, max2 = -Infinity, sum2 = 0;
  const n = ch1.length;
  for (let i = 0; i < n; ++i) {
    const x = ch1[i], y = ch2[i];
    min1 = Math.min(min1, x);
    max1 = Math.max(max1, x);
    sum1 += x;
    min2 = Math.min(min2, y);
    max2 = Math.max(max2, y);
    sum2 += y;
  }
  const mean1 = sum1 / n, mean2 = sum2 / n;
  const mid1 = (max1 + min1) / 2, arm1 = (min1 + mid1) / 2;
  const mid2 = (max2 + min2) / 2, arm2 = (min2 + mid2) / 2;
  // Arm below midscale to exclude a noisy initial falling edge. The first
  // sample at or above midscale after arming has a predecessor below it.
  let energy1 = 0, armed1 = false, edges1 = 0, times1 = 0, moment1 = 0;
  let energy2 = 0, armed2 = false, edges2 = 0, times2 = 0, moment2 = 0;
  for (let i = 0; i < n; ++i) {
    const x = ch1[i], y = ch2[i], u = x - mean1, v = y - mean2;
    energy1 += u * u;
    energy2 += v * v;
    if (x < arm1) armed1 = true;
    else if (armed1 && x >= mid1) {
      const t = i - (x - mid1) / (x - ch1[i - 1]);
      times1 += t;
      moment1 += edges1++ * t;
      armed1 = false;
    }
    if (y < arm2) armed2 = true;
    else if (armed2 && y >= mid2) {
      const t = i - (y - mid2) / (y - ch2[i - 1]);
      times2 += t;
      moment2 += edges2++ * t;
      armed2 = false;
    }
  }
  function result(min, max, center, edges, times, moment, energy, scale) {
    // Regression through interpolated rising crossings, with the original
    // R41 Q6 rails and two-pixel minimum excursion on each input.
    const period = edges < 2 ? null :
      12 * (moment - 0.5 * (edges - 1) * times) / (edges * (edges * edges - 1));
    return { min, max, vpp: (max - min) * scale, center, period, energy,
      usable: min > 0 && max <= 32191 && max - min >= 129 };
  }
  return [result(min1, max1, mean1, edges1, times1, moment1, energy1, scale1),
    result(min2, max2, mean2, edges2, times2, moment2, energy2, scale2)];
}

// Fit y = DC + a*cos(w*t) + b*sin(w*t) over the actual record, including
// fractional periods. With t centered, sin is orthogonal to both 1 and cos.
// Opposite samples share the cosine and have opposite sines. Use one
// oscillator step per pair, including the half-sample origin for even n.
function fit(ch1, ch2, a, b, step) {
  const n = ch1.length, mid = (n - 1) / 2, odd = n & 1;
  const dc = Math.cos(step), ds = Math.sin(step);
  let c = odd ? dc : Math.cos(step / 2), s = odd ? ds : Math.sin(step / 2);
  let sumC = 0, sumCC = 0, xc = 0, xs = 0, yc = 0, ys = 0;
  let ts = 0, tcs = 0, ttss = 0, xtc = 0, xts = 0;
  if (odd) {
    xc = ch1[mid] - a.center;
    yc = ch2[mid] - b.center;
  }
  const x0 = 2 * a.center, y0 = 2 * b.center;
  for (let j = (n >> 1) - 1, i = (n >> 1) + odd; i < n; ++i, --j) {
    const xSum = ch1[i] + ch1[j] - x0, xDiff = ch1[i] - ch1[j];
    const t = i - mid;
    sumC += c;
    sumCC += c * c;
    xc += xSum * c;
    xs += xDiff * s;
    yc += (ch2[i] + ch2[j] - y0) * c;
    ys += (ch2[i] - ch2[j]) * s;
    const u = t * s;
    ts += u;
    tcs += u * c;
    ttss += u * u;
    xtc += xDiff * t * c;
    xts += xSum * u;
    const next = c * dc - s * ds;
    s = s * dc + c * ds;
    c = next;
  }
  sumC = 2 * sumC + odd;
  sumCC = 2 * sumCC + odd;
  ts *= 2;
  tcs *= 2;
  ttss *= 2;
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

// A moving average of g samples followed by decimation has amplitude
// sin(w/2)/(g sin(w/(2g))) at the *measured* angular frequency w after
// decimation. Earlier recordings store only a fixed correction factor.
function acCorrection(boxcar, step, fallback) {
  if (!boxcar || boxcar === 1) return fallback;
  return boxcar * Math.sin(step / (2 * boxcar)) / Math.sin(step / 2);
}

// One synchronous, contiguous capture. zero is in raw Q6 counts and scale
// in volts per Q6 count, with probe compensation already included.
export function analyzeCapture({ ch1, ch2, rate, zero1, zero2, scale1, scale2, correction = 1, boxcar }, setHz) {
  checkFrequency(setHz);
  if (!(ch1 instanceof Uint16Array && ch2 instanceof Uint16Array) ||
      ch1.length !== ch2.length || !ch1.length) {
    throw new TypeError("Expected paired Q6 arrays of equal, nonzero length.");
  }
  if (![rate, zero1, zero2, scale1, scale2, correction].every(finite) ||
      rate <= 0 || scale1 <= 0 || scale2 <= 0 || correction <= 0 ||
      (boxcar !== undefined && (!Number.isInteger(boxcar) || boxcar < 1 || boxcar > 50))) {
    throw new RangeError("Invalid sample rate or channel calibration.");
  }
  const n = ch1.length;
  const [a, b] = statistics(ch1, ch2, scale1 * correction, scale2 * correction);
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
        point.acCorrection = acCorrection(boxcar, alt.step, correction);
        point.vpp2 = 2 * Math.hypot(alt.c1, alt.s1) * scale2 * point.acCorrection;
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
  point.acCorrection = acCorrection(boxcar, step, correction);
  point.vpp1 = 2 * Math.hypot(c1, s1) * scale1 * point.acCorrection;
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
  point.vpp2 = 2 * Math.hypot(c2, s2) * scale2 * point.acCorrection;
  point.gain = 20 * Math.log10(point.vpp2 / point.vpp1);
  // The positive-frequency phasor is c - i*s. CH2 lag has negative sign.
  point.phase = Math.atan2(s1 * c2 - c1 * s2, c1 * c2 + s1 * s2) * 360 / TAU;
  return point;
}

export function averagingTargets(averages = 4) {
  if (averages === "auto") return [4, 8, 16, 32];
  if (![1, 2, 4, 8, 16, 32].includes(averages)) throw new RangeError("Invalid averaging count.");
  return [averages];
}

export function averagePoint(readings, averages = 4) {
  const targets = averagingTargets(averages);
  const auto = averages === "auto", n = readings.length;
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
  const done = n >= targets.at(-1) || (auto && stable && precise && targets.includes(n));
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
    if (!hasGain(points[start])) {
      ++start;
      continue;
    }
    let end = start + 1;
    while (end < points.length && hasGain(points[end]) && !frequencyGap(points[end - 1], points[end])) ++end;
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
    if (!hasGain(points[i])) continue;
    if (lf.length < 3) lf.push(points[i].gain);
    if (peak < 0 || points[i].gain > points[peak].gain) peak = i;
  }
  let reference = null;
  if (mode === "peak") reference = peak < 0 ? null : points[peak].gain;
  else if (mode === "cursor") reference = hasGain(points[cursor]) ? points[cursor].gain : null;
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
  const usable = (a, b) => phaseInterval(a, b, native) &&
    resolvedPhaseStep(b.phase - a.phase);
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
  if (!phaseInterval(a, b)) return null;
  const delta = unwrapped ? b.phase - a.phase : wrap(b.phase - a.phase);
  // An exact half-turn between principal angles has two equally short
  // paths. Only the measured endpoints are unambiguous in that case.
  if (!unwrapped && !resolvedPhaseStep(delta)) return null;
  const t = Math.log(hz / a.hz) / Math.log(b.hz / a.hz);
  return {
    gain: a.gain + t * (b.gain - a.gain),
    phase: a.phase + t * delta
  };
}

// Correct subtraction roundoff at inclusive limits (e.g. 0.4 - 0.3 dB).
// Return the same delta to the display and report. An exact-match request
// with zero tolerance never admits a nonzero delta.
export function transferDelta(value, reference, tolerance, circular = false) {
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
    const gainDelta = transferDelta(p.gain, ref.gain, gainTol);
    const phaseDelta = transferDelta(p.phase, ref.phase, phaseTol, true);
    const pass = Math.abs(gainDelta) <= gainTol && Math.abs(phaseDelta) <= phaseTol;
    return { referenceGain: ref.gain, referencePhase: referenceUnwrapped ? ref.phase : wrap(ref.phase),
      gainDelta, phaseDelta, status: pass ? "PASS" : "FAIL" };
  });
  const pass = comparable > 0 && rows.every(r => r.status === "PASS");
  return { rows, comparable, referenceCount: referencePoints.length, status: pass ? "PASS" : "FAIL" };
}

// H/H₀ is a separate view of directly measured pairs. The ordinary comparison
// intentionally interpolates and rounds at tolerance boundaries, so neither
// its deltas nor its PASS/FAIL status can serve as the corrected trace.
export function relativeResponse(points, config, reference) {
  const c = reference?.config, source = config?.source;
  const fail = reason => ({ points: [], matched: 0, reason });
  if (!reference) return fail("Сохраните сквозной проход или откройте эталон.");
  if (!["usb", "demo", "table"].includes(source) || source !== reference.source ||
      (c?.source && c.source !== source) || config.external || c?.external)
    return fail("Нужны два прохода из одного источника с одинаковыми настройками GEN.");
  const table = source === "table";
  if (!c) return fail(table ? "В файле таблицы нет настроек GEN. Сохраните сквозную таблицу кнопкой «Текущий в эталон»." :
    "У эталона отсутствуют настройки прохода.");
  if (!(config.vpp > 0) || config.vpp !== c.vpp || (config.offset ?? 0) !== (c.offset ?? 0))
    return fail("Проверьте размах и смещение GEN в обоих проходах.");
  // The number of original rows matters for a table even if rounding has
  // merged several setpoints. Adaptive PC midpoints may differ by design.
  if (config.from !== c.from || config.to !== c.to || config.spacing !== c.spacing ||
      ((table || config.from !== config.to) && config.points !== c.points) || (table && !config.points))
    return fail("Основные частотные сетки должны совпадать. Уточнение может различаться.");
  if (!table && (config.averages !== c.averages || config.wait !== c.wait))
    return fail("Проверьте усреднение и паузу в обоих проходах.");
  const counts = table ? [] : averagingTargets(config.averages);
  // PC sweeps program the rounded Hz returned by frequencyGrid, even
  // when a profile stores fractional endpoints. Keep native table bounds.
  const from = table ? config.from : Math.round(config.from);
  const to = table ? config.to : Math.round(config.to);
  const valid = p => accepted(p) && Number.isInteger(p.hz) && p.hz >= from && p.hz <= to &&
    Math.abs(p.gain) <= 300 && Math.abs(p.phase) <= (table ? 800 : 180) &&
    (table || (finite(p.measuredHz) && Math.abs(p.measuredHz - p.hz) <= .02 * p.hz &&
      (p.count == null || counts.includes(p.count)) && (p.vpp1 == null || p.vpp1 > 0) && (p.vpp2 == null || p.vpp2 > 0)));
  const base = reference.points;
  // Lift each source independently before taking their difference. An
  // adaptive reference can resolve a turn between two shared setpoints.
  const testBranch = table ? points : unwrapPhase(points);
  const baseBranch = table ? base : unwrapPhase(base);
  let j = 0, matched = 0, previous;
  const result = points.map((p, i) => {
    let gap = false, ambiguous = false;
    while (j < base.length && base[j].hz < p.hz) {
      if (!valid(base[j]) || frequencyGap(base[j - 1], base[j])) gap = true;
      if (baseBranch[j].phaseBreak) ambiguous = true;
      ++j;
    }
    const ref = base[j];
    if (ref?.hz === p.hz) ++j;
    if (!valid(p) || ref?.hz !== p.hz || !valid(ref) ||
        (!table && Math.abs(ref.measuredHz - p.measuredHz) > .02 * p.hz)) {
      previous = undefined;
      return { hz: p.hz, code: gainOnly(p) ? 6 : p.code || 6, gain: null, phase: null };
    }
    const phase = wrap(p.phase - ref.phase);
    const point = { hz: p.hz, code: 0, gain: p.gain - ref.gain, phase };
    // A rejected, reference-only midpoint must also interrupt the line.
    // Exactly half a turn has no unique direction for phase unwrapping.
    if (gap || (previous && (frequencyGap(previous.p, p) || frequencyGap(base[j - 2], ref)))) point.gapBefore = true;
    const difference = testBranch[i].phase - baseBranch[j - 1].phase;
    if (previous && !point.gapBefore) {
      const arc = wrap(phase - previous.phase);
      if (ambiguous || testBranch[i].phaseBreak || baseBranch[j - 1].phaseBreak || !resolvedPhaseStep(arc)) {
        point.phaseBreak = true;
      } else {
        const turns = Math.round((difference - previous.difference - arc) / 360);
        if (turns) point.extraTurns = turns;
      }
    }
    previous = { p, phase, difference };
    ++matched;
    return point;
  });
  return matched ? { points: result, matched } : fail("Нет пригодных пар на одинаковых заданных частотах.");
}
