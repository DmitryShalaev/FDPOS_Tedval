// Pass one decoded bank to the PWM view without resampling or running
// a capture. Both the measurement and the CSV use the saved acquisition
// scale. See docs/pwm-segments-t10-ru.md for the accepted record types.
import { analyzePulseRecord, pulseCsv } from "./pulse-analysis.mjs";
import { sampleCsv } from "./fpga-data.mjs";
import { waveformCsv } from "./fpga-wave.mjs";
import { MAX_WORDS } from "./fpga-depth.mjs";

export function pulseRecordIssue(capture, trace) {
  if (!capture?.deep || !trace?.full || !(capture.traces.includes(trace) || trace === capture.saved))
    return "Для ШИМ выберите полный сегмент FSE2 или запись с карты.";
  const { h, native } = capture;
  if (native) {
    if (!["WAV", "DSW1"].includes(native.format))
      return "Для ШИМ нужен WAV прибора или FSE2.";
    if (native.partial || (native.legacy && native.roll))
      return "Для ШИМ нужна полная запись Roll. Откройте завершённую запись или FSE2.";
    if (!(Number.isFinite(h.adcRate) && h.adcRate > 0) || native.interpolated || h.rate > h.adcRate)
      return "ШИМ требует записи без растяжения сетки. Выберите WAV без интерполяции или FSE2.";
  }
  if (!Number.isInteger(h.samples) || h.samples < 16 || h.samples > MAX_WORDS)
    return "Для ШИМ нужен сегмент длиной от 16 до 201 000 отсчётов.";
  if (![1, 2, 3].includes(h.enabled) || !(Number.isFinite(h.rate) && h.rate > 0) ||
      h.unit !== 64 || !(Number.isFinite(h.ydiv) && h.ydiv > 0))
    return "Проверьте входы, частоту и масштаб записи для ШИМ.";
  for (let k = 0; k < 2; k++) if (h.enabled & 1 << k) {
    const row = trace.full.channels?.[k];
    if (!(row instanceof Uint16Array && row.length === h.samples &&
          Number.isFinite(h.zero[k]) && Number.isFinite(h.scale[k]) && h.scale[k] > 0))
      return "В записи для ШИМ нет полных данных и масштаба CH" + (k + 1) + ".";
  }
  return "";
}

export function preparePulseRecord(capture, trace, edge = "auto") {
  const error = pulseRecordIssue(capture, trace);
  if (error) throw new Error(error);
  const { enabled, samples, rate, adcRate, ydiv, unit } = capture.h;
  const h = { enabled, samples, rate, adcRate, ydiv, unit,
    zero: [...capture.h.zero], scale: [...capture.h.scale] };
  const native = capture.native ? { ...capture.native } : null;
  const synthetic = !native && !!capture.synthetic;
  // Copy only the selected arrays. The panel must outlive the file
  // dialog and any subsequent updates to the current USB frame.
  const channels = [0, 1].map(k => enabled & 1 << k ? new Uint16Array(trace.full.channels[k]) : null);
  const { index, sequence, frame, saved, latched, accepted } = trace;
  const bank = { index, sequence, frame, saved: !!saved, latched, accepted, full: { channels } };
  const data = { h, synthetic, native, traces: [bank] };
  const pair = { rate, enabled, sequence, ch1: channels[0], ch2: channels[1] };
  for (let k = 0; k < 2; k++) if (channels[k]) {
    pair["zero" + (k + 1)] = h.zero[k] * unit;
    pair["scale" + (k + 1)] = h.scale[k] / (unit * ydiv * 1e6);
  }
  const format = native?.format ?? "FSE2";
  const origin = (synthetic ? "ДЕМО · " : "") + format;
  const title = (native ? "" : "Кадр " + frame + " · ") + "Сегмент " + (index + 1);
  const trigger = accepted ? "Принят" : latched ? "Отклонён" : "Без триггера";
  const detail = native ? (native.legacy ? "Без CRC" : "Обе CRC верны") + " · " + native.name :
    (saved ? "Сохранённый минимум · " : "") + trigger + " · Захват " + sequence;
  const hint = native ? "Экранные отсчёты WAV. Шаг АЦП и обработка сетки влияют на длительности." :
    "Физические отсчёты FPGA. Измерение относится только к выбранному сегменту.";
  const stem = (synthetic ? "DEMO_" : "") + "PWM_" + format +
    (native ? "" : "_frame_" + frame) + "_segment_" + (index + 1) + (saved ? "_saved" : "");
  return { data, bank, pair, result: analyzePulseRecord(pair, edge), origin, title, detail, hint, stem };
}

export function recordWaveCsv({ data, bank }) {
  return data.native ? waveformCsv(data, bank) : sampleCsv(data, bank, true);
}

export function recordPwmCsv({ data, bank, result }) {
  const { h, native, synthetic } = data;
  const values = [native?.format ?? "FSE2", native ? null : +synthetic, bank.frame, bank.index + 1,
    native ? null : +bank.saved, native ? null : +bank.latched, native ? null : +bank.accepted,
    h.enabled, native ? h.adcRate : h.rate, native && !native.legacy ? +native.partial : null];
  const fields = "format;synthetic;frame;segment;saved;latched;accepted;enabled_mask;adc_hz;partial_roll";
  // A WAV does not declare a boxcar factor. Keep unknown fields blank.
  const channel = ch => ch.reason === "disabled" ? ch : { ...ch, edge: ch.edge ?? "rising" };
  const [header, line] = pulseCsv([{ ...result, boxcar: native ? null : 1,
    ch1: channel(result.ch1), ch2: channel(result.ch2) }]).split("\r\n");
  return fields + ";" + header + "\r\n" + values.join(";") + ";" + line + "\r\n";
}
