import { chooseScope, openScope, control, waitForPoll } from "./usb-display.mjs";
import { driveSettings, generatorLimits } from "./bode-generator.mjs";
import { GAIN_ONLY } from "./bode-point.mjs";

// T7 extends the existing FDSS interface. Only bounded, read-direction vendor
// requests are used. Only START commits a staged generator setting.
const OPEN = 0x50, MV = 0x51, WAIT = 0x52, HIGH = 0x53, START = 0x54;
const STATUS = 0x55, NEXT = 0x56, STOP = 0x57, CH1 = 0x58, CH2 = 0x59;
const INFO = 0x5a, ROWS = 0x5b, BLOCK = 4096;
const CAPS = 0x5c, OFFSET = 0x5d;
const reasons = [
  "", "Прибор отклонил параметры.",
  "Вернитесь на основной экран осциллографа. Отключите вольтметр и автоматический диапазон.",
  "Нет свежей записи АЦП.", "Проверьте диапазоны входов и развёртку.",
  "Превышен предел генератора.", "Истекло время ожидания ПК.",
  "Прервано соединение USB.", "Остановлено на приборе."
];

function check(ok, message = "Ошибка формата данных Боде.") {
  if (!ok) throw new Error(message);
}

async function command(link, request, value = 0) {
  const view = await control(link, request, value, 64);
  const state = view.getUint8(4), error = view.getUint8(5), token = view.getUint8(6);
  check(view.getUint32(0, true) === 0x37425044 && state <= 5 && error < reasons.length);
  if (state === 5 && request !== OPEN && request !== STOP) throw new Error(reasons[error] || "Сбой прибора.");
  return { view, state, token, error };
}

async function capabilities(link) {
  let data;
  try { data = await control(link, CAPS, 0, 8); }
  catch (error) {
    // T7 stalls unknown SETUP requests. Never try a nonzero offset on T7.
    if (error.usbStatus === "stall") return { version: "T7", limits: { maxOffsetMv: 0, maxVppMv: 5000 } };
    throw error;
  }
  const maxOffsetMv = data.getUint16(4, true), maxVppMv = data.getUint16(6, true);
  check(data.getUint32(0, false) === 0x44504338 && maxOffsetMv <= generatorLimits.maxOffsetMv &&
    maxVppMv >= 10 && maxVppMv <= generatorLimits.maxVppMv, "Неверные пределы генератора.");
  return { version: "T8", limits: { maxOffsetMv, maxVppMv } };
}

async function stop(link) {
  if (!link.device.opened || link.timedOut || link.cancelled) {
    throw new Error("Связь потеряна. Проверьте выход GEN на приборе.");
  }
  let status = await command(link, STOP);
  const start = performance.now();
  while (status.state !== 0) {
    check(performance.now() - start < 3000, "Прибор не подтвердил остановку. Проверьте GEN.");
    await waitForPoll(30);
    status = await command(link, status.state === 5 ? STOP : OPEN);
  }
}

// The published frame (64 bytes) or table (24 bytes) must remain unchanged
// throughout the read. An 8-bit token on its own does not identify a record.
function sameHeader(a, b) {
  for (let i = 0; i < a.byteLength; i += 4) {
    if (a.getUint32(i) !== b.getUint32(i)) return false;
  }
  return true;
}

async function blocks(link, request, token, first, bytes, signal) {
  let out;
  for (let offset = 0; offset < bytes; offset += BLOCK) {
    signal?.throwIfAborted();
    const length = Math.min(BLOCK, bytes - offset);
    const v = await control(link, request, token << 8 | (first + offset / BLOCK), length);
    // Compact sweeps usually fit one WebUSB transfer per channel. Retain
    // that transfer directly only if it owns the whole backing buffer.
    if (length === bytes && v.buffer.byteLength === bytes) return v.buffer;
    out ??= new Uint8Array(bytes);
    out.set(new Uint8Array(v.buffer, v.byteOffset, v.byteLength), offset);
  }
  return out.buffer;
}

async function readPair(link, { view, token }, hz, last, signal, rawSamples) {
  const u32 = offset => view.getUint32(offset, true);
  const sequence = u32(16), start = u32(20), count = u32(24), stride = u32(28);
  // Raw DPB7 copies consecutive Q6 samples. In this mode +28 describes
  // the LCD grid, not a decimation factor. Only a compact reply averaged
  // that many adjacent samples before transfer.
  const step = rawSamples ? 1 : stride;
  const rawRate = view.getBigUint64(32, true);
  const rate = Number(rawRate) / (1000 * step);
  const q = u32(60), ydiv = u32(56);
  const advance = (sequence - last) >>> 0;
  check(last === undefined || (advance > 0 && advance < 0x80000000), "Повтор старой записи АЦП.");
  check(count >= 16 && start + count * step <= 201000 && stride >= 1 && stride <= 50 &&
    rate >= 4 * hz && rawRate <= 19_000_000_000_000n && q === 64 && ydiv && ydiv <= 65535 &&
    u32(40) && u32(40) <= 2e9 && u32(44) && u32(44) <= 2e9);
  // Only the sine fit uses a centered, block-aligned window of at least
  // 32 nominal periods. Raw PWM analysis must see outliers at either end.
  const bytes = rawSamples ? count * 2 :
    Math.min(count * 2, Math.max(2, Math.ceil(64 * rate / hz / BLOCK)) * BLOCK);
  const first = Math.floor((count * 2 - bytes) / (2 * BLOCK));
  const ch1 = new Uint16Array(await blocks(link, CH1, token, first, bytes, signal));
  const ch2 = new Uint16Array(await blocks(link, CH2, token, first, bytes, signal));
  // Keep the nominal correction for diagnostics and older clients. The
  // sine fit can use the actual measured frequency when given boxcar.
  const x = Math.PI * hz / rate;
  const correction = step === 1 ? 1 : step * Math.sin(x / step) / Math.sin(x);
  const factor = 1e-6 / (ydiv * q);
  return { ch1, ch2, rate, sequence, correction, boxcar: step, zero1: view.getInt32(48, true) * q,
    zero2: view.getInt32(52, true) * q, scale1: u32(40) * factor, scale2: u32(44) * factor };
}

// A read-only session can fetch the last completed table without probing or
// stopping an in-progress acquisition. Check its publication twice below.
export async function nativeTable(link, signal) {
  signal.throwIfAborted();
  const info = await control(link, INFO, 0, 24);
  const [magic, id, n, from, to, mv] = Array.from({ length: 6 }, (_, i) => info.getUint32(4 * i, true));
  check(magic === 0x37544244);
  check(id, "Сначала выполните полный проход Боде на приборе.");
  check(id <= 255 && n >= 2 && n <= 501 && from >= 10 && to >= from && to <= 50e6);
  const rows = new DataView(await blocks(link, ROWS, id, 0, n * 12, signal));
  signal.throwIfAborted();
  const current = await control(link, INFO, 0, 24);
  signal.throwIfAborted();
  check(sameHeader(info, current), "Прибор обновил таблицу. Повторите чтение.");
  const points = [];
  for (let i = 0; i < n; ++i) {
    // Store the actual integer setpoint. Very narrow native sweeps can
    // request the same generator frequency more than once.
    const hz = Math.round(from * (to / from) ** (i / (n - 1)));
    const gain = rows.getFloat64(12 * i, true), phase = rows.getInt32(12 * i + 8, true);
    // -32768 was also used for a disconnected input with 0 dB filler.
    // Only the explicit T10 sentinel authorizes a gain-only reading.
    const partial = phase === -32767;
    const bad = !Number.isFinite(gain) || Math.abs(gain) > 300 || (!partial && Math.abs(phase) > 800);
    const point = { hz, code: bad ? 1 : partial ? GAIN_ONLY : 0,
      gain: bad ? null : gain, phase: bad || partial ? null : phase };
    const prior = points.at(-1);
    if (prior?.hz !== hz) points.push(point);
    else if (!bad && (!partial || prior.code !== 0)) points[points.length - 1] = point;
  }
  return { points, from, to, mv, rows: n };
}

export async function connectBode(usb, { allowDisplayOnly = false } = {}) {
  if (!usb) throw new Error("Для WebUSB откройте файл в Edge или Chrome.");
  const device = await chooseScope(usb);
  let link, limits, version;
  let token = 0, last, previous, active = false;
  let pending, stopping, closing;
  try {
    link = await openScope(device);
    // Older FDSS firmware stalls the T7 probe. A malformed reply or failed
    // STOP must still close the session before any screen input is allowed.
    const probe = await command(link, OPEN).catch(error => {
      if (allowDisplayOnly && error.usbStatus === "stall") return null;
      throw error;
    });
    if (probe?.state) await stop(link);
    if (!probe) return { device, display: link, close };
    ({ version, limits } = await capabilities(link));
  } catch (e) {
    if (device.opened) await device.close().catch(() => {});
    if (link) throw new Error("Нет подтверждения Боде. Проверьте GEN на приборе и переподключитесь.");
    if (e.name === "NetworkError" || e.name === "InvalidStateError") {
      throw new Error("USB недоступен. Закройте другие программы управления прибором и подключитесь снова.");
    }
    throw new Error("Не удалось открыть интерфейс DPOS350P. Выберите Screen Mirroring and Control.");
  }
  // EP0 requests from separate reads must never share staging registers
  // or a capture token. STOP cancels polling and drains the current
  // transfer before asking the instrument to restore its state.
  async function exclusive(signal, read) {
    check(!pending && !stopping && !closing, "Интерфейс Боде занят.");
    check(device.opened && !link.timedOut && !link.cancelled, "Переподключите прибор.");
    signal?.throwIfAborted();
    const controller = new AbortController();
    const cancel = () => controller.abort(signal?.reason);
    signal?.addEventListener("abort", cancel, { once: true });
    const job = Promise.resolve().then(() => read(controller.signal));
    pending = { job, cancel };
    try { return await job; }
    finally {
      pending = undefined;
      signal?.removeEventListener("abort", cancel);
    }
  }
  async function cancelPending() {
    if (!pending) return;
    const { cancel, job } = pending;
    cancel();
    await job.catch(() => {});
  }
  async function finish() {
    try {
      await cancelPending();
      await stop(link);
    } catch (e) {
      link.cancelled = true;
      await device.close().catch(() => {});
      throw e;
    } finally {
      active = false;
      token = 0;
      previous = stopping = undefined;
    }
  }
  function endSession() {
    return stopping ??= finish();
  }
  async function shutdown() {
    try {
      if (active || stopping) await endSession();
      else await cancelPending();
    } finally {
      link.cancelled = true;
      if (device.opened) await device.close();
    }
  }
  function close() {
    return closing ??= shutdown();
  }
  async function acquire(hz, config, repeat, signal) {
    signal.throwIfAborted();
    check(config.source == null || config.source === "usb" || config.source === "external",
      "Эти данные не предназначены для запуска генератора.");
    const { wait } = config;
    const rawSamples = config.rawSamples === true;
    check(!rawSamples || config.source === "external", "Импульсный захват доступен только на внешнем входе.");
    check(Number.isInteger(hz) && hz >= 10 && hz <= 30e6 &&
      Number.isInteger(wait) && wait >= 0 && wait <= 60000, "Проверьте частоту и паузу Боде.");
    const { mv, offsetMv } = driveSettings(config, limits);
    if (repeat) check(previous && previous.hz === hz && previous.mv === mv &&
      previous.offsetMv === offsetMv && previous.rawSamples === rawSamples && previous.wait === wait, "Изменились параметры повтора.");
    previous = undefined;
    active = true;
    if (!repeat) {
      const setup = [[MV, mv]];
      if (offsetMv) setup.push([OFFSET, offsetMv & 65535]);
      setup.push([WAIT, wait], [HIGH, (rawSamples ? 0 : 0x8000) | hz >>> 16]);
      for (const [req, arg] of setup) {
        const result = await command(link, req, arg).catch(error => {
          if (error.usbStatus === "stall" && (req === MV || req === OFFSET)) {
            throw new Error("Прибор отклонил параметры GEN. Уменьшите размах или смещение.");
          }
          throw error;
        });
        if (req === OFFSET) check(result.view.getInt16(16, true) === offsetMv, "GEN не подтвердил смещение.");
        signal.throwIfAborted();
      }
    }
    let reply = await command(link, repeat ? NEXT : START, repeat ? token : hz & 65535);
    signal.throwIfAborted();
    check(reply.token && reply.token !== token);
    token = reply.token;
    const started = performance.now(), settle = repeat ? 0 : wait;
    for (;;) {
      check(!reply.error && reply.token === token && reply.view.getUint8(7) === Number(!mv) &&
        reply.view.getUint32(8, true) === hz && reply.view.getUint16(12, true) === mv &&
        reply.view.getUint16(14, true) === wait);
      if (reply.state === 3) break;
      check([1, 2].includes(reply.state), "Съём остановлен.");
      const elapsed = performance.now() - started;
      check(elapsed < settle + 21000, "Истекло время ожидания АЦП.");
      await waitForPoll(Math.max(12, Math.min(350, settle - elapsed)), signal);
      signal.throwIfAborted();
      reply = await command(link, STATUS, token);
      signal.throwIfAborted();
    }
    const pair = await readPair(link, reply, hz, last, signal, rawSamples);
    signal.throwIfAborted();
    const current = await command(link, STATUS, token);
    signal.throwIfAborted();
    check(sameHeader(reply.view, current.view), "Съём прерван при чтении каналов.");
    last = pair.sequence;
    previous = { hz, mv, offsetMv, wait, rawSamples };
    return pair;
  }
  return {
    device, display: link, close, limits, version,
    capture(hz, config, repeat, signal) {
      const settings = { ...config };
      return exclusive(signal, current => acquire(hz, settings, repeat, current));
    },
    table(signal) {
      return exclusive(signal, async signal => {
        check(!active, "Сначала завершите съём Боде.");
        try {
          return await nativeTable(link, signal);
        } finally {
          if (link.timedOut) await device.close().catch(() => {});
        }
      });
    },
    stop: endSession
  };
}
