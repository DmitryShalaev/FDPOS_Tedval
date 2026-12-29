// Standalone browser DSP checks. No device, DOM or simulated I/O required.
import assert from "node:assert/strict";
import {
  frequencyGrid, refinement, analyzeCapture, averagePoint, markers, compare, unwrapPhase, loopMargins, groupDelay, relativeResponse
} from "../web/bode-analysis.mjs";

function near(actual, expected, tolerance = 1e-8) {
  assert.ok(Number.isFinite(actual) && Math.abs(actual - expected) <= tolerance,
    String(actual) + " vs " + expected + " (tolerance " + tolerance + ")");
}

function point(hz, gain = 0, phase = 0, code = 0) {
  return { hz, measuredHz: hz, gain, phase, code, vpp1: 1, vpp2: 10 ** (gain / 20) };
}

function gridTests() {
  assert.deepEqual(frequencyGrid({ from: 10, to: 10000, points: 4 }), [10, 100, 1000, 10000]);
  assert.deepEqual(frequencyGrid({ from: 10, to: 13, points: 501 }), [10, 11, 12, 13]);
  assert.deepEqual(frequencyGrid({ from: 12.5, to: 12.5 }), [13]);
  assert.deepEqual(frequencyGrid({ from: 10.1, to: 10.4, points: 2 }), [10]);
  // Fractional settings survive profile import. Comparisons must keep
  // the actual rounded commands, including a sweep reduced to one row.
  for (const [from, to] of [[12.5, 12.5], [10.1, 10.4], [1000.1, 9999.9]])
    for (const spacing of ["linear", "log"]) {
      const config = { from, to, spacing, points: 7, source: "usb", averages: 1, vpp: 1, wait: 0 };
      const grid = frequencyGrid(config);
      const samples = [...grid, grid.at(-1) + 1].map(hz => ({ hz, measuredHz: hz, code: 0, phase: 15, gain: 1 }));
      const ratio = relativeResponse(samples, config, { source: "usb", config, points: samples });
      assert.equal(ratio.matched, grid.length);
      assert.ok(ratio.points.slice(0, -1).every(p => p.code === 0 && p.gain === 0 && p.phase === 0));
      assert.equal(ratio.points.at(-1).code, 6);
    }
  assert.deepEqual(frequencyGrid({ from: 30_000_000 }), [30_000_000]);
  assert.deepEqual(frequencyGrid({ from: 9e6, to: 10e6, points: 3, spacing: "linear" }),
    [9e6, 9.5e6, 10e6]);
  // 10 + 7 * 16.5 = 125.5 Hz. Use the same tie rule as the end frequencies.
  assert.equal(frequencyGrid({ from: 10, to: 175, points: 11, spacing: "linear" })[7], 126);
  for (const from of [null, 0, 9.99, -10, 30_000_000.01, NaN, Infinity, "1000"]) {
    assert.throws(() => frequencyGrid({ from }), RangeError);
  }
  for (const points of [0, 1, 2.5, 502, NaN]) {
    assert.throws(() => frequencyGrid({ from: 10, to: 500, points }), RangeError);
  }
  assert.throws(() => frequencyGrid({ from: 30, to: 20, points: 2 }), RangeError);
  assert.throws(() => frequencyGrid({ from: 10, to: 10e7, points: 2 }), RangeError);
  assert.throws(() => frequencyGrid({ from: 10, to: 100, points: 2, spacing: "?" }), RangeError);
  for (const spacing of ["log", "linear"]) {
    for (const points of [2, 3, 32, 127, 500, 501]) {
      for (const [from, to] of [[10, 30e6], [10, 11], [29999990, 30e6], [129.8, 151.5]]) {
        const grid = frequencyGrid({ from, to, points, spacing });
        assert.ok(grid.length <= points);
        assert.equal(grid[0], Math.round(from));
        assert.equal(grid.at(-1), Math.round(to));
        assert.ok(grid.every((v, i) => Number.isInteger(v) && (!i || v > grid[i - 1])));
      }
    }
  }
  const coarse = [point(10, 0, 179), point(100, 0.75, -173), point(200, 1.51, -173),
    point(400, 1.51, 178), point(700, -20, 0, 1), point(800), point(801, -15)];
  assert.deepEqual(refinement(coarse), [141, 283]);
  assert.deepEqual(refinement(coarse, 501, "linear"), [150, 300]);
  assert.deepEqual(refinement(coarse, 8, "linear"), [300]);
  assert.throws(() => refinement(coarse, 501, "?"), RangeError);
  assert.deepEqual(refinement(coarse, 8), [283]);
  assert.deepEqual(refinement(coarse, 7), []);
  const full = frequencyGrid({ from: 10, to: 30e6, points: 501, spacing: "linear" });
  assert.deepEqual(refinement(full.map((hz, i) => point(hz, i))), []);
}

function capture({
  freq = 12000, freq2 = freq, rate = 1_000_000, n = 2048,
  zero1 = 16000, zero2 = 14200, scale1 = 1 / 4096, scale2 = 1 / 8192,
  amp1 = 4096, amp2 = 4096, phase = -45, start = 1.234,
  noise = 0, harmonic = 0, bias1 = 130, bias2 = -180
} = {}) {
  const ch1 = new Uint16Array(n), ch2 = new Uint16Array(n);
  let seed = 355;
  const jitter = () => noise * ((seed = (1664525 * seed + 1013904223) >>> 0) / 2**31 - 1);
  for (let i = 0; i < n; ++i) {
    const t = 2 * Math.PI * i / rate;
    const a = start + t * freq, b = start + t * freq2 + phase * Math.PI / 180;
    ch1[i] = Math.round(zero1 + bias1 + amp1 * Math.sin(a) + jitter());
    ch2[i] = Math.round(zero2 + bias2 + amp2 * (Math.sin(b) + harmonic * Math.sin(3 * b)) + jitter());
  }
  return { ch1, ch2, rate, zero1, zero2, scale1, scale2 };
}

function signalTests() {
  for (const [freq, rate, n] of [
    [10, 190, 2048], [12e3, 1e6, 2048], [12e3, 49_200, 16],
    [30e6, 120e6, 4096], [30e6, 475e6, 2001], [1e6, 19e9, 201000]
  ]) {
    for (const phase of [-179.9, -90, -45, -21, 0, 80, 175]) {
      const raw = capture({ freq, rate, n, phase });
      const p = analyzeCapture(raw, freq);
      assert.equal(p.code, 0);
      assert.equal(p.hz, freq);
      near(p.measuredHz, freq, freq * 0.00002);
      near(p.vpp1, 2, 0.001);
      near(p.vpp2, 1, 0.001);
      near(p.dc1, 130 * raw.scale1, 0.0002);
      near(p.dc2, -180 * raw.scale2, 0.0002);
      near(p.gain, 20 * Math.log10(0.5), 0.003);
      near(p.phase, phase, 0.02);
    }
  }
  const through = capture({ noise: 20, phase: 0, scale2: 1 / 4096 });
  const snapshot = through.ch1.slice();
  const p = analyzeCapture(through, 12000);
  assert.equal(p.code, 0);
  near(p.gain, 0, 0.005);
  near(p.phase, 0, 0.03);
  assert.deepEqual(through.ch1, snapshot);
  const jitter = analyzeCapture(capture({ freq: 11987, noise: 5 }), 12000);
  assert.equal(jitter.hz, 12000);
  near(jitter.measuredHz, 11987, 0.02);
  near(jitter.phase, -45, 0.02);
  // The first falling edge can recross the threshold many times before
  // the low arm is reached in a short, heavily oversampled capture.
  const slow = analyzeCapture(capture({ rate: 48e6, n: 8200, start: 3, noise: 50, freq: 12060 }), 12000);
  assert.equal(slow.code, 0);
  near(slow.measuredHz, 12060, 0.5);
  const noise = analyzeCapture(capture({ amp1: 0, amp2: 0, noise: 2000 }), 12000);
  assert.equal(noise.code, 1);
  assert.equal(noise.measuredHz, null);
  for (const opts of [{ amp1: 0 }, { amp2: 50 }, { harmonic: 0.4 }]) {
    assert.equal(analyzeCapture(capture(opts), 12000).code, 1);
  }
  for (const limit of [0, 32192, 65535]) {
    const clipped = capture();
    clipped.ch2[310] = limit;
    const p = analyzeCapture(clipped, 12000);
    assert.equal(p.code, 1);
    assert.equal(limit === 0 ? p.min2 : p.max2, limit);
  }
  for (const opts of [{ freq: 12800 }, { freq2: 11300 }]) {
    assert.equal(analyzeCapture(capture(opts), 12000).code, 2);
  }
  for (const opts of [
    { rate: 96000, n: 16, start: 3 * Math.PI / 8, phase: -90, freq2: 12600 },
    { rate: 48000, n: 16, start: 0, phase: -144, freq2: 12300 }
  ]) {
    assert.equal(analyzeCapture(capture(opts), 12000).code, 2);
    assert.equal(analyzeCapture(capture({ ...opts, freq2: 12000 }), 12000).code, 0);
  }
  for (const opts of [{ n: 15 }, { n: 120 }, { rate: 47999 }]) {
    assert.equal(analyzeCapture(capture(opts), 12000).code, 3);
  }
  for (const opts of [{ scale1: 0 }, { zero2: NaN }, { scale2: Infinity }, { rate: 0 },
    { correction: 0 }, { correction: -1 }, { correction: NaN }, { correction: Infinity }]) {
    assert.throws(() => analyzeCapture({ ...through, ...opts }, 12000), RangeError);
  }
  assert.throws(() => analyzeCapture({ ...through, ch2: new Uint16Array(3) }, 12000), TypeError);
}

function decimationTests() {
  const setHz = 12000, freq = 12216;
  for (const [cycles, boxcar] of [[4, 8], [64, 2], [64, 50]]) {
    const rate = setHz * cycles, n = 4097, x = Math.PI * setHz / rate;
    const correction = boxcar * Math.sin(x / boxcar) / Math.sin(x);
    // Generate full-rate samples, then perform the same integer averaging
    // as EP0. Include a frequency mismatch within the accepted ±2% range.
    const raw = capture({ freq, rate: rate * boxcar, n: n * boxcar,
      amp1: 8192, amp2: 8192, bias1: -1024, bias2: 2048 });
    const compress = data => Uint16Array.from({ length: n }, (_, i) => {
      let sum = 0;
      for (let j = 0; j < boxcar; ++j) sum += data[i * boxcar + j];
      return Math.round(sum / boxcar);
    });
    const pair = { ...raw, rate, correction, ch1: compress(raw.ch1), ch2: compress(raw.ch2) };
    const old = analyzeCapture(pair, setHz);
    const p = analyzeCapture({ ...pair, boxcar }, setHz);
    assert.equal(p.code, 0);
    assert.equal(old.acCorrection, correction);
    const measured = Math.PI * p.measuredHz / rate;
    near(p.acCorrection, boxcar * Math.sin(measured / boxcar) / Math.sin(measured), 1e-14);
    near(p.measuredHz, freq, .01);
    near(p.vpp1, 4, .0001);
    near(p.vpp2, 2, .0001);
    near(p.dc1, -.25, .00015);
    near(p.dc2, .25, .0001);
    near(p.gain, old.gain, 1e-12);
    near(p.phase, old.phase, 1e-12);
    if (cycles === 4) assert.ok(Math.abs(old.vpp1 - 4) > .01);
    pair.ch1[0] = 0;
    const alt = analyzeCapture({ ...pair, boxcar }, setHz);
    assert.equal(alt.code, 1);
    near(alt.vpp2, 2, .0001);
  }
  for (const boxcar of [0, -1, 51, 2.5, "12", NaN]) {
    assert.throws(() => analyzeCapture({ ...capture(), boxcar }, setHz), RangeError);
  }
}

function dcTests() {
  // A deliberately non-integral 2.4-cycle window. A plain mean would bias
  // the measured DC by over 0.05 V on CH1, even without any random noise.
  const raw = capture({ n: 200, bias1: -2048, bias2: 6144, start: 0 });
  const mean = raw.ch1.reduce((sum, value) => sum + value - raw.zero1, 0) * raw.scale1 / raw.ch1.length;
  assert.ok(Math.abs(mean + 0.5) > 0.05);
  const p = analyzeCapture({ ...raw, correction: 1.05 }, 12000);
  assert.equal(p.code, 0);
  near(p.dc1, -0.5, 0.0001);
  near(p.dc2, 0.75, 0.0001);
  near(p.vpp1, 2.10, 0.0001);
  near(p.vpp2, 1.05, 0.0001);
  near(p.phase, -45, 0.01);
  near(p.gain, 20 * Math.log10(0.5), 0.001);
  const q = analyzeCapture({ ...capture({ n: 200, bias1: 2048, bias2: -2048 }), correction: 1.05 }, 12000);
  const avg = averagePoint([p, q], 2);
  assert.equal(avg.code, 0);
  near(avg.dc1, 0, 0.0001);
  near(avg.dc2, 0.25, 0.0001);
  assert.equal(averagePoint([p, { ...q, dc2: null }], 2).dc2, null);
  for (const bad of [1, 2]) {
    const clipped = capture({ bias1: -2048, bias2: 6144 });
    clipped["ch" + bad][42] = 0;
    const rejected = analyzeCapture(clipped, 12000);
    assert.equal(rejected.code, 1);
    assert.equal(rejected["dc" + bad], null);
    near(rejected["dc" + (3 - bad)], bad === 1 ? 0.75 : -0.5, 0.0001);
    assert.equal(rejected.gain, null);
    assert.equal(rejected.phase, null);
  }
}

function repeatTests() {
  assert.equal(averagePoint([]).done, false);
  const off = averagePoint([point(10)], 1);
  assert.equal(off.done, true);
  assert.equal(off.gainSd, null);
  assert.equal(off.phaseSd, null);
  const basic = { hz: 100, phase: 0, gain: 0, code: 0 };
  const missing = averagePoint([basic, point(100)], 2);
  for (const key of ["vpp1", "vpp2", "measuredHz", "dc1", "dc2"]) assert.equal(missing[key], null);
  assert.throws(() => averagePoint([point(10)], 3), RangeError);
  assert.throws(() => averagePoint([point(10), point(11)], 2), RangeError);
  const repeat = averagePoint([point(10, 0, 179.9), point(10, 0, -179.9)], 2);
  near(Math.abs(repeat.phase), 180);
  near(repeat.phaseSd, Math.SQRT2 * 0.1);
  near(repeat.gain, 20 * Math.log10(Math.cos(Math.PI / 1800)));
  assert.equal(repeat.code, 0);
  const unstable = averagePoint([point(10), point(10, 20 * Math.log10(2))], 2);
  near(unstable.gain, 20 * Math.log10(1.5));
  assert.equal(unstable.code, 4);
  assert.equal(averagePoint([point(10), point(10, 0, 1)], 2).code, 4);
  assert.equal(averagePoint([point(10), point(10, 0, 0, 2)], "auto").code, 2);
  for (const [spread, count, code] of [
    [0, 4, 0], [0.04, 8, 0], [0.06, 16, 0], [0.09, 32, 0], [0.10, 32, 4], [0.2, 32, 5]
  ]) {
    const readings = [];
    for (let i = 1; i <= count; ++i) {
      const p = point(100, i % 2 ? spread : -spread);
      readings.push(p);
      const avg = averagePoint(readings, "auto");
      assert.equal(avg.done, i === count);
      assert.equal(avg.count, i);
      assert.equal(avg.code, i === count ? code : 0);
      if (i === count) near(avg.gainSd, spread * Math.sqrt(i / (i - 1)));
    }
  }
  for (const count of [2, 4, 8, 16, 32]) {
    const readings = Array.from({ length: count }, () => point(10));
    assert.equal(averagePoint(readings.slice(1), count).done, false);
    assert.equal(averagePoint(readings, count).done, true);
  }
}

function markerTests() {
  const bell = [point(100, -6), point(400), point(1600, -6)];
  const m = markers(bell);
  assert.equal(m.peak, 1);
  assert.equal(m.resonance, true);
  assert.equal(markers(bell, "cursor", 0).resonance, true);
  const through = [point(100, 0.0534), point(215, 0.0691), point(316, 0.0586)];
  assert.equal(markers(through).resonance, false);
  assert.equal(markers(through).peak, 1);
  assert.equal(markers([point(10, -5), ...through, point(320, 0, 0, 1), point(500, -6)]).resonance, false);
  assert.equal(m.reference, 0);
  assert.deepEqual(m.levels.map(l => l.db), [-3, -6, -10, -20]);
  assert.deepEqual(m.levels[0], { db: -3, crossings: [200, 800], left: 200, right: 800, bw: 600 });
  assert.deepEqual(m.levels[1].crossings, [100, 1600]);
  assert.equal(m.levels[2].bw, null);
  near(m.q, 400 / 600);
  assert.equal(markers(bell, "cursor", 1).q, null);
  assert.equal(markers(bell, "cursor", 2).reference, -6);
  assert.equal(markers(bell, "cursor", 3).reference, null);
  assert.equal(markers(bell, "lf").reference, null);
  const gap = point(200, 5, 0, 3);
  const interrupted = markers([bell[0], gap, ...bell.slice(1)]);
  assert.deepEqual(interrupted.levels[0].crossings, [800]);
  assert.equal(interrupted.q, null);
  const peaks = [point(10, -6), point(20, 0), point(30, -6), point(40, 0), point(50, -6)];
  assert.equal(markers(peaks).levels[0].crossings.length, 4);
  assert.equal(markers(peaks).q, null);
  peaks[2].code = 1;
  assert.equal(markers(peaks).levels[0].crossings.length, 2);
  assert.equal(markers(peaks).levels[0].bw, null);
  assert.equal(markers(peaks).q, null);
  const plateau = [point(10, -0.25), point(20, 0, 0, 1), point(30), point(40, 0.25),
    point(80, -3), point(90, -3), point(100, -8)];
  const lf = markers(plateau, "lf");
  assert.equal(lf.reference, 0);
  assert.deepEqual(lf.levels[0].crossings, [80]);
  assert.equal(lf.levels[0].bw, null);
  assert.equal(markers([gap]).peak, -1);
  assert.equal(markers([]).reference, null);
  // Do not mistake a tangent at the threshold for two distinct crossings.
  const tangent = [point(100, -6), point(400), point(500, -3), point(600, -2), point(1200, -4)];
  const t = markers(tangent).levels[0];
  assert.equal(t.crossings.length, 2);
  near(t.left, 200);
  near(t.right, Math.sqrt(600 * 1200));
  // The peak is in the second lobe. Its edges must not include the first.
  const lobes = [point(10, -5), point(20, -1), point(40, -5), point(80, 0), point(160, -6)];
  const main = markers(lobes).levels[0];
  assert.equal(main.crossings.length, 4);
  near(main.left, main.crossings[2]);
  near(main.right, main.crossings[3]);
  assert.equal(markers(lobes).q, null);
}

function observedFrequencyTests() {
  const config = { source: "usb", from: 990, to: 1020, points: 4, spacing: "linear", vpp: 1, averages: 1, wait: 0 };
  const make = f => [990, 1000, 1010, 1020].map((hz, i) => Object.freeze({
    ...point(hz, [-10, -9, 3, -8][i], [-149, -170, 170, 169][i]),
    measuredHz: [990, 1005, f, 1020][i]
  }));
  const increasing = make(1006), flat = increasing.map(p => point(p.hz));
  assert.ok(markers(increasing).q > 0);
  assert.equal(loopMargins(increasing).length, 3);
  assert.equal(unwrapPhase(increasing)[2].phase, -190);
  for (const f of [1005, 1004.9]) {
    const data = make(f), m = markers(data);
    assert.deepEqual(groupDelay(data), [null, null, null, null]);
    assert.deepEqual(unwrapPhase(data).map(p => p.phase), [-149, -170, 170, 169]);
    assert.equal(m.levels[0].left, null);
    near(m.levels[0].right, 1010 * (1020 / 1010) ** (3 / 11));
    assert.equal(m.q, null);
    assert.equal(m.resonance, false);
    assert.equal(loopMargins(data).length, 1);
    assert.deepEqual(refinement(data), [995, 1015]);
    const tolerance = { gainTol: 30, phaseTol: 60 };
    assert.equal(compare([point(1005)], data, tolerance).rows[0].status, "NO_REFERENCE");
    assert.equal(compare(data, data, tolerance).status, "PASS");
    for (const [test, base] of [[data, flat], [flat, data]]) {
      const ratio = relativeResponse(test, config, { source: "usb", config, points: base });
      assert.equal(ratio.matched, 4);
      assert.equal(ratio.points[2].gapBefore, true);
      assert.equal(markers(ratio.points).q, null);
    }
    const base = [flat[0], flat[1], { ...point(1008), measuredHz: 1011 }, ...flat.slice(2)];
    const ratio = relativeResponse(flat, config, { source: "usb", config, points: base });
    assert.equal(ratio.points[2].gapBefore, true);
  }
}

function phaseTests() {
  const phase = [150, -170, -10, 150, -150, 120, 0, -175, 175, -179];
  const points = phase.map((v, i) => point(10 + i, 0, v, i === 6 ? 1 : 0));
  const shown = unwrapPhase(points);
  assert.deepEqual(shown.map(p => p.phase), [150, 190, 350, 510, 570, 480, 0, -175, -185, -179]);
  assert.deepEqual(points.map(p => p.phase), phase);
  assert.deepEqual(unwrapPhase([]), []);
  const ambiguous = unwrapPhase([point(10, 0, 170), point(20, 0, -170), point(30, 0, 10), point(40, 0, 25)]);
  assert.deepEqual(ambiguous.map(p => p.phase), [170, 190, 10, 25]);
  assert.equal(ambiguous[2].phaseBreak, true);
  const cfg = { gainTol: 0.01, phaseTol: 0.01 };
  for (const step of [179.99999999999997, 180.00000000000003]) {
    const samples = [point(100, -1, -177), point(200, 1, step - 177), point(300, 2, 4)];
    assert.equal(unwrapPhase(samples)[1].phaseBreak, true);
    assert.deepEqual(groupDelay(samples), [null, null, null]);
    assert.deepEqual(loopMargins(samples), []);
    assert.equal(compare([point(150)], samples, cfg).rows[0].status, "NO_REFERENCE");
  }
  for (const step of [180 - 1e-10, 180 + 1e-10]) {
    const samples = [point(100, -1, -177), point(200, 1, step - 177), point(300, 2, 4)];
    assert.equal(unwrapPhase(samples)[1].phaseBreak, undefined);
    assert.ok(Number.isFinite(groupDelay(samples)[1]));
  }
  for (const flag of ["gapBefore", "phaseBreak"]) {
    const ref = [point(10, 1, -15), { ...point(40, -1, -65), [flag]: true }, point(60, -3, -110)];
    for (const native of [true, false]) {
      assert.deepEqual(groupDelay(ref, native), [null, null, null]);
      assert.deepEqual(groupDelay([point(5), ...ref], native), [null, null, null, null]);
      assert.deepEqual(loopMargins(ref, native), []);
      assert.equal(compare([point(20, 0, -40)], ref,
        { ...cfg, referenceUnwrapped: native }).rows[0].status, "NO_REFERENCE");
    }
    assert.equal(compare(ref, ref, cfg).status, "PASS");
    assert.deepEqual(refinement(ref), [49]);
  }
  // Native phase may already span a whole turn. Taking the short arc
  // would reverse the sign of the transfer at the middle frequency.
  const native = [point(100, 0, 90), point(400, 0, -270)];
  assert.equal(compare([point(200, 0, -90)], native, cfg).status, "PASS");
  assert.equal(compare([point(200, 0, 90)], native, cfg).status, "FAIL");
  assert.equal(compare(native, native, cfg).rows[1].referencePhase, -270);
  const principal = [point(100, 0, -175), point(400, 0, 175)];
  assert.equal(compare([point(200, 0, 180)], principal, cfg).status, "PASS");
  assert.equal(compare([point(200)], principal, { ...cfg, referenceUnwrapped: true }).status, "PASS");
  const half = [point(100, 0, 90), point(400, 0, -90)];
  assert.equal(compare([point(200)], half, cfg).rows[0].status, "NO_REFERENCE");
  assert.equal(compare(half, half, cfg).status, "PASS");
  assert.equal(compare([point(200)], half, { ...cfg, referenceUnwrapped: true }).status, "PASS");
}

function groupDelayTests() {
  assert.deepEqual(groupDelay([]), []);
  assert.deepEqual(groupDelay([point(10)]), [null]);
  assert.deepEqual(groupDelay([point(10), point(20)]), [null, null]);
  const phase = f => -160 - 0.18 * f - 0.0001 * f ** 2;
  const principal = x => ((x % 360 + 540) % 360) - 180;
  const grid = [10, 90, 150, 360, 610, 900];
  const raw = grid.map(hz => {
    const measuredHz = hz * 1.01;
    return Object.freeze({ ...point(hz, 1, principal(phase(measuredHz))), measuredHz });
  });
  const native = grid.map(hz => ({ ...point(hz, 1, phase(hz)), measuredHz: hz * .99 }));
  for (const [data, table] of [[raw, false], [native, true]]) {
    const delays = groupDelay(data, table);
    assert.equal(delays[0], null);
    assert.equal(delays.at(-1), null);
    for (let i = 1; i < data.length - 1; ++i) {
      const f = table ? data[i].hz : data[i].measuredHz;
      near(delays[i], (.18 + .0002 * f) / 360, 1e-15);
    }
  }
  const gapped = raw.map((p, i) => i === 2 ? { ...p, code: 4 } : p);
  const delays = groupDelay(gapped);
  assert.deepEqual(delays.slice(0, 4), [null, null, null, null]);
  near(delays[4], groupDelay(raw)[4]);
  const trio = [point(10, 0, 179), point(20, 0, -179), point(30, 0, -177)];
  near(groupDelay(trio)[1], -2 / 3600);
  near(groupDelay(trio.map(p => ({ ...p, measuredHz: undefined })))[1], -2 / 3600);
  assert.equal(groupDelay(trio, true)[1], null);
  for (const change of [{ phase: -1 }, { phase: 359 }, { phase: NaN }, { measuredHz: 10 },
    { measuredHz: 31 }, { measuredHz: null }, { hz: 30 }, { hz: 0 }, { code: 1 }]) {
    assert.equal(groupDelay([trio[0], { ...trio[1], ...change }, trio[2]])[1], null);
  }
  assert.deepEqual(groupDelay([point(1), point(2), point(3)]), [null, 0, null]);
}

function marginTests() {
  const loop = [point(100, 8, -90), point(400, -8, -150), point(1600, -16, 150)];
  assert.deepEqual(loopMargins(loop), [{ hz: 200, phaseMargin: 60 }, { hz: 800, gainMargin: 12 }]);
  assert.deepEqual(loopMargins(unwrapPhase(loop), true), loopMargins(loop));
  const crossing = [point(100, 3, -120), point(200, 1, -180), point(300, 0, -210), point(400, -1, -240)];
  assert.deepEqual(loopMargins(crossing, true), [{ hz: 200, gainMargin: -1 }, { hz: 300, phaseMargin: -30 }]);
  assert.deepEqual(loopMargins([loop[0], point(200, 0, 0, 1), loop[2]]), []);
  assert.deepEqual(loopMargins([point(10, -1), point(20), point(30, -1)]), []);
  assert.deepEqual(loopMargins([point(10, -1), point(20), point(30), point(40, 1)]), []);
  assert.deepEqual(loopMargins([point(10, 1, -30), point(20, -1, -210)], true), []);
  assert.deepEqual(loopMargins([point(10, 1, -185), point(40, -1, -195), point(160, 1, -205)], true),
    [{ hz: 20, phaseMargin: -10 }, { hz: 80, phaseMargin: -20 }]);
}

function referenceTests() {
  const ref = [point(100, -6, 179), point(400, 0, -179), point(600, 0, 0, 1), point(1000)];
  const cfg = { gainTol: 0.25, phaseTol: 0.5 };
  const ok = compare([point(100, -6, -181), point(200, -2.75, -179.5)], ref, cfg);
  assert.equal(ok.status, "PASS");
  assert.equal(ok.referenceCount, 4);
  assert.equal(ok.comparable, 2);
  assert.deepEqual(ok.rows[1],
    { referenceGain: -3, referencePhase: 180, gainDelta: 0.25, phaseDelta: 0.5, status: "PASS" });
  const bad = compare([point(99), point(200, -3, 179), point(400, 0, -179), point(500),
    point(600), point(800), point(1000, 0.3), point(1001), point(1002, 0, 0, 4)], ref, cfg);
  assert.equal(bad.status, "FAIL");
  assert.deepEqual(bad.rows.map(r => r.status), ["NO_REFERENCE", "FAIL", "PASS", "NO_REFERENCE",
    "NO_REFERENCE", "NO_REFERENCE", "FAIL", "NO_REFERENCE", "REJECTED"]);
  assert.equal(compare([], ref, cfg).status, "FAIL");
  assert.equal(compare([point(100)], [], cfg).status, "FAIL");
  assert.equal(compare([point(100)], [point(100)], cfg).status, "PASS");
  const decimal = { gainTol: 0.1, phaseTol: 0.1 };
  const limit = compare([point(100, 0.4, 179.9)], [point(100, 0.3, -180)], decimal);
  assert.equal(limit.status, "PASS");
  assert.equal(limit.rows[0].gainDelta, 0.1);
  assert.equal(limit.rows[0].phaseDelta, -0.1);
  assert.equal(compare([point(100, 0.400001)], [point(100, 0.3)], decimal).status, "FAIL");
  assert.equal(compare([point(100, 1 + Number.EPSILON)], [point(100, 1)], { ...decimal, gainTol: 0 }).status, "FAIL");
  assert.throws(() => compare([], [point(100), point(100)], cfg), RangeError);
  assert.throws(() => compare([], ref, { ...cfg, phaseTol: -1 }), RangeError);
}

function relativeTurns() {
  const config = { from: 100, to: 300, points: 3, spacing: "linear", vpp: 1, averages: 1, wait: 0 };
  for (const source of ["usb", "table"]) {
    const settings = { ...config, source };
    const falling = [point(100), point(200, 1, -150), point(300, -1, source === "usb" ? 60 : -300)];
    const rising = [point(100), point(200, 0, 150), point(300, 0, source === "usb" ? -60 : 300)];
    const view = (test, base) => relativeResponse(test, settings, { source, config: settings, points: base }).points;
    for (const [a, b, sign] of [[falling, rising, 1], [rising, falling, -1]]) {
      const transfer = view(a, b);
      assert.deepEqual(transfer.map(p => p.phase), [0, sign * 60, sign * 120]);
      assert.deepEqual(unwrapPhase(transfer).map(p => p.phase), [0, sign * -300, sign * -600]);
      assert.deepEqual(groupDelay(transfer), [null, null, null]);
      assert.deepEqual(loopMargins(transfer), []);
    }
  }
  // An extra valid reference row resolves a turn. An ambiguous reference
  // row resets the branch even if both endpoints are otherwise usable.
  const settings = { ...config, source: "usb", points: 2, refine: true };
  const skipped = mid => relativeResponse([point(100), point(300)], settings, {
    source: "usb", config: settings, points: [point(100), point(200, 0, mid), point(300, 0, 60)]
  }).points;
  assert.deepEqual(unwrapPhase(skipped(-150)).map(p => p.phase), [0, 300]);
  assert.equal(skipped(180)[1].phaseBreak, true);
}

function relativeTests() {
  const config = Object.freeze({ source: "usb", from: 10, to: 1000, points: 3, spacing: "log",
    vpp: 1, offset: 0, averages: 4, wait: 50, refine: true });
  const base = Object.freeze([point(10, .25, 179), point(100, .1, -179), point(1000, .05, 0)].map(Object.freeze));
  const ref = Object.freeze({ source: "usb", config: { ...config, offset: undefined, refine: false }, points: base });
  const points = Object.freeze([point(10, .5, -179), point(32), point(100, -2, 179), point(316), point(1000, -6, -45)]
    .map(Object.freeze));
  const tolerance = { gainTol: 2, phaseTol: 10 };
  const comparison = compare(points, base, tolerance);
  const ratio = relativeResponse(points, config, ref);
  assert.equal(ratio.matched, 3);
  assert.deepEqual(ratio.points.map(p => p.gain), [.25, null, -2.1, null, -6.05]);
  assert.deepEqual(ratio.points.map(p => p.phase), [2, null, -2, null, -45]);
  assert.deepEqual(ratio.points.map(p => p.hz), points.map(p => p.hz));
  assert.ok(ratio.points.every(p => !("gainSd" in p) && !("vpp1" in p)));
  assert.equal(comparison.comparable, 5);
  assert.deepEqual(compare(points, base, tolerance), comparison);
  assert.deepEqual(markers(ratio.points).levels[0].crossings, []);
  for (const change of [{ source: "demo" }, { source: "table" }, { source: "external" }, { external: true },
    { points: 4 }, { from: 100 }, { to: 2000 }, { vpp: .5 }, { offset: .1 }, { wait: 45 },
    { averages: 2 }, { spacing: "linear" }]) {
    assert.equal(relativeResponse(points, { ...config, ...change }, ref).matched, 0);
  }
  for (const bad of [null, { ...ref, source: null }, { ...ref, config: null }])
    assert.equal(relativeResponse(points, config, bad).matched, 0);
  const altered = p => ({ ...ref, points: [p] });
  for (const change of [{ code: 1 }, { measuredHz: 10.21 }, { measuredHz: null }, { phase: NaN }, { gain: Infinity },
    { count: 0 }, { count: 2 }, { vpp1: 0 }, { vpp2: 0 }])
    assert.equal(relativeResponse(points, config, altered({ ...base[0], ...change })).matched, 0);
  assert.equal(relativeResponse([{ ...points[0], measuredHz: 9.89 }], config,
    altered({ ...base[0], measuredHz: 10.11 })).matched, 0);
  const flat = [point(10), point(100), point(1000)];
  const loop = [point(10, -5, 179), point(100, 0, -179), point(1000, -10, -150)];
  const smooth = relativeResponse(loop, config, { ...ref, points: flat });
  assert.deepEqual(unwrapPhase(smooth.points).map(p => p.phase), [179, 181, 210]);
  const gap = relativeResponse(loop, config, { ...ref, points: [flat[0], point(32, 0, 0, 1), ...flat.slice(1)] });
  assert.equal(gap.matched, 3);
  assert.equal(gap.points[1].gapBefore, true);
  assert.deepEqual(unwrapPhase(gap.points).map(p => p.phase), [179, -179, -150]);
  assert.equal(markers(gap.points).levels[0].left, null);
  assert.equal(markers(gap.points).resonance, false);
  const ambiguous = relativeResponse([point(10, 0, 179), point(100, 0, -1)], config, { ...ref, points: flat });
  assert.equal(ambiguous.points[1].phaseBreak, true);
  const native = { source: "table", from: 10, to: 50e6, points: 3, vpp: 1, spacing: "log" };
  const table = { source: "table", config: native, points: [{ hz: 50e6, code: 0, gain: .2, phase: -721 }] };
  const high = [{ hz: 50e6, code: 0, gain: -.1, phase: 722 }];
  const corrected = relativeResponse(high, native, table);
  near(corrected.points[0].gain, -.3);
  assert.equal(corrected.points[0].phase, 3);
  assert.equal(relativeResponse(high, native, { ...table, config: null }).matched, 0);
  assert.equal(relativeResponse(high, { ...native, points: 4 }, table).matched, 0);
  assert.equal(relativeResponse(high, { ...native, vpp: null }, table).matched, 0);
}

for (const test of [gridTests, signalTests, decimationTests, dcTests, repeatTests, markerTests,
  phaseTests, observedFrequencyTests, groupDelayTests, marginTests, referenceTests, relativeTests, relativeTurns]) {
  test();
  console.log(test.name, "OK");
}
