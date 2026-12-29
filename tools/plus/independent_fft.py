"""Independent ARM tests for the analyser, peak detector and calibration.

Run python -B -m plus.independent_fft after building the Plus image.
Only generated samples and emulated RAM are used. The flash writer is replaced.
"""

import argparse
import math
import random
import struct
from hashlib import sha256

from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ
from unicorn.arm_const import UC_ARM_REG_PC

from plus.armtest import SYS, TOUCH
from plus.paths import OUT
from plus.upstream_test import Bench

FFT = 0x42E68668
Y = 0x42E5F010
SRC = 0x42CC64B4
PTR = 0x42E68CB0
CH = 0x42AC7CF4
MAG = 0x42D364B4
CAL = 0x42E3C000
SIZE = 14724
HIST = (0x42B8C194, 0x425948F4)
SIZES = (4096, 8192, 16384, 32768)


def frame(image):
    b = Bench(image)
    b.call(0x3EFAC)
    return b


def layout(b, n, fs=950_000_000, low=0, high=None, panels=0, uv=200_000):
    b.w(SYS+0x20, "H", 63)
    b.w(SYS+0x50, "Q", uv)
    b.w(SYS+0x538, "Q", fs*1000)
    b.w(SYS+0x264, "I", 6)
    b.w(SYS+0x454, "I", n)
    b.w(SYS+0xA, "H", 503)
    b.w(FFT+1, "BB", panels & 1, (panels >> 1) & 1)
    b.w(FFT+0xF4, "I", SIZES.index(n))
    b.w(FFT+0x190, "B", 1)
    b.w(FFT+5, "B", 1)
    b.call(0x612FC)
    assert b.r(FFT+0xF8, "I") == n
    assert b.r(FFT+0x108, "Q") == fs//2
    assert b.r(PTR, "I") == SRC+2*n
    high = fs//2 if high is None else high
    b.w(FFT+0x120, "4Q2d", low, high, (low+high)//2, high-low, 20, 60)
    return b.r(FFT+0xB8, "I")


def tone(n, k, peak=100, dc=250, phase=.2):
    return [round((dc+peak*math.sin(math.tau*k*j/n+phase))*64) for j in range(n)]


def transform(b, samples):
    b.m.mem_write(CH, struct.pack("<%dH" % len(samples), *samples))
    for op in (0x61580, 0x60DC8, 0x61F10):
        b.call(op)
    assert b.r(FFT+4, "B") == 1


def columns(values, ny, lo, hi, width):
    """Integer reference. Scatter each DFT centre once, then fill missing pixels.

    The fractional pixel is x=w*(k*Ny/M-lo)/(hi-lo). Ties go right.
    Missing pixels inside [0,Ny-Ny/M] use the two enclosing centres.
    No Nyquist or mirrored negative-frequency samples are present.
    """
    count = len(values)
    result = [None]*width
    div = count*(hi-lo)
    for k, value in enumerate(values):
        if k == 0:
            continue
        distance = k*ny-count*lo
        if not 0 <= distance <= div:
            continue
        x, r = divmod(distance*width, div)
        x = min(width-1, x+int(2*r >= div))
        result[x] = value if result[x] is None else max(result[x], value)
    for x, val in enumerate(result):
        if val is not None:
            continue
        k, rem = divmod((lo*width+x*(hi-lo))*count, ny*width)
        if not k or k+1 >= count:
            result[x] = -4095
        else:
            result[x] = values[k]+(values[k+1]-values[k])*rem/(ny*width)
    return result


def view(image, matrix=False):
    rng = random.Random(0x65F17)
    b = frame(image)
    cases = 0
    for n in SIZES:
        m = n//2
        for ny in ((475_000_000, 500_000_000, 409_600_000) if matrix else (475_000_000,)):
            width = layout(b, n, 2*ny)
            ptr = b.r(PTR, "I")
            src = [rng.randrange(-4095, 4096) for _ in range(m)]
            src[0], src[-1] = 771, 4095
            raw = struct.pack("<%dh" % m, *src)
            def access(cpu, action, addr, size, _value, _data):
                if action == UC_MEM_READ:
                    ok = SRC <= addr < SRC+2*width or ptr <= addr < ptr+2*m
                else:
                    ok = SRC <= addr < SRC+2*width or ptr <= addr < ptr+2*width
                assert ok and size == 2, (hex(cpu.reg_read(UC_ARM_REG_PC)), action, hex(addr), size)
            h = b.m.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, access,
                             begin=SRC-0x1000, end=SRC+0x40000)
            b.m.ctl_flush_tb()
            windows = [(0, ny), (ny//4, ny//2), (ny//4-500_000, ny//4+500_000),
                       (0, ny//m), (ny-ny//m*3, ny), (ny//m, ny//m*(width+1))]
            for span in (range(1, 101) if matrix and n == 4096 else (1, 2, 13, 99, 100)):
                windows.extend([(0, span), (ny//4-span//2, ny//4+(span+1)//2),
                                (ny-span, ny), (ny//4+10, ny//4+10+span)])
            for _ in range(80 if matrix else 6):
                lo = rng.randrange(0, ny)
                windows.append((lo, rng.randrange(lo+1, ny+1)))
            for lo, hi in windows:
                b.w(FFT+0x120, "4Q", lo, hi, (lo+hi)//2, hi-lo)
                b.m.mem_write(ptr, raw)
                b.call(0x61A70)
                got = struct.unpack("<%dh" % width, b.m.mem_read(ptr, 2*width))
                want = columns(src, ny, lo, hi, width)
                for x, (a, v) in enumerate(zip(got, want)):
                    assert abs(a-v) <= .500001, (n, ny, lo, hi, x, a, v)
                cases += 1
            b.m.hook_del(h)
    print("FFT viewport", cases, "rational raster comparisons, guarded buffer access")


def marker_and_zoom(image):
    b = frame(image)
    n, fs = 4096, 950_000_000
    width = layout(b, n, fs)
    a, d = (round(k*width*2/n) for k in (500, 1000))
    b.w(FFT+0x5C, "2i", a, d)
    for k in (500, 1000, 500, 1000):
        transform(b, tone(n, k))
        b.call(0x623F4)
        readings = [b.r(FFT+o, "d") for o in (0x80, 0x88)]
        rows = [b.r(Y+2*x, "h") for x in (a, d)]
        assert readings == [60-r/4 for r in rows], (k, readings, rows)
        assert abs(readings[int(k == 1000)]-47.023) < .26
        for j, x in enumerate((a, d)):
            hz = b.r(FFT+0x68+8*j, "Q")
            assert abs(hz - x*fs/(2*width)) <= 1
            uv = b.r(FFT+0x98+8*j, "d")
            assert math.isclose(uv, 1000*10**(readings[j]/20), rel_tol=1e-8)
    for flags in range(4):
        for k in (512, 512.5):
            layout(b, n, fs, 118_250_000, 119_250_000, flags)
            transform(b, tone(n, k))
            b.w(FFT+0x5C, "2i", -1, width+1)
            b.call(0x623F4)
            assert b.r(FFT+0x5C, "I") == 0 and b.r(FFT+0x60, "I") == width-1
            pixels = struct.unpack("<%dh" % width, b.m.mem_read(Y, 2*width))
            y_per_div = b.r(FFT+0xCC, "I")
            height = b.r(FFT+0xC0, "I")
            top = b.r(FFT+0x10, "d")
            assert abs(top-47.023) < .004
            # Single-bin Hann scalloping is about 1.4236 dB at the
            # midpoint. MAX interpolates a tone, the cursor reads a pixel.
            level = (height-pixels[width//2])*20/y_per_div-60
            expect = top - (1.4236 if k == 512.5 else 0)
            assert abs(level-expect) < 20/y_per_div+.01, (flags, k, level, top)
            assert min(pixels) == pixels[width//2]
            assert abs(b.r(FFT+8, "I")-fs*k/n) < .001*fs/n+.51

    b.fake(0x2FFA4, lambda *_: 0)
    for j in (0, 1):
        for x in (4, 52, 53, 70, 900, 1017, 1018, 1023):
            b.w(FFT+0x5C, "2i", 14, 14)
            b.w(0x42E61FF8+0xBD8, "BB", 0, 1)
            b.w(TOUCH, "4h", x, 170, 66, 170)
            b.w(0x42E68998, "B", 16+j)
            b.w(0x42E68998+8, "q", 14)
            b.call(0x56724)
            assert b.r(FFT+0x5C+4*j, "i") == max(0, min(width-1, x-52))
            assert b.r(FFT+0x60-4*j, "i") == 14
    print("FFT marker levels, drag bounds, zoom, coherent and half-bin peaks, 4 layouts")


def check_display_failure(image):
    b = frame(image)
    layout(b, 4096)
    b.w(SYS+0x3C, "B", 1)
    b.w(SYS+0x38, "B", 1)
    b.w(FFT+4, "B", 1)
    b.w(FFT+8, "I", 12345678)
    b.fake(0x3E708, lambda *_: 0)
    # Run the real dispatcher with the acquisition lock held.
    b.call(0x62EE8)
    assert b.r(SYS+0x38, "B") == b.r(FFT+4, "B") == 0
    assert b.r(FFT+8, "I") == 12345678


def acquisition(image):
    b = frame(image)
    n = 4096
    width = layout(b, n, panels=3)
    b.m.mem_write(CH, struct.pack("<4096H", *tone(n, 512)))
    calls, updates = [], []
    raw = []
    for i, p in enumerate(HIST):
        rows = b.r(FFT+0xE0+16*i, "I")+1
        data = b"".join(struct.pack("<H", j+i*1024)*width for j in range(rows))
        b.m.mem_write(p, data)
        raw.append(data)
    step = b.r(FFT+0x184, "I")*2*width

    def adc(*_):
        gain = b.r(SYS+0x41, "B")
        calls.append(gain)
        assert len(calls) <= 9, calls
        assert b.r(SYS+0x38, "B") == 0
        b.w(SYS+0x38, "B", mode != "missing")
        b.w(SYS+0x454, "I", {"short": n-1, "long": 51001}.get(mode, n))
        b.w(SYS+0xB30, "I", {"high": 480, "low": 10,
                             "hunt": 480 if gain == 4 else 20}.get(mode, 200))
        return 0

    b.fake(0x3E708, lambda *_: 0)
    b.fake(0x419CC, adc)
    for pc in (0x617AC, 0x62448, 0x62B1C, 0x62A18, 0x62C98, 0x61194, 0x6068C):
        b.fake(pc, lambda *_, pc=pc: updates.append(pc))

    for mode in ("missing", "short", "long"):
        calls.clear()
        updates.clear()
        b.w(FFT+4, "B", 1)
        b.call(0x62EE8)
        assert not updates and len(calls) == 1 and not b.r(FFT+4, "B")
        for p, data in zip(HIST, raw):
            assert b.m.mem_read(p, len(data)) == data
    for mode, start, want in (("hunt", 3, [3, 4, 3]), ("hunt", 4, [4, 3]),
                              ("low", 0, list(range(8))), ("high", 7, list(range(7, -1, -1)))):
        calls.clear()
        updates.clear()
        b.w(SYS+0x41, "B", start)
        b.w(SYS+0x910, "q", -123456789012)
        for p, data in zip(HIST, raw):
            b.m.mem_write(p, data)
        b.call(0x62EE8)
        assert calls == want and len(updates) == 7, (mode, start, calls, updates)
        assert b.r(FFT+4, "B") and b.r(FFT+8, "I") == 118_750_000
        assert b.r(0x42E22DC0, "d") == -123456789012.
        for p, data in zip(HIST, raw):
            assert b.m.mem_read(p, len(data)-step) == data[step:]
    calls.clear()
    b.w(FFT, "B", 1)
    b.call(0x62EE8)
    assert not calls and b.r(FFT+4, "B")
    mode = "missing"
    b.call(0x62E14)
    assert len(calls) == 1 and not b.r(FFT+4, "B")
    mode = "interrupt"
    b.fake(0x49B08, lambda *_: b.w(TOUCH+0x15, "B", 1))
    b.m.ctl_flush_tb()
    b.w(SYS+0x54E, "B", 1)
    b.w(FFT, "B", 0)
    updates.clear()
    for p, data in zip(HIST, raw):
        b.m.mem_write(p, data)
    b.call(0x62EE8)
    assert not updates and not b.r(FFT+4, "B")
    for p, data in zip(HIST, raw):
        assert b.m.mem_read(p, len(data)) == data
    print("FFT live, stop, missing/short/long acquisition, bounded gain and two histories")


def calibration(image):
    b = frame(image)
    initial = 16384
    layout(b, initial)
    b.w(FFT+0x190, "B", 0)
    b.w(FFT+5, "B", 0)
    b.w(SYS+0x41, "B", 3)
    b.w(SYS+0x454, "I", 32768)
    b.m.mem_write(CH, struct.pack("<32768H", *tone(32768, 4096)))
    seed = random.Random(1999).randbytes(SIZE)
    calls, writes = [], []

    def adc(*_):
        calls.append(b.r(FFT+0xF8, "I"))
        b.w(SYS+0x38, "B", len(calls) != fail)
        b.w(SYS+0xB30, "I", 200)

    def store(*_):
        writes.append(bytes(b.m.mem_read(CAL, SIZE)))
        return -1 if fail else 0

    b.fake(0x3E708, lambda *_: 0)
    b.fake(0x419CC, adc)
    b.fake(0x43C68, store)
    for fail in (1, 2, 3, 4, 5, 0):
        b.m.mem_write(CAL-4, b"HEAD"+seed+b"TAIL")
        calls.clear()
        writes.clear()
        status = b.call(0x60D68)
        assert calls == list(SIZES[:fail or 4])
        assert len(writes) == (fail in (0, 5))
        assert status == (0xFFFFFFFF if fail else 0)
        assert not any(b.r(FFT+j, "B") for j in (4, 5, 0x190))
        assert b.r(FFT+0xF8, "I") == initial
        assert b.m.mem_read(CAL-4, 4) == b"HEAD" and b.m.mem_read(CAL+SIZE, 4) == b"TAIL"
        assert b.m.mem_read(CAL, SIZE) == (seed if fail else writes[0])
        if writes:
            assert writes[0] != seed and all(struct.unpack_from("<4H", writes[0]))

    # Check the status message through the actual button handler and
    # substitute row numbers for the language-dependent text pointers.
    b = frame(image)
    messages = []
    for pc in (0x30008, 0x42CF0, 0x3CE50):
        b.fake(pc, lambda *_: 0)
    b.fake(0x34134, lambda _x, _y, text, _style: messages.append(text))
    b.fake(0x60D68, lambda *_: code)
    for index in (96, 97, 101):
        b.w(0x42C2FE74+0x1A0*index, "I", index)
    for code in (0, -1):
        messages.clear()
        b.w(0x42E61FF8+0xC28, "B", 2)
        b.call(0x56974)
        assert messages == [96, 97 if not code else 101]
    print("FFT four calibration faults, write failure, RAM rollback and localized status")


def direct_checks(b, samples):
    n = len(samples)
    # Independent endpoint projections of the real, unwindowed record.
    dc = sum(samples)/n
    alt = (sum(samples[0::2])-sum(samples[1::2]))/n
    x = [(q-dc-(alt if not i%2 else -alt))/64*math.sin(math.pi*i/(n-1))**2
         for i, q in enumerate(samples)]
    m = n//2
    mag = struct.unpack("<%df" % m, b.m.mem_read(MAG, 4*m))
    # One-sided Parseval with the absent Fs/2 term computed independently.
    nyquist = math.fsum(x[::2])-math.fsum(x[1::2])
    energy = (mag[0]**2+nyquist**2+2*math.fsum(a*a for a in mag[1:]))/n
    reference = math.fsum(v*v for v in x)
    assert abs(energy-reference) <= max(.00065*reference, 1e-8), (n, energy, reference)
    k = max(range(1, m), key=mag.__getitem__)
    if not reference:
        assert all(v == 0 for v in mag)
        assert not b.r(FFT+8, "I") and b.r(FFT+0x10, "d") == -140.
        return
    for i in {0, 1, k, m-1}:
        omega = math.tau*i/n
        re = math.fsum(v*math.cos(omega*j) for j, v in enumerate(x))
        im = math.fsum(v*math.sin(omega*j) for j, v in enumerate(x))
        value = math.hypot(re, im)
        assert abs(mag[i]-value) <= .00055*mag[k]+.001, (n, i, mag[i], value)
    freq = b.r(FFT+8, "I")
    interval = b.r(FFT+0x108, "Q")/m
    assert abs(freq-interval*k) <= .5*interval+.51, (n, k, freq)


def edges(image, matrix=False):
    rng = random.Random(20261228)
    b = frame(image)
    fs = 950_000_000
    worst = {}
    count = 0
    for n in SIZES:
        m = n//2
        layout(b, n, fs)
        for dc, ny in ((0, 0), (250, 0), (250, 220)):
            x = [64*(dc+ny), 64*(dc-ny)]*m
            transform(b, x)
            direct_checks(b, x)
        # 99% of Nyquist stays well away from the endpoint on all lengths.
        groups = {
            "coherent": ([1, 2, m-2, m-1], .0005, .003),
            "mixed": ([1, 2, m-2, m-1], .01, .05),
            "99pct": ([.99*m, round(.99*m)+.5], .01, .05),
            "inside": ([2.25, 2.5, 3.5, m-3.5, m-2.25], .02, .10),
            "outer": ([1.25, 1.5, m-1.25, m-1.5], .501, 1.5),
        }
        if matrix:
            groups["99pct"][0].extend([.9899*m, .9901*m, .9917*m])
            groups["inside"][0].extend([2.75, m-2.75, m-2.5])
            groups["outer"][0].extend([1.75, m-1.75])
        phases = (.03, .78, 1.35, 2., 2.8) if matrix else (.317,)
        for label, (freqs, ftol, dtol) in groups.items():
            for freq in freqs:
                for p in phases:
                    peak = 60
                    noise = label != "coherent"
                    x = [round(64*(215+peak*math.sin(math.tau*freq*j/n+p)
                                   + ((-115 if j%2 else 115)+rng.gauss(0, 1.5) if noise else 0)))
                         for j in range(n)]
                    transform(b, x)
                    if matrix or p == phases[0]:
                        direct_checks(b, x)
                    df = abs(b.r(FFT+8, "I")*n/fs-freq)
                    db = abs(b.r(FFT+0x10, "d") - 20*math.log10(peak*200/63/math.sqrt(2)))
                    assert df < ftol and db < dtol, (n, label, freq, p, df, db)
                    old = worst.get(label, (0, 0))
                    worst[label] = (max(old[0], df), max(old[1], db))
                    count += 1
        for alternating in (0, 115):
            noise = [round(64*(250+(alternating if j%2 else -alternating)+rng.gauss(0, 1.5)))
                     for j in range(n)]
            transform(b, noise)
            direct_checks(b, noise)
            assert b.r(FFT+0x18, "d") < 2
    print("FFT edges", count, "isolated tones, max absolute errors (bin, dB)",
          {k: (round(f, 6), round(v, 6)) for k, (f, v) in worst.items()})


def run(image, matrix=False):
    print("Analysing", sha256(image).hexdigest())
    view(image, matrix)
    marker_and_zoom(image)
    check_display_failure(image)
    acquisition(image)
    calibration(image)
    edges(image, matrix)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--matrix", action="store_true", help="expanded frequencies, phases and spans")
    run(OUT.read_bytes(), parser.parse_args().matrix)
