import { createJournal, readMeter, meterCommand, demoMeter, encodeJournal, journalIndex } from "./meter-journal.mjs";

const $ = id => document.getElementById(id);
const colors = ["#ffdd00", "#00ddff", "#00ee55"];
const metrics = [["dc", "DC"], ["ac", "AC RMS"], ["rms", "AC+DC RMS"], ["vpp", "Vpp"],
  ["min", "DC MIN"], ["max", "DC MAX"], ["hz", "F"]];
const sparse = ch => ch?.state === 1 && ch.hzUndersampled === true;
const accuracy = "DC, AC RMS и полное RMS могут быть неточны.";
const shown = (v, d = 3) => (Math.abs(v) < .5 * 10 ** -d ? 0 : v).toFixed(d);
function format(v, metric = "dc", channel) {
  if (metric === "hz" && sparse(channel)) return "Мало точек";
  if (!Number.isFinite(v)) return "—";
  if (metric === "hz") return v >= 1e6 ? shown(v / 1e6, 6) + " МГц" :
    v >= 1000 ? shown(v / 1000, 4) + " кГц" : shown(v) + " Гц";
  return Math.abs(v) < 1 ? shown(v * 1000, 2) + " мВ" : shown(v, 4) + " В";
}
function duration(ms) {
  const t = Math.floor(ms / 1000);
  return [Math.floor(t / 3600), Math.floor(t / 60) % 60, t % 60]
    .map(v => String(v).padStart(2, "0")).join(":");
}
function span(text, name = "") {
  const node = document.createElement("span");
  node.textContent = text;
  node.className = name;
  return node;
}
function card(k) {
  const parent = $("meter" + k), head = document.createElement("h2"), status = span("");
  head.append("CH" + k, status);
  parent.append(head);
  const cells = metrics.map(([key, title]) => {
    const row = document.createElement("div"), label = span(title), output = span("");
    row.className = "row";
    row.append(label, output);
    parent.append(row);
    return { row, key, label, title, output };
  });
  return (channel, metric) => {
    status.textContent = !channel ? "—" : channel.coupling + (channel.reference == null ? "" : " · REL");
    const invalid = channel?.state === 4 ? "OL" : channel?.state === 2 ? "Выкл." : "—";
    const limited = sparse(channel);
    for (const { row, key, label, title, output } of cells) {
      label.textContent = key === "dc" && channel?.reference != null ? "DC REL" : title;
      output.textContent = channel?.state === 1 ? format(channel[key], key, channel) : invalid;
      if (key === "hz") output.classList.toggle("bad", limited);
      if (key === "dc" || key === "rms" || key === "ac" || key === "hz")
        output.title = limited ? "Менее 4 отсчётов на период. " + accuracy : "";
      row.classList.toggle("selected", metric === key);
    }
  };
}

function statNumber(v) {
  const magnitude = Math.abs(v);
  if (magnitude && (magnitude < .0001 || magnitude >= 1e8)) return v.toExponential(3);
  const digits = Math.min(5, Math.max(0, 7 - Math.ceil(Math.log10(magnitude))));
  return String(+v.toFixed(digits));
}

function statistics({ entries, metric, stats }) {
  const table = $("meterStats"), head = table.tHead.rows[0].cells;
  const latest = entries.at(-1), delta = metric === "delta";
  const frequency = metric === "hz";
  // All four quantities and both inputs share the unit in the column header.
  const small = !frequency && stats.some(s => s.count) &&
    stats.every(s => !s.count || Math.max(Math.abs(s.min), Math.abs(s.max)) < 1);
  const unit = frequency ? "Гц" : small ? "мВ" : "В", scale = small ? 1000 : 1;
  $("meterStatsMetric").textContent = delta ? "Δ DC" : frequency ? "Частота" :
    metrics.find(([key]) => key === metric)[1];
  head[0].textContent = unit;
  for (const k of [0, 1]) {
    const s = stats[k], cell = head[k + 1];
    cell.hidden = !s;
    const rel = s?.count && (delta ? latest.rel : metric === "dc" && !!(latest.inputs[k] & 4));
    cell.className = delta ? "ok" : k ? "ch2" : "ch1";
    cell.textContent = !s ? "" : (delta ? "CH1−CH2" : "CH" + (k + 1)) + (rel ? " REL" : "");
    for (const row of table.tBodies[0].rows) {
      const field = row.dataset.stat, out = row.cells[k + 1];
      out.hidden = !s;
      const value = s?.[field];
      out.textContent = !s ? "" : field === "count" ? String(value) :
        value == null ? "—" : statNumber(value * scale);
      out.title = field === "count" || value == null ? "" : value * scale + " " + unit;
    }
  }
}

// Draw a common time axis from completed instrument groups. An interrupted
// input never shares a path with the next segment, even within one pixel.
function chart(canvas, view, w, h, scale) {
  const { entries, metric, from, latest, first, channels, data, gap } = view;
  const ctx = canvas.getContext("2d");
  if (!w || !h) return;
  if (canvas.width !== Math.round(w * scale) || canvas.height !== Math.round(h * scale)) {
    canvas.width = Math.round(w * scale);
    canvas.height = Math.round(h * scale);
  }
  ctx.setTransform(scale, 0, 0, scale, 0, 0);
  ctx.clearRect(0, 0, w, h);
  const timespan = Math.max(1000, latest - from);
  let low = Infinity, high = -Infinity;
  for (let i = first; i < entries.length; i++) for (const k of channels) {
    const v = data(entries[i], k);
    if (Number.isFinite(v)) {
      low = Math.min(low, v);
      high = Math.max(high, v);
    }
  }
  const empty = !Number.isFinite(low);
  if (empty) { low = -1; high = 1; }
  const spanY = Math.max(high - low, Math.abs(high) * .00002, metric === "hz" ? .01 : .00002);
  const centre = (low + high) / 2;
  low = centre - spanY * .59;
  high = centre + spanY * .59;
  const scaleY = metric === "hz" ? 1 : Math.max(Math.abs(high), Math.abs(low)) < 1 ? 1000 : 1;
  const unit = metric === "hz" ? " Гц" : scaleY === 1 ? " В" : " мВ";
  const digits = Math.min(7, Math.max(0, Math.ceil(-Math.log10(spanY * scaleY / 8))));
  const label = v => shown(v * scaleY, digits) + unit;
  ctx.font = "12px Segoe UI, sans-serif";
  const left = Math.ceil(Math.max(ctx.measureText(label(low)).width, ctx.measureText(label(high)).width)) + 15;
  const right = w - 24, top = 14, bottom = h - 26;
  if (right <= left || bottom <= top) return;
  const x = t => left + (t - from) * (right - left) / timespan;
  const y = v => bottom - (v - low) * (bottom - top) / (high - low);
  const cols = Math.max(2, Math.min(10, Math.floor((right - left) / 76)));
  const rows = Math.max(2, Math.min(8, Math.floor((bottom - top) / 34)));
  ctx.fillStyle = "#bcbcbc";
  ctx.strokeStyle = "#393939";
  ctx.lineWidth = 1;
  ctx.textAlign = "right";
  ctx.beginPath();
  for (let j = 0; j <= rows; j++) {
    const v = low + (high - low) * j / rows, py = Math.round(y(v)) + .5;
    ctx.moveTo(left, py); ctx.lineTo(right, py);
    if (!empty) ctx.fillText(label(v), left - 7, py + 4);
  }
  for (let i = 0; i <= cols; i++) {
    const t = from + timespan * i / cols, px = Math.round(x(t)) + .5;
    ctx.moveTo(px, top); ctx.lineTo(px, bottom);
    ctx.textAlign = i === cols ? "right" : "center";
    if (!empty) ctx.fillText(shown(t / 1000, timespan < 5000 ? 2 : 1) + " с", px, bottom + 18);
  }
  ctx.stroke();
  ctx.lineWidth = 1.65;
  for (const k of channels) {
    ctx.beginPath();
    ctx.fillStyle = ctx.strokeStyle = colors[k];
    let up = true;
    for (let i = first; i < entries.length; i++) {
      const e = entries[i], v = data(e, k);
      if (v === undefined) continue;
      if (!Number.isFinite(v)) { up = true; continue; }
      const px = x(e.elapsedMs), py = y(v);
      if (up || gap(e, k)) {
        ctx.moveTo(px, py);
        ctx.fillRect(px - 1, py - 1, 2, 2);
      } else ctx.lineTo(px, py);
      up = false;
    }
    ctx.stroke();
  }
  $("meterEmpty").hidden = !empty;
  if (empty) {
    $("meterEmpty").textContent = metric === "delta" ? "Ожидание синхронной пары CH1 и CH2" :
      metric === "hz" && entries.at(-1)?.channels.some(sparse) ?
        "Менее 4 отсчётов на период" : "Ожидание показаний";
    return {view,w,h,scale,empty};
  }
  return {view,w,h,scale,x,top,bottom,at: px=>from+(px-left)*timespan/(right-left)};
}

function showCursor(graph, pointer) {
  const line = $("meterMarker");
  line.hidden = !graph || graph.empty || pointer == null;
  if (!graph || graph.empty) {
    $("meterCursor").replaceChildren(span("—"));
    return;
  }
  const {entries,channels,metric,data} = graph.view;
  const index = pointer == null ? entries.length-1 : journalIndex(graph.view,graph.at(pointer));
  if (pointer != null) {
    line.style.transform = "translateX(" + graph.x(entries[index].elapsedMs) + "px)";
    line.style.top = graph.top + "px";
    line.style.height = (graph.bottom-graph.top) + "px";
  }
  if (graph.selected === index) return;
  graph.selected = index;
  const e = entries[index];
  $("meterCursor").replaceChildren(span(shown(e.elapsedMs / 1000) + " с"), ...channels.map(k =>
    span(["CH1   ", "CH2   ", "CH1−CH2   "][k] + format(data(e, k), metric, e.channels[k]), ["ch1", "ch2", "ok"][k])));
}

export function createMeterPanel({ save, notify, reportError, onIdentify }) {
  const cards = [card(1), card(2)], plot = $("meterPlot");
  // Keep the synthetic and USB series separate across all tab changes.
  const real = createJournal(10000, () => performance.now()), demo = createJournal();
  let journal = demo, last, link, controller, pollJob, timer, command, failed;
  let pointer = null, repaint = 0, simulatedMode = 2, generation = 0;
  let since, rendered, graph, refresh = true;
  function draw() {
    repaint = 0;
    if (!controller) return;
    if (!refresh) {
      showCursor(graph,pointer);
      return;
    }
    refresh = false;
    const metric = $("meterMetric").value;
    const paused = journal.paused;
    const mock = journal === demo, offline = !link && !mock;
    const ready = !!last && !offline && !failed && !command;
    for (const [k, render] of cards.entries()) render(last?.channels[k], metric);
    const status = failed || (offline ? "USB отключён" : !last ? "Получение данных…" :
      !last.mode ? "Вольтметр закрыт" : last.hold ? "HOLD" : last.stop ? "STOP" :
      paused ? "Пауза записи" : "Идёт запись");
    $("meterStatus").textContent = (mock ? "ДЕМО · " : "") + status;
    $("meterStatus").className = failed ? "bad" : mock ? "gain" : (ready && last.mode && !paused && !last.hold && !last.stop ? "ok" : "");
    $("meterFlags").textContent = last?.mode ? [last.avg ? "AVG 4" : "Быстро", last.rel && "REL", last.roll && "Roll"].filter(Boolean).join(" · ") : "—";
    $("meterCount").textContent = String(journal.entries.length);
    $("meterDuration").textContent = duration(journal.entries.at(-1)?.elapsedMs || 0);
    const [a, b] = last?.channels ?? [];
    const separate = a?.state === 1 && b?.state === 1 && a.frame !== b.frame;
    $("meterDelta").textContent = separate ? "Разные кадры" : format(last?.delta);
    const affected = sparse(a) ? (sparse(b) ? "CH1 и CH2" : "CH1") : sparse(b) ? "CH2" : "";
    $("meterRatio").textContent = a?.ac > 0 && b?.ac > 0 && a.frame === b.frame ?
      shown(20 * Math.log10(b.ac / a.ac), 3) + " дБ" : "—";
    $("meterRatio").title = separate ? "Разные кадры. Для отношения AC RMS нужна синхронная пара." :
      affected ? affected + " · Из-за редкой выборки отношение AC RMS может быть неточным." : "";
    $("meterBattery").textContent = last?.battery ? last.battery.percent + "% · " + shown(last.battery.volts, 2) + " В" : "—";
    $("meterGen").textContent = !last ? "—" : last.gen ? "Вкл." : "Выкл.";
    const hint = $("meterHint");
    const note = affected ? affected + " · Мало точек. " + accuracy + (sparse(a) && sparse(b) ?
      " Увеличьте частоту выборки." : " Измерьте быстрый сигнал отдельно.") :
      mock ? "Демонстрационные данные. Подключите прибор с Plus T9 для записи реальных показаний." :
      last && !last.mode && !last.available ? "Вернитесь к основной сетке прибора и закройте меню." :
      "Время по приёму на ПК. Хранятся последние 10 000 точек. Для записи оставьте вкладку открытой.";
    if (hint.textContent !== note) hint.replaceChildren(affected ? span(note, "bad") : note);
    $("meterPause").setAttribute("aria-pressed", paused);
    $("meterPause").textContent = paused ? "Продолжить" : "Пауза записи";
    $("meterPause").disabled = !ready || !last.mode;
    $("meterCsv").disabled = $("meterClear").disabled = !journal.entries.length;
    $("meterToggle").disabled = !ready || (!last.mode && !last.available);
    $("meterToggle").textContent = last?.mode ? "Закрыть вольтметр" : "Открыть вольтметр";
    $("meterLegend").replaceChildren(...(metric === "delta" ? [span("━ CH1−CH2", "ok")] : [span("━ CH1", "ch1"), span("━ CH2", "ch2")]));
    const view = journal.view(metric, Number($("meterWindow").value));
    if (view !== rendered) {
      statistics(view);
      rendered = view;
    }
    const w=plot.clientWidth, h=plot.clientHeight, scale=window.devicePixelRatio || 1;
    if (view !== graph?.view || w !== graph.w || h !== graph.h || scale !== graph.scale)
      graph = chart(plot,view,w,h,scale);
    showCursor(graph,pointer);
  }
  function schedule() {
    refresh = true;
    if (controller && !repaint) repaint = requestAnimationFrame(draw);
  }
  function move(x) {
    pointer = x;
    if (controller && !repaint) repaint = requestAnimationFrame(draw);
  }
  function accept(report, started) {
    if (!journal.current(report)) return;
    last = report;
    failed = "";
    // An EP0 response already in flight at Clear or Pause may update the
    // instrument cards, but cannot repopulate the new journal segment.
    journal.add(report, started === generation);
    schedule();
  }
  function next() {
    if (controller && !command && !failed && (link || journal === demo))
      timer = setTimeout(poll, 85);
  }
  function poll() {
    if (!controller || command) return;
    const { signal } = controller, started = generation;
    pollJob = (async () => {
      try {
        const reply = link ? await readMeter(link, signal) : demoMeter(performance.now() - since, simulatedMode);
        if (signal.aborted) return;
        if (link && !last) onIdentify();
        accept(reply, started);
      } catch (e) {
        if (signal.aborted) return;
        failed = e.usbStatus === "stall" ? "Требуется Plus T9" : "Нет связи";
        journal.gap();
        reportError(e);
        schedule();
      } finally {
        if (!signal.aborted) next();
      }
    })();
    return pollJob;
  }
  async function send(op) {
    if (!controller || command || failed || !last) return;
    clearTimeout(timer);
    const { signal } = controller;
    command = (async () => {
      await pollJob;
      if (signal.aborted) return;
      const started = generation;
      if (link) {
        const report = await meterCommand(link, op, signal);
        if (!signal.aborted) accept(report, started);
      } else if (journal === demo) {
        simulatedMode = op === 1 ? 2 : 0;
        accept(demoMeter(performance.now() - since, simulatedMode), started);
      }
    })();
    schedule();
    try { await command; }
    catch (e) { if (!signal.aborted) reportError(e); }
    finally { command = null; if (!signal.aborted) { next(); schedule(); } }
  }
  async function leave() {
    if (!controller) return;
    controller.abort();
    controller = null;
    clearTimeout(timer);
    cancelAnimationFrame(repaint);
    repaint = 0;
    journal.gap();
    await Promise.allSettled([pollJob, command]);
  }
  async function enter(display, keep = false) {
    if (controller) await leave();
    if (display && display !== link) real.gap(true);
    link = display;
    journal = display || keep || real.entries.length ? real : demo;
    controller = new AbortController();
    journal.pause(false);
    failed = "";
    last = null;
    pointer = null;
    if (journal === demo && since === undefined) {
      since = performance.now() - 15000;
      for (let ms = 0; ms < 15000; ms += 125) journal.add(demoMeter(ms));
    }
    schedule();
    if (link || journal === demo) await poll();
  }
  $("meterToggle").onclick = () => send(last?.mode ? 2 : 1);
  $("meterPause").onclick = () => { generation++; journal.pause(!journal.paused); schedule(); };
  $("meterClear").onclick = () => { generation++; pointer = null; journal.clear(); schedule(); };
  $("meterCsv").onclick = () => {
    const mock = journal === demo;
    save(encodeJournal(journal, mock), mock ? "meter_demo.csv" : "meter.csv", "text/csv");
    notify("Сохранено точек " + journal.entries.length + (mock ? " · ДЕМО" : ""));
  };
  $("meterMetric").onchange = $("meterWindow").onchange = schedule;
  plot.onpointermove = e => move(e.offsetX);
  plot.onpointerleave = () => move(null);
  new ResizeObserver(schedule).observe(plot);
  return { enter, leave, get demo() { return journal === demo; } };
}
