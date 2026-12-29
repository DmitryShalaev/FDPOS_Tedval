import assert from "node:assert/strict";
import test from "node:test";
import { crc32 } from "node:zlib";
import { compare, markers, groupDelay, loopMargins, relativeResponse } from "../web/bode-analysis.mjs";
import { waveHistory } from "../web/bode-view.mjs";
import { runSweep, simulation } from "../web/bode-session.mjs";
import { checkProbe } from "../web/bode-generator.mjs";
import {
  encodeProfile, decodeProfile, encodeReference, decodeReference, encodeCsv, encodeReport, encodeWave
} from "../web/bode-files.mjs";

test("probe warning requires a consistent decade mismatch on GEN, with no automatic rescaling", () => {
  const config = { source: "usb", vpp: 0.4 };
  const pilot = Object.freeze({ code: 0, vpp1: 0.036525 });
  assert.ok(checkProbe(config, [pilot, { code: 1 }]));
  assert.ok(checkProbe(config, [{ code: 0, vpp1: 4.1 }]));
  assert.ok(!checkProbe(config, [pilot, { code: 0, vpp1: 0.36 }]));
  assert.ok(!checkProbe(config, [{ code: 1 }]));
  assert.ok(!checkProbe(config, [{ code: 0, vpp1: 0.2 }]));
  for (const source of ["demo", "table", "external"]) {
    assert.ok(!checkProbe({ ...config, source }, [pilot]));
  }
});

test("paired waveform export applies both independent scales and identifies simulations", () => {
  const pair = { ch1: Uint16Array.of(10, 14), ch2: Uint16Array.of(20, 12),
    hz: 1000, rate: 10000, scale1: .25, scale2: .5, zero1: 10, zero2: 16 };
  assert.match(encodeWave(pair, "external"), /Time_s;CH1_V;CH2_V;CH1_Q6;CH2_Q6\r\n0;0;2;10;20\r\n0.0001;1;-2;14;12/);
  assert.match(encodeWave(pair, "demo"), /SIMULATED/);
  const wave = encodeWave({ ...pair, boxcar: 12, reading: { measuredHz: 999.5, acCorrection: 1.05 } }, "usb");
  assert.match(wave, /CH1_zero_Q6=10; CH1_scale_V_per_Q6=0.25; CH2_zero_Q6=16; CH2_scale_V_per_Q6=0.5/);
  assert.match(wave, /Boxcar_samples=12; Measured_Hz=999.5; AC_amplitude_correction=1.05/);
  assert.match(wave, /0;0;2;10;20\r\n0.0001;1;-2;14;12/);
  assert.throws(() => encodeWave(pair, "table"));
  assert.throws(() => encodeWave({ ...pair, ch2: [0] }, "usb"));
  assert.throws(() => encodeWave({ ...pair, ch2: ["=1+1", 0] }, "usb"));
  assert.throws(() => encodeWave({ ...pair, reading: { acCorrection: Infinity } }, "usb"));
  assert.throws(() => encodeWave({ ...pair, boxcar: "4" }, "usb"));
});

test("sweep scheduling preserves repeated measurements and stops at the first rejection", async () => {
  const demo = simulation("flat"), signal = new AbortController().signal;
  const pair = await demo.capture(1000, { vpp: 1 }, false, signal);
  const missing = { ...pair, ch2: new Uint16Array(pair.ch2.length) };
  for (const [averages, count, fail] of [[undefined, 4], ["auto", 4], [1, 1], [2, 2], [32, 32], [32, 5, true], ["auto", 3, true]]) {
    let seen = 0, stops = 0;
    const config = { from: 1000, vpp: 1, averages };
    const source = {
      async capture(hz, settings, repeat) {
        assert.equal(hz, 1000);
        assert.equal(settings.vpp, 1);
        assert.equal(repeat, seen > 0);
        assert.ok(++seen <= count);
        return fail && seen === count ? missing : pair;
      },
      async stop() { ++stops; }
    };
    const [point] = await runSweep(source, config, { signal,
      onProgress: () => { config.vpp = 5; config.averages = 1; } });
    assert.equal(stops, 1);
    assert.equal(point.count, count);
    assert.equal(point.code, fail ? 1 : 0);
    if (count > 1 && !fail) assert.equal(point.phaseSd, 0);
  }
  await assert.rejects(runSweep({ capture: assert.fail, stop: assert.fail }, { from: 1000, averages: 3 },
    { signal }), /averaging/);
});

test("overlapping sweeps cannot stop each other, even when aborted inside callbacks", async () => {
  const demo = simulation("flat"), config = { from: 1000, vpp: 1, averages: 1 };
  const signal = new AbortController().signal;
  let stops = 0, captures = 0;
  const source = {
    async capture(...args) { ++captures; return demo.capture(...args); },
    async stop() { ++stops; }
  };
  const job = runSweep(source, config, { signal });
  await assert.rejects(runSweep(source, config, { signal }), /уже запущен/);
  await job;
  assert.deepEqual([captures, stops], [1, 1]);
  for (const callback of ["onProgress", "onPoint"]) {
    const cancel = new AbortController();
    await assert.rejects(runSweep(source, config, { signal: cancel.signal,
      [callback]: () => cancel.abort() }), { name: "AbortError" });
    assert.equal(captures, callback === "onPoint" ? 2 : 1);
  }
  assert.equal(stops, 3);
  await runSweep(source, config, { signal });
  assert.deepEqual([captures, stops], [3, 4]);
});

test("the selected waveform and DC display use the same capture, independently of averaging", async () => {
  const demo = simulation("flat");
  const source = { ...demo, capture: (hz, c, repeat, signal) =>
    demo.capture(hz, { ...c, offset: repeat ? 1 : 0 }, repeat, signal) };
  let pair;
  const [point] = await runSweep(source, { from: 1000, vpp: 1, averages: 2 },
    { signal: new AbortController().signal, onPoint: p => { pair = p.capture; } });
  assert.ok(Math.abs(point.dc1 - .5) < 1e-4);
  assert.equal(pair.repeats, 2);
  assert.equal(pair.hz, point.hz);
  const rows = encodeWave(pair, "demo").trim().split("\r\n").slice(3);
  const mean = rows.reduce((v, r) => v + Number(r.split(";")[1]), 0) / rows.length;
  assert.ok(Math.abs(mean - 1) < 1e-4 && Math.abs(mean - pair.reading.dc1) < 1e-4);
});

const config = {
  from: 1000, to: 10_000_000, fromUnit: "kHz", toUnit: "MHz",
  points: 101, spacing: "log", vpp: 0.5, wait: 200, averages: 4, refine: false,
  gainTol: 0.5, phaseTol: 2
};
const sample = {
  hz: 1000, measuredHz: 999.9876543210987, gain: -0.12345678901234567, phase: -179.99999999991,
  vpp1: 1.01, vpp2: 0.99, count: 4, gainSd: 0.00000123, phaseSd: 0.007, code: 0
};
test("T8 profiles, references, CSV and reports retain signed DC without modifying AC gain", () => {
  const settings = { ...config, source: "usb", offset: -.125 };
  const profile = encodeProfile(settings);
  assert.equal(JSON.parse(profile).version, 2);
  assert.equal(decodeProfile(profile).offset, -.125);
  for (const value of [-2.501, .0005, null, "0"]) assert.throws(() => encodeProfile({ ...settings, offset: value }));
  assert.throws(() => encodeProfile({ ...settings, offset: .501, vpp: 4.999 }));
  assert.equal(decodeProfile(encodeProfile({ ...settings, offset: .5, vpp: 5 })).offset, .5);
  const points = [{ ...sample, dc1: -.125, dc2: .4 }];
  const loaded = decodeReference(encodeReference(points, settings));
  assert.deepEqual(loaded, { config: settings, source: "usb", points });
  const report = encodeReport(points, settings, markers(points), compare(points, points, settings));
  assert.match(report, /offset_V=-0\.125/);
  assert.match(report, /CH1_DC_V\tCH2_DC_V/);
  assert.match(encodeCsv(points, settings), /;-0\.125;0\.4\r\n/);
});

test("waveform cache evicts by byte count, keeps exact paired records and sorts refinement points", () => {
  const history = waveHistory(12);
  const pair = { ch1: new Uint16Array(1), ch2: new Uint16Array(1) };
  for (const f of [10, 100, 1000, 500]) history.add(f, pair);
  assert.deepEqual(history.frequencies(), [100, 500, 1000]);
  assert.equal(history.get(10), undefined);
  assert.equal(history.get(500), pair);
  history.add(500, { ch1: new Uint16Array(5), ch2: new Uint16Array(5) });
  assert.deepEqual(history.frequencies(), [100, 1000]);
  assert.equal(history.get(500), undefined);
  assert.throws(() => waveHistory(-1));
  history.clear();
  assert.deepEqual(history.frequencies(), []);
});
const gap = { hz: 1500, measuredHz: null, gain: null, phase: null, count: 2, code: 5 };
const point = (hz, gain, phase = 0) => ({ hz, gain, phase, code: 0 });

// Independent CRC implementation. Deliberately sign malformed records to
// exercise unit checks and range validation even when the checksum matches.
function withChecksum(json, edit) {
  const { crc32: old, ...body } = JSON.parse(json);
  const digest = () => crc32(JSON.stringify(body)).toString(16).padStart(8, "0");
  assert.equal(old, digest());
  edit(body);
  return JSON.stringify({ ...body, crc32: digest() });
}

test("v1 profile stores base units independently of both display units", () => {
  const json = encodeProfile(config);
  assert.deepEqual(JSON.parse(json), {
    format: "FDPOS.Bode.Profile", version: 1, crc32: "14b77f7c",
    config: {
      fromHz: 1000, toHz: 10_000_000, fromDisplayUnit: "kHz", toDisplayUnit: "MHz",
      points: 101, spacing: "log", amplitudeVpp: 0.5, waitMs: 200, averages: 4,
      refine: false, gainToleranceDb: 0.5, phaseToleranceDeg: 2
    }
  });
  const bytes = Buffer.from("prefix\uFEFF" + json.replaceAll("\n", "\r\n")).subarray(6);
  assert.deepEqual(decodeProfile(bytes), config);
  for (const settings of [
    { from: 10, to: 10, vpp: 0.01, wait: 0, averages: 1, points: 2 },
    { to: 30e6, points: 501, vpp: 5, wait: 60_000, averages: 32, gainTol: 100, phaseTol: 180 },
    { spacing: "linear", fromUnit: "Hz", vpp: 1.001, averages: "auto", refine: true }
  ]) {
    const c = { ...config, ...settings };
    assert.deepEqual(decodeProfile(encodeProfile(c)), c);
  }
});

test("profile rejects malformed, corrupt, mislabelled and unsafe settings", () => {
  const json = encodeProfile(config);
  assert.throws(() => decodeProfile(json.replace("1000", "999")), /CRC32/);
  assert.throws(() => decodeProfile(json.replace('"fromHz":', '"fromHz":1,"fromHz":')), /JSON/);
  assert.throws(() => decodeProfile(json.slice(0, -5)), /JSON/);
  assert.throws(() => decodeProfile(Uint8Array.of(0xff, 0x80)), /UTF-8/);
  assert.throws(() => decodeProfile(new Uint8Array(512 * 1024 + 1)), /512/);
  assert.throws(() => decodeReference(json), /Reference/);
  for (const patch of [
    { fromHz: 9.99 }, { toHz: 30_000_001 }, { toHz: 900 }, { points: 0 }, { points: 502 },
    { points: 2.5 }, { spacing: "LOG" }, { fromDisplayUnit: "mHz" }, { toDisplayUnit: "KHz" },
    { amplitudeVpp: 1.0001 }, { amplitudeVpp: 500 }, { waitMs: 60_001 }, { waitMs: -1 }, { waitMs: 0.3 },
    { averages: "4" }, { averages: 3 }, { refine: 1 }, { gainToleranceDb: 0 }, { phaseToleranceDeg: 181 },
    { fromHz: "1000" }, { waitMs: null }, { fromHz: undefined, fromKHz: 1 }, { phaseToleranceRad: 1 }
  ]) {
    const edited = withChecksum(json, body => Object.assign(body.config, patch));
    assert.throws(() => decodeProfile(edited), JSON.stringify(patch));
  }
  assert.throws(() => encodeProfile({ ...config, to: Infinity }));
});

test("single and gapped references retain measured precision, sign, missing values and stored phase", () => {
  const points = [sample, gap, point(2000, -3.2, 481.25), point(50e6, 0, -270.001)];
  const json = encodeReference(points);
  assert.deepEqual(decodeReference(Buffer.from(json)), { points, config: null, source: null });
  assert.deepEqual(decodeReference(encodeReference([sample], config)), { points: [sample], config, source: null });
  assert.throws(() => decodeProfile(json), /Profile/);
  const { points: loaded } = decodeReference(json);
  const result = compare([sample, point(1750, 0), gap], loaded, config);
  assert.deepEqual(result.rows.map(row => row.status), ["PASS", "NO_REFERENCE", "REJECTED"]);
  const full = Array.from({ length: 501 }, (_, i) => ({ ...sample, hz: 1000 + i }));
  assert.deepEqual(decodeReference(encodeReference(full)).points, full);
  assert.throws(() => encodeReference([...full, point(1501, 0)]));
});

test("reference checks frequencies, required fields and transfer convention before use", () => {
  const json = encodeReference([sample, gap], config);
  assert.throws(() => decodeReference(json.replace("999.9", "998.9")), /CRC32/);
  for (const edit of [
    doc => { doc.transfer = "CH1/CH2"; },
    doc => { doc.phaseConvention = "CH2_lag_positive"; },
    doc => { doc.source = "other"; },
    doc => { doc.source = "table"; },
    doc => { doc.version = 2; },
    doc => { doc.config.amplitudeVpp = "0.5"; },
    doc => { doc.points = []; },
    doc => { doc.points.reverse(); },
    doc => { doc.points[1].setHz = 1000; },
    doc => { doc.points[1].setHz = 50_000_001; },
    doc => { doc.points[1].rejectionCode = 0; },
    doc => { doc.points[1].rejectionCode = 256; },
    doc => { doc.points[0].phaseRad = 0; },
    doc => { doc.points[0].gainDb = null; },
    doc => { doc.points[0].gainSdDb = -1; },
    doc => { doc.points[0].repeatCount = 1.1; },
    doc => { doc.points[0].ch1Vpp = "=1+1"; }
  ]) assert.throws(() => decodeReference(withChecksum(json, edit)));
  assert.throws(() => encodeReference([{ ...sample, measuredHz: NaN }]));
  assert.throws(() => encodeReference([{ ...sample, phase: Infinity }]));
});

test("CSV exports all crossings, signed machine values, and explicit gaps", () => {
  const points = [point(100, -12), point(1000, 0, -0.1234567890123456), point(10000, -12), { ...gap, hz: 20000 }];
  const m = markers(points, "peak");
  const csv = encodeCsv(points, config, m);
  assert.ok(csv.startsWith("\uFEFF# "));
  assert.ok(csv.includes("crossings_Hz=" + m.levels[0].crossings.join(" ")));
  assert.ok(csv.includes("Q=" + m.q));
  const lines = csv.slice(1).trimEnd().split("\r\n").filter(s => !s.startsWith("# "));
  assert.equal(lines.length, 5);
  assert.equal(lines[1], "1;100;;-12;0;;;;;;0");
  assert.equal(lines[2], "2;1000;;0;-0.1234567890123456;;;;;;0");
  assert.equal(lines[4], "4;20000;;;;;;2;;;5");
  assert.throws(() => encodeCsv([{ ...sample, phase: "=1+1" }], config));
  assert.throws(() => encodeCsv(points, config, { ...m, mode: "=1+1" }));
});

test("comparison exports the same deltas and outcomes as the analysis engine", () => {
  const points = [point(1000, 0, 179), gap, point(2000, -4), point(4000, 0)];
  const reference = [point(1000, 0, -179), point(2000, -2)];
  const m = markers(points, "cursor", 0);
  const comparison = compare(points, reference, config);
  const csv = encodeCsv(points, config, m, comparison);
  const text = encodeReport(points, config, m, comparison);
  assert.ok(text.includes("Result=FAIL; PASS=1; FAIL=1; NO_REFERENCE=1; REJECTED=1"));
  assert.ok(text.includes("Reference_points=2"));
  assert.match(csv, /;0;-179;0;-2;PASS\r\n/);
  assert.match(csv, /;-2;0;-2;0;FAIL\r\n/);
  assert.match(csv, /;5;;;;;REJECTED\r\n/);
  assert.match(csv, /;0;;;;;NO_REFERENCE\r\n/);
  const table = csv.slice(csv.indexOf("Index;")).replaceAll(";", "\t");
  assert.ok(text.endsWith(table));
  assert.throws(() => encodeReport(points, config, m));
  assert.throws(() => encodeReport(points, config, m, { ...comparison, status: "PASS" }));
  assert.throws(() => encodeCsv(points, { ...config, phaseTol: 1 }, m, comparison));
  const pass = compare([sample], [sample], config);
  assert.ok(encodeReport([sample], config, markers([sample]), pass).includes("Result=PASS; PASS=1"));
  const withDemo = { ...pass, referenceSource: "demo" };
  assert.match(encodeReport([sample], config, markers([sample]), withDemo), /Reference_source=demo; SIMULATED/);
  assert.match(encodeCsv([sample], { ...config, partial: true }), /Partial_sweep=true/);
});

test("optional group delay in CSV and reports keeps gaps blank and leaves JSON unchanged", () => {
  const points = [point(100, 1, -178), point(200, 1, 180), point(300, 1, 178), gap, point(2000, 0, 90)];
  const json = encodeReference(points, config);
  const comparison = compare(points, points, config);
  const m = markers(points);
  assert.doesNotMatch(encodeCsv(points, config, m), /Group_delay/);
  m.delays = groupDelay(points);
  const csv = encodeCsv(points, config, m, comparison);
  const report = encodeReport(points, config, m, comparison);
  const table = csv.slice(csv.indexOf("Index;"));
  assert.ok(report.endsWith(table.replaceAll(";", "\t")));
  const lines = table.trimEnd().split("\r\n");
  assert.ok(lines[0].endsWith(";Result;Group_delay_s"));
  assert.deepEqual(lines.slice(1).map(s => s.split(";").at(-1)), ["", String(2 / 36000), "", "", ""]);
  assert.equal(encodeReference(points, config), json);
  assert.throws(() => encodeCsv(points, config, { ...m, delays: [0] }));
  assert.throws(() => encodeCsv(points, config, { ...m, delays: [null, 0, 1, null, null] }));
});

test("native gain alone contributes to bandwidth, never to phase calculations", () => {
  const series = [point(10, -5, -170), { hz: 100, gain: 1, code: 7, phase: null }, point(1000, -5, -194)];
  const c = { from: 10, to: 1000, source: "table", points: 3, spacing: "log", vpp: 1, gainTol: 0.1, phaseTol: 1 };
  const m = markers(series);
  assert.equal(m.peak, 1);
  assert.equal(m.resonance, true);
  assert.equal(markers(series, "cursor", 1).reference, 1);
  const left = Math.sqrt(1000), right = Math.sqrt(100000);
  assert.ok(Math.abs(m.levels[0].bw - (right - left)) < 1e-10);
  assert.ok(Math.abs(m.q - 100 / (right - left)) < 1e-12);
  m.delays = groupDelay(series, true);
  assert.deepEqual(m.delays, [null, null, null]);
  assert.deepEqual(loopMargins(series, true), []);
  const cmp = compare(series, series, c);
  assert.deepEqual(cmp.rows.map(r => r.status), ["PASS", "REJECTED", "PASS"]);
  assert.equal(cmp.status, "FAIL");
  const ref = decodeReference(encodeReference(series, c));
  assert.deepEqual(ref.points, series);
  assert.equal(compare([point(40, 0)], series, c).rows[0].status, "NO_REFERENCE");
  assert.equal(relativeResponse(series, c, { ...ref, config: c }).matched, 2);
  const csv = encodeCsv(series, c, m, cmp);
  assert.match(csv, /Rejection_code_7=gain_only/);
  const cells = csv.split("\r\n").find(s => s.startsWith("2;100;")).split(";");
  assert.deepEqual([3, 4, 10, 15, 16].map(i => cells[i]), ["1", "", "7", "REJECTED", ""]);
  assert.throws(() => encodeReference([series[1]], { source: "external" }));
  for (const bad of [{ phase: 0 }, { gain: null }, { gain: 301 }])
    assert.throws(() => encodeReference([{ ...series[1], ...bad }], c));
});

test("native table exports do not assume PC generator limits or invent acquisition settings", () => {
  const points = [point(10, -3, 270), gap, point(50e6, 0, -361.125)];
  const c = { from: 10, to: 50e6, source: "table", vpp: 15, gainTol: 0.1, phaseTol: 1 };
  const m = markers(points), cmp = compare(points, points, c);
  for (const f of [encodeCsv, encodeReport]) {
    const text = f(points, c, m, cmp);
    assert.match(text, /Source=table/);
    assert.match(text, /Table_Hz/);
    assert.match(text, /to_Hz=50000000; frequencies=reconstructed; amplitude_Vpp=15/);
    assert.doesNotMatch(text, /wait_ms=|averages=|refine=|requested_points=/);
    assert.doesNotMatch(f(points, { ...c, vpp: null }, m, cmp), /amplitude_Vpp=/i);
    assert.throws(() => f(points, { ...c, vpp: -5 }, m, cmp));
    assert.throws(() => f(points, { ...c, to: 50e6 + 1 }, m, cmp));
  }
});

test("source labels survive reference reload and distinguish simulation from external inputs", () => {
  const points = [sample], m = markers(points), cmp = compare(points, points, config);
  const usb = { ...config, source: "usb" };
  const demo = { ...config, source: "demo" };
  const external = { ...config, source: "external", vpp: null, external: true };
  for (const c of [usb, demo]) {
    const loaded = decodeReference(encodeReference(points, c));
    assert.equal(loaded.source, c.source);
    assert.deepEqual(loaded.config, c);
    assert.equal(encodeProfile(c), encodeProfile(config));
  }
  for (const f of [encodeCsv, encodeReport]) {
    assert.match(f(points, demo, m, cmp), /Source=demo; SIMULATED/);
    assert.match(f(points, usb, m, cmp), /Source=usb/);
    const measured = f(points, external, m, cmp);
    assert.match(measured, /Source=external; external_input/);
    assert.match(measured, /Input_Hz=1000/);
    assert.doesNotMatch(measured, /amplitude_Vpp=|refine=|requested_points=|SIMULATED/i);
    assert.match(f(points, { ...external, source: "demo" }, m, cmp), /Source=demo; SIMULATED; external_input/);
    assert.throws(() => f(points, { ...usb, source: "untrusted" }, m, cmp));
  }
});
