import { chooseScope, openScope, control, waitForPoll } from "./usb-display.mjs";
import { driveSettings, generatorLimits } from "./bode-generator.mjs";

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

async function blocks(link, request, token, first, bytes, signal) {
  const out = new Uint8Array(bytes);
  for (let offset = 0; offset < bytes; offset += BLOCK) {
    signal?.throwIfAborted();
    const length = Math.min(BLOCK, bytes - offset);
    const v = await control(link, request, token << 8 | (first + offset / BLOCK), length);
    out.set(new Uint8Array(v.buffer, v.byteOffset, v.byteLength), offset);
  }
  return out.buffer;
}

async function readPair(link, { view, token }, hz, last, signal) {
  const u32 = offset => view.getUint32(offset, true);
  const sequence = u32(16), start = u32(20), count = u32(24), step = u32(28);
  const rate = Number(view.getBigUint64(32, true)) / (1000 * step);
  const q = u32(60), ydiv = u32(56);
  check(sequence !== last, "Повтор старой записи АЦП.");
  check(count >= 16 && start + count * step <= 201000 && step >= 1 && step <= 50 &&
    rate >= 4 * hz && rate <= 19e9 && q === 64 && ydiv && u32(40) && u32(44));
  // Read a contiguous, block-aligned window, centered within the frozen
  // record. Transfer all available samples when fewer than 32 cycles fit.
  const bytes = Math.min(count * 2, Math.max(2, Math.ceil(64 * rate / hz / BLOCK)) * BLOCK);
  const first = Math.floor((count * 2 - bytes) / (2 * BLOCK));
  const ch1 = new Uint16Array(await blocks(link, CH1, token, first, bytes, signal));
  const ch2 = new Uint16Array(await blocks(link, CH2, token, first, bytes, signal));
  // Undo the common averaging window's amplitude response at the set
  // frequency. Timing and phase differences are identical on both inputs.
  const x = Math.PI * hz / rate;
  const correction = step === 1 ? 1 : step * Math.sin(x / step) / Math.sin(x);
  const factor = 1e-6 / (ydiv * q);
  return { ch1, ch2, rate, sequence, correction, zero1: view.getInt32(48, true) * q,
    zero2: view.getInt32(52, true) * q, scale1: u32(40) * factor, scale2: u32(44) * factor };
}

async function nativeTable(link, signal) {
  const info = await control(link, INFO, 0, 24);
  const [magic, id, n, from, to, mv] = Array.from({ length: 6 }, (_, i) => info.getUint32(4 * i, true));
  check(magic === 0x37544244);
  check(id, "Сначала выполните полный проход Боде на приборе.");
  check(id <= 255 && n >= 2 && n <= 501 && from >= 10 && to >= from && to <= 50e6);
  const rows = new DataView(await blocks(link, ROWS, id, 0, n * 12, signal));
  const current = await control(link, INFO, 0, 24);
  check(current.getUint32(4, true) === id, "Прибор обновил таблицу. Повторите чтение.");
  const points = [];
  for (let i = 0; i < n; ++i) {
    // Store the actual integer setpoint. Very narrow native sweeps can
    // request the same generator frequency more than once.
    const hz = Math.round(from * (to / from) ** (i / (n - 1)));
    const gain = rows.getFloat64(12 * i, true), phase = rows.getInt32(12 * i + 8, true);
    const bad = !Number.isFinite(gain) || gain === -32768 || phase === -32768;
    const point = { hz, code: bad ? 1 : 0, gain: bad ? null : gain, phase: bad ? null : phase };
    if (points.at(-1)?.hz !== hz) points.push(point);
    else if (!bad) points[points.length - 1] = point;
  }
  return { points, from, to, mv, rows: n };
}

export async function connectBode(usb, { allowDisplayOnly = false } = {}) {
  if (!usb) throw new Error("Для WebUSB откройте файл в Edge или Chrome.");
  const device = await chooseScope(usb);
  let link, limits, version;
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
  let token = 0, last;
  async function close() {
    link.cancelled = true;
    if (device.opened) await device.close();
  }
  return {
    device, display: link, close, limits, version,
    async capture(hz, config, repeat, signal) {
      signal.throwIfAborted();
      const { mv, offsetMv } = driveSettings(config, limits);
      if (!repeat) {
        const setup = [[MV, mv]];
        if (offsetMv) setup.push([OFFSET, offsetMv & 65535]);
        setup.push([WAIT, config.wait], [HIGH, 0x8000 | hz >>> 16]);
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
      token = reply.token;
      check(token && reply.view.getUint32(8, true) === hz &&
        reply.view.getUint16(12, true) === mv && reply.view.getUint16(14, true) === config.wait);
      const started = performance.now(), wait = repeat ? 0 : config.wait;
      while (reply.state !== 3) {
        check(reply.token === token && [1, 2].includes(reply.state), "Съём остановлен.");
        const elapsed = performance.now() - started;
        check(elapsed < wait + 21000, "Истекло время ожидания АЦП.");
        await waitForPoll(Math.max(12, Math.min(350, wait - elapsed)), signal);
        signal.throwIfAborted();
        reply = await command(link, STATUS, token);
      }
      check(reply.token === token);
      const pair = await readPair(link, reply, hz, last, signal);
      signal.throwIfAborted();
      const current = await command(link, STATUS, token);
      check(current.token === token && current.state === 3, "Съём прерван при чтении каналов.");
      last = pair.sequence;
      return pair;
    },
    async table(signal) {
      try {
        return await nativeTable(link, signal);
      } finally {
        if (link.timedOut) await device.close().catch(() => {});
      }
    },
    async stop() {
      token = 0;
      try { await stop(link); }
      catch (e) {
        link.cancelled = true;
        await device.close().catch(() => {});
        throw e;
      }
    }
  };
}
