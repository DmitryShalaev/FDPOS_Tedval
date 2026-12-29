import { crc32 } from "./checksum.mjs";
import { driveSettings } from "./bode-generator.mjs";
import { GAIN_ONLY, gainOnly } from "./bode-point.mjs";

// JSON field names carry their units. Changing a display unit never
// scales the stored frequencies. Keep full JS number precision in all exports.
const PROFILE = "FDPOS.Bode.Profile";
const REFERENCE = "FDPOS.Bode.Reference";
const MAX_FILE = 512 * 1024;
const SETTINGS = {
  from: "fromHz", to: "toHz", fromUnit: "fromDisplayUnit", toUnit: "toDisplayUnit",
  points: "points", spacing: "spacing", vpp: "amplitudeVpp", wait: "waitMs",
  averages: "averages", refine: "refine", gainTol: "gainToleranceDb", phaseTol: "phaseToleranceDeg",
  offset: "offsetV"
};
const POINT = {
  hz: "setHz", measuredHz: "measuredHz", gain: "gainDb", phase: "phaseDeg",
  vpp1: "ch1Vpp", vpp2: "ch2Vpp", count: "repeatCount", gainSd: "gainSdDb",
  phaseSd: "phaseSdDeg", code: "rejectionCode", dc1: "ch1DcV", dc2: "ch2DcV"
};
const UNIT = ["Hz", "kHz", "MHz"];
const AVERAGES = [1, 2, 4, 8, 16, 32, "auto"];
const SOURCES = ["usb", "demo", "table", "external"];
const finite = Number.isFinite;
const encoder = new TextEncoder();

function check(ok, message) {
  if (!ok) throw new Error(message);
}

function between(value, min, max) {
  return finite(value) && value >= min && value <= max;
}

function tolerances(c) {
  check(between(c.gainTol, 1e-6, 100) && between(c.phaseTol, 1e-6, 180),
    "Укажите допуски от 0,000001 до 100 дБ и 180°.");
}

function acquisition(c) {
  check(Number.isInteger(c.wait) && between(c.wait, 0, 60_000), "Время установления должно быть от 0 до 60000 мс.");
  check(AVERAGES.includes(c.averages), "Недопустимое число усреднений.");
}

function validateSettings(c) {
  check(between(c?.from, 10, 30_000_000) && between(c.to, c.from, 30_000_000),
    "Диапазон частот должен лежать в пределах от 10 Гц до 30 МГц.");
  check(UNIT.includes(c.fromUnit) && UNIT.includes(c.toUnit), "Неизвестная единица частоты.");
  check(Number.isInteger(c.points) && between(c.points, 2, 501), "Выберите от 2 до 501 точки.");
  check(c.spacing === "log" || c.spacing === "linear", "Неизвестный шаг по частоте.");
  driveSettings({ vpp: c.vpp, offset: c.offset });
  check(typeof c.refine === "boolean", "Неверная настройка уточнения сетки.");
  acquisition(c);
  tolerances(c);
}

function validatePoints(points, source) {
  check(Array.isArray(points) && between(points.length, 1, 501), "Ожидается от 1 до 501 точки.");
  let previous = 0;
  for (const p of points) {
    check(between(p?.hz, 10, 50_000_000) && p.hz > previous,
      "Частоты должны возрастать в пределах от 10 Гц до 50 МГц.");
    previous = p.hz;
    check(Number.isInteger(p.code) && between(p.code, 0, 255), "Неверный код отклонения точки.");
    check(p.code !== GAIN_ONLY || (source === "table" && gainOnly(p)),
      "Точка без фазы должна содержать усиление из таблицы прибора.");
    check(p.code !== 0 || (finite(p.gain) && finite(p.phase)), "В принятой точке отсутствует усиление или фаза.");
    check([p.dc1, p.dc2].every(v => v == null || finite(v)), "Неверное значение DC канала.");
    for (const key of ["gain", "phase", "measuredHz", "vpp1", "vpp2", "gainSd", "phaseSd"]) {
      if (p[key] == null) continue;
      check(finite(p[key]) && (key === "gain" || key === "phase" || p[key] >= 0),
        "Неверное измерение в поле " + POINT[key] + ".");
    }
    check(p.count == null || (Number.isInteger(p.count) && between(p.count, 0, 32)), "Неверное число повторов.");
  }
}

// Only known fields cross the file boundary. UI state and sample buffers stay
// local. Optional readings can be absent or null, which is distinct from zero.
function fields(record, schema, reading = false) {
  check(record && typeof record === "object" && !Array.isArray(record), "Некорректная запись Боде.");
  const result = {};
  for (const [key, name] of Object.entries(schema)) {
    const source = reading ? name : key;
    if (Object.hasOwn(record, source)) result[reading ? key : name] = record[source];
  }
  if (reading) check(Object.keys(record).length === Object.keys(result).length, "Неизвестное поле или единица измерения.");
  return result;
}

// CRC-32/ISO-HDLC over the UTF-8 bytes of compact JSON before appending
// crc32. Detects accidental edits and truncation, does not authenticate origin.
function checksum(body) {
  return crc32(encoder.encode(JSON.stringify(body))).toString(16).padStart(8, "0");
}

function version(body) {
  return body.config?.offsetV !== undefined ||
    (Array.isArray(body.points) && body.points.some(p => p?.ch1DcV !== undefined || p?.ch2DcV !== undefined)) ? 2 : 1;
}

function writeJson(body) {
  body.version = version(body);
  return JSON.stringify({ ...body, crc32: checksum(body) }, null, 2) + "\n";
}

function readJson(input, format) {
  check((typeof input === "string" || input instanceof Uint8Array) && input.length <= MAX_FILE,
    "Ожидается JSON-файл Боде размером до 512 КиБ.");
  let doc;
  try {
    const text = typeof input === "string" ? input : new TextDecoder("utf-8", { fatal: true }).decode(input);
    doc = JSON.parse(text.replace(/^\uFEFF/, ""));
    // v1 strings are fixed ASCII tokens without spaces. A canonical spelling
    // prevents ambiguous duplicate keys and numeric overflow hidden by parse.
    check(text.replace(/\s/g, "") === JSON.stringify(doc), "JSON");
  } catch {
    throw new Error("Не удалось прочитать файл Боде. Проверьте поля JSON и кодировку UTF-8.");
  }
  check(doc?.format === format && doc.version === version(doc), "Ожидается файл " + format + " версии 1 или 2.");
  const { crc32, ...body } = doc;
  const expected = format === PROFILE ? ["format", "version", "config"] :
    ["format", "version", "source", "transfer", "phaseConvention", "config", "points"];
  check(Object.keys(body).length === expected.length && expected.every(k => Object.hasOwn(body, k)),
    "Состав полей файла Боде неверен.");
  check(typeof crc32 === "string" && checksum(body) === crc32, "Не совпала контрольная сумма CRC32 файла Боде.");
  return body;
}

export function encodeProfile(config) {
  validateSettings(config);
  return writeJson({ format: PROFILE, version: 1, config: fields(config, SETTINGS) });
}

export function decodeProfile(input) {
  const config = fields(readJson(input, PROFILE).config, SETTINGS, true);
  validateSettings(config);
  return config;
}

export function encodeReference(points, config) {
  const source = config?.source ?? null;
  check(source === null || SOURCES.includes(source), "Неизвестный источник эталона.");
  // Only an internal sweep has a complete set of generator parameters.
  const settings = source === "table" || source === "external" || config?.external ? null : config;
  if (settings != null) validateSettings(settings);
  validatePoints(points, source);
  return writeJson({
    format: REFERENCE, version: 1, source, transfer: "CH2/CH1", phaseConvention: "CH2_lag_negative",
    config: settings == null ? null : fields(settings, SETTINGS),
    points: points.map(p => fields(p, POINT))
  });
}

export function decodeReference(input) {
  const data = readJson(input, REFERENCE);
  const { source } = data;
  check(source === null || SOURCES.includes(source), "Неизвестный источник эталона.");
  check(data.transfer === "CH2/CH1" && data.phaseConvention === "CH2_lag_negative",
    "Неверный порядок каналов или знак фазы.");
  const config = data.config === null ? null : fields(data.config, SETTINGS, true);
  if (config) {
    check(source !== "external" && source !== "table", "Эталон содержит посторонние настройки генератора.");
    validateSettings(config);
    if (source) config.source = source;
  }
  check(Array.isArray(data.points) && data.points.length <= 501, "Неверный формат эталона Боде.");
  const points = data.points.map(p => fields(p, POINT, true));
  validatePoints(points, source);
  return { points, config, source };
}

function number(value) {
  if (value == null) return "";
  check(finite(value), "Ожидается числовое значение.");
  return String(value);
}

function comparisonSummary(points, config, comparison) {
  check(Array.isArray(comparison.rows) && comparison.rows.length === points.length,
    "Число строк сравнения не совпадает с числом измерений.");
  const counts = { PASS: 0, FAIL: 0, NO_REFERENCE: 0, REJECTED: 0 };
  for (const [i, row] of comparison.rows.entries()) {
    const comparable = row.status === "PASS" || row.status === "FAIL";
    check(typeof row.status === "string" && Object.hasOwn(counts, row.status) &&
      (row.status === "REJECTED") === (points[i].code !== 0), "Неверный результат сравнения.");
    if (comparable) {
      check(finite(row.gainDelta) && finite(row.phaseDelta), "Отсутствует отклонение от эталона.");
      const pass = Math.abs(row.gainDelta) <= config.gainTol && Math.abs(row.phaseDelta) <= config.phaseTol;
      check(pass === (row.status === "PASS"), "Обновите сравнение после изменения допусков.");
    }
    ++counts[row.status];
  }
  check(comparison.status === (counts.PASS === points.length ? "PASS" : "FAIL"),
    "Итог сравнения не соответствует результатам по точкам.");
  return [
    "Result=" + comparison.status + "; " + Object.entries(counts).map(([k, v]) => k + "=" + v).join("; "),
    "Reference_points=" + number(comparison.referenceCount) + "; interpolation=log_frequency; gap_bridging=none"
  ];
}

function markerLines(points, m) {
  if (!m) return [];
  const peak = points[m.peak];
  const mode = m.mode ?? "";
  check(["", "peak", "lf", "cursor"].includes(mode), "Неизвестный режим опорного уровня.");
  const lines = [
    "Reference_mode=" + mode + "; reference_dB=" + number(m.reference) +
      (mode === "cursor" ? "; cursor_Hz=" + number(points[m.cursor]?.hz) : ""),
    "Peak_Hz=" + number(peak?.hz) + "; peak_dB=" + number(peak?.gain) +
      "; resonance_candidate_Hz=" + number(m.resonance ? peak?.hz : null) + "; Q=" + number(m.q)
  ];
  for (const level of m.levels ?? []) {
    lines.push("Level_dB=" + number(level.db) + "; left_Hz=" + number(level.left) +
      "; right_Hz=" + number(level.right) + "; bandwidth_Hz=" + number(level.bw) +
      "; crossings_Hz=" + level.crossings.map(number).join(" "));
  }
  for (const item of m.margins ?? []) {
    lines.push(item.phaseMargin !== undefined ?
      "Unity_gain_Hz=" + number(item.hz) + "; loop_phase_margin_deg=" + number(item.phaseMargin) :
      "Phase_crossover_Hz=" + number(item.hz) + "; loop_gain_margin_dB=" + number(item.gainMargin));
  }
  if (m.delays) {
    check(Array.isArray(m.delays) && m.delays.length === points.length && m.delays.every((delay, i) =>
      delay === null || (finite(delay) && points[i - 1]?.code === 0 &&
      points[i].code === 0 && points[i + 1]?.code === 0)), "Проверьте оценки групповой задержки.");
    lines.push("Group_delay=three_point_derivative; unit=s; endpoints_and_gaps=blank");
  }
  return lines;
}

function describeSource(points, c) {
  const source = c.source ?? null;
  check(source === null || SOURCES.includes(source), "Неизвестный источник данных.");
  const external = source === "external" || c.external === true;
  const lines = ["Source=" + (source ?? "unspecified") + (source === "demo" ? "; SIMULATED" : "") +
    (external ? "; external_input" : "") + "; recorded_points=" + points.length];
  if (source === "table") {
    check(between(c.from, 10, 50e6) && between(c.to, c.from, 50e6), "Неверный диапазон частот таблицы.");
    check(c.vpp == null || (finite(c.vpp) && c.vpp >= 0), "Неверный размах в таблице прибора.");
    lines.push("From_Hz=" + c.from + "; to_Hz=" + c.to + "; frequencies=reconstructed" +
      (c.vpp == null ? "" : "; amplitude_Vpp=" + c.vpp));
  } else if (external) {
    check(between(c.from, 10, 30e6), "Проверьте частоту внешнего сигнала.");
    acquisition(c);
    lines.push("Input_Hz=" + c.from + "; wait_ms=" + c.wait + "; averages=" + c.averages);
  } else {
    validateSettings(c);
    lines.push("From_Hz=" + c.from + "; to_Hz=" + c.to + "; spacing=" + c.spacing +
      "; requested_points=" + (c.from === c.to ? 1 : c.points),
    "Amplitude_Vpp=" + c.vpp + "; offset_V=" + (c.offset ?? 0) +
    "; wait_ms=" + c.wait + "; averages=" + c.averages + "; refine=" + c.refine);
  }
  return lines;
}

function details(points, c, markers, comparison) {
  validatePoints(points, c.source);
  const lines = describeSource(points, c);
  if (points.some(gainOnly)) lines.push("Rejection_code_7=gain_only; phase_unavailable");
  if (c.partial) lines.push("Partial_sweep=true");
  if (comparison && comparison.referenceSource != null) {
    const source = comparison.referenceSource;
    check(SOURCES.includes(source), "Неизвестный источник эталона.");
    lines.push("Reference_source=" + source + (source === "demo" ? "; SIMULATED" : ""));
  }
  lines.push("Export_UTC=" + new Date().toISOString() + "; H=CH2/CH1; CH2_lag_negative");
  if (comparison || c.gainTol != null || c.phaseTol != null) {
    tolerances(c);
    lines.push("Tolerance_dB=" + c.gainTol + "; tolerance_deg=" + c.phaseTol);
  }
  if (comparison) lines.push(...comparisonSummary(points, c, comparison));
  return [...lines, ...markerLines(points, markers)];
}

function rows(points, config, comparison, separator, delays) {
  const frequency = config.source === "table" ? "Table_Hz" :
    config.source === "external" || config.external === true ? "Input_Hz" : "Set_Hz";
  const columns = ["Index", frequency, "Measured_Hz", "Gain_dB", "Phase_deg", "CH1_Vpp", "CH2_Vpp",
    "Repeat_count", "Gain_SD_dB", "Phase_SD_deg", "Rejection_code"];
  const withDc = points.some(p => p.dc1 !== undefined || p.dc2 !== undefined);
  if (withDc) columns.push("CH1_DC_V", "CH2_DC_V");
  if (comparison) columns.push("Reference_gain_dB", "Reference_phase_deg", "Delta_gain_dB", "Delta_phase_deg", "Result");
  if (delays) columns.push("Group_delay_s");
  const lines = [columns.join(separator)];
  for (const [i, p] of points.entries()) {
    const values = [i + 1, p.hz, p.measuredHz, p.gain, p.phase, p.vpp1, p.vpp2, p.count, p.gainSd, p.phaseSd, p.code];
    if (withDc) values.push(p.dc1, p.dc2);
    const r = comparison?.rows[i];
    if (r) values.push(r.referenceGain, r.referencePhase, r.gainDelta, r.phaseDelta);
    const cells = values.map(number);
    if (r) cells.push(r.status);
    if (delays) cells.push(number(delays[i]));
    lines.push(cells.join(separator));
  }
  return lines;
}

export function encodeCsv(points, config, markers, comparison) {
  const header = details(points, config, markers, comparison).map(line => "# " + line);
  return "\uFEFF" + [...header, ...rows(points, config, comparison, ";", markers?.delays), ""].join("\r\n");
}

// These are the paired, possibly averaged samples used by the PC estimator.
// Time zero is the first received sample, not the hardware trigger.
export function encodeWave(pair, source) {
  const { ch1, ch2, zero1, zero2, scale1, scale2, hz, rate, boxcar, reading } = pair;
  const ac = reading?.acCorrection;
  check(["demo", "usb", "external"].includes(source) && ch1 instanceof Uint16Array && ch2 instanceof Uint16Array &&
    ch1.length && ch1.length === ch2.length && (boxcar === undefined || (Number.isInteger(boxcar) && between(boxcar, 1, 50))) &&
    (ac == null || (finite(ac) && ac > 0)) &&
    [rate, hz, scale1, scale2].every(v => Number.isFinite(v) && v > 0) &&
    [zero1, zero2].every(Number.isFinite), "Неверные данные осциллограммы.");
  // Keep the sample columns and number of header lines stable. The AC
  // correction belongs to the sine fit and must never scale DC samples.
  const acquisition = "# Frequency_Hz=" + hz + "; Sample_rate_Hz=" + rate +
    "; CH1_zero_Q6=" + zero1 + "; CH1_scale_V_per_Q6=" + scale1 +
    "; CH2_zero_Q6=" + zero2 + "; CH2_scale_V_per_Q6=" + scale2 +
    (boxcar === undefined ? "" : "; Boxcar_samples=" + boxcar) +
    (reading?.measuredHz == null ? "" : "; Measured_Hz=" + number(reading.measuredHz)) +
    (ac == null ? "" : "; AC_amplitude_correction=" + ac);
  const lines = ["\uFEFF# Source=" + source + (source === "demo" ? "; SIMULATED" : ""),
    acquisition, "Time_s;CH1_V;CH2_V;CH1_Q6;CH2_Q6"];
  for (let i = 0; i < ch1.length; i++) {
    lines.push([i / rate, (ch1[i] - zero1) * scale1, (ch2[i] - zero2) * scale2, ch1[i], ch2[i]].join(";"));
  }
  return lines.join("\r\n") + "\r\n";
}

export function encodeReport(points, config, markers, comparison) {
  check(comparison, "Выберите эталон перед сохранением отчёта сравнения.");
  const header = details(points, config, markers, comparison);
  return ["DPOS350P Bode comparison", ...header, "", ...rows(points, config, comparison, "\t", markers?.delays), ""].join("\r\n");
}
