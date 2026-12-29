// The WebUSB surface is virtual. All EP0 responses, including FDSS and
// rejected requests, come from the ARM image via plus.pc_bridge.
import assert from "node:assert/strict";
import { bridge } from "./bode-virtual.mjs";
import test from "node:test";
import { runSweep } from "../web/bode-session.mjs";
import { connectBode } from "../web/bode-usb.mjs";

const FDSS = 0x40, OPEN = 0x50, MV = 0x51, WAIT = 0x52, HIGH = 0x53, START = 0x54;
const STATUS = 0x55, NEXT = 0x56, STOP = 0x57, CH1 = 0x58, CH2 = 0x59, INFO = 0x5a, ROWS = 0x5b;
function virtualUsb(exchange) {
  const alternate = {
    alternateSetting: 0, interfaceClass: 0xff, interfaceSubclass: 0x46, interfaceProtocol: 1,
    endpoints: [{ type: "bulk", direction: "in", endpointNumber: 1 }]
  };
  const config = {
    configurationValue: 1, interfaces: [{ interfaceNumber: 0, alternates: [alternate], alternate }]
  };
  const log = [];
  const device = {
    vendorId: 0x1209, productId: 1, configurations: [config], opened: false,
    async open() { this.opened = true; },
    async close() { this.opened = false; },
    async selectConfiguration(value) {
      assert.equal(value, 1);
      this.configuration = config;
    },
    async claimInterface(index) {
      assert.equal(index, 0);
      assert.equal(this.configuration, config);
      this.claimed = true;
    },
    async controlTransferIn(setup, length) {
      assert.ok(this.opened && this.claimed);
      const { request, value } = setup;
      assert.deepEqual(setup, { requestType: "vendor", recipient: "interface", index: 0, request, value });
      assert.ok(Number.isInteger(value) && value >= 0 && value <= 65535);
      assert.ok(length > 0 && length <= 4096);
      const wire = [request, value, length];
      this.beforeSend?.(wire);
      const data = await exchange(wire);
      log.push({ request, value, length, data });
      return { status: data ? "ok" : "stall", data };
    }
  };
  return {
    device, log,
    async requestDevice(options) {
      assert.deepEqual(options, { filters: [{ vendorId: 0x1209, productId: 1 }] });
      return device;
    }
  };
}

function checkSine(p, hz, count) {
  assert.equal(p.hz, hz);
  assert.equal(p.code, 0);
  assert.equal(p.count, count);
  assert.ok(Math.abs(p.measuredHz / hz - 1) < 1e-4, String(p.measuredHz));
  // The channels use different V/div, so comparing raw Q6 amplitudes fails.
  assert.ok(Math.abs(p.gain - 20 * Math.log10(8)) < 0.002, String(p.gain));
  assert.ok(Math.abs(p.phase + 45) < 0.01, String(p.phase));
}

function stopped(log) {
  assert.deepEqual(log.slice(-2).map(p => [p.request, p.data.getUint8(4)]), [[STOP, 4], [OPEN, 0]]);
}

test("WebUSB client and ARM firmware exchange complete sweeps over EP0", { timeout: 30_000 }, async t => {
  const usb = virtualUsb(bridge(t));
  const { device, log } = usb;
  const source = await connectBode(usb);
  const signal = new AbortController().signal;
  assert.deepEqual(log.map(p => p.request), [FDSS, OPEN, 0x5c]);
  assert.deepEqual(source.limits, { maxOffsetMv: 2500, maxVppMv: 5000 });
  assert.equal(source.version, "T8");
  assert.equal(log[0].data.getUint8(4), 4);

  const table = await source.table(signal);
  assert.deepEqual(log.slice(-3).map(p => [p.request, p.length]), [[INFO, 24], [ROWS, 36], [INFO, 24]]);
  assert.deepEqual([table.from, table.to, table.mv, table.rows], [10, 1000, 1000, 3]);
  assert.deepEqual(table.points.map(p => [p.hz, p.code, p.phase]), [[10, 0, -45], [100, 7, null], [1000, 0, -45]]);
  assert.equal(table.points[1].gain, table.points[0].gain);
  assert.ok(Math.abs(table.points[0].gain - 20 * Math.log10(8)) < 1e-10);

  log.length = 0;
  const config = { from: 1000, to: 30e6, points: 2, spacing: "log", vpp: 0.5, wait: 0, averages: 2 };
  const points = await runSweep(source, config, { signal });
  assert.equal(points.length, 2);
  checkSine(points[0], 1000, 2);
  checkSine(points[1], 30e6, 2);
  stopped(log);
  const changes = log.filter(p => p.request >= MV && p.request <= START);
  assert.deepEqual(changes.map(p => [p.request, p.value]), [
    [MV, 500], [WAIT, 0], [HIGH, 0x8000], [START, 1000],
    [MV, 500], [WAIT, 0], [HIGH, 0x8000 | 30e6 >>> 16], [START, 30e6 & 65535]
  ]);
  const frames = log.filter(p => p.request === START || p.request === NEXT);
  assert.deepEqual(frames.map(p => p.request), [START, NEXT, START, NEXT]);
  const tokens = frames.map(p => p.data.getUint8(6));
  assert.equal(new Set(tokens).size, 4);
  const sequences = [];
  for (const [i, token] of tokens.entries()) {
    const ready = log.find(p => p.request === STATUS && p.value === token && p.data.getUint8(4) === 3);
    sequences.push(ready.data.getUint32(16, true));
    const count = i < 2 ? 1979 : 952;
    assert.equal(ready.data.getUint32(28, true), i < 2 ? 12 : 1);
    assert.equal(ready.data.getUint32(24, true), count);
    for (const req of [CH1, CH2]) {
      const blocks = log.filter(p => p.request === req && (p.value >>> 8) === token);
      assert.equal(blocks.reduce((n, b) => n + b.data.byteLength, 0), count * 2);
      for (const [index, b] of blocks.entries()) {
        assert.equal(b.value & 255, index);
        assert.equal(b.length, Math.min(4096, count * 2 - index * 4096));
      }
    }
  }
  assert.equal(new Set(sequences).size, 4);

  // Cancel partway through CH1. No partial result may escape into analysis.
  log.length = 0;
  const abort = new AbortController();
  device.beforeSend = ([request]) => { if (request === CH1) abort.abort(); };
  await assert.rejects(runSweep(source, config, { signal: abort.signal }), { name: "AbortError" });
  assert.deepEqual(log.filter(p => p.request === CH1 || p.request === CH2).map(p => p.request), [CH1]);
  stopped(log);

  // A stale token gets a real ARM STALL. The client must still stop GEN.
  log.length = 0;
  device.beforeSend = wire => { if (wire[0] === CH2) wire[1] ^= 0x100; };
  await assert.rejects(runSweep(source, config, { signal }), /0x59, stall/);
  assert.equal(log.find(p => p.request === CH2).data, null);
  stopped(log);

  // Recover on the same connection. External mode must send zero mV and
  // take only the first frequency, regardless of the previous sweep range.
  log.length = 0;
  device.beforeSend = undefined;
  const external = await runSweep(source, { ...config, from: 12000, external: true, averages: 1 }, { signal });
  assert.equal(external.length, 1);
  checkSine(external[0], 12000, 1);
  assert.deepEqual(log.filter(p => p.request === MV).map(p => p.value), [0]);
  assert.equal(log.find(p => p.request === START).data.getUint8(7), 1);
  stopped(log);
  log.length = 0;
  const sweep = { ...config, from: 10, to: 30e6, points: 15, wait: 0, averages: 1 };
  const records = await runSweep(source, sweep, { signal });
  assert.equal(records.length, 15);
  for (const point of records) {
    checkSine(point, point.hz, 1);
    assert.ok(Math.abs(point.vpp1 - 250 / 63) < 0.001);
    assert.ok(Math.abs(point.vpp2 - 2000 / 63) < 0.01);
  }
  assert.equal(log.filter(p => p.request === CH1 || p.request === CH2).length, 30);
  stopped(log);
  for (const offset of [-2.5, -.5, .5, 2.5, 0]) {
    log.length = 0;
    const records = await runSweep(source, { ...sweep, from: 1000, to: 1000, offset, averages: 2 }, { signal });
    const [point] = records;
    checkSine(point, 1000, 2);
    assert.ok(Math.abs(point.dc1 - offset) < .001 && Math.abs(point.dc2 - offset) < .001);
    const stage = log.filter(p => p.request === 0x5d);
    assert.equal(stage.length, offset ? 1 : 0);
    if (offset) {
      assert.equal(stage[0].value, 1000 * offset & 65535);
      assert.equal(stage[0].data.getInt16(16, true), 1000 * offset);
    }
    stopped(log);
  }
  log.length = 0;
  await assert.rejects(runSweep(source, { ...config, vpp: 5, offset: .501 }, { signal }), /смещение/);
  assert.deepEqual(log.map(r => r.request), [STOP]);
  // Corrupt the staging echo, before START, then verify the old device
  // protocol still works with a STALL on the T8 capability request.
  const echo = usb.device.controlTransferIn.bind(usb.device);
  usb.device.controlTransferIn = (setup, length) =>
    setup.request === 0x5d ? { status: "stall" } : echo(setup, length);
  await assert.rejects(runSweep(source, { ...config, offset: -.5 }, { signal }), /отклонил параметры GEN/);
  assert.ok(!log.some(r => r.request === START));
  usb.device.controlTransferIn = async (setup, length) => {
    const r = await echo(setup, length);
    if (setup.request === 0x5d) r.data.setInt16(16, 0, true);
    return r;
  };
  await assert.rejects(runSweep(source, { ...config, offset: -.5 }, { signal }), /не подтвердил/);
  assert.ok(!log.some(r => r.request === START));
  await source.close();
  assert.equal(device.opened, false);
  usb.device.controlTransferIn = (setup, length) =>
    setup.request === 0x5c ? { status: "stall" } : echo(setup, length);
  const t7 = await connectBode(usb);
  assert.equal(t7.limits.maxOffsetMv, 0);
  assert.equal(t7.version, "T7");
  log.length = 0;
  await assert.rejects(runSweep(t7, { ...config, offset: .001 }, { signal }), /T8/);
  assert.deepEqual(log.map(r => r.request), [STOP]);
  checkSine((await runSweep(t7, { ...config, from: 1000, to: 1000 }, { signal }))[0], 1000, 2);
  assert.ok(!log.some(r => r.request === 0x5d));
  await t7.close();
});

test("EP0 reads reject stale metadata, abort cleanly and close active sessions", { timeout: 30_000 }, async t => {
  const transfer = bridge(t);
  let fault;
  const usb = virtualUsb(async wire => {
    const data = await transfer(wire);
    if (data) fault?.(wire[0], data);
    return data;
  });
  const { device, log } = usb;
  const source = await connectBode(usb);
  const config = { from: 1000, wait: 0, averages: 1, vpp: .5 };
  const signal = new AbortController().signal;
  log.length = 0;
  for (const [f, wait] of [[9, 0], [10.5, 0], [30e6 + 1, 0], [10, -1], [10, .1], [10, 65536]]) {
    await assert.rejects(source.capture(f, { ...config, wait }, false, signal), /частоту/);
  }
  await assert.rejects(source.capture(1000, config, true, signal), /повтора/);
  for (const kind of ["table", "demo", "unknown"]) {
    await assert.rejects(source.capture(1000, { ...config, source: kind }, false, signal), /генератора/);
  }
  const early = new AbortController();
  early.abort();
  await assert.rejects(source.table(early.signal), { name: "AbortError" });
  assert.equal(log.length, 0);

  // An unchanged 8-bit table id is insufficient when the headers differ.
  fault = (req, data) => {
    if (req === INFO && log.at(-1)?.request === ROWS) data.setUint32(16, 2000, true);
  };
  await assert.rejects(source.table(signal), /таблицу/);
  fault = (req, data) => {
    if (req === ROWS) {
      data.setFloat64(0, -300.001, true);
      data.setInt32(12 + 8, -32768, true); // ambiguous on T7..T9, even with a finite gain
      data.setInt32(12 * 2 + 8, 801, true);
    }
  };
  const table = await source.table(signal);
  assert.ok(table.points.every(p => p.code && p.gain === null && p.phase === null));
  // On a very narrow sweep all three setpoints round to the same Hz.
  // A later partial reading cannot replace a complete one.
  fault = (req, data) => {
    if (req === INFO) data.setUint32(16, 10, true);
    if (req === ROWS) data.setInt32(12 * 2 + 8, -32767, true);
  };
  const narrow = await source.table(signal);
  assert.equal(narrow.points.length, 1);
  assert.equal(narrow.points[0].phase, -45);

  // A changed calibration or sequence must not be used, even if the
  // transfer length, token, state and both channel buffers look correct.
  for (const damage of [
    v => v.setUint8(5, 2),
    v => v.setUint8(7, 1),
    v => v.setUint32(8, 1001, true),
    v => v.setUint32(40, 2_000_000_001, true),
    v => v.setUint32(56, 65536, true),
    v => v.setBigUint64(32, 19_000_000_000_001n, true)
  ]) {
    log.length = 0;
    fault = (req, data) => {
      if (req === STATUS && data.getUint8(4) === 3) damage(data);
    };
    await assert.rejects(runSweep(source, config, { signal }), /формата/);
    assert.ok(!log.some(p => p.request === CH1));
    stopped(log);
  }
  for (const cancel of [false, true]) {
    log.length = 0;
    const controller = new AbortController();
    fault = (req, data) => {
      if (req !== STATUS || log.at(-1)?.request !== CH2) return;
      if (cancel) controller.abort();
      else data.setUint32(16, data.getUint32(16, true) + 1, true);
    };
    await assert.rejects(runSweep(source, config, { signal: controller.signal, onPoint: assert.fail }),
      cancel ? { name: "AbortError" } : /прерван/);
    stopped(log);
  }

  fault = undefined;
  log.length = 0;
  const external = await runSweep(source, { ...config, source: "external", offset: 1, to: 1500 }, { signal });
  assert.equal(external.length, 1);
  assert.deepEqual(log.filter(p => p.request === MV).map(p => p.value), [0]);
  assert.ok(!log.some(p => p.request === 0x5d));
  stopped(log);

  log.length = 0;
  const pending = source.capture(1000, config, false, signal);
  await assert.rejects(source.table(signal), /занят/);
  await assert.rejects(source.capture(1000, config, false, signal), /занят/);
  const pair = await pending;
  assert.equal(pair.boxcar, 12);
  for (const changed of [{ wait: 1 }, { vpp: 1 }, { offset: .1 }, { external: true }]) {
    await assert.rejects(source.capture(1000, { ...config, ...changed }, true, signal), /повтора/);
  }
  await assert.rejects(source.capture(1001, config, true, signal), /повтора/);
  assert.ok(!log.some(p => p.request === NEXT));
  await Promise.all([source.stop(), source.stop()]);
  stopped(log);
  assert.equal(log.filter(p => p.request === STOP).length, 1);
  log.length = 0;
  fault = (req, data) => {
    if (req === STATUS && data.getUint8(4) === 3) data.setUint32(16, pair.sequence - 1, true);
  };
  await assert.rejects(runSweep(source, config, { signal }), /старой записи/);
  assert.ok(!log.some(p => p.request === CH1));
  stopped(log);
  fault = undefined;

  // Release the device while a channel transfer is in progress. Drain
  // the response, skip CH2 and confirm STOP before closing the interface.
  log.length = 0;
  let closed;
  device.beforeSend = ([request]) => { if (request === CH1) closed = source.close(); };
  await assert.rejects(source.capture(1000, config, false, signal), { name: "AbortError" });
  await closed;
  stopped(log);
  assert.ok(!log.some(p => p.request === CH2));
  assert.equal(device.opened, false);
  await source.close();
  assert.equal(log.filter(p => p.request === STOP).length, 1);
});

test("raw PWM preserves the first and last sample when the record exceeds 32 periods", async t => {
  const arm = bridge(t);
  let count;
  const usb = virtualUsb(async wire => {
    const [request, value, bytes] = wire;
    const data = await arm(wire);
    if (request === STATUS && data?.getUint8(4) === 3) {
      // A valid 23k-sample header with a denser time span. The nominal
      // request does not define the analysis window for an arbitrary pulse.
      count = data.getUint32(24, true);
      data.setBigUint64(32, 125000000n, true);
    }
    if (request === CH1 && !(value & 255)) data.setUint16(0, 0, true);
    if (request === CH2 && (value & 255) * 4096 + bytes === count * 2)
      data.setUint16(bytes - 2, 32192, true);
    return data;
  });
  const link = await connectBode(usb);
  try {
    const pair = await link.capture(1000, { source: "external", rawSamples: true, wait: 0 });
    assert.ok(count > 4096);
    assert.equal(pair.ch1.length, count);
    assert.equal(pair.ch2.length, count);
    assert.equal(pair.ch1[0], 0);
    assert.equal(pair.ch2.at(-1), 32192);
  } finally {
    await link.close();
  }
});
