"""Independent signal checks for the installed CH2/CH1 display, Cortex-A7.

The oracle for tones uses projection on a known complex sinusoid. Pulse
expectations follow directly from the two input levels, duty and edge time.
Only optional profiling counts individual guest instructions.
"""
import argparse
import cmath
import math
import random
import struct
from collections import Counter

from unicorn import UC_HOOK_CODE

from plus.adc_test import CAL, DST, configure
from plus.armtest import BASE, SYS, TOUCH
from plus.csi_test import Analog, lanes
from plus.event_stop_test import button
from plus.events_test import Capture, FRAME, fixture
from plus.extend import loadpart, EXT
from plus.module_arm import STATE
from plus.module_test import example
from plus.pack import PLUS_SHA, sha
from plus.paths import OUT

WAIT, CLIP, LOW, SHORT, SPARSE, DRIFT, PAIR, MODE, OK = range(9)
SYMBOLS = loadpart("panel", EXT)[1]
ADDRESS = SYMBOLS["compare"]
MASK = 4
KEY_X, KEY_Y, KEY_W = 20, 277, 176


def call(b, name, *args):
    return b.call(SYMBOLS[name]-BASE, *args)


def result(b):
    return struct.unpack("<II3d", b.m.mem_read(ADDRESS+80, 32))


def observe(b):
    """Observe the installed ELF entries without replacing any instruction."""
    calls = Counter()
    for name in ("firstBank", "compareTrain", "physicalInput", "meterMoments"):
        a = SYMBOLS[name] & ~1
        b.m.hook_add(UC_HOOK_CODE, lambda *_, key=name: calls.update((key,)), begin=a, end=a)
    return calls


def feed(b, rows, fs, scales=(200000, 200000)):
    """Exercise all 51000-word physical buffer boundaries, including padding."""
    n = len(rows[0])
    pad = min(319, (51000 - n)//2)
    raw = n + 2*pad
    b.w(SYS+0x538, "Q", round(1000*fs))
    b.w(SYS+0x2b0, "II", n, raw)
    b.w(SYS+0x7bc, "I", raw)
    for k, row in enumerate(rows):
        assert len(row) == n
        start = DST + 102000*k + ((51000-raw) & ~1)
        b.w(SYS+0x7b4+4*k, "I", start)
        b.w(SYS+0xb60+40*k, "II", max(row), min(row))
        b.w(SYS+0x50+192*k, "Q", scales[k])
        b.w(start, f"{raw}H", *([0]*pad + row + [32192]*pad))
        assert call(b, "physicalInput", k, n) == start + 2*pad
    call(b, "firstBank")
    frame, status, *values = result(b)
    assert frame == (b.r(FRAME, "I")+1) % (1 << 32)
    return status, values


def sine(n, period, lag, offset=(16000, 12000), amplitude=(8200, 4900), *,
         start=.203, noise=0, step=1, seed=10):
    rng = random.Random(seed)
    def channel(k):
        row = []
        for j in range(n):
            angle = math.tau*(start+j/period-k*lag)
            x = offset[k] + amplitude[k]*math.sin(angle)
            if noise:
                x += rng.gauss(0, noise*amplitude[k])
            row.append(round(x/step)*step)
        return row
    return [channel(0), channel(1)]


def error(got, expected, ns):
    gain, delay, phase = got
    db, angle = expected
    return (abs(gain-db), abs(math.remainder(phase-angle, 360)),
            abs(math.remainder(360*delay/ns+angle, 360)))


def projection(rows, period, scales):
    n = len(rows[0])
    assert abs(n/period - round(n/period)) < 1e-8
    ref = [cmath.exp(-1j*math.tau*j/period) for j in range(n)]
    z = [scale * sum(x*w for x,w in zip(row,ref)) for scale,row in zip(scales,rows)]
    h = z[1]/z[0]
    return 20*math.log10(abs(h)), math.degrees(cmath.phase(h))


def tones(b):
    errors = []
    fs = 475e6
    for n, period in ((256, 36), (952, 12), (952, 12.25), (952, 29.3), (952, 96),
                      (952, 294.32), (47504, 231.7), (51000, 75.2)):
        for lag in (-.5, -.43, -.2, 0, .05, .25, .326, .49, .5):
            for scales,dc in (((200000, 200000), (9100, 26200)), ((5000, 5000000), (22800, 5890))):
                rows = sine(n, period, lag, offset=dc)
                status, values = feed(b, rows, fs, scales)
                assert status == OK, (n, period, lag, status)
                gain = 20*math.log10(scales[1]*4900/(scales[0]*8200))
                errors.append(error(values, (gain, -360*lag), period/fs*1e9))
                assert abs(values[2]) <= 180.00001
    db, phase, dt = map(max, zip(*errors))
    assert db < .001 and phase < .3 and dt < .3, (db, phase, dt)
    print(f"CH2/CH1: {len(errors)} analytic tones, max {db:.5f} dB, {phase:.4f} deg, "
          f"time error {dt/360:.6f} periods")

    # Independent estimator with uniform 8-bit-like quantization and Gaussian
    # noise. Choose whole periods for the DFT, including fractional samples.
    scales = (500000, 20000)
    for noise in (0, .012, .04, .20):
        errors = []
        rejected = 0
        for n, period in ((984, 12.3), (1280, 16), (896, 32),
                          (1500, 37.5), (4750, 475), (4750, 4750/12)):
            for seed, lag in enumerate((-.5, -.4, -.203, .05, .1, .326, .49, .5)):
                rows = sine(n, period, lag, noise=noise, step=128, seed=1923+seed)
                status, values = feed(b, rows, fs, scales)
                if status != OK:
                    rejected += 1
                    continue
                errors.append(error(values, projection(rows, period, scales), period/fs*1e9))
        if noise == .20:
            assert rejected == 48
            print("CH2/CH1: 48 heavily disturbed trains rejected")
            continue
        db, phase, dt = map(max, zip(*errors))
        limit = 3 if noise > .02 else 1.6
        assert not rejected and db < .015 and phase < limit and dt < limit, (db, phase, dt)
        print(f"CH2/CH1: {len(errors)} DFT comparisons at {100*noise:g}% noise, "
              f"max {db:.4f} dB, {phase:.3f} deg, time error {dt/360:.5f} periods")


def pulses(b):
    period = 80
    fs = 237.5e6
    cases = 0
    for width in ((40, 40), (7, 46), (68, 13)):
        for lag in (-39, -7, 0, 5, 40):
            heights = (11240, 9061)
            rows = [[3100 + k*700 + heights[k]*((x-17-lag*k) % period < width[k])
                     for x in range(1561)] for k in (0,1)]
            status, values = feed(b, rows, fs)
            rms = [height*math.sqrt(w/period*(1-w/period)) for w,height in zip(width, heights)]
            expected = (20*math.log10(rms[1]/rms[0]), -360*lag/period)
            assert status == OK and max(error(values, expected, period/fs*1e9)) < 1e-8, (status, values)
            cases += 1
    print(f"CH2/CH1: {cases} pulse trains, different duty, polarity of delay and half-period wrap")


def guard_cases(b):
    # A single extreme value outside the signal must not move all crossings.
    rows = sine(1024, 64, .125, start=0)
    rows[1][24] += 8000
    status, (gain, ns, phase) = feed(b, rows, 100e6)
    assert status == OK and abs(phase+45) < .02, (gain, ns, phase)
    cases = []
    def add(row, state):
        cases.append(([rows[0], row], state))
    for value in (0, 32192, 65535):
        for j in (0, 1023):
            r = rows[1].copy()
            r[j] = value
            add(r, CLIP)
    add([14000]*1024, LOW)
    add([15800+320*(i % 64 < 18) for i in range(1024)], LOW)
    add([13000+3200*(i % 64 == 12) for i in range(1024)], SPARSE)
    add(sine(1024, 8, .25)[1], SPARSE)
    add(sine(1024, 768, .25)[1], SHORT)
    add(rows[1][:305] + [12000]*(1024-305), LOW)
    add(sine(1024, 72, .25)[1], DRIFT)
    add(sine(1024, 64.32, .25)[1], DRIFT)  # 0.5%, but 8% of a cycle across record
    r = rows[1].copy()
    r[213:277] = [10000]*64
    add(r, DRIFT)
    cases.append((sine(256, 61, -.25), OK))
    for index,(pair, expected) in enumerate(cases):
        status,_ = feed(b, pair, 100e6)
        assert status == expected, (index, status, expected)
    for rate in (0, 1_000_000_001):
        assert feed(b, rows, rate)[0] == WAIT
    feed(b, rows, 100e6)
    n = len(rows[0])
    raw = b.r(SYS+0x7bc, "I")
    invalid = [(0x7bc,"I",51001), (0x2b4,"I",raw+1), (0x2b0,"I",n+1),
               (0x7b8,"I",DST), (0x7b8,"I",DST+102001), (0x7b8,"I",DST+204000-raw*2+2),
               (0x7b8,"I",0xfffffff0), (0x102,"B",0), (0x110,"I",0),
               (0x114,"I",1), (0x264,"I",5), (0x268,"I",65)]
    for off, fmt, bad in invalid:
        old = b.r(SYS+off, fmt)
        b.w(SYS+off, fmt, bad)
        assert not call(b, "physicalInput", 1, n), (hex(off), bad)
        b.w(SYS+off, fmt, old)
    for k,count in ((2, n), (-1,n), (0,255), (1,51001), (1,0xffffffff)):
        assert not call(b, "physicalInput", k, count)
    print("CH2/CH1: isolated spike, low amplitude, rails, bursts, glitches, drift, "
          "bad geometry, Q6, clock, scale and address bounds")


class Signals(Capture):
    def receive_byte(self, *args):
        if self.reg == 11:
            return 1
        return super().receive_byte(*args)


class ADC(Analog):
    """Drive eight byte lanes. Use a known, exact calibration x -> (x-20)*128."""
    def __init__(self, image):
        super().__init__(image)
        self.w(CAL, "16i", *([4096]*8+[0]*8))
        for k in (0,1):
            configure(self, 7, k, 2000, 4096, 0, 20, 250, 32, 6, 64, 503)
        self.w(STATE, "I", MASK)
        self.views = {}

    def payload(self, i, record, n):
        k = i//4 if self.mask == 3 else int(self.mask == 2)
        order = lanes(self.tb, self.mask, k)
        offset = order.index(i)
        lag = k*(-.125 if record else 1/6)
        return bytes(round(143 + (24 if k else 48)*math.sin(
            math.tau*((j*len(order) + offset)/96 - lag))) for j in range(n))

    def raw(self, *_):
        # Record the ARM memory map before filtering or history moves. The
        # channel-specific allocation is unchanged for the 8-lane CH2 mode.
        n = self.r(SYS+0x2b0, "I")
        raw = self.r(SYS+0x7bc, "I")
        self.views = {k:self.r(SYS+0x7b4+4*k, "I") for k in (0,1)}
        self.sizes = n, raw
        for k,start in self.views.items():
            if self.mask & (1 << k):
                assert DST+102000*k <= start <= DST+102000*(k+1)-raw*2

    def verify_view(self):
        n, raw = self.sizes
        self.w(SYS+0x7bc, "I", raw)
        for k,start in self.views.items():
            self.w(SYS+0x7b4+4*k, "I", start)
            got = call(self, "physicalInput", k, n)
            assert got == (start + raw - n if self.mask & (1 << k) else 0)


def csi(image):
    b = ADC(image)
    calls = observe(b)
    cases = 0
    for mode in (0, 2, 1):
        for mask in (1, 2, 3):
            for tb in (12, 22, 34):
                b.w(SYS+0x3c, "B", 0)
                calls.clear()
                b.run_test(tb=tb, mode=mode, mask=mask)
                frame, status, db, ns, phase = result(b)
                assert frame == b.r(FRAME, "I") and calls["firstBank"] == 1
                assert not call(b, "changedLayout", ADDRESS, b.sizes[0], 0)
                if mask == 3:
                    fs = b.r(SYS+0x538, "Q")/1000
                    assert status == OK and calls["compareTrain"] == 2
                    assert abs(db+6.0206) < .1 and abs(phase+60) < .01
                    assert abs(ns*fs/1e9 - 16) < .001
                else:
                    assert status == WAIT and not calls["meterMoments"]
                b.verify_view()
                cases += 1
    b.w(SYS+0x3c, "B", 0)
    for lost in (1, 8, 77, 192):
        before = b.r(FRAME, "I")
        b.run_test(12, 3, 0, drop=lost)
        assert before == b.r(FRAME, "I")
        if lost > 8:
            assert before != result(b)[0], "partial capture must not appear current"
    b.run_test(12, 3, 0)
    assert b.r(FRAME, "I") == result(b)[0]
    print(f"CH2/CH1: {cases} actual ARM CSI configurations, Auto/Normal/Single, "
          "single CH2, one pair per acquisition, abort and recovery")


def toggle(b, x=KEY_X+KEY_W//2, dx=0, y=KEY_Y+18):
    b.w(TOUCH+24, "B", 11)
    b.w(TOUCH+4, "4HB", x, y, x+dx, y, 2)
    b.poll()
    assert not b.r(TOUCH+12, "B")
    b.w(TOUCH+24, "B", 5)


def independent(image):
    b = Signals(image)
    b.w(SYS+0x2a9, "B", 43)  # manual Y-T on long timebases
    b.wave = lambda i,k,n: sine(n, 96, -.125 if i else 1/6)[k]
    calls = observe(b)
    b.capture()
    assert not calls and b.r(STATE, "I") == 0
    toggle(b, x=KEY_X+KEY_W-1, dx=1)
    assert b.r(STATE, "I") == 0
    toggle(b)
    assert b.r(STATE, "I") == MASK
    b.capture(flags=[0]+[1]*23)
    assert calls["firstBank"] == 1 and calls["compareTrain"] == 2
    assert b.r(FRAME, "I") == result(b)[0] == 0  # uint32 wrap
    assert abs(result(b)[4]+60) < .02
    # Match the actual ADC rate on long sweeps, including noninteger periods.
    for hz in (50, 60):
        b.wave = lambda i,k,n: sine(n, 23750/hz, .1234, offset=(12000,24000))[k]
        b.capture(34)
        frame, status, db, ns, phase = result(b)
        assert frame == b.r(FRAME, "I") and b.r(SYS+0x538, "Q") == 23750000
        assert status == OK and abs(phase+360*.1234) < .01
        assert abs(ns*hz/1e9 - .1234) < 3e-5
    b.w(SYS+0x3c, "B", 1)
    saved = result(b)
    b.gate("sample_scope")
    assert result(b) == saved
    # An annotation stored while stopped no longer belongs to a changed scale.
    b.w(SYS+0x110, "I", 500000)
    assert call(b, "changedLayout", ADDRESS, b.r(SYS+0x2b0, "I"), 0)
    toggle(b)
    assert not b.r(STATE, "I") and result(b)[1] == WAIT
    calls.clear()
    b.w(SYS+0x3c, "B", 0)
    b.capture(34)
    assert not calls
    print("CH2/CH1: no active calls when disabled, forced first bank, frame wrap, "
          "50/60 Hz, STOP, scale invalidation and edge taps")


def coexist(image, compact=False):
    b = Signals(image, example("glitch"))
    b.wave = fixture
    assert call(b,"scopeAvailable")
    if compact:
        toggle(b, 104, y=81)
        assert b.r(0x430606dc, "I") == 1
        assert not call(b,"scopeAvailable")   # the meter still owns the screen for PC commands
    assert b.r(STATE, "I") == 3
    toggle(b)
    assert b.r(STATE, "I") == 7
    button(b, 112, 302)  # disable FPGA events
    assert b.r(STATE, "I") == 5
    button(b, 188, 302)
    assert b.r(STATE, "I") == 7
    button(b)
    assert b.header()[67] == 9
    b.capture(cancel=True)
    assert b.header()[67] == 9 and not b.r(SYS+0x3c, "B")
    b.capture()
    head = b.header()
    assert head[67] == 23 and head[124] == 3 and b.r(SYS+0x3c, "B")
    report = b.request(0x60, 2, 144)
    frame, status, db, ns, phase = result(b)
    assert frame == b.r(FRAME, "I") == struct.unpack_from("<I", report, 16)[0]
    assert status == OK and abs(phase+12) < .001  # regular first bank only
    assert struct.unpack_from("<d", report, 128)[0] == 1  # rare pulse on bank 4
    assert b.preview(-1) == b.preview(3)
    toggle(b)
    assert b.r(STATE, "I") == 3 and b.header() == head
    if compact:
        toggle(b, 104, y=81)
        assert not b.r(0x430606dc, "I") and call(b,"scopeAvailable")
        print("Compact meter preserves FPGA STOP, comparison, module and PC interlock")
    print("CH2/CH1: SCOPE.MOD, one-shot stop on a different bank, retained trace, "
          "cancellation, touch toggling and EXT_ACTIVE isolation")


def profile(b):
    def measure(n, period):
        feed(b, sine(n, period, .1234, start=.233), 475e6)
        count = 0
        def step(*_):
            nonlocal count
            count += 1
        hook = b.m.hook_add(UC_HOOK_CODE, step)
        b.m.ctl_flush_tb()
        try:
            call(b, "firstBank")
        finally:
            b.m.hook_del(hook)
            b.m.ctl_flush_tb()
        assert result(b)[1] == OK
        print(f"CH2/CH1: n={n}, period={period}, {count} guest instructions "
              f"({count/(2*n):.1f}/sample across both channels)")
        return count
    for n,period in ((952, 96), (23752, 96), (23752, 14), (23752, 475)):
        measure(n, period)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", action="store_true")
    args = parser.parse_args()
    image = OUT.read_bytes()
    assert sha(image) == PLUS_SHA
    machine = Signals(image)
    machine.w(STATE, "I", MASK)
    tones(machine)
    pulses(machine)
    guard_cases(machine)
    if args.profile:
        profile(machine)
    independent(image)
    coexist(image)
    coexist(image, True)
    csi(image)
