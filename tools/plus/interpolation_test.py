"""Independent time-domain and projection checks on the installed ARM.

Run from tools using python -m plus.interpolation_test [--matrix] [--profile].
--baseline [ISO] prints original measurements without applying new tolerances.
Only synthetic unsigned Q6 vectors and a local ISO are used. Needs NumPy.
"""
import argparse
import hashlib
import math
import struct
from pathlib import Path

import numpy as np
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn.arm_const import UC_ARM_REG_PC

from plus.armtest import BASE, DATA, SP, SYS, TOUCH
from plus.fft_numeric_test import count
from plus.paths import ORIG, OUT
from plus.upstream_test import Bench

RAW = 0x42C62AF4
POINTS = 0x411AF3E8
HITS = 0x400954A4
WORK = 0x416431E8
DESKEW = (15, 7, 4, 2, 1)
Q = 65536
PPDIV = 95


def packed(x):
    return np.asarray(x, dtype="<u2").tobytes()


class Board(Bench):
    def reg(self, offset, fmt="I"):
        return self.r(SYS + offset, fmt)

    def words(self, addr, n):
        return np.frombuffer(self.m.mem_read(addr, 2*n), "<u2").astype(np.int64)

    def guards(self, addr, n, margin):
        # Catch reads as well as writes, even a write of the correct guard value.
        self.spill = []

        def observe(cpu, kind, a, size, value, data):
            self.spill.append((hex(cpu.reg_read(UC_ARM_REG_PC)), kind, (a-addr)//2))

        hooks = [self.m.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, observe,
                                 begin=a, end=a+2*margin-1)
                 for a in (addr-2*margin, addr+2*n)]
        # Earlier translated LDM blocks otherwise bypass newly added hooks.
        self.m.ctl_flush_tb()
        return hooks

    def unguard(self, hooks):
        for h in hooks:
            self.m.hook_del(h)


def reference(y, x, mode):
    """Double precision. Dense direct solve, explicit sin(pi*t)/(pi*t)."""
    knots = np.arange(len(y))
    if mode == 0:
        return np.interp(x, knots, y)
    if mode == 1:
        # FIRST derivatives, including the two natural boundary equations.
        n = len(y)
        a = np.eye(n)*4 + np.eye(n, k=-1) + np.eye(n, k=1)
        a[0, 0] = a[-1, -1] = 2
        derivative = np.linalg.solve(a, 3*np.r_[y[1]-y[0], y[2:]-y[:-2], y[-1]-y[-2]])
        x = np.clip(x, 0, n-1)
        j = np.minimum(x.astype(int), n-2)
        u = x-j
        h = u*u*(3-2*u)
        return ((1-h)*y[j]+h*y[j+1] + u*(1-u)*((1-u)*derivative[j]-u*derivative[j+1]))
    radius = 48
    indices = np.arange(math.floor(x.min())-radius, math.ceil(x.max())+radius+1)
    t = x[:, None]-indices
    window = np.maximum(0, 1-(t/radius)**2)**4
    weights = np.sinc(t)*window
    return weights @ y[np.clip(indices, 0, len(y)-1)] / weights.sum(axis=1)


def kernels(image, matrix):
    b = Board(image)
    b.w(SYS+0x554, "I", 10000)
    rng = np.random.default_rng(350)
    worst = np.zeros(3)
    total = 0
    ratios = (1.25, 2, 2.5, 4, 5, 10, 20, 40) if matrix else (2, 2.5, 40)
    for n in ((64, 129, 254) if matrix else (129,)):
        waveforms = [np.full(n, 17321), np.arange(n)*110+1000, rng.integers(0, 65536, n)]
        if matrix:
            waveforms.extend((np.where(np.arange(n) == n//2, 31900, 256),
                              np.where(np.arange(n) % 2, 65535, 0)))
        for ratio in ratios:
            for shift in ((-15, 0, 13) if matrix else (-7, 0)):
                x = n//2+(np.arange(n)-n//2-shift)/ratio
                for idx, y in enumerate(waveforms):
                    # Exercise both the normal bank and an in-place scratch input.
                    addr = WORK+12 if idx == 2 else RAW+200
                    for mode, pc in enumerate((0x5C678, 0x5D048, 0x5D2E4)):
                        b.m.mem_write(addr, packed(y))
                        hooks = b.guards(addr, n, 80)
                        b.w(SP, "q", shift)
                        b.call(pc, addr-12, n//2+6, n, round(ratio*10000))
                        b.unguard(hooks)
                        assert not b.spill, (n, ratio, shift, mode, b.spill[:3])
                        data = b.words(addr, n)
                        target = np.clip(reference(y, x, mode), 0, 65535)
                        error = np.max(abs(data-target))
                        worst[mode] = max(worst[mode], error)
                        assert error <= (1.01, .54, .62)[mode], (n, ratio, shift, mode, error)
                        if not idx:
                            assert np.array_equal(data, y)
                        exact = (x == np.floor(x)) & (x >= 0) & (x < n)
                        assert np.array_equal(data[exact], y[x[exact].astype(int)])
                        total += n
    print("Direct linear, natural cubic and windowed sinc", total, "words, max Q6 error", worst)


class Capture(Board):
    """Replace hardware completion and FIFO input. Keep the 0x413C8 control flow."""
    def __init__(self, img, original=False, native_fft=False):
        super().__init__(img)
        for pc in (0x4927C, 0x49214, 0x49F1C, 0x49EC4, 0x4EEEC, 0x4ED18):
            self.fake(pc, lambda *_: 0)
        for pc in (0x3E738, 0x3A680, 0x4A550, 0x3EB40):
            self.call(pc)
        if original:
            self.call(0x5D27C)  # legacy startup LUT
        self.w(SYS+0x5F0, "I", 0x5A92F37)
        for off, value in ((24, 5), (26, 1), (30, 5)):
            self.w(TOUCH+off, "B", value)
        for pc in (0x4D18C, 0x42CF0, 0x49B08, 0x3F160, 0x63F04, 0x63CD0, 0x63CB0,
                   0x63328, 0x5F1F0, 0x4C544, 0x6338C, 0x3FA10, 0x405E0, 0x41A4C,
                   0x3F948, 0x3FAB8, 0x3CDC0, 0x2F86C, 0x3CD44):
            if pc != 0x41A4C or not native_fft:
                self.fake(pc, lambda *_: 0)
        self.fake(0x3FCC0, lambda *_: self.w(SYS+0x38, "B", 1))
        self.fake(0x3FAE4, self.adc)
        self.m.hook_add(UC_HOOK_CODE, self.before_filter,
                        begin=BASE+0x41324, end=BASE+0x41324)
        for off in (0x3C, 0x28, 0x27B, 0x27C, 0x54F, 0x660):
            self.w(SYS+off, "B", 0)
        self.w(SYS+0x27E, "H", 250)
        for ch in (0, 1):
            self.w(SYS+0x50+192*ch, "Q", 200000)
            self.w(SYS+0x3E+196*ch, "4B", 1, 0, 1, 7)
            self.w(SYS+0x60+192*ch, "I", 250)

    def adc(self, *_):
        self.w(SYS+0x279, "B", 1)
        for ch, values in enumerate(self.values):
            self.m.mem_write(self.reg(0x7B4+4*ch), packed(values))

    def before_filter(self, *_):
        self.output = [self.words(DATA+402000*ch, self.n) for ch in (0, 1)]

    def acquire(self, tb, maker, mask=3, *, trigger=False, down=False, delay=0,
                guard=False, profile=False):
        for off, value in ((0x27A, 1), (0x275, trigger), (0x27B, down), (0x3E, mask & 1),
                           (0x102, mask >> 1), (0x3C, 0)):
            self.w(SYS+off, "B", value)
        self.w(SYS+0x570, "q", self.reg(0xBD0+8*tb, "Q")*delay)
        self.call(0x3BE50, tb)
        self.call(0x3E708)
        self.w(SYS+0x644, "H", 0)  # no hardware chunks
        self.w(SYS+0x29C, "I", 0)
        self.call(0x40030)
        self.n = self.reg(0x2B0)
        self.raw = self.reg(0x2B4)
        self.ratio = self.reg(0x55C)//self.reg(0x554)
        self.rate = self.reg(0x538, "Q")/1000
        self.fs = self.rate*self.ratio
        self.values = [maker(np.arange(self.raw)-self.raw//2, ch, self.rate) for ch in (0, 1)]
        self.output = None
        if guard:
            hooks = []
            for k in (0, 1):
                if mask & (1 << k):
                    addr = RAW+51000-self.raw+102000*k
                    assert self.reg(0x7B4+4*k) == addr
                    hooks += self.guards(addr, self.raw, 1024)
        if profile:
            self.cost = count(self, 0x413C8)
        else:
            self.call(0x413C8)
        if guard:
            self.unguard(hooks)
        assert self.output is not None
        return self.output


def harmonics(y, frequencies, fs):
    """Least squares over the entire record, including noninteger periods and DC."""
    t = math.tau*(np.arange(len(y))-len(y)//2)/fs
    design = np.array([a for f in frequencies for a in (np.sin(f*t), np.cos(f*t))]
                      + [np.ones_like(t)]).T
    phi = np.linalg.lstsq(design, y, rcond=None)[0]
    return phi[:-1:2]+1j*phi[1:-1:2], np.sqrt(np.mean((design@phi-y)**2))


def tone(freq, phase=0, amplitude=4032):
    return lambda i, ch, fs: np.rint(16000+amplitude*np.sin(math.tau*freq*i/fs+phase))


def centres(b, original):
    offsets = []
    for mask in (1, 2, 3):
        for tb in range(12, 18):
            def ramp(i, ch, fs):
                return 16000+np.clip(i*32, -8500, 8500)
            out = b.acquire(tb, ramp, mask)
            for k, y in enumerate(out):
                if not mask & (1 << k):
                    continue
                advance = k*DESKEW[tb-12] if b.ratio > 1 else 0
                mid = b.n//2
                j = np.arange(-128, 129)
                err = y[mid+j]-16000-32*(j+advance)/b.ratio
                if k == 0 and mask == 3:
                    offsets.append((tb, int(y[mid]), round(float(err.mean()/32/b.rate*1e9), 4)))
                if not original:
                    assert max(abs(err)) <= .51, (mask, tb, k, max(abs(err)))
    print("TB, CH1 centre Q6, signed delay ns", offsets)


def trigger_bounds(b, original, matrix):
    spill = leak = checks = 0
    configs = ((1, 0), (2, 1), (3, 0), (3, 1)) if matrix else ((3, 0), (3, 1))
    for mask, source in configs:
        b.w(SYS+0x27C, "B", source)
        for tb in ((12, 16, 17, 18, 19, 20, 21, 28) if matrix else (12, 21)):
            for down in (False, True):
                for h in (-475, 475):
                    def edge(i, ch, fs):
                        return np.where((i >= 0) ^ down, 24576, 8192)
                    b.acquire(tb, edge, mask, delay=h, trigger=True, down=down, guard=True)
                    assert b.reg(0x27C, "B") == source
                    spill += len(b.spill)
                    checks += 1
                    if not original:
                        assert not b.spill, (tb, mask, down, h, b.spill[:3])
    b.w(SYS+0x27C, "B", 0)
    for pos in (-6, -5, -4, -1, 1, 3, 5, 6):
        def spike(i, ch, fs):
            return np.where(i == pos, 24576, 8192) + np.where(abs(i) > 600, 123, 0)
        data = b.acquire(12, spike, trigger=True)[0]
        leak += int(np.count_nonzero(data == 8315))
        if not original:
            assert data.min() == 8192 and data.max() <= 24576 and not leak
    print("Trigger bounds", checks, "captures, outside ADC", spill, "tail markers", leak)


def levels(b, original, matrix):
    waves = {
        "DC": lambda i, k, r: np.full_like(i, 16237),
        "rise": lambda i, k, r: np.where(i >= 0, 24000, 8000),
        "fall": lambda i, k, r: np.where(i < 4, 24000, 8000),
        "pulse": lambda i, k, r: np.where(i == 0, 24000, 8000),
        "square25": lambda i, k, r: np.where(i % 19 < 10, 24000, 8000),
        "square95": lambda i, k, r: np.where(i % 5 < 3, 24000, 8000),
        "near rails": lambda i, k, r: np.where(i % 5 < 3, 31000, 1000),
        "burst": lambda i, k, r: np.rint(16000+8000*np.where(abs(i) < 10,
                                          np.sin(math.tau*150e6*i/r), 0)),
    }
    for tb in ((12, 14, 16) if matrix else (12,)):
        for name, make in waves.items():
            y = b.acquire(tb, make)[0]
            raw = b.values[0]
            peak = b.reg(0x910, "q")
            high, low = b.reg(0xB28), b.reg(0xB2C)
            if tb == 12:
                print(name, "Q6", y.min(), y.max(), "Vpp uV", peak, "limits", low, high)
            if not original:
                assert (y.min(), y.max()) == (raw.min(), raw.max()), (name, tb, y.min(), y.max())
                assert (high, low) == (raw.max()//64, raw.min()//64), (name, tb, high, low)
                assert abs(peak-np.ptp(raw)*b.reg(0x50, "Q")/4032) < 1.01, (name, peak)
    # End the burst in the first or last few samples of the reconstructed window.
    for sign in (-1, 1):
        for j in (0, 5, 10, 20):
            def packet(i, ch, fs):
                return np.rint(16000+8000*np.where((i*sign <= 238-j),
                                  np.sin(math.tau*228e6*i/fs+.5), 0))
            data = b.acquire(16, packet)[0]
            if not original:
                raw = b.values[0]
                assert raw.min() <= data.min() <= data.max() <= raw.max(), (sign, j)
                assert b.reg(0x51C, "B") == 0, (sign, j)


def peaks_on_carrier(image, original, matrix):
    b = Capture(image, original)
    b.w(SYS+0x70D, "B", 0)
    worst = checks = 0
    patterns = ((-9,), (0,), (9,), (0, 1), (-1, 0, 1), (0, 5),
                (0, 65), (-65, 0, 65), (0, 1, 2, 3), tuple(range(-4, 5)))
    for tb, mask in (((12, 1), (12, 2), (12, 3), (16, 3)) if matrix else ((12, 3),)):
        for f in ((25e6, 50e6, 90e6, 150e6, 225e6) if matrix else (90e6,)):
            for pos in patterns:
                for sign in (-1, 1):
                    def spike(i, ch, fs):
                        signal = np.rint(16000+4032*np.sin(math.tau*f*i/fs))
                        event = np.isin(i, pos)
                        signal[event] = 16000+sign*9500
                        if len(pos) == 9:
                            signal[event] += np.resize([-24, 24], len(pos))
                        return signal
                    out = b.acquire(tb, spike, mask)
                    for ch, y in enumerate(out):
                        if not mask & (1 << ch):
                            continue
                        x = (np.arange(b.n)-b.n//2 + ch*DESKEW[tb-12])/b.ratio
                        raw = b.values[ch]
                        expected = np.interp(x, np.arange(b.raw)-b.raw//2, raw)
                        peak = b.reg(0x910+96*ch, "q")
                        ref = np.ptp(expected)*b.reg(0x50+192*ch, "Q")/4032
                        worst = max(worst, abs(peak/ref-1))
                        checks += 1
                        if not original:
                            assert b.reg(0x51C+ch, "B") == 0, (tb, mask, f, pos, ch)
                            assert max(abs(y-expected)) <= .51, (tb, f, pos, ch, y.min(), y.max())
                            assert abs(peak-ref) <= 1.01, (tb, f, pos, ch, peak, ref)
    print("Short peaks on carrier", checks, "channels, max Vpp deviation %",
          round(float(worst)*100, 6))
    # A distant pulse can bias the global midpoint and the estimated
    # period. In these cases it lies beyond the widest active sinc tap.
    if matrix and not original:
        checks = 0
        for f in (25e6, 50e6, 90e6, 150e6, 190e6, 205e6, 225e6, 230e6):
            expected = b.acquire(12, tone(f))
            for pos in (-400, -66, 66, 400):
                for sign in (-1, 1):
                    def distant(i, ch, fs):
                        signal = tone(f)(i, ch, fs)
                        signal[i == pos] = 16000+sign*9500
                        return signal
                    rows = b.acquire(12, distant)
                    for ch in (0, 1):
                        assert np.array_equal(rows[ch], expected[ch]), (f, pos, sign, ch)
                        checks += 1
        print("Distant spikes", checks, "channels, identical visible data")


def bands(b, original, matrix):
    worst = np.zeros(3)
    cases = 0
    # In MHz, bracket the linear/cubic selector and the three sinc support changes.
    cuts = (10.9, 11.1, 50, 86.2, 86.4, 87, 95, 115, 150, 153.1, 153.4,
            181, 197.8, 198, 201, 215.8, 216, 220, 225, 228, 230)
    if not matrix:
        cuts = (10.9, 11.1, 86.2, 86.4, 150, 220, 230)
    for tb in ((12, 14, 16) if matrix else (12, 16)):
        for f in cuts:
            for phi in ((0, .3, 1.2) if matrix else (0,)):
                y = b.acquire(tb, tone(f*1e6, phi))[0]
                z, e = harmonics(y, [f*1e6], b.fs)
                relative = abs(abs(z[0])/4032-1)
                pointwise = y-16000-4032*np.sin(
                    math.tau*f*1e6*(np.arange(b.n)-b.n//2)/b.fs+phi)
                boundary = max(np.sqrt(np.mean(v*v)) for n in (5, 10, 20)
                               for v in (pointwise[:n], pointwise[-n:]))
                worst = np.maximum(worst, [100*relative, e, boundary])
                cases += 1
                if not original:
                    limit = .012 if f >= 228 else .004
                    assert relative < limit, (tb, f, phi, z, relative)
                    assert boundary < (105 if f >= 228 else 42), (tb, f, phi, boundary)
    print("Sine sweeps", cases, "max amplitude error %, RMS, edge RMS Q6", worst)

    def am(i, ch, rate):
        t = math.tau*i/rate
        return np.rint(16000+4032*(1+.25*np.cos(20e6*t))*np.sin(150e6*t))

    def pair(i, ch, rate):
        t = math.tau*i/rate
        return np.rint(16000+5000*np.sin(91e6*t)+3000*np.sin(183e6*t))

    for mask in (1, 3):
        for smoothing in (1, 0):
            b.w(SYS+0x70D, "B", smoothing)
            y = b.acquire(12, am, mask)[0]
            z, rms = harmonics(y, [130e6, 150e6, 170e6], b.fs)
            print("AM mask", mask, "smoothing", smoothing, np.round(abs(z), 2),
                  "residual", round(float(rms), 2))
            if not original:
                assert max(abs(abs(z)-[504, 4032, 504])) < 36 and rms < 15, (z, rms)
    data = b.acquire(16, pair)[0]
    z, rms = harmonics(data, [91e6, 183e6], b.fs)
    print("Two tones 91/183 MHz", np.round(abs(z), 2), "residual", round(float(rms), 2))
    if not original:
        assert max(abs(abs(z)-[5000, 3000])) < 10 and rms < 10, (z, rms)


class Frame(Capture):
    """Use the actual acquisition commit, STOP and two native timebase controls."""
    def __init__(self, image, tb, channels, original=False):
        super().__init__(image, original)
        self.call(0x5DB9C)
        self.w(0x40095498, "I", 0x41BFBF68)
        for pc in (0x632F8, 0x3E6F4):
            self.fake(pc, lambda *_: 0)
        self.acquire(tb, lambda i, k, fs: np.full_like(i, 16000), (1 << channels)-1)
        self.call(0x3BEB4)
        self.w(SYS+0x38, "B", 0)
        self.density = self.reg(0x5D4)
        self.clock = self.reg(0x5A8, "Q")
        assert self.reg(0x3C, "B") and self.clock == self.fs*1000
        assert self.clock*self.reg(0x5B8, "Q") == self.density*95*10**15
        for reg in (0x50, 0x58, 0x110, 0x118):
            self.w(SYS+reg, "Q", 200000)
        for reg in (0x60, 0x64, 0x120, 0x124):
            self.w(SYS+reg, "I", 250)
        self.w(0x40076F30, "IIiIi", 200000, 200000, 250, 200000, 250)
        self.w(0x4001D316, "B", 0)
        self.fake(0x6DEB0, self.paint)

    def paint(self, x, low, high, _):
        self.plots[x] = tuple(y-2**32 if y >= 2**31 else y for y in (low, high))

    def set_view(self, tb, zoom=None, pan=0, detail=0):
        self.w(SYS+0x2AA, "B", zoom is not None)
        self.call(0x3BE50, tb)
        self.w(SYS+0x570, "q", round(pan*self.reg(0x590, "Q")))
        self.call(0x3B834)
        if zoom is not None:
            self.w(SYS+0x598, "B", zoom)
            self.call(0x423B8)
            self.w(SYS+0x578, "q", round(detail*self.reg(0x5A0, "Q")))
            self.call(0x4201C)
        self.tr = 2 if zoom is not None else 0
        self.z = self.reg(0x610 if self.tr else 0x5F8)
        t = self.reg(0x5A0 if self.tr else 0x590, "Q")
        delta = self.reg(0x5E0, "q")-self.reg(0x578 if self.tr else 0x570, "q")
        self.step = self.clock*t/(PPDIV*10**15)
        self.shift = self.clock*delta/(PPDIV*10**15)

    def render(self, wave, *, plot=False, profile=False, original=False):
        tr = self.tr
        dest, hits = POINTS+tr*600000, HITS+tr*0x12BE70
        source = DATA+(tr & 1)*402000
        self.m.mem_write(source, packed(wave))
        self.m.mem_write(dest-8, b"\xac"*(2*self.n+16))
        hooks = self.guards(source, self.n, 256)
        self.call(0x5F90C, tr)
        self.call(0x3C0AC, tr)
        self.cost = 0
        for pc in (0x3C158, 0x3C314):
            if profile:
                self.cost += count(self, pc, tr)
            else:
                self.call(pc, tr)
        self.call(0x3BB6C, tr)
        self.unguard(hooks)
        self.guard = (self.m.mem_read(dest+2*self.n, 8) == b"\xac"*8 and
                      self.m.mem_read(dest-8, 8) == b"\xac"*8 and not self.spill)
        assert np.array_equal(self.words(source, self.n), wave)
        if not original:
            assert self.guard, (self.n, self.z, self.shift, self.spill[:3])
        off = 0x16 if tr >= 2 else 0x10
        self.left = self.reg(off, "H")
        self.right = self.reg(off+2, "H")
        if plot:
            self.m.mem_write(hits, bytes(2*950*503))
            self.call(0x5E12C, tr)
            self.plane = self.words(hits, 950*503).reshape(950, 503)
        return self.words(dest, self.n)

    def math(self, wave, op=0):
        self.m.mem_write(DATA, packed(wave))
        self.m.mem_write(DATA+402000, packed(np.full(self.n, 16000)))
        self.w(0x4001D316, "B", op)
        ptr = 0x43200100
        self.call(0x18DE8, ptr)
        values = struct.unpack("<12q", self.m.mem_read(ptr, 96))
        assert self.call(0x7DA98, ptr, PPDIV, 1, self.tr == 2)
        pos, step, first, end, stop = struct.unpack("<4qi", self.m.mem_read(ptr, 36))
        assert (first, end, stop) == (0, self.n*Q, self.n)
        self.plots = {}
        self.w(0x43200000+36, "I", self.tr)
        self.call(0x76E80, 0x43200000)
        return values, pos, step


def projected(g, wave):
    # Independent sample clock, measured from the recorded interval and
    # the commanded time. No access to z*count or the native zoom division.
    c = g.n//2
    tick = round(g.step*Q)/Q
    shift = round(g.shift*Q)/Q
    screen = wave*2731//4096 if g.tr >= 2 else wave
    if g.z > 1:
        return screen
    where = c+(np.arange(g.n)-c)*tick+shift
    return np.floor(np.interp(where, np.arange(g.n), screen)+.5).astype(int)


def math_window(g, wave, op, original):
    values, start, step = g.math(wave, op)
    shift = (start+474*step)/Q-g.n//2
    error = (shift-g.shift)/g.step
    if original:
        return error
    assert abs(shift-g.shift) <= .51/Q and abs(step/Q-g.step) <= .51/Q
    # 949 displayed Math columns at x = 1..949, including x = 475.
    centres = g.n//2+(np.arange(1, 950)-475)*round(g.step*Q)/Q+round(g.shift*Q)/Q
    delta = (wave-16000)*(-1 if op == 2 else 1)
    scale = (2/3 if g.tr else 1)/64
    expected = {}
    if g.step < 1:
        inside = np.flatnonzero((centres >= 0) & (centres < g.n))
        abscissae = np.floor(centres[inside]*4096)/4096
        levels = np.interp(abscissae, np.arange(g.n), delta)*scale
        expected = {int(x+1): (y, y) for x, y in zip(inside, levels)}
        if not len(inside):
            assert not g.plots and (g.tr or not any(values))
            return error
        first = math.ceil(abscissae[0])
        last = math.floor(abscissae[-1])+1
    else:
        radius = (round(g.step*Q)//2)/Q
        for x, centre in enumerate(centres, 1):
            a = max(0, math.ceil(centre-radius))
            b = min(g.n, math.ceil(centre-radius+round(g.step*Q)/Q))
            if a < b:
                expected[x] = (delta[a:b].min()*scale, delta[a:b].max()*scale)
        first = max(0, math.ceil(centres[0]-radius))
        last = min(g.n, math.ceil(centres[-1]-radius+round(g.step*Q)/Q))
    assert g.plots.keys() == expected.keys(), (g.step, g.shift, g.plots.keys() ^ expected.keys())
    for x, pair in expected.items():
        assert max(abs(np.array(pair)-g.plots[x])) < .51, (x, pair, g.plots[x])
    # Math's numerical panel reports the overview. At ordinary zoom it uses
    # the moments of actual knots. Very short views use continuous moments.
    if not g.tr and first < last and g.step*948 > 4:
        y = delta[first:last].astype(float)*200000/4032
        ref = [max(y), min(y), np.mean(y), np.sqrt(np.mean(y*y))]
        assert max(abs(np.array(values[:4])-ref)) < .51, (g.step, g.shift, values[:4], ref)
    return error


def stripes(image):
    b = Board(image)
    b.call(0x3E738)
    b.call(0x3A680)
    b.w(SYS+0xE4, "II", 1024, 0)
    b.w(SYS+0x1C0, "I", 64)
    for n in (1, 952, 23752, 201000):
        src = 7000+np.arange(n) % 4000
        b.m.mem_write(DATA, packed(src))
        b.w(SYS+0x2B0, "I", n)
        b.w(SYS+0x2C0, "I", n)
        for start, width in ((0, None), (0, 0), (0, 1), (n-1, 7), (n//2, 53), (n, 0)):
            b.w(SYS+0x6FC, "I", start)
            b.w(SYS+0x6F6, "H", width or 0)
            b.m.mem_write(POINTS-8, b"\xad"*(2*n+16))
            hooks = b.guards(DATA, n, 8)
            b.call(0x5F8D8 if width is None else 0x5F8E8, 0)
            b.unguard(hooks)
            assert not b.spill, (n, start, width, b.spill[:3])
            ref = np.full(n+8, 0xADAD)
            end = n if width is None else min(n, start+width)
            ref[start+4:end+4] = src[start:end]
            assert np.array_equal(b.words(POINTS-8, n+8), ref), (n, start, width)
    print("Whole-frame and Roll inclusive end, 1..201000 samples")


def pulse_columns(g):
    c = g.n//2
    pos = round(c+g.shift+37*g.step)
    if not (0 <= pos < g.n) or g.z == 1:
        return
    wave = np.full(g.n, 16000)
    wave[pos] = 24000
    g.render(wave, plot=True)
    threshold = 503-(20000*2731//4096 if g.tr else 20000)//64
    seen = set(np.flatnonzero(g.plane[:, :threshold].any(axis=1)))
    # Each DPO sweep includes the endpoints shared by two adjacent bins.
    intended = set()
    for x in range(g.left, g.right-1):
        a = c+g.shift+(x-475)*g.step
        if math.floor(a+.5) <= pos <= math.floor(a+2*g.step+.5):
            intended.add(x)
    assert seen == intended and intended, (g.step, g.shift, pos, seen, intended)


def views(image, original, matrix, profile):
    count_cases = bad = 0
    worst = 0
    plans = {
        17: [(17, None, 0, 0), (17, None, -1, 0), (17, None, 1, 0),
             (17, None, -475, 0), (17, None, 475, 0), (18, None, 75, 0), (18, None, -200, 0),
             (16, None, -300.25, 0), (17, 16, 0, 100)],
        20: [(21, 19, -37, 15.2), (21, None, -75, 0), (21, None, 75, 0)],
        28: [(19, None, 474000, 0), (19, None, -474000, 0),
             (28, 19, 0, -474000), (28, 19, 0, 474000),
             (28, 20, 0, -236000), (28, 20, 0, 236000)],
    }
    if matrix:
        plans[17] += [(18, None, 0, 0), (16, None, .5, 0), (16, None, -.5, 0),
                      (17, 16, 0, -370), (17, 16, 0, 370)]
        plans[19] = [(19, None, .375, 0), (20, None, 0, 0), (18, 17, -200, -789.25)]
        plans[28] += [(28, z, 0, s*x) for z, x in
                      ((21, 94600), (22, 47200), (23, 23600), (24, 9400), (25, 4700))
                      for s in (-1, 1)]
    for channels in (1, 2):
        for source, cases in plans.items():
            g = Frame(image, source, channels, original)
            c = g.n//2
            for tb, z, pan, detail in cases:
                g.set_view(tb, z, pan, detail)
                ramp = (np.arange(g.n)-c-round(g.shift))*128
                signal = 16000+np.clip(ramp, -6000, 6000)
                measure = profile and (source, tb, z, pan, detail) in (
                    (17, 17, None, -1, 0), (17, 18, None, 75, 0),
                    (17, 16, None, -300.25, 0),
                    (28, 28, 20, 0, -236000))
                data = g.render(signal, plot=not original, profile=measure, original=original)
                if measure:
                    print("STOP controls", channels, source, tb, z, "instructions", g.cost)
                error = math_window(g, signal, 2 if count_cases & 1 else 0, original)
                worst = max(worst, abs(error))
                count_cases += 1
                bad += int(not g.guard)
                if original:
                    continue
                occupied = np.flatnonzero(g.plane.any(axis=1))
                assert np.array_equal(occupied, np.arange(g.left, g.right-1))
                if not len(occupied):
                    assert abs(g.shift) > c
                    continue
                if channels == 2 and source == 17 and tb == 18:
                    assert 376 <= len(occupied) <= 379, (g.step, pan, len(occupied))
                central = slice(c-475, c+476)
                err = abs(data[central]-projected(g, signal)[central]).max()
                assert err <= 1, (source, tb, z, pan, detail, g.step, err)
                pulse_columns(g)
    print("STOP and Zoom", count_cases, "failed guards", bad, "max Math offset px", round(worst, 6))


def cap_reference(g, wave, left, right):
    screen = projected(g, wave)
    result = []
    tick = round(g.step*Q)/Q
    for x in range(left, right):
        pos = g.n//2 + round(g.shift*Q)/Q + (x-475)*tick
        if g.z == 1:
            if not 0 <= pos < g.n:
                continue
            begin = g.n//2+x-475
            end = begin+1
        else:
            begin = max(0, math.floor(pos+.5))
            end = min(g.n, math.floor(pos+tick+.5))
        if begin < end:
            result.append(503-int(np.mean(screen[begin:end])//64))
    return packed(result)


def cap_save(image):
    from plus.sd_test import CardBench, LENGTH, SLOTS, STRIDE, DATA as CAP_DATA

    blocks = {}
    disk = CardBench(image, blocks)
    assert disk.call(0x49BB4) == 0 and disk.call(0x49B80) == 0
    disk.call(0x4D164)
    records = []
    original = Bench(ORIG.read_bytes())
    for source, tb, pan, ch in ((17, 17, 0, 0), (19, 19, 0, 1),
                                (17, 18, -114.5, 1), (17, 18, 156.5, 0),
                                (28, 20, -236000, 1), (28, 20, 236000, 0),
                                (28, 20, 474000, 0)):
        g = Frame(image, source, 2)
        g.set_view(tb, pan=pan)
        g.tr = ch
        wave = 16000+np.rint(5000*np.cos(np.arange(g.n)*.16)).astype(int)
        data = g.render(wave)
        left, right = 2, 948
        payload = cap_reference(g, wave, left, right)
        for obj in (disk, original):
            obj.m.mem_write(SYS, bytes(g.m.mem_read(SYS, 0x630)))
            obj.w(0x40028308, "B", 0)
            obj.w(LENGTH-12, "4I", ch, left, right, 37)
            obj.m.mem_write(POINTS+600000*ch, packed(data))
        if not pan:
            original.call(0x36864)
            assert original.m.mem_read(LENGTH+12, len(payload)) == payload
        before = disk.writes
        hooks = Board.guards(disk, POINTS+600000*ch, g.n, 1024)
        disk.call(0x373E0)
        Board.unguard(disk, hooks)
        assert not disk.spill, (tb, pan, disk.spill[:3])
        if len(payload) < 4:
            assert not disk.r(LENGTH, "I") and disk.writes == before
            continue
        records.append(payload)
        assert disk.r(LENGTH, "I") == len(payload)//2, (tb, pan, len(payload))
        assert disk.m.mem_read(LENGTH+12, len(payload)) == payload, (tb, pan, ch)
    assert len(records) == 6
    raw = disk.read_file(CAP_DATA, SLOTS*STRIDE)
    for k, payload in enumerate(records, 1):
        header = struct.pack("<4H", 0, k, len(payload)//512, (len(payload)//2) % 256)
        pos = (k-1)*STRIDE*2
        assert raw[pos:pos+len(header)+len(payload)] == header+payload
    # Fresh RAM with both viewers. Only the SD sectors survive the restart.
    for legacy, img in ((True, ORIG.read_bytes()), (False, image)):
        reader = CardBench(img, blocks.copy())
        assert reader.call(0x49B80) == 0
        if legacy:
            # 0.2.7 passed a null bytes-read output pointer to f_read.
            # Confine this known stock write to the legacy reader only.
            reader.m.mem_map(0, 4096)
            def low_memory(cpu, kind, addr, size, value, arg):
                assert addr == 0 and size == 4, (hex(addr), size)
            reader.m.hook_add(UC_HOOK_MEM_WRITE, low_memory, begin=0, end=4095)
        reader.call(0x4D164)
        for k, payload in enumerate(records, 1):
            reader.call(0x36EA4, k)
            assert reader.r(LENGTH, "I") == len(payload)//2
            assert reader.m.mem_read(LENGTH+12, len(payload)) == payload
            reader.call(0x3754C, k)
            assert reader.r(SYS+0x109684, "H") == 193
    print("CAP CH1/CH2, integer and fractional STOP, native FAT, 0.2.7 and T10 viewers")


def passband():
    """Maximum complex interpolation error over every physical fractional phase."""
    phase = np.arange(1, 40)/40
    errors = []
    for radius, stop, upper in ((14, .323, .0003), (24, .418, .001),
                                (36, .456, .0013), (50, 230/475, .0061)):
        k = np.arange(1-radius, radius+1)
        t = phase[:, None]-k
        s = (t/radius)**2
        w = (1-s)**4 if radius != 50 else (1-s)*(1-1.25*s+.75*s*s)
        a = np.sinc(t)*w
        a /= a.sum(axis=1, keepdims=True)
        freq = np.linspace(0, stop, 1601)
        # Compare with the exact fractional delay of a monochromatic input.
        response = a @ np.exp(2j*np.pi*k[:, None]*freq)
        desired = np.exp(2j*np.pi*phase[:, None]*freq)
        e = np.max(np.abs(response-desired))
        assert e < upper, (radius, e)
        errors.append(round(float(e)*100, 5))
    print("Sinc complex errors, 39 phases x 1601 frequencies, %", errors)


def rise_fall(image):
    from plus.rise_time_test import start, read, MIDDLE, FAST, OK, NONE
    meter = start()
    b = Capture(image)
    b.w(SYS+0x70D, "B", 0)
    tests = 0
    for tb in range(12, 18):
        for width in (4, 10):
            for invert in (0, 1):
                def ramp(i, ch, fs):
                    y = 8000+np.rint(16000*np.clip(.5+i/width, 0, 1))
                    return 32000-y if ch ^ invert else y
                for ch, row in enumerate(b.acquire(tb, ramp)):
                    edge = ch ^ invert
                    for option, frac in ((0, .8), (MIDDLE, .6)):
                        v = read(meter, row, b.fs, ch=ch, adc=b.rate, options=option)
                        assert v[3-edge] == NONE and v[4:6] == (8000, 24000)
                        if width == 4:
                            assert v[2+edge] == FAST and v[edge] == 0
                        else:
                            assert v[2+edge] == OK
                            assert abs(v[edge]*b.rate/1e9 - width*frac) < 1e-8, (tb, ch, v)
                        tests += 1
    print("Rise/fall through capture and RF", tests, "10-90 and 20-80, both channels")


def bode(image, original, matrix):
    # Feed the measured 0x413C8 output to the same installed Bode engine on
    # either baseline. This isolates the effect of capture reconstruction.
    from plus.bode_precision_test import CAL, Replay
    from plus.lowfreq import LF
    setup = LF(OUT.read_bytes())
    scope = Replay()
    b = Capture(image, original)
    gain_ref = 20*math.log10(.5)
    errors = []
    selected = range(246) if matrix else (0, 3, 15, 35, 50, 51, 74, 75, 181, 194, 195, 245)
    for k in selected:
        hz = 1_000_000+200_000*k
        setup.run(0x3A044, hz)
        tb = setup.r(SYS+0x588, "B")
        _, ticks, stride, n, rate = setup.records[-1]

        def capture(phi, peak):
            def source(i, ch, fs):
                angle = math.tau*i*hz/fs + math.radians(phi)*ch + .73
                return np.rint(16000 + (peak if ch else 4032)*np.sin(angle))
            rows = b.acquire(tb, source)
            assert (b.n, b.rate, b.reg(0x558), b.reg(0x590, "Q")) == (n, rate, stride, ticks)
            return dict(rate=b.fs, adc=b.rate, step=stride, scale1=.2/4032, scale2=.2/4032,
                        zero1=16000, zero2=16000, ch1=rows[0], ch2=rows[1])

        dut = capture(-35, 2016)
        gain, _ = scope.point(hz, lambda *_: dut)
        deskew = 360*hz/b.fs*DESKEW[tb-12] if tb <= 16 else 0
        phase = scope.phi+35-deskew
        # Construct a local equality correction on independent in-phase ADC
        # signals, then apply it to a pair with a different gain and phase.
        same = capture(0, 4032)
        unity, _ = scope.point(hz, lambda *_: same)
        correction = scope.phi
        scope.w(CAL+0x4C0+8*k, "d", 10**(unity/20))
        scope.w(CAL+0xE20+8*k, "d", -correction)
        corrected, angle = scope.point(hz, lambda *_: dut)
        errors.append((gain-gain_ref, phase, corrected-gain_ref, scope.phi+35-correction))
        if not original:
            assert abs(corrected-gain_ref) < .11 and angle == -35, (hz, gain, corrected, angle)
    worst = np.max(np.abs(errors), axis=0)
    print("Bode", len(errors), "points, uncorrected and local max dB/deg", np.round(worst, 6))
    if not original:
        assert worst[0] < .08 and worst[1] < .17


def spectrum(image):
    from plus.fft_numeric_test import LIVE, OVERLAY
    b = Capture(image, native_fft=True)
    b.w(SYS+0x70D, "B", 0)
    b.w(SYS+0x7F8, "I", 2048)
    for ch in (0, 1):
        b.w(SYS+0x42+196*ch, "B", 1)
    worst = 0
    for tb in (12, 14, 16, 17, 19):
        def mix(i, ch, fs):
            return np.rint(16000 + 5000*np.sin(math.tau*91e6*i/fs+.3*ch)
                           + 3000*np.sin(math.tau*183e6*i/fs-.2*ch))
        rows = b.acquire(tb, mix)
        before = [np.frombuffer(b.m.mem_read(addr, 8192), "<f4") for addr in LIVE]
        b.call(0x41BA0)
        b.call(0x41D38)
        for ch, row in enumerate(rows):
            assert np.array_equal(row, b.words(DATA+402000*ch, b.n))
            step = max(1, b.n//2048)
            n = min(b.n, 2048)
            first = (b.n-n*step)//2
            picked = row[first:first+n*step:step]
            buf = np.zeros(2048)
            p = (2048-n)//2
            buf[p:p+n] = (picked-np.mean(picked))/64
            assert np.max(abs(before[ch]-buf)) < .00004, (tb, ch)
            observed = np.frombuffer(b.m.mem_read(OVERLAY[ch], 4096), "<f4")
            ref = np.abs(np.fft.rfft(buf*np.hanning(2048)))[:1024]
            worst = max(worst, max(abs(observed-ref)))
            assert np.allclose(observed, ref, rtol=3e-5, atol=.1), (tb, ch, worst)
    print("Capture through 2048-point scope FFT, 10240 bins, max absolute error", round(worst, 6))


def instruction_cost(image, original):
    b = Capture(image, original)
    for tb in (16, 15, 14, 13, 12):
        # Direct 0x5C7BC with the kernel forced. Legacy sinc was only
        # selected on the widest expansion ratios.
        costs = []
        for freq in (5, 50, 95, 150, 230):
            b.acquire(tb, tone(freq*1e6), trigger=True, profile=True)
            costs.append((freq, b.reg(0x51C, "B"), b.cost))
        b.w(SYS+0x662, "H", 0)
        b.call(0x40048)
        n = b.reg(0x7BC)
        row = np.rint(16000+4032*np.sin(np.arange(n)*1.8))
        direct = []
        for mode in ((0, 1, 2) if b.ratio >= 20 or not original else (0, 1)):
            b.w(SYS+0x51C, "B", mode)
            b.w(SP, "I", b.ratio*10000)
            b.m.mem_write(RAW, packed(row))
            direct.append(count(b, 0x5C7BC, 0, RAW, n//2, n))
        print("R", b.ratio, "n", n, "direct", direct, "dual (MHz, mode, cost)", costs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", action="store_true", help="diagnose original acquisitions")
    parser.add_argument("--image", type=Path, help="override selected acquisition image")
    parser.add_argument("--matrix", action="store_true", help="all scales, phases and Bode points")
    parser.add_argument("--profile", action="store_true", help="count guest instructions")
    args = parser.parse_args()
    path = args.image or (ORIG if args.baseline else OUT)
    image = path.read_bytes()
    print(path.name, hashlib.sha256(image).hexdigest(), flush=True)
    b = Capture(image, args.baseline)
    b.w(SYS+0x70D, "B", 0)
    if not args.baseline:
        passband()
        kernels(image, args.matrix)
        stripes(image)
    centres(b, args.baseline)
    trigger_bounds(b, args.baseline, args.matrix)
    levels(b, args.baseline, args.matrix)
    peaks_on_carrier(image, args.baseline, args.matrix)
    bands(b, args.baseline, args.matrix)
    views(image, args.baseline, args.matrix, args.profile)
    if not args.baseline:
        cap_save(image)
        spectrum(image)
        if path.resolve() == OUT.resolve():
            rise_fall(image)
        else:
            print("RF skipped for an external ISO because it needs the matching ELF")
    if OUT.exists():
        bode(image, args.baseline, args.matrix)
    else:
        print("Bode integration requires the installed T10 build")
    if args.profile:
        instruction_cost(image, args.baseline)
    print("Original diagnostics complete" if args.baseline else "Interpolation checks passed")


if __name__ == "__main__":
    main()
