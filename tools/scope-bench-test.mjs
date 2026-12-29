// No physical USB or disk sharing. All outputs live under a fresh test directory.
import test from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { EventEmitter } from "node:events";
import { PassThrough } from "node:stream";
import { crc32, gunzipSync, inflateSync } from "node:zlib";
import fs, { existsSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { execute, parse, measure } from "./scope-bench.mjs";
import { asDevice, connectBridge, framePng } from "./bench-link.mjs";
import { decodeProfile, decodeReference } from "../web/bode-files.mjs";
import { simulation } from "../web/bode-session.mjs";
import { deepExample } from "../web/fpga-deep-demo.mjs";
import { decodeArchive } from "../web/fpga-data.mjs";
import { measureIdleCadence, openScope } from "../web/usb-display.mjs";
import { FRAME_BYTES, WIDTH, HEIGHT } from "../web/lcd.mjs";

const hello = ["DPOS350P Screen Snapshot", "120110020000004009120100020101020001",
  "0902190001010080320904000001ff46010007058102000200", "464453530401fe0358020010a0b61200"];
const args = "sweep --out trial --from 10 --to 30000000 --points 21 --vpp-mv 500 --offset-mv=-200";

function folder(t) {
  const parent = mkdtempSync(join(tmpdir(), "dpos-bench-"));
  t.after(() => rmSync(parent, { recursive: true, force: true }));
  return join(parent, "records");
}

test("idle FPS uses host time across ARM counter wrap, slow ticks and late polls", async t => {
  let now = 0, late = 0;
  t.mock.method(performance, "now", () => now);
  t.mock.method(globalThis, "setTimeout", (fn, delay) => {
    if (delay < 5000) {
      now += delay + late;
      queueMicrotask(fn);
    }
  });
  async function measure(ticks, frames) {
    let calls = 0;
    const device = {
      async controlTransferIn({ request, value }, size) {
        assert.deepEqual([request, value, size], [0x49, 0, 8]);
        const data = new DataView(new ArrayBuffer(8));
        data.setUint32(0, 0xffffff00 + (calls ? ticks : 0), true);
        data.setUint32(4, 0xfffffff0 + (calls ? frames : 0), true);
        now += calls++ ? 6 : 2;
        return { status: "ok", data };
      }
    };
    const result = await measureIdleCadence({ device });
    assert.equal(calls, 2);
    return result;
  }
  const a = await measure(1293, 31);
  assert.equal(a.elapsedMs, 1504);
  assert.equal(a.usbUncertaintyMs, 4);
  assert.equal(a.deviceElapsedMs, 1293);
  assert.equal(a.fps, 31 * 1000 / 1504);
  assert.ok(Math.abs(a.clockDeltaPct + 14.029255) < .000001);
  late = 271;
  assert.equal((await measure(1500, 31)).fps, 31 * 1000 / 1775);
  assert.equal((await measure(0, 0)).fps, null);
  assert.equal((await measure(0, 32)).clockDeltaPct, null);
  await assert.rejects(measure(1, -1), /restarted/);
});

test("no implicit output, amplitude, range, drive offset, ambiguous or invalid switches", () => {
  for (const bad of ["", "frame", "abc --out a", "frame --out a --pairs", "speed --out a --frames 481",
    "speed --out a --frames 0", "table --out a --vpp-mv 100", args + " --points 3", args + " --avg 3",
    args + " --unknown", args + " --wait-ms 60001", args.replace("500", "5000").replace("-200", "-501"),
    args.replace("30000000", "30000001"), args.replace("10 ", "9 "), args.replace("21", "1"),
    args.replace(" 500 ", " 1e3 "), args.replace(" --offset-mv=-200", ""), args.replace(" --from 10", ""),
    args.replace(" --vpp-mv 500", ""), args.replace(" --points 21", ""), args.replace(" --to 30000000", "")])
    assert.throws(() => parse(bad.split(" ")), bad);
  const c = parse((args + " --avg auto --linear --pairs").split(" "));
  assert.equal(c.config.source, "usb");
  assert.equal(c.config.spacing, "linear");
  assert.equal(c.config.averages, "auto");
  assert.equal(c.config.vpp, .5);
  assert.equal(c.config.offset, -.2);
  assert(c.pairs);
});

test("external capture requires one input frequency and accepts no generator settings", () => {
  const cmd = "external --out capture --hz 1000";
  for (const bad of ["external --out capture", "external --out capture --hz 9",
    "external --out capture --hz 30000001", ...["--avg 3", "--vpp-mv 500", "--offset-mv 0",
      "--wait-ms 60001", "--wait-ms=-1", "--linear", "--from 10", "--to 1000", "--hz 1000"]
        .map(arg => cmd + " " + arg)]) assert.throws(() => parse(bad.split(" ")), bad);
  const c = parse((cmd + " --pairs --avg auto").split(" "));
  assert.equal(c.pairs, true);
  assert.deepEqual(c.config, { source: "external", external: true, from: 1000,
    to: 1000, averages: "auto", wait: 80, refine: false });
});

test("Windows WebUSB facade rejects wrong descriptors, only requests the specified endpoints", async () => {
  for (const i of [0, 1, 2, 3]) {
    const bad = hello.slice();
    bad[i] += "00";
    assert.throws(() => asDevice(bad, assert.fail));
  }
  const seen = [];
  const device = asDevice(hello, async (...request) => {
    seen.push(request);
    const data = Buffer.from(hello[3], "hex");
    return { status: "ok", data: new DataView(data.buffer, data.byteOffset, data.length) };
  });
  const display = await openScope(device);
  assert.equal(display.bulkEndpoint, 1);
  assert(display.lossless);
  assert.throws(() => device.transferIn(2, 16));
  await device.transferIn(1, 16);
  await device.close();
  assert.throws(() => device.transferIn(1, 16));
  assert.deepEqual(seen, [[64, 0, 16], [-1, 0, 16]]);
});

test("RGB565 screen PNG has valid CRC, colour order, pitch and dimensions", () => {
  const pixels = Buffer.alloc(FRAME_BYTES);
  pixels.writeUInt16LE(0xf800, 0);
  pixels.writeUInt16LE(0x07e0, WIDTH * 2);
  pixels.writeUInt16LE(0x001f, FRAME_BYTES - 2);
  const png = framePng(pixels);
  assert.equal(png.subarray(0, 8).toString("hex"), "89504e470d0a1a0a");
  for (let i = 8; i < png.length;) {
    const end = i + png.readUInt32BE(i) + 8;
    assert.equal(png.readUInt32BE(end), crc32(png.subarray(i + 4, end)));
    i = end + 4;
  }
  assert.equal(png.readUInt32BE(16), WIDTH);
  assert.equal(png.readUInt32BE(20), HEIGHT);
  const raw = inflateSync(png.subarray(41, 41 + png.readUInt32BE(33)));
  assert.equal(raw.length, HEIGHT * (4 * WIDTH + 1));
  assert.equal(raw.readUInt32BE(1), 0xff0000ff);
  assert.equal(raw.readUInt32BE(4 * WIDTH + 2), 0x00ff00ff);
  assert.equal(raw.readUInt32BE(raw.length - 4), 0x0000ffff);
});

test("synthetic 1 kHz LPF exports round-trippable profiles, samples and diagnostics without USB", async t => {
  const out = folder(t), options = parse(["demo", "--out", out, "--avg", "2", "--pairs"]);
  const signal = new AbortController().signal;
  await execute(options, signal, assert.fail);
  const read = name => readFileSync(join(out, name), "utf8");
  const result = JSON.parse(read("result.json"));
  assert.equal(result.captures, 34);
  assert.equal(result.valid, 17);
  assert.equal(decodeProfile(read("profile.json")).offset, .4);
  const ref = decodeReference(read("reference.json"));
  assert.equal(ref.points.length, 17);
  assert.equal(ref.points[8].hz, 1000);
  assert(Math.abs(ref.points[8].gain + 3.0103) < .001);
  assert(Math.abs(ref.points[8].phase + 45) < .01);
  const csv = read("sweep.csv");
  assert.match(csv, /Source=demo; SIMULATED/);
  assert.match(csv, /Group_delay_s/);
  const raw = gunzipSync(readFileSync(join(out, "sweep-pairs.gz"))).toString().trim().split("\n").map(v => JSON.parse(v));
  assert.equal(raw.length, result.captures);
  assert.equal(raw.at(-1).ch2.length, 1024);
  await assert.rejects(execute(options, signal, assert.fail), { code: "EEXIST" });
  assert.equal(read("sweep.csv"), csv);
});

test("passive table fetch never starts or stops a generator and marks missing readings", async t => {
  const out = folder(t), requests = [];
  let closed = false;
  const device = asDevice(hello, async (request, value, length) => {
    requests.push(request);
    const bytes = Buffer.alloc(length);
    if (request === 0x40) Buffer.from(hello[3], "hex").copy(bytes);
    else if (request === 0x5a)
      [0x37544244, 1, 2, 10, 1000, 1000].forEach((v, i) => bytes.writeUInt32LE(v, 4 * i));
    else if (request === 0x5b) {
      bytes.writeDoubleLE(-.01);
      bytes.writeInt32LE(-5, 8);
      bytes.writeInt32LE(-32768, 20);
    } else assert.fail(request);
    return { status: "ok", data: new DataView(bytes.buffer, bytes.byteOffset, bytes.length) };
  });
  const connect = async config => {
    assert.equal(config, undefined);
    return { device, finish() { closed = true; } };
  };
  await execute(parse(["table", "--out", out]), new AbortController().signal, connect);
  assert(closed && !device.opened);
  assert.deepEqual(requests, [0x40, 0x5a, 0x5b, 0x5a]);
  const data = decodeReference(readFileSync(join(out, "reference.json"), "utf8"));
  assert.equal(data.points[0].phase, -5);
  assert.notEqual(data.points[1].code, 0);
  assert.equal(data.points[1].gain, null);
  assert(!existsSync(join(out, "profile.json")));
});

test("segments accepts only its passive options", () => {
  for (const arg of ["--pairs", "--vpp-mv 500", "--offset-mv 0", "--hz 1000", "--frames 1", "--avg 2",
    "--points 2", "--from 10", "--to 100", "--wait-ms 0", "--preview --preview", "--preview=true"])
    assert.throws(() => parse(["segments", "--out", "records", ...arg.split(" ")]), arg);
  assert.throws(() => parse(["segments", "--preview"]));
  assert.throws(() => parse([...args.split(" "), "--preview"]));
});

// A pinned DSE1 with 24 banks, one sticky alias and 23 physical chunks.
// This device accepts only passive EP0 reads and one LCD transfer.
function segmentLink(t, mutate, history) {
  const data = Uint8Array.from(inflateSync(Buffer.from(deepExample, "base64")));
  const { h, mod, saved } = decodeArchive(data.buffer);
  const base = 1056 + 1072 * (h.captured + 1);
  const out = folder(t), controller = new AbortController(), calls = [];
  let finished = 0;
  const device = asDevice(hello, async (op, value, size) => {
    calls.push(op === 0x60 ? value : op);
    const b = Buffer.alloc(size + 8).subarray(4, size + 4);
    if (op === 0x60) {
      if (value === 5) {
        assert.equal(size, 80);
        b.write("DHC3");
      } else if (value >= 768) {
        assert.ok(history);
        assert.equal(value, 768);
        assert.equal(h.samples, 952);
        assert.equal(size, 4096);
        // A distinct older CH2 with every sample shifted by one Q6 unit.
        b.write("DBC1");
        b.writeUInt32LE(history.sequence, 4);
        b.writeUInt32LE(history.frame, 8);
        b.writeUInt16LE(value, 12);
        b.writeUInt16LE(2 * h.samples, 14);
        saved.full.channels.forEach((row, k) =>
          row.forEach((q, i) => b.writeUInt16LE(q + k, 16 + 2 * (i + k * h.samples))));
      } else if (value >= 512) {
        assert.equal(size, 4096);
        const start = base + (value - 512) * 4080;
        assert.ok(start < data.length);
        const part = data.subarray(start, start + 4080);
        b.write("DBC1");
        b.writeUInt32LE(h.sequence, 4);
        b.writeUInt32LE(h.frame, 8);
        b.writeUInt16LE(value, 12);
        b.writeUInt16LE(part.length / 2, 14);
        b.set(part, 16);
      } else {
        const offsets = { 2: 16, 3: 160, 4: base - 1072 };
        assert.ok(value in offsets || (value >= 256 && value < 256 + h.captured));
        assert.equal(size, value === 2 ? 144 : value === 3 ? 896 : 1072);
        const start = offsets[value] ?? 1056 + (value - 256) * 1072;
        b.set(data.subarray(start, start + size));
        if (history && (value === 3 || value === 4)) {
          const pos = value === 3 ? 112 : 4;
          b.writeUInt32LE(history.sequence, pos);
          b.writeUInt32LE(history.frame, pos + 4);
          if (value === 4) {
            for (const pos of [22, 26]) b.writeUInt16LE(b.readUInt16LE(pos) + 1, pos);
            for (let j = 560; j < 1072; j += 2) b.writeUInt16LE(b.readUInt16LE(j) + 1, j);
          }
        }
      }
    } else {
      const expected = { 0x40: [0, 16], 0x46: [0, 4], 0x47: [11, 8], 0x45: [11, 4],
        "-1": [0, FRAME_BYTES], 0x44: [11, 4] };
      assert.deepEqual([value, size], expected[op], "unexpected USB request " + op);
      if (op === 0x40) Buffer.from(hello[3], "hex").copy(b);
      if (op === 0x46 || op === 0x45) b.set([11, 2, 3, 12]);
      if (op === 0x47) { b[0] = 11; b.writeUInt32LE(FRAME_BYTES, 4); }
      if (op === 0x44) b.set([11, 0, 3, 0]);
    }
    mutate?.(op, value, b, controller);
    return { status: "ok", data: new DataView(b.buffer, b.byteOffset, b.length) };
  });
  const connect = async config => {
    assert.deepEqual(config, { source: "segments" });
    return { device, finish() { finished++; } };
  };
  t.after(() => { assert.equal(finished, 1); assert.equal(device.opened, false); });
  const run = (...flags) => execute(parse(["segments", "--out", out, ...flags]), controller.signal, connect);
  const read = name => readFileSync(join(out, name));
  return { run, out, read, calls, h, mod, saved, base, data };
}

for (const mode of ["full", "preview", "inactive"]) {
  test("segments reads one pinned page, module, diagnostics and LCD without GEN · " + mode, async t => {
    const full = mode === "full";
    const { run, out, read, calls, h, mod, saved, base, data } = segmentLink(t, (op, id, b) => {
      if (mode === "inactive" && op === 0x60 && id === 3) b[67] &= ~1;
    });
    await run(...(mode === "preview" ? ["--preview"] : []));
    assert.deepEqual(calls, [0x40, 3, 2, ...Array.from({ length: 24 }, (_, i) => 256 + i), 4,
      ...Array.from({ length: full ? 23 : 0 }, (_, i) => 512 + i), 5, 0x46, 0x47, 0x45, -1, 0x44]);
    const files = ["capture.fse", "segments.csv", "result.json", "screen.png"];
    if (full) files.push("samples.csv");
    assert.deepEqual(fs.readdirSync(out).sort(), files.sort());
    const bytes = Uint8Array.from(read("capture.fse")), capture = decodeArchive(bytes.buffer);
    assert.equal(capture.deep, full);
    assert.equal(capture.synthetic, false);
    assert.equal(capture.h.active, mode !== "inactive");
    assert.deepEqual(bytes.subarray(1056), data.subarray(1056, full ? data.length : base));
    const result = JSON.parse(read("result.json"));
    assert.equal(result.format, full ? "FSE2" : "FSE1");
    assert.deepEqual(result.events, capture.h);
    assert.deepEqual(result.module, mod);
    assert.equal(result.health.lost, 0);
    assert.equal(result.health.lanes.length, 8);
    assert.deepEqual(read("screen.png"), framePng(Buffer.alloc(FRAME_BYTES)));
    const banks = read("segments.csv").toString().trim().split(/\r?\n/);
    assert.equal(banks.length, h.captured + 1);
    assert.equal(+banks[4].split(",")[17], 1);
    if (!full) {
      assert.equal(result.samples, undefined);
      assert.equal(result.savedSamples, undefined);
      return assert.equal(result.sampleFiles, undefined);
    }
    assert.deepEqual(result.samples, { segment: 4, saved: true, frame: h.frame, sequence: h.sequence });
    assert.deepEqual(result.savedSamples, result.samples);
    assert.deepEqual(result.sampleFiles, { current: "samples.csv", saved: "samples.csv" });
    const samples = read("samples.csv").toString().trim().split(/\r?\n/);
    assert.equal(samples.length, h.samples + 1);
    for (const j of [0, 476, 951]) {
      const row = samples[j + 1].split(",").map(Number);
      assert.deepEqual(row.slice(0, 7), [0, h.sequence, h.frame, 4, 1, h.rate, j]);
      assert.equal(row[7], j * 1e9 / h.rate);
      assert.deepEqual(row.slice(8, 10), saved.full.channels.map(ch => ch[j]));
    }
  });
}

test("segments separates an earlier series minimum even if one counter still matches", async t => {
  const lines = [];
  t.mock.method(console, "log", message => lines.push(message));
  for (const history of [{ sequence: 0xffffffff, frame: 126 }, { sequence: 1, frame: 126 },
                         { sequence: 0xffffffff, frame: 127 }]) {
    lines.length = 0;
    const { run, read, h, calls, saved } = segmentLink(t, undefined, history);
    await run();
    assert.equal(calls.filter(v => v === 768).length, 1);
    const result = JSON.parse(read("result.json"));
    assert.deepEqual(result.sampleFiles, { current: "samples.csv", saved: "saved.csv" });
    assert.deepEqual(result.samples, { segment: 4, saved: false, frame: h.frame, sequence: h.sequence });
    assert.deepEqual(result.savedSamples, { segment: 4, saved: true, ...history });
    const capture = decodeArchive(Uint8Array.from(read("capture.fse")).buffer);
    for (const [file, info] of [["samples.csv", result.samples], ["saved.csv", result.savedSamples]]) {
      assert.ok(lines.some(s => s.startsWith(file) && s.includes("кадр " + info.frame + " ·") &&
        s.includes("последовательность " + info.sequence + " · S4")));
      const rows = read(file).toString().trim().split(/\r?\n/);
      assert.equal(rows.length, h.samples + 1);
      for (const j of [0, 476, 951]) {
        const row = rows[j + 1].split(",").map(Number);
        assert.deepEqual(row.slice(0, 7), [0, info.sequence, info.frame, 4, +info.saved, h.rate, j]);
        assert.equal(row[7], j * 1e9 / h.rate);
        assert.equal(row[9], saved.full.channels[1][j] + +info.saved);
        const trace = info.saved ? capture.saved : capture.traces[h.best];
        assert.deepEqual(row.slice(8, 10), trace.full.channels.map(ch => ch[j]));
      }
    }
  }
});

test("segments without a series minimum still exports the current bank", async t => {
  const { run, read, calls, out, h } = segmentLink(t, (op, id, b) => {
    if (op !== 0x60) return;
    if (id === 3) {
      b.writeUInt32LE(1, 20); // no pulse shorter than 1 ns
      b.writeUInt32LE(0, 84);
      b.fill(0, 108, 126);
      b[124] = 255;
      b.writeUInt16LE(0, 128 + h.best * 32 + 14);
    } else if (id === 256 + h.best) b.writeUInt16LE(0, 16 + 14);
  });
  await run();
  assert.ok(!calls.includes(4));
  const r = JSON.parse(read("result.json"));
  assert.deepEqual(r.sampleFiles, { current: "samples.csv", saved: null });
  assert.equal(r.savedSamples, null);
  assert.equal(r.samples.saved, false);
  assert.equal(r.samples.segment, h.best + 1);
  assert.ok(!existsSync(join(out, "saved.csv")));
});

test("segments refuses a changed DBC1 frame or cancellation without saving a partial record", async t => {
  for (const abort of [false, true]) {
    const { run, out, calls } = segmentLink(t, (op, value, b, controller) => {
      if (op === 0x60 && value === 515) {
        if (abort) controller.abort();
        else b[8] ^= 1;
      }
    });
    await assert.rejects(run(), abort ? { name: "AbortError" } : /DBC1/);
    assert.equal(calls.at(-1), 515);
    assert.deepEqual(fs.readdirSync(out), []);
  }
});

test("segments handles an empty DSE1 without requesting nonexistent preview or physical data", async t => {
  const { run, out, read, calls } = segmentLink(t, (op, value, b) => {
    if (op === 0x60 && value === 3) {
      b.fill(0, 4);
      b[71] = b[124] = 255;
    }
  });
  await run();
  assert.deepEqual(calls, [0x40, 3, 2, 5, 0x46, 0x47, 0x45, -1, 0x44]);
  const capture = decodeArchive(Uint8Array.from(read("capture.fse")).buffer);
  assert.equal(capture.deep, false);
  assert.equal(capture.h.ready, false);
  assert.equal(capture.traces.length, 0);
  assert.equal(read("segments.csv").toString().trim().split(/\r?\n/).length, 1);
  assert.equal(existsSync(join(out, "samples.csv")), false);
});

test("segments keeps a complete capture on bad diagnostics or LCD cancellation and releases the token", async t => {
  for (const abort of [false, true]) {
    const { run, out, calls, read } = segmentLink(t, (op, value, b, controller) => {
      if (!abort && op === 0x60 && value === 5) b[0] = 0;
      if (abort && op === -1) controller.abort();
    });
    await assert.rejects(run(), abort ? { name: "AbortError" } : /DHC3/);
    if (abort) assert.deepEqual(calls.slice(-6), [5, 0x46, 0x47, 0x45, -1, 0x44]);
    else assert.equal(calls.at(-1), 5);
    assert.equal(decodeArchive(Uint8Array.from(read("capture.fse")).buffer).deep, true);
    assert.equal(existsSync(join(out, "result.json")), abort);
    assert.equal(existsSync(join(out, "screen.png")), false);
  }
});

test("interruption stops once and flags all partial output, no reference is saved", async () => {
  const controller = new AbortController(), files = new Map();
  let stopped = 0;
  const partial = { ...simulation("low"), stop() { stopped++; } };
  const capture = partial.capture;
  partial.capture = async (...args) => {
    if (args[0] !== 10) controller.abort();
    return capture(...args);
  };
  await assert.rejects(measure(partial, parse(["demo", "--out", "unused"]),
    (name, data) => files.set(name, data), controller.signal), { name: "AbortError" });
  assert.equal(stopped, 1);
  assert.equal(JSON.parse(files.get("result.json")).config.partial, true);
  assert.match(files.get("sweep.csv"), /Partial_sweep=true/);
  assert(!files.has("reference.json"));
});

function fakeChild({ silent = false, hung = false, error = false } = {}) {
  const child = Object.assign(new EventEmitter(), { stdin: new PassThrough(), stdout: new PassThrough(),
    killed: 0, ended: 0, sent: [] });
  const end = code => {
    child.stdout.end();
    child.emit("close", code);
  };
  child.kill = () => { child.killed++; end(null); };
  child.stdin.on("end", () => { child.ended++; if (!hung) end(0); });
  child.stdin.on("data", line => {
    child.sent.push(JSON.parse(line.toString()));
    if (error) setImmediate(() => child.stdin.emit("error", new Error("broken pipe")));
  });
  if (!silent) child.stdout.write(JSON.stringify(hello) + "\n");
  return child;
}

test("startup timeout, stuck response and broken pipe close stdin without hanging or reusing a reply", async () => {
  const idle = fakeChild({ silent: true });
  await assert.rejects(connectBridge(idle, { startupMs: 25 }), /Нет ответа/);
  assert.equal(idle.ended, 1);
  for (const error of [false, true]) {
    const child = fakeChild({ error });
    const usb = await connectBridge(child, { replyMs: 50 });
    await assert.rejects(openScope(usb.device), error ? /broken pipe/ : /Нет ответа/);
    await assert.rejects(openScope(usb.device));
    assert.deepEqual(child.sent, [[0x40, 0, 16]]);
    await Promise.all([usb.finish(), usb.finish()]);
    assert.equal(child.ended, 1);
    assert.equal(child.killed, 0);
    await assert.rejects(openScope(usb.device), /закрывается/);
  }
});

test("a hung helper is terminated only after EOF and a bounded cleanup window", async () => {
  const child = fakeChild({ hung: true });
  const usb = await connectBridge(child, { shutdownMs: 30 });
  await assert.rejects(usb.finish(), /не подтверждена.*GEN/);
  assert.equal(child.ended, 1);
  assert.equal(child.killed, 1);
});

test("CLI refuses another active sweep before STOP, releases even a partially opened interface", async t => {
  for (const phase of [1, 2, 3, 4, "badInfo"]) {
    const trace = [];
    const device = asDevice(hello, async (op, value, size) => {
      trace.push(op);
      const b = Buffer.alloc(size);
      if (op === 0x40 && phase !== "badInfo") Buffer.from(hello[3], "hex").copy(b);
      else if (op === 0x50) {
        b.write("DPB7");
        b[4] = phase;
        b[6] = 77;
      }
      return { status: "ok", data: new DataView(b.buffer, b.byteOffset, b.length) };
    });
    let finished = 0;
    const connect = async () => ({ device, requestDevice: async () => device, finish() { finished++; } });
    const options = { ...parse(args.split(" ")), out: folder(t) };
    await assert.rejects(execute(options, new AbortController().signal, connect),
      phase === "badInfo" ? /display format/ : /другой проход/);
    assert.deepEqual(trace, phase === "badInfo" ? [0x40] : [0x40, 0x50]);
    assert.ok(!device.opened && finished === 1);
    assert.deepEqual(fs.readdirSync(options.out), []);
  }
});

test("cancel while connecting sends no commands and closes the helper", async t => {
  const controller = new AbortController();
  let finished = 0;
  const connect = async () => {
    controller.abort();
    return { device: asDevice(hello, assert.fail), finish() { finished++; } };
  };
  const options = { ...parse(args.split(" ")), out: folder(t) };
  await assert.rejects(execute(options, controller.signal, connect), { name: "AbortError" });
  assert.equal(finished, 1);
});

test("a partial disk write preserves earlier gzip members and stops the source exactly once", async t => {
  const out = folder(t), saved = new Map(), original = fs.writeFileSync;
  fs.mkdirSync(out);
  let writes = 0, stopped = 0, fd;
  t.mock.method(fs, "writeFileSync", (target, bytes, ...rest) => {
    if (typeof target === "number" && ++writes === 2) {
      fd = target;
      original(fd, bytes.subarray(0, 7));
      throw Object.assign(new Error("disk full"), { code: "ENOSPC" });
    }
    return original(target, bytes, ...rest);
  });
  const source = { ...simulation("low"), stop() { stopped++; } };
  const options = parse(["demo", "--out", out, "--pairs"]);
  await assert.rejects(measure(source, options, (name, data) => saved.set(name, data),
    new AbortController().signal), { code: "ENOSPC" });
  assert.equal(stopped, 1);
  assert.throws(() => fs.fstatSync(fd), { code: "EBADF" });
  const pair = JSON.parse(gunzipSync(readFileSync(join(out, "sweep-pairs.gz"))));
  assert.equal(pair.hz, 10);
  const result = JSON.parse(saved.get("result.json"));
  assert.equal(result.config.partial, true);
  assert.deepEqual([result.captures, result.savedPairs], [2, 1]);
  assert.ok(!saved.has("reference.json"));
});

test("file collision cannot replace any previous archive or start capture", async t => {
  const out = folder(t);
  fs.mkdirSync(out);
  const file = join(out, "sweep-pairs.gz");
  fs.writeFileSync(file, "previous run");
  await assert.rejects(measure({ capture: assert.fail, stop: assert.fail },
    parse(["demo", "--out", out, "--pairs"]), () => {}, new AbortController().signal), { code: "EEXIST" });
  assert.equal(readFileSync(file, "utf8"), "previous run");
});

test("a failed export cannot conceal an unconfirmed STOP", async () => {
  const source = { ...simulation("low"), stop() { throw new Error("STOP not confirmed"); } };
  const options = parse(["demo", "--out", "unused", "--points", "2"]);
  await assert.rejects(measure(source, options, name => {
    if (name === "result.json") throw new Error("export failed");
  }, new AbortController().signal), /STOP not confirmed\nexport failed/);
});

for (const [event, trigger, status] of [
  ["SIGINT", "process.emit('SIGINT')", 130],
  ["EPIPE", "process.stdout.emit('error',new Error('broken pipe'))", 1]
]) test("real CLI " + event + " handler exports partial data and exits " + status, t => {
  const out = folder(t);
  // Emit the same Node event on Windows without sending signals to a console
  // group, and without the nondeterminism of a wall-clock delay.
  const inject = "const print=console.log;console.log=(...a)=>{print(...a);" +
    "if(String(a[0]).startsWith('1/17 '))" + trigger + "}";
  const proc = spawnSync(process.execPath, ["--import", "data:text/javascript;base64," +
    Buffer.from(inject).toString("base64"), join(import.meta.dirname, "scope-bench.mjs"),
    "demo", "--out", out, "--pairs"], { windowsHide: true, timeout: 10000, encoding: "utf8" });
  assert.equal(proc.status, status, proc.stderr);
  assert.match(proc.stderr, status === 130 ? /прервано/ : /broken pipe/);
  const result = JSON.parse(readFileSync(join(out, "result.json"), "utf8"));
  assert.equal(result.config.partial, true);
  assert.equal(result.points.length, 1);
  assert.equal(JSON.parse(gunzipSync(readFileSync(join(out, "sweep-pairs.gz")))).hz, 10);
  assert.ok(!existsSync(join(out, "reference.json")));
});
