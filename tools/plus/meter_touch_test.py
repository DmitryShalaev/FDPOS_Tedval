"""Run the full-screen and compact meter through the T9a ARM touch path.

Model only the I2C register values, USB hardware and unrelated drawing.
Use --full to scan all 16 polling phases for each tested duration and row.
"""

import argparse
import struct

from unicorn import UC_HOOK_CODE

from plus.armtest import BASE, TOUCH
from plus.extend import EXT
from plus.lab import p
from plus.pack import PLUS_SHA, sha
from plus.paths import OUT
from plus.pc_usb_test import Bus

MODE, HOLD, AVG = 0x430606DC, 0x430606F0, 0x430606F8
CLOCK, LAST_POLL = 0x42E68CD8, 0x42E68C70
ACCEPTED = b"\x01\0\0\0"
IDLE = (2, 0, 0, 0, 0)


class Meter(Bus):
    def __init__(self, image):
        super().__init__(image, native_setup=True)
        self.m.mem_map(0x01C19000, 0x1000)
        assert self.request(9, 1, 0, kind=0) == b""  # SET_CONFIGURATION(1)
        self.w(TOUCH + 22, "B", 1)
        self.w(TOUCH + 24, "9B", 5, 4, 1, 2, 3, 4, 5, 0, 0)
        for reg in (CLOCK, LAST_POLL):
            self.w(reg, "I", 0xFFFFFF00)
        self.point = None
        self.phases = []
        self.stock = []
        self.fake(0x498D4, self.i2c)
        self.fake(0x498C4, lambda *_: 0)
        # Keep the actual 0x3CF58 latch clear / deferral. No full repaint,
        # cache commit or 1.2 MB back-buffer fill is needed for a hit test.
        for key in ("repaint", "present"):
            self.fake((self.gate_symbols[key] & ~1) - BASE, lambda *_: 0)
        for address in (0x4A448, 0x3CDC0, 0x3570C):
            self.fake(address, lambda *_: 0)
        panel = self.r(EXT, "I") & ~1
        self.m.hook_add(UC_HOOK_CODE, lambda *_: self.phases.append(self.packet()),
                        begin=panel, end=panel)
        self.m.hook_add(UC_HOOK_CODE, lambda *_: self.stock.append(self.packet()),
                        begin=BASE + 0x52098, end=BASE + 0x52098)

    def i2c(self, reg, buf, size, _):
        if reg == 0x814E:
            assert size == 1
            self.w(buf, "B", 0x80 + int(self.point is not None))
        else:
            assert reg == 0x8150 and size == 4
            self.w(buf, "HH", *self.point)

    def packet(self):
        # Current point, down, up, event.
        return struct.unpack("<6HB", self.m.mem_read(TOUCH, 13))

    def reset(self, mode=2):
        for addr, value in ((MODE, mode), (HOLD, 0), (AVG, 0), (p["sel"], 0),
                            (p["showReset"], 0), (p["refOn"], 0), (p["grab"], 0),
                            (p["xwin"], 647), (p["ywin"], 88)):
            self.w(addr, "I", value)
        for channel in (0, 1):
            # A valid reading is required before REL can take a reference.
            self.w(0x43060700 + channel * 128 + 121, "B", 1)
        self.phases.clear()

    def state(self):
        return tuple(self.r(reg, "I") for reg in (MODE, HOLD, AVG, p["refOn"], p["showReset"]))

    def usb(self, action, point, elapsed=0):
        self.clock(elapsed)
        x, y = point
        return self.request(0x80 + (action << 4) + (y >> 6), ((y & 63) << 10) | x, 4)

    def frame(self, point=None, elapsed=16, busy=False):
        self.point = point
        self.clock(elapsed)
        if busy:
            # One sample can be taken in the FPGA wait, where +23 defers
            # dispatch and the native end-of-frame code must retain +20.
            self.call(0x49B08)
            event = self.r(TOUCH + 12, "B")
            self.call(0x3CF58)
            assert self.r(TOUCH + 12, "B") == event
            if event:
                assert self.r(TOUCH + 20, "B") == 1
        self.call(0x49A9C)
        self.poll()
        self.call(0x3CF58)
        assert not self.r(TOUCH + 20, "H")

    def tap(self, start, end=None, *, usb=False, busy=False, release_only=False):
        if end is None:
            end = start
        if usb:
            # Both EP0 messages can arrive before a single GT911 poll.
            assert self.usb(0, start) == ACCEPTED
            assert self.usb(2, end) == ACCEPTED
        for pos in ([start] if end == start else [start, end]):
            if release_only:
                # The physical latch records the edge but panelTouch sees
                # only event 2, as with a coalesced tap.
                self.clock(16)
                self.point = None if usb else pos
                self.call(0x498E4)
            else:
                self.frame(None if usb else pos, busy=busy)
            assert self.packet()[:4] == pos + start
        self.frame(busy=busy)
        assert not self.stock, self.stock
        if release_only:
            assert len(self.phases) == 1
        else:
            assert self.phases[0][6] == 1
        assert self.phases[-1][2:] == start + end + (2,)
        return self.state()


def expected(key):
    state = list(IDLE)
    if key is not None:
        if key == 5:
            state[0] = 0
        else:
            state[key] = 1
    return tuple(state)


def full_meter(m):
    for usb in (False, True):
        for key in range(6):
            left = 3 + 170 * key
            x = left + 83
            for y in range(538, 600):
                m.reset()
                got = m.tap((x, y), usb=usb, busy=bool(y & 1))
                assert got == expected(key if y >= 540 else None), (usb, key, y, got)
            for x0, y0, x1, y1, accepted in (
                    (left, 540, left + 165, 599, True),
                    (x, 599, x, 532, True),
                    (x, 541, x, 531, False),
                    (x, 539, x, 580, False),
                    (left - 1, 568, x, 568, False),
                    (x, 588, left + 166, 588, False),
                    (x, 570, x + (170 if key < 5 else -170), 570, False)):
                m.reset()
                got = m.tap((x0, y0), (x1, y1), usb=usb, release_only=True)
                assert got == expected(key if accepted else None), (usb, x0, y0, x1, y1, got)
    print("Meter: six columns, all rows 540..599, release to 532, gaps and drags via GT911/EP0 OK")


def compact(m):
    for usb in (False, True):
        for release_only in (False, True):
            for x, command in ((688, (1, 1)), (907, (0, 0))):
                for y0, dx, dy, wanted in (
                        (92, 0, 0, command),
                        (134, 0, 0, command),
                        (118, 16, 16, command),
                        (118, 17, 0, (1, 0)),
                        (100, 0, 17, (1, 0)),
                        (91, 0, 1, (1, 0)),
                        (134, 0, 1, (1, 0))):
                    m.reset(1)
                    got = m.tap((x, y0), (x + dx, y0 + dy), usb=usb, release_only=release_only)
                    assert (got[0], m.r(p["sel"], "I")) == wanted, (usb, x, y0, dx, dy)
                    assert not m.r(p["grab"], "I")
                    moved = max(dx, dy) > 16 and not release_only
                    pos = (min(662, 647 + dx), 88 + dy) if moved else (647, 88)
                    assert (m.r(p["xwin"], "I"), m.r(p["ywin"], "I")) == pos
            for x, y, mode in ((655, 135, 2), (926, 242, 2), (654, 135, 1),
                               (927, 242, 1), (780, 243, 1)):
                m.reset(1)
                got = m.tap((x, y), usb=usb, release_only=release_only)
                assert got[0] == mode, (usb, x, y, mode)
    print("Compact meter: CH, Exit, readings, 16-pixel slop per axis, drag and release-only taps OK")


def durations(m, full):
    # The physical model exposes a level for the given number of ms.
    # A contact entirely between polls cannot be seen in this model.
    # EP0 retains both edges even for a pair in the same millisecond.
    rows = (540, 548, 581, 592, 596, 599) if full else (599,)
    intervals = (1, 4, 8, 12, 15, 16, 17, 24, 32, 50, 80) if full else (1, 8, 15, 16, 32)
    for y in rows:
        point = (249, y)
        for duration in intervals:
            for usb in (False, True):
                hits = 0
                for offset in range(1, 17):
                    m.reset()
                    m.frame()
                    if usb:
                        assert m.usb(0, point, offset) == ACCEPTED
                    now = offset if usb else 0
                    end = offset + duration
                    poll = 16
                    while poll < end:
                        m.frame(None if usb else point, poll - now)
                        now, poll = poll, poll + 16
                    if usb:
                        assert m.usb(2, point, end - now) == ACCEPTED
                        now = end
                    m.frame(None, poll - now)
                    if usb:
                        m.frame()
                    pressed = m.r(HOLD, "I")
                    assert sum(row[6] == 2 for row in m.phases) == pressed
                    hits += pressed
                    assert not m.stock
                assert hits == (16 if usb else min(16, duration)), (usb, y, duration, hits)
    print("Meter: 16 polling phases, short physical contacts and queued EP0 taps OK")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--full", action="store_true", help="expand the matrix of contact durations")
    options = parser.parse_args()
    image = OUT.read_bytes()
    assert sha(image) == PLUS_SHA
    meter = Meter(image)
    full_meter(meter)
    compact(meter)
    durations(meter, options.full)
    print("METER TOUCH PASS")
