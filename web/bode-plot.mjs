import { frequencyGap, gainOnly, resolvedPhaseStep } from "./bode-point.mjs";

// Plot dimensions and pointer coordinates use CSS pixels. Only the backing
// store follows the display resolution, leaving the flex layout in charge.
export function createPlot(canvas, onCursor, onAxes) {
  const ctx = canvas.getContext("2d", { alpha: false });
  const colors = { gain: "#ff8800", phase: "#0088ff", delay: "#00ee55", vpp1: "#ffdd00", vpp2: "#00ddff" };
  const russian = /^ru\b/i.test(document.documentElement.lang);
  const units = russian ? { Hz: "Гц", s: "с", V: "В", dB: "дБ", "°": "°" } :
    { Hz: "Hz", s: "s", V: "V", dB: "dB", "°": "°" };
  const prefix = russian ? { 1e6: "М", 1e3: "к", 1: "", 0.001: "м", 1e-6: "мк", 1e-9: "н" } :
    { 1e6: "M", 1e3: "k", 1: "", 0.001: "m", 1e-6: "µ", 1e-9: "n" };
  const limits = new Map();
  const finite = Number.isFinite;
  const clamp = (x, a, b) => Math.max(a, Math.min(b, x));
  let model, layout, drag, lastAxes, records;
  const scaleKey = key => model?.relative && (key === "gain" || key === "phase") ? "relative-" + key : key;

  // Keep the manual scale in data units per division. Changing the window
  // size or replacing a capture must never silently change a selected V/div.
  // Frequency is in log10(Hz) internally on a logarithmic grid.
  function axis(key, low, high, start, end, divisions, unit) {
    const horizontal = key === "x" || key === "time";
    const manual = limits.get(scaleKey(key));
    const span = (manual?.div ?? (high - low) / divisions) * divisions;
    const center = manual?.center ?? (low + high) / 2;
    const min = manual ? (horizontal ? clamp(center - span / 2, low, high - span) : center - span / 2) : low;
    const max = manual ? min + span : high;
    const step = (max - min) / (end - start);
    return { key, low, high, min, max, step, start, end, horizontal, divisions, unit,
      div: manual?.div ?? (high - low) / divisions, center: (min + max) / 2,
      pixel: value => start + (value - min) / step,
      value: pixel => min + (pixel - start) * step };
  }

  function allAxes() {
    return layout ? [layout.x, ...layout.panes.flatMap(p => p.axes)] : [];
  }
  function axes() {
    return allAxes().map(({ key, unit, div, center }) => ({
      key, unit, div, center: unit === "dec" ? 10 ** center : center, auto: !limits.has(scaleKey(key))
    }));
  }
  function reportAxes() {
    if (!onAxes) return;
    const next = axes();
    if (lastAxes?.length === next.length && next.every((axis, i) =>
      Object.keys(axis).every(key => axis[key] === lastAxes[i][key]))) return;
    lastAxes = next;
    onAxes(next);
  }

  function channels() {
    return [1, 2].filter(n => model["show" + n] !== false);
  }

  function connected(a, b, key, ref) {
    if (frequencyGap(a, b) || (key === "phase" && b.phaseBreak)) return false;
    const continuous = ref ? model.referenceUnwrapped ?? model.unwrap : model.unwrap;
    return key !== "phase" || continuous || (!b.extraTurns && resolvedPhaseStep(a[key] - b[key]));
  }

  // Clip before autoscaling. A sparse reference may cross the whole
  // viewport without a sample inside it. Use log(f) at both boundaries,
  // as in reference comparisons, and never bridge a gap or a phase wrap.
  function visibleSeries(series, x, domain, ref) {
    let first = 0, end = series.length;
    while (first < end && domain(series[first].hz) < x.min) ++first;
    while (end > first && domain(series[end - 1].hz) > x.max) --end;
    if (!first && end === series.length) return series;
    function crossing(index, limit) {
      const a = series[index - 1], b = series[index];
      if ((a?.code !== 0 && !gainOnly(a)) || (b?.code !== 0 && !gainOnly(b)) ||
        domain(a.hz) >= limit || domain(b.hz) <= limit) return;
      const hz = x.unit === "dec" ? 10 ** limit : limit;
      const t = Math.log(hz / a.hz) / Math.log(b.hz / a.hz);
      const point = { hz, code: 0, edge: true };
      for (const key of ["gain", "phase", "delay", "vpp1", "vpp2"]) {
        if (finite(a[key]) && finite(b[key]) && connected(a, b, key, ref)) {
          point[key] = a[key] + t * (b[key] - a[key]);
        }
      }
      return point;
    }
    const visible = series.slice(first, end);
    const left = crossing(first, x.min), right = crossing(end, x.max);
    if (left) visible.unshift(left);
    if (right) visible.push(right);
    return visible;
  }

  function yBounds(name, channel, points = [], reference = []) {
    let lo = Infinity, hi = -Infinity;
    if (channel) {
      const { samples, zero, scale } = channel;
      // The last capture has already been scanned by the estimator.
      // Its extrema are raw Q6 counts even when a channel clipped.
      if (finite(channel.min) && finite(channel.max) && channel.min <= channel.max) {
        lo = channel.min;
        hi = channel.max;
      } else {
        for (let i = 0; i < samples.length; ++i) {
          lo = Math.min(lo, samples[i]);
          hi = Math.max(hi, samples[i]);
        }
      }
      lo = (lo - zero) * scale;
      hi = (hi - zero) * scale;
      channel.maxAbs = Math.max(Math.abs(lo), Math.abs(hi));
    } else {
      for (const series of [points, reference]) {
        for (const p of series) {
          if (p.code !== 0 && !(name === "gain" && gainOnly(p))) continue;
          if (name === "volts") {
            if (model.show1 !== false && finite(p.vpp1)) hi = Math.max(hi, p.vpp1);
            if (model.show2 !== false && finite(p.vpp2)) hi = Math.max(hi, p.vpp2);
            lo = 0;
          } else if (finite(p[name])) {
            const sd = series === points ? p[name + "Sd"] || 0 : 0;
            lo = Math.min(lo, p[name] - sd);
            hi = Math.max(hi, p[name] + sd);
          }
        }
      }
    }
    if (hi < lo) return name === "phase" ? [-180, 180] : name === "gain" ? [-30, 6] :
      name === "delay" ? [-.001, .001] : [-1, 1];
    if (name === "volts") return [0, Math.max(hi * 1.1, 0.001)];
    const mid = (hi + lo) / 2;
    const minHalf = model.relative ? (name === "phase" ? .05 : .005) :
      name === "delay" ? Math.max(1e-9, Math.abs(mid) * .001) :
      name === "phase" ? 5 : name === "gain" ? 0.5 : 0.0005;
    const half = Math.max((hi - lo) * 0.6, minHalf);
    return [mid - half, mid + half];
  }

  function label(value, step, unit) {
    if (Math.abs(value) < step * 1e-12) value = 0;
    const magnitude = Math.abs(value) || step;
    let factor = 1;
    if (unit === "Hz") factor = magnitude >= 999999.999 ? 1e6 : magnitude >= 999.999 ? 1e3 : 1;
    if (unit === "s" || unit === "V") {
      factor = magnitude >= 1 ? 1 : magnitude >= 1e-3 ? 1e-3 : magnitude >= 1e-6 ? 1e-6 : 1e-9;
    }
    const digits = clamp(1 - Math.floor(Math.log10(step / factor)), 0, 10);
    return +((value / factor).toFixed(digits)) + (unit === "°" ? "" : " ") + prefix[factor] + units[unit];
  }

  function line(a, b, x, y) {
    ctx.moveTo(a, b);
    ctx.lineTo(x, y);
  }

  function grid(x, panes, font) {
    const width = x.end - x.start, bottom = panes.at(-1).bottom;
    const logarithmic = x.unit === "dec";
    const span = (x.max - x.min) / (logarithmic ? 1 : x.max);
    const spacing = font * (span < 0.001 ? 11 : 6);
    const scale = logarithmic ? v => 10 ** v : v => v;
    ctx.textAlign = "center";
    ctx.textBaseline = "top";
    ctx.fillStyle = "#cccccc";
    ctx.strokeStyle = "#505050";
    ctx.lineWidth = 1.25;
    ctx.beginPath();
    const ticks = [x.start];
    const minor = [];
    // Keep major ticks exactly one displayed division apart, even when
    // the plot is too narrow to label them all. A decade starts at 10^n.
    const decades = logarithmic && x.div === 1;
    const first = decades ? Math.floor(x.min) : x.min;
    const divisions = Math.ceil(x.divisions) + 1;
    const subticks = decades ? [2, 3, 4, 5, 6, 7, 8, 9].map(Math.log10) : [.2, .4, .6, .8];
    for (const p of panes) {
      line(x.start, p.top, x.start, p.bottom);
      line(x.end, p.top, x.end, p.bottom);
    }
    for (let i = 0; i < divisions; ++i) {
      const base = first + i * x.div;
      const pos = x.pixel(base);
      if (pos > x.start + .5 && pos < x.end - .5) {
        for (const p of panes) line(pos, p.top, pos, p.bottom);
        if (pos - ticks.at(-1) >= spacing && x.end - pos >= spacing) ticks.push(pos);
      }
      for (const offset of subticks) {
        const px = x.pixel(base + offset * x.div);
        if (px > x.start + .5 && px < x.end - .5) minor.push(px);
      }
    }
    ctx.stroke();
    if (width / x.divisions > 3.5 * spacing) {
      for (const pos of minor) {
        if (ticks.every(t => Math.abs(t - pos) >= spacing) && x.end - pos >= spacing) ticks.push(pos);
      }
      ticks.sort((a, b) => a - b);
    }
    ticks.push(x.end);
    for (const [i, pos] of ticks.entries()) {
      const value = scale(x.value(pos));
      const step = logarithmic ? value * Math.min(0.1, x.div / 5) : x.div;
      const text = label(value, step, model.mode === "wave" ? "s" : "Hz");
      const left = i ? (ticks[i - 1] + pos) / 2 : 0;
      const right = i + 1 < ticks.length ? (ticks[i + 1] + pos) / 2 : canvas.clientWidth;
      const margin = Math.min(ctx.measureText(text).width + 4, right - left) / 2;
      ctx.fillText(text, clamp(pos, left + margin, right - margin), bottom + 6, right - left - 4);
    }
    ctx.strokeStyle = "#303030";
    ctx.lineWidth = 0.8;
    ctx.beginPath();
    for (const pos of minor) for (const p of panes) line(pos, p.top, pos, p.bottom);
    ctx.stroke();
    ctx.textBaseline = "middle";
    for (const { top, bottom, axes, rows } of panes) {
      const labelStride = Math.max(1, Math.ceil(rows * font * 1.35 / (bottom - top)));
      ctx.strokeStyle = "#505050";
      ctx.beginPath();
      for (let i = 0; i <= rows; ++i) {
        const pos = top + (bottom - top) * i / rows;
        line(x.start, pos, x.end, pos);
        if (i !== rows && (i % labelStride || rows - i < labelStride)) continue;
        axes.forEach((y, idx) => {
          ctx.fillStyle = y.color || "#ccc";
          ctx.textAlign = idx ? "left" : "right";
          ctx.fillText(label(y.value(pos), y.div, y.unit),
            idx ? x.end + 6 : x.start - 6, pos, x.start - 8);
        });
      }
      ctx.stroke();
    }
  }

  function trace(series, key, x, y, ref) {
    const color = colors[key];
    ctx.strokeStyle = ctx.fillStyle = color;
    if (!ref && (key === "gain" || key === "phase")) {
      ctx.globalAlpha = 0.68;
      ctx.beginPath();
      for (const p of series) {
        const sd = p[key + "Sd"];
        if (p.code !== 0 || !finite(p[key]) || !(sd > 0)) continue;
        const at = x(p.hz), a = y(p[key] - sd), b = y(p[key] + sd);
        line(at, a, at, b);
        line(at - 2, a, at + 2, a);
        line(at - 2, b, at + 2, b);
      }
      ctx.stroke();
      ctx.globalAlpha = 1;
    }
    ctx.setLineDash(ref ? [6, 4] : []);
    ctx.globalAlpha = ref ? 0.65 : 1;
    ctx.lineWidth = ref ? 1 : 1.5;
    ctx.beginPath();
    let previous = null;
    for (const p of series) {
      if ((p.code !== 0 && !(key === "gain" && gainOnly(p))) || !finite(p[key])) {
        previous = null;
        continue;
      }
      const at = x(p.hz), pos = y(p[key]);
      if (!previous || !connected(previous, p, key, ref)) {
        ctx.moveTo(at, pos);
        if (!p.edge) ctx.fillRect(at - 1.5, pos - 1.5, 3, 3);
      } else {
        // Markers and reference comparisons interpolate against log(f).
        // Keep the displayed segment on that curve on a linear axis too.
        if (model.spacing === "linear" && p.hz > previous.hz * 1.05) {
          const ratio = p.hz / previous.hz;
          const steps = Math.ceil(Math.log(ratio) * 10);
          for (let i = 1; i < steps; ++i) {
            const t = i / steps;
            ctx.lineTo(x(previous.hz * ratio ** t), y(previous[key] + t * (p[key] - previous[key])));
          }
        }
        ctx.lineTo(at, pos);
      }
      previous = p;
    }
    ctx.stroke();
    ctx.globalAlpha = 1;
    ctx.setLineDash([]);
    ctx.lineWidth = 1;
  }

  // Keep both extrema, in time order, even when hundreds of samples fall
  // into one screen column. Bound the number of segments by the viewport.
  function waveform({ samples, zero, scale, color }, x, y) {
    const rate = model.capture.rate;
    const last = Math.min(samples.length - 1, Math.ceil(x.max * rate));
    const stride = x.step * rate;
    const origin = x.min * rate;
    const point = i => ctx.lineTo(x.pixel(i / rate), y((samples[i] - zero) * scale));
    ctx.strokeStyle = color;
    ctx.lineWidth = 1.25;
    ctx.beginPath();
    let i = Math.max(0, Math.floor(origin));
    // Include the samples crossing both viewport edges. Bin the remaining
    // samples by their actual pixel column, including fractional time shifts.
    if (i <= last) point(i++);
    while (i < last) {
      let a = i, b = i;
      const column = Math.floor((i - origin) / stride);
      const end = clamp(Math.ceil(origin + (column + 1) * stride), i + 1, last);
      for (let j = i + 1; j < end; ++j) {
        if (samples[j] < samples[a]) a = j;
        if (samples[j] > samples[b]) b = j;
      }
      if (a > b) [a, b] = [b, a];
      point(a);
      if (b !== a) point(b);
      i = end;
    }
    if (i === last) point(last);
    ctx.stroke();
  }

  function zeroMarker(x, y, side) {
    const pos = y.pixel(0);
    if (pos < y.end || pos > y.start) return;
    const edge = side ? x.end : x.start;
    ctx.fillStyle = ctx.strokeStyle = y.color;
    ctx.beginPath();
    ctx.moveTo(edge, pos - 5);
    ctx.lineTo(edge + (side ? -7 : 7), pos);
    ctx.lineTo(edge, pos + 5);
    ctx.fill();
    ctx.globalAlpha = .5;
    ctx.setLineDash([4, 6]);
    ctx.lineDashOffset = side ? 5 : 0;
    ctx.beginPath();
    line(x.start, pos, x.end, pos);
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.globalAlpha = 1;
  }

  function annotations({ axes, top, bottom }, x, at) {
    const { points, markers, cursor, cursor2 } = model;
    const gain = axes.find(a => a.key === "gain");
    if (gain && finite(markers?.reference)) {
      ctx.strokeStyle = "#bbbbbb";
      ctx.setLineDash([3, 5]);
      ctx.beginPath();
      const pos = gain.pixel(markers.reference);
      line(x.start, pos, x.end, pos);
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.strokeStyle = "#ffc46e";
      for (const { db, crossings } of markers.levels) {
        for (const hz of crossings) {
          ctx.beginPath();
          ctx.arc(at(hz), gain.pixel(markers.reference + db), 3, 0, Math.PI * 2);
          ctx.stroke();
        }
      }
      const p = points[markers.peak];
      if (p) {
        ctx.fillStyle = colors.gain;
        const px = at(p.hz), py = gain.pixel(p.gain);
        ctx.beginPath();
        line(px - 4, py - 8, px + 4, py - 8);
        ctx.lineTo(px, py - 1);
        ctx.fill();
      }
    }
    ctx.strokeStyle = "#ff5555";
    ctx.beginPath();
    // Missing a reference at an adaptive midpoint is a gap in H/H₀, not
    // a rejected measurement. Reserve red crosses for acquisition faults.
    for (const p of points) if (p.code !== 0 && !gainOnly(p) && !(model.relative && p.code === 6)) {
      const px = at(p.hz);
      line(px - 3, bottom - 8, px + 3, bottom - 2);
      line(px + 3, bottom - 8, px - 3, bottom - 2);
    }
    ctx.stroke();
    ctx.setLineDash([4, 4]);
    ctx.textAlign = "center";
    ctx.textBaseline = "top";
    let previous;
    for (const [i, id] of [cursor, cursor2].entries()) {
      if (!points[id]) continue;
      const px = at(points[id].hz);
      if (px < x.start - 1e-6 || px > x.end + 1e-6) continue;
      ctx.fillStyle = ctx.strokeStyle = i ? "#bcbcbc" : "#eeeeee";
      ctx.beginPath();
      line(px, top, px, bottom);
      ctx.stroke();
      const labelX = clamp(px, x.start + 11, x.end - 11);
      const y = top + (Math.abs(labelX - previous) < 23 ? 23 : 0);
      ctx.beginPath();
      ctx.moveTo(labelX - 10, y);
      ctx.lineTo(labelX + 10, y);
      ctx.lineTo(labelX + 10, y + 15);
      ctx.lineTo(px, y + 21);
      ctx.lineTo(labelX - 10, y + 15);
      ctx.fill();
      ctx.fillStyle = "#111";
      ctx.fillText("C" + (i + 1), labelX, y + 2, 18);
      previous = labelX;
    }
  }

  function paint() {
    if (!model) return;
    const { clientWidth: width, clientHeight: height } = canvas;
    const ratio = window.devicePixelRatio || 1;
    const w = Math.round(width * ratio), h = Math.round(height * ratio);
    layout = null;
    if (!w || !h) return;
    if (canvas.width !== w) canvas.width = w;
    if (canvas.height !== h) canvas.height = h;
    ctx.setTransform(w / width, 0, 0, h / height, 0, 0);
    ctx.fillStyle = "#000";
    ctx.fillRect(0, 0, width, height);
    if (width < 150 || height < 90) return;
    const { mode, spacing, points, reference, capture } = model;
    const font = width < 500 ? 11 : 13;
    ctx.font = font + "px Arial";
    const left = Math.min(font * 6, width * 0.23);
    const wave = mode === "wave";
    const right = width - (mode === "both" || (wave && channels().length === 2) ? left : font);
    const top = font, bottom = height - font - 12;
    const logarithmic = !wave && spacing !== "linear";
    const domain = logarithmic ? Math.log10 : v => v;
    let x;
    if (wave) {
      x = axis("time", 0, records ? Math.max(1, capture.ch1.length - 1) / capture.rate : 1, left, right, 10, "s");
    } else {
      const series = points.length ? points : reference || [];
      let a = Math.round(model.from) || series[0]?.hz || 10;
      let b = Math.round(model.to) || series.at(-1)?.hz || 30000000;
      if (a <= 0 || b < a) [a, b] = [10, 30000000];
      if (a === b) [a, b] = [a * 0.95, b * 1.05];
      const span = domain(b) - domain(a);
      x = axis("x", domain(a), domain(b), left, right, logarithmic && span >= 1 ? span : 10,
        logarithmic ? "dec" : "Hz");
    }
    const at = hz => x.pixel(domain(hz));
    const visible = wave ? [] : visibleSeries(points, x, domain, false);
    const baseline = !wave && reference ? visibleSeries(reference, x, domain, true) : [];
    const panes = [];
    function pane(t, b, ...keys) {
      const rows = wave ? 8 : mode === "split" ? 4 : 6;
      const axes = keys.map(key => {
        const unit = key === "gain" ? "dB" : key === "phase" ? "°" : key === "delay" ? "s" : "V";
        const record = wave && records?.[key];
        const y = axis(key, ...(record?.bounds ?? yBounds(key, null, visible, baseline)), b, t, rows, unit);
        y.color = record?.color || colors[key];
        return y;
      });
      panes.push({ top: t, bottom: b, axes, rows });
    }
    if (mode === "split") {
      const mid = (top + bottom) / 2;
      pane(top, mid - font * 0.8, "gain");
      pane(mid + font * 0.8, bottom, "phase");
    } else if (mode === "both") pane(top, bottom, "gain", "phase");
    else if (wave) pane(top, bottom, ...channels().map(n => "ch" + n));
    else pane(top, bottom, mode);
    layout = { x, panes, at };
    grid(x, panes, font);
    for (const p of panes) {
      ctx.save();
      ctx.beginPath();
      ctx.rect(left - 1, p.top - 1, right - left + 2, p.bottom - p.top + 2);
      ctx.clip();
      if (wave && records) {
        p.axes.forEach((y, idx) => zeroMarker(x, y, idx));
        for (const y of p.axes) waveform(records[y.key], x, y.pixel);
      } else if (!wave) {
        for (const y of p.axes) {
          for (const key of y.key === "volts" ? channels().map(n => "vpp" + n) : [y.key]) {
            if (baseline.length) trace(baseline, key, at, y.pixel, true);
            trace(visible, key, at, y.pixel, false);
          }
        }
        annotations(p, x, at);
      }
      ctx.restore();
    }
    reportAxes();
  }

  function hit(event) {
    if (!layout) return null;
    const rect = canvas.getBoundingClientRect();
    const px = (event.clientX - rect.left) * canvas.clientWidth / rect.width;
    const py = (event.clientY - rect.top) * canvas.clientHeight / rect.height;
    const { x, panes } = layout;
    const pane = panes.find(p => py >= p.top && py <= p.bottom);
    if (py > panes.at(-1).bottom) return { px, py, axis: x, margin: true };
    if (!pane) return null;
    if (px < x.start || px > x.end) {
      const axis = px < x.start ? pane.axes[0] : pane.axes[1];
      return axis ? { px, py, axis, margin: true } : null;
    }
    const secondary = panes.flatMap(p => p.axes).find(a => a.key === "phase" || a.key === "ch2");
    const y = (event.shiftKey && secondary) || pane.axes[0];
    return { px, py, axis: event.ctrlKey && y ? y : x };
  }

  function apply(a, center, div) {
    // Vertical offsets deliberately allow both rails outside the record.
    // Horizontal zoom is limited by the actual capture and never wraps.
    const span = div * a.divisions;
    if (!finite(center) || !finite(div) || div < 1e-12 || div > 1e12 ||
        Math.abs(center) > div * 1e10) return false;
    if (a.horizontal && span < (a.high - a.low) * 1e-6) return false;
    if (a.horizontal && span >= a.high - a.low) limits.delete(scaleKey(a.key));
    else limits.set(scaleKey(a.key), { center, div });
    paint();
    return true;
  }

  function setAxis(key, { center, div } = {}) {
    const a = allAxes().find(axis => axis.key === key);
    if (!a || (center !== undefined && !finite(center))) return false;
    const value = center === undefined ? a.center : a.unit === "dec" ? Math.log10(center) : center;
    drag = null;
    return apply(a, value, div === undefined ? a.div : div);
  }
  function pan(key, divisions) {
    const a = allAxes().find(axis => axis.key === key);
    if (!a || !finite(divisions)) return false;
    drag = null;
    return apply(a, a.center + divisions * a.div, a.div);
  }
  function step(key, direction) {
    const a = allAxes().find(axis => axis.key === key);
    if (!a || !finite(direction) || !direction) return false;
    // One 1–2–5 step from an arbitrary wheel zoom. Build decimal powers
    // from strings to avoid treating 0.00009999999999 as a different stop.
    const order = Math.floor(Math.log10(a.div));
    const stops = [.5, 1, 2, 5, 10, 20].map(v => Number(v + "e" + order));
    const div = direction > 0 ? stops.reverse().find(v => v < a.div * (1 - 1e-10)) :
      stops.find(v => v > a.div * (1 + 1e-10));
    return setAxis(key, { div });
  }
  canvas.addEventListener("wheel", event => {
    const pos = hit(event);
    if (!pos) return;
    event.preventDefault();
    const { axis: a, px, py } = pos;
    const zoom = Math.exp(clamp(event.deltaY * (event.deltaMode ? 0.03 : 0.002), -0.5, 0.5));
    const value = a.value(a.horizontal ? px : py);
    apply(a, value + (a.center - value) * zoom, a.div * zoom);
  }, { passive: false });
  canvas.addEventListener("pointerdown", event => {
    if (event.button !== 0 || drag) return;
    const pos = hit(event);
    if (!pos) return;
    canvas.setPointerCapture(event.pointerId);
    drag = { ...pos, id: event.pointerId, second: event.shiftKey,
      x: event.clientX, y: event.clientY, moved: false };
  });
  canvas.addEventListener("pointermove", event => {
    if (drag?.id !== event.pointerId) return;
    const dx = drag.x - event.clientX, dy = drag.y - event.clientY;
    if (!drag.moved && Math.hypot(dx, dy) < 4) return;
    drag.moved = true;
    const a = drag.axis;
    apply(a, a.center + (a.horizontal ? dx : dy) * a.step, a.div);
  });
  canvas.addEventListener("pointerup", event => {
    if (drag?.id !== event.pointerId) return;
    const { moved, second, px, margin } = drag;
    drag = null;
    if (moved || margin || !layout || model.mode === "wave") return;
    let closest = -1, distance = Infinity;
    model.points.forEach((p, index) => {
      const x = layout.at(p.hz), delta = Math.abs(px - x);
      if (x >= layout.x.start - 1e-6 && x <= layout.x.end + 1e-6 && delta < distance) {
        closest = index;
        distance = delta;
      }
    });
    if (closest >= 0) onCursor(closest, second);
  });
  canvas.addEventListener("lostpointercapture", event => {
    if (drag?.id === event.pointerId) drag = null;
  });
  function reset(key) {
    if (key === undefined) limits.clear();
    else limits.delete(scaleKey(key));
    drag = null;
    paint();
  }
  function alignChannels() {
    if (!records || model.mode !== "wave") return;
    // Both channels share zero and the same 1–2–5 scale. Reserve 4%
    // above the largest actual peak in the four divisions on each side.
    const need = Math.max(.0005, records.ch1.maxAbs, records.ch2.maxAbs) * 1.04 / 4;
    const order = Math.floor(Math.log10(need));
    const div = [1, 2, 5, 10].map(v => Number(v + "e" + order)).find(v => v >= need);
    for (const key of ["ch1", "ch2"]) limits.set(key, { center: 0, div });
    drag = null;
    paint();
  }
  function draw(data) {
    if (data.mode === "delay") {
      // Retain every original index for both cursors. A missing derivative
      // breaks the line without turning a valid gain point into a rejection.
      const withDelay = (series, delays) => series?.map(({ hz, measuredHz, gapBefore, code, gain, phase, delay }, i) =>
        ({ hz, measuredHz, gapBefore, code, gain, phase, delay: delays ? delays[i] : delay }));
      data = { ...data, points: withDelay(data.points, data.markers?.delays),
        reference: withDelay(data.reference, data.markers?.referenceDelays) };
    }
    if (model && (model.spacing !== data.spacing || model.from !== data.from || model.to !== data.to)) {
      limits.delete("x");
      drag = null;
    }
    if (!!model?.relative !== !!data.relative) {
      // Changing the normalization must not inherit a small offset/division
      // from the previous ratio or disturb the scale of the original trace.
      limits.delete("relative-gain");
      limits.delete("relative-phase");
      drag = null;
    } else if (!!model?.unwrap !== !!data.unwrap) limits.delete(scaleKey("phase"));
    if (model?.mode !== data.mode || model?.show1 !== data.show1 || model?.show2 !== data.show2) drag = null;
    if (data.mode === "wave" && (!records || model?.capture !== data.capture)) {
      // Reusing the immutable record on zoom/pan avoids rescanning both
      // full buffers on every pointer event just to determine Y bounds.
      const { capture } = data;
      records = null;
      if (capture?.ch1?.length && capture?.ch2?.length && capture.rate > 0) {
        const span = limits.get("time")?.div * 10;
        const duration = (capture.ch1.length - 1) / capture.rate;
        if (span >= duration || span < duration * 1e-6) limits.delete("time");
        records = {};
        for (const n of [1, 2]) {
          const key = "ch" + n;
          const channel = { samples: capture[key], zero: capture["zero" + n],
            scale: capture["scale" + n], color: colors["vpp" + n],
            min: capture.reading?.["min" + n], max: capture.reading?.["max" + n] };
          channel.bounds = yBounds(key, channel);
          records[key] = channel;
        }
      }
    } else if (data.mode !== "wave") records = null;
    model = data;
    paint();
  }
  canvas.addEventListener("dblclick", event => {
    const pos = hit(event);
    reset(pos?.margin ? pos.axis.key : undefined);
  });
  new ResizeObserver(paint).observe(canvas);
  return { draw, reset, axes, step, pan, setAxis, alignChannels };
}
