// Standalone Q6 checks with no dependency on a USB device or recorded files.
import assert from "node:assert/strict";
import { test } from "node:test";
import { analyzePulses, pulseCsv, pulseThresholds } from "../web/pulse-analysis.mjs";

function near(actual, expected, tolerance = 1e-10) {
  assert.ok(Number.isFinite(actual) && Math.abs(actual - expected) <= tolerance,
    `${actual} vs ${expected} (±${tolerance})`);
}

// Rise/fall positions are 50% crossings in sample units. A linear ramp
// spanning two sample intervals makes the interpolation check exact.
function pulse(n, { period = 100, width = period / 2, start = 10.25,
  lo = 12000, hi = 20000, ramp = 2, jump = () => 0 } = {}) {
  return Uint16Array.from({ length: n }, (_, i) => {
    const t = i - start - jump(i);
    const x = t - period * Math.floor(t / period);
    const d = x < width ? Math.min(x, width - x) : -Math.min(x - width, period - x);
    const a = ramp ? Math.max(0, Math.min(1, .5 + d / ramp)) : +(x < width);
    return Math.round(lo + (hi - lo) * a);
  });
}

function pair(a = {}, b = {}, n = 2048) {
  return { rate: 1e6, sequence: 17, zero1: 16000, zero2: 14000, scale1: 1 / 4000, scale2: 1 / 8000,
    ch1: pulse(n, a), ch2: pulse(n, b) };
}

function noPhase(p) {
  assert.equal(p.phase_deg, null);
  assert.equal(p.delay_s, null);
}

test("fractional crossing offsets do not change the 8/4-sample resolution limits", () => {
  // The second half of each cycle is the exact complement of the first.
  // The real period and both widths are integers, but the crossings are
  // usually not binary fractions. Vary the length across the histogram cut.
  for (const n of [40, 4095, 4096, 51000]) for (const skew of [50, 150, 500, 950, 1950]) {
    const shape = [1000, 1000 + skew, 5000, 5000, 5000, 5000 - skew, 1000, 1000];
    const ch1 = Uint16Array.from({ length: n }, (_, i) => shape[i % 8]);
    const ch2 = Uint16Array.from({ length: n }, (_, i) => shape[(i + 6) % 8]);
    for (const edge of ["rising", "falling", "auto"]) {
      const p = analyzePulses({ ...pair(), ch1, ch2 }, edge);
      for (const ch of [p.ch1, p.ch2]) {
        assert.ok(ch.valid, ch.reason);
        assert.equal(ch.reason, "");
        assert.equal(ch.hz, 125000);
        near(ch.duty, 50);
        assert.equal(ch.periodDeviation_s, 0);
        assert.equal(ch.widthDeviation_s, 0);
      }
      near(p.phase_deg, -90, 1e-8);
    }
  }
  // A single Q6 code on one edge is still a real loss of width. A change
  // on the final rise alone puts the measured mean below eight samples.
  const ch1 = Uint16Array.from({ length: 51000 },
    (_, i) => [1000, 1050, 5000, 5000, 5000, 4950, 1000, 1000][i % 8]);
  ch1[5]--;
  assert.equal(analyzePulses({ ...pair(), ch1, ch2: ch1 }).ch1.reason, "few-samples");
  ch1[5]++;
  ch1[ch1.length - 7]++;
  assert.equal(analyzePulses({ ...pair(), ch1, ch2: ch1 }).ch1.reason, "unstable-period");
});

test("the 1.5-sample minimum is inclusive on either polarity", () => {
  // At 2600 Q6 the crossings within this shape lie at 1+1/3 and
  // 2+5/6. A one-code step shifts the trailing crossing either way.
  for (const end of [2599, 2600, 2601]) {
    const shape = [1000, 2000, 5000, end];
    const ch1 = Uint16Array.from({ length: 51000 }, (_, i) => shape[(i + 2) % 32] ?? 1000);
    const ch2 = ch1.map(v => 6000 - v);
    const p = analyzePulses({ ...pair(), ch1, ch2 });
    for (const ch of [p.ch1, p.ch2]) {
      assert.equal(ch.valid, end >= 2600);
      assert.equal(ch.reason, end < 2600 ? "unresolved-pulse" : "few-samples");
    }
    if (end === 2600) {
      near(p.ch1.high_s * p.rate, 1.5);
      near(p.ch2.low_s * p.rate, 1.5);
    }
  }
});

test("the 40/50/60% check shifts both sides of each pulse and preserves the 50% export", () => {
  for (const n of [2048, 4096, 47504]) for (const edge of ["rising", "falling", "auto"]) {
    const q = pair({ width: 25, ramp: 4 }, { width: 75, ramp: 5 }, n);
    const a = analyzePulses(q, edge), csv = pulseCsv([a]), scan = pulseThresholds(q, edge);
    assert.equal(scan.step_s, 1e-6);
    for (const [k, width, ramp, low, span] of [[1,25,4,-1,2], [2,75,5,-.25,1]]) {
      const rec = scan["ch" + k];
      assert.equal(rec.edge, edge === "falling" ? edge : "rising");
      assert.equal(rec.cycles, a["ch" + k].cycles);
      assert.deepEqual(rec.rows.map(r => r.percent), [40,50,60]);
      for (const row of rec.rows) {
        const time = width + 2 * ramp * (.5 - row.percent / 100);
        near(row.volts, low + span * row.percent / 100);
        near(row.high_s, time * 1e-6, 1e-16);
        near(row.duty, time);
        assert.equal(row.reason, "");
      }
      near(rec.spread_s, .4 * ramp * 1e-6, 1e-16);
      assert.equal(rec.rows[1].high_s, a["ch" + k].high_s);
      assert.equal(rec.rows[1].duty, a["ch" + k].duty);
    }
    assert.equal(pulseCsv([analyzePulses(q, edge)]), csv);
  }
});

test("pulse threshold checks isolate clipped, absent and insufficiently sampled channels", () => {
  const q = pair();
  q.ch2[0] = 0;
  assert.equal(pulseThresholds(q).ch2.reason, "clipping");
  q.ch2 = null;
  assert.throws(() => pulseThresholds(q));
  q.enabled = 1;
  const scan = pulseThresholds(q);
  assert.equal(scan.ch2.reason, "disabled");
  assert.deepEqual(scan.ch2.rows, []);
  assert.equal(scan.ch1.rows.length, 3);
  q.ch1.fill(10000);
  assert.equal(pulseThresholds(q).ch1.spread_s, null);
  const narrow = pair({ width: 2, start: 10.5, ramp: 0 });
  assert.ok(pulseThresholds(narrow).ch1.rows.every(r => r.reason === "few-samples"));
  const filtered = pair({ width: 25, ramp: 4 }, { width: 75, ramp: 4 });
  for (let i = 12; i < filtered.ch1.length; i += 100) filtered.ch1[i] = 15600;
  const diag = pulseThresholds(filtered);
  assert.ok(diag.ch1.rows.length === 3 && diag.ch1.spread_s > 0);
});

test("pulse timing uses complete cycles, independent scales and post-decimation rate", () => {
  const q = pair({ width: 25 }, { width: 75, start: 35.25 });
  const a = analyzePulses(q);
  assert.equal(a.sequence, 17);
  assert.equal(a.boxcar, 1);
  assert.equal(a.matched, 20);
  near(a.delay_s, 25e-6);
  near(a.phase_deg, -90);
  for (const [c, duty, lowV, highV] of [[a.ch1, 25, -1, 1], [a.ch2, 75, -.25, .75]]) {
    assert.equal(c.valid, true);
    assert.equal(c.reason, "");
    assert.equal(c.cycles, 20);
    near(c.hz, 10000);
    near(c.duty, duty);
    near(c.high_s, duty * 1e-6);
    near(c.low_s, (100 - duty) * 1e-6);
    near(c.low_v, lowV);
    near(c.high_v, highV);
    near(c.periodDeviation_s, 0);
    near(c.widthDeviation_s, 0);
  }
  for (const boxcar of [1, 3, 12, 50]) {
    const b = analyzePulses({ ...q, boxcar, hz: 731, correction: 1.1 });
    assert.deepEqual(b, { ...a, boxcar });
  }
  const slow = analyzePulses({ ...q, rate: 197916.66666666666, boxcar: 12 });
  near(slow.ch1.hz, slow.rate / 100);
  near(slow.ch2.high_s, 75 / slow.rate);
  near(slow.delay_s, 25 / slow.rate);
  near(slow.phase_deg, -90);
});

test("the polarity is part of phase, high time always describes logic high", () => {
  const q = pair({ width: 25 }, { width: 75, start: 35.25 });
  const r = analyzePulses(q, "rising"), f = analyzePulses(q, "falling");
  assert.deepEqual(analyzePulses(q, "auto"), r);
  assert.equal(f.ch1.edge, "falling");
  near(f.ch1.high_s, 25e-6);
  near(f.ch2.low_s, 25e-6);
  near(f.ch2.duty, 75);
  near(f.phase_deg, 90);
  near(f.delay_s, -25e-6);
  near(r.phase_deg, -90);
  assert.throws(() => analyzePulses(q, "fall"), TypeError);
  const rows = pulseCsv([r, f]).trim().split("\r\n").map(line => line.split(";").slice(-2));
  assert.deepEqual(rows, [["CH1_timing_edge", "CH2_timing_edge"], ["rising", "rising"], ["falling", "falling"]]);
});

test("an inverted width-modulated carrier can be recovered without combining unlike edges", () => {
  const train = (shift, falling, w = 20) => Uint16Array.from({ length: 2044 }, (_, i) => {
    const t = i - 5 - shift, cycle = Math.floor(t / 100), x = t - cycle * 100;
    const width = cycle % 2 ? 80 : w;
    return (falling ? x >= 100 - width : x < width) ? 20000 : 12000;
  });
  for (const delay of [-41, -11, 0, 3, 27, 38]) {
    const q = { ...pair(), ch1: train(0, true), ch2: train(delay, true) };
    const auto = analyzePulses(q, "auto");
    assert.deepEqual(auto, analyzePulses(q, "falling"));
    assert.equal(analyzePulses(q, "rising").ch1.reason, "unstable-period");
    assert.equal(auto.ch1.cycles, 20);
    near(auto.ch1.duty, 50);
    near(auto.ch1.widthDeviation_s, 30e-6);
    near(auto.ch1.periodDeviation_s, 0);
    near(auto.ch1.hz, 10000);
    near(auto.ch2.hz, 10000);
    near(auto.phase_deg, -3.6 * delay);
    near(auto.delay_s, delay / 1e6);
    const fixed = analyzePulses({ ...q, ch1: pulse(2044, { width: 33 }) }, "auto");
    assert.equal(fixed.ch1.edge, "falling");
    near(fixed.ch1.duty, 33);
    near(fixed.ch2.hz, 10000);
    assert.notEqual(fixed.phase_deg, null);
    for (const flip of [true, false]) {
      const mixed = analyzePulses({ ...q, ch1: train(0, flip), ch2: train(delay, !flip) }, "auto");
      assert.ok(mixed.ch1.valid && mixed.ch2.valid);
      assert.notEqual(mixed.ch1.edge, mixed.ch2.edge);
      assert.equal(mixed.matched, 0);
      noPhase(mixed);
    }
    q.ch2[0] = 0;
    const clipped = analyzePulses(q, "auto");
    near(clipped.ch1.hz, 10000);
    assert.equal(clipped.ch2.reason, "clipping");
    noPhase(clipped);
    const short = analyzePulses({ ...q, ch2: train(0, true, 1) }, "auto");
    assert.equal(short.ch2.valid, false);
    noPhase(short);
  }
});

test("raw records resolve 1% pulses at different acquisition rates", () => {
  for (const [n, period, rate] of [
    [23748, 2375, 2_375_000], [4752, 475, 475_000_000], [201000, 20000, 20_000_000]
  ]) {
    const q = pair({ period, width: period * .01 },
      { period, width: period * .99, start: 10.25 + period / 4 }, n);
    const p = analyzePulses({ ...q, rate, boxcar: 1 });
    assert.equal(p.ch1.reason, "");
    assert.equal(p.ch2.reason, "");
    near(p.ch1.hz, rate / period);
    near(p.ch2.hz, rate / period);
    near(p.ch1.duty, 1);
    near(p.ch2.duty, 99);
    near(p.ch1.high_s, period / (100 * rate), 1e-14);
    near(p.ch2.low_s, p.ch1.high_s, 1e-14);
    near(p.delay_s, period / (4 * rate), 1e-14);
    near(p.phase_deg, -90);
  }
});

test("fractional crossings, partial pulses and opposite polarities of relative delay", () => {
  const period = 101.25;
  for (const start of [-64.75, -27.25, 0, 10.25, 39.5]) {
    for (const d of [-22.5, 0, 22.5, 49.5]) {
      const q = pair({ period, width: 21.75, start },
        { period, width: 49.25, start: start + d, lo: 15612, hi: 17660 }, 2031);
      const old = q.ch1.slice();
      const p = analyzePulses(q);
      assert.deepEqual(q.ch1, old);
      near(p.ch1.hz, q.rate / period);
      near(p.ch2.hz, q.rate / period);
      near(p.ch1.high_s, 21.75e-6);
      near(p.ch2.low_s, 52e-6);
      near(p.ch1.duty, 2175 / period);
      near(p.ch2.duty, 4925 / period);
      near(p.delay_s, d / q.rate);
      near(p.phase_deg, -360 * d / period);
    }
  }
});

test("circular mean remains at half a turn across the phase wrap", () => {
  const q = pair({}, { start: 60.25, jump: i => Math.floor(i / 100) % 2 ? .25 : -.25 }, 2090);
  const p = analyzePulses(q);
  assert.equal(p.matched, 20);
  near(Math.abs(p.phase_deg), 180);
  near(Math.abs(p.delay_s), 50e-6);
  near(p.ch2.periodDeviation_s, .5e-6);
});

test("no common phase for unrelated frequencies or significant phase wander", () => {
  const different = analyzePulses(pair({}, { period: 101 }));
  assert.ok(different.ch1.valid && different.ch2.valid);
  assert.equal(different.matched, 0);
  noPhase(different);
  // Same mean frequency and 20 matched rises. A slow modulation makes the
  // phase incoherent even though each period is within the stability gate.
  const drift = analyzePulses(pair({}, {
    start: 35.25, jump: i => Math.round(16 * Math.sin(2 * Math.PI * i / 2000)) / 4
  }));
  assert.ok(drift.ch1.valid && drift.ch2.valid);
  near(drift.ch1.hz, drift.ch2.hz);
  assert.equal(drift.matched, 20);
  noPhase(drift);
});

test("narrow high and low pulses have symmetric resolution warnings", () => {
  for (const [width, reason] of [[1, "unresolved-pulse"], [2, "few-samples"], [4, ""]]) {
    const q = pair({ period: 200, width, ramp: 0 }, { period: 200, width: 200 - width, ramp: 0 });
    const p = analyzePulses(q);
    assert.equal(p.ch1.reason, reason);
    assert.equal(p.ch2.reason, reason);
    if (width === 1) {
      assert.ok(!p.ch1.valid && !p.ch2.valid);
      noPhase(p);
    } else {
      near(p.ch1.duty, width / 2);
      near(p.ch2.duty, 100 - width / 2);
      near(p.ch1.high_s, p.ch2.low_s);
      near(p.phase_deg, 0);
    }
  }
});

test("the shortest high or low interval can be hidden by a long average", () => {
  for (const [width, reason] of [[1, "unresolved-pulse"], [2, "few-samples"], [4, ""]]) {
    const q = pair();
    for (let i = 0; i < q.ch1.length; ++i) {
      // Alternate the shorter interval with one 9 samples long.
      const w = i % 200 < 100 ? width : 9;
      const t = i % 100;
      q.ch1[i] = t >= 1 && t <= w ? 20000 : 12000;
      q.ch2[i] = t >= 1 && t <= 100 - w ? 20000 : 12000;
    }
    const p = analyzePulses(q);
    assert.equal(p.ch1.reason, reason);
    assert.equal(p.ch2.reason, reason);
    if (width === 1) {
      assert.ok(!p.ch1.valid && !p.ch2.valid);
      noPhase(p);
    } else {
      near(p.ch1.duty, (9 + width) / 2);
      near(p.ch2.duty, 100 - p.ch1.duty);
      near(p.ch1.widthDeviation_s, (9 - width) / 2e6);
      near(p.ch2.widthDeviation_s, p.ch1.widthDeviation_s);
    }
  }
});

test("a long flat baseline cannot hide a missing high or low plateau", () => {
  const q = pair();
  for (let i = 0; i < q.ch1.length; ++i) {
    const triangle = Math.max(0, 1 - Math.abs(i % 100 - 30) / 8);
    q.ch1[i] = 12000 + 8000 * triangle;
    q.ch2[i] = 20000 - 8000 * triangle;
  }
  const p = analyzePulses(q);
  assert.equal(p.ch1.reason, "no-plateau");
  assert.equal(p.ch2.reason, "no-plateau");
  noPhase(p);
});

test("reject flat, clipped, weak, undersampled or irregular input independently", () => {
  const clean = pair().ch1;
  const cases = [
    [pulse(2048, { hi: 12000 }), "no-levels"],
    [pulse(2048, { hi: 12255 }), "low-signal"],
    [pulse(2048, { period: 7, width: 3, ramp: 0 }), "unstable-period"],
    [pulse(2048, { jump: i => i > 650 ? 6 : 0 }), "unstable-period"],
    [pulse(2048, { period: 800, start: 650 }), "short-record"],
    [Uint16Array.from(clean, (_, i) => 16000 + 4000 * Math.sin(2 * Math.PI * i / 100)), "no-plateau"]
  ];
  for (const limit of [0, 32192, 65535]) {
    const clipped = clean.slice();
    clipped[1500] = limit;
    cases.push([clipped, "clipping"]);
  }
  for (const [bad, reason] of cases) {
    for (const key of ["ch1", "ch2"]) {
      const p = analyzePulses({ ...pair(), [key]: bad });
      assert.equal(p[key].valid, false);
      assert.equal(p[key].reason, reason);
      const other = p[key === "ch1" ? "ch2" : "ch1"];
      assert.ok(other.valid);
      near(other.hz, 10000);
      assert.equal(p.matched, 0);
      noPhase(p);
    }
  }
  const exact = analyzePulses(pair({ lo: 1, hi: 257 }, { lo: 31935, hi: 32191 }));
  assert.ok(exact.ch1.valid && exact.ch2.valid);
  const fast = analyzePulses(pair({ period: 8, ramp: 0 }, { period: 8, ramp: 0 }));
  near(fast.ch1.hz, 125000);
  near(fast.phase_deg, 0);
});

test("bounded noise and mild overshoot leave a stable 25/75% pair", () => {
  const q = pair({ width: 25 }, { width: 75, start: -14.75 });
  let seed = 6;
  for (const c of [q.ch1, q.ch2]) {
    for (let i = 0; i < c.length; ++i) {
      seed = (1664525 * seed + 1013904223) >>> 0;
      c[i] += (seed >>> 25) - 64;
      if (i % 100 === 14) c[i] += 500;
    }
  }
  const p = analyzePulses(q);
  for (const [c, duty] of [[p.ch1, 25], [p.ch2, 75]]) {
    near(c.duty, duty, .02);
    near(c.hz, 10000, .2);
    assert.ok(c.periodDeviation_s > 0 && c.periodDeviation_s < 40e-9);
    assert.ok(c.widthDeviation_s > 0 && c.widthDeviation_s < 40e-9);
  }
  near(p.phase_deg, 90, .05);
  near(p.delay_s, -25e-6, 14e-9);
});

test("malformed Q6 records are rejected before analysis", () => {
  const q = pair();
  for (const boxcar of [0, -1, 51, 2.5, "12", NaN, null]) {
    assert.throws(() => analyzePulses({ ...q, boxcar }), TypeError);
  }
  for (const bad of [
    { ch1: Array.from(q.ch1) }, { ch2: new Int16Array(2048) }, { ch1: q.ch1.subarray(1) },
    { ch1: new Uint16Array(15), ch2: new Uint16Array(15) }, { rate: 0 }, { rate: Infinity },
    { rate: "1000" }, { zero1: NaN }, { zero2: null }, { scale1: -1 }, { scale2: 0 }
  ]) assert.throws(() => analyzePulses({ ...q, ...bad }), TypeError);
});

test("pulse CSV separates a true zero phase from missing results", () => {
  const a = analyzePulses(pair());
  const b = analyzePulses({ ...pair({ lo: 0 }), sequence: 18, boxcar: 12 });
  const lines = pulseCsv([a, b]).split("\r\n");
  assert.equal(lines.length, 4);
  assert.equal(lines.pop(), "");
  const [header, valid, partial] = lines.map(s => s.split(";"));
  assert.equal(valid.length, header.length);
  assert.equal(partial.length, header.length);
  assert.equal(new Set(header).size, header.length);
  assert.deepEqual(valid.slice(0, 6), ["17", "1000000", "1", "20", "0", "0"]);
  assert.deepEqual(partial.slice(0, 6), ["18", "1000000", "12", "0", "", ""]);
  for (const [field, expected] of [["CH1_valid", "false"], ["CH1_reason", "clipping"],
    ["CH1_hz", ""], ["CH2_valid", "true"], ["CH2_duty", "50"], ["CH2_hz", "10000"]]) {
    assert.equal(partial[header.indexOf(field)], expected);
  }
  assert.equal(pulseCsv([]), lines[0] + "\r\n");
});

test("histogram quantiles equal full sorting on both sides of the crossover", () => {
  let seed = 0x350;
  for (const n of [4095, 4096, 4097, 23752, 65535, 65536, 201000]) {
    const q = pair({ period: 256, width: 43, lo: 600, hi: 31000 },
      { period: 256, width: 192, start: 251.125, lo: 15100, hi: 15800 }, n);
    for (const ch of [q.ch1, q.ch2]) {
      for (let j = 0; j < n; ++j) {
        seed = (Math.imul(1664525, seed) + 1013904223) >>> 0;
        ch[j] += (seed >>> 26) - 32;
      }
    }
    const p = analyzePulses(q);
    for (const k of [1, 2]) {
      const c = p["ch" + k];
      assert.ok(c.valid, c.reason);
      const data = [...q["ch" + k]].sort((a, b) => a - b);
      const t = Math.floor(n / 1000), cut = (data[t] + data[n - 1 - t]) / 2;
      for (const [field, values] of [["low_v", data.filter(x => x <= cut)], ["high_v", data.filter(x => x > cut)]]) {
        const median = values[Math.floor(values.length / 2)];
        near(c[field], (median - q["zero" + k]) * q["scale" + k]);
      }
    }
    q.ch1[n - 1] = 32192;
    q.ch2[0] = 0;
    const clipped = analyzePulses(q);
    assert.equal(clipped.ch1.reason, "clipping");
    assert.equal(clipped.ch2.reason, "clipping");
  }
  assert.throws(() => analyzePulses(pair({}, {}, 201001)), TypeError);
  assert.throws(() => analyzePulses({ ...pair({}, {}, 4021), boxcar: 50 }), TypeError);
});
