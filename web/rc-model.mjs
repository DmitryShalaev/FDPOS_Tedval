// Fit a one-pole divider from complete gain/phase observations. A nominal
// frequency is a fallback for native sweeps without measured frequencies.
const wrap = a => a >= -180 && a < 180 ? a : ((a % 360 + 540) % 360) - 180;
const halfPower = 10 * Math.log10(2);
const rms = (a, key) => Math.sqrt(a.reduce((sum, p) => sum + p[key] ** 2, 0) / a.length);

// H = K / (1 + j*x), x = f/fc (low pass) or -fc/f (high pass).
// At fixed fc, minimize sum |gain_i - model_i| / sigma_i over passband
// gain in dB. The minimizer is a weighted median, including the midpoint
// of the minimizer interval for a tie. Use the same practical scatter
// scales here and in the robust residual used to compare poles.
function estimates(points) {
  const n = points.length, order = Array.from({ length: n }, (_, i) => i);
  const a = new Float64Array(n), p = new Float64Array(n);
  const w = Float64Array.from(points, r => 1 / Math.hypot(.1, r.gainSd || 0));
  const u = Float64Array.from(points, r => 1 / Math.hypot(1, r.phaseSd || 0));
  const half = w.reduce((sum, x) => sum + x, 0) / 2;
  const epsilon = half * (4 * n * Number.EPSILON);
  const compare = (i, j) => a[i] - a[j];

  // Reuse storage between trials. Adjacent log-frequency trials have
  // similar order. Materialize the residuals only for the final model.
  function score(low, fc, result) {
    for (let i = 0; i < n; ++i) {
      const row = points[i], x = low ? row.f / fc : -fc / row.f;
      a[i] = row.gain + 10 * Math.log10(1 + x * x);
      p[i] = wrap(row.phase + Math.atan(x) * 180 / Math.PI);
    }
    order.sort(compare);
    let mid = 0, sum = w[order[0]];
    while (mid + 1 < n && sum < half - epsilon) sum += w[order[++mid]];
    let passband = a[order[mid]];
    if (mid + 1 < n && Math.abs(sum - half) <= epsilon)
      passband = (passband + a[order[mid + 1]]) / 2;
    if (result) {
      result.passbandDb = passband;
      result.rows = points.map((row, i) => ({ ...row, deltaDb: a[i] - passband, deltaDeg: p[i],
        error: Math.hypot((a[i] - passband) * w[i], p[i] * u[i]) }));
    }
    // Cauchy loss limits isolated spikes in both dimensions.
    let loss = 0;
    for (let i = 0; i < n; ++i) {
      const da = (a[i] - passband) * w[i], dp = p[i] * u[i];
      loss += Math.log1p(da * da + dp * dp);
    }
    return loss / n;
  }

  let fit;
  for (const low of [true, false]) {
    let bestHz, best = Infinity, lo = Math.log(points[0].f) - Math.log(100);
    let width = Math.log(points.at(-1).f / points[0].f) + 2 * Math.log(100);
    for (let pass = 0; pass < 9; pass++) {
      const steps = pass ? 20 : 200;
      for (let i = 0; i <= steps; i++) {
        const fc = Math.exp(lo + width * i / steps);
        const loss = score(low, fc);
        if (loss < best) {
          best = loss;
          bestHz = fc;
        }
      }
      width *= 2 / steps;
      lo = Math.log(bestHz) - width / 2;
    }
    if (!fit || best < fit.score)
      fit = { type: low ? "lowpass" : "highpass", fcHz: bestHz, score: best };
  }
  score(fit.type === "lowpass", fit.fcHz, fit);
  return fit;
}

// Interpolate adjacent samples in log frequency, never across a rejection.
function crossing(rows, fit) {
  const target = fit.passbandDb - halfPower;
  let best = null;
  for (let i = 1; i < rows.length; i++) {
    const a = rows[i - 1], b = rows[i];
    if (b.index !== a.index + 1 || b.gapBefore || b.f <= a.f ||
        (fit.type === "lowpass" ? a.gain <= b.gain : a.gain >= b.gain)) continue;
    const t = (target - a.gain) / (b.gain - a.gain);
    if (t < 0 || t > 1) continue;
    const hz = a.f * (b.f / a.f) ** t;
    if (!best || Math.abs(Math.log(hz / fit.fcHz)) < Math.abs(Math.log(best.hz / fit.fcHz))) {
      const arc = wrap(b.phase - a.phase);
      best = { hz, phaseDeg: Math.abs(arc) === 180 || b.phaseBreak ? null : wrap(a.phase + t * arc),
        bracketHz: [a.f, b.f] };
    }
  }
  return best;
}

export function fitRC(points, { residuals = false } = {}) {
  if (!Array.isArray(points) || !points.every(p => Number.isFinite(p?.hz) && p.hz > 0)) {
    throw new TypeError("Ожидается массив точек с положительными частотами в Гц.");
  }
  const rows = [...points].sort((a, b) => a.hz - b.hz).map((p, index) => ({
    ...p, index, f: p.measuredHz ?? p.hz
  }));
  const candidates = rows.filter(p => p.code === 0 && [p.gain, p.phase, p.f].every(Number.isFinite)
    && Math.abs(p.gain) <= 300 && p.f > 0 && Math.abs(p.f / p.hz - 1) <= 0.02000001 &&
    [p.gainSd, p.phaseSd].every(sd => sd == null || (Number.isFinite(sd) && sd >= 0)));
  // Keep the original indices as barriers for measured crossings. A duplicate
  // setpoint cannot supply two independent knots of an interpolation.
  const valid = candidates.filter((p, i, a) =>
    (!i || (p.hz > a[i - 1].hz && p.f > a[i - 1].f)) &&
    (i + 1 === a.length || (p.hz < a[i + 1].hz && p.f < a[i + 1].f)));
  const counts = { total: rows.length, accepted: valid.length, rejected: rows.length - valid.length };
  if (valid.length < 3 || !(valid[0].f / 200 > 0) || !Number.isFinite(valid.at(-1).f * 200) ||
      !Number.isFinite((valid.at(-1).f / valid[0].f * 200) ** 2))
    return { ...counts, status: "insufficient", type: null };
  const fit = estimates(valid);
  const clean = fit.rows.filter(p => p.error <= 4);
  const outliers = fit.rows.filter(p => p.error > 4).map(({ hz, deltaDb, deltaDeg }) => ({ hz, deltaDb, deltaDeg }));
  const summary = { ...counts, outliers, rmsDb: rms(fit.rows, "deltaDb"), rmsDeg: rms(fit.rows, "deltaDeg") };
  if (clean.length < 3 || clean.length <= valid.length / 2) {
    return { ...summary, status: "poor-fit", type: null };
  }
  const { fcHz, passbandDb, type } = fit;
  if (!(clean[0].f < fcHz && fcHz < clean.at(-1).f)) {
    return { ...summary, status: "cutoff-outside-span", type: null };
  }
  const measured = crossing(clean, fit);
  if (residuals) summary.residuals = fit.rows.map(({ hz, f, deltaDb, deltaDeg, error }) => ({
    hz, usedHz: f, deltaDb, deltaDeg, outlier: error > 4
  }));
  return { ...summary, status: measured ? "ok" : "no-crossing", type,
    fcHz, tauSeconds: 1 / (2 * Math.PI * fcHz), passbandDb, passbandRatio: 10 ** (passbandDb / 20),
    halfPowerDb: passbandDb - halfPower, crossing: measured,
    inlierRmsDb: rms(clean, "deltaDb"), inlierRmsDeg: rms(clean, "deltaDeg") };
}
