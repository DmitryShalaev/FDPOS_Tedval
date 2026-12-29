// Reproducible PC measurements using Studio's own devices, DSP and file formats.
import { parseArgs } from "node:util";
import fs from "node:fs";
import { resolve, dirname, join } from "node:path";
import { pathToFileURL } from "node:url";
import { gzipSync } from "node:zlib";
import { connectWindows, framePng } from "./bench-link.mjs";
import { connectBode, nativeTable } from "../web/bode-usb.mjs";
import { gainOnly } from "../web/bode-point.mjs";
import { runSweep, simulation } from "../web/bode-session.mjs";
import { averagingTargets, frequencyGrid, groupDelay, markers } from "../web/bode-analysis.mjs";
import { analyzePulses, pulseCsv } from "../web/pulse-analysis.mjs";
import { encodeCsv, encodeReference, encodeProfile, encodeWave } from "../web/bode-files.mjs";
import { control, openScope, readFrameData, measureIdleCadence } from "../web/usb-display.mjs";
import { readCapture, bankCsv, sampleCsv } from "../web/fpga-data.mjs";
import { hasEarlierBank } from "../web/fpga-depth.mjs";
import { readHealth } from "../web/fpga-lanes.mjs";
import { isScopeScreen } from "../web/scope-actions.mjs";

const help = [
  "DPOS350P · Windows WinUSB · Node.js 22+ · Python 3.11+",
  "node tools/scope-bench.mjs КОМАНДА --out НОВАЯ_ПАПКА [ПАРАМЕТРЫ]",
  "  frame   Снимок PNG",
  "  segments  Сегменты FPGA, SCOPE.MOD, диагностика и снимок [--preview], без перезапуска захвата",
  "  speed   Частота обновления экрана и USB [--frames 24]",
  "  table   Последний полный проход встроенного анализатора",
  "  pulse   ШИМ и задержка --hz Гц [--frames 4] [--wait-ms мс] [--pairs], GEN без изменений",
  "  external  Один внешний сигнал --hz Гц [--avg N] [--wait-ms мс] [--pairs], GEN без изменений",
  "  sweep   Запуск GEN. Нужны --from Гц --to Гц --points N --vpp-mv мВ --offset-mv мВ",
  "  demo    Модель однополюсного ФНЧ 1 кГц без подключения USB",
  "Для sweep и demo доступны --avg 1|2|4|8|16|32|auto --wait-ms 80 --linear --pairs",
  "Проверьте подключение, множители щупов, размах и смещение. Запустите sweep с главной сетки.",
  "Ctrl+C останавливает проход. При обрыве связи проверьте выход GEN на приборе."
].join("\n");

export function parse(argv) {
  const [op, ...args] = argv;
  if (!["frame", "speed", "table", "segments", "demo", "sweep", "external", "pulse"].includes(op)) throw new Error(help);
  const fields = { out: { type: "string" } };
  if (op === "segments") fields.preview = { type: "boolean" };
  if (op === "speed") fields.frames = { type: "string" };
  const measuring = op === "demo" || op === "sweep";
  const external = op === "external" || op === "pulse";
  if (external) {
    for (const name of ["hz", op === "pulse" ? "frames" : "avg", "wait-ms"]) fields[name] = { type: "string" };
    fields.pairs = { type: "boolean" };
  }
  if (measuring) {
    for (const name of ["from", "to", "points", "avg", "vpp-mv", "offset-mv", "wait-ms"])
      fields[name] = { type: "string" };
    fields.linear = { type: "boolean" };
    fields.pairs = { type: "boolean" };
  }
  const { values, tokens } = parseArgs({ options: fields, args, tokens: true });
  const seen = new Set();
  for (const t of tokens) {
    if (t.kind !== "option" || seen.has(t.name)) throw new Error("Повтор или лишний параметр " + t.rawName);
    seen.add(t.name);
  }
  if (!values.out?.trim()) throw new Error("Задайте новую папку через --out.");
  function integer(name, fallback) {
    const raw = values[name] ?? fallback;
    if (!/^-?\d+$/.test(raw) || !Number.isSafeInteger(Number(raw)))
      throw new Error("Укажите целое число в --" + name + ". Для отрицательного смещения используйте --offset-mv=-100.");
    return Number(raw);
  }
  const options = { op, out: resolve(values.out) };
  if (op === "segments") {
    options.config = { source: "segments" };
    options.preview = !!values.preview;
  }
  if (op === "speed" || op === "pulse") {
    options.frames = integer("frames", op === "pulse" ? 4 : 24);
    if (options.frames < 1 || options.frames > 480) throw new RangeError("Выберите от 1 до 480 кадров.");
  }
  if (external) {
    const hz = integer("hz"), wait = integer("wait-ms", 80);
    const averages = values.avg === "auto" ? "auto" : integer("avg", 1);
    averagingTargets(averages);
    frequencyGrid({ from: hz });
    if (wait < 0 || wait > 60000) throw new RangeError("Ожидание от 0 до 60000 мс.");
    options.config = { source: "external", external: true, from: hz, to: hz, averages, wait, refine: false };
    if (op === "pulse") options.config.rawSamples = true;
    options.pairs = !!values.pairs;
  }
  if (measuring) {
    const demo = op === "demo";
    const arg = (key, example) => integer(key, demo ? example : undefined);
    const config = { source: demo ? "demo" : "usb", from: arg("from", 10), to: arg("to", 100000),
      fromUnit: "Hz", toUnit: "Hz", points: arg("points", 17), spacing: values.linear ? "linear" : "log",
      averages: values.avg === "auto" ? "auto" : integer("avg", 1), wait: integer("wait-ms", 80),
      vpp: arg("vpp-mv", 600) / 1000, offset: arg("offset-mv", 400) / 1000,
      refine: false, gainTol: .25, phaseTol: 2 };
    encodeProfile(config); // validate all ranges before creating files or connecting
    frequencyGrid(config);
    options.config = config;
    options.pairs = !!values.pairs;
  }
  return options;
}

function exportPoints(save, config, points, extra = {}) {
  const valid = points.filter(p => p.code === 0).length;
  save("result.json", JSON.stringify({ config, points, valid, ...extra }, null, 2));
  const stats = { ...markers(points), delays: groupDelay(points, config.source === "table") };
  save("sweep.csv", encodeCsv(points, config, stats));
  if (!config.partial) save("reference.json", encodeReference(points, config));
  const partial = points.filter(gainOnly).length;
  console.log("Принято " + valid + " из " + points.length + (partial ? " · Только усиление " + partial : "") +
    (config.partial ? " · прервано" : ""));
  return valid;
}

function frame(link, signal, options = {}, format = "lossless") {
  return readFrameData(link, format, { fast: true, ...options,
    signal: AbortSignal.any([signal, AbortSignal.timeout(6000)]) });
}

function reportErrors(errors) {
  if (errors.length === 1) throw errors[0];
  if (errors.length) throw new AggregateError(errors, errors.map(e => e.message || String(e)).join("\n"));
}

async function checkIdle(usb, signal) {
  // Studio normally clears prior sessions on connect. An unattended CLI must
  // refuse an occupied instrument even before the bridge's own ticket guard.
  const probe = await openScope(usb.device);
  signal.throwIfAborted();
  const status = await control(probe, 0x50, 0, 64);
  const phase = status.getUint8(4);
  if (status.getUint32(0, true) !== 0x37425044 || phase > 5)
    throw new Error("Не удалось подтвердить состояние Боде. Проверьте GEN на приборе.");
  if (phase !== 0 && phase !== 5)
    throw new Error("Уже идёт другой проход Боде. Дождитесь его завершения.");
  await usb.device.close();
}

export async function speed(link, frames, save, signal) {
  const idle = await measureIdleCadence(link, signal), result = { idle };
  const captures = [];
  if (idle.fps !== null) {
    console.log("Экран " + idle.fps.toFixed(2) + " кадр/с по часам ПК · " +
      idle.intervals + " обновлений за " + (idle.elapsedMs / 1000).toFixed(3) + " с");
    if (idle.clockDeltaPct !== null) {
      console.log("Счётчик прибора относительно ПК ≈ " + idle.clockDeltaPct.toFixed(1) +
        "% · границы окна могут отличаться на один кадр");
    }
  } else console.log("Недостаточно данных для оценки частоты обновления экрана.");
  for (const format of ["lossless", "bulk"]) {
    const stats = result[format] = { timings: [], frames: [] };
    for (let i = 0; i < 8; ++i) {
      const timing = {};
      await frame(link, signal, { timing, preparationOnly: true }, format);
      stats.timings.push(timing.device ?? null);
    }
    const start = performance.now();
    for (let i = 0; i < frames; ++i) {
      const timing = {};
      const f = await frame(link, signal, { timing, nextUpdate: true }, format);
      if (!i) captures.push([format, f.pixels]);
      stats.frames.push({ ...timing, bytes: f.wireBytes });
    }
    stats.fps = frames * 1000 / (performance.now() - start);
    console.log("USB " + format + " · " + stats.fps.toFixed(2) + " кадр/с");
  }
  save("speed.json", JSON.stringify(result, null, 2));
  for (const [name, pixels] of captures) save(name + ".png", framePng(pixels));
}

export async function measure(source, options, save, signal) {
  const { out, config, pairs } = options;
  signal.throwIfAborted();
  if (config.source !== "external") save("profile.json", encodeProfile(config));
  const fd = pairs ? fs.openSync(join(out, "sweep-pairs.gz"), "wx") : undefined;
  const errors = [];
  const pulse = options.op === "pulse";
  let points = [], captures = 0, savedBytes = 0, savedPairs = 0, lastPair;
  const session = {
    async capture(hz, ...args) {
      const pair = await source.capture(hz, ...args);
      captures++;
      if (fd !== undefined) {
        const data = { hz, ...pair, ch1: Array.from(pair.ch1), ch2: Array.from(pair.ch2) };
        const member = gzipSync(JSON.stringify(data) + "\n");
        try {
          fs.writeFileSync(fd, member);
          savedBytes += member.length;
          savedPairs++;
        } catch (error) {
          // Remove only the unfinished member of the archive created by this
          // run. Completed gzip members can still be decoded after ENOSPC.
          try { fs.ftruncateSync(fd, savedBytes); }
          catch (rollback) { errors.push(rollback); }
          throw error;
        }
      }
      return pair;
    },
    async stop() {
      try { await source.stop(); }
      catch (error) { errors.push(error); }
    }
  };
  const start = performance.now();
  try {
    if (pulse) {
      try {
        for (let i = 0; i < options.frames; ++i) {
          signal.throwIfAborted();
          lastPair = await session.capture(config.from, config, i !== 0, signal);
          const p = analyzePulses(lastPair);
          points.push(p);
          const label = c => c.valid ? c.hz.toFixed(2) + " Гц " + c.duty.toFixed(3) + "%" +
            (c.reason ? " *" : "") : c.reason;
          console.log((i + 1) + "/" + options.frames + " · CH1 " + label(p.ch1) + " · CH2 " +
            label(p.ch2) + (p.phase_deg == null ? "" : " · " + p.phase_deg.toFixed(2) + "°"));
        }
      } finally { await session.stop(); }
    } else await runSweep(session, config, { signal, onPoint(info) {
      points = info.points;
      if (points.length === 1 || points.length % 10 === 0 || info.total === points.length)
        console.log(points.length + "/" + info.total + " · " + points[info.at].hz + " Гц");
    } });
    signal.throwIfAborted();
  } catch (error) { errors.unshift(error); }
  const elapsedMs = performance.now() - start;
  if (fd !== undefined) {
    try { fs.closeSync(fd); }
    catch (error) { errors.push(error); }
  }
  if (points.length) {
    try {
      const run = { ...config, partial: !!errors.length };
      const extra = { elapsedMs, captures, savedPairs: pairs ? savedPairs : undefined };
      if (pulse) {
        const valid = points.filter(p => p.ch1.valid && p.ch2.valid).length;
        save("result.json", JSON.stringify({ config: run, mode: "pulse", valid, points, ...extra }, null, 2));
        save("pulse.csv", pulseCsv(points));
        save("wave.csv", encodeWave({ ...lastPair, hz: config.from }, "external"));
        if (points.some(p => [p.ch1, p.ch2].some(c => c.reason === "few-samples")))
          console.log("* На короткий участок приходится меньше 4 отсчётов. Проверьте форму в wave.csv.");
        if (valid < points.length) errors.push(new Error("Есть пропуски измерений. Проверьте reason в pulse.csv."));
      } else exportPoints(save, run, points, extra);
      console.log("Парных захватов " + captures + " · " + (elapsedMs / 1000).toFixed(3) + " с");
    } catch (error) { errors.push(error); }
  }
  reportErrors(errors);
  if (points.some(p => p.code)) throw new Error("Есть отклонённые точки. Проверьте столбец Rejection_code.");
}

async function segments(link, options, save, signal) {
  // DSE1 pins one page. There is no implicit RUN or rearm, and DME1,
  // DHC3 and the LCD remain independent observations during live capture.
  const record = await readCapture(link, signal, {deep: options.preview ? false : "available"});
  const { h, mod, deep } = record;
  signal.throwIfAborted();
  save("capture.fse", new Uint8Array(record.buffer));
  save("segments.csv", bankCsv(record));
  const summary = { format: deep ? "FSE2" : "FSE1", events: h, module: mod };
  if (deep) {
    // The series minimum may still describe a previous signal. An alias
    // of this frame's best bank keeps its original saved flag and CSV.
    const earlier = hasEarlierBank(h);
    const row = record.saved && !earlier ? record.saved : record.traces[h.best] ?? record.traces[0];
    const info = t => ({ segment: t.index + 1, saved: t.saved, frame: t.frame, sequence: t.sequence });
    save("samples.csv", sampleCsv(record, row, true));
    if (earlier) save("saved.csv", sampleCsv(record, record.saved, true));
    summary.samples = info(row);
    summary.savedSamples = record.saved ? info(record.saved) : null;
    summary.sampleFiles = { current: "samples.csv", saved: earlier ? "saved.csv" : record.saved ? "samples.csv" : null };
    const label = t => "кадр " + t.frame + " · последовательность " + t.sequence + " · S" + (t.index + 1);
    console.log("samples.csv · текущий " + label(row) + (row.saved ? " · минимум серии" : ""));
    if (earlier) console.log("saved.csv · минимум серии из другого кадра · " + label(record.saved));
  }
  signal.throwIfAborted();
  summary.health = await readHealth(link);
  save("result.json", JSON.stringify(summary, null, 2));
  signal.throwIfAborted();
  save("screen.png", framePng((await frame(link, signal)).pixels));
  console.log(summary.format + " · сегментов " + h.captured + "/" + h.requested +
    " · принято " + h.accepted + " · короче порога " + h.hits + " · " + mod.message);
  if (!h.ready) console.log("Пока нет сегментов. На приборе выберите ACQ → Сегменты FPGA, затем запустите захват.");
  else if (!deep && !options.preview) console.log("Доступна только сводка с фрагментами. Проверьте режим Auto и полноту кадра.");
}

export async function execute(options, signal, connect = connectWindows) {
  const { op, out, config } = options;
  signal.throwIfAborted();
  fs.mkdirSync(dirname(out), { recursive: true });
  fs.mkdirSync(out); // refuse to overwrite a previous run
  const save = (name, data) => fs.writeFileSync(join(out, name), data, { flag: "wx" });
  console.log(out);
  signal.throwIfAborted();
  if (op === "demo") {
    console.log("Модель ФНЧ · USB не используется");
    return measure(simulation("low"), options, save, signal);
  }
  const usb = await connect(config);
  const errors = [];
  let link;
  try {
    // Keep passive commands independent of the DPC state, including a
    // previous error. Only an explicit sweep opens a generator session.
    signal.throwIfAborted();
    if (op === "sweep" || op === "external" || op === "pulse") {
      await checkIdle(usb, signal);
      signal.throwIfAborted();
      link = await connectBode(usb);
    }
    else link = { display: await openScope(usb.device), close: () => usb.device.close() };
    signal.throwIfAborted();
    if (op === "segments") return await segments(link.display, options, save, signal);
    if (op === "speed") return await speed(link.display, options.frames, save, signal);
    if (op === "table") {
      const { points, from, to, mv, rows } = await nativeTable(link.display, signal);
      exportPoints(save, { source: "table", from, to, spacing: "log", vpp: mv / 1000 || null }, points, { rows });
      return;
    }
    const before = await frame(link.display, signal);
    signal.throwIfAborted();
    save(op === "frame" ? "screen.png" : "before.png", framePng(before.pixels));
    if (op === "frame") return;
    if (!isScopeScreen(before.pixels, before.grid)) throw new Error("Перед запуском вернитесь к сетке и закройте меню прибора.");
    if (config.source === "external") console.log("Внешний сигнал " + config.from + " Гц · GEN без изменений");
    else console.log("GEN " + config.vpp + " В (Vpp), смещение " + config.offset + " В, " + config.from + "…" + config.to + " Гц");
    await measure(link, options, save, signal);
    save("after.png", framePng((await frame(link.display, signal)).pixels));
  } catch (error) {
    errors.push(error);
  } finally {
    try {
      if (link) await link.close();
      else if (usb.device.opened) await usb.device.close();
    } catch (error) { errors.push(error); }
    try { await usb.finish(); }
    catch (error) { errors.push(error); }
    reportErrors(errors);
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const controller = new AbortController();
  const interrupted = new Error("Измерение прервано.");
  const cancel = () => controller.abort(interrupted);
  // An early-closing PowerShell pipeline must not raise an uncaught EPIPE
  // before the sweep's STOP, file flush and WinUSB shutdown have run.
  const pipeError = error => {
    process.exitCode ||= 1;
    controller.abort(error);
  };
  process.stdout.on("error", pipeError);
  process.stderr.on("error", pipeError);
  process.on("SIGINT", cancel);
  try {
    if (process.argv.length === 2 || process.argv[2] === "--help") console.log(help);
    else await execute(parse(process.argv.slice(2)), controller.signal);
  } catch (error) {
    console.error(error.message);
    process.exitCode = controller.signal.reason === interrupted ? 130 : 1;
  } finally {
    process.off("SIGINT", cancel);
  }
}
