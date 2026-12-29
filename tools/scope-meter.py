"""DPOS350P Plus T9 · Вольтметр и статистика запуска Auto через WinUSB."""

import argparse
import csv
import math
import sys
import time
from contextlib import nullcontext
from datetime import datetime, timezone
from pathlib import Path

from plus import meter_winusb as meter


FIELDS = (
    "host_utc", "report_ms", "acquisition", "channel", "frame", "coupling", "hold", "stop",
    "avg4", "roll", "dc_v", "ref_v", "display_dc_v", "total_rms_v", "ac_rms_v", "vpp_v",
    "dc_min_v", "dc_max_v", "display_min_v", "display_max_v", "frequency_hz", "battery_pct",
    "battery_v", "host_elapsed_ms", "frequency_undersampled",
)
TRIGGER_FIELDS = ("host_utc", "sequence", "time_ms", "requested", "captured", "triggered",
                  "displayed", "window_us", "host_elapsed_ms")


def parse(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("status", help="прочитать состояние прибора и доступные измерения")
    commands.add_parser("open", help="открыть полноэкранный вольтметр с автоматическим диапазоном")
    commands.add_parser("close", help="закрыть вольтметр")
    log = commands.add_parser("log", help="записать новые показания открытого вольтметра")
    log.add_argument("--seconds", type=float, default=60, help="продолжительность в секундах (60)")
    log.add_argument("--period-ms", type=int, default=250, help="период опроса в мс (250)")
    log.add_argument("--csv", type=Path, required=True, metavar="FILE", help="новый файл CSV на ПК")
    trigger = commands.add_parser(
        "trigger", allow_abbrev=False, help="прочитать статистику запуска Auto с основной сетки",
        description="Только чтение DPA9. Для новых данных нужны RUN и многосегментный Auto на основной сетке.")
    trigger.add_argument("--seconds", type=float, help="опрашивать N секунд вместо одного чтения")
    trigger.add_argument("--period-ms", type=int, help="период опроса при --seconds в мс (100)")
    trigger.add_argument("--csv", type=Path, metavar="FILE", help="записать группы в новый CSV на ПК")
    args = parser.parse_args(argv)
    if args.action in ("log", "trigger"):
        if args.seconds is None and args.period_ms is not None:
            parser.error("Для повторного опроса укажите --seconds.")
        if args.period_ms is None:
            args.period_ms = 100
        if ((args.seconds is not None and (not math.isfinite(args.seconds) or args.seconds <= 0))
                or not 0 < args.period_ms <= sys.maxsize):
            parser.error("Нужны положительные --seconds и --period-ms.")
        if args.csv is not None and args.csv.exists():
            parser.error("Файл уже существует. Выберите новое имя CSV.")
    return args


def battery(report):
    percent, centivolts = divmod(report.battery, 65536)
    if not centivolts:
        return None, None
    return percent if percent <= 100 else None, centivolts / 100


def show(r):
    mode = ("закрыт", "окно", "полный экран")[r.mode]
    percent, volts = battery(r)
    charge = f"{percent}% " if percent is not None else ""
    charge += f"{volts:.2f} В" if volts is not None else "нет данных"
    print(f"DPOS350P · DMT9 · аккумулятор {charge}")
    flags = [label for i, label in enumerate(("HOLD", "AVG 4", "REL", "STOP", "Roll", "GEN",
                                             "осциллограмма", "график DC")) if r.flags & (1 << i)]
    print(f"Вольтметр {mode} · захват {r.acquisition}", *flags, sep=" · ")
    if r.command == 0x80:
        print("Прибор выполняет другую команду.")
    elif r.command & 0x80:
        print("В очереди команда", meter.COMMANDS[(r.command & 0x3F) - 1])
    elif r.command & 0x40:
        print("Прибор отклонил предыдущую команду", meter.COMMANDS[(r.command & 0x3F) - 1])
    if not r.mode:
        return
    affected = []
    for k, ch in enumerate(r.channels, 1):
        prefix = f"CH{k} {ch.coupling}"
        if ch.state != 1:
            print(prefix, ("ожидание", "", "выкл.", "нет данных", "OL")[ch.state])
            continue
        rel = f" REL (опора {ch.reference:.9g} В)" if ch.reference is not None else ""
        print(f"{prefix} · кадр {ch.frame} · DC{rel} {ch.displayed(ch.dc):.9g} В · "
              f"RMS {ch.rms:.9g} В · AC RMS {ch.ac:.9g} В · Vpp {ch.vpp:.9g} В")
        extra = []
        if ch.minimum is not None:
            extra.append(f"DC MIN {ch.displayed(ch.minimum):.9g} В · MAX {ch.displayed(ch.maximum):.9g} В")
        if ch.hz is not None:
            extra.append(f"F {ch.hz:.9g} Гц")
        elif ch.hz_undersampled:
            extra.append("F · Мало точек (менее 4 отсчётов на период)")
            affected.append(f"CH{k}")
        if extra:
            print("  " + " · ".join(extra))
    if r.delta is not None:
        print(f"DC CH1-CH2 {r.delta:.9g} В")
    if affected:
        advice = "Увеличьте частоту выборки." if len(affected) == 2 else "Измерьте быстрый сигнал отдельно."
        print(f"{' и '.join(affected)} · DC, AC RMS и полное RMS могут быть неточны. {advice}")


def receipt(clock):
    return clock(), datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def reports(read, first, seconds, period_ms, clock, sleep, first_at):
    # The first report is read before opening the CSV. Preserve its receipt
    # time even if creating the file is slow. One timestamp covers both inputs.
    start, stamp = first_at if first_at is not None else receipt(clock)
    yield first, stamp, 0
    if seconds is None:
        return
    deadline = start + seconds
    period = period_ms / 1000
    index = 0
    while True:
        # Skip missed polls instead of sending a catch-up burst over EP0.
        now = clock()
        index = max(index + 1, int((now - start) / period) + 1)
        following = start + index * period
        if following >= deadline:
            break
        sleep(max(0, following - now))
        if clock() >= deadline:
            break
        report = read()
        received, stamp = receipt(clock)
        yield report, stamp, round((received - start) * 1000, 3)


def trigger_log(device, output, first, seconds, period_ms, *, clock=time.monotonic, sleep=time.sleep,
                first_at=None):
    writer = csv.writer(output) if output is not None else None
    if writer:
        writer.writerow(TRIGGER_FIELDS)
        output.flush()
    seen, empty, rows = None, False, 0
    for r, stamp, elapsed in reports(device.trigger, first, seconds, period_ms, clock, sleep, first_at):
        if r is None:
            if not empty:
                print("DPA9 · Нет данных. Вернитесь к сетке и включите RUN с многосегментным Auto.",
                      flush=True)
            empty = True
            continue
        # Sequence zero is reserved. The next group after 0xffffffff is 1.
        if seen is not None and not 0 < (r.sequence - seen) % 0xffffffff <= 0x7fffffff:
            continue
        if writer:
            writer.writerow((stamp, r.sequence, r.time_ms, r.requested, r.captured,
                             r.triggered, r.displayed, r.window_us, elapsed))
            output.flush()
        if not writer or seen is None or empty:
            print(f"DPA9 · группа {r.sequence} · +{elapsed:g} мс на ПК · счётчик прибора {r.time_ms}"
                  f" · получено {r.captured} из {r.requested}"
                  f" · по триггеру {r.triggered} · на экране {r.displayed}"
                  f" · окно Auto {r.window_us} мкс", flush=True)
        seen, empty = r.sequence, False
        rows += 1
    return rows


def log(device, output, first, seconds, period_ms, *, clock=time.monotonic, sleep=time.sleep,
        first_at=None):
    writer = csv.writer(output)
    writer.writerow(FIELDS)
    seen = [None, None]
    rows = 0
    for report, stamp, elapsed in reports(device.read, first, seconds, period_ms, clock, sleep, first_at):
        if not report.mode:
            raise ValueError("Вольтметр закрыт. Журнал остановлен.")
        flags = tuple(int(bool(report.flags & bit)) for bit in (1, 8, 2, 16))
        for i, ch in enumerate(report.channels):
            if ch.state != 1:
                continue
            # Frame counters wrap at 2**32. Ignore an older snapshot as well
            # as an unchanged frame, independently for each channel.
            if seen[i] is not None and not 0 < (ch.frame - seen[i]) % (1 << 32) < (1 << 31):
                continue
            writer.writerow((stamp, report.tick, report.acquisition, f"CH{i + 1}", ch.frame,
                             ch.coupling, *flags, ch.dc, ch.reference, ch.displayed(ch.dc),
                             ch.rms, ch.ac, ch.vpp, ch.minimum, ch.maximum,
                             ch.displayed(ch.minimum), ch.displayed(ch.maximum), ch.hz,
                             *battery(report), elapsed, int(ch.hz_undersampled)))
            seen[i] = ch.frame
            rows += 1
        output.flush()
    return rows


def run(args, device):
    if args.action == "status":
        show(device.read())
    elif args.action == "trigger":
        first = device.trigger()  # Confirm DPA9 before creating a file.
        first_at = receipt(time.monotonic)
        with (args.csv.open("x", encoding="utf-8-sig", newline="") if args.csv else nullcontext()) as output:
            if args.csv and args.seconds is not None:
                print(f"Запись в {args.csv} · остановка Ctrl+C", flush=True)
            rows = trigger_log(device, output, first, args.seconds, args.period_ms, first_at=first_at)
        if args.csv:
            print(f"Сохранено групп {rows} · {args.csv}")
    elif args.action == "log":
        first = device.read()
        first_at = receipt(time.monotonic)
        if not first.mode:
            raise ValueError("Сначала откройте вольтметр на приборе или командой open.")
        with args.csv.open("x", encoding="utf-8-sig", newline="") as output:
            print(f"Запись в {args.csv} · остановка Ctrl+C", flush=True)
            rows = log(device, output, first, args.seconds, args.period_ms, first_at=first_at)
        if not rows:
            raise ValueError("Нет готовых показаний. Проверьте входы, HOLD и режим сбора.")
        print(f"Сохранено строк {rows} · {args.csv}")
    else:
        show(device.change(args.action))


def main(argv=None):
    args = parse(argv)
    try:
        with meter.connect() as device:
            run(args, device)
    except (OSError, ValueError, OverflowError) as exc:
        print(f"Ошибка. {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Работа остановлена.", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    sys.exit(main())
