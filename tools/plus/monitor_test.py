"""DMT9 foreground/IRQ boundary and paired meter readings."""

import math
import statistics
import struct

from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1

from plus.armtest import BASE, SYS, TOUCH
from plus.lab import p
from plus.paths import OUT
from plus.pc_usb_test import Bus, CONFIGURED, FDSS
from plus.plus_test import FRAME, MODE, near, rig, tick, value

READ, COMMAND = 0x5E, 0x5F
HISTORY = 0x43BE0000


def packets():
    b = Bus(OUT.read_bytes(), native_setup=True)
    b.m.mem_map(0x01C19000, 0x1000)
    assert b.request(9, 1, 0, kind=0) == b""
    b.w(0x40031A84, "I", 78 << 16 | 395)
    for q in [(READ, 1, 160), (READ, 0, 159), (READ, 0, 161), (COMMAND, 0, 4),
              (COMMAND, 3, 4), (COMMAND, 4, 4), (COMMAND, 5, 4),
              (COMMAND, 6, 4), (COMMAND, 2, 5), (COMMAND, 0x101, 4)]:
        assert b.request(*q) is None
    r = b.request(READ, 0, 160)
    assert r[:4] == b"DMT9" and struct.unpack_from("<I", r, 16)[0] == 78 << 16 | 395
    assert b.request(COMMAND, 1, 4) == b"\x01AK9"
    assert b.request(COMMAND, 2, 4) is None
    assert b.request(READ, 0, 160)[27] == 0x81 and b.r(MODE, "I") == 0
    b.poll()
    assert b.r(MODE, "I") == 2 and b.request(READ, 0, 160)[27] == 1
    assert b.request(COMMAND, 2, 4) == b"\x02AK9"
    b.clock(1500)
    b.poll()
    assert b.r(MODE, "I") == 2 and b.request(READ, 0, 160)[27] == 0x42
    assert b.request(COMMAND, 2, 4) == b"\x02AK9"
    assert b.request(11, 0, 0, kind=1) == b""
    b.poll()
    assert b.r(MODE, "I") == 2
    assert b.request(COMMAND, 2, 4) == b"\x02AK9"
    b.poll()
    assert b.r(MODE, "I") == 0
    print("DMT9: EP0 packet boundaries, length, timeouts, command queue, SET_INTERFACE OK")


def mirror():
    m = rig()
    m.w(FDSS, "B", 5)
    m.w(CONFIGURED, "B", 1)
    sent = []

    def send(_, address, length, maximum, unused):
        assert length == maximum
        sent.append((address, length))

    m.stub(0x13128, send)

    def request(op=0):
        m.w(0x43100000, "BBHHH", 0xC1, COMMAND if op else READ, op, 0, 4 if op else 160)
        m.run(p["monitorRequest"] - BASE, 0x43100000)
        return bytes(m.mem.mem_read(*sent.pop()))

    def issue(op):
        assert request(op) == bytes([op]) + b"AK9"
        assert request()[27] == 0x80 | op
        m.ui("touch")
        m.ui()
        return request()

    return m, request, issue


def readings():
    m, read, issue = mirror()
    m.w(HISTORY - 8, "Q", 0x1122334455667788)
    m.w(HISTORY + 3072, "Q", 0x1122334455667788)
    data = issue(1)
    assert data[26] == 0
    assert data[20] == 2 and data[22:24] == b"\x01\x01"
    for i, expected in enumerate([(0, 2, 2, 4, 1000), (.5, math.sqrt(.75), math.sqrt(.5), 2, 2500)]):
        row = struct.unpack_from("<8d", data, 32 + 64 * i)
        for got, want in zip((*row[:4], row[6]), expected):
            near(got, want, .0001)
    assert m.tap(570, 564)
    m.ui()
    rel = read()
    assert rel[21] & 4 and rel[24] & rel[25] & 4
    near(struct.unpack_from("<d", rel, 152)[0], .5)
    assert m.tap(240, 560)
    m.waves()
    m.ui()
    same = read()
    assert same[21] & 1 and same[4:16] == rel[4:16] and same[32:] == rel[32:]
    assert m.tap(240, 560) and m.tap(580, 565) and m.tap(430, 565)
    for i in range(4):
        m.w(tick, "I", 10000 + 100 * i)
        m.waves()
        m.ui()
        data = read()
        assert (data[4:16] != rel[4:16]) == (i == 3)
    assert struct.unpack_from("<3I", data, 4) == (10300, m.r(FRAME, "I"), m.r(FRAME, "I"))
    assert m.tap(430, 565)
    assert m.r(p["used"], "Q") == 0
    # Repaint without a new frame must not change either the trend or a
    # pending EP0 multi-packet reply.
    frozen = bytes(m.mem.mem_read(p["transmit"], 160))
    for j in range(141):
        m.w(tick, "I", (0xfffffabc + 37 * j) & 0xffffffff)
        m.w(FRAME, "I", 255 + j)
        for k in (0, 1):
            m.w(0x43060700 + 128 * k + 32, "d", .01 * math.sin(j / 5 + k))
        m.w(p["lastMeter"], "I", 255 + j)
        m.run(p["rememberMeter"] - BASE)
    m.ui()
    assert m.r(p["used"], "I") == m.r(p["used"] + 4, "I") == 128
    assert m.r(HISTORY - 8, "Q") == m.r(HISTORY + 3072, "Q") == 0x1122334455667788
    assert bytes(m.mem.mem_read(p["transmit"], 160)) == frozen
    assert m.tap(276, 22)
    m.ui()
    assert read()[21] & 128
    m.screen("trend")
    for k in (0, 1):
        check_stats(m, k, [.01 * math.sin(j / 5 + k) for j in range(13, 141)], 127 * 37)
    assert m.tap(745, 563)
    m.ui()
    assert not m.r(p["used"], "I") and not m.r(p["used"] + 4, "I")
    assert issue(2)[20] == 0
    print("DMT9: real Q6 RMS, channels, epoch, HOLD, AVG, REL, immutable EP0 copy and trend wrap OK")


def capture_cal(m):
    # These DMT9 fixtures inject Q6 without running the native commit.
    for k in (0, 1):
        m.w(0x40076F34 + k * 8, "Ii", m.r(SYS + 0x50 + k * 192, "I"),
            m.r(SYS + 0x60 + k * 192, "i"))


def held_calibration():
    m, read, issue = mirror()
    capture_cal(m)
    m.w(SYS + 0x3c, "B", 1)
    first = None
    for ch1, ch2, gain in ((250, 250, 1000000), (250, 330, 1000000),
                           (311, 250, 1000000), (-21, 605, 500000)):
        m.w(SYS + 0x60, "i", ch1)
        m.w(SYS + 0x120, "i", ch2)
        m.w(SYS + 0x50, "Q", gain)
        data = issue(1)
        assert data[20:24] == bytes((2, 8, 1, 1))
        if first is None:
            first = data
            # The captured pair consists of a 1 kHz symmetric square and
            # a 2.5 kHz sine with a 0.5 V offset. Neither is overloaded.
            for k, expected in enumerate(((0, 4, 1000), (.5, 2, 2500))):
                dc, _, _, vpp, _, _, hz, _ = struct.unpack_from("<8d", data, 32 + 64 * k)
                assert (dc, vpp, hz) == expected
        assert data[8:16] == first[8:16] and data[32:] == first[32:]
        for x, flags in ((430, 10), (240, 11), (240, 10), (430, 8), (240, 9)):
            assert m.tap(x, 564)
            m.ui()
            d = read()
            assert d[21] == flags and d[22:24] == bytes((1, 1))
            assert d[8:16] == first[8:16] and d[32:] == first[32:]
        assert issue(2)[20] == 0
    print("DMT9: STOP reopen with translated origins, changed V/div, AVG4, HOLD and frequency OK")


def paused_groups():
    """Keep the last result, REL and limits while dropping only an unfinished AVG4."""
    for mode, action in ((0, "hold"), (2, "hold"), (0, "stop"), (2, "stop"),
                         (1, "single"), (0, "trigger"), (2, "trigger")):
        hold = action == "hold"
        m, read, issue = mirror()
        m.stub(0x72E14, m.service)  # touch sampler
        for ch in range(2):
            m.w(SYS + 0x50 + 192 * ch, "Q", 200000)
        high = ([26080] * 75 + [16000] * 25) * 10
        low = ([21040] * 25 + [16000] * 75) * 10
        m.signals([high, high])
        issue(1)
        assert m.tap(570, 564) and m.tap(430, 565)  # REL and AVG4
        if not hold:
            assert m.tap(100, 560)  # compact meter leaves STOP accessible
        m.w(SYS + 0x27A, "B", mode)
        for i in range(2):
            m.signals([high, high])
            m.ui()
        old = read()
        if mode == 1:
            capture_cal(m)
            m.w(SYS + 0x3C, "B", 1)  # Single stops while committing a new frame
        elif action == "trigger":
            for pc in (0x2F8E0, 0x3CD44, 0x3CE50):
                m.stub(pc, m.service)
            m.w(0x42E61FF8 + 0x5B6 + 10 * (2 - mode), "B", 2)
            m.run(0x53940)
            assert m.r(SYS + 0x27A, "B") == 2 - mode
        else:
            for pause in (True, False):
                if hold:
                    assert m.tap(240, 560)
                else:
                    m.w(0x42E61FF8 + 0x5C, "B", 2)
                    m.run(0x52280)
                    m.w(TOUCH + 23, "B", 0)
                m.ui()
                data = read()
                assert bool(data[21] & (1 if hold else 8)) == pause
                assert data[8:16] == old[8:16] and data[32:] == old[32:]
        for i in range(1 if mode == 1 else 4):
            m.signals([low, low])
            m.ui()
            data = read()
            if mode != 1 and i < 3:
                assert data[8:16] == old[8:16] and data[32:] == old[32:]
        for k in (0, 1):
            dc, rms, _, vpp, lo, hi, _, ref = struct.unpack_from("<8d", data, 32 + 64 * k)
            assert (dc, rms, vpp, lo, hi, ref) == (.0625, .125, .25, .0625, .375, .375)
    print("AVG4 HOLD/STOP, trigger changes, single-shot, retained readings, REL and limits OK")


def check_stats(m, k, dc, duration):
    dest = 0x43101000
    m.mem.reg_write(UC_ARM_REG_R1, dest)
    m.run(p["trendStats"] - BASE, k)
    assert m.mem.reg_read(UC_ARM_REG_R0) == duration
    result = struct.unpack("<4d", m.mem.mem_read(dest, 32))
    for actual, expected in zip(result, (min(dc), max(dc), statistics.mean(dc), statistics.pstdev(dc))):
        near(actual, expected, 1e-12)


def resync_groups():
    # A range change or overload can put the two 4-frame groups one
    # acquisition apart indefinitely. Only partial groups may be dropped.
    for clipped in (0, 1):
        m, read, issue = mirror()
        issue(1)
        assert m.tap(430, 565)
        good = [17008] * 300  # +0.25 V
        bad = [32192] * 300
        other = 1 - clipped
        for i in range(1, 22):
            samples = [good, good]
            if 5 <= i <= 13:
                samples[clipped] = bad
            if i == 17:
                # The good input starts an extra partial group. This
                # marker must never be published or update its extrema.
                samples[other] = [19024] * 300
            now = 5000 + 100 * i
            m.w(tick, "I", now)
            m.signals(samples)
            m.ui()
            data = read()
            stamp, *frames = struct.unpack_from("<3I", data, 4)
            if i in (4, 8, 12, 16):
                assert stamp == now and frames[other] == m.r(FRAME, "I")
            if 5 <= i <= 13:
                assert data[22 + clipped] == 4 and data[22 + other] == 1
            if 18 <= i <= 20:
                assert stamp == 6700
        assert stamp == 7100 and frames == [m.r(FRAME, "I")] * 2
        for k in range(2):
            values = struct.unpack_from("<8d", data, 32 + 64 * k)
            near(values[0], 0.25)
            near(values[1], 0.25)
            # Preserve the good input's pre-AVG4 limit (CH1 = 0, CH2 = 0.5).
            near(values[4], 0.0 if k == other == 0 else 0.25)
            near(values[5], 0.5 if k == other == 1 else 0.25)
            assert m.r(p["used"] + 4 * k, "I") == (2 if k == clipped else 5)
    print("AVG4: one-channel overload, independent updates, resync, stamps and DC limits OK")


def stats():
    m, _, issue = mirror()
    issue(1)
    assert m.tap(745, 563)
    for j in range(130):
        for k in (0, 1):
            m.w(0x43060700 + 128 * k + 32, "d", (9000 + (j % 7) * 1e-8) if not k else -5)
            m.w(0x43060700 + 128 * k + 122, "B", 1)
        m.w(tick, "I", 12000 + j * 20)
        m.run(p["rememberMeter"] - BASE)
        if j in (0, 1, 10, 126, 127, 128, 129):
            start = max(j - 127, 0)
            check_stats(m, 0, [9000 + (i % 7) * 1e-8 for i in range(start, j + 1)], (j - start) * 20)
            check_stats(m, 1, [-5] * (j + 1 - start), (j - start) * 20)
    # Fast mode can present a changed range and valid new limits in a
    # single call. Only this channel must start a fresh history.
    m.w(0x43060700 + 104, "I", 123)
    m.run(p["rememberMeter"] - BASE)
    assert m.r(p["used"], "I") == 1 and m.r(p["used"] + 4, "I") == 128
    print("DC statistics: bounds, mean, population sigma, high DC, wrap and range change OK")


if __name__ == "__main__":
    packets()
    readings()
    held_calibration()
    paused_groups()
    resync_groups()
    stats()
