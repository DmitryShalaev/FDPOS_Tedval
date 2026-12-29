// node tools/bench-bridge-test.mjs
// Runs against the current build/plus ISO in Unicorn. Never calls connectWindows.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { delimiter, dirname, join, resolve } from "node:path";
import { gunzipSync } from "node:zlib";
import { connectBridge, framePng } from "./bench-link.mjs";
import { execute, parse } from "./scope-bench.mjs";
import { openScope, control, readFrameData } from "../web/usb-display.mjs";
import { connectBode } from "../web/bode-usb.mjs";
import { analyzeCapture } from "../web/bode-analysis.mjs";
import { runSweep } from "../web/bode-session.mjs";
import { isScopeScreen } from "../web/scope-actions.mjs";
import { FRAME_BYTES, WIDTH, HEIGHT } from "../web/lcd.mjs";

const signal = new AbortController().signal;
const config = { source: "usb", from: 10, to: 30_000_000, points: 3, spacing: "log",
  vpp: 1, offset: -0.5, wait: 0, averages: 2, refine: false };

async function fixture(mode, run) {
  const cwd = import.meta.dirname;
  const py = [resolve(cwd, "../local/plus/pylib"), process.env.PYTHONPATH].filter(Boolean);
  const child = spawn("python", ["-B", "-m", "plus.bench_fixture", mode], {
    cwd, windowsHide: true, timeout: 60000, stdio: ["pipe", "pipe", "inherit"],
    env: { ...process.env, PYTHONPATH: py.join(delimiter), PYTHONIOENCODING: "utf-8" }
  });
  const usb = await connectBridge(child);
  try {
    await run(usb);
  } finally {
    // Fixture checks STOP and restored settings before acknowledging EOF via exit 0.
    await usb.finish();
  }
}

await fixture("passive", async usb => {
  const link = await connectBode(usb);
  try {
    const data = await link.table(signal);
    assert.equal(data.rows, 501);
    assert.equal(data.points.length, 501);
    assert.equal(data.points[176].code, 7);
    assert.equal(data.points[176].gain, 176 / 64 - 7);
    assert.equal(data.points[176].phase, null);
    for (const i of [0, 340, 341, 342, 500]) {
      assert.equal(data.points[i].gain, i / 64 - 7);
      assert.equal(data.points[i].phase, i - 250);
    }
    const timing = {};
    await readFrameData(link.display, "lossless", { signal, timing, preparationOnly: true });
    const lossless = await readFrameData(link.display, "lossless", { signal, nextUpdate: true });
    const raw = await readFrameData(link.display, "bulk", { signal, nextUpdate: true });
    assert.equal(timing.device.uiIntervalMs, 15);
    assert.equal(lossless.compressed, true);
    assert.ok(lossless.wireBytes < FRAME_BYTES);
    assert.equal(raw.wireBytes, FRAME_BYTES);
    assert.equal(raw.grid,true);
    assert.equal(lossless.grid,true);
    assert.ok(isScopeScreen(raw.pixels,raw.grid));
    assert.ok(isScopeScreen(raw.pixels)); // legacy client and current readout shade
    assert.ok(!isScopeScreen(raw.pixels,false)); // same frame viewed from the BMP gallery
    assert.deepEqual(lossless.pixels, raw.pixels);
    const png = framePng(raw.pixels);
    assert.equal(png.subarray(0, 8).toString("hex"), "89504e470d0a1a0a");
    assert.equal(png.readUInt32BE(16), WIDTH);
    assert.equal(png.readUInt32BE(20), HEIGHT);
    await assert.rejects(control(link.display, 0x51, 1000, 64), /--drive/);
    console.log("ARM table 501 rows, RGB565 lossless/raw bytes", lossless.wireBytes, raw.wireBytes);
  } finally {
    await link.close();
  }
});

function checkPoint(p, ratio = 0.5, phase = -30) {
  assert.equal(p.code, 0);
  for (const [field, expected, tolerance] of [
    ["measuredHz", p.hz, p.hz * 1e-4],
    ["gain", 20 * Math.log10(ratio), 0.005], ["phase", phase, 0.03],
    ["vpp1", 1, 0.0005], ["vpp2", ratio, 0.0005],
    ["dc1", -0.5, 0.0005], ["dc2", -0.5 * ratio, 0.0005]
  ]) {
    assert.ok(Number.isFinite(p[field]) && Math.abs(p[field] - expected) < tolerance,
      JSON.stringify({ hz: p.hz, field, got: p[field], expected, tolerance }));
  }
}

await fixture("sweep", async usb => {
  const link = await connectBode(usb);
  try {
    const pair = await link.capture(1000, config, false, signal);
    assert.ok(pair.boxcar > 1);
    checkPoint(analyzeCapture(pair, 1000));
    const points = await runSweep(link, config, { signal });
    assert.equal(points.length, config.points);
    assert.equal(points[0].hz, config.from);
    assert.equal(points.at(-1).hz, config.to);
    for (const point of points) {
      assert.equal(point.count, config.averages);
      checkPoint(point);
    }
    console.log("ARM sweep, 10x probes, 1 Vpp, -500 mV, gain 0.5, phase -30 degrees, AVG 2 OK");
  } finally {
    await link.close();
  }
});

await fixture("eof", async usb => {
  const link = await connectBode(usb);
  const pair = await link.capture(1000, config, false, signal);
  assert.deepEqual(pair.ch1, pair.ch2);
  checkPoint(analyzeCapture(pair, 1000), 1, 0);
  // Deliberately omit link.close(). Closing the pipe must trigger STOP in Python.
});

await fixture("foreign", async usb => {
  const display = await openScope(usb.device);
  const current = () => control(display, 0x50, 0, 64);
  const before = await current();
  assert.equal(before.getUint8(4), 2);
  await assert.rejects(control(display, 0x57, 0, 64), /чужой/);
  assert.deepEqual(await current(), before);
  await usb.device.close();
});
console.log("ARM CH1 = CH2 on shared GEN, STOP on EOF, foreign sweep retained OK");

// Exercise the documented Windows example and a cancellation arriving right
// after START. Both use the CLI's actual filesystem and connection cleanup.
const build = resolve(import.meta.dirname, "../build");
const root = mkdtempSync(join(build, "bench-test-"));
try {
  await fixture("pulse", async usb => {
    const out = join(root, "pulse");
    const options = parse(["pulse", "--out", out, "--hz", "1000", "--frames", "4", "--pairs"]);
    await execute(options, signal, async cfg => {
      assert.equal(cfg.source, "external");
      assert.equal(cfg.rawSamples, true);
      return usb;
    });
    const result = JSON.parse(readFileSync(join(out, "result.json")));
    assert.deepEqual([result.valid, result.captures, result.savedPairs], [4, 4, 4]);
    for (const p of result.points) {
      assert.equal(p.rate, 2375000);
      assert.equal(p.boxcar, 1);
      assert.ok(Math.abs(p.phase_deg + 90) < 0.15);
      assert.ok(Math.abs(p.ch1.hz - 1000) < .001 && Math.abs(p.ch2.hz - 1000) < .001);
      assert.ok(Math.abs(p.ch1.duty - 25) < 0.05 && Math.abs(p.ch2.duty - 75) < 0.05);
    }
    assert.ok(!existsSync(join(out, "profile.json")) && !existsSync(join(out, "reference.json")));
    assert.match(readFileSync(join(out, "pulse.csv"), "utf8"), /CH2_duty/);
    assert.match(readFileSync(join(out, "wave.csv"), "utf8"), /Sample_rate_Hz=2375000/);
    assert.equal(usb.device.opened, false);
    console.log("ARM raw pulse, -90 degrees, 25/75 %, manual GEN unchanged OK");
  });
  await fixture("external", async usb => {
    const out = join(root, "external");
    const options = parse(["external", "--out", out, "--hz", "1000", "--avg", "4", "--pairs"]);
    await execute(options, signal, async cfg => {
      assert.equal(cfg.source, "external");
      return usb;
    });
    const result = JSON.parse(readFileSync(join(out, "result.json")));
    assert.deepEqual([result.valid, result.captures, result.savedPairs], [1, 4, 4]);
    checkPoint(result.points[0]);
    assert.ok(!existsSync(join(out, "profile.json")));
    assert.match(readFileSync(join(out, "sweep.csv"), "utf8"), /Source=external; external_input/);
    const ref = JSON.parse(readFileSync(join(out, "reference.json")));
    assert.equal(ref.config, null);
    assert.equal(ref.source, "external");
    assert.equal(usb.device.opened, false);
    console.log("ARM external input 1 kHz, -30 degrees, unchanged manual GEN OK");
  });
  for (const mode of ["cli", "cancel"]) await fixture(mode, async usb => {
    const out = join(root, mode);
    const options = parse(["sweep", "--out", out, "--from", "10", "--to", "100000", "--points", "17",
      "--avg", "4", "--wait-ms", "80", "--vpp-mv", "600", "--offset-mv", "400", "--pairs"]);
    const controller = new AbortController();
    const transfer = usb.device.controlTransferIn.bind(usb.device);
    usb.device.controlTransferIn = async (setup, n) => {
      const reply = await transfer(setup, n);
      if (mode === "cancel" && setup.request === 0x54) controller.abort();
      return reply;
    };
    const run = execute(options, controller.signal, async () => usb);
    if (mode === "cancel") {
      await assert.rejects(run, { name: "AbortError" });
      assert.ok(!existsSync(join(out, "reference.json")));
      assert.ok(!existsSync(join(out, "after.png")));
    } else {
      await run;
      const result = JSON.parse(readFileSync(join(out, "result.json")));
      assert.equal(result.config.partial, false);
      assert.deepEqual([result.valid, result.captures, result.savedPairs], [17, 68, 68]);
      for (const p of result.points) {
        assert.ok(Math.abs(p.gain) < 0.005 && Math.abs(p.phase) < 0.03);
        assert.ok(Math.abs(p.dc1 - 0.4) < 0.0005 && Math.abs(p.vpp1 - 0.6) < 0.0005);
      }
      const archive = gunzipSync(readFileSync(join(out, "sweep-pairs.gz"))).toString().trim().split("\n");
      assert.equal(archive.length, 68);
      assert.equal(JSON.parse(archive.at(-1)).hz, 100000);
      for (const name of ["before.png", "after.png", "profile.json", "sweep.csv", "reference.json"])
        assert.ok(existsSync(join(out, name)));
    }
    assert.equal(usb.device.opened, false);
  });
} finally {
  assert.equal(dirname(root), build);
  rmSync(root, { recursive: true, force: true });
}
console.log("ARM CLI 17 points, AVG 4, 68 gzip members, cancel after START OK");
