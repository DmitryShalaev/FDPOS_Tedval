"""Exercise the actual acquisition loop, timing, paired copies and DPA9 over EP0.

A fake FPGA supplies the per-record trigger latch and the converted Q6
buffers immediately before the normal measurement / copy stage.
"""
import math
import struct

from unicorn import UC_HOOK_CODE

from plus.armtest import BASE, SYS, TOUCH
from plus.extend import EXT, loadpart
from plus.measure_test import DISPLAY, INSTANT, SUM, read
from plus.pack import PLUS_SHA, sha
from plus.paths import OUT
from plus.pc_usb_test import Bus

EMPTY = (b"DPA9",) + (0,) * 7
CH = (0x42AC7CF4, 0x42B29F44)
N = 952


class SegmentBus(Bus):
    def __init__(self, image):
        super().__init__(image)
        self.deadlines = []
        self.rows = []
        self.source = []
        self.pairs = []
        self.interrupt = 0
        # The real 0x413c8 loop, per-iteration bank table and every
        # downstream reader run normally. No GPIO, ADC or clock required.
        for pc in (0x4D18C, 0x42CF0, 0x49B08, 0x3F160, 0x63F04, 0x63CD0, 0x63CB0,
                   0x4A510, 0x63328, 0x5F1F0, 0x4C544, 0x6338C, 0x3FA10,
                   0x3FB90, 0x40030, 0x405E0, 0x3FE14, 0x3FFE4, 0x40114, 0x4003C,
                   0x4006C, 0x40F18, 0x40FC4, 0x403AC, 0x41A4C):
            self.fake(pc, lambda *_: 0)
        self.fake(0x3F948, lambda n, *_: self.deadlines.append(n))
        self.fake(0x3FCC0, lambda *_: self.w(SYS + 0x38, "B", 1))
        self.fake(0x3FAE4, self.adc)
        self.m.hook_add(UC_HOOK_CODE, self.before_filter,
                        begin=BASE + 0x41324, end=BASE + 0x41324)
        for o, v in ((0x3C, 0), (0x3E, 1), (0x102, 1), (0x28, 0), (0x27A, 0),
                     (0x27B, 0), (0x27C, 0), (0x54F, 0), (0x275, 1), (0x660, 0)):
            self.w(SYS + o, "B", v)
        self.w(SYS + 0x27E, "H", 250)
        self.w(SYS + 0x570, "Q", 0)
        for k in (0, 192):
            self.w(SYS + 0x60 + k, "I", 250)
            self.w(SYS + 0x50 + k, "Q", 200000)

    def report(self):
        return struct.unpack("<4s7I", self.request(0x60, 0, 32))

    def arm(self, tb=13):
        self.call(0x3BE50, tb)
        self.call(0x3E708)
        assert self.deadlines[-1] == self.r(SYS + 0x30, "Q")
        return self.deadlines[-1]

    def adc(self, *_):
        i = len(self.source)
        triggered = self.rows[i]
        self.w(SYS + 0x279, "B", triggered)
        if self.interrupt == i + 1:
            self.w(TOUCH + 0x15, "B", 1)
        pair = []
        for k in (0, 1):
            # Distinct captures on both inputs. A large outlier is real
            # when the device reports a trigger and must not be erased.
            low, high = (6080, 25920) if not k else (8000, 24000)
            if not triggered:
                low = high = 5200 if not i % 2 else 26000
            samples = [low + i] * (N // 2) + [high + i] * (N // 2)
            if i == 7 and triggered:
                samples[600] = 30000
            data = struct.pack("<952H", *samples)
            self.m.mem_write(self.r(SYS + 0x7B4 + 4 * k, "I"), data)
            pair.append(data)
        self.source.append(tuple(pair))

    def before_filter(self, cpu, pc, _size, _data):
        # The subsequent factory filter has its own rounding. Compare the
        # full input to the filter here, including both ends of each record.
        n = self.r(SYS + 0x550, "H")
        for i in range(n):
            pos = self.r(SYS + 0x2C4 + 4 * i, "I")
            assert pos == i * N and self.r(SYS + 0x454 + 4 * i, "I") == N
            self.pairs.append(tuple(bytes(cpu.mem_read(ch + 2 * pos, 2 * N)) for ch in CH))

    def capture(self, flags, *, tb=13, interrupt=0, stock=False, via_gate=False):
        self.rows = flags
        self.source, self.pairs = [], []
        self.interrupt = interrupt
        self.w(TOUCH + 0x15, "B", 0)
        self.arm(tb)
        assert self.r(SYS + 0x550, "H") == len(flags)
        assert self.r(SYS + 0x2B0, "I") == N
        # Only the ADC source is synthetic. Point the normal work pointers
        # at the two original 51000-word work areas.
        a = 0x42C62AF4 + (51000 - N)
        self.w(SYS + 0x7B4, "III", a, a + 102000, N)
        self.w(SYS + 0x644, "H", 0)
        target = len(flags) if stock or not sum(flags) else sum(flags)
        self.w(SYS + 0x86E, "HH", target, target)
        self.w(SYS + 0x872, "BB", 0, 0)
        if via_gate:
            self.gate('sample_scope')
        else:
            self.call(0x413C8)
        m = len(self.source)
        assert m == len(flags) if not interrupt else interrupt <= m <= len(flags)
        assert self.r(SYS + 0x7B4, "I") == a and self.r(SYS + 0x7B8, "I") == a + 102000
        triggered = sum(flags[:m])
        expected = [p for i, p in enumerate(self.source) if flags[i] or not triggered or stock]
        assert self.pairs == expected
        assert self.r(SYS + 0x550, "H") == len(expected)
        assert self.r(SYS + 0x2C0, "I") == N * len(expected)
        if stock:
            return
        assert self.r(SYS + 0x5D0, "H") == len(expected)
        first = self.report()
        assert first == self.report() and first[0] == b"DPA9" and first[1]
        assert first[3:7] == (len(flags), m, triggered, len(expected)), first
        for k, uv in enumerate((984126, 793650)):
            values = read(self, DISPLAY, k)
            if triggered and not interrupt:
                assert values[5] >= uv - 1 and values[6:] == (0,) * 6, values
            if len(flags) == 24 and not triggered:
                assert values[5] == 0
        return first


class LateEdges(SegmentBus):
    """Model the observed Auto latch during the end of a forced capture."""

    def adc(self, *_):
        # The 500 us/div, two-channel preset has three 23752-word pairs.
        n, i = self.r(SYS + 0x2B0, "I"), len(self.source)
        assert n == 23752
        self.w(SYS + 0x279, "B", 1)
        pair = []
        for k in range(2):
            # One rising edge at 100 Hz, 10% duty. The companion may have
            # any phase, including no transitions within the entire record.
            start = n // 2 + self.shifts[i]
            low, high = (6500 + i, 25700 + i) if not self.falling else (25700 + i, 6500 + i)
            samples = [low] * n
            if k == self.input:
                stop = min(n, start + self.width)
                samples[start:stop] = [high] * (stop - start)
            raw = struct.pack(f"<{n}H", *samples)
            self.m.mem_write(self.r(SYS + 0x7B4 + 4 * k, "I"), raw)
            pair.append(raw)
        self.source.append(tuple(pair))

    def before_filter(self, cpu, pc, _size, _data):
        n = self.r(SYS + 0x2B0, "I")
        for i in range(self.r(SYS + 0x550, "H")):
            pos = self.r(SYS + 0x2C4 + 4 * i, "I")
            assert pos == i * n and self.r(SYS + 0x454 + 4 * i, "I") == n
            self.pairs.append(tuple(bytes(cpu.mem_read(ch + 2 * pos, 2 * n)) for ch in CH))

    def check(self, shifts, kept, *, source=0, falling=0, offset=0, special=0, width=4750):
        self.input, self.falling, self.shifts, self.width = source, falling, shifts, width
        self.source, self.pairs = [], []
        self.w(SYS + 0x27B, "BB", falling, source)
        self.arm(27)
        self.w(SYS + 0x570, "q", offset)
        self.w(0x4305DCC0, "I", special)
        n = self.r(SYS + 0x2B0, "I")
        assert self.r(SYS + 0x550, "H") == len(shifts)
        a = 0x42C62AF4 + (51000 - n)
        self.w(SYS + 0x7B4, "III", a, a + 102000, n)
        self.w(SYS + 0x644, "H", 0)
        self.w(SYS + 0x86E, "HHBB", 1, 1, 0, 0)
        self.call(0x413C8)
        report = self.report()
        expect = kept or range(len(shifts))
        assert report[3:7] == (3, 3, len(kept), len(expect)), (shifts, report)
        assert self.pairs == [self.source[j] for j in expect]
        assert self.r(SYS + 0x2C0, "I") == n * len(expect)
        return report


class Plateaus(LateEdges):
    """Late or forced banks may sit entirely inside the trigger band."""

    def adc(self, *args):
        super().adc(*args)
        if len(self.source) == 2:
            return
        n = self.r(SYS + 0x2B0, "I")
        level = 16000
        if not self.weak:
            level += 64 if len(self.source) == 1 else 0
        data = struct.pack(f"<{n}H", *([level] * (n//2) +
                                        [level + self.weak] * (n//2)))
        pair = list(self.source[-1])
        pair[self.input] = data
        self.source[-1] = tuple(pair)
        self.m.mem_write(self.r(SYS + 0x7B4 + 4*self.input, "I"), data)


def late_trigger(image):
    all_three = [0, 1, 2]
    t = Plateaus(image)
    for channel in (0, 1):
        t.weak = 0
        t.check([0, 0, 0], [1], source=channel)
        t.weak = 1
        t.check([0, 0, 0], all_three, source=channel)
    print("Flat trigger-band records excluded, one-Q6 transitions retained on CH1/CH2")
    t = LateEdges(image)
    # Left and right offsets seen in real records, in units of Q6 samples.
    late = [8800, 0, 9200]
    t.check(late, [1])
    t.check(late, [1], source=1, falling=1)
    assert t.check([8900, 1350, 0], [2])[7] == 30168
    t.check([0, 5100, 0], [0, 2], width=1)  # genuine single-sample pulses
    t.check(late, all_three, offset=-500000000)
    t.check(late, all_three, offset=500000000)
    t.check(late, all_three, special=1)
    t.check([0, 1, -3], all_three)
    t.check([9200, 8300, 8800], [])  # never conceal free-running data
    print("Late FPGA trigger, both inputs and slopes, one-word pulse, offsets and fallback OK")


class TriggerBus(SegmentBus):
    def adc(self, *_):
        samples, flag = self.next_forced or (self.samples, 1)
        self.next_forced = None
        self.w(SYS + 0x279, "B", flag)
        self.m.mem_write(self.r(SYS + 0x7B4 + 4 * self.ch, "I"), samples)

    def acquire(self, samples, limit=0, forced=None):
        self.samples, self.next_forced = samples, forced
        self.clock(30)
        self.call(0x3E708)  # 0x3BE50 would also reset the group limit
        self.w(SYS + 0x644, "H", 0)
        if limit:
            self.w(SYS + 0x86E, "HHBB", limit, limit, 0, 0)
        self.call(0x413C8)
        return read(self, DISPLAY, self.ch)

    def select(self, mode):
        self.w(0x42E61FF8 + 0x5B6 + 10 * mode, "B", 2)
        self.call(0x53940)
        assert self.r(SYS + 0x27A, "B") == mode


def normal_transition(image):
    for row, ch, sign in ((12, 0, 1), (13, 1, -1)):
        t = TriggerBus(image)
        t.ch = ch
        for pc in (0x2F8E0, 0x3CD44, 0x3CE50):
            t.fake(pc, lambda *_: 0)
        for offset, value in ((0x3E, 1-ch), (0x102, ch), (0x27C, ch),
                              (0x27B, int(sign < 0)), (0x660, 8 if row == 13 else 0)):
            t.w(SYS + offset, "B", value)
        t.arm(row)
        a = 0x42C62AF4 + (51000 - N)
        t.w(SYS + 0x7B4, "III", a, a + 102000, N)
        rate = t.r(SYS + 0x530, "Q") / 1000

        def q6(f):
            return struct.pack("<952H", *(round(16000 + sign * f(i)) for i in range(N)))

        edge = q6(lambda i: 10184 * math.tanh((i - 476) / (rate * 6.4e-9)))
        ripple = q6(lambda i: -10184 + 300 * math.sin(math.tau * i * 386.55e6 / rate))
        sine = q6(lambda i: 10000 * math.sin(math.tau * i * 100e6 / rate))
        assert t.acquire(sine, 24)[6] == 10**11
        # A forced Auto record at the open trigger menu can enter the sum.
        t.w(TOUCH + 31, "B", 17)
        t.acquire(edge, 25, (ripple, 0))
        assert t.r(SYS + 0x86A + 2 * ch, "H") == 24 and read(t, SUM, ch)[6] > 0
        t.select(2)
        t.w(TOUCH + 31, "B", 0)
        first = t.acquire(edge)
        assert first == read(t, INSTANT, ch) and first[6:] == (0,) * 6
        assert t.r(SYS + 0x582, "H") == 6 and t.r(SYS + 0x586, "H") == 1
        assert t.acquire(ripple, 1)[6:] == (0,) * 6
        t.acquire(sine, 2)
        assert read(t, INSTANT, ch)[6] == 10**11
        mixed = t.acquire(edge)
        assert mixed[6:] == (0,) * 6 and mixed[5] > 900000
        assert t.acquire(sine, 1)[6] == 10**11
        t.select(1)
        assert t.acquire(edge, 24)[6:] == (0,) * 6 and t.r(SYS + 0x3C, "B") == 1
        t.w(SYS + 0x3C, "B", 0)
        assert t.acquire(sine, 24)[6] == 10**11 and t.r(SYS + 0x3C, "B") == 1
    print("Auto / Normal / Single, both channels, both slopes and 100 MHz OK")


class PulseBus(TriggerBus):
    def adc(self, *_):
        self.w(SYS + 0x279, "B", 1)
        for ch, enable in enumerate((0x3E, 0x102)):
            if self.r(SYS + enable, "B"):
                self.m.mem_write(self.r(SYS + 0x7B4 + 4 * ch, "I"), self.samples)

    def before_filter(self, *_):
        assert self.r(SYS + 0x550, "H") == self.r(SYS + 0x586, "H")

    def pulse(self, hz, duty, phase=0, limit=0):
        n = self.r(SYS + 0x2B0, "I")
        a = 0x42C62AF4 + (51000 - n)
        self.w(SYS + 0x7B4, "III", a, a + 102000, n)
        period = self.r(SYS + 0x530, "Q") // (1000 * hz)
        # Half-sample phase increments at a given ADC rate.
        data = [26080 if (2 * i - n - phase) % (2 * period) * 100 < 2 * period * duty
                else 5920 for i in range(n)]
        return self.acquire(struct.pack(f"<{n}H", *data), limit)


def pwm_transition(image):
    t = PulseBus(image)
    for pc in (0x2F684, 0x3D6E4, 0x41324):
        t.fake(pc, lambda *_: 0)  # touch sampler, repaint, display filter
    t.ch = 0
    t.w(SYS + 0x27A, "3B", 2, 0, 1)
    t.arm(18)
    t.pulse(10**6, 75)
    t.pulse(10**6, 75, limit=3)
    t.pulse(10**6, 75)
    assert t.r(SYS + 0x86C, "H") == 2
    for enabled, span, expected in ((0, 4752, 2505), (1, 1904, 2500)):
        t.w(0x42E61FF8 + 0x3C2, "B", 2)
        t.call(0x531B0)  # CH2 settings button, including outputs_apply
        assert t.r(SYS + 0x102, "B") == enabled and t.r(SYS + 0x2B0, "I") == span
        assert t.r(SYS + 0x586, "H") == 0
        t.pulse(10**6, 25)
        assert t.r(SYS + 0x586, "H") == 1
        for ch in range(2):
            assert not any(read(t, SUM, ch))
            if ch <= enabled:
                v = read(t, DISPLAY, ch)
                assert v == read(t, INSTANT, ch) and v[6] == 10**9 and v[10] == expected

    t.arm(24)
    assert t.pulse(10000, 1)[10] == 101
    t.pulse(10000, 1, limit=3)
    t.pulse(10000, 1, phase=1)
    v = t.pulse(10000, 1, phase=1)
    assert v[6:] == (10000000, 100000000, 996491, 99003509, 100, 9900)
    t.pulse(10000, 1, limit=3)
    t.pulse(10000, 0)
    assert t.pulse(10000, 0)[6:] == (0,) * 6
    print("CH2 off/on, Normal history, 25% at 1 MHz and 1% at 10 kHz OK")


def interrupted_group(image, syms):
    """Keep a stopped result, never combine two old records with a new one."""
    for stop in (True, False):
        t = PulseBus(image)
        for pc in (0x41324, 0x72E14):  # display filter and touch sampler
            t.fake(pc, lambda *_: 0)
        t.w(SYS + 0x27A, "3B", 2, 0, 0)
        t.w(SYS + 0x27E, "h", 300)
        t.arm(18)
        n = t.r(SYS + 0x2B0, "I")
        a = 0x42C62AF4 + (51000 - n)
        t.w(SYS + 0x7B4, "III", a, a + 102000, n)

        def capture(width=285, high=26080):
            t.samples = struct.pack(f"<{n}H", *(high if i % 380 < width else 16000 for i in range(n)))
            t.clock(30)
            t.call(0x3E708)
            t.w(SYS + 0x644, "H", 0)
            t.gate("sample_scope")  # real 0x419CC dispatcher and 0x41918 veneer
            t.call(syms["publishMeter"] - BASE, 1)
            return t.request(0x60, 1, 248)

        old = capture()
        t.w(SYS + 0x86E, "HHBB", 3, 3, 0, 0)
        capture()
        capture()
        assert t.r(SYS + 0x86A, "I") == 0x00020002
        if stop:
            for state in (1, 0):
                t.w(0x42E61FF8 + 0x5C, "B", 2)
                t.call(0x52280)
                assert t.r(SYS + 0x3C, "B") == state
                t.w(TOUCH + 23, "B", 0)
                if state:
                    assert capture()[24:] == old[24:]
                    assert read(t, DISPLAY, 0)[2:4] == (375000, 433013)
        else:
            for op in (1, 2):
                assert t.request(0x5F, op, 4) == bytes([op]) + b"AK9"
                t.poll()
                assert t.r(0x430606DC, "I") == (2 if op == 1 else 0)
                if op == 1:
                    t.call(syms["renderFrame"] - BASE, 0)
                    assert t.r(syms["lcdMeter"], "I") == 2
        packet = capture(95, 21040)
        assert t.r(SYS + 0x586, "H") == 1
        for ch in range(2):
            v = read(t, DISPLAY, ch)
            assert v == read(t, INSTANT, ch) and not any(read(t, SUM, ch))
            assert v[:6] == (250000, 0, 62500, 125000, 250000, 250000) and v[10] == 2500
            assert struct.unpack_from("<12q", packet, 40 + 112 * ch) == v
    print("Normal STOP/RUN and meter exit discard incomplete groups on CH1/2 and DPW9")


def trigger_centres(image, syms):
    """The white button and DPO share a bounded Q6 ordinate calculation."""
    from plus.armtest import DATA

    t = SegmentBus(image)
    centre = syms["triggerCenter"] - BASE
    invalid = 0xFFFFFFFF

    def level(row, lo=2, hi=0):
        data = struct.pack(f"<{len(row)}H", *row)
        t.m.mem_write(DATA, data)
        result = t.call(centre, DATA, len(row), lo, hi)
        assert bytes(t.m.mem_read(DATA, len(data))) == data
        return result

    for n in (0, 201001):
        assert t.call(centre, DATA, n, 2, 0) == invalid
    assert t.call(centre, 0, 1, 2, 0) == invalid
    for v in (0, 1, 163 * 64, 503 * 64):
        assert level([v]) == v
        assert level([v] * 952, 1, 0) == invalid
    weak = [160 * 64, 167 * 64 + 63] * 476
    assert level(weak) == 163 * 64 + 63 and level(weak, 1, 0) == invalid
    assert level(weak, min(weak), max(weak)) == 163 * 64 + 63
    assert level([42 * 64, 50 * 64] * 4, 1, 0) == 46 * 64
    for low, high, base, factor, target in ((300, 319, 318, 20, 421), (141, 170, 169, 10, 386)):
        row = [low * 64, high * 64] * 476
        mid = level(row)
        assert mid == level(row, min(row), max(row)) == (low + high) * 32
        assert 251 - (mid - base * 64) * factor // 64 == target
    assert level([0, 503 * 64 + 1]) == invalid
    # A single extreme must not move either of two well resolved rails
    # outside the 30% search bands. Retain the Q6 fraction of both rails.
    for low, high in ((300, 340), (132, 178)):
        for fraction in (0, 24):
            row = [low * 64 + fraction] * 2000 + [high * 64 + fraction] * 8000
            target = (low + high) * 32 + fraction
            for index, spike in ((-3, 439), (0, 42)):
                row[index] = spike * 64
                assert level(row) == target
            row[-3] = high * 64 + fraction
            assert level(row) == target
    assert level([300 * 64] + [340 * 64] * 200999) == 320 * 64
    assert level([300 * 64, 340 * 64]) == 320 * 64
    for n in (952, 23752, 201000):
        row = [64 * (184 if i % 100 else 387) for i in range(n)]
        row[23], row[101] = 153 * 64, 415 * 64
        assert level(row) == level(row, min(row), max(row)) == 285 * 64 + 32
    print("Q6 centre, weak/DC policy, explicit bounds, 1-201000 samples OK")


def trigger_shapes(image):
    """Compare the ARM midpoint with the geometric centre of known shapes."""
    from plus.measure_test import DATA, MEASURE, instrument

    t = instrument(image)
    n, period = 23752, 4750
    t.w(SYS + 0x1BC, "I", 6)
    t.w(SYS + 0x1C0, "I", 64)
    t.w(SYS + 0x20, "H", 63)
    t.w(SYS + 0x632, "H", 9)
    t.w(SYS + 0x7BC, "I", n)
    t.w(SYS + 0x558, "I", 25)
    t.w(SYS + 0x1C, "H", 95)
    t.w(SYS + 0x590, "Q", 50_000_000)  # 50 us/div, 25 samples per column

    def verify(samples, channel, case):
        zero = 184 - 28 * channel
        raw = [round(64 * (zero + 203 * v)) for v in samples]
        t.m.mem_write(DATA + 0x80000 * channel, struct.pack(f"<{n}H", *raw))
        t.w(SYS + 0x27C, "B", channel)
        t.w(SYS + 0x27E, "H", 0)
        t.w(SYS + 0x50 + 192 * channel, "Q", 1000000)
        t.w(SYS + 0x60 + 192 * channel, "i", zero)
        t.call(MEASURE, channel)
        t.call(0x6382C)
        level = t.r(SYS + 0x27E, "H")
        assert abs(level - (zero + 101.5)) <= 1, (channel, case, level)
        t.call(MEASURE, channel)
        mhz = read(t, INSTANT, channel)[6]
        assert mhz == 10_000_000, (channel, case, level, mhz)

    phase = [i % period for i in range(n)]
    for channel in (0, 1):
        for percent in range(1, 6):
            width = round(period * percent / 100)
            for ramp in (0, round(.8 * width)):
                if ramp:
                    v = [max(0, min(1, i / ramp, (width + ramp - i) / ramp)) for i in phase]
                else:
                    v = [int(i < width) for i in phase]
                for i in range(period, n - width - ramp, period):
                    v[i + ramp] = 1.14
                    v[i + width + ramp] = -.16
                verify([1 - x if channel else x for x in v], channel, (percent, ramp))
        wave = [.5 + .5 * math.sin(math.tau * i / period) for i in phase]
        wave[period + 13] = 1.38 if channel else -.35
        verify(wave, channel, "sine plus isolated spike")
        # Same distorted D pattern as the actual button test below. Call
        # through the original ARM BL and stop just before it saves the
        # level. Only AutoSet can choose a quieter crossing at 70%.
        p = [(i - n // 2) % 190 for i in range(n)]
        lo = 61 - 28 * channel
        ring = [lo + (204 if x < 54 else 140 if x < 96 and x % 2 else 0) for x in p]
        t.m.mem_write(DATA + 0x80000 * channel, struct.pack(f"<{n}H", *(x * 64 for x in ring)))
        t.call(MEASURE, channel)
        t.call(0x6382C)
        assert t.r(SYS + 0x27E, "H") == lo + 102
        t.m.emu_start(BASE + 0x4CE3C, BASE + 0x4CE40, count=2000000)
        assert t.r(SYS + 0x27E, "H") == lo + 142
    print("50% centre on PWM, trapezoids, sine with spike and ringing vs AutoSet OK")


def trigger_mid(image, syms):
    """Run the actual 50% button, paired acquisition, raw trigger search and filter."""
    class MidBus(SegmentBus):
        def adc(self, *_):
            shape = self.shapes.pop(0)
            self.w(SYS + 0x279, "B", int(shape.isupper()))
            if self.touch and len(self.shapes) == 1:
                self.w(TOUCH + 0x15, "B", 1)
            for k, data in enumerate(self.wave[shape.lower()]):
                self.m.mem_write(self.r(SYS + 0x7B4 + 4 * k, "I"), data)

        def before_filter(self, *_):
            pass  # variable record length here, including 23752 points

        def frame(self, shapes, tb=12, touch=False, pp=204):
            self.shapes = list(shapes)
            self.touch = touch
            self.w(TOUCH + 0x15, "B", 0)
            self.arm(tb)
            n = self.r(SYS + 0x2B0, "I")
            assert self.r(SYS + 0x550, "H") == len(shapes)
            self.wave = {}
            for origin in (61, 33):
                lo, hi = origin * 64, (origin + pp) * 64
                a, b = [lo] * (n // 2), [hi] * (n // 2)
                # 100 MHz at 5 ns/div, interpolated to 95 columns/div.
                phases = [(i - n // 2) % 190 for i in range(n)]
                for key, raw in dict(l=a+a, h=b+b, r=a+b, f=b+a, p=a+[hi]+a[1:],
                                     x=[lo + (i*19+23) % 17 - 8 for i in range(n)],
                                     y=[hi + (i*19+23) % 17 - 8 for i in range(n)],
                                     j=b+[hi + 48*64]+b[1:], w=b+[hi - 147*64]+b[1:],
                                     c=[hi if p < 95 else lo for p in phases],
                                     d=[hi if p < 54 else hi - 64*64 if p < 96 and p % 2
                                        else lo for p in phases]).items():
                    self.wave.setdefault(key, []).append(struct.pack(f"<{n}H", *raw))
                if tb == 24:
                    # 10 kHz at 47.5 MS/s. Two short excursions past each
                    # plateau made the old 10% or 90% candidate win.
                    delta = origin - 61
                    for key, low in (("o", 160), ("u", 153)):
                        raw = [((387 if i % 4750 < 2375 else 184) + delta) * 64
                               for i in range(n)]
                        raw[2376] = raw[2380] = (low + delta) * 64
                        raw[4751] = raw[4755] = (415 + delta) * 64
                        self.wave.setdefault(key, []).append(struct.pack(f"<{n}H", *raw))
            a = 0x42C62AF4 + (51000 - n)
            self.w(SYS + 0x7B4, "III", a, a + 102000, n)
            self.w(SYS + 0x644, "H", 0)
            self.w(SYS + 0x86E, "HHBB", 1, 1, 0, 0)
            self.call(0x413C8)
            assert len(self.shapes) == int(touch) and self.r(SYS + 0x7B4, "I") == a
            assert self.r(SYS + 0x7B8, "I") == a + 102000
            self.w(TOUCH + 0x15, "B", 0)

    t = MidBus(image)
    t.fake(0x72E14, lambda *_: 0)
    # Math is now a bounded Thumb routine at the original entry.
    assert t.r(BASE + 0x18DE8, "I") == 0xE51FF004
    target = t.r(BASE + 0x18DEC, "I")
    assert target & 1 and BASE + 0x18DF0 <= target < BASE + 0x19838
    for pc, op, dst in ((BASE + 0x4CE3C, 0xEB, BASE + 0x6382C),
                        (BASE + 0x52488, 0xEA, t.gate_symbols["trigger_mid"])):
        assert t.r(pc, "I") == op << 24 | ((dst - pc - 8) // 4 & 0xFFFFFF)

    def button():
        t.w(0x42E61FF8 + 0x98, "B", 2)
        t.call(0x52280)
        assert not t.r(0x42E61FF8 + 0x98, "B")
        return t.r(SYS + 0x27E, "H")

    level = SYS + 0x27E
    t.w(level, "H", 189)
    t.frame("l" * 12 + "h" * 12)
    t.call(0x6382C)
    assert t.r(level, "H") == 265  # stock chooses the last, high rail
    for tb, ch, shapes, target in (
        (12, 0, "l" * 12 + "h" * 12, 163), (12, 0, "h" * 24, 189),
        (12, 0, "R" + "h" * 23, 163), (13, 1, "F" + "l" * 23, 135),
        (12, 0, "P" + "h" * 23, 163), (12, 0, "C" * 24, 163),
        (12, 0, "D" + "h" * 23, 163),
        # Free run. One spike in the last record can either move a
        # peak or make just that record appear to span both rails.
        (12, 0, "l" * 12 + "h" * 11 + "j", 163),
        (12, 0, "l" * 12 + "h" * 11 + "w", 163),
        (12, 1, "j" + "h" * 11 + "l" * 12, 135),
        (24, 0, "O" * 4, 285), (24, 0, "u" * 4, 285),
        (24, 1, "U" * 4, 257), (24, 1, "o" * 4, 257),
        (28, 1, "hl", 135),
    ):
        t.w(level, "H", 189)
        t.w(SYS + 0x27C, "B", ch)
        assert button() == 189 and t.r(syms["midSource"], "I") == ch + 1
        t.frame(shapes, tb)
        assert t.r(level, "H") == target, (shapes, t.r(level, "H"))
        assert not t.r(syms["midSource"], "I") and t.r(SYS + 0x588, "B") == tb
        if shapes[0] == "C":
            assert read(t, INSTANT, 0)[6] == 100_000_000_000
    # 500 us/div, only two of three segments arrived before the tap.
    # Subpixel ripple on the last rail alone creates thousands of edges.
    t.w(SYS + 0x27C, "B", 0)
    for shapes, target, kept in (("xyy", 163, 2), ("yyy", 189, 2), ("xRy", 163, 1)):
        t.w(level, "H", 189)
        assert button() == 189
        t.frame(shapes, 27, touch=True)
        assert t.report()[3:7] == (3, 2, 2 - kept, kept)
        assert t.r(level, "H") == target
        if kept == 2:
            assert t.r(SYS + 0xB30, "I") == 0 and t.r(SYS + 0xB38, "I") > 1000
    # A mode or channel change must not leave the deferred request armed.
    t.w(SYS + 0x27C, "B", 0)
    t.w(level, "H", 189)
    button()
    t.w(SYS + 0x27C, "B", 1)
    t.frame("R" * 24)
    assert t.r(level, "H") == 189 and not t.r(syms["midSource"], "I")
    for addr, value in ((SYS + 0x3C, 1), (SYS + 0x27A, 2), (SYS + 0x27A, 1),
                        (SYS + 0x28, 1), (SYS + 0x54F, 1), (SYS + 0x652, 1),
                        (SYS + 0x102, 0), (t.gate_symbols["ready"], 0)):
        old = t.r(addr, "B")
        t.w(addr, "B", value)
        t.w(level, "H", 189)
        assert button() == 135 and not t.r(syms["midSource"], "I")
        t.w(addr, "B", old)
    t.frame("R", 29)
    t.w(level, "H", 189)
    assert button() == 135 and not t.r(syms["midSource"], "I")

    # Use the actual layout, right-column renderer, gesture recognizer and
    # 0x52098 poll. Changing gain must not consume the next 50% tap.
    t = MidBus(image)
    t.w(0x40095498, "I", 0x41000000)
    t.call(0x3CF88)
    t.w(TOUCH + 24, "9B", 5, 4, 1, 2, 3, 4, 5, 0, 0)
    t.w(SYS + 0x41, "B", 8)
    t.w(SYS + 0x664, "B", 0)
    t.fake(0x3CDC0, lambda *_: 0)
    t.call(0x1A708)
    t.w(level, "H", 264)
    t.frame("R" * 24, pp=408)

    def tap(y):
        for event in (1, 0, 0, 2):
            t.w(TOUCH, "6HBB", 987, y, 987, y, 987, y, event, int(event != 2))
            t.poll()

    pending = syms["midSource"]
    for y, gain, pp, expected in ((410, 7, 204, 163), (260, 8, 408, 265)):
        tap(y)
        assert t.r(SYS + 0x41, "B") == gain
        tap(484)
        t.call(syms["beforeFrame"] - BASE)
        assert t.r(pending, "I") == 1
        t.frame("lh" * 12, pp=pp)
        assert t.r(level, "H") == expected and not t.r(pending, "I")
    for addr, value in ((SYS + 0x3C, 1), (SYS + 0x28, 1), (SYS + 0x27A, 2),
                        (SYS + 0x652, 1), (SYS + 0x27C, 1), (SYS + 0x3E, 0),
                        (TOUCH + 24, 11)):
        tap(484)
        assert t.r(pending, "I") == 1
        old = t.r(addr, "B")
        t.w(addr, "B", value)
        t.call(syms["beforeFrame"] - BASE)
        assert not t.r(pending, "I")
        t.w(addr, "B", old)
    t.frame("lh" * 12)
    assert t.r(level, "H") == 265  # no delayed application after resume
    print("50% on CH1/2, isolated edges, one-sample pulse, 100 MHz, ringing, 1/2/24 records OK")


def main():
    image = OUT.read_bytes()
    assert sha(image) == PLUS_SHA
    flags = [0, 0, 1, 1] * 6
    for tb in (12, 13, 15, 16):
        t = SegmentBus(image)
        assert t.report() == EMPTY
        assert t.request(0x60, 1, 32) is None and t.request(0x60, 0, 31) is None
        record = t.capture(flags, tb=tb)
        assert record[1] == 1 and record[7] == 1250
        assert t.deadlines[-1] == 148437
    print("Auto 5/10/50/100 ns, paired segments, true outlier, Q6 and EP0 OK")
    t = SegmentBus(image)
    for flags in ([1] * 24, [0] * 23 + [1], [1] + [0] * 23, [0] * 24):
        begin = len(t.deadlines)
        report = t.capture(flags)
        if not any(flags[:-1]):
            assert report[7] == 25004
            assert t.deadlines[begin:] == [148437, 2969188, 148437]
        else:
            assert report[7] == 1250 and t.deadlines[begin:] == [148437]
    assert t.deadlines[-1] == 148437
    assert t.capture([0] * 24)[7] == 417 and t.deadlines[-1] == 49479
    assert t.capture([1] * 24)[7] == 417
    assert t.capture([1] * 24)[7] == 1250
    _, syms = loadpart("panel", EXT)
    t.w(syms["sequenceDpo"], "I", 0xFFFFFFFF)
    assert t.capture([1] * 24, interrupt=5)[1] == 1
    t.w(TOUCH + 0x15, "B", 0)
    # A full frame of forced samples must never complete a partially
    # accumulated triggered result and vice versa.
    t.w(SYS + 0x86A, "HH", 1, 1)
    for k in (0, 1):
        t.w(SYS + SUM + 96 * k, "12q", *([10**12] * 12))
    t.capture([0] * 24)
    assert abs(read(t, DISPLAY, 0)[2]) < 600000
    print("First/last trigger, all timeout, adaptive wait, touch break, source change and wrap OK")
    t = SegmentBus(image)
    for offset, value in ((0x27A, 2), (0x27A, 1), (0x54F, 1), (0x275, 0), (0x652, 1)):
        t.w(SYS + offset, "B", value)
        t.arm()
        assert t.r(syms["requestedDpo"], "I") == 0
        t.w(SYS + offset, "B", int(offset == 0x275))
    t.w(t.gate_symbols["ready"], "I", 0)
    t.capture([0, 1] * 12, stock=True)
    assert t.deadlines[-1] == 49479 and t.request(0x60, 0, 32) == "stock"
    print("Normal / Single / XY and original capture with missing extension OK")
    normal_transition(image)
    pwm_transition(image)
    interrupted_group(image, syms)
    late_trigger(image)
    trigger_centres(image, syms)
    trigger_shapes(image)
    trigger_mid(image, syms)


if __name__ == "__main__":
    main()
