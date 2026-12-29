// Separate canvas and state for the synthetic preview. No USB path.
export function createPreview(canvas, notify, onPaint) {
  const $ = id => document.getElementById(id);
  const c = canvas.getContext("2d", { alpha: false });
  const colors = ["#ffff00", "#00ffff"];
  const baseline = [2.15, 5.85];
  const left = 1, top = 48, dx = 102, dy = 63;
  const right = left + dx * 10, bottom = top + dy * 8;
  const cx = left + dx * 5, cy = top + dy * 4;
  const grid = document.createElement("canvas");
  grid.width = canvas.width;
  grid.height = canvas.height;
  const g = grid.getContext("2d", { alpha: false });
  g.fillStyle = "#303030";
  for (let i = 0; i <= 10; ++i) g.fillRect(left + i * dx, top, 1, bottom - top);
  for (let i = 0; i <= 8; ++i) g.fillRect(left, top + i * dy, right - left, 1);
  g.fillStyle = "#484848";
  g.fillRect(cx, top, 1, bottom - top);
  g.fillRect(left, cy, right - left, 1);
  for (let i = 1; i < 50; i++) g.fillRect(left + Math.round(i * dx / 5), cy - 3, 1, 7);
  for (let i = 1; i < 40; i++) g.fillRect(cx - 3, top + Math.round(i * dy / 5), 7, 1);
  g.strokeStyle = "#555";
  g.strokeRect(left + .5, top + .5, right - left, bottom - top);
  const time = $("timebase"), freq = $("frequency"), freqUnit = $("frequencyUnit");
  const unit = (value, suffix) => !value ? "0 " + suffix : value >= 1 ? +value.toPrecision(4) + " " + suffix :
    value >= 1e-3 ? +(value * 1e3).toPrecision(4) + " м" + suffix :
    value >= 1e-6 ? +(value * 1e6).toPrecision(4) + " мк" + suffix :
    +(value * 1e9).toPrecision(4) + " н" + suffix;
  for (let n = -9; n <= 0; ++n) {
    for (const step of [1, 2, 5]) {
      const t = Number(step + "e" + n);
      time.add(new Option(unit(t, "с") + "/дел", t));
    }
  }
  const channels = baseline.map((y, i) => {
    const id = i + 1, select = $("scale" + id), toggle = $("visible" + id);
    for (const v of [.001, .002, .005, .01, .02, .05, .1, .2, .5, 1, 2, 5, 10]) {
      select.add(new Option(unit(v, "В") + "/дел", v));
    }
    toggle.onclick = () => {
      toggle.setAttribute("aria-pressed", toggle.getAttribute("aria-pressed") !== "true");
      draw();
    };
    select.onchange = () => draw();
    return { select, toggle, y };
  });
  let active, paused, shape, timer, tick, drag, offset, frequency;
  let period, phase, delay;
  function text(value, x, y, color = "#eee", align = "left", context = g) {
    context.font = "600 17px Arial, sans-serif";
    context.fillStyle = color;
    context.textAlign = align;
    context.fillText(value, x, y);
  }
  function tag(label, x, y, color) {
    g.fillStyle = color;
    g.fillRect(x, y, 54, 21);
    text(label, x + 27, y + 17, "#000", "center");
  }
  // Test the painted silhouettes first, then the wider CH1/CH2 grip. H is on
  // top, including when its off-screen arrow covers part of T.
  const handles = [];
  function marker(label, x, y, color, angle = 0, channel) {
    y = Math.round(y);
    handles.push({ x, y, angle, channel, axis: label === "H" ? "x" : label === "T" ? "t" : "y" });
    c.save();
    c.translate(x, y);
    c.rotate(angle);
    c.fillStyle = color;
    c.beginPath();
    c.moveTo(-9, -9); c.lineTo(5, -9); c.lineTo(14, 0);
    c.lineTo(5, 9); c.lineTo(-9, 9); c.fill();
    c.restore();
    c.font = "bold 14px Arial";
    c.textAlign = "center";
    c.fillStyle = "#000";
    c.fillText(label, x, y + 5);
  }
  function handleAt({ x, y }) {
    if (x < 0 || y < 0 || x >= canvas.width || y >= canvas.height) return;
    for (let i = handles.length - 1; i >= 0; --i) {
      const handle = handles[i], u = x - handle.x, v = y - handle.y;
      const down = handle.angle === Math.PI / 2;
      const along = down ? v : handle.angle === Math.PI ? -u : u;
      const across = Math.abs(down ? u : v);
      if (along >= -9 && across <= 9 && along + across <= 14) return handle;
    }
    // Match the T10a grid. Hidden channels have no handle in this frame.
    // Equal baselines can still be separated above and below their row.
    const px = Math.floor(x), py = Math.floor(y);
    if (px >= left && px < left + 72 && py >= top && py < bottom) {
      let best, distance = 33;
      for (const h of handles) {
        if (h.axis !== "y") continue;
        const d = Math.abs(py-h.y);
        if (d < distance || (best && best.y === h.y && py > h.y)) {
          best = h;
          distance = d;
        }
      }
      if (best) return best;
    }
    return null;
  }
  const clampTrigger = y => Math.max(top + 10, Math.min(bottom - 10, y));
  const triggerY = ch => clampTrigger(ch.base - ch.trigger * dy / Number(ch.select.value));
  // Cache the instrument readouts with the graticule. Only the traces and
  // position markers need repainting between changes of settings.
  function draw() {
    if (!active) return;
    const div = Number(time.value), degrees = Number($("phaseShift").value);
    period = dx / (frequency * div);
    phase = degrees * Math.PI / 180;
    $("angle").value = degrees;
    g.fillStyle = "#212121";
    g.fillRect(0, 0, canvas.width, 44);
    g.fillRect(0, 556, canvas.width, 44);
    g.fillStyle = "#000";
    for (const x of [266, 536, 766]) g.fillRect(x, 556, 4, 44);
    text("ДЕМО", 13, 28);
    text(paused ? "ПАУЗА" : "RUN", 87, 28, paused ? "#ff8c30" : "#00ff00");
    if (delay) text("H   " + (delay < 0 ? "−" : "+") + unit(Math.abs(delay), "с"), 204, 28, "#62ee80");
    tag("GEN", cx - 74, 11, "#ff3080");
    text({ sine: "Синус", square: "Меандр", triangle: "Треугольник" }[shape], cx - 8, 28);
    const hz = frequency >= 1e6 ? [1e6, "МГц"] : frequency >= 1000 ? [1000, "кГц"] : [1, "Гц"];
    text("F   " + +(frequency / hz[0]).toPrecision(5) + " " + hz[1], 865, 28, "#eee", "right");
    text("T   " + unit(1 / frequency, "с"), 1009, 28, "#eee", "right");
    for (const [i, channel] of channels.entries()) {
      const x = i * 270;
      channel.enabled = channel.toggle.getAttribute("aria-pressed") === "true";
      channel.base = top + channel.y * dy;
      channel.center = channel.base - channel.dc * dy / Number(channel.select.value);
      channel.amplitude = channel.peak * dy / Number(channel.select.value);
      tag("CH" + (i + 1), x, 556, channel.enabled ? colors[i] : "#777");
      if (!channel.enabled) { text("Выкл.", x + 65, 573, "#aaa"); continue; }
      text(channel.select.selectedOptions[0].text, x + 256, 573, "#eee", "right");
      text("Vpp", x + 6, 595, "#aaa");
      text(unit(2 * channel.peak, "В"), x + 48, 595, colors[i]);
      text("RMS", x + 125, 595, "#aaa");
      const ac = channel.peak / Math.sqrt({ sine: 2, square: 1, triangle: 3 }[shape]);
      text(unit(Math.hypot(channel.dc, ac), "В"),
        x + 256, 595, colors[i], "right");
    }
    tag("HOR", 540, 556, "#328dff");
    text(time.selectedOptions[0].text, 756, 573, "#eee", "right");
    text("Окно", 546, 595, "#aaa");
    text(unit(div * 10, "с"), 756, 595, "#eee", "right");
    tag("Δφ", 770, 556, "#b957ff");
    text("CH2 − CH1", 834, 573);
    const both = channels.every(ch => ch.enabled);
    const enabled = channels.filter(ch => ch.enabled);
    const clipped = enabled.some(ch => ch.center - ch.amplitude < top || ch.center + ch.amplitude > bottom);
    const names = channels.flatMap((ch, i) => ch.enabled ? ["CH" + (i + 1)] : []);
    const source = enabled[0];
    $("streamStats").textContent = !source ? "Включите CH1 или CH2" :
      clipped ? "Сигнал за границей · Нажмите «Авто»" :
      source.trigger ? "Метка T · " + names[0] + " " + (source.trigger < 0 ? "−" : "+") + unit(Math.abs(source.trigger), "В") :
      names.join(" + ") + "   ·   10 × 8 делений";
    $("streamStats").classList.toggle("gain", clipped || !names.length);
    $("fitDemo").disabled = !names.length;
    text(both ? degrees + "°" : "—", 1011, 573, "#eee", "right");
    text("Задержка CH2", 776, 595, "#aaa");
    const lag = -degrees / (360 * frequency);
    text(!both ? "—" : lag === 0 ? "0 с" : (lag < 0 ? "−" : "") + unit(Math.abs(lag), "с"),
      1011, 595, "#eee", "right");
    paint();
  }
  function valueAt(x, i) {
    const cycles = (x - cx) / period - (delay * frequency) % 1;
    const s = Math.sin(cycles * 2 * Math.PI + offset + (i ? phase : 0));
    return shape === "sine" ? s : shape === "square" ? (s < 0 ? -1 : 1) : 2 / Math.PI * Math.asin(s);
  }
  function paint() {
    c.drawImage(grid, 0, 0);
    c.save();
    c.beginPath(); c.rect(left, top, right - left, bottom - top); c.clip();
    c.lineWidth = 2;
    c.lineJoin = "round";
    const dense = period < 5;
    for (const [i, { enabled, center, amplitude }] of channels.entries()) {
      if (!enabled) continue;
      if (dense) {
        c.fillStyle = colors[i] + "44";
        c.fillRect(left, center - amplitude, right - left, 2 * amplitude);
        continue;
      }
      c.beginPath();
      let previous;
      for (let x = left; x <= right; x++) {
        const y = center - valueAt(x, i) * amplitude;
        if (shape === "square" && x > left && previous !== y) c.lineTo(x, previous);
        c.lineTo(x, y);
        previous = y;
      }
      c.strokeStyle = colors[i];
      c.stroke();
    }
    c.restore();
    handles.length = 0;
    for (const [i, ch] of channels.entries()) {
      if (ch.enabled) marker(String(i + 1), left + 10, ch.base, colors[i], 0, ch);
    }
    const source = channels.find(ch => ch.enabled);
    if (source) marker("T", right - 10, triggerY(source), "#a000ff", Math.PI, source);
    const h = cx + delay * dx / Number(time.value);
    marker("H", Math.max(left+12, Math.min(right-12, h)), top+10, "#00ff00",
      h < left+12 ? Math.PI : h > right-12 ? 0 : Math.PI / 2);
    if (source && dense) text("Уменьшите время на деление", cx, cy - 8, "#fff", "center", c);
    if (!source) text("Каналы выключены", cx, cy - 8, "#ddd", "center", c);
    onPaint();
  }
  function chooseShape(name) {
    shape = name;
    for (const el of document.querySelectorAll("[data-wave]")) el.setAttribute("aria-pressed", el.dataset.wave === shape);
    draw();
  }
  function reset() {
    delay = 0;
    frequency = 1000;
    freqUnit.value = "1";
    freq.value = frequency; time.value = "0.0002"; $("phaseShift").value = -60;
    channels.forEach(({ select, toggle }, i) => {
      channels[i].y = baseline[i];
      channels[i].peak = i ? .3 : .75;
      channels[i].dc = 0;
      channels[i].trigger = 0;
      $("amplitude" + (i + 1)).value = channels[i].peak * 2;
      $("bias" + (i + 1)).value = 0;
      select.value = i ? "0.2" : "0.5";
      toggle.setAttribute("aria-pressed", true);
    });
    offset = 0;
    chooseShape("sine");
  }
  $("defaults").onclick = reset;
  for (const el of document.querySelectorAll("[data-wave]")) el.onclick = () => chooseShape(el.dataset.wave);
  const fitTime = () => {
    time.selectedIndex = [...time.options].findIndex(o => Number(o.value) * frequency >= .18);
  };
  // Keep the instrument's zero arrows independent of the DC component.
  $("fitDemo").onclick = () => {
    delay = 0;
    fitTime();
    const both = channels.every(ch => ch.enabled);
    channels.forEach((ch, i) => {
      if (!ch.enabled) return;
      ch.y = both ? baseline[i] : 4;
      ch.trigger = 0;
      const need = (Math.abs(ch.dc) + ch.peak) / (both ? 1.8 : 3.6);
      ch.select.selectedIndex = [...ch.select.options].findIndex(o => Number(o.value) >= need);
    });
    draw();
  };
  function numeric(id, current, set, validate, hint) {
    const input = $(id);
    input.title = hint;
    const restore = () => { input.value = +Number(current()).toPrecision(12); };
    input.onfocus = () => input.select();
    input.onkeydown = e => {
      if (e.key === "Escape") restore();
      if (e.key === "Escape" || e.key === "Enter") { e.preventDefault(); input.blur(); }
    };
    input.onchange = () => {
      const raw = input.value.trim().replace(",", "."), value = Number(raw);
      if (/^[+-]?(?:\d+\.?\d*|\.\d+)$/.test(raw) && validate(value)) {
        set(value);
        if ($("notice").textContent === hint) notify("Демо · Значение принято.");
      } else notify(hint, true);
      restore();
      draw();
    };
    return restore;
  }
  freqUnit.onchange = numeric("frequency", () => frequency / Number(freqUnit.value),
    v => { frequency = v * Number(freqUnit.value); fitTime(); },
    v => v * Number(freqUnit.value) >= 1 && v * Number(freqUnit.value) <= 30e6,
    "Укажите частоту от 1 Гц до 30 МГц.");
  for (const [i, ch] of channels.entries()) {
    numeric("amplitude" + (i + 1), () => ch.peak * 2, v => { ch.peak = v / 2; },
      v => v >= .001 && v <= 10, "Укажите размах демо-сигнала от 0,001 до 10 В.");
    numeric("bias" + (i + 1), () => ch.dc, v => { ch.dc = v; },
      v => Math.abs(v) <= 5, "Укажите смещение демо-сигнала от −5 до +5 В.");
  }
  numeric("angle", () => $("phaseShift").value, v => { $("phaseShift").value = v; },
    v => Number.isInteger(v) && Math.abs(v) <= 180, "Укажите целую фазу от −180 до +180°.");
  time.onchange = $("phaseShift").oninput = () => draw();
  canvas.onwheel = e => {
    e.preventDefault();
    const p = point(e);
    const control = e.ctrlKey ? (handleAt(p)?.channel ?? nearest(p))?.select : time;
    if (!control) return;
    control.selectedIndex = Math.max(0, Math.min(control.length - 1, control.selectedIndex + Math.sign(e.deltaY)));
    draw();
  };
  const point = e => {
    const box = canvas.getBoundingClientRect();
    return {
      x: (e.clientX - box.left) * canvas.width / box.width,
      y: (e.clientY - box.top) * canvas.height / box.height
    };
  };
  function nearest({x,y}) {
    if (y < top || y > bottom) return;
    let best, distance = Infinity;
    for (const [i, ch] of channels.entries()) {
      if (!ch.enabled) continue;
      const line = ch.center - (period < 5 ? 0 : valueAt(x, i) * ch.amplitude);
      const d = Math.abs(y - line);
      if (d < distance) { best = ch; distance = d; }
    }
    return best;
  }
  // Same one-division edge strips and press-time latch as the T10 grid.
  // The demo uses its own width; no synthetic motion goes to the USB peer.
  function zone(p, handle = handleAt(p)) {
    if (handle) return handle.axis;
    const { x, y } = p;
    if (y < top || y >= bottom || x < left || x >= right) return "";
    const fromRight = right-1-Math.floor(x), fromTop = Math.floor(y)-top;
    if (fromTop < dy && fromRight >= fromTop) return "x";
    if (!channels.some(ch => ch.enabled)) return "";
    return fromRight < dx ? "y" : "xy";
  }
  function cursor(axis) {
    canvas.style.cursor = axis === "x" ? "ew-resize" : axis === "y" || axis === "t" ? "ns-resize" : axis ? "move" : "default";
  }
  canvas.onpointerdown = e => {
    if (!active || !e.isPrimary || e.button !== 0 || drag) return;
    const p = point(e), handle = handleAt(p), axis = zone(p, handle);
    const channel = handle?.channel ?? nearest(p);
    if (!axis || (!channel && axis !== "x")) return;
    canvas.setPointerCapture(e.pointerId);
    drag = { id: e.pointerId, channel, axis, p, y: channel?.y, delay,
      secondsPerPixel: Number(time.value) / dx, moving: axis === "xy" };
    if (axis === "t") {
      drag.level = channel.trigger;
      drag.levelY = triggerY(channel);
      drag.voltsPerPixel = Number(channel.select.value) / dy;
    }
    cursor(axis);
  };
  function move(e) {
    const p = point(e);
    if (!drag) return cursor(zone(p));
    if (e.pointerId !== drag?.id) return;
    const u = p.x - drag.p.x, v = p.y - drag.p.y;
    if (!drag.moving && Math.max(Math.abs(u), Math.abs(v)) < 6) return;
    drag.moving = true;
    if (drag.axis === "t") {
      // The demo only models the marker. Store its voltage relative to
      // the source zero, so changing gain never changes the chosen level.
      const line = clampTrigger(drag.levelY + v);
      drag.channel.trigger = line === drag.levelY ? drag.level : (drag.channel.base - line) * drag.voltsPerPixel;
    } else {
      if (drag.axis !== "y") delay = drag.delay + u * drag.secondsPerPixel;
      if (drag.axis !== "x") drag.channel.y = Math.max(.1, Math.min(7.9, drag.y + v / dy));
    }
    draw();
  }
  canvas.onpointermove = move;
  canvas.onpointerup = e => {
    if (drag?.id !== e.pointerId) return;
    move(e);
    drag = null;
    cursor(zone(point(e)));
  };
  canvas.onlostpointercapture = canvas.onpointercancel = e => {
    if (drag?.id !== e.pointerId) return;
    drag = null;
    cursor("");
  };
  function update() {
    clearInterval(timer);
    draw();
    if (!active || paused || document.hidden || reduced.matches) return;
    tick = performance.now();
    timer = setInterval(() => {
      const now = performance.now();
      if (!channels.some(ch => ch.enabled) || period < 5 || drag) { tick = now; return; }
      offset = (offset + Math.min(100, now - tick) * .00032) % (2 * Math.PI);
      tick = now;
      paint();
    }, 50);
  }
  const reduced = matchMedia("(prefers-reduced-motion: reduce)");
  reduced.addEventListener("change", update);
  document.addEventListener("visibilitychange", update);
  reset();
  return (visible, hold) => {
    if (!visible) { drag = null; cursor(""); }
    active = visible; paused = hold; update();
  };
}
