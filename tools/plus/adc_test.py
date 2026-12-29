"""Independent fixed-point ADC calibration, original and installed Cortex-A7.

Exercise the actual raw lane buffers, table coefficients, ABI, phase shifts,
clamping, scale changes, guard zones and direct/table crossover on every byte.
"""

import argparse
import random
import struct
from fractions import Fraction

from unicorn import UC_HOOK_BLOCK

from plus.armtest import SP, SYS
from plus.paths import OUT, ORIG
from plus.upstream_test import Bench

RAW, SIZE, CAL, DST = 0x42DF76D4, 8500, 0x42E53A1C, 0x42C62AF4
ADC = 0x4073C


def calibration(gain, factory, offset, black, zero, zoom, shift, unit, height):
    # Gain is rounded toward zero. Both changes of fixed-point format
    # floor toward -infinity. Retain the intermediate quantization.
    q = int(Fraction(gain * factory, 1000))
    def code(x):
        calibrated = (q * (x - black) + offset) // 2**shift
        result = zero * unit + (calibrated - zero * unit) * zoom // 32
        return min(height * unit, max(0, result))
    return [code(k) for k in range(256)]


def configure(t, slot, channel, gain, factory, offset, black, zero, zoom, shift, unit, height):
    t.w(SYS+0x41+196*channel, "B", slot)
    t.w(SYS+0x1C4+80*channel+4*slot, "i", gain)
    t.w(SYS+0x60+192*channel, "i", zero)
    t.w(SYS+0xE0+192*channel, "I", zoom)
    t.w(SYS+0x1B8, "B", black)
    t.w(SYS+0x264, "I", shift)
    t.w(SYS+0x1C0, "I", unit)
    t.w(SYS+10, "H", height)


def call(t, i, channel, n, stride, index, phase, *, bench=False):
    t.w(SP, "III", index, phase, n)
    instructions = 0
    def block(cpu, addr, size, data):
        nonlocal instructions
        instructions += size // 4
    if bench:
        hook = t.m.hook_add(UC_HOOK_BLOCK, block)
        t.m.ctl_flush_tb()
    t.call(ADC, i, channel, DST, stride)
    if bench:
        t.m.hook_del(hook)
        t.m.ctl_flush_tb()
    return instructions


def compare(image, matrix):
    orig, now = Bench(ORIG.read_bytes()), Bench(image)
    rng = random.Random(266008)
    first, last = 0, 0
    sizes = [0, 1, 2, 3, 5, 14, 119, 255, 256, 319, 383, 384, 385, 386, 387, 438, 6138]
    checked = 0
    for j in range(len(sizes)*(16 if matrix else 4)):
        n, i = sizes[j % len(sizes)], j % 8
        k, slot = (j//8) % 2, rng.randrange(13)
        stride, lag, phase = rng.choice((4, 8)), rng.randrange(3, 9), rng.randrange(9)
        index = rng.randrange(stride)
        # Reuse the same addresses with different coefficients on every call.
        values = (rng.randint(300, 3850), rng.choice((-1, 1, 1, 1))*rng.randint(2000, 5270),
                  rng.randrange(-160000, 160001), rng.randrange(10, 31), rng.randrange(-100, 601),
                  rng.choice((1, 16, 23, 31, 32, 33, 48, 64, 127)), 6, 64, 503)
        lut = calibration(*values)
        first += lut.count(0)
        last += lut.count(32192)
        cycle = rng.sample(range(256), 256)
        raw = bytes(cycle * (n//256 + 1))[:n]
        src = RAW + i*SIZE + lag + phase
        size = n*stride
        blank = b"\xce\xec" * (size+16)
        answer = bytearray(blank)
        for word, x in enumerate(raw):
            struct.pack_into("<H", answer, 16+(word*stride+index)*2, lut[x])
        pad = b"\x40"*24 + raw + b"\x77"*24
        for t in (now, orig):
            configure(t, slot, k, *values)
            t.w(CAL + i*4, "i", values[1])
            t.w(CAL + 32 + i*4, "i", values[2])
            t.w(SYS + 0x6F2, "H", lag)
            t.m.mem_write(src-24, pad)
            t.m.mem_write(DST-16, blank)
            t.m.mem_write(SP-1080, b"\x42"*16)
            call(t, i, k, n, stride, index, phase)
            assert t.m.mem_read(DST-16, len(answer)) == answer, (t is now, j, n, i, k, values)
            assert t.m.mem_read(src-24, len(pad)) == pad
            assert t.m.mem_read(SP-1080, 16) == b"\x42"*16
        checked += n
    assert min(first, last) > 500
    print(f"ADC: {j+1} calls each on original and T10, {checked} words, zero, full-scale and signed corrections OK")
    # Boundary of the DMA allocation, then malformed lane/channel/count.
    now.w(SYS+0x6F2, "H", 3)
    now.m.mem_write(DST-16, b"\xcc"*200000)
    for i, k, n, phase in [(8, 0, 9, 0), (1, 2, 513, 1), (2, 1, 8497, 1), (4, 0, 65535, 0)]:
        call(now, i, k, n, 8, 7, phase)
    now.w(SYS+0x41, "B", 20)
    call(now, 0, 0, 61, 8, 7, 1)
    assert now.m.mem_read(DST-16, 200000) == b"\xcc"*200000
    print("ADC: invalid lane, channel, range slot and DMA overrun rejected")
    values = (2000, 4096, 0, 20, 250, 32, 6, 64, 503)
    for t in (orig, now):
        configure(t, 7, 0, *values)
        t.w(CAL, "i", 4096)
        t.w(CAL+32, "i", 0)
        t.w(SYS+0x6F2, "H", 3)
        t.m.mem_write(RAW+3, (bytes(range(256))*34)[:8497])
    for n in (14, 319, 383, 384, 438, 1024, 6138, 8497):
        a, b = [call(t, 0, 0, n, 4, 3, 0, bench=True) for t in (orig, now)]
        assert now.m.mem_read(DST+6, 2)[0] == 0
        assert b < a, (n, a, b)
        print(f"ADC lane {n:4}: {a:6} -> {b:6} A32 instructions ({(1-b/a)*100:5.1f}% less)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--matrix", action="store_true")
    compare(OUT.read_bytes(), parser.parse_args().matrix)
