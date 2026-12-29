"""Exercise the DPOS350P measurement pipeline and its installed ARM averaging code."""

import math
import random
import struct

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R5, UC_ARM_REG_SP

from plus.armtest import BASE, DATA, SP, SYS
from plus.paths import ORIG, OUT
from plus.upstream_test import Bench

if not __debug__:
    raise SystemExit("Tests require assertions")

MEASURE = 0x32E0C
INSTANT, DISPLAY, SUM = 0x8E8, 0x9A8, 0xA68
COUNT, LIMIT, READY = 0x86A, 0x86E, 0x872
ZERO = (0,) * 12


def addr(block, ch):
    return SYS + block + 96 * ch


def read(t, block, ch):
    return struct.unpack("<12q", t.m.mem_read(addr(block, ch), 96))


def quotient(x, n):
    return x // n if x >= 0 else -((-x) // n)


def result(sums, n, corrected):
    values = [quotient(x, n) for x in sums]
    if corrected:
        hi, lo = values[:2]
        values[4] = hi if abs(hi) >= abs(lo) else lo
    return tuple(values)


def instrument(image):
    t = Bench(image)
    for ch in range(2):
        t.w(SYS + (0x3E, 0x102)[ch], "B", 1)
        t.w(SYS + 0x50 + 0xC0 * ch, "q", 500_000)
        t.w(SYS + 0x60 + 0xC0 * ch, "i", 250)
    t.w(SYS + 0x1C, "H", 40)
    t.w(SYS + 0x20, "H", 50)
    t.w(SYS + 0x1C0, "I", 64)
    t.w(SYS + 0x558, "I", 1)
    t.w(SYS + 0x590, "q", 10**9)
    t.w(SYS + 0x7B4, "III", DATA, DATA + 0x80000, 420)
    t.w(SYS + 0x27E, "h", 250)
    return t


def acquire(t, ch, hi, lo):
    # 1 kHz, 50% duty, 40 samples per cycle, 10 mV per ADC count.
    period = struct.pack("<40H", *([64 * (250 + hi)] * 20 + [64 * (250 + lo)] * 20))
    t.m.mem_write(DATA + 0x80000 * ch, period * 10 + period[:40])
    t.call(MEASURE, ch)  # includes the stock prologue, epilogue and ABI checks
    instant = read(t, INSTANT, ch)
    assert instant[:2] == (hi * 10_000, lo * 10_000)
    assert instant[4] == (hi if abs(hi) >= abs(lo) else lo) * 10_000
    assert instant[5:] == ((hi - lo) * 10_000, 10**6, 10**9, 5 * 10**8, 5 * 10**8, 5000, 5000)
    return instant


def groups(pair):
    jitter = [(51, -49), (49, -51)]
    cases = (
        jitter,
        [(50, -50)],
        [(42, -58)],
        [(53, -47), (49, -51)],
        [(51, -49), (47, -53)],
        [(74, 12), (73, 13), (75, 12)],
        [(-12, -74), (-13, -73), (-12, -75)],
        jitter * 3 + [(54, -46)],
        jitter * 8,
        jitter * 15 + [(46, -54)],
    )
    readings = 0
    for ch in (0, 1):
        for frames in cases:
            n = len(frames)
            for t in pair:
                t.w(SYS + LIMIT + 2 * ch, "H", n)
                t.w(SYS + READY + ch, "B", 0)
                t.w(addr(DISPLAY, ch), "12q", *([-123] * 12))
            totals = [ZERO, ZERO]
            for i, levels in enumerate(frames, 1):
                samples = [acquire(t, ch, *levels) for t in pair]
                # The two time-domain integrals now span complete periods.
                # Check them independently against the analytical square wave.
                assert samples[0][:2] + samples[0][4:] == samples[1][:2] + samples[1][4:]
                hi, lo = levels
                assert samples[1][2:4] == ((hi + lo) * 5000,
                    round(10_000 * math.sqrt((hi ** 2 + lo ** 2) / 2)))
                for corrected, t in enumerate(pair):
                    sums = tuple(x + y for x, y in zip(totals[corrected], samples[corrected]))
                    totals[corrected] = sums
                    assert t.r(SYS + READY + ch, "B") == int(i == n)
                    assert t.r(SYS + COUNT + 2 * ch, "H") == i % n
                    assert read(t, SUM, ch) == (ZERO if i == n else sums)
                    expected = result(sums, n, corrected) if i == n else (-123,) * 12
                    assert read(t, DISPLAY, ch) == expected, (ch, i, n, expected)
                readings += 1
            if frames == jitter:
                peaks = [read(t, DISPLAY, ch)[4] for t in pair]
                assert peaks == [0, 500_000]
                print(f"CH{ch + 1} alternating +/-10 mV offset, VP (uV) v0.2.7 -> T10: {peaks}")
    print(f"{readings} acquisitions per ISO: analytical DC/RMS, matching peaks and timing OK")


def energy(pair):
    def run(t, ch, data, banks=1, zero=250):
        t.w(SYS + 0x60 + 0xC0 * ch, "i", zero)
        t.w(SYS + 0x558, "I", banks)
        t.w(SYS + 0x7BC, "I", len(data) + 20)
        # Excluded guard samples would dominate a small RMS if the interval
        # ran one element past either end.
        t.m.mem_write(DATA + 0x80000 * ch, b"\xff" * 20 +
                      struct.pack(f"<{len(data)}H", *data) + b"\xff" * 20)
        t.w(SYS + LIMIT + 2 * ch, "H", 1)
        t.call(MEASURE, ch)
        return read(t, INSTANT, ch)[2:4]

    before, after = pair
    for ch in range(2):
        for n in (34376, 34378, 34379, 65000):
            assert run(after, ch, [32000] * n) == (2_500_000, 2_500_000)
        # DC half-code, a tiny AC signal, and distinct DC in every bank.
        for banks in (1, 2, 5, 25, 50):
            for pattern in ([32], [-1], [1, -1], [0, 64], [96, -32], list(range(banks))):
                samples = [16000 + v for v in pattern] * (200 * banks // len(pattern))
                mean = sum(pattern) / len(pattern)
                rms = math.sqrt(sum(x * x for x in pattern) / len(pattern))
                dc, total = run(after, ch, samples, banks)
                assert abs(dc - mean * 10000 / 64) <= .51, (ch, banks, pattern, dc)
                assert abs(total - rms * 10000 / 64) <= .51, (ch, banks, pattern, total)
                hi, lo, *_, peak, vpp = read(after, INSTANT, ch)[:6]
                assert abs(hi - max(pattern) * 10000 / 64) <= .51
                assert abs(lo - min(pattern) * 10000 / 64) <= .51
                assert peak == (hi if abs(hi) >= abs(lo) else lo) and vpp == hi - lo
        # Actual interleaved lengths on timebase rows 19, 20 and 21.
        for n, banks in ((4752, 5), (9504, 10), (23752, 25), (181, 7), (243, 9)):
            count = n - 20
            rest = count % banks
            data = [16000] * (count - rest) + [22400] * rest
            dc, total = run(after, ch, data, banks)
            assert abs(dc - 1e6 * rest / count) <= .51, (n, banks, dc)
            assert abs(total - 1e6 * math.sqrt(rest / count)) <= .51, (n, banks, total)
        # Wide Q6 samples also overflow sum * 100 in a simple 32-bit port.
        assert run(after, ch, [64000] * 65000, zero=0) == (10_000_000, 10_000_000)
        assert run(after, ch, [0] * 65000, zero=1000) == (-10_000_000, 10_000_000)
        assert run(after, ch, [16000, 16064] * 200) == (5000, 7071)
        for n, banks in ((0, 1), (20, 1), (21, 2), (400, 0), (100, 0xffffffff)):
            after.w(SYS + 0x7BC, "I", n)
            after.w(SYS + 0x558, "I", banks)
            after.w(SYS + READY + ch, "B", 0)
            after.call(MEASURE, ch)
            assert not after.r(SYS + READY + ch, "B")
        # A corrupt zero must not make the fixed-point energy overflow.
        after.w(SYS + 0x7BC, "I", 47504)
        after.w(SYS + 0x558, "I", 50)
        after.w(SYS + 0x1C0, "I", 32768)
        after.w(SYS + 0x60 + 0xC0 * ch, "i", 495)
        after.call(MEASURE, ch)
        assert not after.r(SYS + READY + ch, "B")
        after.w(SYS + 0x1C0, "I", 64)
        after.w(SYS + 0x60 + 0xC0 * ch, "i", 250)
    # Show the original round-down and overflow on uniform guard samples.
    for t in pair:
        t.w(SYS + 0x558, "I", 1)
        t.w(SYS + 0x7BC, "I", 420)
        t.m.mem_write(DATA, struct.pack("<HH", 16000, 16064) * 210)
        t.call(MEASURE, 0)
    assert [read(t, INSTANT, 0)[3] for t in pair] == [0, 7071]
    print("RMS: 0/10 mV square 0 -> 7071 uV, fractional Q6, 1..50 banks and long records OK")


def reset(t):
    for ch in (0, 1):
        for limit in (0, 1):
            # A timebase change can reset the limit while sums are nonzero.
            t.w(SYS + READY + ch, "B", 0)
            t.w(SYS + LIMIT + 2 * ch, "H", 7)
            acquire(t, ch, 80, -20)
            assert t.r(SYS + COUNT + 2 * ch, "H") == 1
            t.w(SYS + LIMIT + 2 * ch, "H", limit)
            current = acquire(t, ch, 42, -58)
            assert read(t, DISPLAY, ch) == current
            assert read(t, SUM, ch) == ZERO
            assert t.r(SYS + COUNT + 2 * ch, "H") == 0
            assert t.r(SYS + READY + ch, "B") == 1
            assert t.r(SYS + LIMIT + 2 * ch, "H") == 1


def finish(t, ch, n, sums):
    """Inject exact 64-bit totals at the final group step, including edge cases."""
    sp = SP - 296
    t.w(sp, "II", addr(SUM, ch), addr(INSTANT, ch))
    t.w(sp + 12, "I", addr(DISPLAY, ch))
    t.w(sp + 96, "I", SYS + COUNT + 2 * ch)
    t.w(sp + 124, "I", n)
    t.w(SYS + COUNT + 2 * ch, "H", n)
    t.w(SYS + LIMIT + 2 * ch, "H", n)
    t.w(addr(SUM, ch), "12q", *sums)
    t.w(addr(INSTANT, ch), "12q", *sums)
    other = [read(t, b, 1 - ch) for b in (SUM, INSTANT, DISPLAY)]
    for i in range(3):  # r5-r7 are zero on entry to the original code
        t.m.reg_write(UC_ARM_REG_R5 + i, 0)
    t.m.reg_write(UC_ARM_REG_SP, sp)
    t.m.emu_start(BASE + 0x33E74, BASE + 0x34048, count=100_000)
    assert t.m.reg_read(UC_ARM_REG_PC) == BASE + 0x34048 and t.m.reg_read(UC_ARM_REG_SP) == sp
    assert t.r(SYS + COUNT + 2 * ch, "H") == 0
    assert read(t, SUM, ch) == ZERO and read(t, INSTANT, ch) == sums
    assert other == [read(t, b, 1 - ch) for b in (SUM, INSTANT, DISPLAY)]
    return read(t, DISPLAY, ch)


def arithmetic(t):
    rng = random.Random(350)
    boundary = (2**63 - 1, -(2**63), 2**31 - 1, -(2**31), 0, 2**31, -(2**31) - 1,
                2**32 - 1, -(2**32), 0, 1, -1)
    cases = 0
    for n in (1, 2, 3, 5, 7, 16, 29, 255, 256, 32767, 65535):
        for i in range(31):
            if i == 0:
                sums = boundary
            elif i == 1:
                # The two magnitudes only become equal *after* truncation.
                sums = (n * 17, -n * 17 - n + 1) + boundary[2:]
            else:
                bits = (24, 31, 32, 63)[i % 4]
                sums = tuple(rng.randrange(-(1 << bits), 1 << bits) for _ in range(12))
            assert finish(t, i % 2, n, sums) == result(sums, n, True), (n, sums)
            cases += 1
    print(f"{cases} exact signed arithmetic cases passed, including 64-bit extrema")


def cost(t, n):
    instructions = divisions = 0

    def trace(cpu, pc, size, data):
        nonlocal instructions, divisions
        instructions += 1
        divisions += int(pc == BASE + 0x3453C)

    record = (500000, -500000, -1300, 500000, 500000, 10**6, 10**6, 10**9,
              5 * 10**8, 5 * 10**8, 5000, 5000)
    hook = t.m.hook_add(UC_HOOK_CODE, trace)
    try:
        assert finish(t, 0, n, tuple(x * n for x in record)) == record
    finally:
        t.m.hook_del(hook)
    return instructions, divisions


def malformed(t):
    # The low half of an oversized n may still be a valid record length.
    # An invalid descriptor cannot be allowed to publish new measurements.
    sentinel = bytes((i % 251 for i in range(192)))
    for n in (0, 1, 20, 65536, 65536+420, 0x80000000+420, 0xffffffff):
        for ch in (0, 1):
            t.m.mem_write(SYS + INSTANT, sentinel)
            t.m.mem_write(SYS + DISPLAY, sentinel)
            t.w(SYS + 0x7BC, "I", n)
            t.w(SYS + 0x7B4 + 4*ch, "I", 0x43FFFFC0)
            t.call(MEASURE, ch)
            assert t.m.mem_read(SYS + INSTANT, 192) == sentinel
            assert t.m.mem_read(SYS + DISPLAY, 192) == sentinel
    print("Both channels reject short and oversized descriptors before sample access")


def main():
    images = ORIG.read_bytes(), OUT.read_bytes()
    pair = tuple(instrument(image) for image in images)
    groups(pair)
    reset(pair[1])
    energy(pair)
    # A fresh translation cache is needed for the shorter stop address
    # inside measure_channel, and for instruction hooks on the division path.
    malformed(instrument(images[1]))
    arithmetic(Bench(images[1]))
    for n in (1, 2, 7, 32):
        old, new = (cost(Bench(image), n) for image in images)
        print(f"AVG {n} completion (instructions, 64-bit divisions) v0.2.7 -> T10: {old} -> {new}")
        assert old[1] == 12 and new[1] < old[1] and new[0] < old[0]
        if n == 1:
            assert new[1] == 0


if __name__ == "__main__":
    main()
