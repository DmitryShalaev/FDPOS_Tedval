"""Exercise the installed A7 min/max and wide energy loops at raw Q boundaries."""

import random
import struct

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP

from plus.armtest import BASE, DATA, SP, SYS, wave
from plus.measure_test import DISPLAY, INSTANT, LIMIT, MEASURE, instrument, read
from plus.paths import ORIG, BUILD, OUT
from plus.upstream_test import Bench

if not __debug__:
    raise SystemExit("Tests require assertions")


def kernel_addresses():
    # Resolve local labels, but execute the ISO bytes, including stock tail code.
    elf = (BUILD / "base_fixes.elf").read_bytes()
    offset = struct.unpack_from("<I", elf, 32)[0]
    size, n = struct.unpack_from("<HH", elf, 46)
    table = [struct.unpack_from("<10I", elf, offset + i * size) for i in range(n)]

    def data(s):
        return elf[s[4]:s[4] + s[5]]

    symbols = next(s for s in table if s[1] == 2)
    names = data(table[symbols[6]])
    return {names[p:names.index(b"\0", p)].decode(): v
            for p, v, _, _, _, ix in struct.iter_unpack("<IIIBBH", data(symbols)) if ix}


def loops():
    rng = random.Random(3509)
    cpu = Bench(OUT.read_bytes()).m
    labels = kernel_addresses()
    mask = 0xffffffff

    def guard(m, access, addr, size, value, data):
        nonlocal reads
        if SP - 16 <= addr and addr + size <= SP:
            return
        assert access == UC_MEM_READ and size in (2, 4)
        assert addr == start + reads * stride and addr + size <= end, (addr, size, reads)
        assert size == 2 or (addr % 4 == 0 and stride == 2)
        reads += size // 2

    hook = cpu.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, guard)

    def setreg(i, value):
        cpu.reg_write(UC_ARM_REG_R0 + i, value & mask)

    def reg(i):
        return cpu.reg_read(UC_ARM_REG_R0 + i)

    def run(begin, stop):
        cpu.reg_write(UC_ARM_REG_SP, SP)
        cpu.emu_start(begin, stop, count=1_000_000)
        assert cpu.reg_read(UC_ARM_REG_PC) == stop and cpu.reg_read(UC_ARM_REG_SP) == SP
        assert reads == n

    cases = peaks = 0
    for step in (1, 2, 7, 50):
        stride = step * 2
        for lead in (0, 2):
            start = DATA + lead
            for n in (*range(1, 34), 63, 64, 65, 257, 65515 // step):
                end = start + stride * (n - 1) + 2
                for zero in (-8388608, -1, 0, 16000, 32768, 65535, 65536, 8388608):
                    if zero == 0:
                        a = (65535,) * n
                    elif zero == 65535:
                        a = (0,) * n
                    elif zero == 32768:
                        a = (0, 65535) * (n // 2) + (1,) * (n % 2)
                    else:
                        a = struct.unpack(f"<{n}H", rng.randbytes(2 * n))
                    b = bytearray(b"\xf1" * (end - start))
                    b[::stride] = bytes(v & 255 for v in a)
                    b[1::stride] = bytes(v >> 8 for v in a)
                    cpu.mem_write(start, bytes(b))
                    if step == 1:
                        for i, v in enumerate((0, -1, start - 20, n)):
                            setreg(i, v)
                        reads = 0
                        run(BASE + 0x32F00, BASE + 0x32F24)
                        assert (reg(0), reg(1), reg(2), reg(3)) == (max(a), min(a), end, 0)
                        peaks += 1
                    dc = -0x111222333
                    square = 0x1234fedcba
                    for i, v in enumerate((zero, 37, n, 0, dc, dc >> 32, 741, 995, square,
                                           square >> 32, 1045, 1167, stride)):
                        setreg(i, v)
                    cpu.reg_write(UC_ARM_REG_LR, start)
                    reads = 0
                    run(labels["energy_bulk"], labels["totals"])
                    assert cpu.reg_read(UC_ARM_REG_LR) == start + stride * n
                    assert [reg(i) for i in (0, 1, 2, 6, 7, 10, 11, 12)] == [
                        zero & mask, 37, 0, 741, 995, 1045, 1167, stride]
                    dc += sum(a) - zero * n
                    square += sum((v - zero) ** 2 for v in a)
                    assert (reg(4), reg(5)) == (dc & mask, (dc >> 32) & mask)
                    assert (reg(8), reg(9)) == (square & mask, square >> 32)
                    cases += 1
    cpu.hook_del(hook)
    print(f"Q6: {peaks} min/max, {cases} energy loops. All input reads and 64-bit totals exact")


def counts():
    machines = [instrument(path.read_bytes()) for path in (ORIG, OUT)]
    for n, banks in ((420, 1), (34240, 1), (4752, 5), (23752, 25), (47504, 50)):
        data = wave(period=40, n=n)[0]
        counts = []

        def count(*args):
            nonlocal total
            total += 1

        for t in machines:
            t.w(SYS + 0x558, "I", banks)
            t.w(SYS + 0x7BC, "I", n)
            t.w(SYS + LIMIT, "H", 1)
            t.m.mem_write(DATA, data)
            total = 0
            hook = t.m.hook_add(UC_HOOK_CODE, count)
            t.call(MEASURE, 0)
            t.m.hook_del(hook)
            counts.append(total)
            assert read(t, INSTANT, 0) == read(t, DISPLAY, 0)
        assert read(machines[1], DISPLAY, 0)[:6] == (1000000, -1000000, 0, 707105, 1000000, 2000000)
        assert counts[1] < counts[0]
        print(f"Measure CH1, {n} samples, {banks} banks, ARM instructions v0.2.7 -> T10: {counts}")


if __name__ == "__main__":
    loops()
    counts()
