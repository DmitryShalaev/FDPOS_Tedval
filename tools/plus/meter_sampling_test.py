"""Meter frequency validity at the four-samples-per-period boundary."""

import struct

from unicorn import UC_HOOK_CODE

from plus.armtest import BASE, DATA, SYS
from plus.lab import VRAM, args, p
from plus.meter_precision_test import FRAME, FREQ, TIMEBASE, Precision
from plus.monitor_test import mirror
from plus.paths import OUT

RATE = SYS + 0x530
PHYSICAL = SYS + 0x538


def hz(data):
    return tuple(struct.unpack_from("<d", data, 80 + k * 64)[0] for k in (0, 1))


def visible():
    m, read, issue = mirror()
    labels = []

    def capture(cpu, *_):
        x, y, ptr = args(cpu)[:3]
        if y == (49+128 if m.r(0x430606DC, 'I') == 1 else 487):
            text = bytes(cpu.mem_read(ptr, 32)).split(b"\0")[0].decode("utf-8")
            labels.append((x, text))

    def paint():
        labels.clear()
        m.ui()
        return read()

    m.mem.hook_add(UC_HOOK_CODE, capture, begin=BASE + 0x2CE7C, end=BASE + 0x2CE7C)
    m.w(PHYSICAL, "Q", 10_000_000)
    initial = issue(1)
    assert hz(initial) == (1000, 2500)
    top = bytes(m.mem.mem_read(VRAM, 468 * 1022 * 2))
    m.w(PHYSICAL, "Q", 9_999_999)
    m.waves()
    before = [bytes(m.mem.mem_read(DATA + 402000 * k, 4000)) for k in (0, 1)]
    low = paint()
    assert hz(low) == (1000, -2.0)
    assert labels == [(288, "1.000 kHz"), (788, "Мало точек")], labels
    assert bytes(m.mem.mem_read(VRAM, len(top))) == top
    for k in (0, 1):
        assert m.r(FREQ + 8 * k, "d") == hz(initial)[k]
        assert bytes(m.mem.mem_read(DATA + 402000 * k, 4000)) == before[k]
        pos = 32 + k * 64
        assert low[pos:pos+48] == initial[pos:pos+48]  # DC, RMS, Vpp and limits
    assert m.tap(240, 560)  # HOLD
    m.w(PHYSICAL, "Q", 100_000_000)
    m.waves()
    held = paint()
    assert held[21] & 1 and held[4:16] == low[4:16] and held[32:] == low[32:]
    assert m.tap(745, 563)  # MIN/MAX reset retains the displayed measurement.
    assert hz(paint()) == (1000, -2.0)
    assert m.tap(240, 560)
    assert hz(paint()) == (1000, -2.0)
    m.waves()
    assert hz(paint()) == (1000, 2500)

    # Swap the high-frequency input and use the English label.
    m.w(SYS + 0x7AC, "B", 1)
    m.w(PHYSICAL, "Q", 9_999_999)
    m.signals([struct.unpack("<2000H", data) for data in reversed(before)])
    assert hz(paint()) == (-2.0, 1000)
    assert labels[0][1] == "Low samples" and 168 <= labels[0][0] < 483
    assert labels[1][1] == "1.000 kHz"
    assert m.tap(80, 560)
    assert paint()[20] == 1
    assert (m.r(p["xwin"], "i"), m.r(p["ywin"], "i")) == (662, 49)
    assert labels == [(795, "Low samples")], labels
    assert issue(2)[20] == 0 and not m.r(p["lowSamples"], "H")
    print("Meter: F only, both languages, undisturbed data, HOLD, reset and clear OK")


def groups():
    m, read, issue = mirror()
    assert hz(issue(1)) == (1000, 2500)
    assert m.tap(430, 565)  # AVG4
    for i in range(8):
        m.w(PHYSICAL, "Q", 9_999_999 if i < 4 else 100_000_000)
        m.waves()
        m.ui()
        assert hz(read()) == (1000, -2.0 if 3 <= i < 7 else 2500)
    print("Meter: sampling flag changes only on a complete AVG4 group OK")


def limits():
    m, read, issue = mirror()
    issue(1)
    # Drive a completed R41 result directly to test 64-bit mHz boundaries
    # without any rounding of the test tone by the simulated ADC.
    f = 125_000_000.0
    boundary = int(f * 4000)
    m.w(FREQ, "dd", f, 0)
    for logical, physical, expected in (
        (boundary, boundary, f), (boundary - 1, boundary, -2.0),
        (boundary, boundary - 1, -2.0), (0, boundary - 1, -2.0),
        (boundary - 1, 0, -2.0), (0, 0, f), (boundary + 1, 0, f),
        (0, boundary + 1, f), (boundary + 1, boundary - 1, -2.0),
    ):
        m.w(RATE, "QQ", logical, physical)
        m.run(p["rememberMeter"] - BASE)
        m.run(p["publishMeter"] - BASE, 1)
        assert hz(read()) == (expected, 0), (logical, physical)
        assert m.r(FREQ, "d") == f
    m.w(p["lastRoll"], "I", 1)
    m.run(p["rememberMeter"] - BASE)
    m.run(p["publishMeter"] - BASE, 1)
    assert hz(read()) == (f, 0)
    print("Meter: both rates, one mHz below and exactly at 4 samples, unset fields and Roll OK")


def mixed():
    # The 1 MHz input aliases to 50.13 kHz while a real 50 Hz input holds
    # the shared timebase at 20 ms/div. Mask only the fast input.
    b = Precision(OUT.read_bytes(), 27, (7, 7), prior=(0, 0))
    b.command(1)
    b.frequency = (1000133, 50)
    b.clock(120)
    b.call(0x3CF58)
    assert b.r(TIMEBASE, "B") == 32
    assert b.r(RATE, "Q") == 118_750_000
    assert 50000 < b.r(FREQ, "d") < 50300
    high, slow = hz(b.report())
    assert high == -2.0 and abs(slow - 50) < 0.01
    b.frequency = (1000133, 1000133)
    for _ in range(2):
        b.clock(120)
        b.call(0x3CF58)
    assert b.r(TIMEBASE, "B") < 32
    assert all(abs(v - 1000133) < 1000 for v in hz(b.report()))
    b.close()
    assert b.r(TIMEBASE, "B") == 27
    print("Meter: masked 1 MHz alias with 50 Hz retained, recovery and original range OK")


def short_pair():
    """A 50 Hz source looks like a sequence of DC plateaus in 20 us.
    Preserve the shared frame stamps. Never copy a frequency from a
    separate acquisition into either of the simultaneous readings.
    """
    class Pair(Precision):
        def adc(self, *args):
            super().adc(*args)
            # Sample only a flat half-cycle on the short ranges. Alternate
            # high and low between records. At 2 ms/div the aperture is a
            # single cycle without two crossings of either polarity.
            n = self.r(SYS + 0x2b0, "I")
            rate = self.r(RATE, "Q") / 1000
            if n/rate > .021:
                return
            k = self.slow
            base = self.r(SYS + 0x60 + k * 192, "i") * 64
            hi = base + 13056
            if n/rate < .01:
                v = hi if self.r(FRAME, "I") & 1 else base
                raw = [v]*n
            else:
                raw = [base if n//4 <= i < 3*n//4 else hi for i in range(n)]
            self.m.mem_write(self.r(SYS + 0x7b4 + 4*k, "I"), struct.pack(f"<{n}H", *raw))

    for k in (0, 1):
        for tb, count in ((20, 9), (29, 4)):
            b = Pair(OUT.read_bytes(), tb, (7, 7), prior=(0, 1000137)[::1-2*k])
            b.slow = k
            b.frequency = (50, 1000137)[::1-2*k]
            b.command(1)
            for i in range(count):
                b.clock(120)
                b.call(0x3CF58)
                report = b.report()
                pair = hz(report)
                f = b.r(FRAME, "I")
                assert struct.unpack_from("<2I", report, 8) == (f, f)
                assert b.r(TIMEBASE, "B") == (tb if i+1 < count else 32)
                if i+1 < count:
                    assert not pair[k]
                    if tb == 29:
                        assert pair[1-k] == -2 and 187000 < b.r(FREQ+8*(1-k), "d") < 188000
                    else:
                        assert abs(pair[1-k]-1000137) < 1000
                else:
                    assert abs(pair[k]-50) < .02
                    # At 118750 Sa/s Precision's 50% CH1 folds into a
                    # regular but undersampled 50.137 kHz. A 25% CH2
                    # often misses entire pulses and has no periodic fit.
                    assert pair[1-k] == (-2 if k else 0)
                    raw = b.r(FREQ+8*(1-k), "d")
                    assert (50100 < raw < 50200) if k else (raw == 0)
            if tb == 20 and k == 1:
                # The longest full-meter range covers only two 10 Hz
                # periods. Returning to the entry range would lose both.
                b.frequency = (1000137, 10)
                for _ in range(7):
                    b.clock(120)
                    b.call(0x3CF58)
                    assert b.r(TIMEBASE, "B") == 32
                    assert abs(hz(b.report())[k]-10) < .02
            b.close()
            assert b.r(TIMEBASE, "B") == tb
    print("Meter: recovered 50 Hz from short plateaus and one cycle, fast alias masked, exit restored")


def no_slow_evidence():
    # A single excursion or one permanent step is not a recurring level
    # change. Test the same history through the modulo-128 boundary.
    b = Precision(OUT.read_bytes(), 20, (7, 7))
    b.command(1)
    b.call(p["beforeFrame"] - BASE)
    for k in (0, 1):
        b.w(FREQ+8*k, "d", 0)
        b.w(0x43060700+128*k+48, "d", .01)
        b.w(0x43060700+128*k+32, "d", 0)
        b.w(p["used"]+4*k, "I", 6)
        for head in (0, 1, 2, 127):
            b.w(p["head"]+4*k, "I", head)
            for changes, expected in (((0, 0, 0, 0, 0), 0), ((3, 3, 3, 3, 3), 0),
                                      ((3, 0, 0, 0, 0), 0), ((3, 0, 3, 0, 3), 1)):
                for j, v in enumerate(changes, 2):
                    b.w(0x43be0000+1536*k+8*((head-j)&127), "d", v)
                assert b.call(p["needLonger"] - BASE, k) == expected
        for addr, value in ((SYS+0x27a, 1), (SYS+0x27a, 2), (SYS+0x3e+196*k, 0), (SYS+0x2a7, 31)):
            saved = b.r(addr, "B")
            b.w(addr, "B", value)
            assert not b.call(p["needLonger"] - BASE, k)
            b.w(addr, "B", saved)
        b.w(p["used"]+4*k, "I", 5)
        assert not b.call(p["needLonger"] - BASE, k)
    b.close()
    print("Meter: stable DC, step, isolated excursion, insufficient history, disabled and restricted ranges OK")


def mixed_ranges():
    # A true 50 Hz input and 1 MHz fold to valid-looking frequencies
    # at both 5 and 10 ms/div. A second sample rate distinguishes them.
    for tb, fs in ((30, 475000), (31, 237500)):
        b = Precision(OUT.read_bytes(), tb, (7, 7), prior=(50137, 50))
        b.command(1)
        level = bytes(b.m.mem_read(SYS + 0x27a, 6))

        def step(fast, delay=120):
            b.frequency = (fast, 50)
            frame = b.r(FRAME, "I") + 1
            b.clock(delay)
            b.call(0x3CF58)
            assert b.r(TIMEBASE, "B") == tb and b.r(RATE, "Q") == fs*1000
            assert b.r(FRAME, "I") == frame
            assert bytes(b.m.mem_read(SYS + 0x27a, 6)) == level
            report = b.report()
            assert struct.unpack_from("<2I", report, 8) == (frame, frame)
            assert abs(hz(report)[1]-50) < .02
            return hz(report)[0]

        assert step(1000137) == -2
        records = b.records
        assert step(1000137) == -2 and b.records > records+1
        assert 50100 < b.r(FREQ, "d") < 50200
        assert step(1000, 2100) == -2
        assert abs(step(1000)-1000) < .1
        assert abs(step(1000)-1000) < .1
        b.close()
        assert b.r(TIMEBASE, "B") == tb
    print("Meter: dual-rate 5 and 10 ms/div, masked 1 MHz fold, true 1 kHz and 50 Hz, restore OK")


def hidden_alias():
    # 951000 and 119750 Hz both fold to exactly 1000 Hz at 118750 Sa/s.
    # A single record cannot distinguish any of the three. Preserve the
    # 50 Hz reference, including its shared group stamp and trigger level.
    for k in (0, 1):
        b = Precision(OUT.read_bytes(), 27, (7, 7), prior=(0, 0))
        b.command(1)
        settings = bytes(b.m.mem_read(SYS + 0x27A, 6))

        def capture(f, delay=120):
            b.frequency = (f, 50) if not k else (50, f)
            before = b.r(FRAME, "I")
            b.clock(delay)
            b.call(0x3CF58)
            assert b.r(TIMEBASE, "B") == 32 and b.r(RATE, "Q") == 118750000
            assert bytes(b.m.mem_read(SYS + 0x27A, 6)) == settings
            assert b.r(FRAME, "I") == before + 1
            v = b.report()
            assert struct.unpack_from("<2I", v, 8) == (before+1, before+1)
            assert abs(hz(v)[1-k] - 50) < 0.02
            return hz(v)[k]

        assert capture(951000) == -2
        prior = b.records
        assert capture(951000) == -2 and b.records > prior+1
        assert abs(b.r(FREQ+8*k, "d") - 1000) < .1
        prior = b.records
        assert capture(951000) == -2 and b.records == prior+1
        assert abs(capture(1000, 2100)-1000) < .1
        assert abs(capture(1000)-1000) < .1
        assert capture(119750, 2100) == -2
        assert capture(119750) == -2
        b.close()
        assert b.r(TIMEBASE, "B") == 27
    print("Meter dual-rate check on both channels: folded and true 1 kHz, shared 50 Hz and restore OK")


def mixed_average():
    b = Precision(OUT.read_bytes(), 27, (7, 7), prior=(0, 0))
    b.command(1)
    b.w(0x430606F8, "I", 1)
    b.frequency = (951000, 50)
    first = b.r(FRAME, "I")
    for i in range(1, 9):
        b.clock(120)
        b.call(0x3CF58)
        assert b.r(FRAME, "I") == first+i
        report = b.report()
        if i >= 4:
            assert hz(report)[0] == -2 and abs(hz(report)[1]-50) < .01
            assert struct.unpack_from("<2I", report, 8) == (first+i//4*4,)*2
    assert b.records > 8 and b.r(p["used"], "I") == 2 and b.r(p["used"]+4, "I") == 2
    b.close()
    print("Meter diagnostic record excluded from AVG4, frame count and trend OK")


if __name__ == "__main__":
    visible()
    groups()
    limits()
    mixed()
    short_pair()
    no_slow_evidence()
    mixed_ranges()
    hidden_alias()
    mixed_average()
