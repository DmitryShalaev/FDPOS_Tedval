// node tools/rc-fit.mjs points.json
// Offline comparison with a one-pole RC response, CH2 / CH1, lag negative.
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
import { decodeReference } from "../web/bode-files.mjs";

const wrap = a => ((a % 360 + 540) % 360) - 180;
const halfPower = 10 * Math.log10(2);
const mean = a => a.reduce((x, y) => x + y, 0) / a.length;
const rms = (a, key) => Math.sqrt(mean(a.map(p => p[key] ** 2)));

// For either topology, H = K / (1 + j*x). At fixed fc, the median
// passband estimate is robust even when the stopband hits the noise floor.
function candidate(points, type, fcHz) {
  const rows = points.map(p => {
    const x = type === "lowpass" ? p.f / fcHz : -fcHz / p.f;
    return { ...p, deltaDb: p.gain + 10 * Math.log10(1 + x * x),
      deltaDeg: wrap(p.phase + Math.atan(x) * 180 / Math.PI) };
  });
  const offsets = rows.map(r => r.deltaDb).sort((a, b) => a - b);
  const mid = Math.floor(offsets.length / 2);
  const passbandDb = (offsets[mid] + offsets[Math.floor((offsets.length - 1) / 2)]) / 2;
  for (const r of rows) {
    r.deltaDb -= passbandDb;
    // Practical residual scales, not a calibration specification. Allow
    // additional scatter in repeated measurements. Cauchy loss limits spikes.
    r.error = Math.hypot(r.deltaDb / Math.hypot(0.1, r.gainSd || 0),
      r.deltaDeg / Math.hypot(1, r.phaseSd || 0));
  }
  return { type, fcHz, passbandDb, rows, score: mean(rows.map(r => Math.log1p(r.error ** 2))) };
}

function search(points, type) {
  let best, lo = Math.log(points[0].f) - Math.log(100);
  let width = Math.log(points.at(-1).f / points[0].f) + 2 * Math.log(100);
  for (let pass = 0; pass < 9; pass++) {
    const n = pass ? 20 : 200;
    for (let i = 0; i <= n; i++) {
      const fit = candidate(points, type, Math.exp(lo + width * i / n));
      if (!best || fit.score < best.score) best = fit;
    }
    width *= 2 / n;
    lo = Math.log(best.fcHz) - width / 2;
  }
  return best;
}

// Interpolate adjacent samples in log frequency, never across a rejection.
function crossing(rows, fit) {
  const target = fit.passbandDb - halfPower;
  let best = null;
  for (let i = 1; i < rows.length; i++) {
    const a = rows[i - 1], b = rows[i];
    if (b.index !== a.index + 1 || b.f <= a.f ||
        (fit.type === "lowpass" ? a.gain <= b.gain : a.gain >= b.gain)) continue;
    const t = (target - a.gain) / (b.gain - a.gain);
    if (t < 0 || t > 1) continue;
    const hz = a.f * (b.f / a.f) ** t;
    if (!best || Math.abs(Math.log(hz / fit.fcHz)) < Math.abs(Math.log(best.hz / fit.fcHz))) {
      best = { hz, phaseDeg: wrap(a.phase + t * wrap(b.phase - a.phase)), bracketHz: [a.f, b.f] };
    }
  }
  return best;
}

export function fitRC(points) {
  if (!Array.isArray(points) || !points.every(p => Number.isFinite(p?.hz) && p.hz > 0)) {
    throw new TypeError("Ожидается массив точек с положительными частотами в Гц.");
  }
  const rows = [...points].sort((a, b) => a.hz - b.hz).map((p, index) => ({
    ...p, index, f: p.measuredHz ?? p.hz
  }));
  const valid = rows.filter(p => p.code === 0 && [p.gain, p.phase, p.f].every(Number.isFinite)
    && Math.abs(p.f / p.hz - 1) <= 0.02000001 &&
    [p.gainSd, p.phaseSd].every(sd => sd == null || (Number.isFinite(sd) && sd >= 0)));
  const counts = { total: rows.length, accepted: valid.length, rejected: rows.length - valid.length };
  if (new Set(valid.map(p => p.f)).size < 3) return { ...counts, status: "insufficient", type: null };
  const fit = ["lowpass", "highpass"].map(t => search(valid, t)).sort((a, b) => a.score - b.score)[0];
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
  return { ...summary, status: measured ? "ok" : "no-crossing", type,
    fcHz, tauSeconds: 1 / (2 * Math.PI * fcHz), passbandDb, passbandRatio: 10 ** (passbandDb / 20),
    halfPowerDb: passbandDb - halfPower, crossing: measured,
    inlierRmsDb: rms(clean, "deltaDb"), inlierRmsDeg: rms(clean, "deltaDeg") };
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  try {
    if (process.argv.length !== 3) throw new Error("node tools/rc-fit.mjs points.json");
    const text = readFileSync(process.argv[2], "utf8").replace(/^\uFEFF/, "");
    const input = JSON.parse(text);
    const { points, source } = input?.format === "FDPOS.Bode.Reference" ? decodeReference(text) :
      Array.isArray(input) ? { points: input } : input;
    console.log(JSON.stringify({ source, ...fitRC(points) }, null, 2));
  } catch (error) {
    console.error(error.message);
    process.exitCode = 1;
  }
}
