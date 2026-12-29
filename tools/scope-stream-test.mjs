import assert from "node:assert/strict";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { FRAME_BYTES, WIDTH, HEIGHT } from "../web/lcd.mjs";
import { createScopeStream } from "../web/scope-stream.mjs";

async function until(condition) {
  const end = performance.now() + 2500;
  while (!condition()) {
    assert.ok(performance.now() < end, "Timed out waiting for " + condition);
    await delay(2);
  }
}

function fixture(t) {
  globalThis.window = new EventTarget();
  globalThis.document = new EventTarget();
  function hide(hidden) {
    document.hidden = hidden;
    document.dispatchEvent(new Event("visibilitychange"));
  }
  const paints = [], frames = [], errors = [], events = [], touches = [];
  const canvas = Object.assign(new EventTarget(), {
    dataset: {}, setPointerCapture() {}, hasPointerCapture() { return false; },
    getBoundingClientRect() { return { left: 10, top: 20, width: WIDTH / 2, height: HEIGHT / 2 }; },
    getContext() {
      return {
        createImageData: (w, h) => ({ data: new Uint8ClampedArray(w * h * 4) }),
        putImageData: image => paints.push([...image.data.subarray(0, 4)])
      };
    }
  });
  const stream = createScopeStream(canvas, {
    onError: error => errors.push(error),
    onStats: frame => frames.push({ ...frame, live: canvas.dataset.touch })
  });
  t.after(async () => {
    await stream.stop();
    delete globalThis.window;
    delete globalThis.document;
  });

  // Repeated red RGB565 pixels for compressed Bulk transfers, black for raw.
  const packed = new Uint8Array(Math.ceil(FRAME_BYTES / 256) * 3);
  for (let i = 0; i < packed.length; i += 3) packed.set([255, 0, 248], i);
  packed[packed.length - 3] = 128 + (FRAME_BYTES / 2 - 1) % 128;
  const device = {
    opened: true, statuses: [],
    async controlTransferIn({ request, value }, size) {
      events.push([request, value]);
      const data = new DataView(new ArrayBuffer(size));
      if (request >= 0x80) {
        const phase = (request - 0x80) >> 4;
        touches.push([phase, value & 1023, (request & 15) * 64 + (value >> 10)]);
        if (phase === 3) await this.cancelGate;
        data.setUint8(0, this.statuses.shift() ?? 1);
      } else if (request === 0x47) {
        data.setUint8(0, 7);
        data.setUint8(1, 1);
        data.setUint32(4, packed.length, true);
      } else if (request !== 0x43) {
        data.setUint8(0, 7);
        data.setUint8(1, this.waiting ? 1 : 2);
        data.setUint8(3, this.gridFlags ?? 2);
      }
      return { status: "ok", data };
    },
    async transferIn(endpoint, length) {
      assert.equal(endpoint, 1);
      await this.bulkGate;
      const bytes = length === FRAME_BYTES ? new Uint8Array(length) : packed;
      return { status: this.stall ? "stall" : "ok", data: new DataView(bytes.buffer) };
    }
  };
  const link = { device, touch: true, bulkEndpoint: 1, lossless: true };
  const pointer = type => canvas.dispatchEvent(Object.assign(new Event(type), {
    isPrimary: true, pointerId: 1, button: 0, buttons: 1, clientX: 340, clientY: 215
  }));
  return { link, device, stream, canvas, paints, frames, errors, events, touches, hide, pointer };
}

test("FDSS conveys frozen grid, modal and legacy states over all frame transports", async t => {
  const {link, device, stream, frames} = fixture(t);
  for (const transport of ["lossless", "bulk", "ep0"]) {
    if (transport==="bulk") link.lossless=false;
    if (transport==="ep0") delete link.bulkEndpoint;
    for (const [flags,grid] of [[15,true],[7,false],[3,undefined],[11,undefined]]) {
      device.gridFlags=flags;
      await stream.snapshot(link);
      assert.equal(frames.at(-1).grid,grid);
      assert.equal(frames.at(-1).transport,transport);
    }
  }
});

test("stream reuses the lossless buffer, auto snapshots fall back to raw Bulk and EP0", async t => {
  const { link, stream, paints, frames, events, errors } = fixture(t);
  await stream.start(link);
  await until(() => frames.length >= 2);
  await stream.stop();
  assert.deepEqual(paints[0], [255, 0, 0, 255]);
  assert.equal(paints.length, frames.length);
  assert.equal(frames[0].pixels.length, FRAME_BYTES);
  assert.equal(frames[0].pixels, frames[1].pixels);
  assert.equal(frames[0].transport, "lossless");
  assert.equal(frames[0].live, "active");
  assert.ok(frames[0].bytes < FRAME_BYTES && frames[0].fps > 0);
  assert.deepEqual(events.filter(([r]) => r === 0x46).slice(0, 2), [[0x46, 0], [0x46, 1]]);
  link.lossless = false;
  assert.equal(await stream.snapshot(link), true);
  assert.deepEqual(paints.at(-1), [0, 0, 0, 255]);
  assert.equal(frames.at(-1).live, undefined);
  assert.equal(frames.at(-1).transport, "bulk");
  delete link.bulkEndpoint;
  await stream.snapshot(link);
  assert.equal(frames.at(-1).transport, "ep0");
  assert.equal(frames.at(-1).fps, 0);
  await assert.rejects(stream.start(link, "bulk"), /не поддерживает/);
  link.timedOut = true;
  await assert.rejects(stream.snapshot(link), /заново/);
  assert.deepEqual(errors, []);
});

test("shortcuts respect pointer ownership, retry, physical input and hold cancellation", async t => {
  const { link, device, stream, touches, pointer, frames, errors } = fixture(t);
  await stream.start(link);
  assert.equal(await stream.tap(123, 456), false);
  await until(() => frames.length);
  pointer("pointerdown");
  assert.equal(await stream.tap(123, 456), false);
  window.dispatchEvent(new Event("blur"));
  await until(() => touches.length >= 2);
  assert.deepEqual(touches.splice(0), [[0, 660, 390], [3, 660, 390]]);
  device.statuses.push(2, 1, 1, 0);
  assert.equal(await stream.tap(1021, 599), true);
  assert.equal(await stream.tap(23, 45), false);
  assert.deepEqual(touches.splice(0), [[0, 1021, 599], [0, 1021, 599], [2, 1021, 599], [0, 23, 45]]);
  const hold = stream.tap(987, 334, 3000);
  pointer("pointerdown");
  await until(() => touches.length >= 2);
  window.dispatchEvent(new Event("blur"));
  assert.equal(await hold, false);
  await stream.stop();
  assert.deepEqual(touches.map(([phase]) => phase), [0, 1, 3]);
  assert.deepEqual(errors, []);
});

test("Bode handoff waits for Bulk, END and pending touch CANCEL, discards late frames", async t => {
  const { link, device, stream, frames, events, touches, canvas, errors } = fixture(t);
  const bulk = Promise.withResolvers(), cancel = Promise.withResolvers();
  await stream.start(link);
  await until(() => frames.length);
  device.bulkGate = bulk.promise;
  device.cancelGate = cancel.promise;
  await until(() => events.at(-1)?.[0] === 0x45);
  const count = frames.length;
  const tap = stream.tap(13, 144, 2000);
  let stopped = false;
  const stopping = stream.stop().then(() => { stopped = true; });
  assert.equal(canvas.dataset.touch, undefined);
  await until(() => touches.length === 2);
  assert.equal(stopped, false);
  bulk.resolve();
  await until(() => events.at(-1)[0] === 0x44);
  assert.equal(stopped, false);
  cancel.resolve();
  await stopping;
  assert.equal(await tap, false);
  assert.equal(frames.length, count);
  assert.deepEqual(touches, [[0, 13, 144], [3, 13, 144]]);
  assert.equal(device.opened, true);
  assert.equal(await stream.snapshot(link), true);
  assert.deepEqual(errors, []);
});

test("hidden tab releases a waiting token, resumes on a fresh frame and can stop hidden", async t => {
  const { link, device, stream, frames, canvas, events, errors, hide } = fixture(t);
  await stream.start(link);
  await until(() => frames.length);
  device.waiting = true;
  await until(() => events.some(([req]) => req === 0x42));
  hide(true);
  assert.equal(canvas.dataset.touch, undefined);
  await until(() => events.at(-1)[0] === 0x44);
  const count = frames.length;
  device.waiting = false;
  hide(false);
  await until(() => frames.length > count);
  assert.equal(canvas.dataset.touch, "active");
  hide(true);
  await stream.stop();
  assert.equal(await stream.snapshot(link), false);
  assert.deepEqual(errors, []);
});

test("view-only lock cancels active input and persists over stream restarts", async t => {
  const { link, stream, touches, pointer, frames, canvas, errors } = fixture(t);
  await stream.start(link);
  await until(() => frames.length);
  pointer("pointerdown");
  stream.setLocked(true);
  assert.equal(canvas.dataset.touch, undefined);
  pointer("pointerup");
  assert.equal(await stream.tap(987, 334), false);
  await stream.stop();
  assert.deepEqual(touches.splice(0), [[0, 660, 390], [3, 660, 390]]);
  const count = frames.length;
  await stream.start(link);
  await until(() => frames.length > count);
  pointer("pointerdown");
  pointer("pointerup");
  assert.equal(canvas.dataset.touch, undefined);
  assert.equal(link.touch, true);
  assert.deepEqual(touches, []);
  stream.setLocked(false);
  assert.equal(canvas.dataset.touch, "active");
  assert.equal(await stream.tap(987, 334), true);
  await stream.stop();
  assert.deepEqual(touches, [[0, 987, 334], [2, 987, 334]]);
  assert.deepEqual(errors, []);
});

test("failed frame releases its token and reports a single error to the connection owner", async t => {
  const { link, device, stream, canvas, events, errors } = fixture(t);
  device.stall = true;
  await stream.start(link);
  await until(() => errors.length);
  await stream.stop();
  assert.equal(errors.length, 1);
  assert.match(errors[0].message, /Bulk IN/);
  assert.equal(events.at(-1)[0], 0x44);
  assert.equal(canvas.dataset.touch, undefined);
  assert.equal(device.opened, true);
});

test("a timed-out Bulk transfer forbids END or reuse until the caller reconnects", async t => {
  const { link, device, stream, events, errors } = fixture(t);
  const schedule = globalThis.setTimeout;
  t.mock.method(globalThis, "setTimeout", (fn, ms, ...args) =>
    schedule(fn, ms === 10_000 ? 1 : ms, ...args));
  device.bulkGate = new Promise(() => {});
  await stream.start(link);
  await until(() => errors.length);
  await stream.stop();
  assert.equal(errors.length, 1);
  assert.match(errors[0].message, /timed out/);
  assert.equal(events.at(-1)[0], 0x45);
  assert.equal(link.timedOut, true);
  await assert.rejects(stream.start(link), /заново/);
  assert.equal(device.opened, true);
});
