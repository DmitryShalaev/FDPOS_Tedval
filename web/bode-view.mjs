const names = { x: "Частота", time: "Время", gain: "АЧХ", phase: "ФЧХ", delay: "Групповая задержка",
  volts: "Размах", ch1: "CH1", ch2: "CH2" };
const labels = { Hz: "Гц", dec: "дек", s: "с", dB: "дБ", "°": "°", V: "В" };
const $ = id => document.getElementById(id);
function units(value, unit, step) {
  const size = Math.abs(value) || step;
  if (unit === "Hz" && size >= 1e6) return [1e6, "МГц"];
  if (unit === "Hz" && size >= 1e3) return [1e3, "кГц"];
  if (unit === "s" || unit === "V") {
    if (size < 1e-6) return [1e-9, "н" + labels[unit]];
    if (size < 1e-3) return [1e-6, "мк" + labels[unit]];
    if (size < 1) return [1e-3, "м" + labels[unit]];
  }
  return [1, labels[unit]];
}

// The selectors operate on view state only. The acquisition configuration
// and the signal levels in exports must be invariant under all pan/zoom actions.
export function axisControls(getPlot, reportError) {
  const selector = $("axisKey"), div = $("divValue"), mid = $("midValue");
  let axes = [], keys = "", previous;
  const show = (input, value, unit, step, force) => {
    // Don't change a prefix under a number the user is still editing.
    if (!force && input === document.activeElement) return;
    const [factor, label] = units(value, unit, step);
    input.dataset.factor = factor;
    input.value = +((value / factor).toPrecision(8));
    input.title = input.value + " " + label;
    $(input === div ? "divUnit" : "midUnit").textContent = label + (input === div ? "/дел" : "");
  };
  function update(next, force = false) {
    axes = next;
    const signature = axes.map(a => a.key).join(",");
    if (signature !== keys) {
      const current = selector.value;
      selector.replaceChildren(...axes.map(a => new Option(names[a.key], a.key)));
      if (axes.some(a => a.key === current)) selector.value = current;
      keys = signature;
    }
    const a = axes.find(a => a.key === selector.value);
    $("axisBar").classList.toggle("inactive", !a);
    if (!a) return;
    force ||= previous !== a.key + a.unit;
    previous = a.key + a.unit;
    show(div, a.div, a.unit, a.div, force);
    show(mid, a.center, a.key === "x" ? "Hz" : a.unit, a.div, force);
    $("autoAxis").setAttribute("aria-pressed", !!a.auto);
    $("panDown").textContent = a.key === "x" || a.key === "time" ? "◀" : "▼";
    $("panUp").textContent = a.key === "x" || a.key === "time" ? "▶" : "▲";
  }
  const action = fn => {
    try {
      if (fn(getPlot(), selector.value) === false) throw new Error("Достигнут предел шкалы.");
    }
    catch (error) { reportError(error); }
    update(getPlot().axes(), true);
  };
  selector.onchange = () => update(axes, true);
  $("zoomIn").onclick = () => action((p, k) => p.step(k, 1));
  $("zoomOut").onclick = () => action((p, k) => p.step(k, -1));
  $("panDown").onclick = () => action((p, k) => p.pan(k, -1));
  $("panUp").onclick = () => action((p, k) => p.pan(k, 1));
  $("autoAxis").onclick = () => action((p, k) => p.reset(k));
  for (const input of [mid, div]) {
    input.onfocus = () => input.select();
    input.onchange = () => action((p, key) => {
      const s = input.value.trim().replace(",", ".");
      const value = Number(s) * Number(input.dataset.factor);
      if (!s || !Number.isFinite(value) || (input === div && value <= 0) ||
          (key === "x" && input === mid && value <= 0)) throw new Error("Проверьте значение и единицу шкалы.");
      return p.setAxis(key, { [input === div ? "div" : "center"]: value });
    });
    input.onkeydown = e => {
      if (e.key === "Escape") update(axes, true);
      if (e.key === "Enter" || e.key === "Escape") { e.preventDefault(); input.blur(); }
    };
  }
  return update;
}

// Keep recent paired records. 501 full records could otherwise retain
// several hundred megabytes even after the oscilloscope has been released.
export function waveHistory(limit = 32 * 1024 * 1024) {
  if (!Number.isSafeInteger(limit) || limit < 0) throw new RangeError("Неверный размер буфера осциллограмм.");
  const entries = new Map();
  let bytes = 0;
  function drop(hz) {
    const pair = entries.get(hz);
    bytes -= pair.ch1.byteLength + pair.ch2.byteLength;
    entries.delete(hz);
  }
  return {
    add(hz, pair) {
      if (entries.has(hz)) drop(hz);
      const size = pair.ch1.byteLength + pair.ch2.byteLength;
      if (size > limit) return;
      bytes += size;
      entries.set(hz, pair);
      while (bytes > limit) drop(entries.keys().next().value);
    },
    clear() { entries.clear(); bytes = 0; },
    get: hz => entries.get(hz),
    frequencies: () => [...entries.keys()].sort((a, b) => a - b)
  };
}
