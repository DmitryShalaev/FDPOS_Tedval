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
  assert.deepEqual(table.points.map(p => [p.hz, p.code, p.phase]), [[10, 0, -45], [100, 1, null], [1000, 0, -45]]);
  assert.equal(table.points[1].gain, null);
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
