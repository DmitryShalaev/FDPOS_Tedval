// Passive FDSS recording. A single bridge owns the USB interface. DPA9 is a
// separate read after END so a slow telemetry request never holds a frame.
import fs from "node:fs";
import { basename, dirname, join, parse as pathParts, resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { parseArgs } from "node:util";
import { crc32, deflateRawSync, inflateRawSync } from "node:zlib";
import { connectWindows, framePng } from "./bench-link.mjs";
import { FRAME_BYTES, WIDTH, HEIGHT } from "../web/lcd.mjs";
import { control, openScope, readFrameData } from "../web/usb-display.mjs";
import { isScopeScreen } from "../web/scope-actions.mjs";

const MiB = 1024 * 1024, MAX_FRAMES = 10000, MAX_LINE = 1024;
const help = [
  "Запись экрана DPOS350P. Только чтение, без управления GEN и касаний.",
  "  node tools/scope-record.mjs record --out DIR [--frames N] [--max-mib N]",
  "                              [--timeout-ms N] [--no-dpa9] [--png]",
  "  node tools/scope-record.mjs png --in DIR --frame N --out FILE.png",
  "По умолчанию 120 кадров RGB565, 256 МиБ вместе с журналом, ожидание кадра до 6000 мс.",
  "--png сохраняет готовые PNG. Нумерация с 0. Для прошивок без DPA9 укажите --no-dpa9.",
].join("\n");

function check(ok, message) {
  if (!ok) throw new Error(message);
}

function location(input, key) {
  check(input?.trim() && !input.includes("\0"), "Укажите путь через --" + key + ".");
  const path = resolve(input);
  if (process.platform === "win32") {
    const tail = path.slice(pathParts(path).root.length);
    check(!tail.includes(":") && !/[. ]$/.test(tail) &&
      !/^(?:con|nul|prn|aux|com[0-9]|lpt[0-9])(?:\.|$)/i.test(basename(path)),
      "Укажите обычное имя на диске Windows.");
  }
  return path;
}

export function parse(argv) {
  const [op, ...args] = argv;
  check(op === "record" || op === "png", help);
  const string = { type: "string" }, flag = { type: "boolean" };
  const options = op === "png" ? { in: string, out: string, frame: string }
    : { out: string, frames: string, "max-mib": string, "timeout-ms": string, "no-dpa9": flag, png: flag };
  const { values, tokens } = parseArgs({ args, options, tokens: true });
  const seen = new Set();
  for (const token of tokens) {
    check(token.kind === "option" && !seen.has(token.name), "Лишний или повторный аргумент " + token.rawName);
    seen.add(token.name);
  }
  const integer = (name, min, max, fallback) => {
    const text = values[name] ?? fallback, n = Number(text);
    check(/^\d+$/.test(text) && Number.isSafeInteger(n) && n >= min && n <= max,
      "Укажите целое --" + name + " от " + min + " до " + max + ".");
    return n;
  };
  const out = location(values.out, "out");
  if (op === "png") {
    check(/\.png$/i.test(out), "Для --out нужен новый файл .png.");
    return { op, out, dir: location(values.in, "in"), frame: integer("frame", 0, MAX_FRAMES - 1) };
  }
  return { op, out, frames: integer("frames", 1, MAX_FRAMES, 120),
    bytes: MiB * integer("max-mib", 1, 4096, 256), timeout: integer("timeout-ms", 100, 120000, 6000),
    dpa9: !values["no-dpa9"], png: !!values.png };
}

function newPath(path) {
  check(!fs.lstatSync(path, { throwIfNoEntry: false }), "Путь уже существует. Выберите новое имя " + path);
  check(fs.statSync(dirname(path)).isDirectory(), "Не найдена родительская папка.");
}

const filename = (index, png) => String(index).padStart(4, "0") + (png ? ".png" : ".zz");
const checksum = bytes => crc32(bytes).toString(16).padStart(8, "0");

function boundedFile(path, max) {
  const info = fs.lstatSync(path);
  check(info.isFile() && info.size > 0 && info.size <= max, "Неверный тип или размер файла " + path);
  const fd = fs.openSync(path, "r");
  try {
    const bytes = Buffer.alloc(info.size);
    let offset = 0;
    while (offset < bytes.length) {
      const read = fs.readSync(fd, bytes, offset, bytes.length - offset, offset);
      check(read, "Файл оборван " + path);
      offset += read;
    }
    return bytes;
  } finally { fs.closeSync(fd); }
}

// Trust only the requested numeric index. Never resolve a path supplied in JSON.
function exportPng({ dir, frame, out }) {
  check(fs.lstatSync(dir).isDirectory(), "Проверьте папку записи.");
  const text = boundedFile(join(dir, "frames.jsonl"), MAX_FRAMES * MAX_LINE);
  let start = 0, end = -1;
  for (let i = 0; i <= frame; ++i) {
    start = end + 1;
    end = text.indexOf(10, start);
    check(end > start && end - start < MAX_LINE, "Нет завершённой записи для кадра " + frame + ".");
  }
  const row = JSON.parse(text.toString("utf8", start, end));
  const png = row.file === filename(frame, true);
  check(row.index === frame && row.file === filename(frame, png), "Неверный номер или имя кадра.");
  const data = boundedFile(join(dir, filename(frame, png)), FRAME_BYTES * 3);
  check(row.bytes === data.length && row.crc32 === checksum(data), "Не совпали размер или CRC32 кадра.");
  let picture = data;
  if (png) {
    check(data.length >= 24 && data.toString("hex", 0, 8) === "89504e470d0a1a0a" &&
      data.readUInt32BE(16) === WIDTH && data.readUInt32BE(20) === HEIGHT, "Неверный формат PNG.");
  } else {
    const { buffer, engine } = inflateRawSync(data, { info: true, maxOutputLength: FRAME_BYTES });
    check(engine.bytesWritten === data.length && buffer.length === FRAME_BYTES, "Неверная длина RGB565.");
    picture = framePng(buffer);
  }
  fs.writeFileSync(out, picture, { flag: "wx" });
  return { out, frame };
}

async function checkIdle(link) {
  // DPB7 OPEN is a status read. Do not send STATUS, STOP or a Bode command.
  const view = await control(link, 0x50, 0, 64);
  const state = view.getUint8(4);
  check(view.getUint32(0, true) === 0x37425044 && state <= 5, "Не удалось проверить состояние Боде.");
  check(state === 0 || state === 5, "Идёт другой проход Боде. Дождитесь его завершения.");
}

async function trigger(link) {
  const data = await control(link, 0x60, 0, 32);
  check(data.getUint32(0, true) === 0x39415044, "Неверная метка DPA9.");
  const words = Array.from({ length: 7 }, (_, j) => data.getUint32(4 + 4 * j, true));
  if (!words.some(Boolean)) return null;
  const [sequence, time_ms, requested, captured, triggered, displayed, window_us] = words;
  check(sequence && requested >= 2 && requested <= 24 && captured && captured <= requested &&
    triggered <= captured && displayed === (triggered || captured) && window_us, "Неверные поля DPA9.");
  return { sequence, time_ms, requested, captured, triggered, displayed, window_us };
}

async function capture(link, options, signal, log, progress) {
  const start = performance.now(), elapsed = () => +(performance.now() - start).toFixed(3);
  const decodeBuffer = new Uint8Array(FRAME_BYTES);
  let bytes = 0, nextReport = 5000;
  for (let index = 0; index < options.frames; ++index) {
    signal.throwIfAborted();
    if (index) await checkIdle(link);
    const timing = {}, requested_ms = elapsed();
    const result = await readFrameData(link, "lossless", {
      fast: true, nextUpdate: true, timing, decodeBuffer,
      signal: AbortSignal.any([signal, AbortSignal.timeout(options.timeout)])
    });
    const host_elapsed_ms = elapsed(), host_utc = new Date().toISOString();
    let dpa9 = null, dpa9_host_ms = null, error;
    if (options.dpa9) {
      try {
        signal.throwIfAborted();
        dpa9 = await trigger(link);
        dpa9_host_ms = elapsed();
      } catch (e) {
        // The frame was already received. Keep it even if telemetry failed.
        error = e;
      }
    }
    const { pixels } = result;
    const file = filename(index, options.png);
    const body = options.png ? framePng(pixels) : deflateRawSync(pixels, { level: 1 });
    const line = Buffer.from(JSON.stringify({
      index, file, bytes: body.length, crc32: checksum(body), requested_ms, host_elapsed_ms, host_utc,
      grid: isScopeScreen(pixels, result.grid), wire_bytes: result.wireBytes, rle: result.compressed,
      ready_ms: +timing.ready.toFixed(3), bulk_ms: +timing.bulk.toFixed(3), decode_ms: +timing.decode.toFixed(3),
      dpa9_status: !options.dpa9 ? "off" : error ? "error" : dpa9 ? "ok" : "empty",
      dpa9_host_ms, dpa9
    }) + "\n");
    check(line.length <= MAX_LINE, "Слишком длинная запись кадра.");
    if (bytes + body.length + line.length > options.bytes) {
      if (error) throw error;
      return { frames: index, bytes, limited: true };
    }
    // Only newline-terminated rows are committed. A failed disk write cannot
    // make an incomplete frame appear in the index or replace a prior file.
    fs.writeFileSync(join(options.out, file), body, { flag: "wx" });
    fs.writeFileSync(log, line);
    bytes += body.length + line.length;
    if (error) throw error;
    if (progress && host_elapsed_ms >= nextReport) {
      progress(index + 1, bytes);
      nextReport = host_elapsed_ms + 5000;
    }
  }
  return { frames: options.frames, bytes, limited: false };
}

export async function execute(options, signal = new AbortController().signal, connect = connectWindows, progress) {
  signal.throwIfAborted();
  newPath(options.out);
  if (options.op === "png") return exportPng(options);
  check(options.op === "record" && Number.isInteger(options.frames) && options.frames > 0 &&
    options.frames <= MAX_FRAMES && Number.isInteger(options.bytes) && options.bytes > 0 &&
    options.bytes <= 4096 * MiB && Number.isInteger(options.timeout) && options.timeout >= 100 &&
    options.timeout <= 120000 && typeof options.dpa9 === "boolean" && typeof options.png === "boolean",
    "Неверные параметры записи.");
  const usb = await connect();  // No --drive or --external capability.
  let log, result;
  const errors = [];
  try {
    signal.throwIfAborted();
    const link = await openScope(usb.device);
    check(link.lossless, "Требуется FDSS 4 с поддержкой передачи без потерь.");
    signal.throwIfAborted();
    await checkIdle(link);
    signal.throwIfAborted();
    if (options.dpa9) {
      try { await trigger(link); }
      catch (e) {
        throw new Error("Не удалось прочитать DPA9. Для записи только экрана есть --no-dpa9. " + e.message);
      }
    }
    signal.throwIfAborted();
    fs.mkdirSync(options.out);
    log = fs.openSync(join(options.out, "frames.jsonl"), "wx");
    result = await capture(link, options, signal, log, progress);
  } catch (error) { errors.push(error); }
  finally {
    try { if (log !== undefined) fs.closeSync(log); } catch (e) { errors.push(e); }
    try { if (usb.device.opened) await usb.device.close(); } catch (e) { errors.push(e); }
    try { await usb.finish(); } catch (e) { errors.push(e); }
  }
  if (errors.length === 1) throw errors[0];
  if (errors.length) throw new AggregateError(errors, errors.map(e => e.message).join("\n"));
  return result;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const controller = new AbortController(), interrupted = new Error("Запись прервана.");
  const cancel = () => controller.abort(interrupted);
  const brokenPipe = error => {
    process.exitCode ||= 1;
    controller.abort(error);
  };
  process.stdout.on("error", brokenPipe);
  process.stderr.on("error", brokenPipe);
  process.on("SIGINT", cancel);
  try {
    const argv = process.argv.slice(2);
    if (!argv.length || argv[0] === "--help") console.log(help);
    else {
      const options = parse(argv);
      const done = await execute(options, controller.signal, connectWindows, (frames, bytes) =>
        console.log(frames + " из " + options.frames + " · " + (bytes / MiB).toFixed(1) + " МиБ"));
      if (options.op === "png") console.log(done.out);
      else {
        console.log("Сохранено кадров " + done.frames + " из " + options.frames +
          " · " + done.bytes + " байт · " + options.out);
        if (done.limited) {
          process.exitCode = 2;
          console.error("Достигнут предел размера. Для продолжения выберите новую папку.");
        }
      }
    }
  } catch (error) {
    console.error(error.name === "TimeoutError"
      ? "Нет обновления экрана за отведённое время. Проверьте запуск или увеличьте --timeout-ms."
      : error.message);
    process.exitCode = controller.signal.reason === interrupted ? 130 : 1;
  } finally { process.off("SIGINT", cancel); }
}
