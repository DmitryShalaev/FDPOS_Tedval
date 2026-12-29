// Windows bridge for the same WebUSB frontend as Studio. No touch API.
// All control transfers are serialized. Only an explicit drive configuration
// permits the separate Python process to start the generator.
import { spawn } from "node:child_process";
import { createInterface } from "node:readline";
import { crc32, deflateSync } from "node:zlib";
import { HEIGHT, WIDTH, toImageData } from "../web/lcd.mjs";
import { driveSettings } from "../web/bode-generator.mjs";

function check(ok) {
  if (!ok) throw new Error("Неожиданный ответ моста DPOS350P.");
}

export function asDevice([name, dev, conf, fdss], request) {
  check(name === "DPOS350P Screen Snapshot" &&
    dev === "120110020000004009120100020101020001" &&
    /^0902190001010080320904000001ff46010007058102(4000|0002)00$/.test(conf) &&
    fdss === "464453530401fe0358020010a0b61200");
  const ep = { direction: "in", type: "bulk", endpointNumber: 1 };
  const alternate = { alternateSetting: 0, interfaceClass: 255, interfaceSubclass: 70,
    interfaceProtocol: 1, endpoints: [ep] };
  const configuration = { configurationValue: 1,
    interfaces: [{ interfaceNumber: 0, alternate, alternates: [alternate] }] };
  return {
    vendorId: 0x1209, productId: 1, productName: name, configurations: [configuration], configuration,
    opened: false,
    async open() { this.opened = true; },
    async claimInterface(n) { check(this.opened && n === 0); },
    async close() { this.opened = false; },
    controlTransferIn(setup, n) {
      check(this.opened && setup.index === 0 && setup.recipient === "interface" && setup.requestType === "vendor");
      return request(setup.request, setup.value, n);
    },
    transferIn(endpoint, n) {
      check(this.opened && endpoint === 1);
      return request(-1, 0, n);
    }
  };
}

export async function connectWindows(config) {
  const args = ["-B", "-m", "plus.bench_winusb"];
  if (config?.source === "segments") {
    check(Object.keys(config).length === 1);
    args.push("--segments");
  } else if (config?.source === "external") {
    check(config.external === true && config.from === config.to &&
      Number.isInteger(config.from) && config.from >= 10 && config.from <= 30e6 &&
      config.vpp == null && config.offset == null);
    args.push("--external", String(config.from));
  } else if (config) {
    check(config.source === "usb" && !config.external);
    const { mv, offsetMv } = driveSettings(config);
    args.push("--drive", ...[mv, offsetMv, config.from, config.to].map(String));
  }
  const child = spawn("python", args, { cwd: import.meta.dirname, windowsHide: true,
    stdio: ["pipe", "pipe", "inherit"], env: { ...process.env, PYTHONIOENCODING: "utf-8" } });
  return connectBridge(child);
}

export async function connectBridge(child, { startupMs = 10000, replyMs = 5500,
  bulkMs = 10500, shutdownMs = 12000 } = {}) {
  let failure, rejectRead, closing, tail = Promise.resolve();
  const fail = e => {
    failure ??= e;
    rejectRead?.(failure);
  };
  child.on("error", fail);
  child.stdin.on("error", fail);
  child.stdout.on("error", fail);
  const closed = new Promise(resolve => child.once("close", resolve));
  const reader = createInterface({ input: child.stdout });
  reader.on("error", fail);
  const lines = reader[Symbol.asyncIterator]();
  async function line(ms) {
    if (failure) throw failure;
    // The WebUSB timeout alone does not settle a stuck read from Python.
    // Never let a delayed response become the answer to the next command.
    let timer;
    const interrupted = new Promise((_, reject) => {
      rejectRead = reject;
      timer = setTimeout(() => fail(new Error("Нет ответа от моста WinUSB. Проверьте GEN на приборе.")), ms);
    });
    try {
      const { value, done } = await Promise.race([lines.next(), interrupted]);
      if (failure) throw failure;
      if (done) throw new Error("Мост WinUSB завершил работу. Проверьте подключение и режим USB.");
      if (value.startsWith("!")) throw new Error(value.slice(1));
      return value;
    } finally {
      clearTimeout(timer);
      rejectRead = undefined;
    }
  }
  function request(code, value, size) {
    if (closing) return Promise.reject(new Error("Соединение WinUSB закрывается."));
    const job = tail.then(async () => {
      if (failure) throw failure;
      child.stdin.write(JSON.stringify([code, value, size]) + "\n");
      const raw = await line(code === -1 ? bulkMs : replyMs);
      check(raw.length === 4 * Math.ceil(size / 3));
      const data = Buffer.from(raw, "base64");
      check(data.byteLength === size);
      return { status: "ok", data: new DataView(data.buffer, data.byteOffset, size) };
    });
    tail = job.catch(() => {});
    return job;
  }
  async function shutdown() {
    await tail;
    // EOF gives Python a chance to verify the ticket, STOP, release a frame,
    // free the WinUSB interface and close its handle before it exits.
    if (!child.stdin.destroyed && !child.stdin.writableEnded) child.stdin.end();
    let timer;
    try {
      const hung = new Promise(resolve => { timer = setTimeout(() => resolve("hung"), shutdownMs); });
      const code = await Promise.race([closed, hung]);
      if (code === "hung") {
        child.kill(); // Last resort for this child only, after the graceful deadline.
        throw new Error("Мост WinUSB завис при закрытии. Остановка не подтверждена. Проверьте GEN на приборе.");
      }
      if (code !== 0) throw new Error("Ошибка завершения WinUSB. Проверьте состояние GEN на приборе.");
    } finally {
      clearTimeout(timer);
      reader.close();
    }
  }
  const finish = () => closing ??= shutdown();
  try {
    const device = asDevice(JSON.parse(await line(startupMs)), request);
    return { device, requestDevice: async () => device, finish };
  } catch (error) {
    // No drive requests have been issued until the handshake completes.
    await finish().catch(() => {});
    throw error;
  }
}

// Reuse Studio's RGB565 mapping. PNG rows have filter 0 and are lossless.
export function framePng(frame) {
  const { data } = toImageData(frame, { data: Buffer.alloc(4 * WIDTH * HEIGHT) });
  const stride = 4 * WIDTH + 1, rows = Buffer.alloc(stride * HEIGHT);
  for (let y = 0; y < HEIGHT; ++y)
    data.copy(rows, y * stride + 1, y * (stride - 1), (y + 1) * (stride - 1));
  function chunk(name, body) {
    const out = Buffer.alloc(12 + body.length);
    out.writeUInt32BE(body.length);
    out.write(name, 4, "ascii");
    body.copy(out, 8);
    out.writeUInt32BE(crc32(out.subarray(4, -4)), out.length - 4);
    return out;
  }
  const header = Buffer.alloc(13);
  header.writeUInt32BE(WIDTH);
  header.writeUInt32BE(HEIGHT, 4);
  header[8] = 8;
  header[9] = 6;
  return Buffer.concat([Buffer.from("89504e470d0a1a0a", "hex"), chunk("IHDR", header),
    chunk("IDAT", deflateSync(rows)), chunk("IEND", Buffer.alloc(0))]);
}
