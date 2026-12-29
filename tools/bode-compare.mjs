// Compare two physical Studio sweeps offline. Never interpolate, infer the
// transfer direction or join on rounded measured frequencies.
import { readFileSync, statSync } from "node:fs";
import { pathToFileURL } from "node:url";
import { averagingTargets, frequencyGrid, refinement, transferDelta } from "../web/bode-analysis.mjs";
import { decodeReference, encodeReference } from "../web/bode-files.mjs";
import { checkProbe } from "../web/bode-generator.mjs";
import { fitRC } from "./rc-fit.mjs";

const limit = 512 * 1024;
const finite = Number.isFinite;
const check = (ok, message) => { if (!ok) throw new Error(message); };
const settings = new Set(["source", "from", "to", "fromUnit", "toUnit", "points", "spacing",
  "averages", "vpp", "offset", "wait", "refine", "gainTol", "phaseTol", "partial"]);
const readings = new Set(["hz", "code", "count", "done", "gain", "phase", "gainSd", "phaseSd", "dc1", "dc2",
  "measuredHz", "vpp1", "vpp2", "min1", "max1", "min2", "max2", "acCorrection"]);

function number(s) {
  check(/^-?\d+(?:\.\d+)?(?:e[+-]?\d+)?$/i.test(s) && finite(Number(s)), "Некорректное число в CSV.");
  return Number(s);
}

// Studio emits a constrained numeric CSV with a mandatory preamble. Never
// guess a delimiter, locale, frequency unit or channel order from values.
function csvSweep(text) {
  const lines = text.trimEnd().split(/\r?\n/);
  const at = lines.findIndex(s => !s.startsWith("# "));
  check(at > 0, "Ожидается CSV прохода Боде из Studio с заголовком.");
  const header = lines.slice(0, at).map(s => s.slice(2));
  const meta = (key, pattern) => {
    const matches = header.filter(s => s.startsWith(key + "="));
    const match = matches.length === 1 && matches[0].match(pattern);
    check(match, "Отсутствующее или неверное поле CSV " + key + ".");
    return match.slice(1);
  };
  const [length] = meta("Source", /^Source=usb; recorded_points=(\d+)$/);
  const [from, to, spacing, count] = meta("From_Hz",
    /^From_Hz=([^;]+); to_Hz=([^;]+); spacing=(log|linear); requested_points=(\d+)$/);
  const [vpp, offset, wait, averages, refine] = meta("Amplitude_Vpp",
    /^Amplitude_Vpp=([^;]+); offset_V=([^;]+); wait_ms=(\d+); averages=(auto|\d+); refine=(true|false)$/);
  const [gainTol, phaseTol] = meta("Tolerance_dB", /^Tolerance_dB=([^;]+); tolerance_deg=([^;]+)$/);
  meta("Export_UTC", /^Export_UTC=[^;]+; H=CH2\/CH1; CH2_lag_negative$/);
  check(header.filter(s => /(?:^|; *)H=|CH[12]_lag_/.test(s)).length === 1, "Неоднозначный порядок каналов.");
  const config = { source: "usb", from: number(from), to: number(to), fromUnit: "Hz", toUnit: "Hz",
    points: count === "1" && from === to ? 2 : number(count), spacing, vpp: number(vpp), offset: number(offset),
    wait: number(wait), averages: averages === "auto" ? averages : number(averages), refine: refine === "true",
    gainTol: number(gainTol), phaseTol: number(phaseTol), partial: header.includes("Partial_sweep=true") };
  const columns = lines[at].split(";");
  const base = "Index;Set_Hz;Measured_Hz;Gain_dB;Phase_deg;CH1_Vpp;CH2_Vpp;Repeat_count;Gain_SD_dB;Phase_SD_deg;Rejection_code";
  const dc = columns.includes("CH1_DC_V");
  const extra = columns.includes("Result") ? ";Reference_gain_dB;Reference_phase_deg;Delta_gain_dB;Delta_phase_deg;Result" : "";
  check(lines[at] === base + (dc ? ";CH1_DC_V;CH2_DC_V" : "") + extra +
    (columns.includes("Group_delay_s") ? ";Group_delay_s" : ""), "Неверные столбцы CSV прохода Боде.");
  const rows = lines.slice(at + 1);
  check(rows.length === number(length) && rows.length <= 501, "Число строк CSV не совпадает с recorded_points.");
  const points = rows.map((line, i) => {
    const cells = line.split(";");
    check(cells.length === columns.length && number(cells[0]) === i + 1, "Нарушена структура строк CSV.");
    const [hz, measuredHz, gain, phase, vpp1, vpp2, count, gainSd, phaseSd, code, dc1, dc2] =
      cells.slice(1, dc ? 13 : 11).map(s => s === "" ? null : number(s));
    return { hz, measuredHz, gain, phase, vpp1, vpp2, count, gainSd, phaseSd, code, dc1, dc2 };
  });
  return { config, points };
}

export function readSweep(input, { rawCh2Ch1 = false } = {}) {
  check(input.length <= limit, "Файл прохода превышает 512 КиБ.");
  const text = (typeof input === "string" ? input : new TextDecoder("utf8", { fatal: true }).decode(input))
    .replace(/^\uFEFF/, "").trimStart();
  let data, partial = false;
  if (text.startsWith("#")) data = csvSweep(text);
  else {
    const raw = JSON.parse(text);
    if (raw?.format) data = decodeReference(text);
    else {
      check(rawCh2Ch1, "JSON стенда не указывает порядок каналов. Проверьте подключение и задайте --raw-ch2-ch1.");
      check(raw?.config && Array.isArray(raw.points) && Object.keys(raw).length === 2 &&
        text.replace(/\s/g, "") === JSON.stringify(raw) &&
        Object.keys(raw.config).every(k => settings.has(k)) &&
        raw.points.every(p => p && p.done !== false && Object.keys(p).every(k => readings.has(k))),
      "Неверный формат JSON стенда.");
      data = raw;
    }
  }
  check(data.config?.source === "usb" && !data.config.external, "Нужны два прохода USB со встроенным GEN.");
  if (!data.source) {
    // Apply Studio's bounds and ordered point validation to CSV and raw
    // records as well. A reference was already checked by its decoder.
    partial = data.config.partial === true;
    data = decodeReference(encodeReference(data.points, data.config));
  }
  return { ...data, partial };
}

function issue(p, counts) {
  if (!p) return "MISSING";
  if (p.code) return "REJECTED_" + p.code;
  if (!finite(p.measuredHz) || Math.abs(p.measuredHz - p.hz) > .02 * p.hz) return "FREQUENCY";
  if (!counts.includes(p.count)) return "REPEATS";
  if (![p.vpp1, p.vpp2].every(v => finite(v) && v > 0 && v <= 1e9) ||
      !finite(p.gain) || Math.abs(p.gain) > 300 || !finite(p.phase) || Math.abs(p.phase) > 180 ||
      [p.dc1, p.dc2].some(v => v != null && (!finite(v) || Math.abs(v) > 1e9))) return "VALUE";
  return null;
}

function prepare({ config, points, partial }, through) {
  check(config.source === "usb" && !config.external, "Ожидается измерение USB со встроенным GEN.");
  const grid = frequencyGrid(config), allowed = new Set(grid);
  if (config.refine) {
    const base = points.filter(p => allowed.has(p.hz));
    if (base.length === grid.length) {
      // Older Studio sweeps could add the midpoint of two equal or
      // reversed measurements. Reproduce one complete grid for those
      // archives, including the 501-point budget. Keep the actual readings
      // for ORDER exclusions and never accept a union of the two grids.
      let extra = refinement(base, 501, config.spacing);
      if (points.some(p => !allowed.has(p.hz) && !extra.includes(p.hz))) {
        const commanded = base.map(p => ({ ...p, measuredHz: null }));
        extra = refinement(commanded, 501, config.spacing);
      }
      for (const hz of extra) allowed.add(hz);
    } else {
      // With a missing primary point its refinement decision is unknowable.
      // Keep genuine midpoints, without inferring any additional samples.
      for (let i = 1; i < grid.length; ++i) {
        const a = grid[i - 1], b = grid[i];
        const hz = Math.round(config.spacing === "log" ? Math.sqrt(a * b) : (a + b) / 2);
        if (points.some(p => p.hz === hz)) allowed.add(hz);
      }
    }
  }
  const counts = averagingTargets(config.averages);
  const map = new Map([...allowed].map(hz => [hz, { hz, reason: "MISSING" }]));
  for (const [i, p] of points.entries()) {
    check(!i || points[i - 1].hz < p.hz, "Частоты должны возрастать.");
    check(allowed.has(p.hz), "Частота " + p.hz + " Гц не принадлежит заявленной сетке.");
    map.set(p.hz, { ...p, reason: issue(p, counts) });
  }
  const all = [...map.values()].sort((a, b) => a.hz - b.hz);
  let previous;
  for (const p of all) {
    if (p.reason) continue;
    if (previous && p.measuredHz <= previous.measuredHz) previous.reason = p.reason = "ORDER";
    previous = p;
  }
  const valid = all.filter(p => !p.reason);
  check(!checkProbe(config, valid) && (!through || !checkProbe(config, valid.map(p => ({ vpp1: p.vpp2 })))),
    "Размах отличается примерно в 10 или 100 раз. Сверьте коэффициенты щупов.");
  const errors = valid.map(p => ({ hz: p.hz, frequencyPpm: 1e6 * (p.measuredHz - p.hz) / p.hz,
    ...(through ? { gainDb: p.gain, phaseDeg: p.phase } : {}) }));
  const summary = { config, partial, recorded: points.length, accepted: valid.length,
    excluded: all.filter(p => p.reason).map(({ hz, reason }) => ({ hz, reason })), errors: stats(errors) };
  if (through) summary.outsideThroughHz = valid.filter(p => Math.abs(p.gain) > config.gainTol ||
    Math.abs(p.phase) > config.phaseTol).map(p => p.hz);
  return { map, all, summary };
}

function stats(rows) {
  const result = {};
  for (const key of ["gainDb", "phaseDeg", "frequencyPpm", "vpp1Mv", "vpp2Mv", "dc1Mv", "dc2Mv"]) {
    const data = rows.filter(p => finite(p[key]));
    const n = data.length;
    if (!n) continue;
    const values = data.map(p => p[key]);
    let mean = values.reduce((x, y) => x + y, 0) / n;
    if (key === "phaseDeg") {
      let x = 0, y = 0;
      for (const v of values) { x += Math.cos(v * Math.PI / 180); y += Math.sin(v * Math.PI / 180); }
      mean = Math.hypot(x, y) < n * 1e-12 ? null : Math.atan2(y, x) * 180 / Math.PI;
    }
    const worst = data.reduce((a, b) => Math.abs(a[key]) >= Math.abs(b[key]) ? a : b);
    result[key] = { n, mean, rms: Math.hypot(...values) / Math.sqrt(n), maxAbs: Math.abs(worst[key]), hz: worst.hz };
  }
  return result;
}

function rcEstimate(run) {
  // Insert invalid placeholders for omitted rows so fitRC cannot find a
  // crossing by bridging a gap in either acquisition.
  const { status, type, fcHz, crossing, rmsDb, rmsDeg } = fitRC(run.all.map(p => p.reason ? { hz: p.hz, code: 1 } : p));
  check(status === "ok", "Не удалось подтвердить срез однозвенного RC-фильтра (" + status + ").");
  return { type, fcHz, crossingHz: crossing.hz, rmsDb, rmsDeg };
}

export function compareSweeps(a, b, { through = false, rc = false } = {}) {
  check(!through || !rc, "Выберите один режим, --through или --rc.");
  // In single-frequency mode CSV records one actual point, whereas the
  // reference retains the inactive point-count selector of the last sweep.
  const single = a.config.from === a.config.to && b.config.from === b.config.to;
  const different = ["vpp", "offset", "wait", "from", "to", "points", "spacing", "averages", "refine"]
    .filter(k => !(single && k === "points") && (a.config[k] ?? 0) !== (b.config[k] ?? 0));
  check(!different.length || (rc && !different.some(k => ["vpp", "offset", "wait"].includes(k))),
    "Различаются параметры проходов (" + different.join(", ") + ").");
  const A = prepare(a, through), B = prepare(b, through);
  if (rc) {
    A.summary.rc = rcEstimate(A);
    B.summary.rc = rcEstimate(B);
    check(A.summary.rc.type === B.summary.rc.type, "Типы RC-фильтров не совпадают.");
  }
  const hzList = [...new Set([...A.map.keys(), ...B.map.keys()])].sort((x, y) => x - y);
  const rows = hzList.map(hz => {
    const x = A.map.get(hz), y = B.map.get(hz);
    if (!x || !y || x.reason || y.reason) return { hz, status: "SKIPPED",
      a: x ? x.reason : "NOT_ON_GRID", b: y ? y.reason : "NOT_ON_GRID" };
    if (Math.abs(y.measuredHz - x.measuredHz) > .02 * hz) return { hz, status: "FREQUENCY_DRIFT" };
    const gainDb = transferDelta(y.gain, x.gain, a.config.gainTol);
    const phaseDeg = transferDelta(y.phase, x.phase, a.config.phaseTol, true);
    const outside = Math.abs(gainDb) > a.config.gainTol || Math.abs(phaseDeg) > a.config.phaseTol;
    const mv = key => finite(x[key]) && finite(y[key]) ? (y[key] - x[key]) * 1000 : null;
    return { hz, status: outside ? "OUTSIDE" : "OK", gainDb, phaseDeg,
      frequencyPpm: (y.measuredHz - x.measuredHz) * 1e6 / hz,
      vpp1Mv: mv("vpp1"), vpp2Mv: mv("vpp2"), dc1Mv: mv("dc1"), dc2Mv: mv("dc2") };
  });
  const pairs = rows.filter(r => r.status === "OK" || r.status === "OUTSIDE");
  const outside = pairs.filter(r => r.status === "OUTSIDE").length;
  const incomplete = a.partial || b.partial || !pairs.length || A.summary.excluded.length > 0 ||
    B.summary.excluded.length > 0 || rows.some(r => r.status === "FREQUENCY_DRIFT") || (!rc && pairs.length !== rows.length);
  const identical = pairs.length > 0 && pairs.length === rows.length && pairs.every(p =>
    ["gainDb", "phaseDeg", "frequencyPpm", "vpp1Mv", "vpp2Mv", "dc1Mv", "dc2Mv"].every(k => !p[k]));
  return { mode: through ? "through" : rc ? "rc" : "paired", different, a: A.summary, b: B.summary,
    paired: pairs.length, outside, incomplete, identical, delta: stats(pairs),
    ...(rc ? { deltaFcHz: B.summary.rc.fcHz - A.summary.rc.fcHz } : {}), rows };
}

const show = x => x == null ? "—" : String(+x.toPrecision(6));
const labels = { gainDb: "Усиление, дБ", phaseDeg: "Фаза, °", frequencyPpm: "Частота, ppm",
  vpp1Mv: "Vpp CH1, мВ", vpp2Mv: "Vpp CH2, мВ", dc1Mv: "DC CH1, мВ", dc2Mv: "DC CH2, мВ" };
const reasons = { MISSING: "пропуск", NOT_ON_GRID: "вне сетки", FREQUENCY: "неверная частота",
  ORDER: "нарушен порядок измеренных частот", REPEATS: "неверное число повторов", VALUE: "неверное измерение" };
const explain = reason => !reason ? "OK" : reasons[reason] ?? reason.replace("REJECTED_", "отклонено, код ");

function printReport(r) {
  const showStats = data => {
    console.log("Показатель             N     Среднее         RMS       Макс. |x|   При Гц");
    for (const [k, s] of Object.entries(data)) console.log(labels[k].padEnd(19), String(s.n).padStart(4),
      show(s.mean).padStart(12), show(s.rms).padStart(12), show(s.maxAbs).padStart(14), s.hz);
  };
  console.log("CH2/CH1 · запаздывание CH2 отрицательно · пары по заданным Гц");
  if (r.different.length) console.log("Различия настроек RC", r.different.join(", "));
  for (const [name, run] of [["A", r.a], ["B", r.b]]) {
    const c = run.config;
    console.log("\n" + name, c.from + "…" + c.to, "Гц,", c.spacing, "· GEN", c.vpp, "В Vpp,", c.offset ?? 0,
      "В DC ·", c.wait, "мс · AVG", c.averages, "· принято", run.accepted, "из",
      run.recorded + (run.partial ? " · проход остановлен" : ""));
    if (run.rc) console.log("RC", run.rc.type, "· срез по модели", show(run.rc.fcHz), "Гц · пересечение",
      show(run.rc.crossingHz), "Гц · RMS остатков", show(run.rc.rmsDb), "дБ,", show(run.rc.rmsDeg), "°");
    if (run.outsideThroughHz) console.log("Прямое соединение · вне допусков",
      "(" + c.gainTol + " дБ, " + c.phaseTol + "°)", run.outsideThroughHz.length +
      (run.outsideThroughHz.length ? " · Гц " + run.outsideThroughHz.join(", ") : ""));
    showStats(run.errors);
  }
  console.log("\nРазности B − A · пар", r.paired, "из", r.rows.length, "· вне допусков A",
    "(" + r.a.config.gainTol + " дБ,", r.a.config.phaseTol + "°)", r.outside);
  if (r.mode === "rc") console.log("Изменение среза по модели", show(r.deltaFcHz), "Гц");
  showStats(r.delta);
  for (const row of r.rows) {
    if (row.status === "SKIPPED") {
      if (r.mode === "rc" && [row.a, row.b].every(s => !s || s === "NOT_ON_GRID")) continue;
      console.log(row.hz, "Гц · A", explain(row.a), "· B", explain(row.b));
    } else if (row.status === "FREQUENCY_DRIFT") console.log(row.hz, "Гц · расхождение частот > 2%");
    else if (row.status === "OUTSIDE") console.log(row.hz, "Гц · вне допуска", show(row.gainDb), "дБ,", show(row.phaseDeg), "°");
  }
  if (r.incomplete) console.log("Неполное сравнение. Проверьте пропуски и отклонённые точки.");
  if (r.identical) console.log("Все парные значения совпали. Проверьте, что это два независимых прохода.");
}

const usage = "node tools/bode-compare.mjs [--through | --rc] [--json] [--raw-ch2-ch1] A.csv B.csv";
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  try {
    const args = process.argv.slice(2), files = args.filter(s => !s.startsWith("--"));
    check(files.length === 2 && args.every(s => files.includes(s) ||
      ["--through", "--rc", "--json", "--raw-ch2-ch1"].includes(s)), usage);
    const [a, b] = files.map(file => {
      const info = statSync(file);
      check(info.isFile() && info.size <= limit, "Ожидается файл до 512 КиБ.");
      return readSweep(readFileSync(file), { rawCh2Ch1: args.includes("--raw-ch2-ch1") });
    });
    const result = compareSweeps(a, b, { through: args.includes("--through"), rc: args.includes("--rc") });
    if (args.includes("--json")) console.log(JSON.stringify(result, null, 2));
    else printReport(result);
    if (result.incomplete || result.outside || result.a.outsideThroughHz?.length || result.b.outsideThroughHz?.length)
      process.exitCode = 2;
  } catch (e) {
    console.error(e.message);
    process.exitCode = 1;
  }
}
