// Standalone Node tests. All LCD, USB and IndexedDB operations are synthetic.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { runInNewContext } from "node:vm";
import { decodeRle565, FRAME_BYTES, toImageData } from "../web/lcd.mjs";
import { ScopeTouch } from "../web/touch.mjs";
import { readFrameData } from "../web/usb-display.mjs";

test("full RGB565 palette, aligned and unaligned views", () => {
  for (const offset of [0, 1, 2]) {
    const raw = new Uint8Array(FRAME_BYTES + offset).subarray(offset);
    const data = new Uint8ClampedArray(FRAME_BYTES * 2 + offset).subarray(offset);
    for (let i = 0; i < 65536; i++) {
      raw[2*i] = i & 255;
      raw[2*i + 1] = i >>> 8;
    }
    toImageData(raw, { data });
    for (let i = 0; i < 65536; i++) {
      assert.equal(data[4*i], Math.round((i >>> 11) * 255 / 31));
      assert.equal(data[4*i+1], Math.round(((i >>> 5) & 63) * 255 / 63));
      assert.equal(data[4*i+2], Math.round((i & 31) * 255 / 31));
      assert.equal(data[4*i+3], 255);
    }
  }
});

test("RLE overwrites a reused buffer without touching its neighbors", () => {
  const storage = new Uint8Array(FRAME_BYTES + 4).fill(42);
  const frame = storage.subarray(2, -2);
  const packed = new Uint8Array(3 * Math.ceil(FRAME_BYTES / 256));
  for (let i = 0; i < packed.length; i += 3) packed.set([255, 0x34, 0x12], i);
  packed[packed.length - 3] = 128 + (FRAME_BYTES / 2 - 1) % 128;
  assert.equal(decodeRle565(packed, frame), frame);
  assert.ok(frame.every((v, i) => v === (i % 2 ? 0x12 : 0x34)));
  assert.equal(storage[1], 42);
  assert.equal(storage.at(-2), 42);
  assert.throws(() => decodeRle565(packed.subarray(3), frame), /Incomplete/);
});

test("RLE handles every tag, including overlapping input and output", () => {
  const expected = new Uint8Array(FRAME_BYTES), encoded = [];
  for (let tag=0, p=0; p<FRAME_BYTES; ++tag) {
    const n = Math.min((tag & 127)+1, (FRAME_BYTES-p)/2);
    const run = !!(tag & 128);
    encoded.push((run?128:0) | (n-1));
    for (let j=0; j<n; ++j) {
      const pixel = (3419*tag + (run?0:97*j)) & 65535;
      if (!run || j===0) encoded.push(pixel&255,pixel>>>8);
      expected[p++] = pixel&255;
      expected[p++] = pixel>>>8;
    }
  }
  const packed = Uint8Array.from(encoded);
  assert.deepEqual(decodeRle565(packed),expected);
  for (const offset of [0,1,6,2048]) {
    const storage = new Uint8Array(FRAME_BYTES+4).fill(42);
    const frame = storage.subarray(2,-2);
    frame.set(packed,offset);
    const source = frame.subarray(offset,offset+packed.length);
    assert.deepEqual(decodeRle565(source,frame),expected);
    assert.equal(storage[1],42);
    assert.equal(storage.at(-2),42);
  }
  assert.throws(()=>decodeRle565(new Uint16Array(packed)),/payload/);
});

test("aborting EP0 or Bulk stops further requests and releases the token", async () => {
  for (const [mode, stop] of [["ep0", 0x43], ["bulk", 0x45], ["lossless", 0x47]]) {
    const controller = new AbortController();
    const requests = [];
    const device = {
      opened: true,
      async controlTransferIn({request}, length) {
        requests.push(request);
        const data = new DataView(new ArrayBuffer(length));
        data.setUint8(0, 7);
        data.setUint8(1, 2);
        if (request === stop) controller.abort();
        return { status: "ok", data };
      }
    };
    const link = { device, bulkEndpoint: 1, lossless: true };
    await assert.rejects(readFrameData(link, mode, { signal: controller.signal }), { name: "AbortError" });
    assert.deepEqual(requests, [mode === "lossless" ? 0x46 : 0x41, stop, 0x44]);
  }
});

test("release or cancel arriving as DOWN finishes never stalls in the queue", async t => {
  globalThis.window = new EventTarget();
  t.after(() => { delete globalThis.window; });
  const canvas = Object.assign(new EventTarget(), {
    width: 1022, height: 600, dataset: {}, setPointerCapture() {}, hasPointerCapture() { return false; },
    getBoundingClientRect() { return { left: 0, top: 0, width: 1022, height: 600 }; }
  });
  const event = { pointerId: 1, button: 0, isPrimary: true, clientX: 10, clientY: 20, preventDefault() {} };
  for (const release of [2, 3]) {
    const events = [];
    const touch = new ScopeTouch(canvas, async phase => { events.push(phase); return 1; }, assert.fail);
    touch.setLive(true);
    touch.down(event);
    queueMicrotask(() => release === 2 ? touch.up(event) : touch.close());
    await touch.pending;
    assert.deepEqual(events, [0, release]);
    await touch.close();
  }
});

const source = readFileSync(new URL("./simulator-sd.js", import.meta.url), "utf8");
const card = indexedDB => runInNewContext(source + "\nnew ProjectSD()", { indexedDB, Uint8Array });

test("a later SD write stays pending until its own transaction succeeds", async () => {
  const sd = card();
  const tx = { objectStore() { return { put() {}, delete() {} }; } };
  sd.db = { transaction() { return tx; } };
  const cpu = { u8: new Uint8Array(512), r: [0, 0, 3, 1], offset() { return 0; } };
  cpu.u8.fill(10);
  sd.transfer(cpu, true);
  const first = sd.commit();
  cpu.u8.fill(20);
  sd.transfer(cpu, true);
  tx.oncomplete();
  await first;
  assert.equal(sd.sectors.get(3)[0], 10);
  assert.equal(sd.pending.get(3)[0], 20);
  const failed = sd.commit();
  tx.onabort();
  await assert.rejects(failed, /SD write failed/);
  assert.equal(sd.sectors.get(3)[0], 10);
  const retry = sd.commit();
  tx.oncomplete();
  await retry;
  assert.equal(sd.sectors.get(3)[0], 20);
  assert.equal(sd.pending.size, 0);
});

test("aborted SD load discards the partial card and can be retried", async () => {
  let attempts = 0;
  const cursor = { result: { key: 1, value: new Uint8Array(512), continue() {} } };
  const tx = { objectStore() { return { openCursor() { return cursor; } }; } };
  const request = { result: { transaction() { return tx; }, close() {} } };
  const sd = card({
    open() {
      attempts++;
      queueMicrotask(() => {
        request.onsuccess();
        queueMicrotask(() => {
          cursor.onsuccess();
          if (attempts === 1) tx.onabort(); else tx.oncomplete();
        });
      });
      return request;
    }
  });
  await assert.rejects(sd.open(), /SD read failed/);
  assert.equal(sd.sectors.size, 0);
  await Promise.all([sd.open(), sd.open()]);
  assert.equal(attempts, 2);
  assert.equal(sd.sectors.size, 1);
});
