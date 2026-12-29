import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { gunzipSync } from "node:zlib";
import { analyzeCapture, averagePoint, compare, frequencyGrid, groupDelay, relativeResponse } from "../web/bode-analysis.mjs";
import { encodeCsv, encodeReference } from "../web/bode-files.mjs";
import { compareSweeps, readSweep } from "./bode-compare.mjs";

const config = { source: "usb", from: 10, to: 100000, fromUnit: "Hz", toUnit: "Hz",
  points: 17, spacing: "log", averages: 4, vpp: .6, offset: .4, wait: 80, refine: false,
  gainTol: .25, phaseTol: 2 };
const sample = hz => ({ hz, measuredHz: hz, code: 0, count: 4, gain: 0, phase: 0,
  gainSd: .002, phaseSd: .01, vpp1: .6, vpp2: .6, dc1: .4, dc2: .4 });
const points = frequencyGrid(config).map(sample);
const sweep = (list = points, c = config) => readSweep(encodeReference(list, c));
const csv = encodeCsv(points, config);
const archive = name => fileURLToPath(new URL("../docs/evidence/plus-t8/" + name + ".json", import.meta.url));
const get = name => readSweep(readFileSync(archive(name)));
const close = (x, y, eps = 1e-8) => assert.ok(Math.abs(x - y) < eps, String(x) + " vs " + y);

test("exact log setpoints, signed B−A, absolute through errors, independent denominators", () => {
  const b = structuredClone(points);
  b[3].gain = -.125;
  b[3].phase = 2;
  b[3].measuredHz *= 1.001;
  b[3].vpp1 -= .01;
  b[3].dc2 += .001;
  b[2].dc1 = null;
  const r = compareSweeps(sweep(), sweep(b), { through: true });
  assert.equal(r.incomplete, false);
  assert.equal(r.outside, 0);
  assert.equal(r.identical, false);
  assert.equal(r.paired, 17);
  assert.equal(r.rows[3].hz, 56);
  close(r.delta.gainDb.mean, -.125 / 17);
  close(r.delta.phaseDeg.rms, 2 / Math.sqrt(17));
  assert.equal(r.delta.dc1Mv.n, 16);
  close(r.rows[3].frequencyPpm, 1000);
  close(r.rows[3].vpp1Mv, -10);
  close(r.rows[3].dc2Mv, 1);
  assert.equal(r.b.errors.phaseDeg.maxAbs, 2);
  assert.equal(r.a.errors.gainDb.maxAbs, 0);
  assert.deepEqual(r.b.outsideThroughHz, []);
  b[3].phase += .01;
  const fail = compareSweeps(sweep(), sweep(b), { through: true });
  assert.equal(fail.outside, 1);
  assert.deepEqual(fail.b.outsideThroughHz, [56]);
  assert.equal(fail.rows[3].status, "OUTSIDE");
});

test("Studio and offline comparison agree on decimal limits across the phase wrap", () => {
  const c = { ...config, points: 2, gainTol: .1, phaseTol: .1 };
  const make = (gain, phase) => sweep(frequencyGrid(c).map(hz => ({ ...sample(hz), gain, phase })), c);
  const a = make(.3, 179.95);
  for (const [b, accepted] of [[make(.4, -179.95), true], [make(.400001, -179.95), false],
                               [make(.4, -179.949999), false]]) {
    const cli = compareSweeps(a, b).rows[0];
    const web = compare(b.points, a.points, c).rows[0];
    assert.equal(cli.status, accepted ? "OK" : "OUTSIDE");
    assert.equal(cli.gainDb, web.gainDelta);
    assert.equal(cli.phaseDeg, web.phaseDelta);
  }
});

test("phase steps across ±180°, circular mean, opposite directions have no mean", () => {
  const c = { ...config, points: 2 };
  const make = angles => sweep(frequencyGrid(c).map((hz, i) => ({ ...sample(hz), phase: angles[i] })), c);
  const r = compareSweeps(make([179.9, -179.9]), make([-179.9, 179.9]));
  close(r.rows[0].phaseDeg, .2);
  close(r.rows[1].phaseDeg, -.2);
  close(r.delta.phaseDeg.rms, .2);
  close(r.delta.phaseDeg.mean, 0);
  assert.equal(r.outside, 0);
  const reverse = compareSweeps(make([0, 0]), make([-179, 179]));
  close(Math.abs(reverse.delta.phaseDeg.mean), 180);
  assert.equal(reverse.outside, 2);
  assert.equal(compareSweeps(make([0, 0]), make([-90, 90])).delta.phaseDeg.mean, null);
});

test("gaps, rejected samples, frequency drift and invalid repeats never turn into zeroes", () => {
  const a = structuredClone(points), b = structuredClone(points);
  b[1] = { hz: 18, code: 4 };
  a[2].measuredHz = null;
  a[3].measuredHz *= 1.03;
  b[4].count = 2;
  b[5].vpp1 = 0;
  a[6].measuredHz *= 1.011;
  b[6].measuredHz *= .989;
  b.splice(7, 1);
  a.splice(7, 1);
  const r = compareSweeps(sweep(a), sweep(b));
  assert.equal(r.paired, 10);
  assert.equal(r.delta.frequencyPpm.n, 10);
  assert.equal(r.incomplete, true);
  assert.equal(r.rows[1].b, "REJECTED_4");
  assert.equal(r.rows[2].a, "FREQUENCY");
  assert.equal(r.rows[3].a, "FREQUENCY");
  assert.equal(r.rows[4].b, "REPEATS");
  assert.equal(r.rows[5].b, "VALUE");
  assert.equal(r.rows[6].status, "FREQUENCY_DRIFT");
  assert.deepEqual(r.rows[7], { hz: 562, status: "SKIPPED", a: "MISSING", b: "MISSING" });
  assert.equal(r.rows[8].hz, 1000);
  assert.equal(r.rows[8].status, "OK");
  const none = compareSweeps(sweep(), sweep(points.map(p => ({ hz: p.hz, code: 1 }))));
  assert.equal(none.incomplete, true);
  assert.equal(none.paired, 0);
  assert.deepEqual(none.delta, {});
});

test("duplicate or descending measured frequencies on a dense grid are ambiguous", () => {
  const c = { ...config, from: 100, to: 104, spacing: "linear", points: 5 };
  const p = frequencyGrid(c).map(sample), changed = structuredClone(p);
  changed[1].measuredHz = changed[2].measuredHz;
  const r = compareSweeps(sweep(p, c), sweep(changed, c));
  assert.equal(r.paired, 3);
  assert.deepEqual(r.b.excluded, [{ hz: 101, reason: "ORDER" }, { hz: 102, reason: "ORDER" }]);
});

test("old adaptive midpoints remain readable without bridging measured frequency gaps", () => {
  const c = { ...config, from: 990, to: 1020, spacing: "linear", points: 4, refine: true };
  for (const write of [encodeCsv, encodeReference]) for (const delta of [0, 1]) {
    const saved = [990, 1000, 1005, 1010, 1020].map((hz, i) => ({
      ...sample(hz), gain: [0, 0, -1, -2, -2][i], measuredHz: [990, 1005 + delta, 1005, 1005 - delta, 1020][i]
    }));
    const archive = readSweep(write(saved, c));
    const current = readSweep(write(saved.filter(p => p.hz !== 1005), c));
    const r = compareSweeps(archive, current);
    assert.equal(r.incomplete, true);
    assert.equal(r.paired, 2);
    assert.deepEqual(r.a.excluded, [1000, 1005, 1010].map(hz => ({ hz, reason: "ORDER" })));
    assert.deepEqual(r.b.excluded, [1000, 1010].map(hz => ({ hz, reason: "ORDER" })));
    for (const hz of [995, 1004]) {
      const wrong = saved.map(p => p.hz === 1005 ? { ...p, hz } : p).sort((a, b) => a.hz - b.hz);
      assert.throws(() => compareSweeps(readSweep(write(wrong, c)), current), /сетке/);
    }
  }
});

test("old and current adaptive budgets cannot be mixed into one sweep", () => {
  const c = { ...config, from: 1000, to: 5980, spacing: "linear", points: 499, refine: true };
  const base = frequencyGrid(c).map((hz, i) => ({
    ...sample(hz), gain: i < 2 ? 0 : i < 4 ? -10 : i < 6 ? -19 : i < 8 ? -27 : -34,
    measuredHz: [2, 4].includes(i) ? hz - 10 : hz
  }));
  const withExtras = extras => sweep([...base, ...extras.map(sample)].sort((a, b) => a.hz - b.hz), c);
  const old = withExtras([1015, 1035]), current = withExtras([1055, 1075]);
  const r = compareSweeps(old, current);
  assert.equal(r.incomplete, true);
  assert.equal(r.a.recorded, 501);
  assert.equal(r.b.recorded, 501);
  assert.throws(() => compareSweeps(withExtras([1015, 1055]), current), /сетке/);
});

test("strict grid, order, acquisition, source and probe checks", () => {
  const a = sweep();
  for (const change of [{ from: 11 }, { spacing: "linear" }, { points: 18 }, { vpp: .5 },
    { offset: .3 }, { wait: 79 }, { averages: "auto" }, { refine: true }]) {
    assert.throws(() => compareSweeps(a, sweep(points, { ...config, ...change })), /параметры/);
  }
  const edit = structuredClone(points);
  edit[2].hz = 31;
  assert.throws(() => compareSweeps(a, sweep(edit)), /сетке/);
  assert.throws(() => sweep([points[1], points[1]]), /возрастать/);
  assert.throws(() => sweep([points[2], points[1]]), /возрастать/);
  for (const source of ["demo", "table", "external"]) assert.throws(() => sweep(points, { ...config, source }), /USB/);
  assert.throws(() => compareSweeps(a, sweep(points.map(p => ({ ...p, vpp1: 6 })))), /щупов/);
  assert.throws(() => compareSweeps(a, sweep(points.map(p => ({ ...p, vpp2: .06 }))), { through: true }), /щупов/);
  assert.throws(() => compareSweeps(a, a, { rc: true, through: true }), /режим/);
});

test("Studio CSV, raw bench JSON opt-in and references agree including optional columns", () => {
  const c = { ...config, partial: true };
  const extended = encodeCsv(points, c, { delays: groupDelay(points) }, compare(points, points, c));
  const reference = sweep();
  for (const format of [csv, csv.replaceAll("\r\n", "\n"), extended]) {
    const r = compareSweeps(reference, readSweep(format));
    assert.equal(r.identical, true);
    assert.equal(r.incomplete, format === extended);
    assert.equal(r.paired, 17);
  }
  const raw = JSON.stringify({ config, points });
  const opts = { rawCh2Ch1: true };
  assert.throws(() => readSweep(raw), /--raw-ch2-ch1/);
  assert.deepEqual(readSweep(raw, opts), reference);
  assert.throws(() => readSweep(raw.replace('"source"', '"H":"CH1/CH2","source"'), opts), /стенда/);
  assert.throws(() => readSweep(encodeReference(points, config).replace('"setHz": 10,', '"setHz": 11,')), /CRC32/);
  const legacy = points.map(({ dc1, dc2, ...p }) => p);
  const old = compareSweeps(readSweep(encodeCsv(legacy, config)), reference);
  assert.equal(old.paired, 17);
  assert.equal(old.delta.dc1Mv, undefined);
  assert.equal(old.delta.dc2Mv, undefined);
});

test("single frequency, rounded grids and automatic averaging use actual repeat counts", () => {
  const one = { ...config, from: 1000, to: 1000 };
  const point = [sample(1000)];
  assert.equal(compareSweeps(sweep(point, one), readSweep(encodeCsv(point, one))).paired, 1);
  const c = { ...config, to: 12, averages: "auto" };
  const few = frequencyGrid(c).map((hz, i) => ({ ...sample(hz), count: 4 << i }));
  assert.equal(few.length, 3);
  const a = sweep(few, c), b = sweep(few.map(p => ({ ...p, count: 32 })), c);
  const r = compareSweeps(a, b);
  assert.equal(r.incomplete, false);
  assert.equal(r.paired, 3);
});

test("reject damaged CSV, swapped or unspecified channels, mixed formats, invalid numbers", () => {
  for (const broken of [
    csv.replace("CH2/CH1", "CH1/CH2"), csv.replace("CH2_lag_negative", "CH2_lag_positive"),
    csv.replace("H=CH2/CH1; ", ""), csv.replace("Source=usb", "Source=demo"),
    csv.replace("From_Hz=", "Source=usb; recorded_points=17\r\n# From_Hz="),
    csv.replace("recorded_points=17", "recorded_points=18"),
    csv.replace("CH1_Vpp;CH2_Vpp", "CH2_Vpp;CH1_Vpp"), csv.replace("Set_Hz", "Input_Hz"),
    csv.replace("1;10;10;", "2;10;10;"), csv.replace("1;10;10;", "1;10;10;0;"),
    csv.replace("1;10;10;", "1;10;Infinity;"), csv.replace("1;10;10;", "1;10;1e500;"),
    csv.replace("1;10;10;", "1;10;10,2;"), csv.replace("1;10;10;0;", "1;10;10;;"),
    csv.replace("1;10;10;", "1;10;10;=1+1;"), csv.slice(0, csv.lastIndexOf("\n17;"))
  ]) assert.throws(() => readSweep(broken, { rawCh2Ch1: true }));
});

test("RC archives have distinct grids, independent fitted cutoffs and only one real pair", () => {
  const a = get("rc-330-4u7"), b = get("rc-70-130");
  assert.throws(() => compareSweeps(a, b), /параметры/);
  const r = compareSweeps(a, b, { rc: true });
  assert.equal(r.a.accepted, 45);
  assert.equal(r.b.accepted, 13);
  assert.equal(r.paired, 1);
  assert.equal(r.incomplete, false);
  assert.equal(r.rows.length, 57);
  assert.equal(r.delta.gainDb.hz, 100);
  close(r.delta.gainDb.mean, .00180208);
  close(r.delta.phaseDeg.mean, -.00248617);
  close(r.a.rc.fcHz, 104.781, .001);
  close(r.b.rc.fcHz, 105.022, .001);
  close(r.deltaFcHz, .241386, .00001);
  assert.throws(() => compareSweeps(a, get("direct-10x"), { rc: true }), /RC/);
  assert.throws(() => compareSweeps(a, sweep(b.points, { ...b.config, wait: 100 }), { rc: true }), /параметры/);
  const short = sweep(a.points.filter(p => p.hz !== 126), a.config);
  assert.equal(compareSweeps(short, short).incomplete, true);
});

test("CLI reads only local archive fixtures, stdout JSON is parseable and exit codes distinguish errors", () => {
  const tool = fileURLToPath(new URL("./bode-compare.mjs", import.meta.url));
  const run = (...args) => spawnSync(process.execPath, [tool, "--json", ...args], { encoding: "utf8" });
  const direct = archive("direct-10x"), wide = archive("rc-330-4u7"), narrow = archive("rc-70-130");
  const ok = run("--through", direct, direct);
  assert.equal(ok.status, 0, ok.stderr);
  const r = JSON.parse(ok.stdout);
  assert.equal(r.identical, true);
  assert.equal(r.paired, 7);
  close(r.a.errors.gainDb.maxAbs, .0690871388);
  assert.equal(run(wide, narrow).status, 1);
  assert.equal(run("--unknown", direct, direct).status, 1);
  assert.equal(run("--through", wide, wide).status, 2);
  assert.equal(run("--rc", wide, narrow).status, 0);
});

// Local, opt-in bench replay. The full recordings need not be checked in.
const bench = process.env.BODE_BENCH_DIR;
if (bench) test("T8d and T9 bench records: compare all three formats and reprocess every Q6 pair", () => {
  const controls = [];
  const sweeps = ["t8d", "t9"].map(version => {
    const read = suffix => readFileSync(join(bench, version + "-sweep" + suffix));
    const ref = readSweep(read("-ref.json"));
    assert.deepEqual(readSweep(read(".csv")), ref);
    assert.deepEqual(readSweep(read(".json"), { rawCh2Ch1: true }), ref);
    const pairs = gunzipSync(read("-pairs.gz"), { maxOutputLength: 16 * 1024 * 1024 })
      .toString("utf8").trim().split(/\r?\n/).map(line => JSON.parse(line));
    assert.equal(pairs.length, 68);
    controls.push(pairs.map(p => [p.hz, p.rate, p.correction, p.scale1, p.scale2,
      p.zero1, p.zero2, p.ch1.length, p.ch2.length]));
    assert.equal(ref.points.length, 17);
    for (const [i, expected] of ref.points.entries()) {
      const readings = pairs.slice(4 * i, 4 * i + 4).map(p => {
        assert.equal(p.hz, expected.hz);
        return analyzeCapture({ ...p, ch1: Uint16Array.from(p.ch1), ch2: Uint16Array.from(p.ch2) }, p.hz);
      });
      const actual = averagePoint(readings, 4);
      assert.equal(actual.code, 0);
      for (const key of ["gain", "phase", "measuredHz", "vpp1", "vpp2", "dc1", "dc2"])
        close(actual[key], expected[key], 1e-10);
    }
    return ref;
  });
  assert.deepEqual(controls[0], controls[1]);
  const r = compareSweeps(...sweeps, { through: true });
  assert.equal(r.paired, 17);
  assert.equal(r.identical, false);
  assert.equal(r.incomplete, false);
  assert.equal(r.outside, 0);
  assert.deepEqual(r.a.outsideThroughHz, []);
  assert.deepEqual(r.b.outsideThroughHz, []);
});

if (bench && existsSync(join(bench, "t9-sweep-lcd.csv"))) test("H/H₀ on the three local through sweeps", () => {
  const [t8, t9, lcd] = ["t8d-sweep-ref.json", "t9-sweep.csv", "t9-sweep-lcd.csv"]
    .map(name => readSweep(readFileSync(join(bench, name))));
  for (const [a, b] of [[t8, t9], [t9, lcd]]) {
    const saved = JSON.stringify([a, b]);
    const expected = compareSweeps(a, b, { through: true });
    const ratio = relativeResponse(b.points, b.config, a);
    assert.equal(ratio.matched, 17);
    for (const [i, p] of ratio.points.entries()) {
      const row = expected.rows[i];
      assert.equal(p.hz, row.hz);
      assert.equal(p.gain, row.gainDb);
      assert.equal(p.phase, row.phaseDeg);
    }
    assert.equal(JSON.stringify([a, b]), saved);
  }
});
