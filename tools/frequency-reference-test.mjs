// Offline transfer metrology. All ADC pairs and native rows are generated in memory.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { compareSweeps, readSweep } from "./bode-compare.mjs";
import { analyzePulses } from "../web/pulse-analysis.mjs";
import { analyzeStepPair, stepCsv } from "../web/fpga-step.mjs";
import { fitRC } from "../web/rc-model.mjs";
import {
  analyzeCapture, averagePoint, compare, frequencyGrid, groupDelay, loopMargins,
  markers, refinement, relativeResponse, unwrapPhase
} from "../web/bode-analysis.mjs";
import {
  decodeProfile, decodeReference, encodeCsv, encodeProfile, encodeReference,
  encodeReport, encodeWave
} from "../web/bode-files.mjs";
import { runSweep } from "../web/bode-session.mjs";
import { waveHistory } from "../web/bode-view.mjs";
import { nativeTable } from "../web/bode-usb.mjs";

const tau = 2 * Math.PI, rad = Math.PI / 180;
const dB = x => 20 * Math.log10(x);
const arc = x => Math.atan2(Math.sin(x * rad), Math.cos(x * rad)) / rad;
const near = (x, y, error = 1e-10) => assert.ok(Number.isFinite(x) && Math.abs(x - y) <= error,
  String(x) + " vs " + y + ", tolerance " + error);

function sample(hz, response, {
  period = 49.35, n = 1073, detune = 1, outDetune = detune, origin = 1.04,
  noise = 0, third = 0, boxcar = 1, seed = 0x45982
} = {}) {
  const rate = hz * period;
  const pair = { hz, rate, boxcar, zero1: 16000, zero2: 16000,
    scale1: 0.00005, scale2: 0.000075, ch1: new Uint16Array(n), ch2: new Uint16Array(n) };
  function gaussian() {
    let v = -6;
    for (let i = 0; i < 12; ++i) {
      seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
      v += seed / 2 ** 32;
    }
    return v;
  }
  for (let i = 0; i < n; ++i) {
    let a = 0, b = 0;
    for (let j = 0; j < boxcar; ++j) {
      const t = tau * (i + j / boxcar) / period;
      const angle = origin + response.phase * rad + t * outDetune;
      a += Math.cos(origin + t * detune);
      b += Math.cos(angle) + third * Math.cos(3 * angle);
    }
    a = a / boxcar + (noise ? gaussian() * noise : 0);
    b = b / boxcar + (noise ? gaussian() * noise : 0);
    pair.ch1[i] = Math.round(pair.zero1 + (0.15 + 0.42 * a) / pair.scale1);
    pair.ch2[i] = Math.round(pair.zero2 + (-0.08 + 0.42 * response.mag * b) / pair.scale2);
  }
  return pair;
}

// Eliminate DC and the negative-frequency image algebraically. Direct complex
// projection gives X = (R A + T conjugate(A))/2 after centering. The estimator
// under test uses a different, iterative real-valued fit with unknown frequency.
function projection(pair, frequency) {
  function phasor(data, scale) {
    const n = data.length, mean = data.reduce((a, b) => a + b) / n;
    let x = 0, y = 0, a = 0, b = 0, u = 0, v = 0;
    for (let i = 0; i < n; ++i) {
      const t = -tau * i * frequency / pair.rate;
      const c = Math.cos(t), s = Math.sin(t);
      a += c; b += s;
      u += c * c - s * s; v += 2 * c * s;
      x += c * (data[i] - mean); y += s * (data[i] - mean);
    }
    const r = n - (a * a + b * b) / n;
    u -= (a * a - b * b) / n;
    v -= 2 * a * b / n;
    const den = r * r - u * u - v * v;
    assert.ok(den > 0.1 * n * n);
    return [2 * scale * ((r - u) * x - v * y) / den, 2 * scale * ((r + u) * y - v * x) / den];
  }
  const [a, b] = phasor(pair.ch1, pair.scale1), [c, d] = phasor(pair.ch2, pair.scale2);
  return { gain: dB(Math.hypot(c, d) / Math.hypot(a, b)), phase: Math.atan2(a*d - b*c, a*c + b*d) / rad };
}

function projections() {
  let total = 0, worstDb = 0, worstPhase = 0, worstFreq = 0;
  for (const period of [4, 4.01, 4.5, 5.25, 7.99, 8, 9.5, 16, 49.35, 95, 190.31]) {
    for (const cycles of [2, 2.5, 3.8, 8.2, 15.2, 31.9]) {
      for (const detune of [0.981, 1, 1.019]) {
        for (let i = 0; i < 8; ++i) {
          const hz = [10, 137, 12011, 30000000][i % 4];
          const response = { mag: 0.721, phase: 45 * i - 180 };
          const n = Math.max(16, Math.ceil(period * cycles));
          const pair = sample(hz, response, { n, detune, period, origin: i * 0.371 });
          const point = analyzeCapture(pair, hz), ideal = projection(pair, hz * detune);
          assert.equal(point.code, 0);
          near(ideal.gain, dB(response.mag), 0.002);
          near(arc(ideal.phase - response.phase), 0, 0.01);
          worstDb = Math.max(worstDb, Math.abs(point.gain - ideal.gain));
          worstPhase = Math.max(worstPhase, Math.abs(arc(point.phase - ideal.phase)));
          worstFreq = Math.max(worstFreq, Math.abs(point.measuredHz / hz - detune));
          ++total;
        }
      }
    }
  }
  assert.ok(worstDb < 0.002 && worstPhase < 0.01 && worstFreq < 0.00002);
  console.log("Projection matrix", total, { worstDb, worstPhase, worstFreq });
}

function reliability() {
  const hz = 1000, h = { mag: 0.72, phase: -130 };
  const measure = options => analyzeCapture(sample(hz, h, options), hz);
  for (const boxcar of [1, 3, 5, 12, 25, 50]) {
    const p = measure({ period: 64.23, detune: 0.987, boxcar });
    assert.equal(p.code, 0);
    near(p.vpp1, 0.84, 0.00002);
    near(p.vpp2, 0.84 * h.mag, 0.00002);
    near(p.dc1, 0.15, 0.00001);
    near(p.dc2, -0.08, 0.00001);
    near(p.phase, h.phase, 0.005);
  }
  for (const opts of [{ third: 0.18 }, { noise: 0.08 }]) assert.equal(measure(opts).code, 0);
  for (const [options, code] of [[{ n: 16 }, 3], [{ period: 3.99 }, 3], [{ detune: 1.021 }, 2],
    [{ outDetune: 1.036 }, 2], [{ noise: 0.21 }, 1], [{ third: 0.23 }, 1]]) {
    assert.equal(measure(options).code, code);
  }
  for (const ch of ["ch1", "ch2"]) {
    for (const rail of [0, 32192, 65535]) {
      const pair = sample(hz, h);
      pair[ch][531] = rail;
      assert.equal(analyzeCapture(pair, hz).code, 1);
    }
  }

  // At the physical ADC, cos((Fs-f)t+phi) and cos(ft-phi) are identical.
  const mirrored = sample(hz, h, { period: 64, origin: 0, outDetune: 63 });
  const principal = sample(hz, { mag: h.mag, phase: -h.phase }, { period: 64, origin: 0 });
  assert.deepEqual(mirrored.ch2, principal.ch2);

  // The full-resolution DPB7 reply on a software alias must fail the fit.
  const rate = 4750000, count = 23752, command = 3900, image = rate / 12 - command;
  const tone = f => Uint16Array.from({ length: count },
    (_, i) => Math.round(16000 + 10000 * Math.cos(tau * i * f / rate)));
  const full = { ch1: tone(command), ch2: tone(image), rate, zero1: 16000, zero2: 16000,
    scale1: 0.00005, scale2: 0.00005, boxcar: 1 };
  assert.equal(analyzeCapture(full, command).code, 2);
  console.log("Boxcar amplitude, rejection gates and alias limits OK");
}

const row = (hz, gain, phase) => ({ hz, gain, phase, code: 0 });

function analyticCurves() {
  const f0 = 100000;
  const threshold = Math.sqrt(10 ** 0.3 - 1);
  let worstQ = 0;
  for (const q of [0.25, 0.5, Math.SQRT1_2, 1, 3, 10, 50, 100]) {
    const extent = Math.asinh(1.7 / q);
    const points = Array.from({ length: 401 }, (_, i) => {
      const x = Math.exp((i - 200) / 200 * extent);
      const z = q * (x - 1 / x);
      return row(f0 * x, -10 * Math.log10(1 + z * z), -Math.atan(z) / rad);
    });
    const m = markers(points), band = m.levels[0], k = threshold / (2 * q);
    assert.ok(m.resonance && m.peak === 200 && band.crossings.length === 2);
    near(band.left / f0, Math.hypot(1, k) - k, 0.0001);
    near(band.right / f0, Math.hypot(1, k) + k, 0.0001);
    worstQ = Math.max(worstQ, Math.abs(m.q / (q / threshold) - 1));
    near(groupDelay(points)[200] * Math.PI * f0 / q, 1, 0.0002);
    const broken = points.map((p, i) => i === 199 ? { ...p, code: 1 } : p);
    assert.equal(markers(broken).q, null);
  }
  assert.ok(worstQ < 0.0002);
  // L(s) = 4/(1+s/w0)^3 has independent known 0 dB and -180 degree crossings.
  const loop = Array.from({ length: 401 }, (_, i) => {
    const x = 10 ** ((i - 200) / 200);
    return row(f0 * x, dB(4) - 30 * Math.log10(1 + x * x), arc(-3 * Math.atan(x) / rad));
  });
  const margins = loopMargins(loop);
  const x = Math.sqrt(4 ** (2 / 3) - 1);
  assert.equal(margins.length, 2);
  near(margins[0].hz / f0, x, 0.0001);
  near(margins[0].phaseMargin, 180 - 3 * Math.atan(x) / rad, 0.005);
  near(margins[1].hz / f0, Math.sqrt(3), 0.0001);
  near(margins[1].gainMargin, dB(2), 0.002);
  console.log("RLC, Q by -3 dB, group delay and loop margins OK", { worstQ });
}

function phaseRules() {
  const delay = 0.0007;
  const data = [80, 175, 411, 790, 1319, 1898, 2580, 3248].map(hz => {
    const measuredHz = 1.003 * hz;
    return { ...row(hz, 0, arc(-360 * measuredHz * delay)), measuredHz };
  });
  const phase = unwrapPhase(data), times = groupDelay(data);
  phase.forEach((p, i) => {
    near(p.phase, -360 * p.measuredHz * delay);
    if (i && i < phase.length - 1) near(times[i], delay, 1e-14);
    else assert.equal(times[i], null);
  });
  for (const broken of [{ code: 1 }, { measuredHz: null }, { gapBefore: true }, { phaseBreak: true }]) {
    const series = data.map((p, i) => i === 3 ? { ...p, ...broken } : p);
    assert.equal(groupDelay(series)[3], null);
  }
  const half = [row(100, 1, 0), row(200, 0, 180), row(300, -1, 170)];
  assert.equal(unwrapPhase(half)[1].phaseBreak, true);
  assert.equal(groupDelay(half)[1], null);
  assert.deepEqual(loopMargins(half), []);
  const avg = averagePoint([row(100, 0, 179.9), row(100, 0, -179.9)], 2);
  assert.equal(avg.code, 0);
  near(Math.abs(avg.phase), 180);
  near(avg.phaseSd, Math.SQRT2 * 0.1);
  near(avg.gain, dB(Math.cos(0.1 * rad)));
  const unstable = Array.from({ length: 32 }, (_, i) => row(100, 0, i % 2 ? 40 : -40));
  assert.equal(averagePoint(unstable, "auto").code, 5);
  assert.equal(averagePoint(unstable.slice(0, 4), 4).code, 4);
  console.log("Unwrap, half-turn ambiguity, uneven delay stencil and complex average OK");
}

function pairedTurns() {
  // Reverse a quantized waveform exactly about its zero, including any
  // quantization noise. Each pair of CH2 phasors must differ by half a turn.
  const length = 1024, zero = 16000, at = i => tau * i / 64 + .327;
  const samples = (amp, phi) => Uint16Array.from({ length }, (_, i) =>
    Math.round(zero + amp * Math.cos(at(i) + phi * rad)));
  const ch1 = samples(8300, 0);
  for (let phi = -180; phi < 180; ++phi) {
    const ch2 = samples(4600, phi);
    const a = { zero1: zero, zero2: zero, scale1: .0001, scale2: .0001, rate: 6400, ch1, ch2 };
    const b = { ...a, rate: 2 * a.rate, ch2: ch2.map(x => 2 * zero - x) };
    const p = analyzeCapture(a, 100), q = analyzeCapture(b, 200);
    assert.equal(p.code, 0);
    assert.equal(q.code, 0);
    near(Math.abs(p.phase - q.phase), 180, 1e-12);
    assert.equal(unwrapPhase([p, q])[1].phaseBreak, true);
  }

  // The two absolute slopes are each resolvable. Their difference can
  // exceed 180 degrees per step in either direction.
  let checked = 0, worst = 0;
  for (const source of ["usb", "table"]) {
    const config = { from: 100, to: 400, source, points: 4, spacing: "linear", vpp: 1, averages: 1, wait: 0 };
    const branch = (initial, slope) => Array.from({ length: 4 }, (_, i) => {
      const hz = 100 + 100 * i, angle = initial + slope * i;
      return source === "usb" ? { ...row(hz, 0, arc(angle)), measuredHz: hz } : row(hz, 0, angle);
    });
    for (let a = -179; a <= 179; a += 7) for (let b = -178; b <= 179; b += 11) {
      if (Math.abs(a - b) === 180) continue;
      const transfer = relativeResponse(branch(-139.25, a), config, { source, config, points: branch(92.375, b) });
      assert.equal(transfer.matched, 4);
      const lifted = unwrapPhase(transfer.points);
      for (let i = 0; i < 4; ++i) {
        const expected = arc(-139.25 - 92.375) + i * (a - b);
        worst = Math.max(worst, Math.abs(lifted[i].phase - expected));
        checked++;
      }
      if (Math.abs(a - b) > 180) assert.ok(groupDelay(transfer.points).every(x => x == null));
    }
  }
  assert.ok(worst < 1e-9);
  console.log("Exact Q6 half-turns and relative phase increments", { checked, worst });
}

function exportedRows(text, separator = ";") {
  const lines = text.replace(/\r?\n$/, "").split(/\r?\n/);
  const index = lines.findIndex(line => line.startsWith("Index" + separator));
  assert.ok(index > 0);
  const head = lines[index].split(separator);
  return lines.slice(index + 1).map(line => {
    const fields = line.split(separator);
    assert.equal(fields.length, head.length);
    return Object.fromEntries(head.map((k, j) => [k, fields[j]]));
  });
}

async function studioWorkflow() {
  const profile = { from: 100, to: 100000, points: 31, spacing: "log", refine: true,
    fromUnit: "Hz", toUnit: "kHz", averages: "auto", wait: 50, vpp: 0.84, offset: 0,
    gainTol: 0.05, phaseTol: 0.3 };
  assert.deepEqual(decodeProfile(encodeProfile(profile)), profile);
  const config = { ...profile, source: "demo" };
  const expected = frequencyGrid(config);
  const captured = [], waves = waveHistory();
  let stopped = 0, calls = 0;
  const source = {
    capture(hz, settings, repeat) {
      assert.equal(settings.vpp, profile.vpp);
      if (!repeat) captured.push(hz);
      const x = hz / 10000;
      return sample(hz, { mag: 1 / Math.hypot(1, x), phase: -Math.atan(x) / rad },
        { noise: 0.00015, seed: ++calls });
    },
    stop() { ++stopped; }
  };
  const points = await runSweep(source, config, {
    onPoint({ capture }) {
      waves.add(capture.hz, capture);
      assert.equal(capture.repeats, 4);
    }
  });
  assert.equal(stopped, 1);
  assert.equal(calls, points.length * 4);
  assert.ok(points.length > expected.length);
  assert.deepEqual(captured.slice(0, expected.length), expected);
  const initial = points.filter(p => expected.includes(p.hz));
  assert.deepEqual(captured.slice(expected.length), refinement(initial));
  assert.deepEqual(points.map(p => p.hz), waves.frequencies());
  for (const p of points) {
    const x = p.hz / 10000;
    assert.equal(p.code, 0);
    near(p.gain, -dB(Math.hypot(1, x)), 0.002);
    near(p.phase, -Math.atan(x) / rad, 0.01);
    near(p.measuredHz / p.hz, 1, 0.000005);
  }
  const baseline = decodeReference(encodeReference(points, config));
  const result = compare(points, baseline.points, config);
  assert.equal(result.status, "PASS");
  const relative = relativeResponse(points, config, baseline);
  assert.equal(relative.matched, points.length);
  for (const p of relative.points) {
    near(p.gain, 0);
    near(p.phase, 0);
  }
  const m = markers(points, "lf");
  m.delays = groupDelay(points);
  m.margins = loopMargins(points);
  near(m.levels[0].right / 10000, Math.sqrt(10 ** 0.3 - 1), 0.003);
  const csv = encodeCsv(points, config, m, result);
  const report = encodeReport(points, config, m, result);
  assert.match(csv, /SIMULATED/);
  assert.match(report, /H=CH2\/CH1; CH2_lag_negative/);
  const rows = exportedRows(csv);
  assert.equal(rows.length, points.length);
  assert.deepEqual(rows, exportedRows(report, "\t"));
  rows.forEach((r, i) => {
    assert.equal(+r.Set_Hz, points[i].hz);
    near(+r.Measured_Hz, points[i].measuredHz);
    near(+r.Gain_dB, points[i].gain);
    near(+r.Phase_deg, points[i].phase);
    assert.equal(r.Result, "PASS");
    assert.equal(r.Group_delay_s, String(m.delays[i] ?? ""));
  });

  // One waveform is the final capture of a point, not its complex mean.
  const wave = waves.get(10000);
  const lines = encodeWave(wave, config.source).trimEnd().split(/\r?\n/);
  assert.equal(lines.length, 3 + wave.ch1.length);
  assert.match(lines[1], /Sample|Rate|rate/);
  for (const i of [0, 257, wave.ch1.length - 1]) {
    const [time, v1, v2, a, b] = lines[i + 3].split(";").map(Number);
    near(time, i / wave.rate, 1e-14);
    assert.equal(a, wave.ch1[i]);
    assert.equal(b, wave.ch2[i]);
    near(v1, (a - wave.zero1) * wave.scale1);
    near(v2, (b - wave.zero2) * wave.scale2);
  }

  const signal = new AbortController();
  await assert.rejects(runSweep(source, config, {
    signal: signal.signal, onProgress() { signal.abort(); }
  }), { name: "AbortError" });
  assert.equal(stopped, 2);
  assert.equal(calls, points.length * 4);
  console.log("Studio RC sweep through profile, adaptive grid, reference, CSV, report and wave OK",
    { points: points.length, captures: calls });
}

async function repeatedFrequencies() {
  const profile = { from: 990, to: 1020, fromUnit: "Hz", toUnit: "Hz", points: 4, spacing: "linear",
    vpp: 0.84, offset: 0, averages: 1, wait: 0, refine: false, gainTol: 0.1, phaseTol: 0.5, source: "demo" };
  const expected = [[990, -10, -149], [1005, -9, -170], [1005, 3, 170], [1020, -8, 169]];
  const waves = waveHistory();
  let stopped = 0;
  const source = {
    capture(hz) {
      const [actual, gain, phase] = expected[(hz - profile.from) / 10];
      return sample(actual, { mag: 10 ** (gain / 20), phase });
    },
    stop() { ++stopped; }
  };
  const points = await runSweep(source, profile, {
    onPoint({ capture }) { waves.add(capture.hz, capture); }
  });
  assert.equal(stopped, 1);
  assert.deepEqual(waves.frequencies(), [990, 1000, 1010, 1020]);
  for (const [i, p] of points.entries()) {
    const [f, gain, phase] = expected[i], capture = waves.get(p.hz);
    const ideal = projection(capture, f);
    near(ideal.gain, gain, .002);
    near(ideal.phase, phase, .005);
    near(p.gain, ideal.gain, .001);
    near(p.phase, ideal.phase, .002);
    near(p.measuredHz, f, .001);
    assert.ok(encodeWave(capture, profile.source).includes("Frequency_Hz=" + p.hz + ";"));
  }
  assert.equal(points[1].measuredHz, points[2].measuredHz);
  const m = { ...markers(points), delays: groupDelay(points), margins: loopMargins(points) };
  assert.equal(m.q, null);
  assert.equal(m.levels[0].left, null);
  near(m.levels[0].right, Math.exp((8 * Math.log(1010) + 3 * Math.log(1020)) / 11), .002);
  assert.equal(m.margins.length, 1);
  assert.deepEqual(m.delays, [null, null, null, null]);
  near(unwrapPhase(points)[2].phase, 170, .005);
  const ref = decodeReference(encodeReference(points, profile));
  assert.equal(relativeResponse(points, profile, ref).points[2].gapBefore, true);
  assert.equal(compare([row(1005, 0, 0)], ref.points, profile).rows[0].status, "NO_REFERENCE");
  const csv = exportedRows(encodeCsv(points, profile, m));
  assert.deepEqual(csv.map(r => +r.Set_Hz), waves.frequencies());
  assert.equal(csv[1].Measured_Hz, csv[2].Measured_Hz);
  assert.ok(csv.every(r => !r.Group_delay_s));
  console.log("Repeated measured frequency, two independent records, no false interpolation OK");
}

async function nativeRows(from, to, values) {
  // Byte-level, in-memory reply for the two published DBT7 reads.
  const id = 21;
  const info = new DataView(new ArrayBuffer(24));
  [0x37544244, id, values.length, from, to, 1000].forEach((v, i) => info.setUint32(4*i, v, true));
  const data = new DataView(new ArrayBuffer(12 * values.length));
  values.forEach(([gain, phase], i) => {
    data.setFloat64(12 * i, gain, true);
    data.setInt32(12 * i + 8, phase, true);
  });
  const commands = [];
  const memory = { device: { async controlTransferIn({ request, value }, size) {
    commands.push(request);
    if (request === 0x5a) {
      assert.equal(value, 0);
      assert.equal(size, info.byteLength);
      return { status: "ok", data: info };
    }
    assert.equal(request, 0x5b);
    assert.equal(value >>> 8, id);
    const offset = (value & 255) * 4096;
    assert.equal(size, Math.min(4096, data.byteLength - offset));
    return { status: "ok", data: new DataView(data.buffer, offset, size) };
  } } };
  const reply = await nativeTable(memory, new AbortController().signal);
  assert.deepEqual(commands, [0x5a, ...Array(Math.ceil(data.byteLength / 4096)).fill(0x5b), 0x5a]);
  return reply;
}

async function nativeExport() {
  const values = [[-18, -30], [-3, -95], [0, -32767], [-4, -212], [0, -32768], [-25, -291]];
  const from = 1000000, to = 50000000;
  const { points } = await nativeRows(from, to, values);
  assert.deepEqual(points.map(p => p.code), [0, 0, 7, 0, 1, 0]);
  assert.equal(points[2].gain, 0);
  assert.equal(points[2].phase, null);
  assert.equal(points[4].gain, null);
  assert.equal(points.at(-1).hz, to);
  const config = { source: "table", from, to, vpp: 1 };
  const ref = decodeReference(encodeReference(points, config));
  assert.deepEqual(ref.points, points);
  const m = markers(points);
  m.delays = groupDelay(points, true);
  assert.equal(m.peak, 2);
  assert.ok(m.delays.every(p => p === null));
  const csv = encodeCsv(points, config, m);
  assert.match(csv, /Rejection_code_7=gain_only/);
  const rows = exportedRows(csv);
  assert.equal(rows[2].Gain_dB, "0");
  assert.equal(rows[2].Phase_deg, "");
  assert.equal(rows[3].Phase_deg, "-212");
  assert.equal(rows[4].Gain_dB, "");
  assert.equal(rows[4].Phase_deg, "");
  for (const n of [20, 100, 500]) {
    const grid = Array.from({ length: n + 1 }, (_, i) =>
      Math.round(Math.exp(((n - i) * Math.log(10) + i * Math.log(14)) / n)));
    const identical = grid.map(f => [-6 * Math.abs(f - 12), -f]);
    const records = await nativeRows(10, 14, identical);
    assert.equal(records.rows, n + 1);
    assert.deepEqual(records.points.map(p => p.hz), [10, 11, 12, 13, 14]);
    const band = markers(records.points);
    near(band.levels[0].left, Math.sqrt(11 * 12));
    near(band.levels[0].right, Math.sqrt(12 * 13));
    const native = { source: "table", from: 10, to: 14, spacing: "log", points: n + 1, vpp: 1 };
    const exportRows = exportedRows(encodeCsv(records.points, native, band));
    assert.deepEqual(exportRows.map(r => +r.Table_Hz), [10, 11, 12, 13, 14]);
    assert.ok(exportRows.every(r => r.Measured_Hz === ""));
    const mixed = grid.map((f, i) => {
      const tail = grid[i + 1] !== f;
      if (f === 14 || (tail && f === 11)) return [0, -32768];
      if (f === 13 || (tail && f === 12)) return [-i / 10, -32767];
      return [-i / 10, -i];
    });
    const merged = (await nativeRows(10, 14, mixed)).points;
    assert.deepEqual(merged.map(p => p.code), [0, 0, 0, 7, 1]);
    const chosen = [grid.lastIndexOf(10), grid.lastIndexOf(11) - 1, grid.lastIndexOf(12) - 1, grid.lastIndexOf(13)];
    for (const [i, j] of chosen.entries()) {
      near(merged[i].gain, -j / 10);
      assert.equal(merged[i].phase, i === 3 ? null : -j);
    }
    assert.equal(merged[4].gain, null);
  }
  console.log("Native table, duplicate commands, missing phase, unwrapped turns and gap export OK");
}


// Phase-only interpolation uses neither the fitted passband nor its weights.
function minus45(points) {
  for (let i = 1; i < points.length; ++i) {
    const a = points[i - 1], b = points[i];
    if (a.code || b.code || a.phase < -45 || b.phase > -45) continue;
    const t = (-45 - a.phase) / (b.phase - a.phase);
    return Math.exp(Math.log(a.measuredHz) * (1 - t) + Math.log(b.measuredHz) * t);
  }
}

// A separately digitised pulse checks the measured product fc * T. The
// transfer fit and the edge detector do not share waveforms or settings.
function pulseBandwidth() {
  let total = 0, worst = 0;
  for (const [rate, samples] of [[19000, 20], [2375000, 47.5], [475000000, 91.73]]) {
    const seconds = samples / rate, fc = 1 / (tau * seconds);
    const points = Array.from({ length: 31 }, (_, i) => {
      const hz = Math.round(fc * 10 ** ((i - 15) / 15)), x = hz / fc;
      return analyzeCapture(sample(hz, { mag: 1 / Math.hypot(1, x), phase: -Math.atan(x) / rad }), hz);
    });
    const fit = fitRC(points);
    assert.equal(fit.status, "ok");
    assert.equal(fit.type, "lowpass");
    near(fit.fcHz / fc, 1, 0.00005);
    for (const shift of [0, 0.173, 0.49, 0.704, 0.999]) {
      const input = k => -Math.expm1(-Math.max(0, k - shift) / samples);
      const pulse = Uint16Array.from({ length: 8192 }, (_, i) =>
        Math.round(8000 + 8000 * (input(i - 2048) - input(i - 5120))));
      const capture = { deep: true, synthetic: true, h: { rate, enabled: 1, channel: 0, unit: 64,
        ydiv: 63, zero: [125], scale: [504000], samples: pulse.length },
        traces: [{ index: 0, full: { channels: [pulse] }, clip: [false] }] };
      for (const percent of [10, 20]) {
        const { rise, fall } = analyzeStepPair(capture, { percent });
        for (const [one, mate] of [[rise, fall], [fall, rise]]) {
          assert.equal(one.events.length, 1);
          assert.equal(one.problems, 0);
          const ev = one.events[0];
          assert.equal(ev.mate, 0);
          const expected = Math.log((100 - percent) / percent) / tau;
          const relative = fit.fcHz * ev.duration * 1e-9 / expected - 1;
          worst = Math.max(worst, Math.abs(relative));
          const [header, data] = stepCsv(one, mate).trim().split(/\r?\n/).map(s => s.split(","));
          near(Number(data[header.indexOf("duration_ns")]), ev.duration);
          near(Number(data[header.indexOf("paired_duration_ns")]), mate.events[0].duration);
          ++total;
        }
      }
    }
  }
  assert.equal(total, 60);
  assert.ok(worst < 0.001, String(worst));
  console.log("Frequency/step RC product, both polarities and threshold pairs", { total, worst });
}

// The shift of like edges and the phase of a rectangular pulse's first
// harmonic answer different questions. TIM2 provides both test cases.
function pulsePhase() {
  let total = 0;
  for (const [hz, rate, a, b, delay] of [
    [1000, 2375000, .5, .5, 0], [1000, 2375000, .5, .5, .25],
    [1000, 2375000, .25, .75, 0], [8e6 / 8394, 2375000, .5, .5, 0],
    [10000, 23750000, .5, .5, .25], [100000, 237500000, .5, .5, -.25]
  ]) for (const origin of [.013, .193, .437, .91]) {
    const n = 23752, period = rate / hz;
    const pulse = (duty, offset) => Uint16Array.from({ length: n }, (_, i) => {
      const t = origin + (i % period) / period - offset;
      return t - Math.floor(t) < duty ? 24000 : 9000;
    });
    const pair = { rate, boxcar: 1, ch1: pulse(a, 0), ch2: pulse(b, delay),
      zero1: 16064, zero2: 16064, scale1: .0001, scale2: .0001 };
    const rise = analyzePulses(pair), fall = analyzePulses(pair, "falling");
    for (const [measurement, turns] of [[rise, delay], [fall, delay + b - a]]) {
      assert.ok(measurement.matched >= 2 && Number.isFinite(measurement.phase_deg));
      near(arc(measurement.phase_deg + 360 * turns), 0, 360 / period + .001);
      near(measurement.ch1.duty, 100 * a, .05);
      near(measurement.ch2.duty, 100 * b, .05);
    }
    const harmonic = projection(pair, hz);
    near(arc(harmonic.phase + 360 * delay + 180 * (b - a)), 0, .2);
    assert.equal(analyzeCapture(pair, Math.round(hz)).code, 1);
    if (hz === 1000) {
      // At 2.375 MS/s, keeping every 25th sample folds the 94th and
      // 96th harmonics onto the fundamental. Use ten complete periods.
      const tone = k => {
        let c = 0, s = 0;
        for (let i = 0; i < 10 * period; ++i) {
          const t = tau * k * i / period;
          c += pair.ch1[i] * Math.cos(t);
          s += pair.ch1[i] * Math.sin(t);
        }
        return Math.hypot(c, s);
      };
      // An odd number of samples per period cannot represent a 50%
      // pulse exactly. Evaluate the geometric sum at the integer width.
      const ref = tone(1), width = pair.ch1.slice(0, period).filter(v => v === 24000).length;
      assert.ok(Math.abs(width - a * period) < 1);
      const response = k => Math.sin(k * Math.PI * width / period) / Math.sin(k * Math.PI / period);
      for (const k of [94, 96]) {
        near(tone(k) / ref, Math.abs(response(k) / response(1)), 1e-10);
      }
    }
    ++total;
  }
  console.log("Pulse edge delay, first harmonic phase and decimation images", { total });
}

function singlePole() {
  const corner = 12000;
  for (const low of [true, false]) {
    const points = Array.from({ length: 61 }, (_, i) => {
      const hz = Math.round(corner * 10 ** ((i - 30) / 20));
      const measuredHz = 1.004 * hz, x = measuredHz / corner;
      const mag = 0.81 * (low ? 1 : x) / Math.hypot(1, x);
      const phase = (low ? 0 : 90) - Math.atan(x) / rad;
      return { ...row(hz, dB(mag), phase), measuredHz };
    });
    const fit = fitRC(points);
    assert.equal(fit.status, "ok");
    assert.equal(fit.type, low ? "lowpass" : "highpass");
    near(fit.fcHz / corner, 1, 1e-6);
    near(fit.passbandRatio, 0.81, 1e-6);
    near(fit.tauSeconds, 1 / (tau * corner), 1e-10);
    near(fit.halfPowerDb, dB(0.81 / Math.SQRT2), 1e-5);
  }
  const load = name => readSweep(readFileSync(new URL("../docs/evidence/plus-t8/" + name + ".json", import.meta.url)));
  const through = load("direct-10x");
  assert.notEqual(fitRC(through.points).status, "ok");
  const wide = load("rc-330-4u7"), narrow = load("rc-70-130");
  const report = compareSweeps(wide, narrow, { rc: true });
  assert.equal(report.paired, 1);
  for (const [curve, summary] of [[wide, report.a], [narrow, report.b]]) {
    const p = curve.points, phaseHz = minus45(p), fit = fitRC(p);
    assert.equal(fit.status, "ok");
    near(fit.fcHz, summary.rc.fcHz);
    near(fit.fcHz / phaseHz, 1, 0.01);
    const archive = readSweep(encodeCsv(p, curve.config, { ...markers(p), delays: groupDelay(p) }));
    assert.equal(compareSweeps(curve, archive).identical, true);
    console.log("Archived RC", p.length, "points", { phaseHz, fcHz: fit.fcHz,
      halfPowerHz: fit.crossing.hz, outliers: fit.outliers.length });
  }
}

projections();
reliability();
analyticCurves();
phaseRules();
pairedTurns();
singlePole();
pulseBandwidth();
pulsePhase();
await studioWorkflow();
await repeatedFrequencies();
await nativeExport();
