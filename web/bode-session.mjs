import { frequencyGrid, refinement, analyzeCapture, averagePoint, averagingTargets } from "./bode-analysis.mjs";
import { waitForPoll } from "./usb-display.mjs";
import { driveSettings } from "./bode-generator.mjs";

// A demo produces paired sample records, including quantization and a small
// phase shift between repeats. It uses the same estimator as a USB capture.
export function simulation(model) {
  let sequence = 0;
  return {
    async capture(hz, config, repeat, signal) {
      await waitForPoll(repeat ? 0 : 10, signal);
      const n = 1024, ch1 = new Uint16Array(n), ch2 = new Uint16Array(n);
      const x = hz / 1000, vpp = config.vpp ?? 1;
      const dc1 = driveSettings(config).offsetMv / 1000;
      const dc2 = model === "loop" ? Math.sqrt(8) * dc1 : model === "low" || model === "flat" ? dc1 : 0;
      let ratio = 1, angle = 0;
      if (model === "low") {
        ratio = 1 / Math.hypot(1, x);
        angle = -Math.atan(x);
      } else if (model === "high") {
        ratio = x / Math.hypot(1, x);
        angle = Math.atan2(1, x);
      } else if (model === "band") {
        const d = 2 * (x - 1 / x);
        ratio = 1 / Math.hypot(1, d);
        angle = -Math.atan(d);
      } else if (model === "loop") {
        // L(s) = sqrt(8) / (1 + s/w0)^3, w0 = 2π · 1 kHz.
        ratio = Math.sqrt(8) / Math.hypot(1, x) ** 3;
        angle = -3 * Math.atan(x);
      }
      const offset = ++sequence * 0.53;
      for (let i = 0; i < n; i++) {
        const t = 2 * Math.PI * i / 64 + offset;
        ch1[i] = Math.round(16064 + 8000 * Math.sin(t));
        ch2[i] = Math.round(16064 + 8000 * Math.sin(t + angle));
      }
      return { sequence, ch1, ch2, rate: 64 * hz,
        scale1: vpp / 16000, scale2: vpp * ratio / 16000,
        zero1: 16064 - dc1 * 16000 / vpp, zero2: 16064 - dc2 * 16000 / (vpp * ratio) };
    },
    async stop() {}
  };
}

// A second job must not issue STOP on behalf of the first if its capture
// is rejected as busy. Keep ownership through STOP even after an abort.
const sweeping = new WeakSet();
export async function runSweep(source, settings, { signal = new AbortController().signal, onProgress, onPoint } = {}) {
  if (sweeping.has(source)) throw new Error("Съём Боде уже запущен.");
  // Keep the source, settling time and stimulus fixed even when a progress
  // listener edits the form (or the original settings object) mid-sweep.
  const config = { ...settings };
  if (config.source === "external") config.external = true;
  const { averages } = config;
  const targets = averagingTargets(averages);
  const grid = frequencyGrid(config.external ? { from: config.from } : config);
  const points = [];
  let total = grid.length;
  async function measure(hz) {
    const readings = [];
    let point, capture;
    do {
      signal.throwIfAborted();
      onProgress?.({ hz, index: points.length + 1, total, repeat: readings.length + 1 });
      signal.throwIfAborted();
      capture = await source.capture(hz, config, readings.length > 0, signal);
      signal.throwIfAborted();
      const reading = analyzeCapture(capture, hz);
      const n = readings.push(reading);
      // Recompute complex means and sample SD only at decision points.
      // A rejected capture always ends this frequency immediately.
      if (reading.code || targets.includes(n)) {
        point = averagePoint(readings, averages);
      }
    } while (!point?.done);
    let at = points.length;
    while (at && points[at - 1].hz > hz) --at;
    points.splice(at, 0, point);
    // The waveform belongs to the final acquisition, whereas the sweep
    // point may describe an average over several acquisitions.
    onPoint?.({ points, at, capture: { ...capture, hz, reading: readings.at(-1), repeats: readings.length }, total });
    signal.throwIfAborted();
  }
  signal.throwIfAborted();
  sweeping.add(source);
  try {
    for (const hz of grid) await measure(hz);
    if (config.refine && grid.length > 1) {
      const extra = refinement(points, 501, config.spacing);
      total += extra.length;
      for (const hz of extra) await measure(hz);
    }
    return points;
  } finally {
    try { await source.stop(); }
    finally { sweeping.delete(source); }
  }
}
