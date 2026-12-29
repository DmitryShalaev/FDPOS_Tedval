// Standalone LCD regression, no browser or USB required.
import assert from "node:assert/strict";
import test from "node:test";
import { FRAME_BYTES, decodeRle565, toImageData } from "../web/lcd.mjs";

const pixels = FRAME_BYTES / 2;

test("literal and repeated RGB565 packets at every length, including packets across scan lines", () => {
  const packed = [], expected = Buffer.alloc(FRAME_BYTES);
  for (let i = 0, packet = 0; i < pixels; ++packet) {
    const run = !!(packet & 1);
    const count = Math.min(1 + ((packet >> 1) & 127), pixels - i);
    packed.push((run ? 128 : 0) | (count - 1));
    for (let j = 0; j < count; ++j) {
      const color = (i * 13 + (run ? 0 : j * 29)) & 65535;
      expected.writeUInt16LE(color, 2 * (i + j));
      if (!run || j === 0) packed.push(color & 255, color >>> 8);
    }
    i += count;
  }
  const payload = Uint8Array.from(packed);
  const buffer = Buffer.alloc(FRAME_BYTES + 8, 0xab);
  const frame = buffer.subarray(4, -4);
  frame.set(payload, 1);
  assert.equal(decodeRle565(frame.subarray(1, payload.length + 1), frame), frame);
  assert.deepEqual(frame, expected);
  assert.equal(buffer.readUInt32LE(0), 0xabababab);
  assert.equal(buffer.readUInt32LE(buffer.length - 4), 0xabababab);
  assert.throws(() => decodeRle565(payload.subarray(0, -1), frame), /Invalid/);
  assert.throws(() => decodeRle565(new Uint8Array([0x80, 0, 0]), frame), /Incomplete/);
  assert.throws(() => decodeRle565(Uint8Array.from([...packed, 0, 1, 2]), frame), /Invalid/);
});

test("all 65536 RGB565 colors including unaligned and overlapping RGBA storage", () => {
  const raw = Buffer.alloc(FRAME_BYTES);
  const expected = Buffer.alloc(pixels * 4);
  for (let i = 0; i < pixels; ++i) {
    const color = i & 65535;
    raw.writeUInt16LE(color, i * 2);
    expected[4*i] = Math.round(255 * (color >>> 11) / 31);
    expected[4*i + 1] = Math.round(255 * ((color >>> 5) & 63) / 63);
    expected[4*i + 2] = Math.round(255 * (color & 31) / 31);
    expected[4*i + 3] = 255;
  }
  for (const [src, dest] of [[0, FRAME_BYTES], [1, FRAME_BYTES + 3], [1, FRAME_BYTES + 4],
      [0, 0], [4, 0], [1, 4], [FRAME_BYTES - 2, 0], [0, 8]]) {
    const bytes = new ArrayBuffer(Math.max(src + FRAME_BYTES, dest + expected.length));
    const input = new Uint8Array(bytes, src, FRAME_BYTES);
    const image = { data: new Uint8ClampedArray(bytes, dest, expected.length) };
    input.set(raw);
    assert.equal(toImageData(input, image), image);
    assert.ok(Buffer.from(image.data.buffer, dest, expected.length).equals(expected),
      'RGB565 offset ' + src + ', RGBA offset ' + dest);
  }
});
