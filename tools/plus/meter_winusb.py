"""Restricted Windows EP0 transport for DMT9 and read-only DPA9 reports."""

import ctypes as c
import math
import os
import struct
import time
import uuid
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass


GUID = "{3d5acf8a-595d-48bf-95b0-bd528dc3f14f}"
PATH_PREFIX = r"\\?\usb#vid_1209&pid_0001#"
DEVICE = bytes.fromhex("12 01 10 02 00 00 00 40 09 12 01 00 02 01 01 02 00 01")
CONFIG = bytes.fromhex("09 02 19 00 01 01 00 80 32 09 04 00 00 01 ff 46 01 00 07 05 81 02")
FDSS = struct.pack("<4sBBHHHI", b"FDSS", 4, 1, 1022, 600, 4096, 1022 * 600 * 2)
DMT9 = struct.Struct("<4s4I8BI16d")
DPA9 = struct.Struct("<4s7I")
COMMANDS = ("open", "close")


def select_path(paths):
    found = []
    for path in paths:
        key = path.lower()
        if key.startswith(PATH_PREFIX) and key.endswith("#" + GUID):
            instance = key[len(PATH_PREFIX):-len(GUID) - 1]
            if instance and not any(ch in instance for ch in "#/\\"):
                found.append(path)
    if len(found) != 1:
        raise OSError(f"Нужно одно подключение DPOS350P в режиме трансляции. Найдено {len(found)}.")
    return found[0]


def setup(code, value):
    # WINUSB_SETUP_PACKET by value. Device-to-host only, interface zero.
    if type(code) is not int or type(value) is not int:
        raise ValueError("Недопустимый запрос вольтметра.")
    if code == 0x40 and value == 0:
        length = len(FDSS)
    elif code == 0x5E and value == 0:
        length = DMT9.size
    elif code == 0x5F and value in (1, 2):
        length = 4
    elif code == 0x60 and value == 0:
        length = DPA9.size
    elif code == 0x60 and value == 2:
        length = 144  # DME1 module telemetry (read only)
    else:
        raise ValueError("Недопустимый запрос вольтметра.")
    return 0xC1 | code << 8 | value << 16 | length << 48, length


def check(ok):
    if not ok:
        raise c.WinError(c.get_last_error())


class Endpoint:
    def __init__(self, handle, descriptor, control):
        self.handle = handle
        self._descriptor = descriptor
        self._control = control

    def descriptor(self, kind, index=0):
        buf, n = c.create_string_buffer(256), c.c_uint32()
        lang = 0x409 if kind == 3 else 0
        check(self._descriptor(self.handle, kind, index, lang, buf, len(buf), c.byref(n)))
        return buf.raw[:n.value]

    def request(self, code, value=0):
        packet, size = setup(code, value)
        buf, n = c.create_string_buffer(size), c.c_uint32()
        check(self._control(self.handle, packet, buf, size, c.byref(n), None))
        if n.value != size:
            raise OSError(f"Ответ USB 0x{code:02X} содержит {n.value} из {size} байт.")
        return buf.raw


@contextmanager
def connect():
    if os.name != "nt":
        raise OSError("Для доступа к DPOS350P нужен WinUSB в Windows.")

    def library(name):
        return c.WinDLL(name, use_last_error=True, winmode=0x800)  # System32

    def bind(lib, name, args, result=c.c_int):
        fn = getattr(lib, name)
        fn.argtypes, fn.restype = args, result
        return fn

    cfg, kernel, usb = (library(name) for name in ("cfgmgr32", "kernel32", "winusb"))
    ptr, dword, byte = c.c_void_p, c.c_uint32, c.c_ubyte
    get_size = bind(cfg, "CM_Get_Device_Interface_List_SizeW", [ptr, ptr, ptr, dword], dword)
    get_list = bind(cfg, "CM_Get_Device_Interface_ListW", [ptr, ptr, ptr, dword, dword], dword)
    create = bind(kernel, "CreateFileW", [c.c_wchar_p, dword, dword, ptr, dword, dword, ptr], ptr)
    close = bind(kernel, "CloseHandle", [ptr])
    initialize = bind(usb, "WinUsb_Initialize", [ptr, ptr])
    free = bind(usb, "WinUsb_Free", [ptr])
    policy = bind(usb, "WinUsb_SetPipePolicy", [ptr, byte, dword, dword, ptr])
    descriptor = bind(usb, "WinUsb_GetDescriptor", [ptr, byte, byte, c.c_uint16, ptr, dword, ptr])
    control = bind(usb, "WinUsb_ControlTransfer", [ptr, c.c_uint64, ptr, dword, ptr, ptr])
    guid = c.create_string_buffer(uuid.UUID(GUID).bytes_le)
    size = dword()
    if get_size(c.byref(size), guid, None, 0) or not size.value:
        raise OSError("Windows не сообщила размер списка интерфейсов DPOS350P.")
    buf = c.create_unicode_buffer(size.value)
    if get_list(guid, None, buf, size.value, 0):
        raise OSError("Список USB-устройств изменился. Повторите status.")
    path = select_path(buf[:].split("\0"))
    with ExitStack() as stack:
        # OPEN_EXISTING, FILE_FLAG_OVERLAPPED as required by WinUSB.
        file = create(path, 0xC0000000, 3, None, 3, 0x40000080, None)
        check(file != ptr(-1).value and file)
        stack.callback(close, file)
        interface = ptr()
        check(initialize(file, c.byref(interface)))
        stack.callback(free, interface)
        timeout = dword(1500)
        check(policy(interface, 0, 3, c.sizeof(timeout), c.byref(timeout)))
        yield Meter(Endpoint(interface, descriptor, control))


@dataclass(frozen=True)
class Channel:
    frame: int
    state: int
    coupling: str
    dc: float
    rms: float
    ac: float
    vpp: float
    minimum: float | None
    maximum: float | None
    hz: float | None
    reference: float | None
    hz_undersampled: bool = False

    def displayed(self, value):
        return value if value is None or self.reference is None else value - self.reference


@dataclass(frozen=True)
class Report:
    tick: int
    acquisition: int
    battery: int
    mode: int
    flags: int
    command: int
    channels: tuple[Channel, Channel]

    @property
    def delta(self):
        a, b = self.channels
        if a.state != 1 or b.state != 1 or a.frame != b.frame:
            return None
        if self.flags & 4 and (a.reference is None or b.reference is None):
            return None
        return a.displayed(a.dc) - b.displayed(b.dc)


@dataclass(frozen=True)
class TriggerReport:
    sequence: int
    time_ms: int
    requested: int
    captured: int
    triggered: int
    displayed: int
    window_us: int


def decode_trigger(data) -> TriggerReport | None:
    if not isinstance(data, (bytes, bytearray, memoryview)) or len(data) != DPA9.size or data[:4] != b"DPA9":
        raise ValueError("Нет корректного отчёта DPA9. Нужна Plus T9a или новее с поддержкой trigger.")
    _, *words = DPA9.unpack(data)
    if not any(words):
        return None  # The scope has no recent multi-segment Auto capture.
    r = TriggerReport(*words)
    # The T9a timebase tables request at most 24 segments per frame. A
    # free-running Auto frame may be displayed without any trigger hit.
    if (not r.sequence or not 2 <= r.requested <= 24 or not 1 <= r.captured <= r.requested
            or r.triggered > r.captured or r.displayed != (r.triggered or r.captured) or not r.window_us):
        raise ValueError("Противоречивые счётчики или окно Auto в отчёте DPA9.")
    return r


def decode(data):
    if len(data) != DMT9.size or data[:4] != b"DMT9":
        raise ValueError("Нет корректного отчёта DMT9. Проверьте версию Plus T9.")
    _, tick, f1, f2, battery, mode, flags, s1, s2, a1, a2, reserved, cmd, seq, *values = DMT9.unpack(data)
    # T9a sends zero at byte 26. Original T9 reports may contain 1 or 2
    # and acknowledgements for legacy operations 3..5. Never emit those.
    if mode > 2 or reserved > 2 or (not mode and (s1 or s2)) or (mode and flags & 64):
        raise ValueError("Неизвестное состояние вольтметра.")
    if cmd and ((cmd & 0x3F) not in range(1, 6) or cmd & 0xC0 == 0xC0):
        raise ValueError("Неизвестный ответ в очереди DMT9.")
    if cmd & 0x3F > len(COMMANDS):
        cmd &= 0x80  # Keep a busy queue busy even on older firmware.
    channels = []
    for i, (frame, state, bits) in enumerate(((f1, s1, a1), (f2, s2, a2))):
        # R41 emits state 3 while a channel is outside its supported
        # acquisition format (e.g. zoom). The other channel remains valid.
        if state > 4 or bits & ~7 or (bits & 4 and not flags & 4):
            raise ValueError(f"Неизвестное состояние CH{i + 1}.")
        row = values[8 * i:8 * i + 8]
        if not all(math.isfinite(x) for x in row):
            raise ValueError(f"Некорректное число в отчёте CH{i + 1}.")
        dc, rms, ac, vpp, lo, hi, hz, ref = row
        if state == 1 and (min(rms, ac, vpp) < 0 or (bits & 2 and lo > hi)):
            raise ValueError(f"Недопустимый диапазон измерений CH{i + 1}.")
        channels.append(Channel(frame, state, "AC" if bits & 1 else "DC", dc, rms, ac, vpp,
                                lo if bits & 2 else None, hi if bits & 2 else None,
                                hz if state == 1 and hz > 0 else None, ref if bits & 4 else None,
                                hz_undersampled=state == 1 and hz == -2.0))
    return Report(tick, seq, battery, mode, flags, cmd, tuple(channels))


def string_descriptor(text):
    raw = text.encode("utf-16-le")
    return bytes((len(raw) + 2, 3)) + raw


class Meter:
    def __init__(self, ep):
        # 1209:0001 is shared. Check the complete profile before vendor requests.
        if (ep.descriptor(1) != DEVICE
                or ep.descriptor(2) not in (CONFIG + b"\x40\0\0", CONFIG + b"\0\x02\0")
                or ep.descriptor(3, 1) != string_descriptor("FDPOS_Tedval")
                or ep.descriptor(3, 2) != string_descriptor("DPOS350P Screen Snapshot")):
            raise ValueError("Дескрипторы USB не соответствуют DPOS350P Screen Snapshot.")
        if ep.request(0x40) != FDSS:
            raise ValueError("Устройство не подтвердило профиль FDSS 4 для DPOS350P.")
        self.ep = ep

    def read(self):
        try:
            data = self.ep.request(0x5E)
        except OSError as exc:
            raise OSError(f"Нет ответа DMT9. Проверьте USB и прошивку Plus T9. {exc}") from exc
        return decode(data)

    def trigger(self) -> TriggerReport | None:
        try:
            data = self.ep.request(0x60)
        except OSError as exc:
            raise OSError(f"Нет ответа DPA9. Проверьте USB и поддержку trigger в Plus T9a или новее. {exc}") from exc
        return decode_trigger(data)

    def change(self, action, *, clock=time.monotonic, sleep=time.sleep):
        op = COMMANDS.index(action) + 1
        expected = 2 if op == 1 else 0
        current = self.read()
        if current.command & 0x80:
            raise ValueError("Прибор ещё выполняет другую команду. Повторите status.")
        if not current.mode and not current.flags & 64:
            raise ValueError("Закройте меню и вернитесь к осциллограмме на приборе.")
        if current.mode == expected:
            return current
        deadline = clock() + 3.0
        try:
            ack = self.ep.request(0x5F, op)
        except OSError as exc:
            raise OSError(f"Результат команды неизвестен. Проверьте status. {exc}") from exc
        if ack != bytes([op]) + b"AK9":
            raise ValueError("Прибор не подтвердил приём команды. Проверьте status.")
        while clock() < deadline:
            r = self.read()
            if r.command == (op | 0x40):
                raise ValueError("Прибор отклонил команду. Проверьте режим и повторите status.")
            if r.command not in (op | 0x80, op):
                raise ValueError("Изменилась очередь команд DMT9. Проверьте status.")
            # The IRQ acknowledges before the foreground republishes the mode.
            if r.command == op and r.mode == expected:
                return r
            sleep(0.05)
        raise TimeoutError("Не дождался подтверждения DMT9. Команда не повторялась. Проверьте status.")
