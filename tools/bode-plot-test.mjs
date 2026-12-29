import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { chromium } from "../local/tools/simulator/playwright-core/index.mjs";
import { frequencyGrid, markers } from "../web/bode-analysis.mjs";

// A Blob module has no directory for resolving the point classification helpers.
const point = await readFile(new URL("../web/bode-point.mjs", import.meta.url));
const source = (await readFile(new URL("../web/bode-plot.mjs", import.meta.url), "utf8"))
  .replace('"./bode-point.mjs"', JSON.stringify("data:text/javascript;base64," + point.toString("base64")));
const executablePath = fileURLToPath(new URL("../local/tools/simulator/edge/msedge.exe", import.meta.url));
const points = frequencyGrid({ from: 10, to: 100000, points: 101 }).map(hz => {
  const r = hz / 1000, d = 2 * (r - 1 / r), ratio = 1 / Math.hypot(d, 1);
  return { hz, code: 0, gain: 20 * Math.log10(ratio), phase: -Math.atan(d) * 180 / Math.PI,
    vpp1: 1, vpp2: ratio, gainSd: 0.22, phaseSd: 0.9 };
});
const reference = points.map(p => ({ ...p, hz: p.hz * 1.35 }));
points[25].code = 2;
const state = { points, reference, markers: markers(points), mode: "both",
  spacing: "log", cursor: 42, cursor2: 65, from: 10, to: 100000 };

const browser = await chromium.launch({ executablePath, headless: true,
  args: ["--disable-background-networking", "--no-first-run"] });
try {
  const page = await browser.newPage({ viewport: { width: 980, height: 430 }, deviceScaleFactor: 1.5 });
  const errors = [];
  page.on("pageerror", e => errors.push(String(e)));
  await page.setContent('<style>body{margin:0}canvas{display:block;width:100vw;height:100vh}</style><canvas></canvas>');
  await page.evaluate(async ({ source, state }) => {
    const url = URL.createObjectURL(new Blob([source], { type: "text/javascript" }));
    const { createPlot } = await import(url);
    URL.revokeObjectURL(url);
    const canvas = document.querySelector("canvas");
    const c = canvas.getContext("2d", { alpha: false });
    const picks = [], calls = [];
    for (const key of ["moveTo", "lineTo", "fillText", "fillRect", "arc"]) {
      const original = c[key].bind(c);
      c[key] = (...args) => {
        if (key === "fillRect" && args[2] === canvas.clientWidth) calls.length = 0;
        if (!args.slice(key === "fillText" ? 1 : 0).every(Number.isFinite)) throw Error("Invalid coordinate");
        calls.push([key, c.strokeStyle, ...args]);
        original(...args);
      };
    }
    const graph = createPlot(canvas, (index, second) => picks.push([index, second]),
      axes => { window.axisReport = axes; });
    const axis = key => graph.axes().find(a => a.key === key);
    Object.assign(window, { graph, state, picks, calls, canvas, axis });
    graph.draw(state);
  }, { source, state });

  if (process.argv.includes("--preview")) console.log((await page.screenshot({ scale: "css" })).toString("base64"));
  const labels = () => page.evaluate(() => calls.filter(c => c[0] === "fillText").map(c => c[2]));
  const initial = await labels();
  assert.deepEqual(await page.evaluate(() => axisReport), await page.evaluate(() => graph.axes()));
  assert.deepEqual(await page.evaluate(() => axis("x")),
    { key: "x", unit: "dec", div: 1, center: 1000, auto: true });
  assert.ok(initial.includes("C1") && initial.includes("C2"));
  assert.equal(await page.evaluate(() => calls.filter(c => c[0] === "arc").length), 8);
  await page.mouse.click(490, 180);
  await page.keyboard.down("Shift");
  await page.mouse.click(284, 180);
  await page.keyboard.up("Shift");
  assert.deepEqual(await page.evaluate(() => picks), [[50, false], [25, true]]);

  for (const [ctrlKey, shiftKey, suffix] of [[false, false, "Hz"], [true, false, "dB"], [true, true, "°"]]) {
    await page.evaluate(({ ctrlKey, shiftKey }) => {
      canvas.dispatchEvent(new WheelEvent("wheel", { clientX: 490, clientY: 165, ctrlKey, shiftKey, deltaY: -120 }));
    }, { ctrlKey, shiftKey });
    const after = await labels();
    assert.notDeepEqual(after, initial);
    if (ctrlKey) assert.deepEqual(after.filter(s => !s.endsWith(suffix)), initial.filter(s => !s.endsWith(suffix)));
    if (!ctrlKey) {
      assert.notDeepEqual(after.filter(s => s.endsWith("Hz")), initial.filter(s => s.endsWith("Hz")));
      assert.notDeepEqual(after.filter(s => s.endsWith("dB")), initial.filter(s => s.endsWith("dB")));
      await page.mouse.move(490, 180);
      await page.mouse.down();
      await page.mouse.move(530, 180);
      await page.mouse.up();
      assert.notDeepEqual(await labels(), after);
      assert.equal(await page.evaluate(() => picks.length), 2);
      await page.mouse.dblclick(490, 180);
    } else await page.evaluate(() => graph.reset());
    assert.deepEqual(await labels(), initial);
  }
  for (const mode of ["gain", "phase", "split", "volts"]) {
    await page.evaluate(mode => graph.draw({ ...state, mode, reference: null }), mode);
    const ticks = await labels();
    assert.equal(ticks.some(t => t.endsWith("dB")), mode === "gain" || mode === "split");
    assert.equal(ticks.some(t => t.endsWith("°")), mode === "phase" || mode === "split");
    assert.equal(ticks.some(t => t.endsWith("V")), mode === "volts");
  }
  // The axis controls and mouse input must edit the same viewport. Manual
  // centers are always physical values, including Hz on a logarithmic axis.
  const manual = await page.evaluate(() => {
    graph.draw(state);
    graph.setAxis("gain", { div: 10, center: -12 });
    const steps = [1, 1, 1, 1, -1].map(d => { graph.step("gain", d); return axis("gain").div; });
    graph.pan("gain", 20);
    graph.step("x", 1);
    graph.pan("x", 1);
    const before = graph.axes();
    const invalid = [graph.setAxis("gain", { div: -1 }), graph.setAxis("phase", { center: Infinity }),
      graph.pan("gain", NaN), graph.setAxis("x", { center: 0 }), graph.step("time", 1)];
    const after = graph.axes();
    graph.draw({ ...state, spacing: "linear" });
    const linear = graph.axes();
    graph.setAxis("x", { div: 200, center: 1000 });
    const clamped = axis("x");
    graph.reset("gain");
    const reset = graph.axes();
    graph.reset();
    return { steps, before, invalid, after, linear, clamped, reset };
  });
  assert.deepEqual(manual.steps, [5, 2, 1, .5, 1]);
  assert.ok(Math.abs(manual.before[0].center - Math.sqrt(1e7)) < 1e-8);
  assert.deepEqual(manual.before[1], { key: "gain", unit: "dB", center: 8, auto: false, div: 1 });
  assert.equal(manual.before[2].auto, true);
  assert.ok(manual.invalid.every(status => !status));
  assert.deepEqual(manual.after, manual.before);
  assert.equal(manual.linear[0].unit, "Hz");
  assert.equal(manual.linear[0].auto, true);
  assert.deepEqual(manual.linear[1], manual.before[1]);
  assert.equal(manual.clamped.center, 1010);
  assert.deepEqual(manual.reset[0], manual.clamped);
  assert.equal(manual.reset[1].auto, true);
  // The reference extends far beyond a 70–130 Hz sweep. Even if both
  // endpoints are outside, the visible part must set the vertical limits.
  for (const spacing of ["linear", "log"]) {
    const clipped = await page.evaluate(spacing => {
      const points = [{ hz: 100, code: 0, gain: 0, phase: 0, vpp1: 1, vpp2: 100 }];
      const reference = [10, 1000].map((hz, i) => ({ hz, code: 0, gain: i ? 20 : -20,
        phase: i ? 80 : -80, vpp1: i * 2, vpp2: 100 }));
      const sweep = { points, reference, spacing, mode: "both", from: 70, to: 130 };
      graph.draw(sweep);
      const gain = axis("gain"), phase = axis("phase");
      const drawn = calls.some(c => c[0] === "lineTo" && c[1] === "#ff8800");
      graph.draw({ ...sweep, mode: "volts", show2: false });
      const volts = axis("volts");
      graph.draw({ ...sweep, points: reference, reference: null, from: 10, to: 1000 });
      graph.setAxis("x", { div: spacing === "linear" ? 6 : .1, center: 100 });
      const zoomed = axis("gain");
      graph.setAxis("gain", { div: 5, center: 7 });
      graph.pan("x", .5);
      const manual = axis("gain");
      graph.reset();
      return { gain, phase, drawn, volts, zoomed, manual };
    }, spacing);
    const span = 20 * Math.log10(130 / 70);
    assert.ok(clipped.drawn);
    assert.ok(Math.abs(clipped.gain.div - span / 5) < 1e-10);
    assert.ok(Math.abs(clipped.phase.div - 4 * span / 5) < 1e-10);
    assert.ok(Math.abs(clipped.volts.div - 1.1 * Math.log10(13) / 6) < 1e-10);
    assert.ok(Math.abs(clipped.zoomed.div - (spacing === "linear" ? span / 5 : .8)) < 1e-10);
    assert.deepEqual(clipped.manual, { key: "gain", unit: "dB", center: 7, auto: false, div: 5 });
  }
  const gaps = await page.evaluate(() => {
    const a = { hz: 10, code: 0, gain: -90, phase: 179 };
    const b = { hz: 1000, code: 0, gain: 90, phase: -179 };
    const sweep = { points: [], mode: "both", from: 70, to: 130 };
    graph.draw(sweep);
    const empty = graph.axes();
    graph.draw({ ...sweep, reference: [a, { hz: 50, code: 1 }, b] });
    const rejected = graph.axes();
    graph.draw({ ...sweep, reference: [a, b] });
    const wrapped = graph.axes();
    graph.draw({ ...sweep, reference: [a, b], referenceUnwrapped: true });
    return { empty, rejected, wrapped, continuous: graph.axes() };
  });
  assert.deepEqual(gaps.rejected, gaps.empty);
  assert.deepEqual(gaps.wrapped[2], gaps.empty[2]);
  assert.notDeepEqual(gaps.wrapped[1], gaps.empty[1]);
  assert.notDeepEqual(gaps.continuous[2], gaps.empty[2]);
  const delay = await page.evaluate(() => {
    const points = Array.from({ length: 7 }, (_, i) => ({ hz: i + 10, code: 0 }));
    const markers = { delays: [null, -2e-6, -1e-6, null, 1e-6, 2e-6, null] };
    graph.draw({ points, markers, mode: "delay", cursor: 1, cursor2: 5 });
    const auto = axis("delay");
    const lines = calls.filter(c => c[0] === "lineTo" && c[1] === "#00ee55").length;
    const labels = calls.filter(c => c[0] === "fillText").map(c => c[2]);
    graph.setAxis("delay", { div: 5e-9, center: -1e-7 });
    graph.pan("delay", 1);
    const manual = axis("delay");
    graph.reset();
    const reference = [{ hz: 10, code: 0 }, { hz: 1000, code: 0 }];
    graph.draw({ points: [], reference, mode: "delay", from: 70, to: 130,
      markers: { referenceDelays: [-.01, .01] } });
    return { auto, lines, labels, manual, clipped: axis("delay"), changed: points.some(p => "delay" in p) };
  });
  assert.equal(delay.lines, 2);
  assert.ok(delay.labels.includes("C1") && delay.labels.includes("C2") && delay.labels.some(t => t.endsWith("µs")));
  assert.equal(delay.changed, false);
  assert.equal(delay.auto.unit, "s");
  assert.ok(delay.auto.auto && Math.abs(delay.auto.div - .8e-6) < 1e-15);
  assert.ok(!delay.manual.auto && Math.abs(delay.manual.center + 95e-9) < 1e-15);
  assert.ok(Math.abs(delay.clipped.div - .002 * Math.log10(130 / 70)) < 1e-12);
  const ratio = await page.evaluate(() => {
    const points = [10, 20, 40, 80, 160, 320, 640].map((hz, i) =>
      ({ hz, code: i === 4 ? 6 : 0, gain: i * .002, phase: i * .01, gapBefore: i === 2, phaseBreak: i === 6 }));
    const raw = { mode: "both", from: 10, to: 640, spacing: "log", points };
    graph.draw(raw);
    graph.setAxis("gain", { div: 4, center: -10 });
    graph.setAxis("phase", { div: 20, center: 40 });
    const original = graph.axes();
    graph.draw({ ...raw, relative: true, unwrap: true });
    const lines = color => calls.filter(c => c[0] === "lineTo" && c[1] === color).length;
    const normalized = { gain: axis("gain"), phase: axis("phase"), faults: lines("#ff5555"),
      gainLines: lines("#ff8800"), phaseLines: lines("#0088ff") };
    graph.setAxis("gain", { div: .001, center: .001 });
    graph.draw({ ...raw, relative: true, mode: "gain", unwrap: true });
    const manual = axis("gain");
    graph.setAxis("x", { div: .01, center: 30 });
    graph.reset("gain");
    const inGap = axis("gain");
    graph.reset("x");
    graph.draw(raw);
    const restored = graph.axes();
    graph.reset();
    return { original, normalized, restored, manual, inGap };
  });
  assert.deepEqual(ratio.original, ratio.restored);
  assert.equal(ratio.normalized.gainLines, 3);
  assert.equal(ratio.normalized.phaseLines, 2);
  assert.equal(ratio.normalized.faults, 0);
  assert.ok(ratio.normalized.gain.auto && ratio.normalized.gain.div < .003);
  assert.ok(ratio.normalized.phase.auto && ratio.normalized.phase.div < .02);
  assert.equal(ratio.manual.div, .001);
  assert.equal(ratio.inGap.div, 6);
  // The repeated observed frequency must not merge two command positions
  // or create a line between them. Compute the expected abscissae independently.
  for (const spacing of ["linear", "log"]) for (const zoom of [false, true]) {
    const [lo, hi] = zoom ? [995, 1015] : [990, 1020];
    const actual = await page.evaluate(({ spacing, zoom, lo, hi }) => {
      graph.reset();
      const points = [990, 1000, 1010, 1020].map((hz, i) =>
        ({ hz, measuredHz: [990, 1005, 1005, 1020][i], code: 0, gain: i, phase: i * 10 }));
      graph.draw({ points, mode: "both", spacing, cursor: 1, cursor2: 2, from: 990, to: 1020 });
      if (zoom) graph.setAxis("x", spacing === "linear" ?
        { center: (lo + hi) / 2, div: (hi - lo) / 10 } : { center: Math.sqrt(lo * hi), div: Math.log10(hi / lo) / 10 });
      return {
        segments: ["#ff8800", "#0088ff"].map(color =>
          calls.filter(c => c[0] === "lineTo" && c[1] === color).length),
        x: calls.filter(c => c[0] === "fillText" && /^C[12]$/.test(c[2])).map(c => c[3])
      };
    }, { spacing, zoom, lo, hi });
    assert.deepEqual(actual.segments, [2, 2]);
    assert.equal(actual.x.length, 2);
    const x = [1000, 1010].map(f => 78 + 824 * (spacing === "linear" ?
      (f - lo) / (hi - lo) : Math.log(f / lo) / Math.log(hi / lo)));
    for (let i = 0; i < 2; ++i) assert.ok(Math.abs(actual.x[i] - x[i]) < 1e-8);
    await page.mouse.click(x[0], 180);
    await page.keyboard.down("Shift");
    await page.mouse.click(x[1], 180);
    await page.keyboard.up("Shift");
    assert.deepEqual(await page.evaluate(() => picks.slice(-2)), [[1, false], [2, true]]);
  }
  await page.evaluate(() => graph.reset());
  const turns = await page.evaluate(() => {
    const points = [100, 200, 300].map((hz, i) => ({ hz, code: 0, gain: i, phase: 60 * i, extraTurns: i ? -1 : 0 }));
    const layout = { from: 100, to: 300, mode: "both", relative: true, spacing: "log" };
    const segments = () => ["#ff8800", "#0088ff"].map(color =>
      calls.filter(c => c[0] === "lineTo" && c[1] === color).length);
    graph.draw({ ...layout, points });
    const wrapped = segments();
    graph.draw({ ...layout, unwrap: true, points: points.map((p, i) => ({ ...p, phase: -300 * i })) });
    return { wrapped, lifted: segments(), center: axis("phase").center };
  });
  assert.deepEqual(turns, { wrapped: [2, 0], lifted: [2, 2], center: -300 });
  const voltage = await page.evaluate(() => {
    graph.draw({ ...state, mode: "volts", show1: false });
    const colors = [...new Set(calls.filter(c => c[0] === "lineTo").map(c => c[1]))];
    graph.setAxis("volts", { div: .05, center: -.3 });
    graph.pan("volts", -2);
    const shifted = axis("volts");
    graph.draw({ ...state, mode: "split" });
    graph.draw({ ...state, mode: "volts" });
    const retained = axis("volts");
    graph.reset();
    return { colors, shifted, retained };
  });
  assert.ok(voltage.colors.includes("#00ddff") && !voltage.colors.includes("#ffdd00"));
  assert.deepEqual(voltage.retained, voltage.shifted);
  assert.ok(Math.abs(voltage.shifted.center + .4) < 1e-12 && voltage.shifted.div === .05);
  // Neither rejected points nor the phase wrap may create a diagonal.
  const segments = await page.evaluate(() => {
    const points = [179, -179, 0, 7].map((phase, i) => ({ hz: i + 10, phase, gain: i, code: i === 2 ? 3 : 0 }));
    graph.draw({ points, mode: "both", spacing: "linear" });
    return calls.filter(c => c[0] === "lineTo" && (c[1] === "#ff8800" || c[1] === "#0088ff")).map(c => c[1]);
  });
  assert.deepEqual(segments, ["#ff8800"]);
  const phase = await page.evaluate(() => {
    const points = [10, 280, 290, 300].map((phase, i) => ({ hz: i + 10, phase, code: i === 2 ? 3 : 0 }));
    graph.setAxis("phase", { div: 5 });
    graph.draw({ points, mode: "phase", unwrap: true });
    return { auto: axis("phase").auto,
      lines: calls.filter(c => c[0] === "lineTo" && c[1] === "#0088ff").length };
  });
  assert.deepEqual(phase, { auto: true, lines: 1 });
  await page.evaluate(() => graph.draw({ points: [], mode: "gain", from: 29999998, to: 30000000 }));
  const ticks = (await labels()).filter(s => s.endsWith("Hz"));
  assert.ok(ticks.length > 2 && new Set(ticks).size === ticks.length);
  for (const spacing of ["linear", "log"]) {
    await page.evaluate(spacing => {
      graph.draw({ ...state, spacing, from: 29999998, to: 30000000 });
      for (let i = 0; i < 25; ++i) graph.step("x", 1);
      graph.pan("x", 1e5);
    }, spacing);
    const fine = (await labels()).filter(s => s.endsWith("Hz"));
    assert.ok(fine.length > 2 && new Set(fine).size === fine.length);
    assert.ok(fine.includes("30 MHz"));
    await page.evaluate(() => {
      for (let i = 0; i < 25; ++i) graph.step("x", -1);
    });
    assert.equal(await page.evaluate(() => axis("x").auto), true);
  }
  await page.evaluate(() => graph.draw({ points: [], mode: "gain", from: 10, to: 30000000, spacing: "linear" }));
  assert.ok((await labels()).includes("10 Hz"));

  const bounds = await page.evaluate(() => {
    const ch1 = new Uint16Array(201000).fill(16000);
    ch1[50301] = 17000;
    ch1[50302] = 15000;
    const ch2 = new Uint16Array(ch1.length).fill(15000);
    const capture = { ch1, ch2, scale1: 0.001, scale2: 0.002, zero1: 16000, zero2: 15000, rate: 1e6 };
    window.waveState = { points: [], mode: "wave", capture };
    graph.draw(waveState);
    const ys = calls.filter(c => c[0] === "lineTo" && c[1] === "#ffdd00").map(c => c[3]);
    return { span: Math.max(...ys) - Math.min(...ys), lines: ys.length };
  });
  assert.ok(bounds.span > 300 && bounds.lines < 2000, "Downsampled wave must retain both single-sample extremes");
  const wave = await page.evaluate(() => {
    const initial = graph.axes();
    graph.setAxis("ch1", { div: .2, center: 1.25 });
    graph.pan("ch1", -.5);
    graph.setAxis("ch2", { div: .05, center: -.3 });
    graph.setAxis("time", { div: .001, center: .04 });
    const before = graph.axes();
    const next = { ...waveState, capture: { ...waveState.capture, rate: 2e6 } };
    graph.draw({ ...next, show1: false });
    const hidden = graph.axes();
    const yellow = calls.some(c => c[0] === "lineTo" && c[1] === "#ffdd00");
    graph.draw(next);
    const after = graph.axes();
    graph.reset("ch1");
    const released = graph.axes();
    graph.reset();
    graph.draw(waveState);
    return { initial, before, hidden, yellow, after, released };
  });
  assert.deepEqual(wave.initial.map(a => [a.key, a.unit]), [["time", "s"], ["ch1", "V"], ["ch2", "V"]]);
  assert.equal(wave.initial[1].div, .3);
  assert.equal(wave.before[0].div, .001);
  assert.ok(Math.abs(wave.before[1].center - 1.15) < 1e-12);
  assert.deepEqual(wave.hidden, [wave.before[0], wave.before[2]]);
  assert.equal(wave.yellow, false);
  assert.deepEqual(wave.after, wave.before);
  assert.deepEqual(wave.released, [wave.before[0], wave.initial[1], wave.before[2]]);
  for (const [ctrlKey, shiftKey, index] of [[false, false, 0], [true, false, 1], [true, true, 2]]) {
    const after = await page.evaluate(({ ctrlKey, shiftKey }) => {
      graph.reset();
      canvas.dispatchEvent(new WheelEvent("wheel", { clientX: 490, clientY: 165, ctrlKey, shiftKey, deltaY: -120 }));
      return graph.axes();
    }, { ctrlKey, shiftKey });
    assert.ok(after[index].div < wave.initial[index].div);
    assert.deepEqual(after.filter(a => a.auto), wave.initial.filter((_, n) => n !== index));
  }
  await page.mouse.move(35, 155);
  await page.mouse.down();
  await page.mouse.move(35, 210);
  await page.mouse.up();
  assert.ok(await page.evaluate(() => axis("ch1").center > 0));
  await page.mouse.dblclick(35, 210);
  assert.deepEqual(await page.evaluate(() => graph.axes().map(a => a.auto)), [true, true, false]);
  assert.deepEqual(await page.evaluate(() => axisReport), await page.evaluate(() => graph.axes()));
  await page.evaluate(() => graph.setAxis("ch1", { div: .25, center: -.5 }));
  await page.setViewportSize({ width: 320, height: 220 });
  await page.waitForFunction(() => canvas.width === 480 && canvas.height === 330);
  assert.equal(await page.evaluate(() => canvas.clientWidth), 320);
  assert.deepEqual(await page.evaluate(() => axis("ch1")),
    { key: "ch1", unit: "V", center: -.5, auto: false, div: .25 });
  await page.evaluate(() => graph.reset());
  if (process.argv.includes("--preview")) {
    console.log((await page.screenshot({ scale: "css" })).toString("base64"));
    await page.evaluate(() => graph.draw({ points: [], mode: "both", from: 29999998, to: 30000000 }));
    console.log((await page.screenshot({ scale: "css" })).toString("base64"));
  }
  assert.deepEqual(errors, []);
  console.log("Bode plot OK: 1-2-5 scales, independent offsets, margins, group delay, lock across captures, gestures, gaps, wave extrema, 150% resize.");
} finally {
  await browser.close();
}
