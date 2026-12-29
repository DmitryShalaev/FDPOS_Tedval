"""Exercise the R41 meter's clipping guard and temporary timing in Unicorn.

Optional arguments are --cycle for a 35-frame capture and unaveraged
sweep-pairs.gz archives of clean pulses. Add --probe for a noisy trigger
and the 50 Hz / 1 MHz transition on either input.
No fixture needs a physical instrument.
"""

import gzip
import json
import math
import random
import struct
import sys

from plus.meter_trigger_test import AUTO, BASE, DATA, FRAME, MODE, SYS, TriggerMeter, p
from plus.pack import PLUS_SHA, sha
from plus.paths import OUT

METER = 0x43060700
FREQ = 0x43060808
SAMPLE1 = 0x4305F871 - BASE
ADC_RATE = SYS + 0x530
TIMEBASE = SYS + 0x588
MHZ = (1000133, 1000133)


class Precision(TriggerMeter):
    def fake(self, pc, fn):
        # Keep the firmware's actual recomputation of ranges and probe gain.
        if pc != 0x4A510:
            return super().fake(pc, fn)

    def __init__(self, image, tb=27, gains=(8, 8), prior=MHZ):
        super().__init__(image, AUTO)
        self.edge = True
        self.frequency = MHZ
        self.w(SYS + 0x27E, "H", 250)
        for k in range(2):
            self.w(SYS + 0x3E + 196 * k, "4B", 1, 0, 1, gains[k])
            self.w(SYS + 0x9D8 + 96 * k, "q", prior[k] * 1000)
            self.w(SYS + 0x60 + 192 * k, "I", 251)
            value = 500000 if gains[k] == 8 else 1000000
            self.w(SYS + 0x50 + 192 * k, "Q", value)
            self.w(SYS + 0x68 + 192 * k, "Q", value)
        self.call(0x3BE50, tb)
        self.call(0x3E708)
        self.fake((p["fullMeter"] & ~1) - BASE, lambda *_: 0)

    def adc(self, *args):
        super().adc(*args)
        n = self.r(SYS + 0x2B0, "I")
        rate = self.r(ADC_RATE, "Q") / 1000
        for k in range(2):
            address = self.r(SYS + 0x7B4 + k * 4, "I")
            zero = self.r(SYS + 0x60 + k * 192, "I") * 64
            gain = self.r(SYS + 0x50 + k * 192, "Q") / 1e6
            # A 3.26 V source saturates below the nominal ADC limit.
            high = min(501 * 64, round(zero + 3.26 * 4032 / gain))
            duty = (0.50, 0.25)[k]
            hz = self.frequency[k]
            raw = [high if hz and (i - 3) * hz / rate % 1 < duty else zero for i in range(n)]
            self.m.mem_write(address, struct.pack(f"<{n}H", *raw))


def acquire(image):
    for tb, gains in ((27, (8, 8)), (26, (8, 8)), (24, (7, 8))):
        b = Precision(image, tb, gains)
        b.command(1)
        history = []
        for j in range(7):
            b.clock(120)
            b.call(0x3CF58)
            history.append(b.r(TIMEBASE, "B"))
            for k, gain in enumerate(gains):
                initial = j < 2 and gain == 8
                assert b.r(METER + 128 * k + 121, "B") == (4 if initial else 1)
                assert b.r(SYS + 0x50 + k * 192, "Q") == (500000 if initial else 1000000)
        assert history == [tb] * 5 + [19] * 2, history
        assert b.r(ADC_RATE, "Q") == 475000000000
        for k, duty in enumerate((0.5, 0.25)):
            assert abs(b.r(METER + 128 * k + 32, "d") - 3.26 * duty) < 0.005
            assert abs(b.r(METER + 128 * k + 40, "d") - 3.26 * math.sqrt(duty)) < 0.005
        b.close()
        assert b.r(TIMEBASE, "B") == tb
        for k, gain in enumerate(gains):
            assert b.r(SYS + 0x41 + k * 196, "B") == gain
    print("Meter: near-rail overload, independent ranges, timing and one-pass restore OK")


def cycle(image):
    b = Precision(image, gains=(7, 7))
    b.command(1)
    old = 27
    for pair, target in ((MHZ, 19), ((0, 0), 27), (MHZ, 19), ((1000, 0), 27), (MHZ, 19)):
        b.frequency = pair
        states = []
        for _ in range(7):
            b.clock(120)
            b.call(0x3CF58)
            states.append(b.r(TIMEBASE, "B"))
        assert states == [old] * 3 + [target] * 4, (pair, states)
        for k, hz in enumerate(pair):
            assert abs(b.r(FREQ + 8 * k, "d") - hz) < max(1, hz * .0002)
        old = target
    b.close()
    assert b.r(TIMEBASE, "B") == 27
    print("Meter: 35 captures in one session, 1 MHz / idle / 1 MHz / 1 kHz + DC / 1 MHz OK")


def wake_from_dc(image, avg):
    # The 20 ms/div idle setting samples at 118.75 kHz per channel.
    # A 1 MHz input then initially looks like a 50 kHz square wave.
    # Do not let this first, undersampled frame enter the DC history.
    b = Precision(image, 27, (8, 7), prior=(0, 0))
    b.frequency = (0, 0)
    b.command(1)
    b.w(0x430606F8, "I", avg)
    for _ in range(5):
        b.clock(120)
        b.call(0x3CF58)
    assert b.r(TIMEBASE, "B") == 32
    assert b.r(ADC_RATE, "Q") == 118750000
    reported = [b.r(p["sampleId"] + 4 * k, "I") for k in (0, 1)]
    b.frequency = MHZ
    first = []
    for j in range(12):
        b.clock(120)
        b.call(0x3CF58)
        if j == 0:
            instant = b.r(SYS + 0x918, "q") / 1000
            assert 50000 < instant < 50300, instant
            assert [b.r(p["sampleId"] + 4 * k, "I") for k in (0, 1)] == reported
        elif j == 1:
            assert b.r(TIMEBASE, "B") < 32
        ready = []
        for k, duty in enumerate((0.5, 0.25)):
            frame = b.r(p["sampleId"] + 4 * k, "I")
            if not frame or frame == reported[k]:
                continue
            reported[k] = frame
            ready.append(k)
            hz = b.r(FREQ + 8 * k, "d")
            assert abs(hz - MHZ[k]) < 1000, (j, k, hz)
            assert abs(b.r(METER + 128 * k + 32, "d") - 3.26 * duty) < 0.025
            assert abs(b.r(METER + 128 * k + 40, "d") - 3.26 * math.sqrt(duty)) < 0.025
        if len(ready) == 2:
            first.append(j)
    assert first and first[0] <= (9 if avg else 4), first
    assert reported[0] == reported[1] or not avg
    b.close()
    assert b.r(TIMEBASE, "B") == 27
    print(f"Meter idle to 1 MHz, AVG {4 if avg else 1}: no initial 50 kHz alias, first pair {first[0] + 1}")


class Noisy(Precision):
    """Add 7 mV RMS at 1 V/div to the FPGA's two synthetic Q6 streams."""

    def __init__(self, image):
        self.rng = random.Random(16)
        super().__init__(image, 27, (7, 7), prior=(0, 0))

    def adc(self, *args):
        super().adc(*args)
        n = self.r(SYS + 0x2B0, "I")
        for k in (0, 1):
            address = self.r(SYS + 0x7B4 + 4 * k, "I")
            samples = struct.unpack(f"<{n}H", self.m.mem_read(address, 2 * n))
            raw = [v + round(self.rng.gauss(0, 0.007 * 4032)) for v in samples]
            self.m.mem_write(address, struct.pack(f"<{n}H", *raw))


def probe(image):
    # A level one pixel from the low rail lands inside its noisy plateau.
    # Losing a real 50 Hz input here made the fast probe drop it forever.
    for source in (0, 1):
        b = Noisy(image)
        level = 250 + 2 * source
        b.w(SYS + 0x27B, "B", source)  # exercise both slopes
        b.w(SYS + 0x27C, "B", source)
        b.w(SYS + 0x27E, "H", level)
        settings = bytes(b.m.mem_read(SYS + 0x27A, 6))

        def capture():
            b.clock(120)
            b.call(0x3CF58)
            assert bytes(b.m.mem_read(SYS + 0x27A, 6)) == settings

        b.frequency = (0, 0)
        b.command(1)
        for _ in range(3):
            capture()
        assert b.r(TIMEBASE, "B") == 32
        # The fast input cannot be resolved at 20 ms/div. A 50 Hz input
        # needs this timebase and must win regardless of trigger source.
        b.frequency = tuple(50 if k == source else MHZ[k] for k in (0, 1))
        for _ in range(2):
            capture()
            assert b.r(TIMEBASE, "B") == 32 and not b.r(p["fastCheck"], "B")
            assert abs(b.r(SYS + 0x918 + 96 * source, "q") - 50000) < 10
            assert b.r(p["sampleId"] + 4 * source, "I") == b.r(FRAME, "I")
            assert abs(b.r(FREQ + 8 * source, "d") - 50) < 0.01
        # Now the triggered input alone switches to 1 MHz. The transient
        # alias must not replace the last valid pair or enter the limits.
        prior = bytes(b.m.mem_read(p["sampleId"], 8))
        limits = [bytes(b.m.mem_read(METER + k * 128 + 64, 16)) for k in (0, 1)]
        b.frequency = tuple(MHZ[k] if k == source else 0 for k in (0, 1))
        capture()
        assert b.r(p["fastCheck"], "B") in (23, 24)
        assert bytes(b.m.mem_read(p["sampleId"], 8)) == prior
        assert [bytes(b.m.mem_read(METER + k * 128 + 64, 16)) for k in (0, 1)] == limits
        capture()
        assert b.r(TIMEBASE, "B") in (23, 24)
        assert b.r(p["sampleId"] + 4 * source, "I") == b.r(FRAME, "I")
        assert abs(b.r(FREQ + 8 * source, "d") - MHZ[source]) < 1000
        b.close()
        assert b.r(TIMEBASE, "B") == 27 and not b.r(MODE, "I")
        assert bytes(b.m.mem_read(SYS + 0x27A, 6)) == settings
    print("Meter: noisy trigger, 50 Hz protected on either channel, 1 MHz preview and restore OK")


def preview_guard(image):
    """Request a new acquisition on strong evidence. Never publish the hint."""
    b = Precision(image, 27, (7, 7), prior=(0, 0))
    b.frequency = (0, 0)
    b.command(1)
    b.clock(120)
    b.call(0x3CF58)
    assert b.r(TIMEBASE, "B") == 32 and b.r(ADC_RATE, "Q") == 118750000
    rng = random.Random(7731)
    counts = [0, 0]
    lo, hi = 250 * 64, 450 * 64

    def pwm(n, phase=0, duty=25, hz=1000133):
        # Integer sample clock, independent of both firmware detectors.
        return [hi if (i * hz + phase) % 118750 * 100 < duty * 118750 else lo for i in range(n)]

    def check(k, samples, accept, *, offset=0, other=None, slow=0, flags=()):
        n = len(samples)
        b.w(SYS + 0x454, "I", n)
        b.w(SYS + 0x2C4, "I", offset)
        b.w(p["fastCheck"], "B", 0)
        for ch in (0, 1):
            row = samples if ch == k else other or [lo] * n
            assert len(row) == n and offset + n <= 201000
            b.m.mem_write(DATA + 402000 * ch + 2 * offset, struct.pack(f"<{n}H", *row))
            top, bottom = max(row), min(row)
            b.w(SYS + 0xB28 + 28 * ch, "III", top // 64, bottom // 64, (top - bottom) // 64)
            b.w(SYS + 0x918 + 96 * ch, "q", 0 if ch == k else slow * 1000)
            b.w(FREQ + 8 * ch, "d", 17.25 + ch)
            b.w(METER + 128 * ch + 120, "B", 3)
        original = [(a, fmt, b.r(a, fmt)) for a, fmt, _ in flags]
        for a, fmt, x in flags:
            b.w(a, fmt, x)
        before = bytes(b.m.mem_read(METER, FREQ - METER + 16))
        b.call(p["meterProbe"] - BASE)
        request = b.r(p["fastCheck"], "B")
        assert request in ((23, 24) if accept else (0,)), (k, n, offset, counts, flags, request)
        expected = bytearray(before)
        if accept:
            expected[120] = expected[248] = 0
        assert b.m.mem_read(METER, len(expected)) == expected
        assert not b.r(SYS + 0x918 + 96 * k, "q")
        counts[accept] += 1
        for a, fmt, x in original:
            b.w(a, fmt, x)

    for k in (0, 1):
        for n in (192, 513, 47504):
            check(k, pwm(n), True, offset=201000 - n)
        for duty in (25, 50, 75):
            for phase in range(0, 118750, 3700):
                check(k, pwm(513, phase, duty), True, offset=72001)
        wave = pwm(513)
        check(k, wave, True, other=pwm(513, 2700, 75))
        check(k, wave, False, slow=50)
        check(k, wave, False, other=[lo] * 200 + [hi] * 313)
        check(k, wave[:191], False)
        check(k, wave[:128] + [lo] * 385, False)
        check(k, wave[:128] + [lo] * 257 + wave[-128:], False)
        check(k, pwm(513, hz=1000), False)
        check(k, [hi if i in (10, 210) else lo for i in range(513)], False)
        for low, high in ((255, hi), (lo, 31936), (lo, lo + 7 * 64)):
            check(k, [high if x == hi else low for x in wave], False)
        for _ in range(32):
            check(k, [lo + round(rng.gauss(0, 512)) for _ in wave], False)
            for density in (0.20, 0.25, 0.50):
                check(k, [hi if rng.random() < density else lo for _ in wave], False)
        for flag in ((SYS + 0x3E + 196 * k, "B", 0), (SYS + 0x38, "B", 0),
                     (SYS + 0x3C, "B", 1), (SYS + 0x54F, "B", 1), (SYS + 0x27A, "B", 1),
                     (SYS + 0x550, "H", 0), (SYS + 0x1C0 + 168 * k, "I", 32),
                     (SYS + 0x50 + 192 * k, "I", 0), (SYS + 0x54 + 192 * k, "I", 1),
                     (SYS + 0x60 + 192 * k, "I", 504), (SYS + 0xE0 + 192 * k, "I", 16),
                     (SYS + 0x2C4, "I", 201000), (SYS + 0x454, "I", 47505),
                     (ADC_RATE, "Q", 0), (TIMEBASE, "B", 27), (p["confirmRange"], "B", 1)):
            check(k, wave, False, flags=[flag])
    print(f"Meter preview: {counts[1]} dense PWM, {counts[0]} protected/irregular records OK")


def decisions(image):
    # Feed the exact data contract that rememberMeter publishes. Keep the
    # actual R41 entry/exit code, per-input checks and timing setup active.
    def run(readings, *, tb=27, prior=MHZ, enabled=(1, 1), flags=()):
        b = Precision(image, tb, prior=prior)
        for k in range(2):
            b.w(SYS + 0x3E + 196 * k, "B", enabled[k])
        b.command(1)
        for address, fmt, value in flags:
            b.w(address, fmt, value)
        states = []
        for j, pair in enumerate([(None, None), *readings]):
            if j:
                frame = 934 + j
                b.w(FRAME, "I", frame)
                b.w(p["lastMeter"], "I", frame)
                for k, hz in enumerate(pair):
                    if hz is not None:
                        b.w(p["sampleId"] + 4 * k, "I", frame)
                        b.w(METER + 121 + 128 * k, "B", 1)
                        b.w(FREQ + 8 * k, "d", hz)
            for _ in range(2):
                b.call(p["beforeFrame"] - BASE)
            b.call(0x3E708)
            states.append(b.r(TIMEBASE, "B"))
        b.close()
        assert b.r(TIMEBASE, "B") == tb
        return states

    dc = (0, 0)
    assert run([MHZ] * 4) == [27] * 3 + [19] * 2
    assert run([MHZ] * 4, prior=dc) == [32] * 3 + [19] * 2
    assert run([MHZ] * 4, tb=18) == [18] * 5
    assert run([dc] * 4) == [27] * 5
    assert run([(None, 1000000)] * 4) == [27] * 5
    for absent in (0, 1):
        active = (absent, 1 - absent)
        data = tuple(1000000 if x else 0 for x in active)
        assert run([data] * 4) == [27] * 3 + [19] * 2
        assert run([data] * 4, enabled=active) == [27] * 3 + [19] * 2
        assert run([tuple(1000000 if x else 1000 for x in active)] * 5) == [27] * 6
        assert run([tuple(1000000 if x else 100000 for x in active)] * 5) == [27] * 3 + [22] * 3
    assert run([MHZ, dc] * 3) == [27] * 7
    # A bad first change must not oscillate even if the original
    # timebase immediately reports the same high frequency again.
    assert run([MHZ] * 3 + [dc] * 3 + [MHZ] * 4) == [27] * 3 + [19] * 3 + [27] * 5
    for low in (dc, (1000, 0), (0, 1000), (1000, 1000133), (1000133, 1000)):
        assert run([MHZ] * 6 + [low] * 3 + [MHZ] * 3) == [27] * 3 + [19] * 6 + [27] * 3 + [19]
        assert run([MHZ] * 3 + [dc] * 3 + [MHZ] * 15 + [low] * 3 + [MHZ] * 3) == (
            [27] * 3 + [19] * 3 + [27] * 21 + [19])
    # Five measured periods are enough to keep the current record.
    assert run([MHZ] * 6 + [(500000, 0)] * 5) == [27] * 3 + [19] * 9
    # Two isolated losses never trigger a return. If R41 itself first
    # selected 20 ms/div, recover that value until the user exits.
    assert run([MHZ] * 6 + [dc] * 2 + [MHZ] * 6) == [27] * 3 + [19] * 12
    assert run([MHZ] * 6 + [dc] * 3 + [MHZ] * 3, prior=dc, tb=18) == (
        [32] * 3 + [19] * 6 + [32] * 3 + [19])
    avg = [(None, None)] * 3 + [MHZ]
    assert run(avg * 3, flags=[(0x430606F8, "I", 1)]) == [27] * 12 + [19]
    for flag in ((0x430606F0, "I", 1), (SYS + 0x3C, "B", 1), (SYS + 0x27A, "B", 1)):
        assert run([MHZ] * 4, flags=[flag]) == [27] * 5
    print("Meter: fresh records, stale data, disabled input, DC, AVG4, mixed rates and no hunting OK")


def boundaries(image):
    b = Precision(image)
    # This direct injection bypasses the normal acquisition commit.
    b.w(0x40076f34, "Ii", b.r(SYS + 0x50, "I"), b.r(SYS + 0x60, "i"))
    b.w(SYS + 0x454, "I", 600)
    b.w(SYS + 0x2C4, "I", 0)
    for mode, stopped in ((1, False), (2, False), (2, True)):
        b.w(MODE, "I", mode)
        b.w(SYS + 0x3C, "B", int(stopped))
        for lo, hi in ((0, 10000), (1, 10000), (255, 10000), (256, 10000),
                       (10000, 31935), (10000, 31936), (10000, 32191), (10000, 32192)):
            b.m.mem_write(DATA, struct.pack("<60H", *([lo] * 30 + [hi] * 30)) * 10)
            b.call(SAMPLE1, 0)
            bad = lo == 0 or hi >= 32192 or (mode == 2 and not stopped and (lo < 256 or hi >= 31936))
            assert b.r(METER + 121, "B") == (4 if bad else 1), (mode, stopped, lo, hi)
    print("Meter: clipping thresholds on both rails, compact and stopped readings OK")


def replay(image, archive):
    from plus.meter_numeric_test import recorded_pair
    b = Precision(image)
    with gzip.open(archive, "rt", encoding="utf-8") as f:
        for line in f:
            q = json.loads(line)
            assert q["boxcar"] == 1
            recorded_pair(b,q)
    print("Meter: raw replay", archive, "OK")


if __name__ == "__main__":
    image = OUT.read_bytes()
    assert sha(image) == PLUS_SHA
    boundaries(image)
    decisions(image)
    acquire(image)
    for path in sys.argv[1:]:
        if path == "--probe":
            probe(image)
            preview_guard(image)
        elif path == "--cycle":
            cycle(image)
            wake_from_dc(image, 0)
            wake_from_dc(image, 1)
        else:
            replay(image, path)
