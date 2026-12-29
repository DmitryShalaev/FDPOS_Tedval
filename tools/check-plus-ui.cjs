// Isolated T10 UI review with the local R21 model and project's node.exe.
//   tools/check-plus-ui.cjs                  panel transitions and screenshots
//   tools/check-plus-ui.cjs --motion         only the transition regression
//   tools/check-plus-ui.cjs --screens        only the menus and touch tests
//   tools/check-plus-ui.cjs --viewer         temporary local R21 window
//   tools/check-plus-ui.cjs --viewer-test    headless checks of that window
//   tools/check-plus-ui.cjs 153,19 505,501:bode 938,15:bode-start
//   tools/check-plus-ui.cjs 155,18 504,555 592,15 809,61@448,61:fft-moved
// Named steps save the LCD to build/t10/ui-review. Append --motion to a
// custom sequence for every partial display update, or --stdio to explore.
// The only inputs are the local R21 model and locally built ISO / symbol files.
"use strict";
const assert = require("node:assert/strict");
const { installPlusCpu } = require("./plus-cpu.cjs");
const { execFileSync } = require("node:child_process");
const { createHash } = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const { crc32 } = require("node:zlib");
const root = path.resolve(__dirname, "..");
const runtime = path.join(root, "local/tools/simulator");
const { chromium } = require(path.join(runtime, "playwright-core"));
const out = path.join(root, "build/t10/ui-review");
const iso = path.join(root, "build/plus/DPOS350P_Plus_T10.iso");
const model = pathToFileURL(path.join(root, "local/simulator/FDPOS_Tedval.html")).href;
const args = require.main === module ? process.argv.slice(2) : [];
const viewer = args.includes("--viewer") || args.includes("--viewer-test");
const scripted = !viewer && !args.includes("--stdio") && !args.some(arg => !arg.startsWith("--"));
for (const option of args.filter(arg => arg.startsWith("--")))
  assert.ok(["--motion", "--stdio", "--screens", "--viewer", "--viewer-test"].includes(option), "Unknown option " + option);
if (viewer || args.includes("--screens")) assert.equal(args.length, 1, "Use a single viewer or screen mode");
const transitions = [
  // root, open, close, caption, native bounds, optional side panel bounds
  [6, "46,26", "874,332", "system", [1,49,385,500], [390,49,342,262]],
  [10, "155,18", "874,332", "functions", [106,49,450,551]],
  [11, "254,22", "807,310", "measure", [212,49,545,465], [8,49,200,465]],
  [12, "369,22", "850,345", "files", [318,49,380,182]],
  [13, "60,575", "906,310", "ch1", [1,49,450,502]],
  [14, "209,571", "906,310", "ch2", [134,49,450,502]],
  [15, "327,568", "906,310", "hor", [268,73,545,478]],
  [16, "452,568", "901,331", "acq", [402,219,455,332], [56,219,342,332]],
  [17, "612,571", "67,236", "trigger", [500,49,450,502], [164,49,332,502]],
  [18, "747,579", "67,240", "generator", [305,106,645,443], [32,358,269,126]]
];

function inputs() {
  const bytes = fs.readFileSync(iso);
  const sha256 = createHash("sha256").update(bytes).digest("hex");
  const signature = crc32(bytes).toString(16).padStart(8, "0").toUpperCase();
  const tag = bytes.toString("ascii", 0x51020 + 0x80aa0, 0x51020 + 0x80ab5);
  assert.equal(tag, "FDPOS_0.2.7_Plus_T10d");
  const localPython = path.join(root, "local/tools/python-3.13.5/python.exe");
  const python = process.env.PYTHON || (fs.existsSync(localPython) ? localPython : "python");
  const symbols = JSON.parse(execFileSync(python, ["-B", "-c",
    "import json, os, sys; sys.path.insert(0, os.getcwd()); " +
    "from plus.extend import image_symbols; from plus.pack import PLUS_SHA, sha; from plus.paths import OUT; " +
    "image=OUT.read_bytes(); print(json.dumps(dict(**image_symbols(image),digest=PLUS_SHA,guest=sha(image))))"],
  { cwd: __dirname, encoding: "utf8", windowsHide: true }));
  assert.equal(sha256, symbols.digest, "Unexpected Plus build");
  assert.equal(sha256, symbols.guest, "Plus ISO changed during symbol lookup");
  const payload = crc32(bytes.subarray(0x23000, 0x23000 + 0x43068c30 - symbols.panel.api));
  const map = fs.readFileSync(path.join(root, "build/math/math.map"), "utf8");
  const math = {};
  for (const name of ["math_capture_calibration", "math_enabled", "math_trace_hidden_mask"]) {
    const entry = map.match(new RegExp("^\\s*(0x[0-9a-f]+)\\s+" + name + "\\s*$", "mi"));
    assert.ok(entry, name);
    math[name] = Number(entry[1]);
  }
  return { ...symbols, math, signature, tag, payload, viewer, motion: args.includes("--motion") || scripted && !args.includes("--screens") };
}

// R21 starts at the real post-initialization BL. Observe the state as that
// instruction returns, before any code changes writable data in the payload.
function watchBoot({ gate, panel: symbols, moduleBytes }) {
  active = false;
  clearTimeout(timer);
  const run = DisplayCPU.prototype.run;
  DisplayCPU.prototype.run = function (entry, ...args) {
    // R21 supplies GPIO data latches but has no MS5351 slave. Model the
    // four acknowledged writes, retaining the actual ARM divider math.
    // plus.clock_test independently checks the controller at pin level.
    if (!this.ms5351) {
      this.ms5351 = new Uint8Array(256);
      this.hooks.set(0x4005f014, cpu => {
        const [reg,source,n]=cpu.r;
        if (!(n===8 && [26,34,42,50].includes(reg) || n===1 && [16,17,177].includes(reg)))
          throw Error("Unexpected MS5351 block");
        for (let i=0;i<n;++i) cpu.ms5351[reg+i]=cpu.read(source+i,1);
        cpu.r[0]=0;
      });
    }
    if (entry === 0x4003476c && moduleBytes) {
      // R21 mounts its virtual disk *after* boot. Intercept just the named
      // read on its existing file shim. Real sector tests run in module_test.
      const op = this.hooks.get(0x40059b8c), rd = this.hooks.get(0x40059f7c);
      let file;
      this.hooks.set(0x40059b8c, cpu => {
        if (![..."/SCOPE.MOD\0"].every((ch,i) => cpu.read(cpu.r[1]+i,1) === ch.charCodeAt(0)))
          return op(cpu);
        if (cpu.r[2] !== 1) throw Error("Boot tried to write SCOPE.MOD");
        file = cpu.r[0];
        cpu.r[0] = 0;
      });
      this.hooks.set(0x40059f7c, cpu => {
        if (file !== cpu.r[0]) return rd(cpu);
        const length = Math.min(cpu.r[2], moduleBytes.length);
        cpu.u8.set(moduleBytes.slice(0,length), cpu.offset(cpu.r[1],length));
        cpu.write(cpu.r[3],length);
        cpu.r[0] = 0;
        file = undefined;
      });
    }
    const result = run.call(this, entry, ...args);
    if (entry === 0x4003476c) {
      // The unmodified virtual FPGA has ready bits, but no parameter
      // echo. Supply it only for analog, trigger and DAC settings.
      // The stock identification and check registers remain untouched.
      let selector, index;
      const read=this.hooks.get(0x400491b8), write=this.hooks.get(0x40049214);
      const select=this.hooks.get(0x4004927c);
      this.hooks.set(0x4004927c, cpu => { selector=cpu.r[0]&255; select(cpu); });
      this.hooks.set(0x40049214, cpu => {
        if (selector===0x6a) index=cpu.r[0]&255;
        write(cpu);
      });
      this.hooks.set(0x400491b8, cpu => {
        if ((selector===0x67 || selector===0x68) &&
            (index>=8 && index<=35 || index>=0xb5 && index<=0xc3))
          cpu.r[0]=selector===0x68?index:1;
        else read(cpu);
      });
      // Changing the dispatcher invalidates R21's 64-byte check for its
      // accelerated ADC. Until attach() binds the virtual input paths,
      // leave the very first paint without a frame. Keep the installed
      // clock guard and STOP logic in the dispatcher itself.
      for (const leaf of [0x40041918,0x4004191c])
        this.hooks.set(leaf, cpu=>cpu.write(0x40544e68+0x38,0,1));
      globalThis.bootEvidence = {
        ready: this.read(gate.ready), expected: this.read(gate.required_crc),
        loaded: crc32(this.u8.subarray(symbols.api - 0x40000000, 0x3068c30)),
        tag: String.fromCharCode(...this.u8.subarray(0x80aa0, 0x80ab5))
      };
      DisplayCPU.prototype.run = run;
    }
    return result;
  };
}

async function attach({ gate, math, panel: symbols, motion, viewer }) {
  active = false;
  clearTimeout(timer);
  const p = panel, c = p.cpu;
  const run = c.run.bind(c);
  // R21 normally calls the three stock leaves directly. Decode the actual
  // BLs in the running image instead so the Plus touch/repaint/present gates
  // execute first. Calls from inside guest code are always unmodified.
  const dispatch = new Map(), visits = {};
  for (const [site, leaf, name] of [[0x4003477c, 0x40052098, "poll"],
    [0x4003cf5c, 0x4003ca88, "repaint"], [0x4003cf78, 0x4003442c, "present"]]) {
    const op = c.read(site), dest = site + 8 + ((op << 8) >> 6);
    if ((op >>> 24) !== 0xeb || dest !== gate[name]) throw Error("Different " + name + " hook");
    dispatch.set(leaf, { name, dest });
    visits[name] = 0;
  }
  c.run = (entry, args, max) => {
    const hook = dispatch.get(entry);
    if (hook) ++visits[hook.name];
    return run(hook?.dest ?? entry, args, hook ? 250000000 : max);
  };
  // Match build-simulator.py's board profile for the base project. T10
  // naturally has a different CRC, so R21 leaves the ADC profile disabled.
  if (!p.projectCapture) {
    p.mathCaptureCalibration = math.math_capture_calibration;
    c.projectMathEnabled = math.math_enabled;
    p.hiddenTraceMask = math.math_trace_hidden_mask;
    p.centerFirmware = p.projectCapture = true;
    c.run(0x4004a2d0);
    p.inputs.bindTracePicking();
    p.hooks.delete(0x400419cc);
    const acquire = () => {
      const waiting = c.read(TOUCH + 13, 1) && (c.read(0x42e61ff8, 1) || c.read(SYS + 0x28, 1));
      c.write(SYS + 0x38, !waiting && p.inputs.sample(true) ? 1 : 0, 1);
    };
    p.hooks.set(0x40041918, acquire);
    p.hooks.set(0x4004191c, acquire);
    // R21 normally wraps its accelerated copy_u16 for the virtual SD card.
    // T10 replaced that leaf, so retain the real guest implementation and
    // the model's zero-initialized low memory for source address zero.
    const nativeCopy = !p.hooks.has(0x40035728);
    if (nativeCopy) p.hooks.set = function (addr, fn) {
      if (addr !== 0x40035728) Map.prototype.set.call(this, addr, fn);
      return this;
    };
    try { await (projectSD ??= new ProjectSD()).mount(p); }
    finally { if (nativeCopy) delete p.hooks.set; }
  }
  // R21 resumes from a running checkpoint, with the old text pool in RAM.
  c.run(0x40045974);
  p.setLanguage("ru");
  const text = i => {
    const ptr = c.read(0x42c2fe74 + 416 * i) - RAM;
    return new TextDecoder().decode(c.u8.subarray(ptr, c.u8.indexOf(0, ptr)));
  };
  if (text(76) !== "Интервалы" || text(21) !== "Анализатор АЧХ/ФЧХ") throw Error("Incorrect RU text bank");
  globalThis.review = { visits, symbols, gate, math, motion, lcd: [], stockHooks: [] };
  if (!viewer) {
    // Two independent test inputs, unaffected by switching virtual GEN off.
    // Keep R21's initial 100 kHz square and 45-degree sine for comparisons.
    applySettings(p, { channels: [
      { route: "ext", wave: 1, hz: 100000, vpp: 1, offset: 0, duty: 50, phase: 0 },
      { route: "ext", wave: 0, hz: 100000, vpp: .7, offset: 0, duty: 50, phase: 45 }
    ], cutoff: 100000, filterType: "rc", q: 1 });
  }
  if (motion) {
    // R21 normally replaces both sliding transitions with one static copy.
    // Run each CPU instruction and observe the LCD on real guest flushes.
    for (const address of [0x4003d594, 0x4003d46c]) {
      review.stockHooks.push([address, p.hooks.get(address)]);
      p.hooks.delete(address);
    }
    const sync = p.hooks.get(0x4003e6f4);
    p.hooks.set(0x4003e6f4, cpu => {
      if (review.record) {
        if (review.lcd.length >= 100) throw Error("Too many LCD flushes");
        review.lcd.push({ source: c.r[14].toString(16), root: c.read(MENU, 1),
          phase: review.phase, steps: c.steps, pixels: p.frame.slice() });
      }
      sync(cpu);
    });
  }
  p.paint();
  return { language: p.language, menu: p.menu(), flags: visits };
}

async function frame({ x, y, hold, dest, capture, audit, raw }) {
  const p = panel, c = p.cpu, { symbols, gate, math, visits } = review;
  review.lcd.length = 0;
  review.record = !!(capture && x != null && (audit || raw));
  if (x != null) {
    review.phase = 1;
    p.event(x, y, 1);
    if (hold || dest) {
      p.clockStart -= hold;
      if (dest) [x, y] = dest;
      p.event(x, y, 3);
    }
    review.phase = 2;
    p.event(x, y, 2);
  } else p.paint();
  review.record = false;
  const id = c.read(MENU, 1);
  const tile = (a, b, w, h) => {
    const data = new Uint16Array(w * h);
    for (let j = 0; j < h; ++j) {
      const start = (b + j) * W + a;
      data.set(p.frame.subarray(start, start + w), j * w);
    }
    return crc32(new Uint8Array(data.buffer));
  };
  const result = {
    layers: p.menu(), root: c.read(MENU, 1), language: p.language,
    math: c.read(math.math_enabled, 1), mode: c.read(0x430606dc), page: c.read(symbols.page),
    gen: c.read(gate.gen_enabled), ready: c.read(gate.ready), visits: { ...visits },
    box: [6, 8, 10, 12].map(offset => c.read(0x42e64520 + 14 * id + offset, 2)),
    footer: tile(670,575,130,25), autoOff: tile(21,309,341,30), right: tile(951,49,4,491),
    popup: c.read(math.math_enabled + 1, 1), trigger: c.read(0x4305dcc0),
    hold: c.read(0x430606f0), avg: c.read(0x430606f8), rel: c.read(symbols.refOn),
    trend: c.read(symbols.showTrend), reset: c.read(symbols.showReset), edges: c.read(symbols.rfOptions),
    frames: c.read(0x430606d0), stack: Array.from(c.u8.slice(TOUCH - RAM + 26, TOUCH - RAM + 35)),
    crc: crc32(new Uint8Array(p.frame.buffer, p.frame.byteOffset, p.frame.byteLength))
  };
  if (id === 40) {
    const fft = c.read(0x40062c8c);
    result.spec = [0x58,0x5c,0x60,0xb0,0xb4,0xb8].map(n => c.read(fft + n));
    const ink = [];
    for (let b = 56; b < 71; ++b) for (let a = 52; a < 1018; ++a)
      if (p.frame[b * W + a] === 0xdefb) ink.push(a);
    result.caption = [Math.min(...ink), Math.max(...ink), ink.length];
  }
  if (audit) {
    // Independent LCD oracle: the correct image is always a subset of the
    // *settled* frame copied over the untouched press frame. Compare the
    // entire framebuffer, including gaps and pixels outside every rectangle.
    const progress = [2173, 3896, 5309, 6418, 7898, 9176, 10000];
    const marks = {
      6: [[411,105,0x045f],[564,105,0x4228]],
      11: [[21,62,0x4228],[21,148,0x045f],[111,148,0x4228],[21,193,0x045f],[111,193,0x4228],
           [21,278,0x4228],[573,63,0x045f],[658,63,0x045f],
           [573,result.math?210:291,0x045f],[658,result.math?210:291,0x045f]],
      16: [[77,283,0x045f],[77,374,0x4228],[230,433,0x4228]],
      17: [[185,125,0x045f]], 18: [[50,370,0x045f]]
    };
    if (marks[id])
      result.hasButton = marks[id].every(([x,y,color])=>p.frame[y*W+x] === color);
    result.mismatches = [];
    if (review.lcd.length === progress.length + 2) {
      const original = review.lcd[0].pixels;
      for (let i = 0; i < progress.length; ++i) {
        const actual = review.lcd[i + 1].pixels, expected = original.slice();
        for (const [left, top, width, height] of audit) {
          const visible = Math.floor(height * progress[i] / 10000), shift = height - visible;
          for (let row = 0; row < visible; ++row) {
            const src = W * (top + row + (id <= 12 ? shift : 0)) + left;
            const dst = W * (top + row + (id <= 12 ? 0 : shift)) + left;
            expected.set(p.frame.subarray(src, src + width), dst);
          }
        }
        let count = 0, first = -1;
        for (let n = 0; n < actual.length; ++n) if (actual[n] !== expected[n]) {
          if (!count++) first = n;
        }
        if (count) result.mismatches.push({ step: i + 1, count, x: first % W, y: Math.floor(first / W) });
      }
    }
  }
  async function encode(pixels) {
    const canvas = new OffscreenCanvas(W, H), ctx = canvas.getContext("2d");
    const image = ctx.createImageData(W, H), rgba = image.data;
    for (let i = 0; i < pixels.length; ++i) {
      const v = pixels[i];
      rgba[i * 4] = (v >>> 11) * 255 / 31;
      rgba[i * 4 + 1] = ((v >>> 5) & 63) * 255 / 63;
      rgba[i * 4 + 2] = (v & 31) * 255 / 31;
      rgba[i * 4 + 3] = 255;
    }
    ctx.putImageData(image, 0, 0);
    return new FileReaderSync().readAsDataURL(await canvas.convertToBlob()).split(",")[1];
  }
  if (capture) {
    result.png = await encode(p.frame);
    if (review.lcd.length) {
      result.flushes = [];
      for (const { pixels, ...info } of review.lcd) {
        result.flushes.push({ ...info, png: await encode(pixels) });
      }
      review.lcd.length = 0;
    }
  }
  return result;
}

// Exercise the real touch paths. Never confirm reset, format or calibration.
// Device operations here are virtual and scoped to the isolated browser.
async function screens(check, { footer, right }) {
  const { autoOff } = await check("48,25:ru-system", 6, { footer });
  const system = (tap, id) => check(tap, id, {
    footer, autoOff, layers: [1,2,3,4,5,6, ...(id === 8 ? [7,8] : [id])]
  });
  await system("335,75:ru-setup", 7);
  await system("686,197:ru-setup-start", 8);
  await check("865,438", 5);
  for (const [tap, id] of [
    ["335,390:ru-language", 9], ["335,135:ru-calibration", 29],
    ["335,450:ru-reset-prompt", 30], ["335,507:ru-format-prompt", 31]
  ]) {
    await check("48,25", 6, { autoOff });
    await system(tap, id);
    await check("882,332", 5);
  }
  await check("155,18:ru-functions", 10);
  await check("505,262:ru-math", 10, { math: 0, popup: 1, footer });
  for (const [command, math] of [["910,382:ru-labels", 0], ["436,258:ru-math-active", 1]]) {
    const state = await check(command, 10, { popup: 2, math });
    assert.notEqual(state.footer, footer, "Muted GEN footer overlaps Math style E");
  }
  const before = await check("856,49:ru-math-scope", 5, { popup: 0, math: 1, right, footer });
  await check("254,22:ru-measure-math", 11, { math: 1 });
  await check("612,74:ru-rise-off", 11, { edges: 14 });
  await check("612,74:ru-rise-on", 11, { edges: 15 });
  await check("104,81:ru-compact", 5, { mode: 1 });
  await check("791,165:ru-full", 5, { mode: 2 });
  await check("272,20:ru-trend", 5, { mode: 2, trend: 1 });
  await check("440,565:ru-avg", 5, { avg: 1 });
  await check(":ru-avg-progress", 5, { avg: 1 });
  await check(":ru-avg-reading", 5, { avg: 1 });
  await check("585,570:ru-relative", 5, { rel: 1 });
  await check("262,564:ru-hold", 5, { hold: 1 });
  await check("757,570:ru-reset-limits", 5, { reset: 1, hold: 1, rel: 1 });
  const after = await check("931,567:ru-meter-exit", 5, { mode: 0, hold: 0, right, footer });
  assert.equal(after.crc, before.crc, "Residual meter pixels on the virtual scope");
  await check("155,18", 10);
  await check("436,258", 10, { math: 0 });
  await check("856,49", 5);
  await check("612,571:ru-trigger", 17);
  for (const [i, name] of ["off","gap","interval","skip"].entries())
    await check("286," + (143 + i * 47) + ":ru-trigger-" + name, 17, { trigger: i });
  for (const [i, name] of ["video","short","long"].entries())
    await check((231 + 99*i) + ",331:ru-trigger-" + name, 17, { trigger: i+4 });
  await check("286,143", 17, { trigger: 0 });
  await check("67,236", 5);
  await check("739,578:ru-gen", 18, { gen: 0, footer });
  await check("231,392:ru-gen-on", 18, { gen: 1 });
  await check("110,389:ru-gen-mute", 18, { gen: 0, footer });
  await check("911,140:ru-gen-keypad", 33);
  await check("843,323", 18);
  await check("171,447:ru-gen-wizard", 5, { gen: 0, page: 1, footer });
  await check("883,67", 18, { gen: 0, page: 0 });
  await check("95,233", 5);
  await check("155,18", 10);
  const spectrum = await check("504,555:ru-fft", 40);
  await check("245,16:ru-fft-functions", 41);
  await check("900,314", 40);
  assert.ok(spectrum.caption[2] > 400, "FFT Max readout is missing");
  for (const [command, left] of [
    ["592,15:ru-fft-cursors", 376], ["809,61@448,61:ru-fft-right", 692],
    ["241,61@961,61:ru-fft-reversed", 60], ["448,61@71,61:ru-fft-low", 376],
    ["961,61@367,61:ru-fft-near", 692], ["71,61@586,61:ru-fft-half", 60]
  ]) {
    const state = await check(command, 40);
    const [active, c1, c2, origin] = state.spec;
    assert.equal(active, 1, "Cursor mode must be active");
    const [x0, x1, count] = state.caption;
    assert.equal(x0, left);
    assert.equal(count, spectrum.caption[2], "A cursor obscured part of the Max readout");
    for (const offset of [c1, c2]) {
      const x = origin + offset;
      assert.ok(x + 8 < x0 || x - 8 > x1, "FFT readout overlaps a marker");
    }
  }
  await check("592,15", 40);
  await check("86,20", 5);
  await check("48,25", 6);
  await check("335,199:ru-connect", 32);
  await check("509,575", 5);
  await check("155,18", 10);
  await check("505,501:ru-bode", 36);
  await check("756,572:ru-bode-intervals", 33);
  await check("95,326", 36);
  await check("938,15:ru-bode-start", 36);
  console.log("PASS RU menus, meter states, Math, trigger, generator, FFT, connection menu and Bode entry");
}

async function loadPlus(page, profile) {
  await page.waitForFunction(() => ready && !operation && lastFrame);
  const worker = page.workers().at(-1);
  await worker.evaluate(watchBoot, profile);
  await worker.evaluate(installPlusCpu);
  await page.locator("#iso").setInputFiles(iso);
  await page.waitForFunction(v => notice.error || (!operation && lastFrame?.isoCRC === v), profile.signature);
  assert.ok(!await page.evaluate(() => notice.error), await page.locator("#status").textContent());
  const boot = await worker.evaluate(() => bootEvidence);
  assert.deepEqual(boot, { ready: 1, expected: profile.payload, loaded: profile.payload, tag: profile.tag });
  console.log("Boot", profile.tag, profile.signature, boot.loaded.toString(16), profile.digest);
  console.log("Board", await worker.evaluate(attach, profile));
  return { worker, boot };
}

function enableViewer() {
  const p = panel, c = p.cpu;
  const source = p.inputs.src.bind(p.inputs);
  p.inputs.src = k => {
    if (!c.read(review.gate.gen_enabled) && ["gen", "rc"].includes(p.inputs.routes[k]))
      return { hz: 0, vpp: 0, offset: 0, wave: 0, phase: 0, duty: 50 };
    const s = source(k);
    // The viewer's direct GEN loopback must use the guest's quantized
    // period. R21's analytic waveform, particularly Ringing, Multi and
    // SinC, can have a different number of lobes and normalisation.
    if (p.inputs.routes[k] === "gen" && s.hz && s.vpp) {
      const capture = p.inputs.capturePlayback();
      return capture ? {...s,capture} : {...s,vpp:0};
    }
    return s;
  };
  // The R21 scheduler needs these addresses to poll while a meter is active.
  p.meterSymbols = { mode: 0x430606dc, hold: 0x430606f0 };
  // R15 used to increment a fictitious serial in the board's ADC callback.
  // T10 owns its real counter in sample_scope(). Do not increment it twice.
  const sample = p.inputs.sample.bind(p.inputs);
  p.inputs.sample = (...args) => {
    const meter = p.meterSymbols;
    p.meterSymbols = null;
    try { return sample(...args); }
    finally { p.meterSymbols = meter; }
  };
  const sync = p.hooks.get(0x4003e6f4);
  review.published = 0;
  p.hooks.set(0x4003e6f4, cpu => {
    sync(cpu);
    if (cpu.r[14] >= review.symbols.api && cpu.r[14] < 0x43068c30) {
      ++review.published;
      publish(performance.now(), false);
    }
  });
  active = true;
  p.paint();
  publish(performance.now(), false);
  schedule();
}

// Keep the stock HTML and its pointer, language and input editors. Only this
// temporary page runs the Plus adapter. Reset must repeat the boot evidence
// checks, since R21 creates a new CPU and callback table after each reset.
async function viewerPage(page, profile) {
  let generation = 0;
  const interactive = args.includes("--viewer");
  const adapter = require("./plus-viewer.cjs");
  const board = await adapter.bind(page);
  const exports = new Map([
    ["DPOS350P-screen.png", "screen.png"],
    ["DPOS350P-waveform.csv", "waveform.csv"]
  ]);
  const saving = new Set();
  const save = async download => {
    const file = exports.get(download.suggestedFilename()) || (download.suggestedFilename()==="R21.fse" && "R21.fse");
    if (!file) return;
    const stamp = interactive ? Date.now() : "test";
    const target = path.join(out, "viewer-" + stamp + "-" + file);
    await download.saveAs(target);
    console.log("Saved", target);
  };
  page.on("download", download => {
    const task = save(download).catch(error => { console.error(error); process.exitCode = 1; });
    saving.add(task);
    task.finally(() => saving.delete(task));
  });
  const prepare = async () => {
    const number = ++generation;
    await page.addStyleTag({ content:
      "#restore,#loadIso,#loadBin{display:none!important} body:not([data-plus]) #screen{pointer-events:none;opacity:.3}" });
    const { worker } = await loadPlus(page, { ...profile, moduleBytes:board.moduleBytes });
    await worker.evaluate(enableViewer);
    await board.install(worker);
    await page.evaluate(({ signature, number }) => {
      document.title = "DPOS350P · Plus T10d · R21";
      const label = document.createElement("small");
      label.textContent = "Plus T10d · " + signature;
      document.querySelector(".bar .name").append(label);
      const restart = document.querySelector("#reset");
      restart.onclick = () => location.reload();
      document.querySelector(".bar .controls").append(restart);
      document.body.dataset.plus = String(number);
    }, { signature: profile.signature, number });
  };
  page.on("load", () => {
    if (page.url() !== model) return;
    prepare().catch(async error => {
      console.error(error);
      process.exitCode = 1;
      if (!page.isClosed()) await page.close().catch(() => {});
    });
  });
  await page.goto(model);
  const loaded = n => page.waitForFunction(n => document.body.dataset.plus === String(n) &&
    lastFrame && !operation && ready && language === "ru", n);
  await loaded(1);
  if (interactive) {
    console.log("Close the temporary simulator window to finish.");
    await page.waitForEvent("close", { timeout: 0 });
    await Promise.all(saving);
    return;
  }
  const read = () => page.workers().at(-1).evaluate(() => ({
    ready: panel.cpu.read(review.gate.ready), gen: panel.cpu.read(review.gate.gen_enabled),
    mode: panel.cpu.read(0x430606dc), frame: panel.cpu.read(0x430606d0),
    published: review.published, vpp: panel.inputs.src(0).vpp, ch2: panel.inputs.src(1).vpp
  }));
  const tap = async (x, y, id) => {
    await page.locator("#lcd").scrollIntoViewIfNeeded();
    const box = await page.locator("#lcd").boundingBox();
    await page.mouse.click(box.x + (x + .5) * box.width / 1022, box.y + (y + .5) * box.height / 600);
    await page.waitForFunction(id => notice.error ||
      ready && !busy && !operation && !queue.length && lastFrame?.layers.at(-1) === id, id);
    assert.ok(!await page.evaluate(() => notice.error), await page.locator("#status").textContent());
    console.log("Viewer", x, y, id, await read());
  };
  assert.equal((await read()).vpp, 0);
  await tap(46, 26, 6);
  assert.equal((await read()).published, 7);
  await tap(874, 332, 5);
  await page.locator("#connections > summary").click();
  await page.locator("#route-1").selectOption("gen");
  await page.locator("#wiring button").click();
  await page.waitForFunction(() => document.getElementById("wiringState").dataset.text === "applied");
  await page.locator("#connections > summary").click();
  assert.equal((await read()).ch2, 0);
  await tap(739, 578, 18);
  await tap(231, 392, 18);
  assert.equal((await read()).gen, 1);
  assert.ok((await read()).vpp > 0);
  assert.equal((await read()).ch2, (await read()).vpp);
  for (const id of ["png", "csv"]) {
    const [download] = await Promise.all([page.waitForEvent("download"), page.locator("#" + id).click()]);
    assert.ok(exports.has(download.suggestedFilename()));
    await Promise.all(saving);
  }
  const png = fs.readFileSync(path.join(out, "viewer-test-screen.png"));
  assert.deepEqual([png.readUInt32BE(16), png.readUInt32BE(20)], [1022, 600]);
  const csv = fs.readFileSync(path.join(out, "viewer-test-waveform.csv"), "utf8").trim().split(/\r?\n/);
  assert.equal(csv.shift(), "t_s,CH1_V,CH2_V");
  assert.equal(csv.length, 4096);
  const pairs = csv.map(row => row.split(",").slice(1).map(Number));
  assert.ok(pairs.every(([a,b]) => a === b && Number.isFinite(a)) && pairs.some(([a]) => a > 0));
  await tap(110, 389, 18);
  assert.equal((await read()).vpp, 0);
  await tap(95, 233, 5);
  await tap(254, 22, 11);
  await tap(104, 81, 5);
  await tap(791, 165, 5);
  const meter = await read();
  assert.equal(meter.mode, 2);
  await page.waitForTimeout(1000);
  assert.ok((await read()).frame > meter.frame);
  await tap(931, 567, 5);
  assert.equal((await read()).mode, 0);
  await page.locator("#reset").click({ timeout: 5000 });
  await loaded(2);
  assert.equal((await read()).ready, 1);
  await tap(155, 18, 10);
  await tap(505, 262, 10);
  await page.locator("#screen").screenshot({ path: path.join(out, "viewer.png") });
  await adapter.check(page, loaded, out);
  console.log("PASS isolated R21 viewer, browser taps, both inputs on GEN, PNG, CSV, live meter and reset");
}

async function withSimulator(visible, run) {
  const browser = await chromium.launch({ executablePath: path.join(runtime, "edge/msedge.exe"), headless: !visible,
    args: ["--disable-background-networking", "--disable-sync", "--no-first-run"] });
  try {
    const page = await browser.newPage({ viewport: visible ? null : { width: 1440, height: 960 } });
    page.setDefaultTimeout(60000);
    await page.route(/^https?:/, r => r.abort());
    return await run(page);
  } finally { await browser.close(); }
}

async function main() {
  const profile = inputs();
  fs.mkdirSync(out, { recursive: true });
  await withSimulator(args.includes("--viewer"), async page => {
    if (viewer) return await viewerPage(page, profile);
    await page.goto(model);
    const { worker, boot } = await loadPlus(page, profile);
    const steps = [];
    async function step(command, audit = null) {
      const m = /^(?:([0-9]+),([0-9]+)(?:,([0-9]+))?(?:@([0-9]+),([0-9]+))?)?(?::([a-z0-9-]+))?$/.exec(command);
      assert.ok(m, "Expected x,y[,holdMs][@u,v][:name] or :name");
      const name = m[6];
      assert.ok(m[1] || name, "Empty input");
      const input = { x: m[1] == null ? null : +m[1], y: +m[2], hold: +m[3] || 0, capture: !!name, audit, raw: !scripted };
      if (m[4]) {
        input.dest = [+m[4], +m[5]];
        assert.ok(input.dest[0] < 1022 && input.dest[1] < 600, "Drag off LCD");
      }
      assert.ok(input.x == null || input.x < 1022 && input.y < 600, "Point off LCD");
      const { png, ...state } = await worker.evaluate(frame, input);
      assert.equal(state.ready, 1);
      if (name) fs.writeFileSync(path.join(out, name + ".png"), Buffer.from(png, "base64"));
      for (const [i, flush] of (state.flushes || []).entries()) {
        fs.writeFileSync(path.join(out, name + "-lcd-" + i + ".png"), Buffer.from(flush.png, "base64"));
        delete flush.png;
      }
      if (state.flushes) console.log("LCD", state.flushes.length, ...new Set(state.flushes.map(f => f.phase + ":" + f.source)));
      if (state.spec) console.log("FFT", state.spec.join(","), "caption", state.caption.join(","));
      steps.push({ command, ...state });
      console.log(command, state.layers.join("/"), "root", state.root, "M", state.math, "GEN", state.gen,
        "meter", state.mode, "page", state.page, "CRC", state.crc.toString(16), "box", state.box.join(","));
      return state;
    }
    const base = await step(":scope");
    assert.equal(base.root, 5);
    assert.equal(base.language, "ru");
    assert.equal(base.gen, 0);
    assert.equal(base.math, 0);
    const requireState = async (command, root, checks = {}, audit) => {
      const state = await step(command, audit);
      for (const [k, v] of Object.entries({ root, ...checks })) assert.deepEqual(state[k], v, command + " / " + k);
      return state;
    };
    async function transition([id, open, close, caption, native, extra], math = 0) {
      const name = "check-" + caption + (math ? "-math" : "");
      const state = await requireState(open + ":" + name, id, { box: native, math }, extra ? [native, extra] : [native]);
      assert.equal(state.flushes?.length, 9, name + " requires press + seven partial LCD frames + release");
      const partial = state.flushes.slice(1, -1);
      for (const f of partial) {
        assert.equal(f.phase, 2);
        assert.equal(f.root, id);
        assert.ok(parseInt(f.source, 16) >= profile.panel.api && parseInt(f.source, 16) < 0x43068c30,
          name + " did not run the Plus animation");
      }
      if (extra || id === 11) assert.ok(state.hasButton, name + " lacks the expected key in the settled frame");
      assert.deepEqual(state.mismatches, [], name + " differs from the settled LCD during opening");
      await requireState(close, 5, { math, gen: 0 });
    }
    if (scripted) {
      if (profile.motion) {
        for (const menu of transitions) await transition(menu);
        await requireState("155,18", 10);
        await requireState("436,258", 10, { math: 1 });
        await requireState("856,49", 5, { math: 1 });
        await transition(transitions[2], 1);
        await requireState("155,18", 10);
        await requireState("436,258", 10, { math: 0 });
        await requireState("856,49", 5, { math: 0 });
        console.log("PASS 77 partial LCD updates, 47,216,400 pixels, ten menus, both Measure layouts");
      }
      if (!args.includes("--motion")) {
        // A separate run of the stock 71-step submenus can be requested
        // using --motion and named steps. This suite checks settled pixels.
        await worker.evaluate(() => {
          for (const [a, f] of review.stockHooks) if (f) panel.hooks.set(a, f);
        });
        await screens(requireState, base);
      }
    } else if (args.includes("--stdio")) {
      const lines = require("node:readline").createInterface({ input: process.stdin, terminal: false });
      for await (const line of lines) {
        if (line.trim() === "quit") break;
        try { for (const command of line.trim().split(/\s+/)) await step(command); }
        catch (error) { console.error(error.message.slice(0, 800)); }
      }
      lines.close();
      process.stdin.unref();
    } else for (const arg of args) if (!arg.startsWith("--")) await step(arg);
    const report = !scripted ? "report" : args.includes("--motion") ? "motion" : args.includes("--screens") ? "screens" : "review";
    fs.writeFileSync(path.join(out, report + ".json"), JSON.stringify({ sha256: profile.digest, boot, steps }, null, 2));
  });
}
module.exports = { model, inputs, withSimulator, frame, loadPlus, installPlusCpu };
if (require.main === module) main().catch(e => { console.error(e); process.exitCode = 1; });
