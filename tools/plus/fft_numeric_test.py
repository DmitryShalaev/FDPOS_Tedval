"""Numerical checks of both installed FFT paths using direct DFT, not another FFT."""
import math
import struct
from math import cos, sin, tau

from unicorn import UC_HOOK_BLOCK, UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_CPSR, UC_ARM_REG_FPSCR, UC_ARM_REG_R0

from plus.armtest import BASE, SYS
from plus.dpo_test import CH
from plus.paths import ORIG, OUT
from plus.spectrum_test import FFT
from plus.upstream_test import Bench

MAG, CAL = 0x42D364B4, 0x42E3C000
LIVE = (0x42E49EB4, 0x42E4DEB4)
OVERLAY = (0x42E4BEB4, 0x42E4FEB4)

def count(t, pc, *args):
    total = 0
    cache = {}

    def block(cpu, addr, length, *_):
        nonlocal total
        key = (addr, length)
        if key not in cache:
            n = length // 4
            if cpu.reg_read(UC_ARM_REG_CPSR) & 32:
                code = cpu.mem_read(addr, length)
                n = i = 0
                while i < length:
                    i += 4 if code[i + 1] >= 0xe8 else 2
                    n += 1
                assert i == length
            cache[key] = n
        total += cache[key]

    hook = t.m.hook_add(UC_HOOK_BLOCK, block)
    t.m.ctl_flush_tb()
    try:
        t.call(pc, *args)
    finally:
        t.m.hook_del(hook)
        t.m.ctl_flush_tb()
    return total


def wave(n, k, amp, phase=0, dc=250):
    return [round(64*(dc + amp*sin(tau*i*k/n + phase))) for i in range(n)]


def ac(q):
    mean = sum(q)/len(q)
    return [(v - mean)/64 for v in q]


def hann(x):
    return [v * (1 - cos(tau*i/(len(x)-1))) * .5 for i, v in enumerate(x)]


def amplitude(x, k):
    omega = tau * k / len(x)
    return math.hypot(math.fsum(v*cos(omega*i) for i, v in enumerate(x)),
                      math.fsum(v*sin(omega*i) for i, v in enumerate(x)))


def vector(b, addr, n):
    return struct.unpack("<%df" % n, b.m.mem_read(addr, 4*n))


def scope(b):
    # The transform has 2048 points. The active bank can be either
    # shorter (fast timebases) or much longer. Poison adjacent records.
    for n in (0, 1, 952, 1904, 2048, 4097, 23752, 47504, 51000):
        b.w(SYS+0x7F8, "I", 2048)
        b.w(SYS+0x454, "I", n)
        b.w(SYS+0xA, "H", 504)
        references = []
        for j in (0, 1):
            b.w(SYS+0x3E+j*0xC4, "B", 1)
            b.w(SYS+0x42+j*0xC4, "B", 1)
            samples = wave(n, 27 + 13*j, 30 + 50*j, .45*j)
            b.m.mem_write(CH[j], struct.pack("<%dH" % n, *samples) + b"\xde\xad"*2048)
            step = max(1, n//2048)
            live = min(n, 2048)
            first = (n - live*step)//2
            samples = samples[first:first+live*step:step]
            buf = [0.0]*2048
            start = (2048 - live)//2
            if live:
                buf[start:start+live] = ac(samples)
            references.append(buf)
        b.call(0x41A4C)
        for j in (0, 1):
            actual = vector(b, LIVE[j], 2048)
            assert max(abs(x-y) for x, y in zip(actual, references[j])) < .00004, (n, j)
        b.call(0x41BA0)
        b.call(0x41D38)
        for j in (0, 1):
            expect = hann(references[j])
            mag = vector(b, OVERLAY[j], 1024)
            for k in (0, 1, 2, 27, 40, 102, 1023, mag.index(max(mag))):
                assert math.isclose(mag[k], amplitude(expect, k), rel_tol=.00003, abs_tol=.10), (n, k)
    print("Scope FFT: 18 banks, both inputs, odd and short records, DFT, adjacent records excluded")


def setup(b, n, k=7, amp=100, fs=10**9, uv=200000, phase=0):
    b.w(FFT+0xF4, "I", n.bit_length()-13)
    b.w(SYS+0x538, "Q", fs*1000)
    b.w(SYS+0x50, "Q", uv)
    b.w(SYS+0x20, "H", 63)
    b.w(FFT+0x190, "B", 1)
    b.w(FFT+5, "B", 1)
    b.w(SYS+0x264, "I", 6)
    b.w(SYS+0x454, "I", n)
    b.call(0x612FC)
    assert b.r(FFT+0xF8, "I") == n
    b.w(FFT+0x50, "d", 20.)
    samples = wave(n, k, amp, phase)
    b.w(CH[0], str(n)+"H", *samples)
    return samples


def analyser(b):
    # Cover all supported sizes and sample spacing, sub-code signals,
    # DC-only, a noncoherent tone, the top end and high probe ratios.
    windows = []
    def observe(cpu, *_):
        n = cpu.reg_read(UC_ARM_REG_R0)
        interleaved = vector(b, cpu.reg_read(UC_ARM_REG_R0+1), n*2)
        assert not any(interleaved[1::2])
        windows.append(interleaved[::2])

    h = b.m.hook_add(UC_HOOK_CODE, observe, begin=BASE+0x665A8, end=BASE+0x665A8)
    b.m.ctl_flush_tb()
    worst = 0
    for n, k, amp, phase, uv in (
        (4096, 7, 100, 0, 200000), (8192, 3197, 166, .13, 5000),
        (16384, 31, .25, 1.4, 2_000_000), (32768, 2297, 87.5, 2.45, 50_000),
        (4096, 119.25, 70, .31, 5_000_000_000), (4096, 511.5, 95, 1.77, 100000),
        (8192, 301.61, 30, 2.92, 500000), (4096, 0, 0, 0, 200000)
    ):
        fs = 10**9 if n != 8192 else 475_000_000
        x = setup(b, n, k, amp, fs, uv, phase)
        # On the stand-alone analyser remove the DC and Fs/2 DFT
        # projections before Hann. The live overlay removes DC only.
        ac_only = ac(x)
        alt = math.fsum(v if i%2 == 0 else -v for i,v in enumerate(ac_only))/n
        expected = hann([v + (alt if i%2 else -alt) for i,v in enumerate(ac_only)])
        b.m.reg_write(UC_ARM_REG_FPSCR, 0x02000000)
        b.call(0x61580)
        b.call(0x60DC8)
        measured = windows.pop()
        assert max(abs(x-y) for x, y in zip(measured, expected)) < .00005
        assert b.r(FFT+0x100, "Q") == 0 and b.r(FFT+0x108, "Q") == fs//2
        mag = vector(b, MAG, n//2)
        for bin_id in (0, 2, round(k)-1 if k else 1, round(k), round(k)+1, n//2-3):
            y = amplitude(expected, bin_id)
            assert abs(mag[bin_id]-y) < 0.00035 * max(amp*n/4, 1), (n, bin_id, y, mag[bin_id])
        b.call(0x61F10)
        values = [b.r(FFT+off, "d") for off in range(16, 0x50, 8)]
        assert all(map(math.isfinite, values))
        db, mv, mean, low, span = values[:5]
        hz = b.r(FFT+8, "I")
        assert low <= mean <= db and abs(span - db + low) < .001
        assert abs(hz - k*fs/n) <= .51 + .0005*fs/n, (n, k, hz)
        if not amp:
            assert (hz, mv, db, mean, low, span) == (0, 0, -140, -140, -140, 0)
        else:
            # RMS of a sinusoidal line from the coherent gain of the actual
            # window. Do not equate the peak bin to total power off the grid.
            wsum = math.fsum(hann([1.0]*n))
            mv_ref = math.sqrt(2)*amplitude(expected, k)/wsum*uv/63000
            assert math.isclose(mv, mv_ref, rel_tol=3.5e-4), (n, k, mv, mv_ref)
            worst = max(worst, abs(db - 20*math.log10(mv_ref)))
            if k == 7:
                assert abs(mv - amp*uv/63000/math.sqrt(2)) < .005
        b.w(FFT+0x140, "dd", 10., 60.)
        b.call(0x61DB0)
        y = b.r(0x42E68CB0, "I")
        if k == round(k):
            assert abs(b.r(y + 2*round(k), "h") - int(db*8)) <= 1
        assert b.m.reg_read(UC_ARM_REG_FPSCR) & 3 == 0
    b.m.hook_del(h)
    b.m.ctl_flush_tb()
    assert worst < .004
    print(f"Analyser FFT: N=4096..32768, direct DFT, RMS, DC, dBmV, max error {worst:.6f} dB")

def calibration(b):
    for i, (value, index, size) in enumerate((
        (0x2340, 0x37F4, 200), (0x1D00, 0x34D4, 400),
        (0x12D8, 0x2FC0, 650), (0x18, 0x2660, 1200)
    )):
        n = 4096 << i
        setup(b, n)
        b.m.mem_write(CAL, bytes(0x3988))
        bins = [100.0 if j % 4 == 2 else 1.0 for j in range(n//2)]
        bins[:2] = [1e6, 5e5]  # DC and its Hann neighbour must never be stored
        b.w(MAG, f"{len(bins)}f", *bins)
        b.call(0x60BA4)
        control = CAL+6-2*i
        assert b.r(control, "H") == size
        assert b.r(CAL+value+4*size, "I") == 0
        assert b.r(CAL+index+2*size, "H") == 0
        assert b.r(CAL+index, "H") == 2
        assert b.r(CAL+index+2*(size-1), "H") == 2+(size-1)*4
        assert b.r(CAL+value+4*(size-1), "f") == 200.
        assert math.isclose(b.r(CAL+20-4*i, "f"), sum(bins[2:])/(n//2-2), rel_tol=1e-6)
        # A stock calibration made at 250 display codes contains these
        # large k=0,1 offsets. It must not erase a real first-bin tone.
        setup(b, n, k=1, amp=63, phase=math.pi/2, uv=1_000_000)
        b.w(CAL+6-2*i, "H", 2)
        b.w(CAL+index, "2H", 0, 1)
        b.w(CAL+value, "2f", 250*(n-1), 125*n+62.5)
        b.call(0x61580)
        b.call(0x60DC8)
        first = vector(b, MAG, 2)
        assert min(first) > 10*n
        b.w(FFT+0x190, "B", 0)
        b.call(0x60DC8)
        b.call(0x61F10)
        assert vector(b, MAG, 2) == first
        assert abs(b.r(FFT+8, "I") - 1e9/n) < 1
        assert abs(b.r(FFT+24, "d") - 1000/math.sqrt(2)) < .25
    # A bad calibration must not write through an out-of-range bin index.
    setup(b, 4096)
    b.w(FFT+0x190, "B", 0)
    b.w(CAL+6, "H", 2)
    b.w(CAL+0x37F4, "HH", 7, 0xffff)
    b.w(CAL+0x2340, "ff", 500., 2000.)
    b.w(CAL+20, "f", 0.125)
    guard = MAG + 4*0xffff
    b.w(guard, "f", 1234.)
    b.call(0x61580)
    b.call(0x60DC8)
    corrected = b.r(MAG+4*7, "f")
    assert b.r(guard, "f") == 1234.
    b.w(CAL+6, "H", 201)
    b.call(0x60DC8)
    assert b.r(MAG+4*7, "f") == corrected + 500.
    b.w(FFT+0xF4, "I", 0xffffffff)
    b.call(0x612FC)
    assert b.r(FFT+0xF8, "I") == 4096 and b.r(FFT+0xF4, "I") == 0
    print("FFT calibration: all 4 capacities, correct bin, invalid indices and table length OK")


def early_peak(b):
    # 100 kHz PWM at 25%, phase 0.45 cycle, captured at 1 GS/s.
    # At 16K the second harmonic overlaps k=3 and pulls a one-sided
    # estimate up to 143 kHz. Leave this ambiguous peak on its bin.
    for n in (16384, 32768):
        setup(b, n, uv=1_000_000)
        q = [round(64*(100 + 63*3.3*((j+4500) % 10000 < 2500))) for j in range(n)]
        b.w(CH[0], f"{n}H", *q)
        b.call(0x61580)
        b.call(0x60DC8)
        b.call(0x61F10)
        hz, mv = b.r(FFT+8, "I"), b.r(FFT+24, "d")
        if n == 16384:
            _, a, peak, c = vector(b, MAG, 4)
            assert a+c > 1.28*peak and hz == round(2e9/n)
            assert abs(mv - math.sqrt(8)*peak*1000/(63*(n-1))) < .01
        else:
            assert abs(hz-100_000) < 350
            assert abs(mv-3300/math.pi) < 4
    # Also exercise the mirrored edge near Nyquist. A genuine isolated
    # fractional tone remains eligible for interpolation at either end.
    for fs in (950_000_000, 1_000_000_000):
        for k in (2.25, 32768/2-2.25):
            setup(b, 32768, k=k, amp=63, phase=.7, fs=fs, uv=1_000_000)
            for entry in (0x61580, 0x60DC8, 0x61F10):
                b.call(entry)
            assert abs(b.r(FFT+8, "I")*32768/fs-k) < .02
            assert abs(b.r(FFT+24, "d")-1000/math.sqrt(2)) < 5
    print("FFT edges: unresolved PWM at 16K, resolved 32K and isolated tones near both limits")


def performance():
    budgets = []
    for path in (ORIG, OUT):
        b = Bench(path.read_bytes())
        setup(b, 4096)
        counts = [count(b, a) for a in (0x61580, 0x60DC8, 0x61F10)]
        b.w(SYS+0x3E, "B", 1)
        b.w(SYS+0x42, "B", 1)
        b.w(SYS+0x7F8, "I", 2048)
        b.w(SYS+0x454, "I", 952)
        b.w(SYS+0xA, "H", 504)
        counts.extend(count(b, a) for a in (0x41A4C, 0x41BA0, 0x41D38))
        budgets.append(counts)
    print("FFT 4096 / 2048: mixed ARM and Thumb instruction counts, v0.2.7 -> T10", budgets)
    for begin in (0, 3):
        assert sum(budgets[1][begin:begin+3]) < .8*sum(budgets[0][begin:begin+3])


if __name__ == "__main__":
    scope(Bench(OUT.read_bytes()))
    analyser(Bench(OUT.read_bytes()))
    calibration(Bench(OUT.read_bytes()))
    early_peak(Bench(OUT.read_bytes()))
    performance()
