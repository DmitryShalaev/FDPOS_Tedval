// Re-run saved paired Q6 records without WebUSB. Pass a *-pairs.gz file or
// directory, and optionally --baseline=path/to/previous/bode-analysis.mjs.
// With no input files this is a deterministic synthetic regression test.
import assert from "node:assert/strict";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { gunzipSync } from "node:zlib";
import { analyzeCapture, groupDelay } from "../web/bode-analysis.mjs";
import { decodeReference, encodeReference } from "../web/bode-files.mjs";

// Two independently acquired T8b sweeps of the same low-pass circuit, with
// different spacing near the cutoff. Compare repeatability, not calibration.
const cutoff = ["rc-330-4u7", "rc-70-130"].map(name => {
  const json = readFileSync(new URL("../docs/evidence/plus-t8/" + name + ".json", import.meta.url), "utf8");
  const { points, config } = decodeReference(json);
  assert.deepEqual(JSON.parse(encodeReference(points, config)), JSON.parse(json));
  const values = groupDelay(points);
  assert.equal(values.filter(Number.isFinite).length, points.length - 2);
  return values[points.findIndex(p => p.hz === 100)];
});
assert.ok(cutoff.every(t => t > .00074 && t < .00079) && Math.abs(cutoff[0] - cutoff[1]) < 3e-6);

function readPairs(path) {
  const files = statSync(path).isDirectory() ?
    readdirSync(path).filter(f => f.endsWith("-pairs.gz")).sort().map(f => join(path, f)) : [path];
  assert.ok(files.length, "No paired recordings in " + path);
  return files.flatMap(file => gunzipSync(readFileSync(file)).toString().trim().split("\n").map(line => {
    const p = JSON.parse(line);
    return { ...p, ch1: Uint16Array.from(p.ch1), ch2: Uint16Array.from(p.ch2) };
  }));
}

function synthetic() {
  const pairs = [];
  for (const n of [16, 17, 128, 129, 1979, 2048, 4097]) {
    for (let i = 0; i < 32; ++i) {
      const hz = 1000, rate = hz * Math.min(n / 2, 4 + i * 2.45);
      const phase = i * 11 - 170, start = i * .41;
      const ch = angle => Uint16Array.from({ length: n }, (_, j) =>
        Math.round(16064 + 8000 * Math.sin(start + 2 * Math.PI * hz * j / rate + angle)));
      const p = { hz, rate, ch1: ch(0), ch2: ch(phase * Math.PI / 180),
        zero1: 16064, zero2: 16064, scale1: 1 / 16000, scale2: 1 / 32000 };
      const r = analyzeCapture(p, hz);
      assert.equal(r.code, 0);
      assert.ok(Math.abs(r.phase - phase) < .01 && Math.abs(r.gain - 20 * Math.log10(.5)) < .002);
      pairs.push(p);
    }
  }
  return pairs;
}

const args = process.argv.slice(2);
const baseline = args.find(arg => arg.startsWith("--baseline="))?.slice(11);
const paths = args.filter(arg => !arg.startsWith("--baseline="));
const pairs = paths.length ? paths.flatMap(readPairs) : synthetic();
const current = pairs.map(p => analyzeCapture(p, p.hz));
console.log("Paired captures", pairs.length, "accepted", current.filter(p => !p.code).length);

if (baseline) {
  const { analyzeCapture: before } = await import(pathToFileURL(baseline));
  const max = { measuredHz: 0, gain: 0, phase: 0, dc1: 0, dc2: 0, vpp1: 0, vpp2: 0 };
  for (const [i, pair] of pairs.entries()) {
    const a = before(pair, pair.hz), b = current[i];
    assert.equal(b.code, a.code, "Rejection code changed at " + pair.hz + " Hz");
    for (const key of Object.keys(max)) {
      if (a[key] == null || b[key] == null) {
        assert.equal(a[key], b[key]);
        continue;
      }
      let diff = Math.abs(a[key] - b[key]);
      if (key === "phase") diff = Math.min(diff, Math.abs(360 - diff));
      max[key] = Math.max(max[key], diff);
      // New records carry a boxcar length. Their Vpp changes intentionally
      // when the measured frequency differs from the setpoint.
      if (pair.boxcar > 1 && key.startsWith("vpp")) continue;
      assert.ok(diff <= (key === "measuredHz" ? pair.hz * 1e-10 : 1e-8), key + " at " + pair.hz + " Hz");
    }
  }
  console.log("Maximum absolute differences", max);
  const repeats = Math.max(1, Math.round(4900 / pairs.length));
  const times = [[], []];
  for (let block = 0; block < 10; ++block) {
    for (const index of block % 2 ? [1, 0] : [0, 1]) {
      const estimate = index ? analyzeCapture : before;
      let sum = 0;
      const start = performance.now();
      for (let i = 0; i < repeats; ++i) for (const p of pairs) {
        const r = estimate(p, p.hz);
        sum += r.code + r.phase + r.gain + r.dc1;
      }
      if (block) times[index].push((performance.now() - start) / repeats);
      assert.ok(Number.isFinite(sum));
    }
  }
  const [a, b] = times.map(xs => xs.sort((a, b) => a - b)[4]);
  console.log("Median milliseconds per batch", { repeats, baseline: a, current: b, speedup: a / b });
}
