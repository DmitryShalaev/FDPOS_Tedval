// Repeatable DPO tests on the actual local Plus image inside DPOS350P-JS.
//   tools/check-plus-dpo.cjs [--matrix]   full matrix (default)
//   tools/check-plus-dpo.cjs --quick      four primary 5 ns/div cases
//   tools/check-plus-dpo.cjs --waiting    Normal trigger status only
// No host device access. Both channels are connected to the virtual GEN.
"use strict";
const fs = require("node:fs");
const path = require("node:path");
const assert = require("node:assert/strict");
const { model, inputs, withSimulator, frame, loadPlus } = require("./check-plus-ui.cjs");

const options = require.main === module ? process.argv.slice(2) : [];
assert.ok(options.length <= 1 && options.every(arg => ["--quick", "--matrix", "--waiting"].includes(arg)),
  "Use --quick, --waiting or --matrix");

// Offline register/ADC fixture for the shared R21 CPU adapter.
// Playwright serializes this whole function into the local emulator worker.
function installDpoBoard() {
  const p = panel, c = p.cpu;
  const r = (o, n = 4) => c.read(SYS + o, n);
  const rate = o => Number(c.m.getBigUint64(SYS - RAM + o, true)) / 1000;
  const measured = o => Array.from({ length: 12 }, (_, i) =>
    Number(c.m.getBigInt64(SYS - RAM + o + 8*i, true)));
  const raw = ch => new Uint16Array(c.m.buffer, r(0x7b4 + 4*ch) - RAM, r(0x7bc));
  const wave = ch => new Uint16Array(c.m.buffer, (ch ? 0x42b29f44 : 0x42ac7cf4) - RAM, 201000);
  const word = pc => c.u32[(pc - RAM) >>> 2];
  const sites = [0x4003a670, 0x4004153c, 0x400416f4, 0x400417a8];
  const opcodes = sites.map(address => word(address).toString(16));
  for (const [site, name] of [[sites[0], "dpo_arm"], [sites[2], "dpo_input"], [sites[3], "dpo_done"]]) {
    const branch = word(site);
    if ((branch >>> 24) !== 0xeb || site + 8 + ((branch << 8) >> 6) !== review.gate[name])
      throw Error("Unexpected guest branch " + name);
  }
  if (!review.symbols.reportDpo || !review.symbols.postedDpo)
    throw Error("No DPA9 symbols in the local build");
  if (!review.gate.pc_setup || !review.symbols.pwmReports)
    throw Error("No DPW9 support in the local build");
  const ordinaryInput = p.hooks.get(0x40041918);
  const ordinaryDraw = p.hooks.get(0x4003c970);
  const projection = new Map([0x4003c970,0x40069aec,0x40069af4,0x40069afc,0x40069b04]
    .filter(a=>p.hooks.has(a)).map(a=>[a,p.hooks.get(a)]));
  const acquisition = new Map([0x40041918,0x4004191c]
    .filter(a=>p.hooks.has(a)).map(a=>[a,p.hooks.get(a)]));
  function resumeBoard() {
    for (const [site,fn] of projection) p.hooks.set(site,fn);
    for (const [site,fn] of acquisition) p.hooks.set(site,fn);
  }
  function keepFrozenRecord() {
    // R21's accelerated renderer owns a separate array of JS samples.
    // It may still contain the last signal from *before* a native frame.
    // Keep the genuine projection and touch distances until the model
    // has actually acquired a fresh frame, even after leaving STOP.
    for (const site of projection.keys()) p.hooks.delete(site);
    for (const [site,fn] of acquisition) p.hooks.set(site,cpu=>{
      const result=fn(cpu);
      if (r(0x38,1)) resumeBoard();
      return result;
    });
  }
  const fpgaRead = p.hooks.get(0x400491b8);
  if (!ordinaryInput || !ordinaryDraw || !fpgaRead || p.hooks.has(0x400419cc))
    throw Error("Unexpected R21 board profile");
  let state, record, pending, byteIndex, initialWaitFrame;
  function collect() {
    if (!pending) return;
    pending.instant = measured(0x8e8 + state.channel*96);
    pending.display = measured(0x9a8 + state.channel*96);
    pending = null;
  }

  const arm = c.armStep.bind(c);
  c.armStep = function() {
    // Observe real control flow, including future patched instructions.
    // No instruction at the three candidate injection sites is replaced.
    if (state) switch (this.pc) {
      case 0x4003a670: {
        state.arm.request = r(0x550,2);
        state.arm.initialTimeout = this.r[0];
        state.arm.bankRate = rate(0x528);
        state.arm.bankLength = r(0x2bc);
        break;
      }
      case 0x4003f948: state.arm.timeout = this.r[0]; break;
      case 0x40041524: {
        const k = state.records.length;
        if (k >= 128) throw Error("Unbounded retries");
        const miss = state.input.drop.includes(k);
        const flag = ["all", "late"].includes(state.input.flags) ? 1 : state.input.flags === "none" ? 0 : +!miss;
        record = { k, miss, flag, read: 0, measured: 0, copies: [],
          timeout: state.arm.timeout, softwareTimeout: r(0x30) };
        state.records.push(record);
        byteIndex = 0;
        break;
      }
      case 0x4004153c: ++state.arm.status; break;
      case 0x400416f4: {
        ++state.arm.decide;
        const data = raw(state.channel);
        record.window = [data.length, data[0], data[data.length>>>1], data.at(-1)];
        record.align = [r(0x29c,2)<<16>>16, r(0x29e,2)<<16>>16];
        record.trigger = r(0x279,1);
        break;
      }
      case 0x40034058:
        collect();
        if (state.arm.finish) pending = state.records[state.arm.replay++];
        else {
          ++record.measured;
          pending = record;
        }
        break;
      // The non-triggered fallback replays measurements after all transfers.
      case 0x40041710:
      case 0x40041324: collect(); break;
      case 0x40041094: if (record) record.copies.push([this.r[0], this.r[1]]); break;
      case 0x400417a8: ++state.arm.finish; break;
      case 0x40041118: ++state.arm.smooth; break;
      case 0x4003c970: ++state.arm.draw; break;
      case 0x4005e12c: ++state.arm.raster; break;
    }
    return arm();
  };

  // Use the firmware's actual register selection and read instructions.
  function readRegister(cpu) {
    if (p.reg === 0x0a && state.wait && record?.k === 0) {
      // The factory checks the foreground service after 2500 status reads.
      // Keep time virtual so neither CPU speed nor host scheduling can hide
      // a missed 300 ms threshold. The foreground code still runs in ARM.
      const t = state.wait, poll = ++t.poll;
      if (poll === 1) {
        t.start = c.read(0x42e68cd8);
        initialWaitFrame = p.frame.slice();
        review.lcd.push({ ms:0, pixels:initialWaitFrame });
      } else if (poll > 2500) {
        const ms = poll-2501+299;
        const before = review.lcd[0].pixels;
        let changed = 0, outside = 0;
        for (let i = 0; i < p.frame.length; ++i) if (p.frame[i] !== before[i]) {
          ++changed;
          const x = i%W, y = Math.floor(i/W);
          if (x < 445 || x >= 530 || y < 556 || y >= 575) ++outside;
        }
        t.changes.push({ ms,changed,outside });
        review.lcd.push({ ms, pixels:p.frame.slice() });
      }
      if (poll >= 2500) c.write(0x42e68cd8, (t.start + poll-2500+299) >>> 0);
      cpu.r[0] = +(poll >= 2503);
      return;
    }
    if (p.reg === 0x0a) cpu.r[0] = 1;                   // block complete
    else if (p.reg === 0x18 && record) {
      cpu.r[0] = record.flag;                           // hardware trigger
      ++record.read;
    } else if (p.reg === 0x14) cpu.r[0] = byteIndex++ & 1 ? 0 : 8; // address 2048
    else fpgaRead(cpu);
  }
  function transfer(cpu) {
    // Enter after 0x40040030 has selected the input window. The physical
    // function here unpacks parallel FPGA lanes. Supply its calibrated Q6
    // result at the actual ADC rate, before any firmware processing.
    const n = r(0x7bc), center = n>>>1, k = record.k;
    if (!n || n > 51000 || n !== r(0x2b4)) throw Error("Invalid input window");
    if (state.input.virtual) {
      state.input.virtual(k, raw, rate(0x538), n);
      cpu.resumeAt = 0x40041688;
      return;
    }
    const adc = rate(0x538), polarity = r(0x27b,1) ? -1 : 1;
    const jitter = .16*Math.sin(k*7.9);
    const plateau = (state.input.high || (k & 1)) ? 1 : -1;
    record.rawLength = n;
    record.hardwareTrigger = r(0x279,1);
    for (let ch = 0; ch < 2; ++ch) if (r(ch ? 0x102 : 0x3e,1)) {
      const data = raw(ch), signal = p.inputs.src(ch);
      const zero = r(ch ? 0x120 : 0x60), gain = 63e6/r(ch ? 0x110 : 0x50);
      if (signal.hz !== 1000 || signal.vpp !== 1 || signal.wave !== 1 || signal.duty !== 50)
        throw Error("Virtual generator changed");
      for (let i = 0; i < n; ++i) {
        if (state.input.pulse) {
          // A separate physical-rate test source for DSE1. One pulse
          // is narrowed only on CH1 in a selected bank, beyond the
          // zoomed display but inside the original sampled record.
          const x = i - center - 3*ch;
          const width = !ch && k === state.input.pulse.bank && x >= 120 && x < 240
            ? state.input.pulse.width : 32;
          data[i] = ((x % 120 + 120) % 120 < width ? 24000 : 8000) + k + ch*120;
          continue;
        }
        const t = (i-center)*1e9/adc;
        // A 14.4 ns 10–90% edge with ±160 ps jitter. Across these windows
        // a missed 1 kHz edge leaves a single plateau with <= 8 mV ripple.
        const late = record.miss && state.input.flags === "late";
        const edge = Math.tanh((t+jitter-(late ? 19 : 0)) * Math.log(9)/14.4);
        const y = record.miss && !late ? plateau : polarity*edge;
        const ripple = .006*Math.sin(1.7*t+k) + .01*Math.sin(.84*t+.65*k);
        const pixel = zero + gain*(signal.offset + signal.vpp*.5*(y+ripple));
        if (!(pixel >= 0 && pixel <= 503)) throw Error("Clipped synthetic input");
        data[i] = Math.round(64*pixel);
      }
    }
    cpu.resumeAt = 0x40041688;
  }
  function start(input) {
    if (state || p.menu().at(-1) !== 5) throw Error("Invalid panel state");
    if (r(0x3c,1) || r(0x28,1) || !input.wait && !input.virtual && !r(0x653,1))
      throw Error("Expected active acquisition: " + [r(0x3c,1),r(0x28,1),r(0x653,1),r(0x27a,1)]);
    record = pending = null;
    state = { input, channel: r(0x27c,1), records: [],
      arm: { status: 0, decide: 0, finish: 0, smooth: 0, draw: 0, raster: 0, replay: 0 },
      pre: { request: r(0x550,2), on: [r(0x3e,1), r(0x102,1)], timebasePs: r(0x590),
        physical: rate(0x538), effective: rate(0x530), scale: [r(0x50),r(0x110)],
        gain: [r(0xe0), r(0x1a0)], triggerMode: r(0x27a,1), falling: r(0x27b,1),
        enabled: [r(0x274,1),r(0x275,1)], root: c.read(MENU,1) } };
    if (input.wait) state.wait = { poll:0, changes:[] };
    p.hooks.delete(0x40041918);
    for (const site of projection.keys()) p.hooks.delete(site);
    p.hooks.set(0x400491b8, readRegister);
    p.hooks.set(0x40041578, transfer);
  }
  function finish() {
    p.hooks.delete(0x40041578);
    p.hooks.set(0x400491b8, fpgaRead);
    if (r(0x3c,1)) keepFrozenRecord();
    else resumeBoard();
    collect();
    const report = state;
    if (state.wait) {
      const normal = initialWaitFrame;
      let restored = true;
      for (let y = 556; y < 575; ++y) for (let x = 445; x < 530; ++x)
        if (normal[y*W+x] !== p.frame[y*W+x]) restored = false;
      state.wait.restored = restored;
      initialWaitFrame = null;
    }
    state = null;
    const shown = r(0x5f4,2), data = wave(report.channel), descriptors = [];
    if (shown > 50) throw Error("Invalid DPO count");
    for (let i = 0; i < shown; ++i) {
      const first = r(0x2c4+4*i), trigger = r(0x38c+4*i), size = r(0x454+4*i);
      if (!size || first+size > data.length || trigger < first || trigger >= first+size)
        throw Error("Invalid DPO descriptor " + i);
      let lo = 65535, hi = 0;
      for (let j = first; j < first+size; ++j) {
        lo = Math.min(lo,data[j]);
        hi = Math.max(hi,data[j]);
      }
      descriptors.push({ first, trigger, size, lo, hi, span: (hi-lo)/64 });
    }
    // Inspect the REAL RGB565 display. A grid line cannot pass the palette
    // membership test. The opposite-side bands contain no expected edge.
    // Both rare (blue) and dense (yellow/red) hits are genuine signal.
    // Exclude the grey grid/background even if palette[0] is blank.
    const palette = new Set([...new Uint16Array(c.m.buffer,0x42e47b8c-RAM,193)]
      .filter(v => {
        const r=v>>>11, g=(v>>>5)&63, b=v&31;
        return (r===31 || g===63 || b===31) && (!r || !g || !b);
      }));
    function count(x0,y0) {
      let columns = 0;
      for (let x = x0; x < x0+300; ++x) {
        for (let y = y0; y <= y0+80; ++y) {
          const ink = p.frame[y*W+x];
          if (palette.has(ink)) {
            ++columns;
            break;
          }
        }
      }
      return columns;
    }
    const band = y => [count(60,y),count(590,y)];
    const upper = band(102), lower = band(417), fall = +report.pre.falling;
    report.lcd = { ghosts: [upper[fall],lower[1-fall]],
      signal: [upper[1-fall],lower[fall]] };
    report.post = { shown, settings: r(0x550,2), completed: r(0x38,1), descriptors,
      display: measured(0x9a8 + report.channel*96) };
    const sy = review.symbols;
    const slot = c.read(sy.postedDpo);
    if (slot > 1) throw Error("Invalid DPA9 slot");
    const base = sy.reportDpo + 32*slot;
    report.dpo = Object.fromEntries(["sequence", "tick", "requested", "captured", "triggered", "displayed", "windowUs"]
      .map((key,i) => [key,c.read(base+4*i+4)]));
    return report;
  }
  function probeDefaultBoard() {
    // R21 shortcuts both acquisition and rendering. Leave the two
    // callbacks in place for this diagnostic. Never read or use a USB port.
    const sy = review.symbols, saved = r(0x279,1), cases = [];
    for (const sentinel of [0,1]) {
      c.write(SYS+0x279,sentinel,1);
      const readState = () => ({flag:r(0x279,1),done:r(0x38,1),shown:r(0x5f4,2),
        requested:sy.requestedDpo ? c.read(sy.requestedDpo) : null,
        sequence:sy.sequenceDpo ? c.read(sy.sequenceDpo) : null});
      let nativeRead=0,jsInput=0,jsDraw=0;
      p.hooks.set(0x40041918,c=>{++jsInput;ordinaryInput(c);});
      p.hooks.set(0x4003c970,c=>{++jsDraw;ordinaryDraw(c);});
      p.hooks.set(0x400491b8,c=>{if(p.reg===24)++nativeRead;fpgaRead(c);});
      const before = readState();
      p.paint();
      const after = readState();
      cases.push({before,after,nativeRead,jsInput,jsDraw});
      p.hooks.set(0x40041918,ordinaryInput);
      p.hooks.set(0x4003c970,ordinaryDraw);
      p.hooks.set(0x400491b8,fpgaRead);
    }
    c.write(SYS+0x279,saved,1);
    return cases;
  }
  function readPwm() {
    // Send a virtual SETUP through the installed ARM gate. Trap only the
    // last EP0 send. The separate Unicorn suite exercises all IN tokens.
    const setup = 0x43f00100, send = 0x40013128, previous = p.hooks.get(send);
    const saved = [c.read(setup),c.read(setup+4)];
    let data;
    c.write(setup,0x000160c1);
    c.write(setup+4,248<<16);
    p.hooks.set(send,cpu=>{
      const base = cpu.r[0], flags = c.read(base+12), frame = c.read(base+8);
      if (cpu.r[1] !== 248 || cpu.r[2] !== 248 || c.read(base) !== 0x39575044)
        throw Error("Bad DPW9 reply");
      const enabled = r(0x3e,1) | r(0x102,1)<<1;
      if (frame !== c.read(0x430606d0) || (flags & 255) !== (32 | enabled | enabled<<2))
        throw Error("Incorrect DPW9 frame or channel mask");
      const groups = [0,1].map(k=>{
        const row = base+24+112*k, valid = !!(flags & (4<<k));
        // Check all twelve signed 64-bit quantities without JS rounding.
        // Unavailable inputs must not expose the previous capture.
        for (let j = 0; j < 96; j += 4) {
          const value = valid ? r(0x9a8+96*k+j) : 0;
          if (c.read(row+16+j) !== value) throw Error("DPW9 disagrees with DISPLAY CH"+(k+1));
        }
        return valid ? c.read(row) : null;
      });
      data = {frame,flags,groups};
    });
    try { c.run(review.gate.pc_setup,[setup,8]); }
    finally {
      if (previous) p.hooks.set(send,previous);
      else p.hooks.delete(send);
      c.write(setup,saved[0]);
      c.write(setup+4,saved[1]);
    }
    if (!data) throw Error("No DPW9 packet");
    return data;
  }
  globalThis.dpo = { start, finish, probeDefaultBoard, readPwm };
  return opcodes;
}

function configure() {
  const c = panel.cpu;
  c.write(0x42e68d1f,5,1); // FDSS mode on the virtual board
  c.write(0x400141dc,1,1); // configured EP0
  c.write(review.gate.gen_enabled, 1);
  c.write(genBase, 1000);
  c.write(genBase-2, 1, 1);
  c.write(genBase+4, 1000);
  c.write(genBase+8, 0);
  c.write(genBase+12, 500);
  c.write(genBase+100, 1, 1);
  panel.inputs.routes = ["gen", "gen"];
  c.run(0x4004d18c);
  c.run(0x4003cdc0);
}

async function taps(worker, words) {
  await worker.evaluate(list => {
    for (const pair of list) {
      const [x,y] = pair.split(",").map(Number);
      panel.event(x,y,1);
      panel.event(x,y,2);
    }
  }, words.split(/\s+/));
}

function validate(s, last) {
  const { input, pre, arm, records, lcd, post, dpo } = s;
  assert.equal(pre.root, 5);
  assert.deepEqual(pre.enabled, [1,1]);
  assert.deepEqual(pre.scale, [200000,200000]);
  assert.deepEqual(pre.gain, [32,32]);
  assert.equal(pre.triggerMode, 0);
  assert.equal(pre.timebasePs, input.ns*1000);
  assert.equal(pre.effective*pre.timebasePs/1e12, 95, "Q6 points per division");
  assert.equal(pre.physical, pre.on[1] ? 475e6 : 950e6);
  assert.deepEqual(pre.on, [1,Number(input.name === "both")]);
  assert.equal(arm.request, 24);
  assert.equal(records.length, arm.request);
  assert.equal(arm.status, records.length);
  assert.equal(arm.decide, records.length);
  assert.equal(arm.finish, 1);
  assert.equal(arm.smooth, 1+pre.on[1]);
  assert.equal(arm.draw, 1);
  assert.equal(arm.raster, 1+pre.on[1]);
  for (const v of records) {
    assert.equal(v.read, 1, "Trigger status register access");
    assert.equal(v.trigger, v.flag);
    assert.equal(v.hardwareTrigger, v.flag);
    assert.equal(v.window[0], 952, "Q6 record length");
  }
  // The factory interpolator pulls a 19 ns delay back onto the marker
  // on the 5 ns/div range. It must survive the subsequent alignment test.
  const realigned = v => v.miss && input.flags === "late";
  const aligned = v => v.flag && (!v.miss || realigned(v));
  const triggered = records.filter(aligned);
  const accepted = triggered.length ? triggered : records;
  const flat = accepted.filter(v => v.miss && !realigned(v)).length;
  assert.equal(post.shown, accepted.length);
  assert.equal(post.settings, accepted.length);
  assert.equal(post.completed, 1);
  assert.equal(post.descriptors.filter(v => v.span < 30).length, flat, "Flat stored traces");
  for (const [i,v] of accepted.entries()) {
    assert.deepEqual(v.copies, [[0,i],[1,i]], "Unpaired or misplaced CH1/CH2 copy");
    assert.equal(post.descriptors[i].first, i*952, "Non-contiguous capture");
    assert.equal(post.descriptors[i].size, 952);
    assert.equal(post.descriptors[i].span < 30, v.miss && !realigned(v));
    if (realigned(v)) assert.ok(Math.abs(v.align[0]) >= 15, "Stock phase search was bypassed");
    if (!v.miss || realigned(v)) {
      assert.equal(v.instant[6], 0, "One edge misclassified as a period");
      assert.ok(Math.abs(v.instant[5]-1e6) < 30000, "Edge amplitude outside synthesis margin");
    } else if (v.flag) assert.equal(v.instant[6], 0, "Recentered trigger on ripple");
  }
  for (const v of records) assert.equal(v.measured, +aligned(v), "Wrong immediate measurement");
  assert.equal(arm.replay, triggered.length ? 0 : records.length, "Free-run replay");
  assert.equal(dpo.captured, records.length);
  assert.equal(dpo.triggered, triggered.length);
  assert.equal(dpo.displayed, accepted.length);
  assert.equal(dpo.requested, arm.request);
  assert.ok(dpo.sequence > 0 && (!last || dpo.sequence === last.sequence+1));
  const search = !records.slice(0, -1).some(aligned);
  // The R21 board uses a different bank length with one active ADC.
  // Compute the duration from the original ARM configuration and compare
  // both copies of the deadline on every bank, including timeout paths.
  const base = last?.triggered === 0 ? arm.initialTimeout : Math.max(arm.initialTimeout, Math.floor(arm.bankRate / 800));
  const tail = search && last?.triggered !== 0
    ? Math.max(base, Math.floor(arm.bankRate / 40) + arm.bankLength) : base;
  for (const v of records) {
    assert.equal(v.softwareTimeout, v.timeout, "Firmware/FPGA timeout mismatch");
    assert.equal(v.timeout, v.k === records.length-1 ? tail : base, "Unexpected DPO deadline");
  }
  assert.equal(arm.timeout, base, "Previous DPO deadline not restored");
  assert.equal(dpo.windowUs, Math.round(tail * 1e6 / arm.bankRate));
  if (!flat) {
    assert.equal(post.display[6], 0, "Stale frequency after synchronization");
    assert.ok(Math.abs(post.display[5]-1e6) < 30000, "Contaminated average after synchronization");
  }
  if (input.high) {
    assert.ok(lcd.signal[0] >= 285 && lcd.signal[1] === 0, "Free-running DC rail");
    assert.ok(Math.abs(post.display[2]-500000) < 10000, "Previous edge included in DC");
  } else {
    if (flat) assert.ok(lcd.ghosts.every(v => v >= 285), "Missing positive control on LCD");
    else assert.deepEqual(lcd.ghosts, [0,0], "Unexpected opposite-side bands on LCD");
    assert.ok(lcd.signal.every(v => v >= 220), "Main signal missing");
  }
}

async function main() {
  const profile = { ...inputs(), motion:false };
  const dir = path.join(__dirname, "../build/t10/ghost-js/reports", profile.digest.slice(0,8));
  fs.mkdirSync(dir, { recursive:true });
  await withSimulator(false, async page => {
    await page.goto(model);
    const { worker, boot } = await loadPlus(page, profile);
    const opcodes = await worker.evaluate(installDpoBoard);
    await worker.evaluate(configure);
    // RF on this build draws a yellow CH1 label in the sampled band.
    // Disable its four rows by their ordinary UI controls for this test.
    await taps(worker, "254,22 612,80 697,80 612,310 697,310 830,281");
    assert.equal((await worker.evaluate(frame,{})).edges & 15,0);
    // Both probes 10x, DC 200 mV/div. CH1 350 MHz, CH2 disabled.
    await taps(worker, "60,575 220,204 90,508 889,198 204,573 354,204 889,198 987,333 " +
      "987,258 987,258 987,258 987,333 204,573 535,84 889,198 327,568 752,507 889,198 " +
      "987,258 987,258 987,258 155,18 503,200 888,89");
    const info = { sha256:profile.digest, signature:profile.signature, boot, opcodes };
    const stock = await worker.evaluate(() => dpo.probeDefaultBoard());
    fs.writeFileSync(path.join(dir,"default-js.json"), JSON.stringify({ ...info, stock },null,2));
    for (const test of stock) {
      assert.equal(test.jsInput, 1);
      assert.equal(test.jsDraw, 1);
      assert.equal(test.nativeRead, 0);
      assert.equal(test.before.sequence, test.after.sequence);
      assert.equal(test.before.flag, test.after.flag);
    }
    let previous, cases = 0;
    async function run(name, drop = [], flags = "match", ns = 5, high = false) {
      const wait = name === "normal";
      await worker.evaluate(input => dpo.start(input), { name,drop,flags,ns,high,wait });
      const screen = await worker.evaluate(frame, { capture:true });
      const s = await worker.evaluate(() => dpo.finish());
      s.pwm = await worker.evaluate(() => dpo.readPwm());
      const file = path.join(dir,name);
      fs.writeFileSync(file+".png", Buffer.from(screen.png,"base64"));
      for (const { ms,png } of screen.flushes || [])
        fs.writeFileSync(file+"-"+ms+"ms.png", Buffer.from(png,"base64"));
      fs.writeFileSync(file+".json", JSON.stringify({ ...info,...s },null,2)+"\n");
      if (wait) {
        assert.equal(s.pre.triggerMode, 2);
        assert.equal(s.wait.poll, 2503);
        assert.equal(s.arm.status, 1);
        assert.equal(s.arm.decide, 1);
        assert.equal(s.post.completed, 1);
        assert.equal(s.dpo.sequence, 0, "Stale Auto measurements in Normal");
        assert.equal(s.arm.initialTimeout, s.arm.timeout, "Unexpected Auto timing in Normal");
        const [early, boundary, late] = s.wait.changes;
        assert.equal(early.changed, 0, "Early indication");
        assert.ok(boundary.changed > 30 && late.changed === boundary.changed, "Missing indication");
        assert.equal(boundary.outside + late.outside, 0, "Waiting overwrote another area");
        assert.equal(s.wait.restored, true, "Waiting was not erased after the edge");
        console.log("PASS Normal trigger, changed LCD pixels at 299, 300 and 301 ms",
          s.wait.changes.map(v => v.changed), "Run restored");
      } else {
        console.log(name, "DPO", s.dpo.displayed + "/" + s.dpo.captured,
          "triggered", s.dpo.triggered, "window us", s.dpo.windowUs, "opposite columns", s.lcd.ghosts);
        validate(s,previous);
      }
      previous = s.dpo;
      ++cases;
    }
    async function waiting() {
      await taps(worker, "612,571 842,147 67,236");
      // The menu redraw comes from the regular JS model. Acquire one
      // native frame before withholding the subsequent Normal trigger.
      await worker.evaluate(() => {
        dpo.start({ drop:[], flags:"match" });
        panel.paint();
        dpo.finish();
      });
      await run("normal");
    }
    if (options.includes("--waiting")) return waiting();
    await run("locked");
    await run("two-timeouts", [22,23]);
    await run("leading-and-middle", [0,1,10,15]);
    await run("restored");
    if (!options.includes("--quick")) {
      const every = Array.from({length:24}, (_,i) => i);
      await run("only-last", every.slice(0,-1));
      await run("free-run", every);
      await run("free-run-again", every);
      await run("flat-high", every, "match", 5, true);
      await run("sync-after-free", [0,1]);
      // A late FPGA latch may mark a plateau or an edge hundreds of
      // columns to the right as triggered. Keep each centred pair intact.
      await run("hardware-marked-flat", [22,23], "all");
      await run("late-register", [0,1,7,23], "late");
      await run("only-last-aligned", every.slice(0,-1), "all");
      // Without a single usable trigger, keep all raw data as a control.
      await run("missing-register", [22,23], "none");
      await run("return-from-missing");
      await worker.evaluate(() => panel.cpu.write(SYS+0x27b,1,1));
      await run("falling", [0,1,22,23]);
      await worker.evaluate(() => panel.cpu.write(SYS+0x27b,0,1));
      for (const [x,ns] of [[582,10],[500,20],[410,50],[324,100]]) {
        await taps(worker, "327,568 "+x+",507 889,198");
        await run("mixed-"+ns+"ns", [0,1,12,17], "match", ns);
      }
      await taps(worker, "327,568 752,507 889,198 204,573 535,84 889,198");
      await run("both", [0,1,18,21]);
      await waiting();
    }
    console.log("PASS", cases, "native DPO cases, paired Q6, DPW9 and RGB565 LCD", dir);
  });
}
module.exports = { installDpoBoard, configure, taps };
if (require.main === module) main().catch(error => { console.error(error); process.exitCode = 1; });
