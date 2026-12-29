"""T8 WinUSB. Drive the installed EP0 interrupt, GUI poll and Bode callbacks."""

import math
import struct
from collections import namedtuple

from plus.armtest import B, BASE, DATA, SYS, TOUCH
from plus.extend import DISK, END, EXT, GATE, PC, loadpart
from plus.paths import OUT
from plus.pc_capture_test import FRAME, G, Scope

OPEN, AMPLITUDE, SETTLE, HIGH, START, STATUS, NEXT_FRAME, STOP, READ1, READ2, TABLE_INFO, TABLE_DATA = (
    range(0x50, 0x5C)
)
IDLE, POSTED, WAITING, AVAILABLE, STOPPING, FAILED = range(6)
LIMITS, OFFSET = 0x5C, 0x5D
FDSS = 0x42E68D1F
CONFIGURED = 0x400141DC
Status = namedtuple("Status", "magic phase error token external hz mv wait sequence start count "
                    "step rate gain1 gain2 zero1 zero2 ydiv q")


class Bus(Scope):
    def __init__(self, image, *, native_setup=False):
        super().__init__(image)
        code = image[DISK:DISK + END - EXT]
        pc, _ = loadpart("pc", PC)
        assert code[PC - EXT:PC - EXT + len(pc)] == pc
        self.m.mem_write(EXT, code)
        _, self.gate_symbols = loadpart("gate", GATE)
        self.w(self.gate_symbols["ready"], "I", 1)
        self.w(TOUCH + 24, "B", 5)
        self.w(TOUCH + 26, "B", 1)
        self.w(TOUCH + 30, "B", 5)
        self.w(FDSS, "B", 5)
        self.w(CONFIGURED, "B", 1)
        self.w(FRAME, "I", 0xFFFFFFFE)
        self.misc = []
        self.fake(0x133E8, lambda flags, *_: self.misc.append(flags))
        if not native_setup:
            self.fake(0x1394C, self.fallback)
        self.fake(0x6C798, self.stall)
        self.fake(0x6CD10, self.transmit)
        self.fake(0x6CD54, self.receive)
        self.fake(0x6CC3C, self.ack)
        self.fake(0x6CC48, self.ack)
        self.fake(0x6CC94, lambda *_: int(self.setup_pending))
        self.fake(0x6CCE0, lambda *_: 8)
        for pc in (0x6C5CC, 0x6C788, 0x6C85C, 0x6C974, 0x6C98C, 0x6711C):
            self.fake(pc, lambda *_: 0)

    def gate(self, name, *args):
        return self.call(self.gate_symbols[name] - BASE, *args)

    def poll(self):
        self.gate("poll")

    def fallback(self, ptr, size, *_):
        assert size == 8 and self.m.mem_read(ptr, 8) == self.setup
        self.result = "stock"

    def stall(self, *_):
        self.result = None

    def receive(self, fifo, size, ptr, _):
        assert self.setup_pending and fifo == 0x1C19000 and size == 8
        self.m.mem_write(ptr, self.setup)
        self.setup_pending = False

    def transmit(self, fifo, size, ptr, _):
        assert fifo == 0x1C19000 and 0 < size <= 64
        self.result.extend(self.m.mem_read(ptr, size))

    def ack(self, ep, last, *_):
        assert ep == 1
        self.last = last

    def request(self, opcode, value=0, length=64, *, kind=0xC1, index=0):
        self.setup = struct.pack("<BBHHH", kind, opcode, value, index, length)
        self.result = bytearray()
        self.setup_pending = True
        for _ in range(65):
            self.last = None
            self.call(0x6ADBC)
            assert not self.setup_pending
            if self.result is None or self.result == "stock":
                return self.result
            assert self.last in (0, 1)
            if self.last:
                assert len(self.result) == length
                return bytes(self.result)
        raise AssertionError("EP0 did not terminate")

    def status(self, opcode=OPEN, value=0):
        payload = self.request(opcode, value)
        assert payload, (opcode, value)
        s = Status(*struct.unpack("<IBBBBIHHIIIIQIIiiII", payload))
        assert s.magic == 0x37425044
        return s

    def start(self, hz=1000, mv=1000, wait=0, dc=0):
        self.status(AMPLITUDE, mv)
        if dc:
            self.status(OFFSET, dc & 65535)
        self.status(SETTLE, wait)
        self.status(HIGH, hz >> 16)
        s = self.status(START, hz & 65535)
        assert (s.phase, s.error, s.external, s.hz, s.mv, s.wait) == (
            POSTED, 0, int(not mv), hz, mv, wait
        )
        assert s.token
        return s.token

    def read(self, opcode, token, length):
        return b"".join(self.request(opcode, (token << 8) | (i // 4096), min(4096, length - i))
                        for i in range(0, length, 4096))


def routing(image):
    b = Bus(image)
    assert b.status().phase == IDLE
    for opts in ({"index": 1}, {"kind": 0xC0}, {"kind": 0x41}):
        assert b.request(OPEN, **opts) == "stock"
    for address, mode in ((b.gate_symbols["ready"], 1), (CONFIGURED, 1), (FDSS, 5)):
        b.w(address, "B", 0)
        assert b.request(OPEN) == "stock"
        b.w(address, "B", mode)
    for req in (0x4F, 0x61):
        assert b.request(req) == "stock"
    for req in ((OPEN, 0, 63), (OPEN, 1), (STATUS, 0), (NEXT_FRAME, 0),
                (SETTLE, 0), (AMPLITUDE, 9), (AMPLITUDE, 5001), (START, 1)):
        assert b.request(*req) is None
    b.status(AMPLITUDE, 5000)
    b.clock(2000)
    assert b.request(SETTLE) is None
    for hz in (9, 30_000_001):
        b.status(AMPLITUDE, 10)
        b.status(SETTLE, 60_000)
        b.status(HIGH, hz >> 16)
        assert b.request(START, hz & 65535) is None
    assert b.status().phase == IDLE
    b.start()
    assert b.status(STOP).phase == STOPPING
    b.poll()
    assert b.status().phase == IDLE
    b.restored(True)  # STOP before service has no hardware side effects


def native_setup(image):
    b = Bus(image, native_setup=True)
    b.m.mem_map(0x01C19000, 0x1000)
    fdss = struct.pack("<4sBBHHHI", b"FDSS", 4, 1, 1022, 600, 4096, 1022 * 600 * 2)
    assert b.request(9, 0, 0, kind=0) == b""  # SET_CONFIGURATION(0)
    assert b.request(OPEN) is None
    assert b.request(9, 1, 0, kind=0) == b""
    assert b.request(0x40, 0, 16) == fdss
    assert b.request(LIMITS, 0, 8) == struct.pack("<4sHH", b"DPC8", 2500, 5000)
    assert b.status().phase == IDLE
    b.start()
    b.poll()
    assert b.request(11, 0, 0, kind=1) == b""  # SET_INTERFACE(0)
    b.poll()
    s = b.status()
    assert (s.phase, s.error) == (FAILED, 7)
    b.restored()
    assert b.status(STOP).phase == IDLE
    assert b.request(0x40, 0, 16) == fdss


def offsets(image):
    b = Bus(image)
    for args in ((LIMITS, 1, 8), (LIMITS, 0, 7), (LIMITS, 0, 64),
                 (OFFSET, 0), (OFFSET, 500, 63), (OFFSET, 0xFFFF)):
        assert b.request(*args) is None
    for mv, dc in ((1000, -2501), (10, 2501), (1001, 2500), (5000, -501), (0, 1), (1000, -32768)):
        b.status(AMPLITUDE, mv)
        assert b.request(OFFSET, dc & 65535) is None
        assert b.request(SETTLE) is None
    b.status(AMPLITUDE, 1000)
    b.clock(2000)
    assert b.request(OFFSET, 200) is None
    b.status(AMPLITUDE, 1000)
    b.status(OFFSET, 400)
    assert b.request(OFFSET, 400) is None
    b.status(AMPLITUDE, 1000)
    b.status(SETTLE)
    assert b.request(OFFSET, 0) is None
    b.restored(True)

    for dc in (0, -500, 500):
        b.status(AMPLITUDE, 5000)
        old = b.status()
        echo = b.status(OFFSET, dc & 65535)
        assert echo.sequence & 65535 == dc & 65535
        assert b.status() == old  # OFFSET must never corrupt the last snapshot.
        b.status(SETTLE)
        b.status(HIGH)
        token = b.status(START, 1000).token
        b.poll()
        assert b.gen_dc[-1] == dc
        for _ in range(2):
            b.record()
            b.poll()
        assert b.status(STATUS, token).phase == AVAILABLE
        b.status(NEXT_FRAME, token)
        b.poll()
        b.record()
        b.poll()
        assert b.status().phase == AVAILABLE and b.r(G + 8, "i") == dc

    # A legacy point overrides a partially staged T8 request and uses 0 mV.
    b.status(AMPLITUDE, 500)
    b.status(OFFSET, 300)
    b.start()
    b.poll()
    assert b.gen_dc[-1] == 0
    b.status(STOP)
    b.poll()
    b.restored()
    assert b.gen_dc[-1] == 0 and b.r(G + 8, "i") == -345

    # Read actual runtime limits, then recheck them in the foreground
    # even if they changed between posting and programming the generator.
    b = Bus(image)
    b.w(G + 28, "ii", 3000, 1200)
    assert b.request(LIMITS, 0, 8) == struct.pack("<4sHH", b"DPC8", 1200, 3000)
    assert b.request(AMPLITUDE, 3001) is None
    b.status(AMPLITUDE, 3000)
    assert b.request(OFFSET, 1201) is None
    b.status(AMPLITUDE, 3000)
    b.status(OFFSET, 1200)
    b.status(SETTLE)
    b.status(HIGH)
    b.status(START, 1000)
    b.w(G + 40, "i", 2699)
    b.poll()
    assert b.status().error == 5
    b.restored(True)


def channels(image):
    b = Bus(image)
    token = b.start(1000, 500, 100)
    assert not b.programmed and not b.selectors
    b.poll()
    assert b.programmed == [(1000, 500, 2000)]
    assert b.request(READ1, token << 8, 4096) is None
    for expected in (WAITING, WAITING, AVAILABLE):
        b.record()
        b.poll()
        s = b.status(STATUS, token)
        assert s.phase == expected
    assert (s.sequence, s.start, s.count, s.step, s.rate, s.gain1, s.gain2,
            s.zero1, s.zero2, s.ydiv, s.q) == (
        1, 37, 23752, 25, 2_375_000_000, 1_000_000, 10_000_000, 251, 251, 63, 64
    )
    snapshots = [b.m.mem_read(DATA + 0x62250 * i + 2 * s.start, s.count * 2) for i in range(2)]
    assert snapshots[0] != snapshots[1]
    b.record(105, 117)  # the GUI has overwritten both live records
    b.poll()
    for req, expected in zip((READ1, READ2), snapshots):
        assert b.request(req, token << 8, 4095) is None
        assert b.request(req, (token << 8) | 255, 4096) is None
        assert b.read(req, token, s.count * 2) == expected
    assert b.request(NEXT_FRAME, token + 1) is None
    next_frame = b.status(NEXT_FRAME, token)
    assert next_frame.phase == POSTED and next_frame.token not in (0, token)
    assert b.request(STATUS, token) is None
    b.poll()
    assert b.status().phase == WAITING
    b.record(105, 117)
    b.poll()
    repeat = b.status(STATUS, next_frame.token)
    assert repeat.phase == AVAILABLE and repeat.sequence == s.sequence + 2
    assert len(b.programmed) == 1
    assert b.request(READ2, token << 8, 4096) is None
    assert b.request(READ2, repeat.token << 8, 4096) == b.m.mem_read(
        DATA + 0x62250 + 2 * repeat.start, 4096
    )

    token = b.start(30_000_000, 5000)
    b.poll()
    for _ in range(2):
        b.record()
        b.poll()
    s = b.status(STATUS, token)
    assert (s.phase, s.hz, s.count, s.step, s.rate) == (
        AVAILABLE, 30_000_000, 952, 1, 475_000_000_000
    )
    assert b.status(STOP).phase == STOPPING
    assert b.request(READ1, token << 8, 1904) is None
    b.poll()
    b.restored()
    assert b.status().phase == IDLE


def compact(image):
    b = Bus(image)
    for opcode, value in ((AMPLITUDE, 1000), (SETTLE, 0), (HIGH, 0x8000), (START, 1000)):
        token = b.status(opcode, value).token
    b.poll()
    for _ in range(2):
        b.record()
        b.poll()
    s = b.status(STATUS, token)
    assert (s.phase, s.step, s.count) == (AVAILABLE, 12, 1979)
    for req in (READ1, READ2):
        assert b.read(req, token, 3958) == struct.pack("<H", 251 * 64) * 1979
    # A single excursion on CH2 must survive compression, even though its
    # neighbours average to mid-scale. A repeat keeps the original ranges.
    token = b.status(NEXT_FRAME, token).token
    b.poll()
    b.record()
    b.w(DATA + 0x62250 + 2 * (s.start + 16), "H", 32192)
    b.w(DATA + 2 * (s.start + 23751), "H", 0)  # clipped residual after the final full group
    b.poll()
    assert b.status(STATUS, token).phase == AVAILABLE
    assert struct.unpack_from("<3H", b.read(READ2, token, 3958)) == (16064, 0, 16064)
    assert struct.unpack_from("<2H", b.read(READ1, token, 3958), 3954) == (16064, 0)
    b.status(STOP)
    b.poll()
    b.restored()
    print("1 kHz Q6 payload: 95008 -> 7916 bytes, 24 -> 2 control reads, clipping preserved")


def compact_alias(image):
    # The same geometry supports normal compact data and a tone that
    # would fold into the excitation bin if only block means were sent.
    b = Bus(image)
    hz, rate, count, group = 3900, 4750000, 23752, 12
    for opcode, value in ((AMPLITUDE, 1000), (SETTLE, 0), (HIGH, 0x8000), (START, hz)):
        token = b.status(opcode, value).token
    b.poll()

    def tone(f):
        return [round(16000 + 10000 * math.cos(math.tau * f * i / rate)) for i in range(count)]

    def packed(data):
        return struct.pack(f"<{len(data)}H", *data)

    def means(values):
        return [(sum(values[i:i + group]) + group // 2) // group
                for i in range(0, count - group + 1, group)]

    clean, high, low = tone(hz), tone(rate / group + hz), tone(rate / group - hz)
    mild = [x + round(0.15 * (y - 16000)) for x, y in zip(clean, high)]
    strong = [x + round(0.25 * (y - 16000)) for x, y in zip(clean, low)]
    # Individually below 4% AC power, together these two tones leave
    # only about 95.7% in the fundamental. The tail has no compact bin.
    mixed = [x + round(0.15 * (y + z - 32000)) for x, y, z in zip(clean, low, tone(3 * hz))]
    last = [16000 + round(0.02 * (x - 16000)) for x in clean]
    last[-1] = 31361
    b.record(waveform=lambda *_: packed(clean))
    b.poll()
    for i, (a, c, raw) in enumerate(((clean, clean, False), (high, clean, True),
                                     (clean, low, True), (mild, clean, False),
                                     (clean, strong, True), (clean, mixed, True),
                                     (mixed, clean, True), (clean, last, True),
                                     (clean, clean, False))):
        if i:
            token = b.status(NEXT_FRAME, token).token
            b.poll()
        b.record(waveform=lambda k, n: packed((a, c)[k]))
        b.poll()
        s = b.status(STATUS, token)
        assert s.phase == AVAILABLE and s.rate == rate * 1000
        assert (s.step, s.count) == ((1, count) if raw else (group, count // group))
        for data, op in ((a, READ1), (c, READ2)):
            assert b.read(op, token, s.count * 2) == packed(data if raw else means(data))
    b.status(STOP)
    b.poll()
    b.restored()
    print("Compact aliases on either channel return the original pair unchanged")


def cancel(image):
    _, panel = loadpart("panel", EXT)
    for name in ("page", "armed"):
        b = Bus(image)
        b.w(panel[name], "I", 1)
        b.start()
        b.poll()
        assert b.status().error == 2 and not b.programmed and not b.selectors

    b = Bus(image)
    _, pc = loadpart("pc", PC)
    # Simulate a reset IRQ while the native waveform builder is running.
    def interrupt(*args):
        b.program(*args)
        if b.r(b.gen_enabled, "I"):
            b.w(pc["cancel_reason"], "B", 7)
    b.fake(0x4ED18, interrupt)
    b.start()
    b.poll()
    assert b.status().error == 7 and 1 not in b.selectors
    b.restored()

    # A reset during a stock hardware lock must defer the zero waveform,
    # then apply it once, before the next ordinary scope command.
    b = Bus(image)
    b.fake(0x52098, lambda *_: 0)
    b.start(dc=850)
    b.poll()
    b.w(TOUCH + 23, "B", 1)
    b.gate("pc_misc", 1)
    b.poll()
    assert b.status().error == 7 and b.gen_dc[-1] == 850
    b.w(TOUCH + 23, "B", 0)
    b.poll()
    assert b.gen_dc == [850, 0]
    b.poll()
    assert b.gen_dc == [850, 0]
    b.restored()

    for reason, error in (("timer", 6), ("misc", 7), ("config", 7),
                          ("touch", 8), ("state", 2), ("capture", 3)):
        b = Bus(image)
        token = b.start(dc=-2000)
        b.poll()
        assert b.gen_dc[-1] == -2000
        if reason == "timer":
            b.clock(4999)
            b.poll()
            assert b.status().phase == WAITING
            b.clock(1)  # OPEN is not a keepalive
        elif reason == "misc":
            b.gate("pc_misc", 1)
            assert b.misc == [1]
        elif reason == "config":
            assert b.request(9, kind=0) == "stock"
        elif reason == "state":
            b.w(TOUCH + 30, "B", 6)
        elif reason == "touch":
            b.w(TOUCH + 13, "B", 1)
        else:
            b.clock(3000)
            assert b.status(STATUS, token).phase == WAITING
            b.clock(2001)
        b.poll()
        s = b.status()
        assert (s.phase, s.error) == (FAILED, error), (reason, s)
        b.restored()
        assert b.status(STOP).phase == IDLE

    b = Bus(image)
    token = b.start(10, 0)
    b.poll()
    for _ in range(2):
        b.record()
        b.poll()
    assert b.status(STATUS, token).phase == AVAILABLE
    b.clock(3999)
    assert b.request(READ2, token << 8, 4096)
    b.clock(4999)
    b.poll()
    assert b.status().phase == AVAILABLE
    b.clock(1)
    b.poll()
    assert b.status().error == 6
    b.restored(True)


def frozen_record(image):
    """The settings, physical samples and their scale are one STOP record."""
    from plus.pc_capture_test import DATA

    for mode, reason in ((0, "stop"), (1, "reset"), (2, "timeout"), (2, "normal")):
        b = Bus(image)
        # Reconfigure a real two-channel record before the PC borrows it.
        b.w(SYS + 0x3C, "B", 0)
        b.w(SYS + 0x3E, "B", 1)
        b.w(SYS + 0x27A, "B", mode)
        b.call(0x3BE50, 20)
        b.call(0x4A608)
        b.call(0x3E708)
        b.m.mem_write(DATA, bytes(range(250)) * (804000 // 250))
        b.record(65, 20, start=3)
        b.w(SYS + 0x3C, "B", reason != "normal")
        b.w(SYS + 0x9A8, "q", -123450)
        b.initial = b.settings()

        def data():
            return [bytes(b.m.mem_read(a, n)) for a, n in (
                (DATA, 804000), (0x40076F34, 16), (SYS + 0x2C4, 600),
                (SYS + 0x5A8, 0x48), (SYS + 0x9A8, 192),
                (SYS + 0x58, 16), (SYS + 0x118, 16))]

        previous = data()
        begin = b.r(FRAME, "I")
        external = reason in ("stop", "normal")
        for hz in (1000, 1000000):
            token = b.start(hz, 0 if external else 500)
            b.poll()
            for _ in range(2):
                b.record()
                b.poll()
            assert b.status(STATUS, token).phase == AVAILABLE
            assert data()[0] != previous[0]
            b.w(SYS + 0x9A8, "q", 99999)
        if reason == "timeout":
            b.clock(5001)
        elif reason == "reset":
            b.gate("pc_misc", 1)
        else:
            assert b.status(STOP).phase == STOPPING
        b.poll()
        b.restored(external)
        assert b.r(FRAME, "I") == (begin + 4) & 0xFFFFFFFF
        for i, (a, c) in enumerate(zip(previous, data())):
            assert a == c, (reason, i, next(k for k in range(len(a)) if a[k] != c[k]))
    print("PC Bode: STOP/Single/Normal data, scale and cursor geometry across 2 points and exits OK")


def table(image):
    b = Bus(image)

    def info():
        return struct.unpack("<6I", b.request(TABLE_INFO, 0, 24))

    assert info() == (0x37544244, 0, 0, 0, 0, 0)
    assert b.request(TABLE_DATA) is None
    b.w(B + 0x47, "B", 1)
    b.w(B + 0x4C, "I", 1200)
    b.w(B + 0x54, "III", 20, 1_000_000, 500)
    b.w(B + 0xAD19, "BB", 1, 1)
    expected = bytearray()
    for i in range(501):
        db, phase = i / 64 - 7, i - 250
        if i in (176, 340, 341):
            phase = -32768
        if i == 340:
            db = -32768.0
        if i == 341:
            db = 0.0
        b.w(B + 0x3EE8 + 8*i, "d", db)
        b.w(B + 0x7D68 + 2*i, "h", phase)
        expected.extend(struct.pack("<di", db, -32767 if i in (176, 341) else phase))
    b.gate("pc_remember")
    meta = info()
    token = meta[1]
    assert token and meta == (0x37544244, token, 501, 20, 1_000_000, 1200)
    b.w(B + 0x3EE8, "d", 300.5)
    for done, n in ((0, 10), (1, 0), (1, 501)):
        b.w(B + 0x47, "B", done)
        b.w(B + 0x5C, "I", n)
        b.gate("pc_remember")
        assert info() == meta
    assert b.read(TABLE_DATA, token, len(expected)) == expected
    for flags in ((1, 0), (0, 1)):
        b.w(B + 0xAD19, "BB", *flags)
        b.w(B + 0x5C, "I", 1)
        b.gate("pc_remember")
        assert b.request(TABLE_DATA, token << 8, 24) is None
        token = info()[1]
        assert b.read(TABLE_DATA, token, 24) == struct.pack("<di", 0.0, -32768) * 2
    b.restored(True)


def main():
    image = OUT.read_bytes()
    routing(image)
    native_setup(image)
    offsets(image)
    channels(image)
    compact(image)
    compact_alias(image)
    cancel(image)
    frozen_record(image)
    table(image)
    print("PC Bode: T7/T8 SETUP, signed DC, snapshots, stale tokens, retry, USB reset, timeout and table OK")


if __name__ == "__main__":
    main()
