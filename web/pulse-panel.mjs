// An explicit, finite input-only capture. Switching tabs never starts USB.
import { analyzePulses, analyzePulseRecord, pulseCsv, pulseThresholds } from "./pulse-analysis.mjs";
import { encodeWave } from "./bode-files.mjs";
import { preparePulseRecord, recordPwmCsv, recordWaveCsv } from "./pulse-record.mjs";
import { pathSamples } from "./fpga-scope.mjs";

const $ = id => document.getElementById(id);
const issues = {
  clipping: "перегрузка АЦП", "no-levels": "нет двух уровней", "low-signal": "малый размах",
  "short-record": "нужно больше периодов", "no-plateau": "нет устойчивых уровней",
  "unstable-period": "нестабильный период", "edge-order": "нарушен порядок фронтов",
  "ambiguous-edge": "неоднозначный фронт", "unresolved-pulse": "слишком узкий импульс",
  "few-samples": "меньше 4 отсчётов на короткий участок"
};
const countOf = pair => (pair.ch1 ?? pair.ch2).length;
const exactRate = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 20 });

function demonstration(hz, sequence) {
  const scale = 1 / 4000, n = 4096;
  function channel(shift, high) {
    return Uint16Array.from({ length: n }, (_, i) => {
      const t = (i + 512 - shift + 17 * sequence) % 512;
      return 2400 + (t < high ? 13200 : 0) + Math.round(9 * Math.sin(i * 5));
    });
  }
  return { rate: 512 * hz, hz, sequence, ch1: channel(0, 128), ch2: channel(128, 384),
    scale1: scale, scale2: scale, zero1: 2400, zero2: 2400, boxcar: 1 };
}

export function createPulsePanel({ notify, save, fmt, timeLabel, onSourceChange }) {
  // A pair just above and below 1 kHz or 1 MHz should use the same units.
  function frequency(ch, result) {
    if (!ch?.valid) return "—";
    const largest = result.matched ? Math.max(result.ch1.hz, result.ch2.hz) : ch.hz;
    const [scale, unit] = largest >= 999999.5 ? [1e6, " МГц"] :
      largest >= 999.9995 ? [1e3, " кГц"] : [1, " Гц"];
    const value = ch.hz / scale;
    return fmt(value, value >= 99.99995 ? 3 : value >= 9.999995 ? 4 : 5, unit);
  }
  const canvas = $("pulsePlot"), span = $("pulseSpan"), record = $("pulseRecord");
  const edge = $("pulseEdge");
  const thresholds = $("pulseThresholds"), tables = $("pulseThresholdRows");
  let list = [], at = -1, source = "", cursor, plot, drawing, other;
  const name = () => (source === "demo" ? "DEMO_" : "") + "PWM_" + list[at].pair.hz + "Hz";
  const set = (id, value) => { $(id).textContent = value; };
  function readings(k, result) {
    const ch = result?.["ch" + k];
    const valid = ch?.valid;
    const values = [
      ["Заполнение", fmt(ch?.duty, 2, " %")], ["Частота", frequency(ch, result)],
      ["T+ / T−", valid ? timeLabel(ch.high_s) + " / " + timeLabel(ch.low_s) : "—"],
      ["Низ / верх", valid ? fmt(ch.low_v, 3) + " / " + fmt(ch.high_v, 3, " В") : "—"]
    ];
    $("pulseCh" + k).replaceChildren(...values.map(([key, value]) => {
      const r = document.createElement("div"), a = document.createElement("span"), b = document.createElement("span");
      r.className = "row";
      a.textContent = key;
      b.textContent = value;
      r.append(a, b);
      return r;
    }));
    set("pulsePeriod" + k, timeLabel(ch?.periodDeviation_s));
    set("pulseWidth" + k, timeLabel(ch?.widthDeviation_s));
  }

  function showThresholds() {
    tables.replaceChildren();
    const item = list[at];
    thresholds.hidden = !item || !(item.result.ch1.valid || item.result.ch2.valid);
    if (thresholds.hidden || !thresholds.open) return;
    const scan = pulseThresholds(item.pair, edge.value);
    for (const k of [1, 2]) {
      const { rows, spread_s, edge: basis } = scan["ch" + k];
      if (!rows.length) continue;
      const table = document.createElement("table");
      const caption = table.createCaption();
      caption.className = "ch" + k;
      caption.textContent = "CH" + k + (basis === "falling" ? " ↓" : " ↑") + " · T+₄₀ − T+₆₀ = " + timeLabel(spread_s);
      const head = table.createTHead().insertRow();
      for (const title of ["Порог", "T+", "Заполнение"]) {
        const th = document.createElement("th");
        th.textContent = title;
        head.append(th);
      }
      const body = table.createTBody();
      for (const row of rows) {
        const tr = body.insertRow();
        tr.insertCell().textContent = row.percent + "% · " + fmt(row.volts, 3, " В");
        tr.insertCell().textContent = timeLabel(row.high_s);
        tr.insertCell().textContent = row.duty == null ? "—" : fmt(row.duty, 3, " %");
        if (row.reason) {
          const warning = body.insertRow().insertCell();
          warning.colSpan = 3;
          warning.className = "bad";
          warning.textContent = issues[row.reason];
        }
      }
      tables.append(table);
    }
    set("pulseThresholdNote", "Шаг " + timeLabel(scan.step_s) +
      ". Переходы между точками оценены по прямой. Основной порог и CSV остаются на 50 %.");
  }
  thresholds.ontoggle = () => { showThresholds(); schedule(); };

  function draw() {
    drawing = null;
    const w = canvas.clientWidth, h = canvas.clientHeight;
    if (w < 100 || h < 70) return;
    const ratio = window.devicePixelRatio || 1;
    if (canvas.width !== Math.round(w * ratio)) canvas.width = Math.round(w * ratio);
    if (canvas.height !== Math.round(h * ratio)) canvas.height = Math.round(h * ratio);
    const ctx = canvas.getContext("2d");
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    ctx.clearRect(0, 0, w, h);
    if (at < 0) { plot = null; return; }
    const { pair, result } = list[at];
    const timeHz = result.ch1.hz ?? result.ch2.hz ?? pair.hz;
    const n = countOf(pair);
    const count = +span.value && timeHz ? Math.min(n, Math.max(2, Math.round(+span.value * pair.rate / timeHz))) : n;
    const start = Math.floor((n - count) / 2);
    const x0 = w < 520 ? 48 : 65, x1 = w - 12, length = x1 - x0;
    const active = pair.ch1 && pair.ch2 ? [1, 2] : [pair.ch1 ? 1 : 2];
    const rows = (h - 25) / active.length;
    if (plot?.pair !== pair || plot.start !== start || plot.count !== count || plot.length !== length) {
      // Cache the first/last and both extrema in each column. Updating a
      // cursor need not scan all 201000 display samples on every frame.
      plot = { x0, length, start, count, pair, traces: {} };
      for (const k of active) {
        const values = [], row = pair["ch" + k], zero = pair["zero" + k], scale = pair["scale" + k];
        let bottom = Infinity, top = -Infinity;
        const voltage = i => (row[i] - zero) * scale;
        pathSamples(row, start, start + count - 1, length, i => {
          const v = voltage(i);
          values.push(i, v);
          bottom = Math.min(bottom, v); top = Math.max(top, v);
        });
        plot.traces[k] = { values, bottom, top, voltage };
      }
    }
    const x = i => x0 + length * (i - start) / (count - 1);
    ctx.font = "12px Segoe UI, sans-serif";
    ctx.lineWidth = 1;
    ctx.strokeStyle = "#333";
    ctx.fillStyle = "#bdbdbd";
    for (let i = 0; i <= 10; ++i) {
      const a = x0 + i * length / 10;
      ctx.fillRect(Math.round(a), 0, 0.3, h - 25);
      if (i % (w < 540 ? 5 : 2) === 0) {
        ctx.textAlign = !i ? "left" : i === 10 ? "right" : "center";
        ctx.fillText(timeLabel((start + i * (count - 1) / 10) / pair.rate), a, h - 6);
      }
    }
    const selected = Math.min(start + count - 1, Math.max(start, cursor ?? start + (count >> 1)));
    cursor = selected;
    for (const [j, k] of active.entries()) {
      const color = k === 1 ? "#ffed00" : "#00e5ff";
      const { values, top, bottom, voltage } = plot.traces[k];
      const mid = (top + bottom) / 2, half = Math.max((top - bottom) / 2, 1e-6);
      const center = rows * (j + .5);
      const y = v => center - (v - mid) * rows * .36 / half;
      ctx.strokeStyle = "#444";
      ctx.beginPath();
      for (const j of [-.5, 0, .5]) {
        ctx.moveTo(x0, center + j * rows);
        ctx.lineTo(x1, center + j * rows);
      }
      ctx.stroke();
      ctx.fillStyle = color;
      ctx.textAlign = "right";
      ctx.fillText("CH" + k, x0 - 6, center + 4);
      if (rows > 60 && top !== bottom) {
        ctx.fillText(fmt(top, 2), x0 - 6, y(top) + 4, x0 - 9);
        ctx.fillText(fmt(bottom, 2), x0 - 6, y(bottom) + 4, x0 - 9);
      }
      const m = result["ch" + k];
      if (thresholds.open && m.valid) {
        const dy = m.high_v - m.low_v;
        const y40 = y(m.low_v + .4 * dy), y60 = y(m.low_v + .6 * dy);
        const a = Math.max(center - rows / 2, y60), b = Math.min(center + rows / 2, y40);
        if (b > a) {
          ctx.fillStyle = color + "18";
          ctx.fillRect(x0, a, length, b - a);
          ctx.fillStyle = color;
        }
      }
      ctx.strokeStyle = color;
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      for (let i = 0; i < values.length; i += 2) ctx.lineTo(x(values[i]), y(values[i + 1]));
      ctx.stroke();
      ctx.lineWidth = 1;
      const v = voltage(selected);
      ctx.beginPath();
      ctx.arc(x(selected), y(v), 3.5, 0, Math.PI * 2);
      ctx.fill();
      set("pulseY" + k, "CH" + k + "  " + fmt(v, 3, " В"));
    }
    ctx.fillStyle = "#ccc";
    ctx.fillRect(Math.round(x(selected)), 0, 1, h - 25);
    set("pulseTime", "t = " + timeLabel(selected / pair.rate));
    set("pulseIndex", (selected + 1) + " / " + n);
  }

  function schedule() {
    drawing ??= requestAnimationFrame(draw);
  }
  new ResizeObserver(schedule).observe(canvas);
  function point(e) {
    if (!plot) return;
    const { x0, length, start, count } = plot;
    const x = e.clientX - canvas.getBoundingClientRect().left;
    cursor = start + Math.round((count - 1) * Math.max(0, Math.min(1, (x - x0) / length)));
    schedule();
  }
  canvas.onpointermove = canvas.onpointerdown = point;
  canvas.tabIndex = 0;
  canvas.onkeydown = e => {
    if (!plot || !["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) return;
    e.preventDefault();
    cursor = e.key === "Home" ? plot.start : e.key === "End" ? plot.start + plot.count - 1 :
      cursor + (e.key === "ArrowRight" ? 1 : -1);
    schedule();
  };
  span.onchange = () => { cursor = null; schedule(); };

  function show(index, position = null) {
    at = index;
    cursor = position;
    plot = null;
    record.value = String(index);
    const item = list[index], r = item?.result;
    const stored = source === "record", mask = item?.pair.enabled ?? 3;
    $("pulsePanel").dataset.inputs = mask;
    $("pulseInput").hidden = record.closest("label").hidden = stored;
    $("pulseBank").hidden = !stored;
    set("pulseSegment", stored ? item.title : "");
    set("pulseDetail", stored ? item.detail : "");
    canvas.setAttribute("aria-label", (mask === 3 ? "Два синхронных сигнала ШИМ" : "ШИМ CH" + mask) +
      ". Время от начала записи. Стрелки влево и вправо двигают курсор.");
    $("pulseEmpty").hidden = !!item;
    readings(1, r);
    readings(2, r);
    showThresholds();
    const mixed = mask === 3 && r?.ch1.edge !== r?.ch2.edge;
    set("pulseBasis", mixed ? "Фаза" : (r ? r.ch1.edge : edge.value) === "falling" ?
      "Фаза по спадам" : "Фаза по фронтам");
    set("pulsePhase", fmt(r?.phase_deg, 2, "°"));
    set("pulseDelay", timeLabel(r?.delay_s));
    const rate = !r ? "" : stored ? (item.data.native ? "Сетка " : "АЦП ") +
      exactRate.format(r.rate) + " Гц" : fmt(r.rate / 1e6, 3, " Мвыб/с");
    set("pulseRate", !r ? "" : rate + " · " + countOf(item.pair) + " отсч.");
    set("pulseOrigin", !item ? "ШИМ" : stored ? item.origin : source === "demo" ? "ДЕМО · ШИМ" : "USB · ШИМ");
    $("pulseOrigin").classList.toggle("demo", source === "demo" || !!item?.data?.synthetic);
    const notes = [];
    if (r) {
      for (const k of [1, 2]) {
        const ch = r["ch" + k];
        if (ch.reason === "disabled") continue;
        if (ch.reason) notes.push("CH" + k + " · " + issues[ch.reason]);
        if (ch.valid && !stored && Math.abs(ch.hz - item.pair.hz) > 0.02 * item.pair.hz)
          notes.push("CH" + k + " · частота отличается от заданной");
      }
      if (mixed) notes.push("Опора CH1 / CH2 " + (r.ch1.edge ? "↓ / ↑" : "↑ / ↓") + " · разные переходы");
      else if (r.ch1.valid && r.ch2.valid && !r.matched) notes.push("Нет общей частоты для фазы");
      else if (r.ch1.valid && r.ch2.valid && r.phase_deg == null) notes.push("Нет устойчивой фазы");
    } else {
      set("pulseY1", "CH1"); set("pulseY2", "CH2");
      set("pulseTime", "Время от начала записи"); set("pulseIndex", "");
    }
    const cycles = !r ? "" : mask === 3 ? "Полных периодов CH1 / CH2   " +
      r.ch1.cycles + " / " + r.ch2.cycles : "Полных периодов CH" + mask + "   " + r["ch" + mask].cycles;
    set("pulseQuality", notes.join(" · ") || cycles);
    $("pulseQuality").classList.toggle("bad", !!notes.length);
    span.disabled = stored && !r.ch1.valid && !r.ch2.valid;
    if (span.disabled) span.value = "0";
    schedule();
  }
  record.onchange = () => show(+record.value);
  edge.onchange = () => {
    const analyze = source === "record" ? analyzePulseRecord : analyzePulses;
    for (const item of list) item.result = analyze(item.pair, edge.value);
    show(at);
  };

  // The acquired series and the one imported bank have independent
  // selectors, cursor and timing settings. Never issue a USB command
  // when switching between these two views.
  function snapshot() {
    return { list, at, source, cursor, options: [...record.options], edge: edge.value, span: span.value };
  }
  function restore(state) {
    ({ list, source } = state);
    edge.value = state.edge; span.value = state.span;
    record.replaceChildren(...state.options);
    show(state.at, state.cursor);
  }
  function openRecord(capture, trace, origin) {
    // Validate and measure first. A failed transfer preserves both views.
    const item = preparePulseRecord(capture, trace);
    if (origin && !capture.native) item.detail += " · " + origin;
    if (capture.native && capture.h.adcRate !== capture.h.rate)
      item.hint += " АЦП " + exactRate.format(capture.h.adcRate) + " Гц.";
    if (source !== "record") other = snapshot();
    restore({ source: "record", list: [item], at: 0, options: [new Option(item.title, "0")],
      edge: "auto", span: "0" });
  }
  $("pulseSwitch").onclick = () => {
    if (!other) return;
    const next = other;
    other = snapshot();
    restore(next);
    onSourceChange?.();
  };

  function controls(busy, running, link) {
    const active = !!link;
    // Connecting in another tab must not discard the current series.
    // A prior demo remains explicitly marked until the next acquisition.
    const stored = source === "record";
    $("pulseRun").disabled = busy || stored || (active && !link.capture);
    $("pulseRun").hidden = running || stored;
    set("pulseRun", active ? "Измерить" : "Запустить демо");
    $("pulseSwitch").hidden = !other || running;
    $("pulseSwitch").disabled = busy;
    set("pulseSwitch", !stored ? "К сегменту" : other?.list.length ? "К серии" : active ? "К захвату" : "К демо");
    $("pulseStop").hidden = !running;
    for (const id of ["pulseHz", "pulseUnit", "pulseCount"]) $(id).disabled = busy || stored;
    edge.disabled = busy;
    for (const id of ["pulseExport", "pulseWave"]) $(id).disabled = busy || at < 0;
    record.disabled = busy || list.length < 2;
    set("pulseHint", stored ? list[at].hint + (list[at].pair.enabled === 3 ? "" :
      " Для задержки и фазы нужны два активных входа.") :
      active && source === "demo" ? "Показана демосерия. Для новой записи по USB выберите частоту внешнего сигнала и нажмите «Измерить»." :
      active ? "Выберите частоту внешнего сигнала для настройки развёртки. Перед измерением закройте меню прибора и вольтметр. GEN остаётся в прежнем состоянии." :
      "В демо CH1 и CH2 имеют заполнение 25% и 75%. Фронт CH2 отстаёт на четверть периода. Для измерения подключите прибор по USB.");
  }

  async function run(link, frequency, signal) {
    if (source === "record") return;
    const config = { source: "external", external: true, rawSamples: true, wait: 80 };
    const count = +$("pulseCount").value;
    source = link ? "external" : "demo";
    list = [];
    record.replaceChildren();
    show(-1);
    try {
      for (let i = 0; i < count; ++i) {
        signal.throwIfAborted();
        const pair = link ? { ...await link.capture(frequency, config, i !== 0, signal), hz: frequency }
                          : demonstration(frequency, i + 1);
        signal.throwIfAborted();
        const result = analyzePulses(pair, edge.value);
        list.push({ pair, result });
        record.add(new Option((i + 1) + " / " + count, String(i)));
        show(i);
        notify((link ? "ШИМ" : "Демо ШИМ") + " · " + (i + 1) + " из " + count);
      }
    } finally {
      if (link) await link.stop();
    }
    const valid = list.filter(({result: r}) => r.ch1.valid && r.ch2.valid).length;
    notify((link ? "ШИМ · GEN без изменений" : "Демо · без USB") +
           " · измерено пар " + valid + " из " + count, valid !== count);
  }

  show(-1);
  return {
    controls, run, openRecord,
    get offline() { return source === "record"; },
    get demo() { return source === "demo" || !!list[at]?.data?.synthetic; },
    get guidance() {
      return source === "record" ? list[at].origin + " · " + list[at].title +
        " · ШИМ по записи без нового захвата." : "";
    },
    exportSeries() {
      if (source === "record") return save(recordPwmCsv(list[at]), list[at].stem + ".csv", "text/csv");
      const body = pulseCsv(list.map(v => v.result));
      save((source === "demo" ? "# SIMULATED\r\n" : "") + body, name() + ".csv", "text/csv");
    },
    exportWave() {
      if (source === "record") return save(recordWaveCsv(list[at]), list[at].stem + "_wave.csv", "text/csv");
      save(encodeWave(list[at].pair, source), name() + "_wave_" + (at + 1) + ".csv", "text/csv");
    }
  };
}
