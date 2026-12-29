// All "devices" below are in memory or the local ARM emulator. Never open WinUSB.
import assert from "node:assert/strict";
import fs from "node:fs";
import { spawn } from "node:child_process";
import { randomBytes } from "node:crypto";
import { tmpdir } from "node:os";
import { delimiter, dirname, join, resolve } from "node:path";
import { crc32, deflateRawSync, inflateRawSync } from "node:zlib";
import { asDevice, connectBridge, framePng } from "./bench-link.mjs";
import { FRAME_BYTES, HEIGHT, WIDTH } from "../web/lcd.mjs";
import { execute, parse } from "./scope-record.mjs";

const parent = fs.realpathSync(tmpdir());
const dir = fs.mkdtempSync(join(parent, "dpos-record-"));
const p = (...args) => join(dir, ...args);
const noUsb = () => assert.fail("Unrequested USB connection");
const rows = path => fs.readFileSync(join(path, "frames.jsonl"), "utf8").trim().split("\n").map(JSON.parse);
const options = (name, ...args) => parse(["record", "--out", p(name), ...args]);
const png = (input, i, name) => parse(["png", "--in", input, "--frame", String(i), "--out", p(name)]);
const view = data => new DataView(data.buffer, data.byteOffset, data.byteLength);
const fdss = "464453530401fe0358020010a0b61200";
const hello = ["DPOS350P Screen Snapshot", "120110020000004009120100020101020001",
  "0902190001010080320904000001ff46010007058102000200", fdss];

function repeated(color) {
  const out = [];
  for (let n = FRAME_BYTES / 2; n > 0; n -= 128)
    out.push(127 + Math.min(n, 128), color & 255, color >>> 8);
  return Buffer.from(out);
}
const red = repeated(0xf800);
const rgb = Buffer.alloc(FRAME_BYTES, Buffer.from([0, 0xf8]));

function report(fields = [1, 150, 24, 21, 17, 17, 1250]) {
  const data = Buffer.alloc(32);
  data.write("DPA9");
  fields.forEach((v, i) => data.writeUInt32LE(v, 4 + 4 * i));
  return data;
}

function fixture({ frames = [red], state = () => 0, trigger = () => report(),
  pending = false, onRequest = () => {}, finish } = {}) {
  let number = -1, calls = 0, dpa = 0, token = 0;
  const trace = [];
  const device = asDevice(hello, async (op, value, length) => {
    trace.push([op, value, length]);
    onRequest(op);
    const data = Buffer.alloc(length);
    switch (op) {
    case 0x40:
      Buffer.from(fdss, "hex").copy(data);
      break;
    case 0x50:
      assert.equal(token, 0);
      data.write("DPB7");
      data[4] = state(number);
      break;
    case 0x60:
      assert.deepEqual([token, value, length], [0, 0, 32]);
      trigger(dpa++).copy(data);
      break;
    case 0x46:
      assert.equal(token, 0);
      assert.equal(value, number === -1 ? 0 : 1);
      token = ++number % 127 + 1;
      data.set([token, pending ? 1 : 2, 3, 3]);
      break;
    case 0x42:
      data.set([token, 1, 3, 3]);
      break;
    case 0x47: {
      const payload = frames[number % frames.length];
      data.set([token, +(payload.length !== FRAME_BYTES)]);
      data.writeUInt32LE(payload.length, 4);
      break;
    }
    case 0x45: data.set([token, 2, 3, 3]); break;
    case -1: {
      assert.ok(token);
      const payload = frames[number % frames.length];
      assert.equal(payload.length, length);
      payload.copy(data);
      break;
    }
    case 0x44:
      assert.equal(token, value);
      data.set([token, 0, 3, 0]);
      token = 0;
      break;
    default: assert.fail("Unexpected request " + op);
    }
    return { status: "ok", data: view(data) };
  });
  return {
    trace,
    count: op => trace.filter(q => q[0] === op).length,
    checked() {
      assert.equal(calls, 1);
      assert.equal(device.opened, false);
      assert.equal(token, 0);
    },
    connect: async (...args) => {
      assert.equal(args.length, 0);
      return { device, finish: async () => { ++calls; if (finish) await finish(); } };
    }
  };
}

async function localTests() {
  for (const bad of [[], ["--frames", "0"], ["--frames", "10001"], ["--max-mib", "4097"],
    ["--timeout-ms", "99"], ["--frames", "1.5"], ["--max-mib", "NaN"], ["--drive"],
    ["--png", "--png"], ["--out", "elsewhere"], ["--no-dpa9", "true"]]) {
    assert.throws(() => bad.length ? options("bad", ...bad) : parse(bad));
  }
  assert.throws(() => png(dir, -1, "bad.png"));
  assert.throws(() => png(dir, 1, "bad.txt"));
  const cancelled = new AbortController();
  cancelled.abort();
  await assert.rejects(execute(options("aborted"), cancelled.signal, noUsb), { name: "AbortError" });
  await assert.rejects(execute({ ...options("bad"), op: "drive" }, undefined, noUsb), /Неверные параметры/);
  fs.mkdirSync(p("taken"));
  await assert.rejects(execute(options("taken"), undefined, noUsb), /уже существует/);

  const opt = options("raw", "--frames", "4", "--max-mib", "8");
  const source = fixture({ frames: [red, rgb], trigger: n =>
    n === 1 ? report([]) : report([n === 2 ? 0xffffffff : 1, 45, 24, 24, 0, 24, 25000]) });
  const result = await execute(opt, undefined, source.connect);
  source.checked();
  assert.equal(result.frames, 4);
  assert.equal(source.count(0x60), 5); // one preflight plus four adjacent reads
  assert.equal(result.bytes, fs.readdirSync(opt.out).reduce((n, file) => n + fs.statSync(join(opt.out, file)).size, 0));
  const records = rows(opt.out);
  assert.deepEqual(records.map(r => r.dpa9?.sequence ?? null), [null, 0xffffffff, 1, 1]);
  assert.equal(records[0].dpa9_status, "empty");
  assert.deepEqual(records.map(r => r.rle), [true, false, true, false]);
  for (const r of records) {
    assert.ok(r.requested_ms <= r.host_elapsed_ms && r.host_elapsed_ms <= r.dpa9_host_ms);
    assert.ok(Number.isFinite(Date.parse(r.host_utc)));
    assert.deepEqual(inflateRawSync(fs.readFileSync(join(opt.out, r.file))), rgb);
  }
  const get = png(opt.out, 2, "red.png");
  await execute(get, undefined, noUsb);
  assert.deepEqual(fs.readFileSync(get.out), framePng(rgb));
  await assert.rejects(execute(get, undefined, noUsb), /уже существует/);
  await assert.rejects(execute(png(opt.out, 4, "absent.png"), undefined, noUsb), /Нет завершённой/);
  fs.appendFileSync(join(opt.out, "0002.zz"), "!");
  await assert.rejects(execute(png(opt.out, 2, "bad.png"), undefined, noUsb), /CRC32/);
  fs.writeFileSync(join(opt.out, "frames.jsonl"), JSON.stringify({ ...records[0], file: "../other" }) + "\n");
  await assert.rejects(execute(png(opt.out, 0, "bad.png"), undefined, noUsb), /имя кадра/);
  fs.writeFileSync(join(opt.out, "frames.jsonl"), JSON.stringify(records[0]));
  await assert.rejects(execute(png(opt.out, 0, "bad.png"), undefined, noUsb), /Нет завершённой/);
  for (const data of [deflateRawSync(Buffer.alloc(FRAME_BYTES + 2)), deflateRawSync(Buffer.alloc(2)),
    Buffer.concat([deflateRawSync(rgb), Buffer.alloc(1)])]) {
    const row = { ...records[0], bytes: data.length, crc32: crc32(data).toString(16).padStart(8, "0") };
    fs.writeFileSync(join(opt.out, row.file), data);
    fs.writeFileSync(join(opt.out, "frames.jsonl"), JSON.stringify(row) + "\n");
    await assert.rejects(execute(png(opt.out, 0, "bad.png"), undefined, noUsb));
  }
  assert.ok(!fs.existsSync(p("bad.png")));

  const direct = options("direct", "--png", "--no-dpa9", "--frames", "2");
  const old = fixture({ trigger: noUsb });
  await execute(direct, undefined, old.connect);
  old.checked();
  assert.equal(old.count(0x60), 0);
  assert.ok(rows(direct.out).every(r => r.dpa9_status === "off" && r.dpa9_host_ms === null));
  assert.deepEqual(fs.readFileSync(join(direct.out, "0001.png")), framePng(rgb));
  await execute(png(direct.out, 1, "copy.png"), undefined, noUsb);
  assert.deepEqual(fs.readFileSync(p("copy.png")), framePng(rgb));

  const limited = options("limit", "--frames", "3", "--max-mib", "1");
  const large = fixture({ frames: [red, randomBytes(FRAME_BYTES)] });
  const capped = await execute(limited, undefined, large.connect);
  large.checked();
  assert.ok(capped.limited && capped.frames === 1 && capped.bytes <= limited.bytes);
  assert.equal(large.count(0x44), 2);
  assert.deepEqual(fs.readdirSync(limited.out).sort(), ["0000.zz", "frames.jsonl"]);
  const exact = fixture();
  const precise = await execute({ ...options("exact"), bytes: 1 }, undefined, exact.connect);
  assert.deepEqual(precise, { limited: true, frames: 0, bytes: 0 });
  exact.checked();
  console.log("RGB565, RLE, PNG, integrity, timestamps, telemetry wrap, limits OK");
}

async function failures() {
  for (const [name, setup, pattern] of [
    ["active", { state: () => 2 }, /проход Боде/],
    ["badstatus", { state: () => 9 }, /состояние Боде/],
    ["missing", { trigger: () => Buffer.alloc(32) }, /--no-dpa9/],
    ["bad", { trigger: () => report([1, 99, 24, 21, 3, 4, 1250]) }, /DPA9/]
  ]) {
    const f = fixture(setup);
    await assert.rejects(execute(options(name), undefined, f.connect), pattern);
    f.checked();
    assert.ok(!fs.existsSync(p(name)) && f.count(0x46) === 0);
  }
  const next = fixture({ state: n => n < 0 ? 0 : 3 });
  await assert.rejects(execute(options("foreign"), undefined, next.connect), /проход Боде/);
  next.checked();
  assert.equal(next.count(-1), 1);
  const failed = fixture({ trigger: n => {
    if (n === 1) throw new Error("DPA9 lost");
    return report();
  } });
  await assert.rejects(execute(options("lost"), undefined, failed.connect), /DPA9 lost/);
  failed.checked();
  assert.equal(rows(p("lost"))[0].dpa9_status, "error");
  await execute(png(p("lost"), 0, "survived.png"), undefined, noUsb);

  const close = new AbortController();
  const waiting = fixture({ pending: true, onRequest(op) { if (op === 0x46) close.abort(); } });
  await assert.rejects(execute(options("interrupted"), close.signal, waiting.connect), { name: "AbortError" });
  waiting.checked();
  assert.equal(waiting.count(0x44), 1);
  const stuck = fixture({ pending: true });
  await assert.rejects(execute(options("stuck", "--timeout-ms", "100"), undefined, stuck.connect),
    { name: "TimeoutError" });
  stuck.checked();
  assert.equal(stuck.count(0x44), 1);
  const unplug = fixture({ onRequest(op) { if (op === -1) throw new Error("disconnected"); },
    finish() { throw new Error("cleanup failed"); } });
  await assert.rejects(execute(options("unplug"), undefined, unplug.connect), /disconnected\ncleanup failed/);
  unplug.checked();
  assert.equal(unplug.count(0x44), 1);
  const collision = fixture({ onRequest(op) {
    if (op === -1) fs.writeFileSync(p("race", "0000.zz"), "keep", { flag: "wx" });
  } });
  await assert.rejects(execute(options("race"), undefined, collision.connect), { code: "EEXIST" });
  collision.checked();
  assert.equal(fs.readFileSync(p("race", "0000.zz"), "utf8"), "keep");
  assert.equal(fs.statSync(p("race", "frames.jsonl")).size, 0);
  console.log("Busy session, cancellation, timeout, USB and file failures OK");
}

async function armTest() {
  // The only Python endpoint is the injected in-process FPGA/USB fixture.
  // Exercise the real transport guards without opening a device handle.
  const program = String.raw`
import contextlib, ctypes, struct, sys
from plus import bench_winusb as b
from plus.bench_fixture import Fixture
raw=b"DPA9"+bytes(28)
def copy(handle, packet, buf, size, written, unused):
    assert packet == int.from_bytes(struct.pack("<BBHHH", 0xc1, 0x60, 0, 0, 32), "little")
    ctypes.cast(written, ctypes.POINTER(ctypes.c_uint32))[0]=size
    ctypes.memmove(buf,raw,size)
    return 1
wire=object.__new__(b.WinUSB)
wire.handle,wire.control=None,copy
assert wire(0x60,0,32)==raw
bridge=b.Bridge(wire)
assert bridge.request([0x60,0,32])==raw
def rejected(callback):
    try: callback()
    except ValueError:return
    raise AssertionError("Unexpected permission")
for request in ([0x60,1,248],[0x60,0,31],[0x60,1,32],[0x5f,1,4],[0x61,0,32]):
    rejected(lambda:wire(*request))
    rejected(lambda:bridge.request(request))
bridge.display.token=1
rejected(lambda:bridge.request([0x60,0,32]))
rejected(lambda:b.Bridge(wire,b.Drive(600,400,10,1000)).request([0x60,0,32]))
rejected(lambda:b.Bridge(lambda *_:bytes(32)).request([0x60,0,32]))
out=sys.stdout
with contextlib.redirect_stdout(sys.stderr):
    f=Fixture("passive")
    b.serve(b.Bridge(f),sys.stdin,out)
    assert f.sent.count(-1)==2 and f.sent.count(b.END)==2 and f.sent.count(0x60)==3
    assert set(f.sent)<={b.INFO,b.OPEN,b.RLE,b.POLL,b.META,b.BULK,-1,b.END,0x60}
    f.restored(True)
`;
  const cwd = import.meta.dirname;
  const py = [resolve(cwd, "../local/plus/pylib"), process.env.PYTHONPATH].filter(Boolean).join(delimiter);
  const connect = () => connectBridge(spawn("python", ["-B", "-c", program], {
    cwd, windowsHide: true, timeout: 60000, stdio: ["pipe", "pipe", "inherit"],
    env: { ...process.env, PYTHONPATH: py, PYTHONIOENCODING: "utf-8" }
  }));
  const record = options("arm", "--frames", "2", "--timeout-ms", "15000");
  const r = await execute(record, undefined, connect);
  assert.equal(r.frames, 2);
  const list = rows(record.out);
  assert.ok(list.every(v => v.grid && v.dpa9_status === "empty" && v.rle));
  await execute(png(record.out, 1, "screen.png"), undefined, noUsb);
  const picture = fs.readFileSync(p("screen.png"));
  assert.equal(picture.readUInt32BE(16), WIDTH);
  assert.equal(picture.readUInt32BE(20), HEIGHT);
  console.log("ARM USB bridge, DPA9 whitelist, real FDSS, PNG and clean shutdown OK");
}

try {
  assert.ok(process.argv.slice(2).every(arg => arg === "--arm"));
  await localTests();
  await failures();
  if (process.argv.includes("--arm")) await armTest();
} finally {
  assert.equal(dirname(fs.realpathSync(dir)), parent);
  fs.rmSync(dir, { recursive: true, force: true });
}
