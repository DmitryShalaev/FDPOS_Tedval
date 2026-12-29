"""Экспорт измерений Plus T9b и новее, сверка ШИМ с внешним эталоном. Только чтение."""

import argparse
import csv
import ctypes
import math
import struct
import sys
import time
from contextlib import nullcontext
from pathlib import Path

from plus import meter_winusb as meter
from plus.bench_winusb import bench_session

HEADER = struct.Struct("<4sIIIQ")
ROW = struct.Struct("<IIIHBB12q")
SIZE = HEADER.size + ROW.size * 2
FIELDS = ("snapshot", "capture", "channel", "group_frame", "group_ms", "group_limit", "probe_index",
          "ac", "uv_div", "ps_div", "gen_on", "stop", "max_uv", "min_uv", "avg_uv", "rms_uv",
          "peak_uv", "vpp_uv", "frequency_mHz", "period_ps", "high_ps", "low_ps",
          "positive_0.01pct", "negative_0.01pct", "status", "frequency_hz", "period_us",
          "duty_pct", "vpp_v", "vpp_div", "ref_hz", "ref_duty_pct", "ref_vpp_v", "frequency_error_ppm",
          "period_error_ppm", "duty_error_pp", "vpp_error_pct", "enabled_mask", "nominal_adc_hz",
          "short_samples", "pwm_warning")


# T9b timebase rows 12..42. A nonstandard or future timebase is unknown.
TIMEBASES = {m * 10**e for e in range(4, 14) for m in (1, 2, 5)} | {5000}


def nominal_adc_hz(ps_div, enabled_mask):
    """Physical ADC rate per input, before Q6 interpolation, on the ordinary Y-T grid."""
    if enabled_mask not in (1, 2, 3) or ps_div not in TIMEBASES:
        return None
    # Native 0x4003a908 and 0x4003a984. Two inputs at 500 ns/div use
    # 95 * 2 samples/div; the following row returns to 475 MS/s.
    if enabled_mask == 3 and ps_div == 500_000:
        return 380_000_000
    channels = 2 if enabled_mask == 3 else 1
    return min(950_000_000, 4750 * 10**12 / ps_div) / channels


def snapshot(ep):
    # Keep the existing meter command whitelist unchanged. The only setup
    # packet here is IN, interface 0, request 0x60, value 1, exactly 248 bytes.
    packet = 0xC1 | 0x60 << 8 | 1 << 16 | SIZE << 48
    buf, n = ctypes.create_string_buffer(SIZE), ctypes.c_uint32()
    try:
        meter.check(ep._control(ep.handle, packet, buf, SIZE, ctypes.byref(n), None))
    except OSError as exc:
        raise OSError(f"Нет ответа DPW9. Проверьте USB и поддержку DPW9 в прошивке. {exc}") from exc
    if n.value != SIZE:
        raise OSError(f"Неполный ответ DPW9, получено {n.value} из {SIZE} байт.")
    return buf.raw


def decode(data):
    if len(data) != SIZE:
        raise ValueError("Неверная длина DPW9.")
    magic, tick, frame, flags, timebase = HEADER.unpack_from(data)
    if magic != b"DPW9" or flags & ~511:
        raise ValueError("Неизвестный формат DPW9.")
    rows = []
    for k in range(2):
        row = ROW.unpack_from(data, HEADER.size + ROW.size * k)
        if flags & (4 << k):
            if (flags & 224 != 32 or not flags & (1 << k) or not timebase or not row[2]
                    or not row[3] or row[5] > 1 or row[6] < row[7] or row[11] < 0):
                raise ValueError(f"Недостоверное состояние CH{k+1} в DPW9.")
            rows.append(row)
        else:
            rows.append(None)
    return tick, frame, flags, timebase, rows


def compare(frame, k, row, flags, timebase, args):
    group, tick, scale, limit, probe, ac, *v = row
    freq, period, high, low, pos, neg = v[6:]
    valid = (freq > 0 and period > 0 and min(high, low, pos, neg) >= 0
             and abs(period - high - low) <= 1 and pos + neg in (9999, 10000))
    hz, us, duty = (freq / 1000, period / 10**6, pos / 100) if valid else (None,) * 3
    vpp = v[5] / 10**6
    f0, d0, v0 = args.reference[k]
    missing = not valid and (f0 is not None or d0 is not None)
    mask = flags & 3  # independent of --channel and of the two validity bits
    adc = nominal_adc_hz(timebase, mask)
    short = min(high, low) * adc / 10**12 if valid and adc else None
    warning = "short_pulse_lt_2_samples" if short is not None and short < 2 else ""
    values = (int(args.snapshot), frame, k + 1, group, tick, limit, probe, ac, scale, timebase,
              flags >> 8 & 1, flags >> 4 & 1, *v, "ok" if valid else "no_period", hz, us, duty, vpp,
              v[5] / scale, f0, d0, v0,
              (hz - f0) * 1e6 / f0 if valid and f0 else None,
              (period * f0 - 1e12) / 1e6 if valid and f0 else None,
              duty - d0 if valid and d0 is not None else None,
              (vpp - v0) * 100 / v0 if v0 else None, mask, adc, short, warning)
    return missing, warning, values


def capture(read, args, stream, clock=time.monotonic, sleep=time.sleep):
    channels = (0, 1) if args.channel == "both" else (int(args.channel) - 1,)
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(FIELDS)
    last, config, counts = [None, None], [None, None], [0, 0]
    deadline, first, incomplete = clock() + args.timeout, True, False
    while True:
        _, frame, flags, timebase, rows = decode(read())
        if args.snapshot:
            channels = [k for k in channels if rows[k]]
            if not channels:
                raise ValueError("Нет завершённых измерений выбранных входов на основной сетке Y‑T.")
        if flags:
            if flags & 224 != 32:
                raise ValueError("Нужна основная сетка Y‑T без меню, вольтметра, Roll и Боде.")
            if any(not flags & (1 << k) for k in channels):
                raise ValueError("Один из запрошенных каналов выключен.")
            warnings = []
            for k in channels:
                row = rows[k]
                if row is None or counts[k] >= args.count or last[k] == row[:2]:
                    continue
                settings = (timebase, flags & 0x103, row[2], *row[4:6])
                if config[k] and config[k] != settings:
                    raise ValueError("Условия измерения изменились. Начните сверку заново.")
                config[k] = settings
                last[k] = row[:2]
                if first and not args.snapshot:  # Existing records may predate the external PWM.
                    continue
                missing, warning, values = compare(frame, k, row, flags, timebase, args)
                incomplete |= missing
                if warning:
                    warnings.append(f"CH{k+1}")
                writer.writerow(values)
                counts[k] += 1
                stream.flush()
            if warnings:
                print(f"Кадр {frame}, {' и '.join(warnings)}. На короткую часть периода приходится "
                      "меньше двух отсчётов АЦП. Длительности и заполнение могут быть неточны. "
                      "Уменьшите время на деление.", file=sys.stderr)
            first = False
        elif not first:
            raise ValueError("Сеанс DPW9 прерван или измерения сброшены.")
        if args.snapshot or all(counts[k] >= args.count for k in channels):
            return 2 if incomplete else 0
        if flags & 16:
            raise ValueError("Прибор в STOP. Для новых данных нужен RUN.")
        if clock() >= deadline:
            raise TimeoutError("Нет новых групп DPW9. Проверьте экран, развёртку и запуск.")
        sleep(0.1)


def parse(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for name, text in (("hz", "частота, Гц"), ("duty", "доля высокого уровня, %%"), ("vpp", "размах, В")):
        parser.add_argument("--" + name, type=float, help="эталон для обоих каналов, " + text)
        parser.add_argument("--" + name + "2", type=float, help="отдельный эталон CH2, " + text)
    parser.add_argument("--channel", choices=("both", "1", "2"), default="both")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--count", type=int, default=3, help="новых групп на вход (3)")
    mode.add_argument("--snapshot", action="store_true",
                      help="последние доступные группы однократно, в том числе в STOP")
    parser.add_argument("--timeout", type=float, default=15, help="общий тайм-аут, с (15)")
    parser.add_argument("--csv", type=Path, help="новый файл вместо вывода в терминал")
    args = parser.parse_args(argv)
    first = (args.hz, args.duty, args.vpp)
    second = tuple(a if b is None else b for a, b in zip(first, (args.hz2, args.duty2, args.vpp2)))
    args.reference = (first, second)
    if (args.count < 1 or any(x is not None and (not math.isfinite(x) or x <= 0)
                               for x in (*first, *second, args.timeout))
            or any(d is not None and d >= 100 for d in (args.duty, args.duty2))):
        parser.error("Нужны положительные параметры, коэффициент заполнения строго от 0 до 100%.")
    return args


def main(argv=None):
    args = parse(argv)
    try:
        with bench_session(), meter.connect() as device:
            with (args.csv.open("x", encoding="utf-8-sig", newline="") if args.csv
                  else nullcontext(sys.stdout)) as stream:
                return capture(lambda: snapshot(device.ep), args, stream)
    except (OSError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
