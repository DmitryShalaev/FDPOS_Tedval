import { control, waitForPoll } from "./usb-display.mjs";

// DMT9 is published in the foreground on the instrument. A poll can return
// the same completed group many times, even as the acquisition counter moves.
const READ = 0x5e, COMMAND = 0x5f, BYTES = 160, MAGIC = 0x39544d44;
const commands = new WeakSet();
// T9a reserves byte 26. Accept the older T9 status and its last ACK on read only.
const validAck = op => op >= 1 && op <= 5;

function check(ok) {
  if (!ok) throw new Error("Неверный формат данных вольтметра DMT9.");
}

export function parseMeter(view) {
  check(view instanceof DataView && view.byteLength === BYTES);
  const u32 = at => view.getUint32(at, true);
  const mode = view.getUint8(20), flags = view.getUint8(21);
  const screen = view.getUint8(26), command = view.getUint8(27);
  check(u32(0) === MAGIC && mode <= 2 && screen <= 2 &&
    (!command || (validAck(command & 63) && (command & 192) !== 192)));
  const reading = u32(16), percent = reading >>> 16, cv = reading & 65535;
  check(!reading || (percent <= 100 && cv >= 250 && cv <= 450));
  const battery = reading ? { percent, volts: cv / 100 } : null;
  const rel = !!(flags & 4);
  const channels = [0, 1].map(k => {
    const state = view.getUint8(22 + k), input = view.getUint8(24 + k);
    check(state <= 4 && (mode || !state) && input <= 7 && (rel || !(input & 4)));
    const value = j => {
      const v = view.getFloat64(32 + 64 * k + 8 * j, true);
      check(Number.isFinite(v) && Math.abs(v) <= 1e9);
      return v;
    };
    const valid = state === 1, limits = !!(input & 2);
    const reference = input & 4 ? value(7) : null, zero = reference ?? 0;
    const absolute = valid ? value(0) : null;
    const rms = valid ? value(1) : null, ac = valid ? value(2) : null, vpp = valid ? value(3) : null;
    const min = valid && limits ? value(4) - zero : null;
    const max = valid && limits ? value(5) - zero : null;
    const hz = valid ? value(6) : null;
    check(!valid || (rms >= 0 && ac >= 0 && vpp >= 0 && (!limits || min <= max)));
    return { frame: u32(8 + 4 * k), state, input, coupling: input & 1 ? "AC" : "DC",
      limits, reference, absolute, dc: valid ? absolute - zero : null,
      // Only the exact DMT9 sentinel denotes fewer than four samples per
      // period. Older non-positive values still mean no measured frequency.
      rms, ac, vpp, min, max, hz: hz > 0 ? hz : null, hzUndersampled: valid && hz === -2 };
  });
  const [a, b] = channels;
  const paired = a.state === 1 && b.state === 1 && a.frame === b.frame &&
    (!rel || (a.reference !== null && b.reference !== null));
  return { tick: u32(4), acquisition: u32(28), battery, mode, flags, command,
    hold: !!(flags & 1), avg: !!(flags & 2), rel, stop: !!(flags & 8),
    roll: !!(flags & 16), gen: !!(flags & 32), available: !!(flags & 64), trend: !!(flags & 128),
    channels, delta: paired ? (a.absolute - b.absolute) - (rel ? a.reference - b.reference : 0) : null };
}

async function request(link, op, value, bytes, signal) {
  signal?.throwIfAborted();
  if (link.timedOut || link.cancelled) throw new Error("Переподключите прибор.");
  try {
    const reply = await control(link, op, value, bytes);
    signal?.throwIfAborted();
    return reply;
  } catch (e) {
    signal?.throwIfAborted();
    if (e.usbStatus !== "stall") throw e;
    const error = new Error(op === READ ? "Для журнала измерений нужна прошивка Plus T9." :
      "Прибор отклонил команду. Проверьте режим вольтметра.");
    error.usbStatus = e.usbStatus;
    throw error;
  }
}

export async function readMeter(link, signal) {
  const view = await request(link, READ, 0, BYTES, signal);
  signal?.throwIfAborted();
  return parseMeter(view);
}

// AK9 only means the request was queued. Never re-send it automatically.
// Wait for foreground execution and for a snapshot of the requested mode.
export async function meterCommand(link, op, signal) {
  if (op !== 1 && op !== 2) throw new RangeError("Неизвестная команда вольтметра.");
  if (commands.has(link)) throw new Error("Предыдущая команда ещё не завершена.");
  commands.add(link);
  try {
    const ack = await request(link, COMMAND, op, 4, signal);
    signal?.throwIfAborted();
    check(ack.getUint32(0, true) === (0x394b4100 | op));
    const start = performance.now();
    do {
      const report = await readMeter(link, signal);
      signal?.throwIfAborted();
      if (report.command === (0x40 | op)) {
        throw new Error("Прибор отклонил команду. Вернитесь на основной экран и завершите съём Боде.");
      }
      check(report.command === (0x80 | op) || report.command === op);
      if (report.command === op && report.mode === (op === 1 ? 2 : 0)) {
        return report;
      }
      await waitForPoll(30, signal);
    } while (performance.now() - start < 2500);
    throw new Error("Прибор не подтвердил смену режима. Проверьте его экран.");
  } finally {
    commands.delete(link);
  }
}

// The 32-bit frame and millisecond counters wrap independently. Refuse
// out-of-order replies instead of turning a late sample into a 49-day gap.
const newer = (n, old) => n !== old && ((n - old) >>> 0) < 0x80000000;

// Walk backwards only as far as the newest uninterrupted trace. A missing
// frequency or an unmatched pair breaks that trace without breaking DC.
function segment(view, k, interrupted) {
  let count = 0, min = null, max = null, origin = 0, mean = 0, m2 = 0;
  if (!interrupted) for (let i = view.entries.length - 1; i >= view.first; i--) {
    const e = view.entries[i], v = view.data(e, k);
    if (v === undefined) continue; // Only the other input advanced.
    if (!Number.isFinite(v)) break;
    if (!count) origin = min = max = v;
    min = Math.min(min, v);
    max = Math.max(max, v);
    // Welford's recurrence about a local origin keeps small variations
    // visible even with a large DC bias or nominal frequency.
    const x = v - origin, d = x - mean;
    count++;
    mean += d / count;
    m2 += d * (x - mean);
    if (view.gap(e, k)) break;
  }
  return { count, min, max, mean: count ? origin + mean : null,
    sigma: count ? Math.sqrt(Math.max(0, m2) / count) : null };
}

export function createJournal(limit = 10000, hostNow) {
  if (!Number.isSafeInteger(limit) || limit < 1) throw new RangeError("Неверный размер журнала.");
  const entries = [], seen = [], interrupted = [true, true];
  let previous, elapsedMs = 0, tick, latestTick, cached, frozen, hostOrigin;
  function interrupt(k) {
    if (!interrupted[k] && !frozen) cached = undefined;
    interrupted[k] = true;
  }
  function gap(reconnect = false) {
    interrupt(0);
    interrupt(1);
    if (reconnect === true) {
      // Another instrument or a reboot has its own counter epoch.
      cached = undefined;
      seen.length = 0;
      previous = tick = latestTick = frozen = undefined;
    }
  }
  function pause(on) {
    if (!!frozen === on) return;
    // Freeze only traces that were current before this pause. A second
    // pause during a gap must not bring a retired segment back to life.
    frozen = on ? interrupted.slice() : undefined;
    cached = undefined;
    gap();
  }
  function clear() {
    entries.length = 0;
    cached = undefined;
    elapsedMs = 0;
    tick = hostOrigin = undefined;
    gap(); // Keep frame watermarks so a repeated poll cannot restore a row.
  }
  // lastReport is zero before the first completed group after opening.
  // Keep the ordering watermark even when a group won't become a row.
  // A valid reading at tick zero is a genuine wrap.
  function hasTick(report) {
    return report.mode && (report.tick || report.channels.some(ch => ch.state === 1));
  }
  function current(report) {
    return !hasTick(report) || latestTick === undefined || report.tick === latestTick || newer(report.tick, latestTick);
  }
  function add(report, record = true) {
    if (!current(report)) return null;
    if (hasTick(report)) latestTick = report.tick;
    const blocked = !!frozen || !record || !report.mode || report.hold || report.stop;
    if (blocked || report.mode !== previous?.mode || report.avg !== previous?.avg ||
        report.roll !== previous?.roll || report.rel !== previous?.rel) gap();
    const gaps = [false, false];
    let unchanged = 0;
    const channels = report.channels.map((ch, k) => {
      const old = previous?.channels[k];
      if (ch.state !== 1 || !ch.limits || ch.coupling !== old?.coupling || ch.reference !== old?.reference) {
        interrupt(k);
      }
      if (seen[k] !== undefined && !newer(ch.frame, seen[k])) {
        // Alternating timebases publish a new group on one input at a time.
        // An unchanged group stays out of the CSV and statistics, but a
        // disabled, interrupted or out-of-order input must still break the trace.
        if (ch.frame !== seen[k]) interrupt(k);
        else if (!interrupted[k]) unchanged |= 1 << k;
        return null;
      }
      // When no group has completed yet the inactive frame id is zero.
      // A valid reading at the actual 32-bit wrap still counts.
      if (ch.state !== 1 && !ch.frame) return null;
      // Pausing the PC log, HOLD, STOP and a MIN/MAX reset can leave
      // the last result visible. Consume its id even while blocked.
      seen[k] = ch.frame;
      if (blocked || ch.state !== 1 || !ch.limits) return null;
      gaps[k] = interrupted[k];
      interrupted[k] = false;
      return ch;
    });
    previous = report;
    if (!channels[0] && !channels[1]) return null;
    cached = undefined;
    // TIMER0 stops during FPGA reads. Timestamp received USB groups with
    // the PC's monotonic clock. Keep each raw tick for ordering and export.
    // Demo and replay journals still use their own timeline.
    if (hostNow) {
      const received = hostNow();
      hostOrigin ??= received;
      elapsedMs = Math.round(received - hostOrigin);
    } else if (tick !== undefined) elapsedMs += (report.tick - tick) >>> 0;
    tick = report.tick;
    const entry = { ...report, elapsedMs, channels, gaps, unchanged,
      frames: report.channels.map(ch => ch.frame), states: report.channels.map(ch => ch.state),
      inputs: report.channels.map(ch => ch.input), delta: channels[0] && channels[1] ? report.delta : null };
    entries.push(entry);
    if (entries.length > limit) entries.shift();
    return entry;
  }
  // Use one inclusive time window, metric and set of breaks for both the
  // plot and the statistics. Cursor motion need not rescan all 10,000 rows.
  function view(metric, seconds = 0) {
    if (cached && cached.metric === metric && cached.seconds === seconds) return cached;
    if (!["dc", "ac", "rms", "vpp", "hz", "delta"].includes(metric) ||
        !Number.isFinite(seconds) || seconds < 0) throw new RangeError("Неверная величина или интервал журнала.");
    const latest = entries.at(-1)?.elapsedMs ?? 0;
    const from = Math.max(entries[0]?.elapsedMs ?? 0, seconds ? latest - seconds * 1000 : 0);
    let first = 0, end = entries.length;
    while (first < end) {
      const mid = first + Math.floor((end-first)/2);
      if (entries[mid].elapsedMs < from) first = mid+1;
      else end = mid;
    }
    const channels = metric === "delta" ? [2] : [0, 1];
    // undefined skips a duplicate, null breaks an actual missing measurement.
    // A missing synchronous pair always breaks the difference trace.
    const data = (e, k) => k === 2 ? e.delta :
      e.unchanged & (1 << k) ? undefined : e.channels[k]?.[metric] ?? null;
    const gap = (e, k) => k === 2 ? e.gaps[0] || e.gaps[1] : e.gaps[k];
    const range = { entries, metric, seconds, first, from, latest, channels, data, gap };
    const broken = frozen ?? interrupted;
    range.stats = channels.map(k => segment(range, k,
      k === 2 ? broken[0] || broken[1] : broken[k]));
    cached = range;
    return range;
  }
  return { entries, add, current, gap, clear, view, pause, hostTime: !!hostNow, get paused() { return !!frozen; } };
}

// Always show the most recent row at the nearest timestamp, even
// when several groups share the same millisecond.
export function journalIndex({entries,first}, time) {
  let low = first, high = entries.length-1;
  if (low > high) return -1;
  while (low < high) {
    const i = low + Math.floor((high-low)/2);
    if (time < (entries[i].elapsedMs + entries[i+1].elapsedMs)/2) high = i;
    else low = i+1;
  }
  const selected = entries[low].elapsedMs;
  if (entries[low+1]?.elapsedMs !== selected) return low;
  high = entries.length;
  while (low < high) {
    const i = low + Math.floor((high-low)/2);
    if (entries[i].elapsedMs <= selected) low = i+1;
    else high = i;
  }
  return low-1;
}

export function encodeJournal(journal, demo = false) {
  const keys = ["hold", "stop", "avg", "roll", "rel", "gen", "available", "trend"];
  const columns = ["Elapsed_ms", "Tick_ms", "Acquisition", "Mode", "Flags", "HOLD", "STOP", "AVG4", "ROLL",
    "REL", "GEN", "Scope_available", "Trend", "Command", "Battery_percent", "Battery_V", "DC_CH1_minus_CH2_V"];
  const fields = ["Frame", "State", "Input_flags", "Fresh", "Gap_before", "Coupling", "DC_absolute_V",
    "DC_reference_V", "DC_V", "RMS_V", "AC_RMS_V", "Vpp", "Min_V", "Max_V", "Hz"];
  for (const n of [1, 2]) columns.push(...fields.map(f => "CH" + n + "_" + f));
  columns.push("CH1_Hz_undersampled", "CH2_Hz_undersampled");
  const timeSource = journal.hostTime ? "host_receive_monotonic" : "latest_completed_group";
  const lines = ["\uFEFF# DPOS350P DMT9; Source=" + (demo ? "SIMULATED" : "USB"),
    "# Time=" + timeSource + "; Tick_ms=latest_completed_group; DC_Min_Max=relative_when_reference_present; unchanged_inputs=blank",
    columns.join(";")];
  for (const p of journal.entries) {
    const values = [p.elapsedMs, p.tick, p.acquisition, p.mode, p.flags, ...keys.map(k => +p[k]),
      p.command, p.battery?.percent, p.battery?.volts, p.delta];
    for (const [k, ch] of p.channels.entries()) {
      values.push(p.frames[k], p.states[k], p.inputs[k], +!!ch, +p.gaps[k], p.inputs[k] & 1 ? "AC" : "DC",
        ch?.absolute, ch?.reference, ch?.dc, ch?.rms, ch?.ac, ch?.vpp, ch?.min, ch?.max, ch?.hz);
    }
    // Keep the original column order and leave unchanged inputs blank.
    values.push(...p.channels.map(ch => ch ? +!!ch.hzUndersampled : ""));
    lines.push(values.join(";"));
  }
  return lines.join("\r\n") + "\r\n";
}

// Exercise the exact wire decoder in the offline demo, including repeated
// polls between groups. Neither creation nor playback touches the device.
export function demoMeter(elapsedMs, mode = 2) {
  const view = new DataView(new ArrayBuffer(BYTES));
  const frame = Math.floor(elapsedMs / 125), tick = frame * 125;
  view.setUint32(0, MAGIC, true);
  view.setUint32(4, mode ? tick : 0, true);
  view.setUint32(16, 91 << 16 | 409, true);
  view.setUint8(20, mode);
  view.setUint8(21, mode ? 0 : 64);
  view.setUint32(28, frame, true);
  if (mode) for (const k of [0, 1]) {
    view.setUint32(8 + 4 * k, frame, true);
    view.setUint8(22 + k, 1);
    view.setUint8(24 + k, 2);
    const dc = .01 * Math.sin(tick / 1400 + k), ac = Math.SQRT1_2 / 2;
    const values = [dc, Math.hypot(dc, ac), ac, 1, -.01, .01, 1000];
    values.forEach((v, j) => view.setFloat64(32 + 64 * k + 8 * j, v, true));
  }
  return parseMeter(view);
}
