"""Independent direct sums, array guards and A32 instruction counts for ACQ."""
import random
import struct
from itertools import accumulate

from unicorn import UC_PROT_NONE

from plus.armtest import SYS
from plus.pack import PLUS_SHA, sha
from plus.paths import ORIG, OUT
from plus.upstream_test import Bench

FIR, SMOOTH = 0x40F18, 0x40FC4
END = 0x43C00000


def configure(b, k, row, w=0, scale=7, enabled=True):
    p = END - len(row) * 2
    b.w(SYS + 0x3E + k * 196, "B", int(enabled))
    b.w(SYS + 0x41 + k * 196, "B", scale)
    b.w(SYS + 0x1C0, "I", 64)
    b.w(SYS + 0x662, "H", w)
    b.w(SYS + 0x70D, "B", 1)
    b.w(SYS + 0x7B4 + 4 * k, "I", p)
    b.w(SYS + 0x7BC, "I", len(row))
    b.w(p - 4, "I", 0x1234ABCD)
    if row:
        b.w(p, f"{len(row)}H", *row)
    return p


def tests(b):
    b.m.mem_protect(END, 4096, UC_PROT_NONE)
    rng = random.Random(35010)
    count = 0

    def run(k, row, result, func, **kwargs):
        nonlocal count
        p = configure(b, k, row, **kwargs)
        b.call(func, k)
        assert b.r(p - 4, "I") == 0x1234ABCD
        if row:
            assert bytes(b.m.mem_read(p, 2 * len(row))) == struct.pack(f"<{len(row)}H", *result)
        count += 1

    for w in range(2, 257):
        for n in (w - 1, w, w + 35):
            # Include all-ones input at the upper bound of sum / width.
            row = [65535] * n if n == w else [rng.randrange(65536) for _ in range(n)]
            reference = row.copy()
            prefix = list(accumulate(row, initial=0))
            for j in range(n - w + 1):
                reference[j] = (prefix[j + w] - prefix[j]) // w
            run(w & 1, row, reference, FIR, w=w)
    for k in (0, 1):
        for n in (0, 1, 2, 3, 10, 128, 951, 4096):
            row = [rng.randrange(65536) for _ in range(n)]
            for w in (0, 1, 257, 65535):
                run(k, row, row, FIR, w=w)
            run(k, row, row, FIR, w=2, enabled=False)
            run(k, row, row, SMOOTH, enabled=False)
            for scale, limit, times in ((7, 320, 3), (12, 960, 6)):
                expect = row.copy()
                for _ in range(times):
                    for j in range(1, n):
                        x, y = expect[j - 1:j + 1]
                        step = int(max(-limit, min(limit, x - y)) / 2)
                        expect[j - 1], expect[j] = x - step, y + step
                assert sum(row) == sum(expect)
                run(k, row, expect, SMOOTH, scale=scale)
    b.w(SYS + 0x2B0, "I", 128)
    row = list(range(130))
    for k in (0, 1):
        run(k, row, row, FIR, w=8)
    print(f"ACQ {count} guarded filters: all 255 widths, 3/6 passes, zero/one and disabled OK")


def benchmark(image):
    # Give the historical version one extra readable word. No padding
    # is available to the new implementation in tests() above.
    row = [16000 + ((i * 271) % 5000) for i in range(23752)]
    for func in (FIR, SMOOTH):
        counts = []
        for iso in (ORIG.read_bytes(), image):
            b = Bench(iso)
            configure(b, 0, row, 256)
            counts.append(b.count(func))
        assert counts[1] < counts[0]
        print(f"ACQ {func:#x}, {len(row)} words, instructions v0.2.7 -> T10: {counts}")


if __name__ == "__main__":
    image = OUT.read_bytes()
    assert sha(image) == PLUS_SHA
    tests(Bench(image))
    benchmark(image)
