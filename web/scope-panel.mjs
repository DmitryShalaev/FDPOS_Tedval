import { createScopeStream } from "./scope-stream.mjs";
import { scopeActions, isScopeScreen } from "./scope-actions.mjs";
import { createPreview } from "./scope-demo.mjs";

const $ = id => document.getElementById(id);
const stamp = () => new Date().toISOString().slice(0, 19).replace(/:/g, "-");
const modes = { lossless: "Bulk · RLE", bulk: "Bulk", ep0: "EP0" };

export function createScopePanel({ notify, save, reportError, onFailure }) {
  const screen = $("screen"), preview = $("preview"), transport = $("transport");
  const frame = $("lcdFrame"), half = $("halfSize");
  const reduced = half.getContext("2d", { alpha: false });
  // Below 50% the browser can skip a whole LCD scan line. First
  // average pairs of rows and columns, preserving the original canvas
  // as the source for gestures, snapshots and recording.
  function downsample() {
    if (!half.hidden) reduced.drawImage(screen.hidden ? preview : screen, 0, 0, half.width, half.height);
  }
  function checkSize() {
    half.hidden = !frame.clientWidth || frame.clientWidth * devicePixelRatio >= half.width;
    downsample();
    checkPan();
  }
  const demo = createPreview(preview, notify, downsample);
  const glass = $("glass"), zoom = $("lcdZoom"), move = $("moveView");
  let panMode = false, drag;
  let active, link, paused, locked, haveFrame, mainScreen, busy, single, pressing;
  let recording, status = "";
  const stream = createScopeStream(screen, {
    onStats({ fps, bytes, transport, pixels, grid }) {
      downsample();
      haveFrame = true;
      mainScreen = isScopeScreen(pixels, grid);
      const stats = [modes[transport], Math.ceil(bytes / 1024) + " КБ", paused ? "" : fps.toFixed(1) + " кадр/с"];
      const text = stats.filter(Boolean).join("   ·   ");
      if ($("streamStats").textContent !== text) $("streamStats").textContent = text;
      if (!$("waiting").hidden) refresh();
    },
    onStatus(message, waiting) {
      status = message;
      if (waiting && haveFrame) $("streamStats").textContent = "Последний кадр · 1022 × 600";
      if (active) refresh();
    },
    onError(error) {
      if (active) onFailure(error).catch(reportError);
    }
  });

  // Magnification changes only the LCD on this PC. Pointer coordinates
  // remain relative to the scaled canvas, including both scroll offsets.
  function pan(enable) {
    panMode = enable;
    drag = null;
    stream.setLocked(locked || panMode);
    screen.classList.toggle("panning", panMode);
    move.setAttribute("aria-pressed", panMode);
    refresh();
  }
  function checkPan() {
    move.disabled = !link || zoom.value === "fit" ||
      (glass.scrollWidth <= glass.clientWidth && glass.scrollHeight <= glass.clientHeight);
    if (panMode && move.disabled) pan(false);
  }
  new ResizeObserver(checkSize).observe(frame);
  new ResizeObserver(checkPan).observe(glass);
  window.addEventListener("resize", checkSize);
  zoom.onchange = () => {
    const cx = (glass.scrollLeft + glass.clientWidth / 2) / Math.max(1, glass.scrollWidth);
    const cy = (glass.scrollTop + glass.clientHeight / 2) / Math.max(1, glass.scrollHeight);
    frame.classList.toggle("native", zoom.value === "native");
    frame.style.setProperty("--zoom", Number(zoom.value) || 1);
    glass.scrollLeft = cx * glass.scrollWidth - glass.clientWidth / 2;
    glass.scrollTop = cy * glass.scrollHeight - glass.clientHeight / 2;
    checkPan();
  };
  move.onclick = () => pan(!panMode);
  screen.addEventListener("pointerdown", event => {
    if (!panMode || !event.isPrimary || event.button !== 0) return;
    event.preventDefault();
    screen.setPointerCapture(event.pointerId);
    drag = { id: event.pointerId, x: event.clientX + glass.scrollLeft, y: event.clientY + glass.scrollTop };
  });
  screen.addEventListener("pointermove", e => {
    if (!panMode || drag?.id !== e.pointerId) return;
    glass.scrollLeft = drag.x - e.clientX;
    glass.scrollTop = drag.y - e.clientY;
  });
  screen.addEventListener("lostpointercapture", () => { drag = null; });

  function canPress() {
    return !!(active && link && !paused && !locked && !panMode && !busy && !pressing &&
      mainScreen && screen.dataset.touch && !document.hidden);
  }
  async function press(action) {
    if (!canPress()) return;
    pressing = true;
    try {
      const accepted = await stream.tap(action.x, action.y);
      if (active && link && !accepted) notify("Касание не принято. Отпустите экран и повторите.");
    } finally {
      // A menu may have replaced the grid. Require another LCD update.
      mainScreen = pressing = false;
    }
  }
  let navigating = false;
  document.addEventListener("pointerdown", () => { navigating = false; }, true);
  document.addEventListener("keydown", event => {
    if (event.key === "Tab") navigating = true;
    if (!active || !link || event.altKey || event.metaKey || event.ctrlKey ||
        $("sheet").open || event.target.matches("input,select,textarea,[contenteditable]")) return;
    if (event.key === "Escape" && panMode) { pan(false); return; }
    const code = ({ NumpadAdd: "Equal", NumpadSubtract: "Minus" })[event.code] || event.code;
    const action = scopeActions.find(action => action.key === code);
    if (!action) return;
    // Keep Space on the focused button for Tab navigation. After a
    // mouse click it is RUN/STOP, never an accidental second Disconnect.
    if (navigating && event.code === "Space" && event.target.closest("button")) return;
    event.preventDefault();
    if (!canPress() || event.repeat) return;
    press(action).catch(reportError);
  });

  const recordingSupported = typeof MediaRecorder !== "undefined" && !!screen.captureStream &&
    MediaRecorder.isTypeSupported("video/webm");
  function refresh() {
    const real = !!link;
    $("demoPanel").hidden = preview.hidden = real;
    screen.hidden = !real;
    $("viewTools").hidden = !real;
    $("screenSource").textContent = real ? "Экран прибора" : "Демо";
    $("screenSource").className = real ? "ok" : "gain";
    $("waiting").hidden = !real || haveFrame;
    if (real && !haveFrame) $("waiting").textContent = paused && !single ?
      "Нажмите «Один кадр» или «Продолжить»" : "Ожидание экрана прибора…";
    $("streamState").textContent = real ? (panMode ? "Сдвиг на ПК" : paused && !single ? "Пауза на ПК" : status) :
      paused ? "Демо на паузе" : "Модель сигнала";
    $("pause").querySelector("span").textContent = paused ? "Продолжить" : "Пауза";
    $("pause").title = paused ? "Продолжить показ на ПК" : "Пауза только на ПК";
    $("pausePath").setAttribute("d", paused ? "M9 7v10l8-5z" : "M9 8v8m6-8v8");
    $("pause").disabled = !!busy;
    $("frame").hidden = !real || !paused;
    $("frame").textContent = single ? "Отмена" : "Один кадр";
    $("frame").disabled = !!busy && !single;
    $("lock").hidden = !link?.touch;
    $("lock").disabled = panMode;
    $("lock").setAttribute("aria-pressed", locked);
    $("lock").title = locked ? "Разрешить касания и горячие клавиши" : "Заблокировать касания и горячие клавиши";
    $("shot").disabled = real && !haveFrame;
    $("record").hidden = !recordingSupported;
    $("record").disabled = !recording && (paused || (real && !haveFrame));
    $("record").classList.toggle("recording", !!recording);
    $("record").title = recording ? "Остановить и сохранить WebM" : "Записать экран в WebM";
    if (!recording) $("record").querySelector("span").textContent = "Запись";
    transport.disabled = !!busy;
  }

  function record() {
    if (recording) return endRecording();
    const canvas = link ? screen : preview;
    // The device may leave a static LCD untouched while waiting for a trigger.
    // Repaint a recording surface at a fixed cadence, including the first
    // frame. Its time strip keeps a frozen trace visibly timed in playback.
    const video = document.createElement("canvas");
    video.width = canvas.width;
    video.height = canvas.height + 24;
    const ctx = video.getContext("2d", { alpha: false });
    const source = link ? "DPOS350P" : "DPOS350P · ДЕМО";
    let feed, recorder, timer;
    try {
      feed = video.captureStream(25);
      recorder = new MediaRecorder(feed, { mimeType: "video/webm", videoBitsPerSecond: 4e6 });
      const chunks = [], start = performance.now(), name = (link ? "screen_" : "demo_") + stamp() + ".webm";
      let size = 0;
      const paint = () => {
        ctx.drawImage(canvas, 0, 0);
        ctx.fillStyle = "#212121";
        ctx.fillRect(0, canvas.height, video.width, 24);
        ctx.font = "14px Consolas, monospace";
        ctx.fillStyle = "#eee";
        ctx.fillText(source + "     " + ((performance.now() - start) / 1000).toFixed(2) + " с", 9, canvas.height + 17);
      };
      recorder.ondataavailable = ({ data }) => {
        if (!data.size) return;
        chunks.push(data);
        size += data.size;
        if (size >= 128 * 1024 * 1024 && recording?.recorder === recorder) {
          endRecording();
          notify("Запись достигла 128 МБ. Видео сохранено.");
        }
      };
      recorder.onstop = () => {
        clearInterval(timer);
        feed.getTracks().forEach(t => t.stop());
        if (recording?.recorder === recorder) endRecording();
        if (size) save(new Blob(chunks, { type: "video/webm" }), name);
        else notify("Не удалось получить видео. Запустите трансляцию и повторите.", true);
      };
      recorder.onerror = e => reportError(e.error);
      // The first encoder initialization in Edge can take longer than a
      // short screen capture. Stopping before "start" yields a zero-byte file.
      let started = false, finish;
      recorder.onstart = () => {
        started = true;
        finish?.();
      };
      recorder.start(1000);
      paint();
      timer = setInterval(paint, 40);
      const tick = () => {
        const sec = Math.floor((performance.now() - start) / 1000);
        $("record").querySelector("span").textContent = "Стоп " + Math.floor(sec / 60) + ":" + String(sec % 60).padStart(2, "0");
      };
      recording = { recorder, timer: setInterval(tick, 1000), stop() {
        clearInterval(timer);
        if (recorder.state === "inactive") return;
        paint();
        const stop = () => { if (recorder.state !== "inactive") recorder.stop(); };
        // Keep submitting the last frame until the encoder has started.
        // Never sample the live screen after switching to a different mode.
        const track = feed.getVideoTracks()[0];
        const resend = setInterval(() => {
          ctx.drawImage(video, 0, 0);
          track.requestFrame?.();
        }, 50);
        const deadline = setTimeout(() => { clearInterval(resend); stop(); }, 5000);
        finish = () => {
          clearTimeout(deadline);
          setTimeout(() => { clearInterval(resend); stop(); }, 160);
        };
        if (started) finish();
      } };
      tick();
      refresh();
    } catch (error) {
      clearInterval(timer);
      feed?.getTracks().forEach(t => t.stop());
      reportError(error);
    }
  }
  function endRecording() {
    if (!recording) return;
    clearInterval(recording.timer);
    recording.stop();
    recording = null;
    refresh();
  }
  $("record").onclick = record;
  $("shot").onclick = () => {
    const name = (link ? "screen_" : "demo_") + stamp() + ".png";
    (link ? screen : preview).toBlob(blob => {
      if (blob) save(blob, name);
      else notify("Не удалось сохранить снимок.", true);
    });
  };
  $("full").onclick = () => (document.fullscreenElement ? document.exitFullscreen() :
    $("monitor").requestFullscreen()).catch(reportError);
  document.addEventListener("fullscreenchange", () => {
    const full = !!document.fullscreenElement;
    $("full").title = full ? "Выйти из полноэкранного режима (Esc)" : "На весь экран";
    $("full").setAttribute("aria-label", $("full").title);
    $("full").querySelector("path").setAttribute("d", full ?
      "M10 4v6H4m10-6v6h6M4 14h6v6m4 0v-6h6" : "M4 10V4h6m4 0h6v6m0 4v6h-6m-4 0H4v-6");
  });
  $("lock").onclick = () => {
    locked = !locked;
    stream.setLocked(locked || panMode);
    refresh();
  };
  // Only one frame reader may own the snapshot token. A pending single
  // frame must also be cancellable while waiting for a Normal trigger.
  function change(operation) {
    if (busy || !active) return;
    busy = Promise.resolve().then(operation).catch(error => {
      if (active) return onFailure(error);
      throw error;
    }).finally(() => {
      busy = null;
      single = false;
      refresh();
    });
    busy.catch(reportError);
    refresh();
  }
  $("frame").onclick = () => {
    if (single) return stream.stop().catch(reportError);
    single = true;
    change(() => stream.snapshot(link, transport.value));
  };
  $("pause").onclick = () => change(async () => {
    paused = !paused;
    if (paused) endRecording();
    if (!link) demo(true, paused);
    else if (paused) {
      await stream.stop();
      $("streamStats").textContent = "1022 × 600";
    } else await stream.start(link, transport.value);
  });
  transport.onchange = () => link && change(async () => {
    await stream.stop();
    if (active && !paused) await stream.start(link, transport.value);
  });

  async function enter(display) {
    endRecording();
    link = display;
    active = true;
    paused = haveFrame = mainScreen = false;
    status = "";
    locked = !!locked;
    panMode = false;
    drag = null;
    screen.classList.remove("panning");
    frame.classList.remove("native");
    frame.style.removeProperty("--zoom");
    zoom.value = "fit";
    move.disabled = true;
    move.setAttribute("aria-pressed", "false");
    stream.setLocked(locked);
    $(display ? "viewTools" : "connectionMode").append(transport);
    transport.querySelector('[value="bulk"]').disabled = !!display && !display.bulkEndpoint;
    if (display && !display.bulkEndpoint && transport.value === "bulk") transport.value = "auto";
    $("streamStats").classList.remove("gain");
    $("streamStats").textContent = display ? "1022 × 600" : "";
    if (!display && document.fullscreenElement) await document.exitFullscreen().catch(() => {});
    demo(!display, false);
    refresh();
    if (display) {
      screen.getContext("2d").clearRect(0, 0, screen.width, screen.height);
      downsample();
      await stream.start(display, transport.value);
    }
  }
  async function leave() {
    active = false;
    endRecording();
    demo(false, false);
    // Cancel a waiting snapshot first. Drain a simultaneous pause/transport
    // change before checking one last time for a newly started stream.
    try {
      await stream.stop();
      await busy;
    } finally {
      await stream.stop();
      link = null;
    }
  }
  return { enter, leave };
}
