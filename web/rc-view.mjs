import { fitRC } from "./rc-model.mjs";

const el = id => document.getElementById(id);
let observer;

function residuals(canvas, rows, hz, fmt) {
  const ratio = window.devicePixelRatio || 1, w = canvas.clientWidth, h = canvas.clientHeight;
  if (!w || !h) return;
  canvas.width = Math.round(ratio * w);
  canvas.height = Math.round(ratio * h);
  const c = canvas.getContext("2d");
  c.scale(ratio, ratio);
  const left = 92, right = w - 12, bottom = h - 24;
  const f0 = rows[0].usedHz, f1 = rows.at(-1).usedHz;
  const x = f => left + Math.log(f / f0) / Math.log(f1 / f0) * (right - left);
  c.font = "12px Segoe UI, sans-serif";
  const n = Math.max(1, Math.floor((right - left) / 134));
  for (let i = 0; i <= n; ++i) {
    const f = f0 * (f1 / f0) ** (i / n);
    const px = x(f);
    c.fillStyle = "#333";
    c.fillRect(Math.round(px), 6, 1, bottom - 6);
    c.fillStyle = "#bdbdbd";
    c.textAlign = i === 0 ? "left" : i === n ? "right" : "center";
    c.fillText(hz(f), px, h - 6);
  }
  for (const [key, center, color, unit, floor] of [
    ["deltaDb", 34, "#ff9d30", "дБ", .001], ["deltaDeg", bottom - 29, "#54b8ff", "°", .01]
  ]) {
    const limit = rows.reduce((a, r) => Math.max(a, Math.abs(r[key])), floor);
    const precision = Math.max(0, 1 - Math.floor(Math.log10(limit)));
    const scale = Math.ceil(limit * 10 ** precision) / 10 ** precision;
    c.fillStyle = "#606060";
    c.fillRect(left, center, right - left, 1);
    c.fillStyle = color;
    c.textAlign = "right";
    c.fillText("Δ " + (key === "deltaDb" ? "АЧХ" : "ФЧХ"), left - 11, center - 3);
    c.fillText("±" + fmt(scale, precision, " " + unit), left - 11, center + 13);
    for (const r of rows) {
      const px = x(r.usedHz), py = center - 24 * r[key] / scale;
      c.beginPath();
      c.arc(px, py, r.outlier ? 3 : 1.8, 0, 2 * Math.PI);
      if (r.outlier) {
        c.strokeStyle = "#ff7762";
        c.stroke();
      } else c.fill();
    }
  }
}

// Work only while the user is looking at the original table. H/H0 is a
// separate view, so it must never change this result or its frequency grid.
export function prepareRC(points, source, { save, fmt, hz, timeLabel }) {
  const details = el("rcFit"), values = el("rcValues"), plot = el("rcErrors");
  observer?.disconnect();
  observer = undefined;
  details.open = false;
  values.replaceChildren();
  plot.hidden = true;
  let fit;
  details.ontoggle = () => {
    if (!details.open || fit) return;
    fit = fitRC(points, { residuals: true });
    el("rcSave").onclick = () => save(JSON.stringify({ source, ...fit }, null, 2),
      "rc-fit.json", "application/json");
    const title = el("rcSummary"), note = el("rcNote");
    title.textContent = (source === "demo" ? "ДЕМО · " : "") + (fit.type ?
      (fit.type === "lowpass" ? "ФНЧ" : "ФВЧ") + " · одно звено" : "Оценка недоступна") +
      " · Точек " + fit.accepted + " из " + fit.total;
    if (!fit.type) {
      note.textContent = ({
        insufficient: "Нужны минимум три разные частоты с пригодными усилением и фазой.",
        "poor-fit": "Измерения плохо согласуются с однозвенной моделью. Проверьте форму АЧХ и фазу.",
        "cutoff-outside-span": "Нет точек по обе стороны среза. Расширьте диапазон измерений."
      })[fit.status];
      return;
    }
    function field(name, value) {
      const d = document.createElement("div"), b = document.createElement("b");
      d.textContent = name;
      b.textContent = value;
      d.append(b);
      values.append(d);
    }
    const cc = fit.crossing;
    field("Срез модели", hz(fit.fcHz));
    field("Постоянная τ = RC", timeLabel(fit.tauSeconds));
    field("Усиление в полосе", fmt(fit.passbandDb, 3, " дБ"));
    field("Уровень ½ мощности", fmt(fit.halfPowerDb, 3, " дБ"));
    field("Срез по точкам", hz(cc?.hz));
    field("Фаза на пересечении", fmt(cc?.phaseDeg, 2, "°"));
    note.textContent = "СКО относительно модели по всем пригодным точкам " +
      fmt(fit.rmsDb, 4, " дБ") + " и " + fmt(fit.rmsDeg, 3, "°") + ". " +
      (fit.outliers.length ? "Красным отмечены выбросы (" + fit.outliers.length + "). " : "") +
      (cc ? "Соседние точки для пересечения " + cc.bracketHz.map(hz).join(" и ") + "." :
        "Нет соседних измерений, подтверждающих пересечение уровня половинной мощности.");
    plot.hidden = false;
    const paint = () => residuals(plot, fit.residuals, hz, fmt);
    observer = new ResizeObserver(paint);
    observer.observe(plot);
    paint();
  };
}
