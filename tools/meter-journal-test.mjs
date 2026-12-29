import assert from "node:assert/strict";
import test from "node:test";
import { createJournal, demoMeter, encodeJournal, journalIndex, meterCommand, parseMeter, readMeter } from "../web/meter-journal.mjs";

// T9 pc_setup(0x5e) reply from the ARM lab fixture after entering full
// meter mode. The square wave on CH1 has no DC, CH2 has 0.5 V DC.
const arm = Buffer.from("RE1UOf8UAAADAAAAAwAAAJkBWwACAAEBAgIAAQMAAAAAAAAAAAAAAAAAAAAAAABAAAAAAAAAAEAAAAAAAAAQQAAAAAAAAAAAAAAAAAAAAAAAAAAAAECPQAAAAAAAAAAAAAAAAAAA4D/oddIlibbrPzKLRNevoOY/AAAAAAAAAEAAAAAAAADgPwAAAAAAAOA/AAAAAACIo0AAAAAAAAAAAA==", "base64");
function wire({ tick = 5375, frames = [3, 3], acquisition = Math.max(...frames),
  states = [1, 1], inputs = [2, 2], mode = 2, flags = 0, screen = 0, command = 1 } = {}) {
  // WebUSB may return a DataView into a larger buffer.
  const view = new DataView(new ArrayBuffer(189), 13, 160);
  new Uint8Array(view.buffer, view.byteOffset, view.byteLength).set(arm);
  view.setUint32(4, tick, true);
  view.setUint32(28, acquisition, true);
  view.setUint8(20, mode);
  view.setUint8(21, flags);
  view.setUint8(26, screen);
  view.setUint8(27, command);
  for (const k of [0, 1]) {
    view.setUint32(8 + 4 * k, frames[k], true);
    view.setUint8(22 + k, mode ? states[k] : 0);
    view.setUint8(24 + k, inputs[k]);
    if (inputs[k] & 4) view.setFloat64(88 + k * 64, k ? .5 : -.25, true);
  }
  return view;
}
const sample = options => parseMeter(wire(options));

test("DMT9 decodes a real ARM reply, per-channel REL and matching frame ids", () => {
  const raw = parseMeter(new DataView(arm.buffer, arm.byteOffset, arm.byteLength));
  assert.deepEqual(raw, sample());
  assert.deepEqual(raw.battery, { percent: 91, volts: 4.09 });
  assert.deepEqual(raw.channels.map(c => [c.frame, c.dc, c.vpp, c.hz]), [[3, 0, 4, 1000], [3, .5, 2, 2500]]);
  assert.equal(raw.delta, -.5);
  const relative = sample({ flags: 255, inputs: [7, 6] });
  assert.ok(relative.hold && relative.stop && relative.avg && relative.rel && relative.roll &&
    relative.gen && relative.available && relative.trend);
  assert.deepEqual(relative.channels.map(c => [c.coupling, c.absolute, c.reference, c.dc, c.min, c.max]),
    [["AC", 0, -.25, .25, .25, .25], ["DC", .5, .5, 0, 0, 0]]);
  assert.equal(relative.delta, .25);
  assert.equal(relative.channels[0].rms, 2);
  assert.equal(relative.channels[0].ac, 2);
  assert.equal(sample({ flags: 4, inputs: [6, 2] }).delta, null);
  assert.equal(sample({ frames: [4, 3] }).delta, null);
  assert.equal(sample({ inputs: [0, 2] }).channels[0].min, null);
  for (const state of [0, 2, 3, 4]) {
    const r = sample({ states: [state, 1] });
    assert.equal(r.delta, null);
    for (const key of ["absolute", "dc", "ac", "rms", "vpp", "min", "max", "hz"]) {
      assert.equal(r.channels[0][key], null);
    }
  }
  const empty = wire();
  empty.setUint32(16, 0, true);
  empty.setFloat64(80, 0, true);
  assert.equal(parseMeter(empty).battery, null);
  assert.equal(parseMeter(empty).channels[0].hz, null);
});

test("only exact -2 on a valid input means fewer than four samples per period", () => {
  for (const state of [0, 1, 2, 3, 4]) {
    for (const hz of [0, -1, -2, -2 + Number.EPSILON, -2 - 2 * Number.EPSILON, 50]) {
      const data = wire({ states: [1, state] });
      data.setFloat64(144, hz, true);
      const [a, b] = parseMeter(data).channels;
      assert.equal(a.hz, 1000);
      assert.equal(a.hzUndersampled, false);
      assert.equal(b.hz, state === 1 && hz > 0 ? hz : null);
      assert.equal(b.hzUndersampled, state === 1 && hz === -2);
    }
  }
});

test("DMT9 rejects out-of-bounds replies, invalid enums and invalid readings", () => {
  for (const wrong of [undefined, null, arm, new DataView(new ArrayBuffer(159)), new DataView(new ArrayBuffer(161))]) {
    assert.throws(() => parseMeter(wrong), /DMT9/);
  }
  for (const [at, value] of [[0, 0], [20, 3], [22, 5], [23, 255], [24, 8], [25, 4], [26, 3],
    [27, 6], [27, 0x40], [27, 0x86], [27, 0xc1], [18, 101]]) {
    const data = wire();
    data.setUint8(at, value);
    assert.throws(() => parseMeter(data), /DMT9/);
  }
  for (const [offset, value] of [[32, NaN], [40, -1], [56, -1], [64, 1], [80, Infinity], [152, -Infinity]]) {
    const data = wire({ flags: 4, inputs: [6, 6] });
    data.setFloat64(offset, value, true);
    assert.throws(() => parseMeter(data), /DMT9/);
  }
});

test("log only new groups, retaining gaps through AVG4, HOLD, STOP, reset, invalid data and pauses", () => {
  const journal = createJournal();
  const push = (frame, patch) => journal.add(sample({ tick: frame * 100, frames: [frame, frame], ...patch }));
  assert.equal(push(20).elapsedMs, 0);
  assert.equal(push(20, { flags: 2, acquisition: 23 }), null);
  assert.deepEqual(push(24, { flags: 2 }).gaps, [true, true]);
  assert.deepEqual(push(28, { flags: 2 }).gaps, [false, false]);
  for (const [index, patch] of [{ flags: 1 }, { flags: 8 }, { inputs: [0, 0] },
    { states: [2, 4] }, { mode: 0 }].entries()) {
    const frame = 29 + 2 * index;
    assert.equal(push(frame, patch), null);
    assert.equal(push(frame), null);
    assert.deepEqual(push(frame + 1).gaps, [true, true]);
  }
  assert.equal(push(38, { flags: 4, inputs: [6, 6] }), null);
  assert.deepEqual(push(39, { flags: 4, inputs: [6, 6] }).gaps, [true, true]);
  journal.gap();
  assert.equal(push(39), null);
  assert.deepEqual(push(40).gaps, [true, true]);
  assert.equal(journal.entries.at(-1).elapsedMs, 2000);
  journal.clear();
  assert.equal(push(40), null);
  assert.equal(journal.entries.length, 0);
  assert.equal(push(41).elapsedMs, 0);
  assert.equal(journal.add(sample({ tick: 4200, frames: [42, 42] }), false), null);
  assert.equal(push(42), null);
  assert.deepEqual(push(43).gaps, [true, true]);
  assert.equal(journal.entries.at(-1).elapsedMs, 200);
  journal.gap(true);
  assert.deepEqual(push(2).gaps, [true, true]);
});

test("time and frames wrap independently, late replies cannot reopen old groups", () => {
  const journal = createJournal(2);
  const push = (tick, frame) => journal.add(sample({ tick, frames: [frame, frame] }));
  assert.equal(push(0xfffffffa, 0xfffffffe).elapsedMs, 0);
  assert.equal(push(2, 0xffffffff).elapsedMs, 8);
  assert.equal(push(3, 0).elapsedMs, 9);
  assert.equal(push(0xffffffff, 2), null);
  assert.equal(push(6, 0xfffffffd), null);
  assert.equal(push(6, 1).elapsedMs, 12);
  assert.deepEqual(journal.entries.map(r => r.frames[0]), [0, 1]);
  assert.throws(() => createJournal(0));
});

test("a second input cannot smuggle an older group past HOLD, STOP, Pause or Clear", () => {
  for (const boundary of ["hold","stop","pause","clear"]) {
    const journal = createJournal();
    const incoming = (tick,frames,flags=0) => sample({tick,frames,flags});
    journal.add(incoming(0xffffffc0,[7,7]));
    if (boundary === "pause") journal.pause(true);
    if (boundary === "clear") journal.clear();
    assert.equal(journal.add(incoming(5,[11,7],boundary === "hold" ? 1 : boundary === "stop" ? 8 : 0),
      boundary !== "clear"),null);
    journal.pause(false);
    const old = incoming(0xfffffff0,[7,8]);
    assert.equal(journal.add(old),null);
    const ok = journal.add(incoming(6,[12,12]));
    assert.deepEqual(ok.gaps,[true,true]);
    assert.equal(ok.elapsedMs,boundary === "clear" ? 0 : 70);
  }
  const j=createJournal();
  j.add(sample({tick:0xfffffff0, frames:[7,7]}));
  // The new meter has no measurement yet. Its placeholder zero must
  // not hide a genuine measurement just before counter wrap.
  j.add(sample({tick:0, frames:[0,0], states:[0,0]}));
  assert.equal(j.add(sample({tick:0xfffffff2, frames:[9,9]})).elapsedMs,2);
});

test("USB journal uses host receipt times for windows and keeps raw ARM ticks in CSV", () => {
  let now = 123456;
  const journal = createJournal(4, () => now);
  const push = (frame, tick) => journal.add(sample({ tick, frames: [frame, frame] }));
  assert.equal(push(5, 0xfffffff0).elapsedMs, 0);
  now += 900;
  assert.equal(push(5, 0xfffffff0), null);
  now += 200;
  assert.equal(push(6, 940).elapsedMs, 1100);
  assert.equal(journal.view("dc", 1).first, 1);
  assert.equal(journal.view("dc", 1.1).first, 0);
  const csv = encodeJournal(journal);
  assert.match(csv, /Time=host_receive_monotonic/);
  assert.match(csv, /\r\n1100;940;6;/);
  journal.pause(true);
  now += 400;
  assert.equal(push(7, 1200), null);
  journal.pause(false);
  now += 80;
  assert.equal(push(8, 1300).elapsedMs, 1580);
  journal.gap(true);
  now += 4000;
  assert.equal(push(1, 200).elapsedMs, 5580);
  journal.clear();
  assert.equal(push(1, 200), null);
  assert.equal(push(2, 300).elapsedMs, 0);
});

test("the two channels advance independently, CSV preserves DC, REL and blank gaps", () => {
  const journal = createJournal();
  const push = options => journal.add(sample(options));
  push();
  const one = push({ frames: [4, 3], states: [1, 4] });
  assert.equal(one.channels[1], null);
  assert.equal(one.delta, null);
  const two = push({ frames: [4, 5] });
  assert.equal(two.channels[0], null);
  assert.equal(two.gaps[1], true);
  const both = push({ frames: [6, 6], flags: 4, inputs: [7, 6] });
  assert.equal(both.delta, .25);
  assert.equal(both.channels[0].dc, .25);
  const csv = encodeJournal(journal);
  assert.ok(csv.startsWith("\uFEFF# DPOS350P DMT9; Source=USB"));
  const [header, ...rows] = csv.trimEnd().split("\r\n").slice(2).map(row => row.split(";"));
  assert.equal(rows.length, 4);
  assert.ok(rows.every(r => r.length === header.length));
  const at = (i, key) => rows[i][header.indexOf(key)];
  assert.equal(at(1, "CH2_DC_V"), "");
  assert.equal(at(1, "CH2_State"), "4");
  assert.equal(at(2, "CH1_Hz"), "");
  assert.equal(at(2, "CH2_Gap_before"), "1");
  assert.equal(at(3, "CH2_DC_absolute_V"), "0.5");
  assert.equal(at(3, "CH2_DC_reference_V"), "0.5");
  assert.equal(at(3, "CH2_DC_V"), "0");
  assert.equal(at(3, "DC_CH1_minus_CH2_V"), "0.25");
  journal.clear();
  journal.gap(true);
  for (const t of [0, 10, 124, 125, 180, 250]) journal.add(demoMeter(t));
  assert.deepEqual(journal.entries.map(e => e.elapsedMs), [0, 125, 250]);
  assert.match(encodeJournal(journal, true), /SIMULATED/);
  assert.equal(demoMeter(500, 0).channels[0].dc, null);
});

function group(journal, frame, a, b, { tick = 1000 * frame, reference, hz, record = true, ...options } = {}) {
  const data = wire({ frames: [frame, frame], tick, ...options });
  data.setFloat64(32, a, true);
  data.setFloat64(96, b, true);
  if (reference !== undefined) data.setFloat64(88, reference, true);
  if (hz !== undefined) data.setFloat64(80, hz, true);
  return journal.add(parseMeter(data), record);
}

test("low sampling breaks only that frequency trace and exports a flag only on fresh rows", () => {
  const j = createJournal();
  group(j, 1, 1, 2);
  const flagged = group(j, 2, 1, 2, { hz: -2 });
  assert.equal(flagged.channels[0].hzUndersampled, true);
  assert.equal(flagged.channels[0].hz, null);
  assert.equal(flagged.delta, -1);
  assert.deepEqual(j.view("hz").stats.map(s => s.count), [0, 2]);
  assert.deepEqual(j.view("dc").stats.map(s => s.count), [2, 2]);
  assert.equal(j.view("delta").stats[0].count, 2);
  group(j, 3, 1, 2, { hz: 50 });
  assert.deepEqual(j.view("hz").stats.map(s => s.mean), [50, 2500]);
  assert.deepEqual(j.view("hz").stats.map(s => s.count), [1, 3]);
  group(j, 4, 1, 2, { hz: 0, frames: [4, 3] });
  const [header, ...rows] = encodeJournal(j).split("\r\n").slice(2, -1).map(s => s.split(";"));
  assert.deepEqual(header.slice(-3), ["CH2_Hz", "CH1_Hz_undersampled", "CH2_Hz_undersampled"]);
  assert.deepEqual(rows.map(row => row.slice(-2)), [["0", "0"], ["1", "0"], ["0", "0"], ["0", ""]]);
  assert.deepEqual(rows.map(row => row[header.indexOf("CH1_Hz")]), ["1000", "", "50", ""]);
});

test("statistics share the visible time window, include its boundary and use population sigma", () => {
  const j = createJournal();
  for (let i = 0; i <= 4; i++) group(j, i, i, 10 * i, { tick: 10000 * i });
  const v = j.view("dc", 30);
  assert.deepEqual([v.first, v.from, v.latest], [1, 10000, 40000]);
  assert.deepEqual(v.stats, [
    { count: 4, min: 1, max: 4, mean: 2.5, sigma: Math.sqrt(1.25) },
    { count: 4, min: 10, max: 40, mean: 25, sigma: Math.sqrt(125) }
  ]);
  assert.equal(j.view("dc", 30), v);
  assert.equal(j.view("dc").stats[0].count, 5);
  assert.deepEqual(j.view("delta", 30).stats, [
    { count: 4, min: -36, max: -9, mean: -22.5, sigma: Math.sqrt(101.25) }
  ]);
  assert.deepEqual(j.view("hz", 1).stats[1], { count: 1, min: 2500, max: 2500, mean: 2500, sigma: 0 });
  assert.throws(() => j.view("hz", -1), RangeError);
  assert.throws(() => j.view("other"), RangeError);
});

test("small fluctuations on a large bias survive stable variance computation and ring eviction", () => {
  const j = createJournal(4), bias = 500_000_000, step = 2 ** -23;
  group(j, 1, 0, 0);
  for (let i = 1; i <= 4; i++) group(j, i + 1, bias + i * step, -3);
  const [a, b] = j.view("dc").stats;
  assert.equal(a.count, 4);
  assert.equal(a.mean, bias + 2.5 * step);
  assert.ok(Math.abs(a.sigma - step * Math.sqrt(1.25)) < 1e-22);
  assert.deepEqual(b, { count: 4, min: -3, max: -3, mean: -3, sigma: 0 });
});

test("full journal, 32-bit wrap and eviction against exact integer sums and linear cursor search", () => {
  const j = createJournal(), rows = [];
  const bias = 2 ** 25, step = 2 ** -18;
  assert.equal(journalIndex(j.view("dc"),0),-1);
  let ms=0, seed=323;
  function random() {
    seed = (Math.imul(seed,1664525)+1013904223)>>>0;
    return (seed>>>22)-512;
  }
  for (let i=0; i<21503; ++i) {
    const a=random(), b=random();
    if (i%7) ms += 1+(random()&255);
    const frame = (0xfffff430+i)>>>0, tick = (0xffffe720+ms)>>>0;
    const row = group(j,frame,bias+a*step,bias+b*step,{tick});
    assert.equal(row.elapsedMs,ms);
    rows.push({ms,values:[a,b,a-b]});
  }
  const kept=rows.slice(-10000);
  assert.equal(j.entries.length,10000);
  assert.equal(j.entries[0].elapsedMs,kept[0].ms);
  for (const seconds of [0,600,120,30,1,.002]) {
    const visible=kept.filter(r=>!seconds || r.ms>=ms-seconds*1000);
    for (const k of [0,1,2]) {
      const view=j.view(k===2?"delta":"dc",seconds);
      assert.equal(view.first,10000-visible.length);
      const x=visible.map(r=>r.values[k]);
      const n=x.length, sum=x.reduce((s,v)=>s+v,0), squares=x.reduce((s,v)=>s+v*v,0);
      const numer=n*squares-sum*sum;
      assert.ok(Number.isSafeInteger(numer));
      const scale=k===2 ? 0 : bias;
      const stat=view.stats[k===1?1:0];
      assert.equal(stat.count,n);
      assert.equal(stat.min,scale+Math.min(...x)*step);
      assert.equal(stat.max,scale+Math.max(...x)*step);
      assert.ok(Math.abs(stat.mean-(scale+step*sum/n))<1e-12);
      assert.ok(Math.abs(stat.sigma-step*Math.sqrt(numer)/n)<1e-16);
    }
    const view=j.view("dc",seconds);
    for (let i=0; i<100; ++i) {
      const p=Math.min(9998,view.first+Math.floor((9999-view.first)*i/100));
      const t=(kept[p].ms+kept[p+1].ms)/2+(i%3-1)*.01;
      let index=9999;
      for (let k=9998;k>=view.first;--k)
        if (Math.abs(kept[k].ms-t)<Math.abs(kept[index].ms-t)) index=k;
      assert.equal(journalIndex(view,t),index);
    }
  }
});

test("unchanged or paused reports retain the view, actual interruptions invalidate it", () => {
  const j=createJournal();
  group(j,1,3,7);
  const a=j.view("dc");
  group(j,1,3,7);
  assert.equal(j.view("dc"),a);
  group(j,1,3,7,{states:[4,1]});
  assert.deepEqual(j.view("dc").stats.map(s=>s.count),[0,1]);
  j.pause(true);
  const b=j.view("dc");
  for (let i=2;i<500;++i) group(j,i,3,7);
  assert.equal(j.view("dc"),b);
  assert.deepEqual(b.stats.map(s=>s.count),[0,1]);
  j.pause(false);
  assert.deepEqual(j.view("dc").stats.map(s=>s.count),[0,0]);
  group(j,500,3,7);
  assert.deepEqual(j.view("dc").stats.map(s=>s.count),[1,1]);
  j.clear();
  assert.equal(journalIndex(j.view("dc"),1000),-1);
});

test("mode, AVG, REL, coupling and reference changes cut only the affected series", () => {
  const j = createJournal();
  const counts = () => [...j.view("dc").stats, ...j.view("delta").stats].map(s => s.count);
  group(j, 10, 4, 3, { mode: 1 });
  group(j, 11, 5, 6);
  assert.deepEqual(counts(), [1, 1, 1]);
  group(j, 12, 4, 3);
  assert.deepEqual(counts(), [2, 2, 2]);
  group(j, 12, 4, 3, { flags: 2 }); // New setting, no completed AVG4 group yet.
  assert.deepEqual(counts(), [0, 0, 0]);
  group(j, 16, 5, 3, { flags: 2 });
  group(j, 20, 6, 4, { flags: 2, inputs: [3, 2] });
  assert.deepEqual(counts(), [1, 2, 1]);
  const rel = { flags: 6, inputs: [6, 6] };
  group(j, 24, 2, .5, rel);
  assert.deepEqual(counts(), [1, 1, 1]);
  assert.equal(j.view("delta").stats[0].mean, 2.25);
  group(j, 28, 2, .5, { ...rel, reference: 1 });
  assert.deepEqual(counts(), [1, 2, 1]);
  assert.equal(j.view("dc").stats[0].mean, 1);
  assert.equal(j.view("delta").stats[0].mean, 1);
  group(j, 32, 2, .5, { ...rel, inputs: [2, 6] });
  assert.deepEqual(counts(), [1, 3, 0]);
  group(j, 36, 2, .5, { ...rel, flags: 6 | 16 });
  assert.deepEqual(counts(), [1, 1, 1]);
});

test("alternating inputs count each group once, retain REL and resume differences only on paired groups", () => {
  const j = createJournal();
  const add = (i, frames) => group(j, i, frames[0] / 1000, frames[1] / 1000,
    { frames, hz: 1e6, flags: 4, inputs: [6, 6] });
  const counts = (metric, seconds = 0) => j.view(metric, seconds).stats.map(s => s.count);
  add(1, [938, 937]);
  const b = add(2, [938, 939]);
  assert.equal(j.view("dc").data(b, 0), undefined);
  assert.equal(j.view("delta").data(b, 2), null);
  add(3, [940, 939]);
  add(4, [940, 941]);
  assert.equal(add(5, [940, 941]), null);
  for (const metric of ["dc", "ac", "rms", "vpp", "hz"]) assert.deepEqual(counts(metric), [2, 3]);
  assert.deepEqual(counts("dc", 1), [1, 1]);
  assert.deepEqual(counts("delta"), [0]);
  assert.deepEqual(j.view("hz").stats.map(s => s.mean), [1e6, 2500]);
  assert.ok(Math.abs(j.view("dc").stats[0].mean - 1.189) < 1e-12);
  const paired = add(6, [942, 942]);
  assert.equal(paired.delta, .75);
  assert.deepEqual(counts("delta"), [1]);
  assert.deepEqual(counts("dc"), [3, 4]);
  const [header, ...rows] = encodeJournal(j).split("\r\n").slice(2, -1).map(s => s.split(";"));
  const column = name => rows.map(row => row[header.indexOf(name)]);
  assert.deepEqual(column("CH1_Hz"), ["1000000", "", "1000000", "", "1000000"]);
  assert.deepEqual(column("CH2_Hz"), ["2500", "2500", "", "2500", "2500"]);
  assert.deepEqual(column("DC_CH1_minus_CH2_V"), ["", "", "", "", "0.75"]);
});

test("only uninterrupted duplicate frames may be skipped on an independent channel", () => {
  const j = createJournal();
  const counts = metric => j.view(metric).stats.map(s => s.count);
  group(j, 10, 4, 7);
  group(j, 11, 4, 7, { frames: [10, 11], states: [4, 1] });
  assert.deepEqual(counts("dc"), [0, 2]);
  group(j, 12, 4, 7, { frames: [10, 12] });
  assert.deepEqual(counts("dc"), [0, 3]);
  group(j, 13, 4, 7, { frames: [13, 12], hz: -2 });
  assert.deepEqual(counts("dc"), [1, 3]);
  assert.deepEqual(counts("hz"), [0, 3]);
  group(j, 14, 4, 7, { frames: [13, 14], hz: -2 });
  assert.deepEqual(counts("hz"), [0, 4]);
  group(j, 15, 4, 7, { frames: [15, 14] });
  assert.deepEqual(counts("hz"), [1, 4]);
  assert.deepEqual(counts("dc"), [2, 4]);
  group(j, 16, 4, 7, { frames: [15, 16], inputs: [0, 2] });
  assert.deepEqual(counts("dc"), [0, 5]);
  group(j, 17, 4, 7, { frames: [17, 14] });
  assert.deepEqual(counts("dc"), [1, 0]);
});

test("a stale channel in a current report breaks its trace even when neither input advanced", () => {
  const j = createJournal();
  const counts = () => [...j.view("dc").stats, ...j.view("delta").stats].map(s => s.count);
  group(j, 10, 4, 7);
  // A stale *report* must be ignored, unlike an individual frame going
  // backwards within the current sequence of meter reports.
  assert.equal(group(j, 9, 3, 5), null);
  assert.deepEqual(counts(), [1, 1, 1]);
  assert.equal(group(j, 11, 3, 7, { frames: [9, 10] }), null);
  assert.deepEqual(counts(), [0, 1, 0]);
  assert.equal(j.entries.length, 1);
  const fresh = group(j, 12, 8, 11);
  assert.deepEqual(fresh.gaps, [true, false]);
  assert.deepEqual(counts(), [1, 2, 1]);
  group(j, 13, 9, 7, { frames: [13, 11] });
  assert.deepEqual(counts(), [2, 0, 0]);
  assert.deepEqual(group(j, 14, 10, 12).gaps, [false, true]);
  assert.deepEqual(counts(), [3, 1, 1]);
});

test("frequency loss, invalid readings and unmatched frames cannot bridge a gap", () => {
  const j = createJournal();
  const counts = metric => j.view(metric).stats.map(s => s.count);
  group(j, 1, 2, 5);
  group(j, 2, 3, 6, { hz: 0 });
  assert.deepEqual(counts("hz"), [0, 2]);
  assert.deepEqual(counts("dc"), [2, 2]);
  group(j, 3, 4, 7);
  assert.deepEqual(counts("hz"), [1, 3]);
  group(j, 4, 4, 7, { frames: [4, 3] });
  // CH2 is unchanged, so it remains at three samples. Only delta breaks.
  assert.deepEqual(counts("dc"), [4, 3]);
  assert.deepEqual(counts("delta"), [0]);
  group(j, 5, 4, 7);
  assert.deepEqual(counts("dc"), [5, 4]);
  assert.deepEqual(counts("delta"), [1]);
  group(j, 6, 4, 7, { states: [3, 1] });
  assert.deepEqual(counts("rms"), [0, 5]);
  group(j, 7, 4, 7, { inputs: [2, 0] });
  assert.deepEqual(counts("ac"), [1, 0]);
  group(j, 8, 4, 7, { states: [2, 4] });
  assert.deepEqual(counts("vpp"), [0, 0]);
  assert.deepEqual(counts("delta"), [0]);
});

test("pause preserves the frozen view, resume, reconnect and clear never republish stale statistics", () => {
  const j = createJournal(), empty = { count: 0, min: null, max: null, mean: null, sigma: null };
  group(j, 1, 2, 5);
  group(j, 2, 4, 7);
  j.pause(true);
  group(j, 3, 6, 9);
  assert.equal(j.view("dc", 30).stats[0].mean, 3);
  j.pause(false);
  group(j, 3, 6, 9);
  assert.deepEqual(j.view("dc").stats[0], empty);
  j.pause(true);
  assert.deepEqual(j.view("dc").stats[0], empty);
  j.pause(false);
  group(j, 4, 5, 6);
  assert.equal(j.view("delta").stats[0].count, 1);
  for (const flags of [1, 8]) {
    group(j, 4, 5, 6, { flags });
    assert.deepEqual(j.view("dc").stats[0], empty);
  }
  j.gap(true);
  group(j, 1, -3, 8);
  assert.equal(j.view("delta").stats[0].count, 1);
  j.clear();
  group(j, 1, -3, 8);
  assert.deepEqual(j.view("delta").stats, [empty]);
  assert.deepEqual(j.view("dc", 30).stats, [empty, empty]);
  group(j, 2, 99, 99);
  assert.equal(j.view("dc").stats[0].mean, 99);
});

function fakeLink(...answers) {
  const calls = [];
  return { calls, device: {
    async controlTransferIn(setup, length) {
      const { request, value } = setup;
      assert.deepEqual(setup, { requestType: "vendor", recipient: "interface", index: 0, request, value });
      calls.push([request, value, length]);
      assert.ok(answers.length);
      const next = answers.shift(), data = typeof next === "function" ? next() : next;
      return data ? { status: "ok", data } : { status: "stall" };
    }
  } };
}
const ack = op => new DataView(Uint8Array.of(op, 65, 75, 57).buffer);

test("read only on demand, require queued ACK and execution before accepting a control", async () => {
  const link = fakeLink(wire());
  assert.equal(link.calls.length, 0);
  assert.deepEqual(await readMeter(link), sample());
  assert.deepEqual(link.calls, [[0x5e, 0, 160]]);
  for (const op of [1, 2]) {
    const expected = wire({ command: op, mode: op === 2 ? 0 : 2 });
    const usb = fakeLink(ack(op), wire({ command: 128 | op }), expected);
    const pending = meterCommand(usb, op);
    await assert.rejects(meterCommand(usb, op), /завершена/);
    assert.deepEqual(await pending, parseMeter(expected));
    assert.deepEqual(usb.calls, [[0x5f, op, 4], [0x5e, 0, 160], [0x5e, 0, 160]]);
  }
  const delayed = fakeLink(ack(1), wire({ command: 1, mode: 1 }), wire({ command: 1, mode: 2 }));
  assert.equal((await meterCommand(delayed, 1)).mode, 2);
  assert.equal(parseMeter(wire({ command: 5, screen: 2 })).command, 5);
  await assert.rejects(readMeter(fakeLink(null)), /Plus T9/);
  await assert.rejects(readMeter(fakeLink(ack(1))), /Incomplete/);
  await assert.rejects(meterCommand(fakeLink(ack(2)), 1), /DMT9/);
  await assert.rejects(meterCommand(fakeLink(ack(2), wire({ command: 1 })), 2), /DMT9/);
  await assert.rejects(meterCommand(fakeLink(ack(1), wire({ command: 65 })), 1), /отклонил/);
  for (const op of [0, 1.5, 3, 4, 5, 6, "1"]) await assert.rejects(meterCommand(link, op), RangeError);
  assert.equal(link.calls.length, 1);
});

test("abort before setup, during ACK or during a final DMT9 transfer discards the reply", async () => {
  for (const when of [0, 1, 2, 3]) {
    const controller = new AbortController();
    const link = fakeLink(() => { if (when === 1) controller.abort(); return ack(1); },
      () => { if (when === 2) controller.abort(); else setTimeout(() => controller.abort(), 5);
        return wire({ command: when === 3 ? 129 : 1 }); });
    if (!when) controller.abort();
    await assert.rejects(meterCommand(link, 1, controller.signal), { name: "AbortError" });
    assert.equal(link.calls.length, Math.min(when, 2));
  }
});
