import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { fitRC } from "./rc-fit.mjs";
import { compare, markers } from "../web/bode-analysis.mjs";
import { decodeReference } from "../web/bode-files.mjs";

test("T8b bench captures: RC cutoff, repeated sweep, direct connection", () => {
  const capture = name => {
    const url = new URL("../docs/evidence/plus-t8/" + name + ".json", import.meta.url);
    const record = decodeReference(readFileSync(url, "utf8"));
    assert.equal(record.source, "usb");
    return record.points;
  };
  const wide = capture("rc-330-4u7"), narrow = capture("rc-70-130");
  assert.equal(wide.length, 45);
  assert.equal(narrow.length, 13);
  const fit = fitRC(wide);
  assert.equal(fit.accepted, 45);
  assert.equal(fit.type, "lowpass");
  const edge = markers(wide).levels[0];
  assert.equal(edge.left, null);
  assert.ok(Math.abs(edge.right - 102.52) < 0.01);
  assert.equal(compare(narrow, wide, { gainTol: 0.5, phaseTol: 2 }).status, "PASS");
  const direct = capture("direct-10x");
  assert.equal(direct.length, 7);
  assert.equal(markers(direct).resonance, false);
  assert.ok(direct.every(p => !p.code && Math.abs(p.gain) < 0.1 && Math.abs(p.phase) < 0.5));
});

// Complex voltage divider. The capacitor's reactance is negative.
const r = 2200, c = 47e-9, k = 0.81, fc = 1 / (2 * Math.PI * r * c);
function sweep(low) {
  return Array.from({ length: 60 }, (_, i) => {
    const measuredHz = 80 * 10 ** (i / 20);
    const x = -1 / (2 * Math.PI * measuredHz * c);
    const [re, im] = low ? [x * x, r * x] : [r * r, -r * x];
    return { code: 0, hz: Math.round(measuredHz), measuredHz,
      phase: Math.atan2(im, re) * 180 / Math.PI,
      gain: 20 * Math.log10(k * Math.hypot(re, im) / (r * r + x * x)) };
  });
}

for (const low of [true, false]) {
  test(low ? "RC lowpass" : "RC highpass", () => {
    const points = sweep(low);
    points[2].phase += 360;
    points[15].gain += 12;
    points[40].code = 4;
    const fit = fitRC(points.reverse());
    assert.equal(fit.type, low ? "lowpass" : "highpass");
    assert.equal(fit.rejected, 1);
    assert.deepEqual(fit.outliers.map(p => p.hz), [points[44].hz]);
    assert.ok(Math.abs(fit.fcHz / fc - 1) < 0.001);
    assert.ok(Math.abs(fit.passbandRatio - k) < 0.001);
    assert.ok(fit.rmsDb > 1 && fit.inlierRmsDb < 0.001);
    assert.ok(Math.abs(fit.crossing.hz / fc - 1) < 0.003);
    assert.ok(Math.abs(fit.crossing.phaseDeg - (low ? -45 : 45)) < 0.1);
  });
}

test("leave gaps at the cutoff and distinguish flat or unusable sweeps", () => {
  const points = sweep(true);
  points.find(p => p.measuredHz > fc).code = 1;
  assert.equal(fitRC(points).crossing, null);
  assert.equal(fitRC(points.slice(0, 2)).status, "insufficient");
  assert.equal(fitRC(points.map(p => ({ ...p, gain: 0, phase: 0 }))).type, null);
  assert.equal(fitRC(points.map(p => ({ ...p, phase: 180 }))).status, "poor-fit");
});

test("frequency mismatch is invalid and reported scatter affects residual screening", () => {
  const points = sweep(true);
  points[8].measuredHz *= 1.05;
  points[13].gain += 0.46;
  const tight = fitRC(points);
  assert.equal(tight.rejected, 1);
  assert.deepEqual(tight.outliers.map(p => p.hz), [points[13].hz]);
  points[13].gainSd = 0.09;
  assert.deepEqual(fitRC(points).outliers, []);
});
