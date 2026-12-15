export const WIDTH = 1022;
export const HEIGHT = 600;
export const FRAME_BYTES = WIDTH * HEIGHT * 2;
const fiveBit = Uint8Array.from({ length: 32 }, (_, i) => Math.round(i * 255 / 31));
const sixBit = Uint8Array.from({ length: 64 }, (_, i) => Math.round(i * 255 / 63));
const littleEndian = new Uint8Array(new Uint16Array([1]).buffer)[0] === 1;
// ImageData is RGBA in byte order. Construct the table through its byte view
// so that copying a native 32-bit word always preserves the component order.
const colors = new Uint32Array(65536);
const rgba = new Uint8Array(colors.buffer);
for (let pixel = 0; pixel < colors.length; ++pixel) {
  rgba[4 * pixel] = fiveBit[pixel >>> 11];
  rgba[4 * pixel + 1] = sixBit[(pixel >>> 5) & 63];
  rgba[4 * pixel + 2] = fiveBit[pixel & 31];
  rgba[4 * pixel + 3] = 255;
}

// Packets describe 1–128 successive pixels in raster order and may span rows.
export function decodeRle565(payload, frame = new Uint8Array(FRAME_BYTES)) {
  if (!(frame instanceof Uint8Array) || frame.byteLength !== FRAME_BYTES || frame.byteOffset % 2) {
    throw new Error("Invalid RGB565 decode buffer.");
  }
  const words = new Uint16Array(frame.buffer, frame.byteOffset, FRAME_BYTES / 2);
  let src = 0, dest = 0;
  while (src < payload.length) {
    const header = payload[src++];
    const count = (header & 127) + 1;
    const repeated = (header & 128) !== 0;
    const bytes = 2 * count;
    if (dest + bytes > frame.length || src + (repeated ? 2 : bytes) > payload.length) {
      throw new Error("Invalid lossless RGB565 packet.");
    }
    if (repeated) {
      const lo = payload[src++], hi = payload[src++];
      const color = littleEndian ? lo | (hi << 8) : hi | (lo << 8);
      words.fill(color, dest / 2, dest / 2 + count);
    } else {
      frame.set(payload.subarray(src, src + bytes), dest);
      src += bytes;
    }
    dest += bytes;
  }
  if (dest !== frame.length) throw new Error("Incomplete lossless RGB565 frame.");
  return frame;
}

export function toImageData(frame, image = new ImageData(WIDTH, HEIGHT)) {
  if (!(frame instanceof Uint8Array) || frame.byteLength !== FRAME_BYTES) {
    throw new Error("The oscilloscope returned an incomplete RGB565 frame.");
  }
  const data = image.data;
  if (data.byteLength !== FRAME_BYTES * 2) throw new Error("Invalid LCD image size.");
  const dest = data.byteOffset % 4 ? new Uint32Array(WIDTH * HEIGHT)
    : new Uint32Array(data.buffer, data.byteOffset, WIDTH * HEIGHT);
  if (littleEndian && frame.byteOffset % 2 === 0) {
    const src = new Uint16Array(frame.buffer, frame.byteOffset, dest.length);
    for (let i = 0; i < src.length; ++i) dest[i] = colors[src[i]];
  } else {
    for (let i = 0; i < dest.length; ++i) dest[i] = colors[frame[2*i] | (frame[2*i + 1] << 8)];
  }
  if (data.byteOffset % 4) data.set(new Uint8Array(dest.buffer));
  return image;
}
