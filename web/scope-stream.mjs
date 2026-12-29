import { WIDTH, HEIGHT, FRAME_BYTES, toImageData } from "./lcd.mjs";
import { readFrameData, sendTouch, waitForPoll } from "./usb-display.mjs";
import { ScopeTouch } from "./touch.mjs";

// Pointer and shortcut gestures share the same DOWN retry, cancellation and
// physical-touch priority rules. Never inject a shortcut into a drag.
class PanelTouch extends ScopeTouch {
  down(event) {
    if (!this.press && !this.deviceGesture?.cancelled) super.down(event);
  }

  cancel() {
    this.press?.abort();
    // blur, visibilitychange and stop can all precede one CANCEL reply.
    if (!this.deviceGesture?.cancelled) super.cancel();
  }

  async tap(x, y, hold) {
    if (!this.live || this.pointer || this.pending || this.press ||
        !Number.isInteger(x) || !Number.isInteger(y) || x < 0 || y < 0 ||
        x >= WIDTH || y >= HEIGHT || !Number.isFinite(hold) || hold < 0) return false;
    this.press = new AbortController();
    const { signal } = this.press;
    const gesture = { point: { x, y } };
    try {
      this.enqueue(gesture, 0, gesture.point);
      await this.pending;
      const end = performance.now() + hold;
      while (!signal.aborted && this.deviceGesture === gesture) {
        const remaining = end - performance.now();
        if (remaining > 0) await waitForPoll(Math.min(remaining, 240), signal);
        if (signal.aborted) break;
        const release = performance.now() >= end;
        this.enqueue(gesture, release ? 2 : 1, gesture.point);
        await this.pending;
        if (release) return !signal.aborted && !gesture.rejected;
      }
      return false;
    } catch (error) {
      if (error === signal.reason) return false;
      throw error;
    } finally {
      this.press = null;
    }
  }
}

function chooseTransport(link, mode) {
  if (!link?.device?.opened || link.timedOut || link.cancelled) {
    throw new Error("Подключите осциллограф по USB заново.");
  }
  if (mode === "auto") return link.bulkEndpoint ? (link.lossless ? "lossless" : "bulk") : "ep0";
  if (mode === "ep0" || (link.bulkEndpoint && (mode === "bulk" || (mode === "lossless" && link.lossless)))) return mode;
  throw new Error("Прибор не поддерживает выбранный режим передачи экрана.");
}

// The connection belongs to the caller. Await stop() before handing it to
// Bode so that END and any outstanding touch CANCEL have both completed.
export function createScopeStream(canvas, { onStats, onError, onStatus }) {
  canvas.width = WIDTH;
  canvas.height = HEIGHT;
  const context = canvas.getContext("2d", { alpha: false });
  const image = context.createImageData(WIDTH, HEIGHT);
  const decodeBuffer = new Uint8Array(FRAME_BYTES);
  let active, locked = false;

  function updateInput(run) {
    const enabled = !!run.touch && !locked;
    run.touch?.setLive(enabled);
    onStatus?.(enabled ? "Управление с ПК" : "Только просмотр");
  }

  async function frames(run, signal) {
    const { link, transport, single } = run;
    let since = performance.now(), count = 0, fps = 0, first = true;
    let waiting = false;
    onStatus?.(single ? "Снимок экрана…" : "Получение экрана…");
    do {
      const started = performance.now();
      const frame = await readFrameData(link, transport, {
        signal, decodeBuffer, fast: !single, nextUpdate: !first,
        onWaiting() {
          if (signal.aborted) return;
          waiting = true;
          onStatus?.("Ожидание обновления экрана…", true);
        }
      });
      signal.throwIfAborted();
      context.putImageData(toImageData(frame.pixels, image), 0, 0);
      const now = performance.now();
      ++count;
      if (first || now - since >= 500) {
        fps = single ? 0 : count * 1000 / Math.max(1, now - since);
        since = now;
        count = 0;
      }
      if (first || waiting) {
        if (single) onStatus?.("Снимок получен");
        else {
          run.live = true;
          updateInput(run);
        }
        first = waiting = false;
      }
      // pixels may share decodeBuffer. Consumers inspect it synchronously.
      onStats?.({ fps, bytes: frame.wireBytes, transport, pixels: frame.pixels, grid: frame.grid });
      if (single) return true;
      const delay = 1000 / 60 - (performance.now() - started);
      if (delay > 0) await waitForPoll(delay, signal);
    } while (!signal.aborted);
  }

  async function pump(run) {
    const { controller, link, single } = run;
    if (controller.signal.aborted) return false;
    if (!single && link.touch) {
      run.touch = new PanelTouch(canvas, (phase, point) => sendTouch(link, phase, point), error => {
        run.error = error;
        controller.abort();
      });
    }
    let capture, resume;
    function pause() {
      run.live = false;
      run.touch?.setLive(false);
      capture?.abort();
    }
    function visibility() {
      if (document.hidden) pause();
      else resume?.();
    }
    controller.signal.addEventListener("abort", () => { pause(); resume?.(); }, { once: true });
    document.addEventListener("visibilitychange", visibility);
    try {
      while (!controller.signal.aborted) {
        if (document.hidden) {
          onStatus?.("Трансляция приостановлена");
          if (single || controller.signal.aborted) break;
          await new Promise(resolve => { resume = resolve; });
          resume = null;
          continue;
        }
        capture = new AbortController();
        try {
          if (await frames(run, capture.signal)) return true;
        } catch (error) {
          if (error !== capture.signal.reason) throw error;
          if (single) break;
        }
      }
    } finally {
      document.removeEventListener("visibilitychange", visibility);
      run.live = false;
      await run.touch?.close();
    }
    if (run.error) throw run.error;
    return false;
  }

  function open(link, mode, single) {
    if (active) throw new Error("Дождитесь остановки трансляции.");
    const run = { link, transport: chooseTransport(link, mode), single, controller: new AbortController() };
    active = run;
    run.done = Promise.resolve().then(() => pump(run)).finally(() => { active = null; });
    return run.done;
  }

  return {
    async start(link, transport = "auto") {
      open(link, transport, false).catch(onError);
    },
    async stop() {
      const run = active;
      run?.controller.abort();
      await run?.done;
    },
    setLocked(value) {
      if (locked === !!value) return;
      locked = !!value;
      if (active?.live) updateInput(active);
    },
    async tap(x, y, hold = 0) {
      return active?.touch?.tap(x, y, hold) ?? false;
    },
    async snapshot(link, transport = "auto") {
      return open(link, transport, true);
    }
  };
}
