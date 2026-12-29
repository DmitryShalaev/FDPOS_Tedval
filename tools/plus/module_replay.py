"""Evaluate SCM1 against S1 of a complete, offline FSE2 archive.

FSE2 holds unfiltered Q6 for each physical segment and (sometimes) a
second copy of the shortest pulse from an earlier acquisition. DME1 is
a separate observation. Never use its values to initialise the model.
"""
from collections import namedtuple
import math
from pathlib import Path
import struct
import sys
import zlib

from plus import scope_module as mod
from plus.scope_module import check

BASE, TRACE, POINTS = 1056, 1072, 256
MAX_WORDS, MAX_BANK = 201000, 102000
MAX_BYTES = BASE + 25 * TRACE + 2 * (MAX_WORDS + MAX_BANK)
Q = 65536
HEADER = struct.Struct("<4s5IQQIIIiiHH8B13IBBH")
INFO = struct.Struct("<8HIIIHH")
Header = namedtuple("Header", (
    "magic sequence frame tick epoch limit mhz division samples gain1 gain2 zero1 zero2 "
    "ydiv unit mode channel enabled state requested captured accepted best latched kept "
    "pulses hits high low clipped invalid frames total saved_seq saved_frame saved_width "
    "saved_index saved_flags ring_size"))
Bank = namedtuple("Bank", "ring flags lo1 lo2 hi1 hi2 pulses hits high low crossing start mid")
Capture = namedtuple("Capture", "h module first dse1 synthetic")
RAW = mod.INPUTS[40:]
EVENTS = mod.INPUTS[32:40]


def scan(row, threshold):
    """Confirm crossings with hysteresis. Keep the last midpoint crossing
    before each confirmation, timed in Q16.16 by integer interpolation.
    """
    lo, hi = min(row), max(row)
    if not lo or hi >= 32192:
        return (0,) * 7
    if hi - lo < 512:
        return (16,) + (0,) * 6
    mid, band = (lo + hi + 1) // 2, max(128, (hi - lo + 9) // 10)
    side = pulses = hits = best = crossing = positive = 0
    shortest = [0, 0]
    previous = None
    for i, value in enumerate(row):
        y = value - mid
        if not side:
            if abs(y) >= band:
                side = 1 if y > 0 else -1
            continue
        x = row[i-1] - mid
        if side*x > 0 >= side*y:
            span = abs(x-y)
            edge = (i-1)*Q + (abs(x)*Q + span//2)//span
        if side*y > -band:
            continue
        if previous is not None:
            width = edge - previous
            pulses += 1
            hits += width < threshold
            k = int(side < 0)
            if not shortest[k] or width < shortest[k]:
                shortest[k] = width
            if not best or width < best:
                best, crossing, positive = width, previous, side > 0
        previous = edge
        side = -side
    flags = (64 if positive else 0) | (32 if 0 < best < 4*Q else 0)
    return flags, pulses, hits, *shortest, crossing, mid


def verify_bank(h, index, info, rows, preview, threshold, saved):
    where = f"FSE2, сегмент S{index+1}" + (" из памяти" if saved else "")
    flags = info.flags & 3
    check(info.ring < h.ring_size and flags != 2, f"{where}. Адрес или флаг запуска")
    if not saved:
        check(flags == ((h.latched >> index) & 1) + 2*((h.kept >> index) & 1),
              f"{where}. Не совпадают маски запуска")
    for k, row in enumerate(rows):
        lo, hi = (info.lo1, info.hi1) if not k else (info.lo2, info.hi2)
        start = 48 + 512*k
        window = struct.unpack_from("<256H", preview, start)
        if row is None:
            check(not (lo or hi or any(window)), f"{where}. Отключённый CH{k+1}")
        else:
            check((min(row), max(row)) == (lo, hi) and row[info.start:info.start+POINTS] == window,
                  f"{where}. Не совпадают диапазон или окно CH{k+1}")
            if not lo or hi >= 32192:
                flags |= 4 << k
    selected = rows[h.channel]
    if selected is None:
        flags |= 256
        extra = pulses = hits = high = low = crossing = mid = 0
    else:
        extra, pulses, hits, high, low, crossing, mid = scan(selected, threshold)
    if not saved:
        check(bool(flags & (4 << h.channel)) == bool(h.clipped & (1 << index)),
              f"{where}. Не совпадает маска перегрузки")
    width = min((v for v in (high, low) if v), default=0)
    center = crossing // Q + (64 if width >= 248*Q else width // (2*Q)) if width else h.samples//2
    start = max(0, min(h.samples-POINTS, center-128))
    check((info.flags, *info[6:]) == (flags | extra, pulses, hits, high, low, crossing, start, mid),
          f"{where}. Не совпадают уровни, переходы или длительности")
    return width


def decode_capture(data):
    check(BASE <= len(data) <= MAX_BYTES and data[:4] == b"FSE2",
          "Нужен FSE2 с полными отсчётами. Фрагментов FSE1 недостаточно")
    size, crc, synthetic = struct.unpack_from("<III", data, 4)
    check(size == len(data) and synthetic <= 1 and crc == zlib.crc32(data[12:]),
          "Неверная длина, флаги или CRC32 файла FSE2")
    module = mod.decode_report(data[16:160])
    report = data[160:BASE]
    h = Header(*HEADER.unpack_from(report))
    check(h.magic == b"DSE1" and h.sequence and h.state < 32 and h.state & 4 and
          h.mode in (1, 2, 3) and h.channel < 2 and (h.mode == 3 or h.channel == h.mode-1) and
          h.limit <= 10**9 and (not (h.state & 24) or h.limit and (h.state & 24) != 24),
          "DSE1. Некорректный режим или нет завершённого кадра")
    check(0 < h.mhz <= 10**12 and 0 < h.division <= 10**9 and h.unit == 64 and h.ydiv == 63 and
          1 <= h.enabled <= 3 and 0 < h.ring_size <= 8192 and POINTS <= h.samples <= 51000 and
          all(scale or not h.enabled & (1 << k) for k, scale in enumerate((h.gain1, h.gain2))),
          "DSE1. Некорректные частота, глубина или масштаб Q6")
    check(2 <= h.requested <= 24 and 1 <= h.captured <= h.requested and not h.invalid and
          max(h.latched, h.kept, h.clipped) < 1 << h.captured and h.kept.bit_count() == h.accepted and
          not h.kept & ~h.latched and h.frames and h.total >= h.hits,
          "DSE1. Параметры или маски сегментов")
    saved = bool(h.saved_seq)
    earlier = saved and (h.saved_seq, h.saved_frame) != (h.sequence, h.frame)
    check((saved and h.saved_index < h.requested and h.saved_width or
           not saved and h.saved_index == 255 and not (h.saved_frame or h.saved_width or h.saved_flags)) and
          (bool(h.total) == saved if h.limit else not h.total and (not h.pulses or saved)),
          "DSE1. Несогласованные данные удержанного минимума")
    words = h.samples * h.enabled.bit_count()
    offset = BASE + (h.captured + saved)*TRACE
    check(words <= MAX_BANK and words*h.requested <= MAX_WORDS and
          offset + (h.captured + earlier)*words*2 == len(data), "FSE2. Неверный объём отсчётов")
    threshold = min(0xffffffff, (h.limit*h.mhz*Q + 5*10**11)//10**12)
    high = low = pulses = hits = best_width = 0
    best = 255
    for i in range(h.captured + saved):
        held = i == h.captured
        index, seq, frame = ((h.saved_index, h.saved_seq, h.saved_frame) if held else
                             (i, h.sequence, h.frame))
        p = BASE + TRACE*i
        preview = data[p:p+TRACE]
        check(struct.unpack_from("<4sIIHH", preview) == (b"DTR1", seq, frame, index, POINTS),
              "DTR1. Неверный номер сегмента, кадра или последовательности")
        info = Bank(*INFO.unpack_from(preview, 16))
        if not held:
            check(preview[16:48] == report[128+32*i:160+32*i], "DTR1. Несовпадение с DSE1")
        else:
            check(info.flags == h.saved_flags, "DTR1. Флаги сохранённого сегмента")
            if not earlier:
                begin = BASE + TRACE*index
                check(index == best and preview == data[begin:begin+TRACE] and h.saved_width == best_width,
                      "DTR1. Не совпадает копия минимума текущего кадра")
                continue
        rows = [None, None]
        for k in (0, 1):
            if h.enabled & (1 << k):
                rows[k] = struct.unpack_from(f"<{h.samples}H", data, offset)
                offset += h.samples * 2
        width = verify_bank(h, index, info, rows, preview, threshold, held)
        if held:
            check(width == h.saved_width, "DTR1. Неверная длительность сохранённого импульса")
            continue
        if i == 0:
            first = rows
        pulses += info.pulses
        hits += info.hits
        if info.high and (not high or info.high < high):
            high = info.high
        if info.low and (not low or info.low < low):
            low = info.low
        if width and (not best_width or width < best_width):
            best_width, best = width, i
    check((pulses, hits, best, high, low) == (h.pulses, h.hits, h.best, h.high, h.low) and
          (not saved or (not h.limit or h.saved_width < threshold) and
           (not best_width or h.saved_width <= best_width)) and
          (not h.state & 16 or saved and not earlier and h.hits and h.requested == h.captured),
          "DSE1. Сводка не согласована с физическими сегментами")
    return Capture(h, module, first, report, bool(synthetic))


def raw_inputs(h, rows):
    """Use exact integer sums until the final SI conversion. In particular
    n*sum(x*y)-sum(x)*sum(y) remains exact even at large electrical offsets.
    """
    raw = dict.fromkeys(RAW)
    raw.update(raw_samples=h.samples, raw_latched=h.latched & 1)
    n = h.samples
    moments = []
    for k, row in enumerate(rows):
        zero = (h.zero1, h.zero2)[k]
        if row is None or min(row) == 0 or max(row) >= 32192 or not -32768 <= zero <= 32767:
            continue
        scale = (h.gain1, h.gain2)[k] / (10**6 * h.unit * h.ydiv)
        z = zero*h.unit
        total, squares = sum(row), sum(x*x for x in row)
        variance = n*squares - total*total
        rms2 = squares - 2*z*total + n*z*z
        vals = ((total - n*z)*scale/n, math.sqrt(rms2/n)*scale, math.sqrt(variance)*scale/n,
                (min(row)-z)*scale, (max(row)-z)*scale)
        raw.update(zip(RAW[5*k:5*k+5], vals))
        moments.append((scale, total, variance, z))
    if len(moments) == 2:
        (a, sx, vx, zx), (b, sy, vy, zy) = moments
        dot = sum(x*y for x, y in zip(*rows))
        cov = n*dot - sx*sy
        raw["raw_product"] = (dot - zx*sy - zy*sx + n*zx*zy)*a*b/n
        raw["raw_cov"] = cov*a*b/(n*n)
        if vx and vy:
            raw["raw_corr"] = cov/math.sqrt(vx*vy)
    return raw


def inputs_for(capture, module):
    h = capture.h
    values = dict.fromkeys(mod.INPUTS)
    values.update(raw_inputs(h, capture.first))
    # Auto displays accepted banks or all captured banks on free run.
    # 'samples' is EXT_SEEN (can include padding), unlike raw_samples.
    values.update(sample_hz=h.mhz / 1000, div_s=h.division*1e-12, segments=h.accepted or h.captured,
                  requested=h.requested, captured=h.captured, accepted=h.accepted)
    unknown = set(mod.INPUTS[:24]) | {"samples", "window_us"}
    if not h.state & 1:
        reason = "DSE1 содержит исторический кадр"
    elif mod.WATCH[h.mode] != module["watch"]:
        reason = "Режим наблюдения DSE1 отличается от watch модуля"
    elif h.limit != module["threshold_ns"]:
        reason = "Порог DSE1 отличается от threshold_ns модуля"
    else:
        reason = None
    if reason:
        unknown.update(EVENTS)
    else:
        latched = h.latched.bit_count()
        values.update(latched=latched, forced=h.captured-latched, rejected=latched-h.accepted)
        if h.enabled & (1 << h.channel):
            values["clipped"] = h.clipped.bit_count()
            if values["clipped"] < h.captured:
                values.update(pulses=h.pulses, violations=h.hits if h.limit else None)
                for name, duration in (("min_high_ns", h.high), ("min_low_ns", h.low)):
                    if duration:
                        values[name] = duration*10**12/(h.mhz*Q)
    return values, unknown, reason


def dependencies(module):
    """Propagate unknown inputs and memory dependencies through out1..out3."""
    rows = []
    used, stateful = set(), False
    for op, arg in module["code"]:
        if op == "out":
            rows.append((used, stateful))
            used, stateful = set(), False
        elif op == "in":
            used.add(mod.INPUTS[arg])
        elif op == "row":
            used.update(rows[arg][0])
            stateful |= rows[arg][1]
        elif op in ("mean", "lowest", "highest", "count", "delta", "ema", "sigma"):
            stateful = True
    return rows


def agree(where, expected, actual):
    ok = expected is None and actual is None or (
        expected is not None and actual is not None and
        math.isclose(expected, actual, rel_tol=1e-10, abs_tol=1e-12))
    if not ok:
        expected = "нет значения" if expected is None else expected
        actual = "нет значения" if actual is None else actual
        raise ValueError(f"Расхождение {where}. Расчёт на ПК {expected}, получено {actual}")


def check_arm(buf, capture, values, events, expected):
    """Use a virtual card and the installed captureInputs, eventInputs and
    runModule. The public replay has no dependency on Unicorn without --arm.
    """
    from plus.paths import INPUTS
    lib = str(INPUTS / "pylib")
    if lib not in sys.path:
        sys.path.insert(0, lib)
    from plus.armtest import SYS
    from plus.module_arm import STATE, VECTOR, VirtualModule

    vm = VirtualModule(buf)
    t = vm.device
    h, n = capture.h, capture.h.samples
    t.w(SYS+0x20, "H", h.ydiv)
    t.w(SYS+0x279, "B", h.latched & 1)
    t.w(SYS+0x2b0, "II", n, n)
    t.w(SYS+0x538, "Q", h.mhz)
    t.w(SYS+0x550, "H", h.accepted or h.captured)
    t.w(SYS+0x590, "Q", h.division)
    t.w(SYS+0x7bc, "I", n)
    for k, row in enumerate(capture.first):
        t.w(SYS+0x3e+196*k, "B", int(row is not None))
        if row is None:
            continue
        address = 0x42c62af4 + 102000*k
        t.w(SYS+0x7b4+4*k, "I", address)
        t.w(SYS+0x1bc+168*k, "II", 6, h.unit)
        t.w(SYS+0x50+192*k, "Q", (h.gain1, h.gain2)[k])
        t.w(SYS+0x60+192*k, "i", (h.zero1, h.zero2)[k])
        t.w(SYS+0xe0+192*k, "I", 32)
        t.w(SYS+0xb60+40*k, "II", max(row), min(row))
        t.w(address, f"{n}H", *row)
    # Force the complete raw vector, even for a one-row program. Restore
    # the loaded module's own demand mask before running its bytecode.
    demand = t.r(STATE+28, "I")
    t.w(STATE+28, "I", 7)
    t.extension("captureInputs", n)
    t.w(STATE+28, "I", demand)
    t.extension("moduleInputs", VECTOR)
    if events:
        t.m.mem_write(VECTOR+0x1000, capture.dse1)
        t.extension("eventInputs", VECTOR, VECTOR+0x1000)
    inputs = values.copy()
    for i in (24, 25, 27, *range(32 if events else 40, len(mod.INPUTS))):
        key = mod.INPUTS[i]
        value = t.r(VECTOR+8*i, "d")
        inputs[key] = None if math.isnan(value) else value
        agree(f"ARM, {key}", values[key], inputs[key])
    for i, (host, value) in enumerate(zip(expected, vm.frame(inputs)), 1):
        agree(f"ARM, строка {i}", host, value)


def compare_report(capture, module, outputs):
    r, h = capture.module, capture.h
    result = dict(frame=r["frame"], crc=f'{r["crc"]:08x}', active=r["active"], checked_rows=[])
    if not h.state & 1:
        reason = "DSE1 содержит исторический кадр"
    elif r["status"] != 1 or not r["active"] or not r["updates"]:
        reason = "Нет действующего результата DME1"
    elif r["crc"] != module["crc"]:
        reason = "DME1 относится к другому модулю"
    elif r["frame"] != h.frame:
        reason = "Номер кадра DME1 отличается от DSE1"
    else:
        reason = None
        check(r["name"] == module["name"] and len(r["outputs"]) == len(outputs),
              "Расхождение DME1. При одинаковой CRC32 различаются имя или число строк")
        for i, (row, actual) in enumerate(zip(outputs, r["outputs"]), 1):
            check(all(actual[k] == row[k] for k in ("label", "unit", "digits")),
                  f"Расхождение DME1. Неверное описание строки {i}")
            if row["stateful"] or row["unknown_inputs"] or row["value"] is actual["value"] is None:
                continue
            agree(f"DME1, кадр {h.frame}, строка {i} ({row['label']})", row["value"], actual["value"])
            result["checked_rows"].append(i)
        if not result["checked_rows"]:
            reason = "Нет доступных строк без зависимости от истории"
    count = len(result["checked_rows"])
    return result | dict(status="matched" if count == len(outputs) else "partial" if count else "skipped",
                         reason=reason)


def replay(buf, path, arm=False):
    model = mod.Simulation(buf)
    module = model.module
    with Path(path).open("rb") as f:
        capture = decode_capture(f.read(MAX_BYTES+1))
    h = capture.h
    inputs, unknown, reason = inputs_for(capture, module)
    values = model.frame(inputs)
    if arm:
        check_arm(buf, capture, inputs, not reason, values)
    outputs = []
    for field, value, (used, stateful) in zip(module["outputs"], values, dependencies(module)):
        missing = sorted(used & unknown)
        # An absent field in the archive is unknown. A clipped input or
        # zero-variance correlation is a known missing value for valid().
        outputs.append(field | dict(value=None if missing else value, stateful=stateful, unknown_inputs=missing))
    source = dict(format="FSE2", synthetic=capture.synthetic, frame=h.frame, sequence=h.sequence,
                  segment=1, best_segment=h.best+1 if h.best != 255 else None,
                  saved_frame=h.saved_frame if h.saved_seq else None, saved_sequence=h.saved_seq or None,
                  saved_segment=h.saved_index+1 if h.saved_seq else None,
                  active=bool(h.state & 1), watch=mod.WATCH[h.mode], channel=h.channel+1, threshold_ns=h.limit)
    return dict(name=module["name"], crc=f'{module["crc"]:08x}', watch=module["watch"],
                threshold_ns=module["threshold_ns"], arm=arm, source=source,
                inputs=inputs, unknown_inputs=sorted(unknown), event_skip_reason=reason,
                state_reset=True, outputs=outputs, dme1=compare_report(capture, module, outputs))
