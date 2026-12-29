// Recalculate a scope-bench pulse --pairs archive. No USB imports.
import { createReadStream, readFileSync, statSync, writeFileSync } from "node:fs";
import { pipeline } from "node:stream/promises";
import { pathToFileURL } from "node:url";
import { parseArgs } from "node:util";
import { createGunzip } from "node:zlib";
import { analyzePulses, pulseCsv } from "../web/pulse-analysis.mjs";

const help = [
  "node tools/pulse-replay.mjs sweep-pairs.gz [--edge rising|falling|auto] [--check pulse.csv] [--out НОВЫЙ.csv]",
  "По умолчанию опора по нарастающим фронтам для совместимости с прежними CSV.",
  "Повторный расчёт серии scope-bench pulse --pairs без USB.",
  "Без --out таблица выводится в терминал. Существующий файл не заменяется.",
  "--check сверяет все поля с исходным CSV до вывода результата."
].join("\n");

const MiB = 1024 * 1024;
const maxLine = 201000 * 2 * 6 + 4096; // two arrays of uint16 and the DPB7 metadata

function sizeOf(path, limit) {
  const file = statSync(path);
  if (!file.isFile() || !file.size || file.size > limit)
    throw new Error("Нужен непустой обычный файл размером до " + limit / MiB + " МиБ.");
  return file.size;
}

function integer(x, lo, hi) {
  return Number.isInteger(x) && x >= lo && x <= hi;
}

function decode(line, hz, last) {
  let pair;
  try { pair = JSON.parse(line); }
  catch { throw new Error("Повреждена строка JSON."); }
  if (!integer(pair?.hz, 10, 30_000_000) || (hz !== undefined && pair.hz !== hz))
    throw new Error("Нужна серия импульсов с одной заданной частотой 10 Гц…30 МГц.");
  const advance = (pair.sequence - last) >>> 0;
  if (!integer(pair.sequence, 0, 0xffffffff) || (last !== undefined && (!advance || advance >= 0x80000000)))
    throw new Error("Неверный номер sequence, повтор или возврат к старой записи.");
  const { rate, boxcar, correction } = pair;
  // The rate in an older compact pair already includes its boxcar divisor.
  if (!integer(boxcar, 1, 50) || !Number.isFinite(rate) || rate < 4 * pair.hz ||
      Math.round(rate * boxcar * 1000) > 19_000_000_000_000 ||
      (correction !== undefined && !(Number.isFinite(correction) && correction > 0)))
    throw new Error("Неверная частота дискретизации или параметры усреднения.");
  for (const k of [1, 2]) {
    const data = pair["ch" + k], scale = pair["scale" + k], zero = pair["zero" + k];
    if (!Array.isArray(data) || data.length < 16 || data.length * boxcar > 201000 ||
        (k === 2 && data.length !== pair.ch1.length))
      throw new Error("CH" + k + " отсутствует или имеет неверную длину.");
    if (!integer(zero, -0x80000000 * 64, 0x7fffffff * 64) ||
        !Number.isFinite(scale) || scale < 1e-6 / (65535 * 64) || scale > 2e9 * 1e-6 / 64)
      throw new Error("Неверный ноль или масштаб CH" + k + ".");
    // Uint16Array would silently wrap, round or coerce a damaged sample.
    if (!data.every(x => integer(x, 0, 65535)))
      throw new Error("Неверный код Q6 в CH" + k + ".");
    pair["ch" + k] = Uint16Array.from(data);
  }
  return pair;
}

export async function replay(path, { maxCompressedBytes = 256 * MiB, maxExpandedBytes = 512 * MiB, edge = "rising" } = {}) {
  if (!["rising", "falling", "auto"].includes(edge)) throw new Error(help);
  const size = sizeOf(path, maxCompressedBytes);
  const gzip = createGunzip(), points = [];
  let bytes = 0, hz;
  // scope-bench appends independent gzip members. Validate the entire stream
  // (including the last CRC) before exposing any row to the caller.
  await pipeline(createReadStream(path, { end: size - 1 }), gzip, async chunks => {
    let line = "";
    for await (const chunk of chunks) {
      bytes += chunk.length;
      if (bytes > maxExpandedBytes) throw new Error("Превышен размер распакованного архива.");
      let start = 0;
      while (start < chunk.length) {
        const end = chunk.indexOf(10, start);
        // JSON from the recorder contains only ASCII field names and numbers.
        line += chunk.toString("latin1", start, end < 0 ? chunk.length : end);
        if (line.length > maxLine) throw new Error("Слишком длинная строка архива.");
        if (end < 0) break;
        if (points.length >= 480) throw new Error("В серии больше 480 пар.");
        try {
          const pair = decode(line, hz, points.at(-1)?.sequence);
          hz = pair.hz;
          points.push(analyzePulses(pair, edge));
        } catch (error) {
          throw new Error("Пара " + (points.length + 1) + ". " + error.message);
        }
        line = "";
        start = end + 1;
      }
    }
    if (line.length) throw new Error("Не завершена последняя строка архива.");
  });
  if (gzip.bytesWritten !== size) throw new Error("Лишние данные в конце gzip.");
  if (statSync(path).size !== size) throw new Error("Размер архива изменился во время чтения.");
  if (!points.length) throw new Error("Архив не содержит пар.");
  return points;
}

function checkCsv(path, csv) {
  sizeOf(path, MiB);
  const saved = readFileSync(path, "utf8").replace(/^\uFEFF/, "").replace(/\r?\n$/, "").split(/\r?\n/);
  const current = csv.slice(0, -2).split("\r\n");
  if (saved[0] !== current[0]) throw new Error("Неверный заголовок pulse.csv.");
  if (saved.length !== current.length) throw new Error("Не совпадает число пар в CSV и архиве.");
  const fields = current[0].split(";");
  for (let i = 1; i < saved.length; ++i) {
    if (saved[i] === current[i]) continue;
    const row = saved[i].split(";"), actual = current[i].split(";");
    if (row.length !== fields.length) throw new Error("Пара " + i + ". Неверное число полей CSV.");
    const field = fields.find((_, j) => row[j] !== actual[j]);
    throw new Error("Пара " + i + ". Не совпадает поле " + field + ".");
  }
}

async function main(args) {
  if (args.length === 1 && args[0] === "--help") return console.log(help);
  const { values, positionals, tokens } = parseArgs({ args, allowPositionals: true, tokens: true,
    options: { out: { type: "string" }, check: { type: "string" }, edge: { type: "string" } } });
  if (positionals.length !== 1 || !positionals[0].trim() ||
      tokens.filter(t => t.kind === "option").length !== Object.keys(values).length ||
      Object.values(values).some(s => !s.trim())) throw new Error(help);
  const points = await replay(positionals[0], { edge: values.edge });
  const csv = pulseCsv(points);
  if (values.check) checkCsv(values.check, csv);
  if (values.out) writeFileSync(values.out, csv, { flag: "wx" });
  else process.stdout.write(csv);
  const valid = points.filter(p => p.ch1.valid && p.ch2.valid).length;
  const sparse = points.filter(p => p.ch1.reason === "few-samples" || p.ch2.reason === "few-samples").length;
  console.error("Пар с двумя измерениями " + valid + " из " + points.length +
    (sparse ? " · few-samples " + sparse : "") + (values.check ? " · CSV совпадает" : ""));
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  try { await main(process.argv.slice(2)); }
  catch (error) {
    console.error(error.message);
    process.exitCode = 1;
  }
}
