import { connectBode } from "./bode-usb.mjs";
import { createPulsePanel } from "./pulse-panel.mjs";
import { createScopePanel } from "./scope-panel.mjs";
import { createEventPanel } from "./fpga-panel.mjs";
import { createMeterPanel } from "./meter-panel.mjs";
import { runSweep, simulation } from "./bode-session.mjs";
import { createPlot } from "./bode-plot.mjs";
import { frequencyGap, gainOnly, hasGain } from "./bode-point.mjs";
import { prepareRC } from "./rc-view.mjs";
import { markers, compare, frequencyGrid, unwrapPhase, loopMargins, groupDelay, relativeResponse } from "./bode-analysis.mjs";
import { axisControls, waveHistory } from "./bode-view.mjs";
import { checkProbe, driveSettings, generatorLimits, offsetLimit } from "./bode-generator.mjs";
import { encodeReference, decodeReference, encodeProfile, decodeProfile, encodeCsv, encodeReport, encodeWave } from "./bode-files.mjs";

const $ = id => document.getElementById(id);
const fmt = (v, d = 2, unit = "") => !Number.isFinite(v) ? "—" : (Math.abs(v) < 0.5 * 10 ** -d ? 0 : v).toFixed(d) + unit;
const hz = v => !Number.isFinite(v) ? "—" : Math.abs(v) >= 1e6 ? fmt(v / 1e6, Number.isInteger(v) && v % 1000 ? 6 : 3, " МГц") :
  Math.abs(v) >= 1000 ? fmt(v / 1000, 3, " кГц") : fmt(v, Number.isInteger(v) ? 0 : 2, " Гц");
const units = { Hz: 1, kHz: 1000, MHz: 1e6, V: 1, mV: .001 };
const reason = ["OK", "Слабый или искажённый сигнал", "Частота вне допуска", "Мало отсчётов",
  "Нестабильные повторы", "Нет сходимости", "Нет пары", "Только усиление"];
const sources = { usb: "USB · GEN", demo: "ДЕМО", external: "Внешний сигнал", table: "Таблица прибора" };
let link, pending = false, demo = false, task, points = [], config, capture, reference, complete = false;
let cursor = -1, cursor2 = -1, mode = "both", redraw = 0, following = true;
let relative;
let viewScale = "log", unwrap = false, show1 = true, show2 = true, selectedHz;
const waves = waveHistory();
let refreshRecords = true;
let tolerance = { gainTol: 0.5, phaseTol: 2 };
const events = [];
const checkGen = "Проверьте выход GEN на приборе";
const screenHint = "Демо · Тяните трассу по вертикали. Колесо меняет развёртку, Ctrl + колесо меняет В/дел.";
let scopeMode = true, meterMode = false, pulseMode = false, eventMode = false, identified = false;
const panel = createScopePanel({ notify, save, reportError, onFailure: lostScreen });
const meter = createMeterPanel({ notify, save, reportError, onIdentify() { identified ||= 9; controls(); } });
const timeLabel = v => !Number.isFinite(v) ? "—" :
  Math.abs(v) >= 1 ? fmt(v, 4, " с") : Math.abs(v) >= .001 ? fmt(v * 1e3, 3, " мс") :
  Math.abs(v) >= .000001 ? fmt(v * 1e6, 3, " мкс") : fmt(v * 1e9, 2, " нс");

const pulse = createPulsePanel({ notify, save, fmt, timeLabel, onSourceChange() {
  controls();
  if (pulseMode) notify(guidance());
} });
const eventPanel = createEventPanel({ save, reportError, onChange:controls, onIdentify() { identified = 10; },
  openPwm
});
async function openPwm(record, trace, source) {
  if (pending || task || !eventMode) return;
  pulse.openRecord(record,trace,source);
  await switchTab(false,false,true);
}

function log(message) {
  events.push(new Date().toLocaleTimeString("ru-RU") + "  " + message);
  if (events.length > 1000) events.shift();
}
function notify(text, error = false) {
  $("notice").textContent = $("notice").title = text;
  $("notice").className = error ? "bad" : "";
  log(text);
}
function reportError(error) {
  if (error.name === "NotFoundError") return notify("Выбор прибора отменён.");
  if (error.name === "AbortError") return notify(link || demo ? "Остановлено. Сохранены только завершённые точки." : "Связь прервана. " + checkGen + ".", !link && !demo);
  const text = error.message || String(error);
  if ($("sheet").open) $("warning").textContent = text;
  notify(text, true);
}
function click(id, handler) {
  $(id).addEventListener("click", async () => {
    try { await handler(); } catch (e) { reportError(e); }
  });
}
function number(id, min, max, label, integer = false) {
  const input = $(id), s = input.value.trim().replace(",", ".");
  const value = /^[+-]?\d*\.?\d+$/.test(s) ? Number(s) : NaN;
  if (!(value >= min && value <= max) || (integer && !Number.isInteger(value))) {
    input.setAttribute("aria-invalid", "true");
    input.focus();
    throw new Error(label);
  }
  return value;
}
// Numeric validation for the generator is deferred until submission.
// Other panels validate inline and own their current aria-invalid state.
for (const input of document.querySelectorAll("#settings input, #pulseHz, #gainTol, #phaseTol"))
  input.addEventListener("input", () => input.removeAttribute("aria-invalid"));
for (const name of ["from", "to", "vpp", "offset", "pulse"]) {
  const select = $(name + "Unit");
  select.onchange = () => {
    const input = $(name === "pulse" ? "pulseHz" : name), value = Number(input.value.trim().replace(",", "."));
    if (Number.isFinite(value) && input.value.trim()) {
      input.value = +((value * units[select.dataset.previous]) / units[select.value]).toFixed(9);
    }
    select.dataset.previous = select.value;
    if (name === "vpp" || name === "offset") hintDrive();
  };
  select.dataset.previous = select.value;
}
function hintDrive() {
  const vpp = Number($("vpp").value.trim().replace(",", ".")) * units[$("vppUnit").value];
  const offset = Number($("offset").value.trim().replace(",", ".")) * units[$("offsetUnit").value];
  const limits = link?.limits || generatorLimits;
  const line = $("drive");
  line.className = "";
  const zeroOnly = !limits.maxOffsetMv;
  // Keep the user's value visible if a T8 profile is opened on T7.
  // Never silently change what the PC will drive.
  $("offset").readOnly = zeroOnly && offset === 0 && !!$("offset").value.trim();
  $("offset").title = zeroOnly ? "Подключённый прибор допускает только 0 В" :
    "Для этого размаха до ±" + offsetLimit(Math.round(vpp * 1000), limits) / 1000 + " В";
  try {
    if (!$("offset").value.trim()) throw new Error("Укажите сдвиг GEN в вольтах.");
    driveSettings({ vpp, offset }, limits);
    const volts = v => fmt(v, Math.abs(v * 1000 - Math.round(v * 1000)) < 1e-8 ? 3 : 4, " В");
    line.textContent = (zeroOnly ? link.version + " · " : "") + "GEN  " + volts(offset - vpp / 2) + " … " + volts(offset + vpp / 2);
  } catch (error) {
    line.textContent = error.message;
    line.className = "bad";
  }
}
$("offset").oninput = $("vpp").oninput = hintDrive;
$("zeroOffset").onclick = () => {
  $("offset").value = "0.000";
  $("offset").removeAttribute("aria-invalid");
  hintDrive();
};
$("preset").onchange = () => {
  const select = $("preset"), choice = select.value;
  if (!choice) return;
  select.value = "";
  const ranges = { audio: [20, 20000], low: [10, 100000], radio: [100000, 30e6], all: [10, 30e6],
    cursors: [points[cursor]?.hz, points[cursor2]?.hz].sort((a, b) => a - b) };
  const [a, b] = ranges[choice];
  if (!a || !b || a === b || b > 30e6) return notify("Выберите C1 и C2 на разных частотах до 30 МГц.", true);
  for (const [id, f] of [["from", a], ["to", b]]) {
    const unit = f >= 1e6 ? "MHz" : f >= 1000 ? "kHz" : "Hz";
    const field = $(id + "Unit");
    field.value = field.dataset.previous = unit;
    $(id).value = f / units[unit];
    $(id).removeAttribute("aria-invalid");
  }
  notify("Следующий проход  " + hz(a) + " … " + hz(b));
};
function readConfig(single, external, profile = false) {
  const fromUnit = $("fromUnit").value, toUnit = $("toUnit").value;
  const frequency = (key, unit) => Math.round(number(key, 10 / units[unit], 30e6 / units[unit],
    "Укажите частоту от 10 Гц до 30 МГц.") * units[unit]);
  const from = frequency("from", fromUnit), to = single ? from : frequency("to", toUnit);
  if (to < from) throw new Error("Конечная частота ниже начальной.");
  const voltage = (key, min, max, error) => {
    const unit = units[$(key + "Unit").value];
    return +(number(key, min / unit, max / unit, error) * unit).toPrecision(14);
  };
  const vpp = external ? null : voltage("vpp", 0.01, 5, "Размах GEN от 0,010 до 5 В.");
  const offset = external ? 0 : voltage("offset", -2.5, 2.5, "Смещение GEN от −2,5 до +2,5 В.");
  driveSettings({ external, vpp, offset }, profile ? generatorLimits : link?.limits);
  return {
    from, to, fromUnit, toUnit, spacing: $("spacing").value, vpp, offset,
    points: single ? 2 : number("points", 2, 501, "Укажите целое число точек от 2 до 501.", true),
    wait: number("wait", 0, 60000, "Укажите целую паузу от 0 до 60000 мс.", true),
    averages: Number($("averages").value) || "auto", refine: !single && $("refine").checked,
    source: demo ? "demo" : external ? "external" : "usb", external, ...tolerance
  };
}
function loadProfile(c) {
  for (const key of ["from", "to"]) {
    const select = $(key + "Unit");
    select.value = select.dataset.previous = c[key + "Unit"];
    $(key).value = +(c[key] / units[select.value]).toFixed(9);
  }
  for (const id of ["points", "spacing", "vpp", "wait", "averages"]) $(id).value = c[id];
  for (const id of ["vppUnit", "offsetUnit"]) $(id).value = $(id).dataset.previous = "V";
  $("offset").value = c.offset ?? 0;
  hintDrive();
  $("refine").checked = c.refine;
  tolerance = { gainTol: c.gainTol, phaseTol: c.phaseTol };
  document.querySelectorAll("#settings [aria-invalid]").forEach(el => el.removeAttribute("aria-invalid"));
}
function controls() {
  const busy = pending || !!task;
  const bodeMode = !scopeMode && !meterMode && !pulseMode && !eventMode;
  const canMeasure = bodeMode && (link?.capture || demo);
  $("eventTab").disabled = $("scopeTab").disabled = $("pulseTab").disabled = $("bodeTab").disabled = $("meterTab").disabled = $("tryBode").disabled = busy;
  $("scopeTab").setAttribute("aria-pressed", scopeMode);
  $("bodeTab").setAttribute("aria-pressed", bodeMode);
  $("meterTab").setAttribute("aria-pressed", meterMode);
  $("pulseTab").setAttribute("aria-pressed", pulseMode);
  $("pulsePanel").hidden = !pulseMode;
  $("eventTab").setAttribute("aria-pressed",eventMode);
  $("eventPanel").hidden = !eventMode;
  pulse.controls(busy, pulseMode && !!task, link);
  $("pulseStop").disabled = !!task?.signal.aborted;
  $("scopePanel").hidden = !scopeMode;
  $("bodePanel").hidden = !bodeMode;
  $("meterPanel").hidden = !meterMode;
  $("settings").disabled = busy;
  $("preset").disabled = busy;
  hintDrive();
  $("connect").disabled = $("startUsb").disabled = busy;
  $("connect").querySelector("span").textContent = link ? "Отключить" : "Подключить USB";
  $("connect").classList.toggle("connected", !!link);
  const simulated = eventMode ? eventPanel.demo : meterMode ? meter.demo : pulseMode ? !!pulse.demo : demo && bodeMode;
  $("link").textContent = link ? (identified ? "DPOS350P · T"+identified : link.capture ? "DPOS350P · USB " + link.version + (link.version === "T8" ? "+" : "") : "USB · только экран") : simulated ? "ДЕМО · без USB" : "USB отключён";
  if (link && ((eventMode && eventPanel.demo) || (pulseMode && pulse.offline && pulse.demo))) $("link").textContent += " · ДЕМО";
  $("link").className = link ? "ok" : simulated ? "gain" : "";
  $("fetch").disabled = !bodeMode || !link?.table || busy;
  $("models").hidden = !demo;
  $("modelToggle").hidden = !!link;
  $("modelToggle").disabled = $("demo").disabled = busy;
  $("modelToggle").textContent = demo ? "Выйти" : "Демо";
  $("modelToggle").title = demo ? "Выйти из демо" : "Демонстрационный проход";
  for (const id of ["run", "single", "external"]) $(id).disabled = busy || !canMeasure;
  for (const id of ["files", "reference", "journal", "help"]) $(id).disabled = busy;
  for (const id of ["csv", "png", "data", "saveCsv", "savePng"]) $(id).disabled = !points.length || busy;
  for (const id of ["saveRef", "store"]) $(id).disabled = !points.length || !complete || busy;
  $("report").disabled = !complete || !points.length || !reference || busy;
  $("margins").disabled = !complete || points.length < 2 || busy;
  $("relative").disabled = !complete || !points.length || busy;
  $("saveWave").disabled = !capture || busy;
  $("removeRef").disabled = !reference;
  $("run").hidden = !!task;
  $("run").textContent = link ? "▶  Проход с GEN" : "▶  Начать проход";
  $("stop").hidden = !task;
  $("stop").disabled = !!task?.signal.aborted;
  $("welcome").hidden = !!(link || demo || points.length || reference || task);
}
function derive() {
  const m = markers(points, $("base").value, cursor);
  m.delays = groupDelay(points, config?.source === "table");
  if (reference) m.referenceDelays = groupDelay(reference.points, reference.source === "table");
  const comparison = reference && points.length && complete ? compare(points, reference.points,
    { ...tolerance, referenceUnwrapped: reference.source === "table" }) : null;
  if (comparison) comparison.referenceSource = reference.source;
  return { m, comparison };
}
const updateAxes = axisControls(() => plot, reportError);
const plot = createPlot($("plot"), (index, second) => {
  following = false;
  if (second) cursor2 = index;
  else {
    cursor = index;
    selectedHz = waves.get(points[index]?.hz) ? points[index].hz : undefined;
  }
  schedule();
}, updateAxes);
function activeRecord() {
  return waves.get(selectedHz) || capture;
}
function updateRecords() {
  if (mode !== "wave") return;
  const menu = $("recordHz");
  // Avoid rebuilding a list of up to 501 options on every live capture.
  menu.disabled = !!task || !capture;
  if (task) {
    const current = waves.get(selectedHz) ? String(selectedHz) : "";
    if (menu.length !== 1 || menu.value !== current) {
      menu.replaceChildren(new Option(current ? hz(selectedHz) : "Последняя", current));
      refreshRecords = true;
    }
    return;
  }
  if (refreshRecords) {
    menu.replaceChildren(new Option("Последняя", ""),
      ...waves.frequencies().map(f => new Option(hz(f), f)));
    refreshRecords = false;
  }
  menu.value = waves.get(selectedHz) ? String(selectedHz) : "";
}
$("recordHz").onchange = () => {
  selectedHz = Number($("recordHz").value) || undefined;
  const index = points.findIndex(p => p.hz === activeRecord()?.hz);
  if (index >= 0) { cursor = index; following = false; }
  schedule();
};
click("xScale", () => { viewScale = viewScale === "log" ? "linear" : "log"; schedule(); });
click("unwrap", () => {
  if (relative) relative.unwrap = !relative.unwrap;
  else unwrap = !unwrap;
  schedule();
});
click("alignChannels", plot.alignChannels);
for (const n of [1, 2]) click("legend" + n, () => {
  if (relative) {
    relative.trace = relative.trace === "both" ? (n === 1 ? "gain" : "phase") : "both";
    schedule();
    return;
  }
  if (mode !== "volts" && mode !== "wave") {
    setMode(mode === "both" || mode === "split" ? (n === 1 ? "gain" : "phase") : "both");
    return;
  }
  if (n === 1) { show1 = !show1; if (!show1) show2 = true; }
  else { show2 = !show2; if (!show2) show1 = true; }
  schedule();
});
function schedule() {
  if (!redraw) redraw = requestAnimationFrame(render);
}
function row(name, values, classes = []) {
  const nodes = values.map((value, i) => {
    const node = document.createElement(i ? "span" : "b");
    node.textContent = value;
    node.className = classes[i] || "";
    return node;
  });
  $(name).replaceChildren(...nodes);
}
function render() {
  redraw = 0;
  const { m: original, comparison } = derive();
  const series = relative?.points ?? points;
  const m = relative ? markers(series, $("base").value, cursor) : original;
  const trace = relative?.trace ?? mode;
  const continuous = relative?.unwrap ?? unwrap;
  const volts = mode === "volts" || mode === "wave";
  const delay = mode === "delay";
  const native = !relative && config?.source === "table";
  const displayed = continuous && !native ? unwrapPhase(series) : series;
  const baseline = relative ? null : (native || unwrap) && reference && reference.source !== "table" ?
    unwrapPhase(reference.points) : reference?.points;
  const a = displayed[cursor], b = displayed[cursor2];
  const pair = activeRecord();
  const delta = (key, valid) => valid && Number.isFinite(a?.[key]) && Number.isFinite(b?.[key]) ? b[key] - a[key] : null;
  const ok = a?.code === 0 && b?.code === 0;
  const diff = { hz: delta("hz", true), gain: delta("gain", hasGain(a) && hasGain(b)), phase: delta("phase", ok),
    vpp1: delta("vpp1", true), vpp2: delta("vpp2", true) };
  // PC phases are principal angles. Native tables preserve unwrapped turns.
  if (!native && !continuous && Math.abs(diff.phase) > 180) diff.phase -= Math.sign(diff.phase) * 360;
  // Absolute turns on opposite sides of a gap belong to different branches.
  if (ok && (native || continuous)) {
    const end = Math.max(cursor, cursor2);
    for (let i = Math.min(cursor, cursor2) + 1; i <= end; ++i) {
      const p = displayed[i];
      if (p.code || p.phaseBreak || frequencyGap(displayed[i - 1], p)) {
        diff.phase = null;
        break;
      }
    }
  }
  if (mode === "wave") {
    const reading = pair?.reading;
    row("c1", ["f", hz(pair?.hz), "Размах", "DC"]);
    for (const n of [1, 2]) {
      const name = "ch" + n;
      row(n === 1 ? "c2" : "delta", ["CH" + n, n === 1 ? "Вход" : "Выход",
        fmt(reading?.["vpp" + n], 4, " В"), fmt(reading?.["dc" + n], 4, " В")], [name, "", name, name]);
    }
  } else for (const [id, label, p] of [["c1", "C1", a], ["c2", "C2", b], ["delta", "Δ", diff]]) {
    if (delay) {
      const first = m.delays[cursor], second = m.delays[cursor2];
      const seconds = id === "c1" ? first : id === "c2" ? second :
        Number.isFinite(first) && Number.isFinite(second) ? second - first : null;
      row(id, [label, hz(p?.hz), timeLabel(seconds), fmt(p?.code ? null : p?.phase, 2, "°")], ["", "", "ok", "phase"]);
    } else if (volts) row(id, [label, hz(p?.hz), fmt(p?.vpp1, 4, " В"), fmt(p?.vpp2, 4, " В")], ["", "", "ch1", "ch2"]);
    else row(id, [label, hz(p?.hz), fmt(p?.code && !gainOnly(p) ? null : p?.gain, relative ? 3 : 2, " дБ"),
      fmt(p?.code ? null : p?.phase, relative ? 3 : 2, "°")], ["", "", "gain", "phase"]);
  }
  let detail = "Щелчок — C1, Shift + щелчок — C2. Колесо меняет масштаб.";
  if (relative) {
    detail = "Относительно эталона · пар " + relative.matched + " из " + points.length +
      (a?.code ? " · C1 без пары" : "") + ". Статус и CSV относятся к исходным точкам.";
  } else if (a) {
    detail = a.code ? reason[a.code] || "Пропуск" : "CH1 " + fmt(a.vpp1, 4, " В") + "    CH2 " + fmt(a.vpp2, 4, " В");
    if (a.count) detail += "    n = " + a.count;
    if (a.gainSd != null) detail += "    σ " + fmt(a.gainSd, 3, " дБ") + " / " + fmt(a.phaseSd, 3, "°");
    if (config.source === "table") detail = gainOnly(a) ? "Таблица прибора · фаза не определена, усиление сохранено" :
      a.code ? "Пропуск в таблице прибора" : "Таблица прибора · амплитуды каналов не передаются";
  }
  if (mode === "wave") {
    const reading = pair?.reading;
    detail = pair ? pair.ch1.length + " отсч. · " + hz(pair.rate) + " · " +
      (reading?.code ? reason[reading.code] : "f изм. " + hz(reading?.measuredHz)) +
      (pair.repeats > 1 ? " · Повтор " + pair.repeats + " из " + pair.repeats : "") :
      "Осциллограммы доступны после измерения в Studio.";
  }
  if (mode !== "wave" && !native) {
    const first = points[cursor]?.measuredHz, second = points[cursor2]?.measuredHz;
    const measured = f => fmt(f, 2, " Гц");
    if (Number.isFinite(first) || Number.isFinite(second)) {
      detail += " · f изм. C1 " + measured(first);
      if (cursor !== cursor2) {
        detail += " · C2 " + measured(second);
        if (Number.isFinite(first) && Number.isFinite(second)) detail += " · Δ " + measured(second - first);
      }
    }
  }
  $("details").textContent = detail;
  $("baseDb").textContent = fmt(m.reference, 2, " дБ");
  $("bounds").replaceChildren(...m.levels.map(l => {
    const el = document.createElement("div");
    el.className = "row";
    const text = l.crossings.map(hz);
    const bounds = [l.left, l.right].filter(Number.isFinite).map(hz);
    for (const s of [l.db + " дБ", bounds.join("  ·  ") + (text.length > bounds.length ? "  +" + (text.length - bounds.length) : "") || "—"]) {
      const span = document.createElement("span");
      span.textContent = s;
      el.append(span);
    }
    el.title = text.join(", ");
    return el;
  }));
  const peak = series[m.peak];
  const band = m.levels[0];
  if (complete && points.length === 1) {
    const p = series[0];
    $("peak").textContent = "Частота " + hz(p.measuredHz || p.hz);
    $("quality").textContent = p.code && !gainOnly(p) ? reason[p.code] || "Пропуск" :
      fmt(p.gain, 3, " дБ") + "   " + fmt(p.phase, 2, "°");
  } else {
    $("peak").textContent = (m.resonance ? "Резонанс " : "Пик ") + hz(peak?.hz) + "   " + fmt(peak?.gain, 2, " дБ");
    $("quality").textContent = band.crossings.length === 1 && (band.left ?? band.right) != null ?
      "Срез −3 дБ   " + hz(band.left ?? band.right) :
      "Полоса " + hz(band.bw) + "   Q " + fmt(m.q);
  }
  $("legend1").textContent = relative ? "━ H/H₀, дБ" : delay ? "━ Групповая задержка" : volts ? "━ CH1, В" : "━ Усиление, дБ";
  $("legend2").textContent = relative ? "━ Δφ, °" : volts ? "━ CH2, В" : "━ Фаза, °";
  $("legend1").className = delay ? "ok" : volts ? (show1 ? "ch1" : "ch1 muted") : "gain";
  $("legend2").className = volts ? (show2 ? "ch2" : "ch2 muted") : "phase";
  $("legend1").title = $("legend2").title = volts ? "Показать или скрыть канал" : "Выделить кривую или вернуть обе";
  $("legend1").hidden = trace === "phase";
  $("legend2").hidden = trace === "gain" || delay;
  $("xScale").hidden = mode === "wave";
  $("xScale").textContent = viewScale === "log" ? "X · Лог" : "X · Лин";
  $("unwrap").hidden = volts || delay || trace === "gain" || native;
  $("margins").hidden = volts || !!relative;
  $("unwrap").setAttribute("aria-pressed", continuous);
  $("unwrap").textContent = continuous ? "Развёрнутая фаза" : "Фаза ±180°";
  $("recordHz").hidden = mode !== "wave";
  $("alignChannels").hidden = mode !== "wave" || !pair || !show1 || !show2;
  updateRecords();
  $("refName").textContent = $("refName").title = !reference ? "" :
    (relative ? "H₀ · " : mode === "wave" ? "Эталон АЧХ/ФЧХ " : "┄ Эталон ") + reference.name;
  $("result").textContent = comparison?.status || "";
  $("result").title = relative ? "Сравнение исходных точек с эталоном, включая интерполяцию" : "";
  $("result").className = comparison?.status === "PASS" ? "ok" : "bad";
  $("source").textContent = config ? sources[config.source] + (config.source === "demo" ? " · " + config.model : "") : "";
  $("source").className = config?.source === "demo" ? "demo" : "";
  $("empty").hidden = !$("welcome").hidden || (delay ? (m.delays.some(Number.isFinite) || !!m.referenceDelays?.some(Number.isFinite)) :
    !volts || !!pair || (mode === "volts" && !!baseline?.some(p => Number.isFinite(p.vpp1))));
  $("empty").textContent = delay ? "Для задержки нужны три соседние точки с фазой" :
    mode === "wave" ? "Ожидание пары CH1 и CH2" : "Нет данных о размахе каналов";
  $("plot").setAttribute("aria-label", relative ? "АЧХ и ФЧХ относительно эталона" : "График измерений Боде");
  plot.draw({ points: displayed, reference: baseline, markers: m, cursor, cursor2, mode: trace, relative: !!relative, capture: pair,
    show1, show2, unwrap: continuous || native, referenceUnwrapped: unwrap || native || reference?.source === "table",
    spacing: viewScale, from: config?.from, to: config?.to });
}

function progress(n, total, status) {
  $("progress").textContent = status;
  $("count").textContent = n + " / " + total;
  const bar = document.querySelector("progress");
  bar.max = total;
  bar.value = n;
}
function resetData(c) {
  if (relative) setMode("both");
  points = [];
  waves.clear();
  refreshRecords = true;
  selectedHz = capture = undefined;
  viewScale = c.spacing;
  complete = false;
  config = c;
  following = true;
  cursor = cursor2 = -1;
  plot.reset("x");
  schedule();
}
function automaticCursors() {
  if (!following || !points.length) return;
  const m = markers(points), { left, right } = m.levels[0];
  const nearest = f => points.reduce((best, p, i) =>
    hasGain(p) && Math.abs(p.hz - f) < Math.abs(points[best].hz - f) ? i : best, Math.max(0, m.peak));
  cursor = left != null && right != null ? nearest(left) : Math.max(0, m.peak);
  cursor2 = right != null || left != null ? nearest(right ?? left) : points.length - 1;
}
function finishTask() {
  task = null;
  if (link && !link.device.opened) link = null;
  controls();
  schedule();
}
async function run(single = false, external = false) {
  if (scopeMode || meterMode || pulseMode || eventMode || task || pending || (!link?.capture && !demo)) return;
  const c = readConfig(single, external);
  if (demo) c.model = $("model").selectedOptions[0].text;
  const grid = frequencyGrid(c);
  const started = performance.now();
  task = new AbortController();
  resetData(c);
  controls();
  progress(0, grid.length, "Подготовка");
  notify(sources[c.source] + " · " + hz(grid[0]) + (grid.length > 1 ? " — " + hz(grid.at(-1)) : "") +
    (external ? " · GEN без изменений" : " · " + fmt(c.vpp, 3, " Вп-п") + " · DC " + fmt(c.offset, 3, " В")));
  try {
    await runSweep(demo ? simulation($("model").value) : link, c, {
      signal: task.signal,
      onProgress({ hz: f, repeat, total }) {
        progress(points.length, total, hz(f) + (repeat > 1 ? " ×" + repeat : ""));
      },
      onPoint(data) {
        points = data.points;
        const p = points[data.at];
        capture = data.capture;
        waves.add(p.hz, capture);
        refreshRecords = true;
        if (p.code) log(hz(p.hz) + " · " + reason[p.code]);
        if (following) {
          cursor = data.at;
          cursor2 = 0;
        } else {
          if (cursor >= data.at) ++cursor;
          if (cursor2 >= data.at) ++cursor2;
        }
        progress(points.length, data.total, hz(p.hz));
        schedule();
      }
    });
    complete = true;
    const rejected = points.filter(p => p.code).length;
    const probe = checkProbe(c, points);
    progress(points.length, points.length, "Завершено");
    // STOP confirms the end of the session, not the voltage at the connector.
    notify((demo ? "Демо" : external ? "GEN без изменений" : checkGen) + " · " +
      fmt((performance.now() - started) / 1000, 1, " с") + " · Пропуски " + rejected +
      (grid.length < c.points && !single && c.from !== c.to ? " · Совпадающие частоты объединены" : "") +
      (probe ? " · Размах CH1 сильно отличается от GEN. Проверьте делители щупов и нагрузку." : ""), rejected > 0 || probe);
  } catch (e) {
    $("progress").textContent = "Прервано";
    if (c.source !== "usb" || !link?.device.opened) throw e;
    if (e.name === "AbortError") notify("Остановлено. " + checkGen + ". Сохранены только завершённые точки.");
    else notify((e.message || String(e)) + " " + checkGen + ".", true);
  } finally {
    automaticCursors();
    finishTask();
  }
}
function stop() {
  if (task && !task.signal.aborted) {
    task.abort();
    if (pulseMode) {
      $("pulseStop").disabled = true;
      notify("Остановка ШИМ…");
    } else {
      $("stop").disabled = true;
      $("progress").textContent = "Остановка";
    }
  }
}
click("run", () => run());
click("single", () => run(true));
click("external", () => run(true, true));
click("stop", stop);
click("pulseStop", stop);
click("pulseExport", () => pulse.exportSeries());
click("pulseWave", () => pulse.exportWave());
click("pulseRun", async () => {
  if (!pulseMode || pulse.offline || pending || task || (link && !link.capture)) return;
  const factor = units[$("pulseUnit").value];
  const target = number("pulseHz", 10 / factor, 30e6 / factor,
    "Частота ШИМ от 10 Гц до 30 МГц.") * factor;
  const f = Math.round(target);
  if (Math.abs(f - target) > 1e-7) throw new Error("Укажите частоту с шагом в 1 Гц.");
  task = new AbortController();
  controls();
  try {
    await pulse.run(link, f, task.signal);
  } catch (e) {
    if (e.name === "AbortError") notify("Измерение ШИМ остановлено.");
    else throw e;
  } finally { finishTask(); }
});
document.addEventListener("keydown", e => { if (e.key === "Escape") stop(); });
window.addEventListener("pagehide", () => {
  stop();
  if (scopeMode) panel.leave().catch(reportError);
  if (meterMode) meter.leave().catch(reportError);
  if (eventMode) eventPanel.leave().catch(reportError);
});
function guidance() {
  if (eventMode) return link ? "На Plus T10 выберите «ACQ → Сегменты FPGA», вернитесь к сетке и нажмите «Считать кадр»." :
    "Сегменты FPGA · Выберите запись по номеру. Стрелки на графике двигают курсор по отсчётам.";
  if (pulseMode && pulse.offline) return pulse.guidance;
  if (pulseMode) return link ? (link.capture ?
    "ШИМ · Измерение запускается с основной сетки. GEN не переключается." :
    "Для ШИМ нужна поддержка парного захвата по USB.") :
    "ШИМ · Подключите прибор или запустите демо с двумя импульсными сигналами.";
  if (meterMode) return !link ? (meter.demo ? "Демо вольтметра · Данные моделируются на ПК." : "USB отключён. Последние показания можно сохранить в CSV.") :
    "Для работы с вольтметром вернитесь к сетке прибора. Пауза останавливает только запись на ПК.";
  if (scopeMode) return !link ? screenHint : !link.display.touch ? "USB · Прибор передаёт только изображение." :
    "Управление на экране прибора. Для перемещения увеличенного изображения включите «Сдвиг».";
  if (link && !link.capture) return "Для Боде требуется Plus T7 или новее. Подключённая прошивка поддерживает только экран.";
  return "CH1 — вход цепи, CH2 — выход. Отставание CH2 даёт отрицательную фазу.";
}
async function switchTab(scope, measuring = false, pulses = false, segments = false) {
  if (pending || task || (scopeMode === scope && meterMode === measuring && pulseMode === pulses && eventMode === segments)) return;
  pending = true;
  controls();
  try {
    // Let FDSS finish END and release any in-flight touch before enabling
    // measurement commands. The device remains claimed by this window.
    if (scopeMode) await panel.leave();
    if (meterMode) await meter.leave();
    if (eventMode) await eventPanel.leave();
    scopeMode = scope;
    meterMode = measuring;
    pulseMode = pulses;
    eventMode = segments;
    controls();
    if (scope) await panel.enter(link?.display);
    if (eventMode) await eventPanel.enter(link?.display);
    if (meterMode) await meter.enter(link?.display);
    if (!meterMode || !link || identified) notify(guidance(), !!link && !link.capture && !scope);
  } catch (error) {
    if (scopeMode && link) await lostScreen(error);
    else reportError(error);
  } finally {
    pending = false;
    controls();
    schedule();
  }
}
click("scopeTab", () => switchTab(true));
click("meterTab", () => switchTab(false, true));
click("pulseTab", () => switchTab(false, false, true));
click("eventTab", () => switchTab(false, false, false, true));
click("bodeTab", () => switchTab(false));
click("tryBode", async () => {
  if (link || task || pending) return;
  await switchTab(false);
  if (!scopeMode && !demo) await toggleDemo();
});
async function lostScreen(error) {
  const old = link;
  if (!old || !scopeMode) return;
  link = null;
  identified = false;
  await old.close().catch(() => {});
  await panel.enter();
  controls();
  log(error.message || String(error));
  notify("Передача экрана прервана. Проверьте кабель и подключитесь снова. При повторной ошибке выберите EP0.", true);
}
async function toggleConnect() {
  if (pending || task) return;
  pending = true;
  controls();
  $("link").textContent = link ? "Отключение…" : "Выбор прибора…";
  $("link").setAttribute("aria-busy", "true");
  try {
    if (link) {
      const old = link;
      try {
        if (scopeMode) await panel.leave();
        if (meterMode) await meter.leave();
        if (eventMode) await eventPanel.leave();
      } finally {
        link = null;
        identified = false;
        if (scopeMode) await panel.enter();
        if (meterMode) await meter.enter(null, true);
        if (eventMode) await eventPanel.enter();
        await old.close();
      }
      notify("USB отключён. " + guidance());
    } else {
      identified = false;
      link = await connectBode(navigator.usb, { allowDisplayOnly: true }).catch(error => {
        if (error.name === "SecurityError" || error.name === "NotAllowedError") {
          throw new Error("Браузер заблокировал доступ. Разрешите USB для Studio в Edge или Chrome.");
        }
        throw error;
      });
      demo = false;
      if (scopeMode) {
        try {
          await panel.leave();
          await panel.enter(link.display);
        } catch (error) { return await lostScreen(error); }
      }
      if (meterMode) await meter.enter(link.display);
      if (eventMode) await eventPanel.enter(link?.display);
      if (link && (!meterMode || identified)) notify(guidance(), !scopeMode && !link.capture);
    }
  } finally {
    pending = false;
    $("link").removeAttribute("aria-busy");
    controls();
    schedule();
  }
}
click("connect", toggleConnect);
click("startUsb", toggleConnect);
navigator.usb?.addEventListener("disconnect", async e => {
  if (!link || link.device !== e.device) return;
  stop();
  link = null;
  identified = false;
  if (meterMode) await meter.enter(null, true);
  if (eventMode) { await eventPanel.leave(); await eventPanel.enter(); }
  if (scopeMode) {
    pending = true;
    controls();
    await panel.leave().catch(() => {});
    await panel.enter();
    pending = false;
  }
  notify("USB отключён. " + checkGen + ".", true);
  controls();
});
click("fetch", async () => {
  if (scopeMode || meterMode || pulseMode || eventMode || pending || task || !link?.table) return;
  task = new AbortController();
  controls();
  try {
    const data = await link.table(task.signal);
    task.signal.throwIfAborted();
    resetData({ source: "table", spacing: "log", from: data.from, to: data.to, points: data.rows, vpp: data.mv / 1000 || null });
    points = data.points;
    complete = true;
    automaticCursors();
    progress(points.length, points.length, "С прибора");
    const partial = points.filter(gainOnly).length;
    notify("Прочитано строк " + data.rows + " · Частот " + points.length +
      " · Пропусков " + (points.filter(p => p.code).length - partial) +
      (partial ? " · Только усиление " + partial : ""));
    if (mode === "wave" || mode === "volts") setMode("both");
  } finally { finishTask(); }
});
async function toggleDemo() {
  if (scopeMode || meterMode || pulseMode || eventMode || link || task || pending) return;
  demo = !demo;
  controls();
  if (demo) await run();
  else notify("Деморежим выключен. Для измерения подключите прибор.");
}
click("demo", toggleDemo);
click("modelToggle", toggleDemo);
function setMode(next) {
  if (next === "relative") {
    if (relative || !complete) return;
    const data = relativeResponse(points, config, reference);
    if (!data.matched) {
      show("ref", "Относительно эталона");
      $("warning").textContent = data.reason;
      return;
    }
    relative = { ...data, trace: "both", unwrap: false };
  } else relative = null;
  mode = next;
  for (const b of document.querySelectorAll("[data-mode]")) b.setAttribute("aria-pressed", String(b.dataset.mode === mode));
  schedule();
}
for (const b of document.querySelectorAll("[data-mode]")) b.onclick = () => setMode(b.dataset.mode);
click("reset", plot.reset);
$("base").onchange = schedule;

function table() {
  const { comparison, m } = derive();
  prepareRC(points, config.source, { save, fmt, hz, timeLabel });
  const t = document.createElement("table");
  const headings = ["№", "Задано, Гц", "Изм., Гц", "дБ", "Фаза, °", "Групповая задержка", "Vpp1, В", "Vpp2, В", "DC1, В", "DC2, В", "n", "σ дБ", "σ °", "Статус"];
  if (comparison) headings.push("Δ дБ", "Δ °", "Эталон");
  const head = t.createTHead().insertRow();
  for (const title of headings) {
    const cell = document.createElement("th");
    cell.textContent = title;
    head.append(cell);
  }
  const body = t.createTBody();
  for (const [i, p] of points.entries()) {
    const r = comparison?.rows[i];
    const values = [i + 1, p.hz, fmt(p.measuredHz), fmt(p.gain, 3), fmt(p.phase), timeLabel(m.delays[i]), fmt(p.vpp1, 5), fmt(p.vpp2, 5),
      fmt(p.dc1, 5), fmt(p.dc2, 5), p.count ?? "—", fmt(p.gainSd, 4), fmt(p.phaseSd, 3), reason[p.code] || "Пропуск"];
    if (r) values.push(fmt(r.gainDelta, 3), fmt(r.phaseDelta), r.status);
    const tr = body.insertRow();
    if (waves.get(p.hz)) {
      tr.title = "Открыть сигнал на " + hz(p.hz);
      tr.tabIndex = 0;
      tr.onclick = () => {
        selectedHz = p.hz;
        cursor = i;
        following = false;
        sheet.close();
        setMode("wave");
      };
      tr.onkeydown = e => { if (e.key === "Enter") tr.click(); };
    }
    if (gainOnly(p)) tr.className = "gain";
    else if (p.code || (r && r.status !== "PASS")) tr.className = "bad";
    for (const v of values) tr.insertCell().textContent = v;
  }
  $("table").replaceChildren(t);
}
const sheet = $("sheet");
function show(pane, title) {
  for (const s of sheet.querySelectorAll("section")) s.hidden = s.id !== pane + "Pane";
  $("heading").textContent = title;
  $("warning").textContent = "";
  if (pane === "log") $("log").textContent = events.join("\n");
  if (pane === "help") {
    $("helpScope").open = scopeMode;
    $("helpMeter").open = meterMode;
    $("helpPulse").open = pulseMode;
    $("helpEvents").open = eventMode;
    $("helpBode").open = !scopeMode && !meterMode && !pulseMode && !eventMode;
  }
  if (pane === "ref") {
    $("refInfo").textContent = !reference ? "Эталон не выбран" : reference.name + " · Точек " + reference.points.length;
    for (const id of ["gainTol", "phaseTol"]) $(id).value = tolerance[id];
  }
  if (pane === "table") table();
  if (pane === "file") $("saveWave").textContent = "Сигнал CH1 и CH2 · CSV" +
    (capture ? " · " + hz(activeRecord().hz) : "");
  sheet.showModal();
  sheet.scrollTop = 0;
  if (pane === "log") $("log").scrollTop = $("log").scrollHeight;
}
click("close", () => sheet.close());
click("help", () => show("help", "Справка"));
click("journal", () => show("log", "Журнал измерений"));
click("files", () => show("file", "Файлы"));
click("reference", () => show("ref", "Эталон"));
click("data", () => show("table", (relative ? "Исходные точки · " : "Точки · ") + sources[config.source]));
click("margins", () => {
  const entries = loopMargins(points, config.source === "table");
  const table = document.createElement("table");
  const header = table.createTHead().insertRow();
  for (const name of ["Уровень", "Частота", "Запас по фазе", "По усилению"]) {
    const th = document.createElement("th");
    th.textContent = name;
    header.append(th);
  }
  const body = table.createTBody();
  for (const item of entries) {
    const tr = body.insertRow();
    tr.insertCell().textContent = item.phaseMargin !== undefined ? "0 дБ" : "−180°";
    tr.insertCell().textContent = hz(item.hz);
    for (const [key, unit, color] of [["phaseMargin", "°", "phase"], ["gainMargin", " дБ", "gain"]]) {
      const td = tr.insertCell();
      td.textContent = fmt(item[key], 2, unit);
      if (item[key] !== undefined) td.className = color;
    }
  }
  $("crossings").replaceChildren(entries.length ? table : "Пересечений 0 дБ или −180° не найдено.");
  show("margin", "Запасы устойчивости · " + sources[config.source]);
});
click("apply", () => {
  tolerance = { gainTol: number("gainTol", 0.000001, 100, "Допуск усиления от 0,000001 до 100 дБ."),
    phaseTol: number("phaseTol", 0.000001, 180, "Допуск фазы от 0,000001 до 180°.") };
  sheet.close();
  schedule();
});
function setReference(next) {
  if (relative) setMode("both");
  reference = next;
  notify(next ? "Эталон выбран · " + next.name : "Эталон убран.");
  controls();
  sheet.close();
  plot.reset("x");
  schedule();
}
click("store", () => setReference({ points: points.slice(), source: config.source, config: { ...config },
  name: sources[config.source] + " · " + points.length }));
click("removeRef", () => setReference(null));
function choose(kind) {
  const file = $("file");
  file.value = "";
  file.onchange = async () => {
    if (!file.files.length) return;
    try {
      const item = file.files[0];
      if (item.size > 524288) throw new Error("Слишком большой файл.");
      const bytes = new Uint8Array(await item.arrayBuffer());
      if (kind === "profile") {
        loadProfile(decodeProfile(bytes));
        notify("Загружен профиль · " + item.name);
        sheet.close();
        schedule();
      } else {
        const data = decodeReference(bytes);
        setReference({ ...data, name: (data.source === "demo" ? "ДЕМО · " : "") + item.name });
      }
    } catch (e) { reportError(e); }
  };
  file.click();
}
click("loadRef", () => choose("ref"));
click("loadProfile", () => choose("profile"));
function save(data, name, mime = "text/plain") {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(data instanceof Blob ? data : new Blob([data], { type: mime + ";charset=utf-8" }));
  // The boot loader looks for this exact 8.3 name in the FAT root.
  a.download = name === "SCOPE.MOD" ? name : "DPOS350P_" + name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 30000);
}
click("saveProfile", () => save(encodeProfile(readConfig(false, false, true)), "profile.json", "application/json"));
click("saveRef", () => save(encodeReference(points, { ...config, ...tolerance }), "reference.json", "application/json"));
click("saveLog", () => save(events.join("\r\n"), "log.txt"));
function exportData(report) {
  const { m, comparison } = derive();
  if (complete) m.margins = loopMargins(points, config.source === "table");
  const prefix = config.source + (complete ? "" : "_partial");
  const text = (report ? encodeReport : encodeCsv)(points, { ...config, ...tolerance, partial: !complete }, m, comparison);
  save(text, prefix + (report ? "_report.txt" : ".csv"), report ? "text/plain" : "text/csv");
}
function png() {
  const source = $("plot"), out = document.createElement("canvas");
  const scale = window.devicePixelRatio || 1;
  out.width = source.width;
  out.height = source.height + Math.ceil(36 * scale);
  const ctx = out.getContext("2d");
  ctx.fillStyle = "#222";
  ctx.fillRect(0, 0, out.width, out.height);
  ctx.drawImage(source, 0, out.height - source.height);
  ctx.font = 14 * scale + "px Arial";
  ctx.fillStyle = "#eee";
  const title = "DPOS350P · " + $("source").textContent + " · " + document.querySelector('[data-mode][aria-pressed="true"]').textContent +
    (mode === "wave" ? " · " + hz(activeRecord()?.hz) : " · " + $("xScale").textContent) +
    (config.vpp != null && config.offset != null ? " · GEN " + fmt(config.vpp, 3, " Вп-п") + " · DC " + fmt(config.offset, 3, " В") : "");
  const ref = reference?.source === "demo" ? " · Эталон ДЕМО" : "";
  ctx.fillText(title + "   " + $("result").textContent + ref + (complete ? "" : " · Прервано"),
    12 * scale, 23 * scale, out.width - 24 * scale);
  const name = config.source + (relative ? "_relative.png" : ".png");
  out.toBlob(blob => { if (blob) save(blob, name); });
}
click("csv", () => exportData(false));
click("saveCsv", () => exportData(false));
click("report", () => exportData(true));
click("png", png);
click("savePng", png);
click("saveWave", () => save(encodeWave(activeRecord(), config.source), config.source + "_" + activeRecord().hz + "Hz_wave.csv", "text/csv"));
controls();
panel.enter().catch(reportError);
notify(guidance());
schedule();
