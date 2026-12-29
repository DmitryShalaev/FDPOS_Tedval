"""Line-oriented DPOS350P FDSS and Bode bridge for the Node CLI on Windows.

The default session can inspect the instrument, capture LCD frames and read
the last native sweep. Only --drive permits a new internal-generator sweep.
"""

import argparse
import base64
import ctypes as c
import json
import signal
import struct
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass

from plus import meter_winusb as meter


FRAME = 1022 * 600 * 2
BLOCK = 4096
INFO, BEGIN, POLL, READ, END, BULK, RLE, META, TIMING, CLOCK = range(0x40, 0x4A)
OPEN, MV, WAIT, HIGH, START, STATUS, NEXT, STOP, CH1, CH2, TABLE, ROWS, CAPS, OFFSET = range(0x50, 0x5E)
IDLE, POSTED, WAITING, AVAILABLE, STOPPING, FAILED = range(6)


def require(ok, message="Неверный запрос к DPOS350P."):
    if not ok:
        raise ValueError(message)


@contextmanager
def bench_session():
    """Reserve this CLI's one supported scope until WinUSB is closed.

    Two clients could both see IDLE before START. Even a second FDSS BEGIN
    would evict the other client's frame. Use a kernel object, never a lock
    file that can survive a crash. Other clients still need the DPB7 checks.
    """
    if sys.platform != "win32":
        raise OSError("Для доступа к DPOS350P нужен WinUSB в Windows.")
    kernel = c.WinDLL("kernel32", use_last_error=True, winmode=0x800)
    create, close = kernel.CreateMutexW, kernel.CloseHandle
    create.argtypes, create.restype = [c.c_void_p, c.c_int, c.c_wchar_p], c.c_void_p
    close.argtypes, close.restype = [c.c_void_p], c.c_int
    c.set_last_error(0)
    handle = create(None, False, r"Local\FDPOS_Tedval_DPOS350P_Bench")
    meter.check(handle)
    try:
        # Creation is atomic. Existence alone reserves the slot, so we never
        # wait for or acquire ownership of a different process's mutex.
        if c.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            raise OSError("Другая команда scope-bench уже работает. Дождитесь её завершения.")
        yield
    finally:
        close(handle)


@dataclass(frozen=True)
class Drive:
    mv: int
    offset: int
    low: int
    high: int

    def __post_init__(self):
        require(all(type(x) is int for x in (self.mv, self.offset, self.low, self.high)))
        require(10 <= self.low <= self.high <= 30_000_000, "Диапазон GEN от 10 до 30 000 000 Гц.")
        self.limits(2500, 5000)

    def limits(self, max_dc, max_mv):
        require(10 <= self.mv <= max_mv, "Размах GEN вне доступного диапазона.")
        limit = min(max_dc, 3000 - (self.mv + 1) // 2)
        require(abs(self.offset) <= limit, f"При этом размахе GEN допускает смещение до ±{limit} мВ.")


@dataclass(frozen=True)
class External:
    """Single-frequency input. No amplitude or offset accepted from the client."""
    low: int
    mv = offset = 0

    @property
    def high(self):
        return self.low

    def __post_init__(self):
        require(type(self.low) is int and 10 <= self.low <= 30_000_000,
                "Частота входа от 10 до 30 000 000 Гц.")


def segment_request(value, size):
    """Only passive T10 report, preview and data blocks. No commands."""
    return ((value,size) in ((2,144),(3,896),(4,1072),(5,80)) or
            0x100 <= value < 0x118 and size == 1072 or
            size == BLOCK and (0x200 <= value < 0x263 or 0x300 <= value < 0x332))


class Segments:
    """Bound subsequent requests to the immutable DSE1 page just read.

    Studio independently checks all flags, CRC, preview contents, Q6 bounds
    and measured intervals when assembling the file.
    """
    def __init__(self, send):
        self.send = send
        self.header = None

    def request(self, value, size):
        require(segment_request(value, size))
        if value == 3:
            self.header = None
            h = self.send(0x60, value, size)
            require(h[:4] == b"DSE1" and h[66] <= 3 and h[69] <= h[68] <= 24 and
                    (not h[69] or 256 <= struct.unpack_from("<I", h, 40)[0] <= 51000),
                    "Неверная сводка сегментов DSE1.")
            self.header = h
            return h
        if value in (2, 5):
            data = self.send(0x60, value, size)
            require(data[:4] == (b"DME1" if value == 2 else b"DHC3"))
            return data
        h = self.header
        require(h and h[67] & 4 and h[69], "Сначала запросите кадр DSE1.")
        saved = value == 4 or value >= 0x300
        stamp = h[112:120] if saved else h[4:12]
        require(stamp[:4] != bytes(4))
        invalid = struct.unpack_from("<I", h, 100)[0]
        if size == 1072:
            index = h[124] if saved else value - 0x100
            require(index < (h[68] if saved else h[69]) and (saved or not (invalid >> index) & 1))
            data = self.send(0x60, value, size)
            require(data[:12] == b"DTR1" + stamp, "Изменился кадр предпросмотра DTR1.")
            return data
        require(not invalid and h[66] and (not saved or stamp != h[4:12]))
        bank = struct.unpack_from("<I", h, 40)[0] * h[66].bit_count()
        words = bank if saved else bank * h[69]
        offset = 2040 * (value & 255)
        require(bank <= 102000 and offset < words <= 201000)
        n = min(2040, words-offset)
        data = self.send(0x60, value, size)
        require(data[:16] == b"DBC1" + stamp + struct.pack("<HH", value, n) and
                not any(data[16+2*n:]), "Изменился номер или размер блока DBC1.")
        return data


class WinUSB:
    """Use only the handle already verified by meter.connect, with separate bindings."""

    def __init__(self, device):
        ep = device.ep
        self.handle = ep.handle
        config = ep.descriptor(2)
        require(config in (meter.CONFIG + b"\x40\0\0", meter.CONFIG + b"\0\x02\0"),
                "Конфигурация DPOS350P изменилась.")
        self.hello = ["DPOS350P Screen Snapshot", meter.DEVICE.hex(), config.hex(), meter.FDSS.hex()]
        usb = c.WinDLL("winusb", use_last_error=True, winmode=0x800)
        p, d, b = c.c_void_p, c.c_uint32, c.c_ubyte
        self.control = usb.WinUsb_ControlTransfer
        self.control.argtypes = [p, c.c_uint64, p, d, p, p]
        self.read = usb.WinUsb_ReadPipe
        self.read.argtypes = [p, b, p, d, p, p]
        policy = usb.WinUsb_SetPipePolicy
        policy.argtypes = [p, b, d, d, p]
        timeout = d(3500)
        meter.check(policy(self.handle, 0x81, 3, c.sizeof(timeout), c.byref(timeout)))

    def __call__(self, code, value, size):
        require((code == -1 and value == 0 and 1 <= size <= FRAME) or
                (code, value, size) == (0x60, 0, meter.DPA9.size) or
                (code == 0x60 and segment_request(value, size)) or
                ((INFO <= code <= CLOCK or OPEN <= code <= OFFSET)
                 and 0 <= value <= 65535 and 1 <= size <= BLOCK))
        buf, n = c.create_string_buffer(size), c.c_uint32()
        if code == -1:
            meter.check(self.read(self.handle, 0x81, buf, size, c.byref(n), None))
        else:
            packet = 0xC1 | code << 8 | value << 16 | size << 48
            meter.check(self.control(self.handle, packet, buf, size, c.byref(n), None))
        if n.value != size:
            raise OSError(f"Неполный ответ USB {n.value}/{size}.")
        return buf.raw


def chunk(value, size, token, length, bits=8):
    offset = (value & ((1 << bits) - 1)) * BLOCK
    require(token and value >> bits == token and offset < length
            and size == min(BLOCK, length - offset), "Неверный номер или размер блока.")


class Display:
    def __init__(self, send):
        self.send = send
        self.token = 0

    def request(self, code, value, size):
        if code == -1:
            require(self.token and self.bulk == 1 and not value and size == self.length)
            self.bulk = 2
            return self.send(code, value, size)
        if code in (INFO, CLOCK):
            require(not value and size == (16 if code == INFO else 8))
            data = self.send(code, value, size)
            require(code != INFO or data == meter.FDSS, "Неверный ответ FDSS.")
            return data
        if code in (BEGIN, RLE):
            require(not self.token and value in (0, 1) and size == 4)
            data = self.send(code, value, size)
            require(1 <= data[0] <= 127 and data[1] in (1, 2), "Прибор не принял запрос кадра.")
            self.token, self.ready = data[0], data[1] == 2
            self.rle, self.length, self.bulk = code == RLE, 0 if code == RLE else FRAME, 0
            return data
        require(self.token, "Нет собственного запроса кадра.")
        if code == READ:
            require(self.ready and not self.rle and not self.bulk)
            chunk(value, size, self.token, FRAME, 9)
            return self.send(code, value, size)
        lengths = {POLL: 4, END: 4, BULK: 4, META: 8, TIMING: 16}
        require(value == self.token and size == lengths.get(code))
        require(code in (POLL, END) or self.ready)
        if code == BULK:
            require(not self.bulk and self.length)
        if code == META:
            require(self.rle and not self.bulk)
        data = self.send(code, value, size)
        require(data[0] == self.token, "Изменился номер кадра FDSS.")
        if code == END:
            require(data[1] == 0)
            self.token = 0
        elif code == POLL:
            require(data[1] in (1, 2))
            self.ready = data[1] == 2
        elif code == BULK:
            require(data[1] == 2)
            self.bulk = 1
        elif code == META:
            _, codec, reserved, length = struct.unpack("<BBHI", data)
            require(not reserved and ((codec == 0 and length == FRAME)
                    or (codec == 1 and 0 < length < FRAME)), "Неверная длина кадра FDSS.")
            self.length = length
        elif code == TIMING:
            require(data[2:4] == b"\0\0" and (data[1] & 1 or data[4:8] == bytes(4)))
        return data

    def close(self):
        if self.token:
            try:
                self.request(END, self.token, 4)
            except OSError:
                # Retry only if the device still acknowledges our exact
                # pending/ready frame. Never start a new capture to clear it.
                self.request(POLL, self.token, 4)
                self.request(END, self.token, 4)


@dataclass(frozen=True)
class Status:
    raw: bytes
    phase: int
    token: int
    hz: int
    mv: int
    wait: int

    @property
    def key(self):
        return self.token, self.hz, self.mv, self.wait

    @classmethod
    def parse(cls, raw):
        magic, phase, error, token, external, hz, mv, wait = struct.unpack_from("<4s4BIHH", raw)
        require(magic == b"DPB7" and phase <= FAILED and error <= 8
                and bool(error) == (phase == FAILED) and external == int(not mv),
                "Неверный ответ Боде DPB7.")
        if token:
            require(10 <= hz <= 30_000_000
                    and (not mv or 10 <= mv <= 5000) and wait <= 60000,
                    "Прибор вернул неверные параметры захвата.")
        else:
            require(phase in (IDLE, FAILED) and not (hz or mv or wait))
        return cls(raw, phase, token, hz, mv, wait)


class Bode:
    def __init__(self, send, drive, clock=time.monotonic, sleep=time.sleep):
        self.send, self.drive, self.clock, self.sleep = send, drive, clock, sleep
        self.table_id = self.table_size = 0
        self.raw_samples = False
        self.clear()

    def clear(self):
        self.owned = set()
        self.draft = None
        self.available = 0
        self.length = 0

    def status(self, code=OPEN, value=0):
        return Status.parse(self.send(code, value, 64))

    def passive(self):
        # OPEN is passive. STATUS and channel reads extend the firmware lease.
        current = self.status()
        if ((self.owned and current.key not in self.owned
             and not (current.phase == IDLE and self.draft == current.key))
                or (not self.owned and self.draft and current.key != self.draft)
                or (current.phase == IDLE and not self.draft)):
            self.clear()
        if current.phase != AVAILABLE:
            self.available = 0
        return current

    def probe(self):
        current = self.passive()
        if current.phase not in (IDLE, FAILED) and current.key not in self.owned:
            self.clear()
            raise ValueError("На приборе активен чужой сеанс Боде. Команда не отправлена.")
        return current

    def limits(self):
        raw = self.send(CAPS, 0, 8)
        magic, dc, mv = struct.unpack("<4sHH", raw)
        require(magic == b"DPC8" and dc <= 2500 and 10 <= mv <= 5000,
                "Не удалось подтвердить пределы GEN.")
        if isinstance(self.drive, Drive):
            self.drive.limits(dc, mv)
        return raw

    def capture(self, code, value, old, hz, wait):
        # Register the candidate *before* START. A dropped reply does not
        # imply that the device failed to commit the new point. Retain the
        # preceding ticket too until we know which one the firmware owns.
        expected = (old.token % 255 + 1, hz, self.drive.mv, wait)
        self.owned.add(expected)
        self.available = 0
        posted = self.status(code, value)
        require(posted.key == expected and posted.phase in (POSTED, WAITING, AVAILABLE),
                "Прибор не подтвердил точку Боде.")
        self.owned = {expected}
        self.draft = None
        return self.observe(posted)

    def observe(self, state):
        require(state.key in self.owned, "Изменился сеанс Боде.")
        self.available = 0
        if state.phase == AVAILABLE:
            start, n, step = struct.unpack_from("<III", state.raw, 20)
            # The raw response contains consecutive samples and the LCD
            # stride in +28. Compact transfers replace it by the box length.
            count = n if self.raw_samples else n * step
            require(n >= 16 and 1 <= step <= 50 and start + count <= 201000,
                    "Неверные границы буфера АЦП.")
            self.available, self.length = state.token, 2 * n
        return state.raw

    def stage(self, code, value):
        if isinstance(self.drive, External):
            require(code != OFFSET and (code != MV or value == 0),
                    "При внешнем входе управление GEN запрещено.")
        if code == MV:
            require(self.draft is None and value == self.drive.mv, "Размах не совпадает с --drive.")
            current = self.probe()
            require(current.phase in (IDLE, AVAILABLE), "Прибор не готов к новой точке.")
            self.limits()
            self.draft = current.key
            self.when = self.clock()
            self.next = OFFSET
        else:
            require(self.draft and self.clock() - self.when < 2, "Истёк срок настройки Боде.")
            require(code == self.next or
                    (code == WAIT and self.next == OFFSET and self.drive.offset == 0),
                    "Нарушена последовательность настройки Боде.")
            current = self.probe()
            require(current.key == self.draft and current.phase in (IDLE, AVAILABLE),
                    "Сеанс Боде изменился при настройке.")
            if code == OFFSET:
                require(value == self.drive.offset & 65535, "Смещение не совпадает с --drive.")
                self.next = WAIT
            elif code == WAIT:
                require(value <= 60000, "Ожидание должно быть в пределах 0–60000 мс.")
                self.wait, self.next = value, HIGH
            elif code == HIGH:
                self.raw_samples = isinstance(self.drive, External) and not value & 0x8000
                self.upper = (value & 0x7FFF) << 16
                require(self.upper <= self.drive.high and self.upper + 65535 >= self.drive.low,
                        "Частота вне диапазона --drive.")
                self.next = START
            elif code == START:
                hz = self.upper | value
                require(self.drive.low <= hz <= self.drive.high, "Частота вне диапазона --drive.")
                return self.capture(START, value, current, hz, self.wait)
        result = self.status(code, value)
        require(result.key == self.draft and result.phase in (IDLE, AVAILABLE),
                "Сеанс Боде изменился при настройке.")
        if code == OFFSET:
            require(struct.unpack_from("<h", result.raw, 16)[0] == self.drive.offset,
                    "Прибор не подтвердил смещение GEN.")
        return result.raw

    def stop(self):
        current = self.probe()
        self.available = 0
        if current.phase == IDLE and not self.draft:
            self.clear()
            return current
        if current.phase == STOPPING:
            return current
        # FAILED is already inactive. An explicit drive client may clear
        # this latched error so its next OPEN can start a fresh session.
        if current.phase == IDLE:
            require(current.key == self.draft, "Подготовка была отменена на приборе.")
        stopped = self.status(STOP)
        require(stopped.phase in (IDLE, STOPPING) and stopped.key == current.key,
                "Прибор не подтвердил команду STOP.")
        if stopped.phase == IDLE:
            self.clear()
        return stopped

    def close(self):
        if not self.owned and not self.draft:
            return
        deadline = self.clock() + 3.0
        current, retried = None, False
        while True:
            try:
                # stop() begins with a passive OPEN. If the previous STOP
                # committed but its reply was lost, never blindly send it again.
                current = self.stop() if current is None or current.phase == FAILED else self.probe()
            except OSError as exc:
                if retried or self.clock() >= deadline:
                    raise OSError(f"Остановка не подтверждена. Проверьте GEN на приборе. {exc}") from exc
                current, retried = None, True
            else:
                if current.phase == IDLE:
                    self.clear()
                    return
            require(self.clock() < deadline, "Не дождался остановки. Проверьте GEN на приборе.")
            self.sleep(0.03)

    def request(self, code, value, size):
        if code == TABLE:
            require(value == 0 and size == 24)
            self.table_id = self.table_size = 0
            data = self.send(code, value, size)
            magic, token, n, low, high, _ = struct.unpack("<4s5I", data)
            require(magic == b"DBT7" and (not token or
                    (token <= 255 and 2 <= n <= 501 and 10 <= low <= high <= 50_000_000)),
                    "Неверная таблица DBT7.")
            self.table_id, self.table_size = token, n * 12
            return data
        if code == ROWS:
            chunk(value, size, self.table_id, self.table_size)
            return self.send(code, value, size)
        if code == CAPS:
            require(value == 0 and size == 8)
            return self.limits()
        if code == OPEN:
            require(value == 0 and size == 64)
            return self.passive().raw
        require(self.drive is not None, "Для съёма Боде необходим --drive или --external.")
        if code in (CH1, CH2):
            chunk(value, size, self.available, self.length)
            return self.send(code, value, size)
        require(size == 64)
        if code == STOP:
            require(value == 0)
            return self.stop().raw
        if code in (MV, OFFSET, WAIT, HIGH, START):
            return self.stage(code, value)
        require(self.owned and not self.draft and any(value == key[0] for key in self.owned),
                "Нет собственного токена Боде.")
        if code == STATUS:
            return self.observe(self.status(code, value))
        require(code == NEXT and self.available == value)
        previous = self.probe()
        require(previous.phase == AVAILABLE and previous.token == value)
        return self.capture(NEXT, value, previous, previous.hz, previous.wait)


class Bridge:
    def __init__(self, wire, drive=None, *, segments=False, **timing):
        require(not segments or drive is None)
        self.segments = Segments(self.send) if segments else None
        self.wire = wire
        self.display = Display(self.send)
        self.bode = Bode(self.send, drive, **timing)

    def send(self, code, value, size):
        data = self.wire(code, value, size)
        require(isinstance(data, bytes) and len(data) == size, "Неполный ответ USB.")
        return data

    def request(self, triple):
        require(type(triple) is list and len(triple) == 3 and all(type(x) is int for x in triple))
        code, value, size = triple
        require(0 <= value <= 65535 and 0 < size <= (FRAME if code == -1 else BLOCK))
        if code == -1 or INFO <= code <= CLOCK:
            return self.display.request(code, value, size)
        if self.segments is not None:
            require(code == 0x60 and not self.display.token)
            return self.segments.request(value, size)
        if code == 0x60:
            # DPA9 is a passive read between FDSS frames, never a DPW9 or a command.
            require(not self.display.token and self.bode.drive is None and
                    value == 0 and size == meter.DPA9.size)
            data = self.send(code, value, size)
            meter.decode_trigger(data)
            return data
        require(OPEN <= code <= OFFSET)
        return self.bode.request(code, value, size)

    def close(self):
        errors = []
        for owner in (self.bode, self.display):
            try:
                owner.close()
            except (OSError, ValueError) as exc:
                errors.append(exc)
        if len(errors) == 1:
            raise errors[0]
        if errors:
            raise OSError(" ".join(map(str, errors))) from errors[0]


def serve(bridge, source, output):
    cleanup_failed = False
    try:
        print(json.dumps(bridge.wire.hello), file=output, flush=True)
        for line in source:
            try:
                require(len(line) <= 128, "Слишком длинная команда.")
                reply = bridge.request(json.loads(line))
                response = base64.b64encode(reply).decode("ascii")
            except (ValueError, OSError) as exc:
                response = "!" + " ".join(str(exc).splitlines())
                try:
                    bridge.close()
                except (ValueError, OSError) as cleanup:
                    cleanup_failed = True
                    response += " " + " ".join(str(cleanup).splitlines())
                    print(response, file=output, flush=True)
                    raise
            print(response, file=output, flush=True)
    finally:
        if not cleanup_failed:
            bridge.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--segments", action="store_true", help="Read T10 FPGA segments without rearming.")
    mode.add_argument("--external", type=int, metavar="INPUT_HZ")
    mode.add_argument("--drive", nargs=4, type=int,
                        metavar=("VPP_MV", "OFFSET_MV", "MIN_HZ", "MAX_HZ"))
    args = parser.parse_args(argv)
    try:
        drive = Drive(*args.drive) if args.drive else None
        if args.external is not None:
            drive = External(args.external)
        with bench_session(), meter.connect() as device:
            serve(Bridge(WinUSB(device), drive, segments=args.segments), sys.stdin, sys.stdout)
    except (OSError, ValueError) as exc:
        print("!" + " ".join(str(exc).splitlines()), file=sys.stderr, flush=True)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    if not sys.stdin.isatty():
        # A Windows console can deliver Ctrl+C to both processes. Node owns
        # cancellation; keep this pipe alive long enough to finish STOP/END.
        signal.signal(signal.SIGINT, signal.SIG_IGN)
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    sys.exit(main())
