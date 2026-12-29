"""Compare installed T10 ARM routines with the base v0.2.7 ISO, entirely offline."""

import itertools
import random
import struct

from unicorn import UC_HOOK_BLOCK, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_SP

from plus.armtest import BASE, RET, SP
from plus.pack import footer
from plus.paths import ORIG, OUT
from plus.upstream_test import Bench

if not __debug__:
    raise SystemExit("Tests require assertions")

FILL16, FILL32, COPY16, RLE = 0x356F4, 0x3570C, 0x35728, 0x135C4
POOL = 0x43000000
FRAME = 1022 * 600
GUARD = b"guard-01"


class Guarded(Bench):
    """Check individual reads too. Comparing bytes alone misses an over-read."""

    def __init__(self, image):
        super().__init__(image)
        self.m.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, self.check)

    def check(self, cpu, access, addr, size, value, data):
        if SP - 32 <= addr and addr + size <= SP:
            return
        if access == UC_MEM_READ and size == 4:
            # Unicorn can allow unaligned LDM accesses that fault on the A7.
            assert addr % 4 == 0, (hex(cpu.reg_read(UC_ARM_REG_PC)), hex(addr))
        start, length = self.src if access == UC_MEM_READ else self.dst
        assert start <= addr and addr + size <= start + length, (
            hex(cpu.reg_read(UC_ARM_REG_PC)), hex(addr), size, hex(start), length
        )

    def guarded(self, pc, dst, arg, n):
        # Bench.call also checks the return PC, SP, r4-r11 and d8-d15.
        self.src = (arg, 2 * n) if pc in (COPY16, RLE) else (0, 0)
        self.dst = (dst, n * (4 if pc == FILL32 else 2))
        return self.call(pc, dst, arg, n)


def memory(pair):
    initial = random.Random(1903).randbytes(1024)
    cases = 0
    for n in (0, 1, 2, 3, 7, 8, 9, 15, 16, 17, 18, 30, 31, 32, 33, 63, 64, 65, 129):
        for align in range(4):
            dst = 256 + align
            for pc, width in ((FILL16, 2), (FILL32, 4)):
                value = 0xA507E1C3
                expected = bytearray(initial)
                expected[dst:dst + n * width] = value.to_bytes(4, "little")[:width] * n
                for t in pair:
                    t.m.mem_write(POOL, initial)
                    end = t.guarded(pc, POOL + dst, value, n)
                    assert end == POOL + dst + n * width
                    assert t.m.mem_read(POOL, len(initial)) == expected, (hex(pc), align, n)
                cases += 1
            for delta in (-64, -32, -31, -4, -2, -1, 0, 1, 2, 4, 31, 32, 64, 384, 385, 386, 387):
                src = dst + delta
                expected = bytearray(initial)
                # The stock routine intentionally copies forwards even when the
                # next source halfword has already been overwritten.
                for k in range(0, 2 * n, 2):
                    expected[dst + k:dst + k + 2] = expected[src + k:src + k + 2]
                for t in pair:
                    t.m.mem_write(POOL, initial)
                    end = t.guarded(COPY16, POOL + dst, POOL + src, n)
                    assert end == POOL + dst + n * 2
                    assert t.m.mem_read(POOL, len(initial)) == expected, (align, n, delta)
                cases += 1
    print(f"{cases} memory cases passed on both images (bounds, overlap, alignment, ABI)")


def decode(encoded):
    out = bytearray()
    pos = 0
    while pos < len(encoded):
        tag = encoded[pos]
        pos += 1
        count = (tag & 127) + 1
        end = pos + (2 if tag & 128 else 2 * count)
        assert end <= len(encoded)
        out += encoded[pos:end] * (count if tag & 128 else 1)
        pos = end
    return out


def reference_rle(data):
    """Partition maximal constant runs first. Group the remaining singletons."""
    out, singles = bytearray(), bytearray()

    def flush():
        if singles:
            out.append(len(singles)//2-1)
            out.extend(singles)
            singles.clear()

    for (value,),group in itertools.groupby(struct.iter_unpack("<H",data)):
        n = sum(1 for _ in group)
        pixel = value.to_bytes(2,"little")
        if n>1:
            flush()
        while n>=2:
            span = min(128,n)
            out.append(127+span)
            out.extend(pixel)
            n -= span
        if n:
            singles.extend(pixel)
            if len(singles)==256:
                flush()
    flush()
    return bytes(out) if len(out)<len(data) else b""


def streams():
    yield []
    for n in (1, 2, 3, 8, 9, 10, 11, 126, 127, 128, 129, 130, 255, 256, 257):
        yield [0xE312] * n
        yield list(range(n))
        yield [0] * n + [1] * 2 + [65535] * (n + 1)
        yield list(range(n)) + [0xA1B2] * 129 + list(range(n))
    # Mismatches in each position of a group of four loaded words.
    for n in range(2, 131):
        yield [0x11BB] * n + [0xCCDD] + [0x11BB] * 129
        yield [0x1A2B]*131 + list(range(n)) + [0xABCD]*127
    for n in (1,2,3,7,9,10,31,32,63,64,127,128,129,130,255,256,257):
        yield [0xffff]*129 + [0x3579,0x1862,0x1862]*n
        yield list(range(n)) + [0x4421]*258 + list(reversed(range(n)))
    rng = random.Random(8219)
    for _ in range(100):
        pixels = []
        for _ in range(rng.randint(1, 15)):
            if rng.randrange(2):
                pixels += [rng.randrange(65536)] * rng.randint(1, 300)
            else:
                pixels += [rng.randrange(65536) for _ in range(rng.randint(1, 130))]
        yield pixels


def snapshots(pair):
    cases = raw = 0
    for i, pixels in enumerate(streams()):
        data = struct.pack(f"<{len(pixels)}H", *pixels)
        expected = reference_rle(data)
        # Also stress the fallback for byte-misaligned input.
        for offset in range(4):
            src, dst = POOL + offset, POOL + 0x10000 + (i % 4)
            seed = b"\xC5" * len(data)
            outputs = []
            for t in pair:
                t.m.mem_write(src - 8, GUARD + data + GUARD)
                t.m.mem_write(dst - 8, GUARD + seed + GUARD)
                size = t.guarded(RLE, dst, src, len(pixels))
                assert t.m.mem_read(src - 8, len(data) + 16) == GUARD + data + GUARD
                buf = t.m.mem_read(dst - 8, len(data) + 16)
                assert buf[:8] == buf[-8:] == GUARD
                outputs.append((size, buf[8:-8]))
            # Include partially produced records when the caller must use raw.
            assert outputs[0] == outputs[1], (i, offset, len(pixels))
            assert bytes(buf[8:8+size]) == expected, (i,offset,size)
            if size:
                assert size < len(data) and decode(buf[8:8 + size]) == data
                assert buf[8 + size:-8] == seed[size:]
            else:
                raw += 1
            cases += 1
    assert 0 < raw < cases
    print(f"{cases} byte-identical FDSS cases ({raw} raw fallbacks), decoded and bounded")


IMAGE = 0x41E7B9C8
LCD = 0x41FB8FE8
HEADER = 4096
EXE = 0x51000
MIN_SIZE = EXE + 36 + 36
MAX_SIZE = LCD - IMAGE + HEADER


def scanner(image):
    """Run the entire application-side scanner with a memory-only FatFs."""
    t = Bench(image)
    m = t.m
    name = OUT.name.encode("ascii") + b"\0"
    effects = []
    seeks, reads = [], []
    opened = directory = None
    position = 0
    cases = 0

    def opendir(handle, path, *_):
        nonlocal directory
        assert directory is None and m.mem_read(path, 3) == b"0:\0"
        directory = handle

    def closedir(handle, *_):
        nonlocal directory
        assert directory == handle
        directory = None

    def readdir(handle, info, *_):
        if directory is None:
            return 9  # FR_INVALID_OBJECT. Stock probes again after f_closedir.
        assert directory == handle
        t.w(info, "Q", length)
        m.mem_write(info + 13, b"DPOS35~1.ISO\0")
        m.mem_write(info + 26, name)

    def open_file(handle, path, mode, _):
        nonlocal opened, position
        assert opened is None and directory is None
        assert m.mem_read(path, len(name)) == name and mode == 1
        opened, position = handle, 0

    def close_file(handle, *_):
        nonlocal opened
        assert opened == handle
        opened = None
        effects.append("close")

    def seek(handle, unused, lo, hi):
        nonlocal position
        assert handle == opened and hi == 0 and lo in (0, HEADER)
        seeks.append(lo)
        if fault == ("seek", lo):
            return 1
        position = lo

    def read(handle, dst, size, br):
        nonlocal position
        assert handle == opened and dst == IMAGE and dst + size <= LCD
        assert SP - 2048 <= br <= SP - 4 and br % 4 == 0
        reads.append((position, size))
        block = contents[position:position + size]
        assert len(block) == size
        # Stale bytes complete the expected image even when a read is short.
        # A check of the magic or checksum alone must not permit installation.
        m.mem_write(dst, block)
        err = fault[0] if fault and fault[1] == position else None
        done = {"short": size - 1, "empty": 0, "error": 0}.get(err, size)
        if err != "no-count":
            t.w(br, "I", done)
        position += done
        return int(err in ("error", "error-full"))

    def persist(dev, addr, ptr, size):
        assert (dev, addr, size) == (0, 0xA8000, HEADER)
        assert m.mem_read(ptr, size) == bytes(size)
        effects.append("update")

    t.fake(0x5AA2C, opendir)
    t.fake(0x5AB20, closedir)
    t.fake(0x5AB48, readdir)
    t.fake(0x59B8C, open_file)
    t.fake(0x5A694, close_file)
    t.fake(0x5A6CC, seek)
    t.fake(0x59F7C, read)
    t.fake(0x5AD8C, lambda *_: effects.append("unlink"))
    t.fake(0x43874, persist)
    t.fake(0x67574, lambda *_: effects.append("reset"))

    def run(data, *, reported=None, fail=None, accept=False):
        nonlocal contents, length, fault, cases
        contents, fault = data, fail
        length = len(data) if reported is None else reported
        seeks.clear()
        reads.clear()
        effects.clear()
        m.mem_write(IMAGE - 8, GUARD)
        m.mem_write(LCD, GUARD)
        m.mem_write(0x42E59B10, b"\xA5" * HEADER)
        # The full checksum loop exceeds Bench.call's 20 M instruction ceiling.
        m.reg_write(UC_ARM_REG_SP, SP)
        m.reg_write(UC_ARM_REG_LR, RET)
        m.emu_start(BASE + 0x4F134, RET, count=40_000_000)
        assert m.reg_read(UC_ARM_REG_PC) == RET and m.reg_read(UC_ARM_REG_SP) == SP
        assert directory is None and opened is None
        assert m.mem_read(IMAGE - 8, 8) == m.mem_read(LCD, 8) == GUARD
        expected = ["close", "update", "reset"] if accept else ["close"]
        assert effects == expected, (cases, length, fault, effects)
        ops = [] if reported is not None else [(0, HEADER), (HEADER, length - HEADER)]
        if data[:8] != b"DPOS350P" or (fail and fail[1] == 0):
            ops = ops[:1]
        assert seeks == [pos for pos, _ in ops], (cases, seeks)
        if fail and fail[0] == "seek":
            ops = ops[:-1]
        assert reads == ops, (cases, reads)
        cases += 1

    contents = fault = None
    length = 0
    for bad in (0, 999, 1000, 4095, 4096, 4131, 4132, MIN_SIZE - 1, MAX_SIZE + 1,
                0xFFFFFFFF, (1 << 32) + len(image), (1 << 64) - 1):
        run(b"", reported=bad)
    for where in (0, HEADER):
        for kind in ("seek", "short", "empty", "no-count", "error", "error-full"):
            run(image, fail=(kind, where))
    run(b"X" + image[1:])

    def sample(size=MIN_SIZE, declared=36, magic=b"eGON.EXE"):
        buf = bytearray(image[:size].ljust(size, b"\0"))
        buf[EXE + 4:EXE + 12] = magic
        struct.pack_into("<I", buf, EXE + 16, declared)
        buf[-36:] = footer(buf)
        return bytes(buf)

    run(sample(magic=b"EGON.EXE"))
    run(sample(magic=b"eGON.BMP"))
    for invalid in (0, 32, 35, 37, 0xFFFFFFFF):
        run(sample(declared=invalid))
    smallest = sample()
    for i in range(9):
        broken = bytearray(smallest)
        broken[-36 + i * 4] ^= 1
        run(bytes(broken))
    run(smallest, accept=True)
    run(sample(MAX_SIZE, MAX_SIZE - EXE - 36), accept=True)
    for valid in (ORIG.read_bytes(), image):
        run(valid, accept=True)
    print(f"{cases} ARM scanner cases passed (FatFs, eGON, 9 sums, full v0.2.7 and T10)")


def count(t, pc, *args):
    """ARM state only. Count instructions in visited blocks, not A7 cycles."""
    total = 0

    def block(cpu, addr, length, data):
        nonlocal total
        assert length % 4 == 0
        total += length // 4

    hook = t.m.hook_add(UC_HOOK_BLOCK, block)
    try:
        # A previous (unmeasured) call may already have translated this
        # kernel without block instrumentation.
        t.m.ctl_flush_tb()
        result = t.call(pc, *args)
    finally:
        t.m.hook_del(hook)
    return total, result


def benchmark(image):
    t = Bench(image)
    src, dst = 0x41BFBF68, 0x41FB8FE8
    size = 2 * FRAME
    data = b"\x7C\xE1" * FRAME
    t.m.mem_write(src - 8, GUARD + data + GUARD)
    t.m.mem_write(dst - 8, GUARD + bytes(size) + GUARD)
    t.w(0x40095498, "I", src)
    cache = []
    t.fake(0x3E6F4, lambda *_: cache.append(True))
    results = {}
    for name, pc, args in (
        ("fill16", FILL16, (dst, 0xE17C, FRAME)),
        ("fill32", FILL32, (dst, 0xE17CE17C, FRAME // 2)),
        ("copy16", COPY16, (dst, src, FRAME)),
        ("fb_present", 0x3442C, ()),
    ):
        t.m.mem_write(dst, bytes(size))
        results[name], _ = count(t, pc, *args)
        assert t.m.mem_read(dst - 8, size + 16) == GUARD + data + GUARD
    assert cache == [True]
    results["fb_clear"], _ = count(t, 0x34454)
    assert t.m.mem_read(src - 8, size + 16) == GUARD + bytes(size) + GUARD
    assert t.m.mem_read(dst - 8, size + 16) == GUARD + data + GUARD
    results["RLE solid"], used = count(t, RLE, src, dst, FRAME)
    assert used > 0 and decode(t.m.mem_read(src, used)) == data
    return results


def main():
    before, after = ORIG.read_bytes(), OUT.read_bytes()
    pair = Guarded(before), Guarded(after)
    memory(pair)
    snapshots(pair)
    scanner(after)
    old, new = benchmark(before), benchmark(after)
    print(f"ARM instructions per {FRAME}-pixel frame, v0.2.7 -> T10")
    for name, n in new.items():
        print(f"  {name:12s} {old[name]:9d} -> {n:9d} ({old[name] / n:.2f}x)")
        assert n < old[name], name


if __name__ == "__main__":
    main()
