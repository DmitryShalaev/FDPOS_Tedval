"""Low-frequency regression. Run firmware timebase control and dispatcher in ARM.
The mock capture responds ONLY at the stock full-record entry. No FPGA, USB or device IO.
"""

import math
import struct

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import (
    UC_ARM_REG_LR,
    UC_ARM_REG_PC,
    UC_ARM_REG_R0,
    UC_ARM_REG_R2,
    UC_ARM_REG_SP,
)

from plus.armtest import BASE, DATA, GEN, SYS, TOUCH, B, Machine
from plus.pack import SHA, PLUS_SHA, elfparts, sha
from plus.paths import BUILD, INPUTS, ORIG, OUT

if not __debug__:
    raise SystemExit("Run tests without -O")


class LF(Machine):
    def __init__(self, img, mode=36):
        super().__init__(img)
        self.records = []
        self.calls = []
        self.rows = []
        self.stop = None
        self.run(0x3E738)
        self.run(0x3A680)
        self.run(0x37B48)
        self.w(TOUCH + 0x18, "B", mode)
        self.w(B + 0x47, "B", 1)
        self.w(B + 0x4C, "I", 1000)
        self.w(SYS + 0x41, "B", 6)
        self.w(SYS + 0x105, "B", 6)
        self.w(SYS + 0x3C, "B", 0)
        self.w(SYS + 0x38, "B", 1)
        self.w(SYS + 0x5F0, "I", 0x5A92F37)
        self.w(SYS + 0x50, "q", 1000000)
        self.w(SYS + 0x110, "q", 1000000)
        self.w(SYS + 0x58, "q", 1000000)
        self.w(SYS + 0x118, "q", 1000000)
        self.w(0x42E42898, "6i", 50000000, 5000, 2500, 999, 3000, -3000)
        self.w(B + 0xAC64, "II", 10, 40)
        self.w(B + 0xAC60, "B", 1)
        self.w(B + 0x54, "III", 10, 100, 20)
        self.w(SYS + 0xB30, "I", 250)
        self.w(SYS + 0xB4C, "I", 250)
        self.w(SYS + 0x910, "q", 0)
        self.w(SYS + 0x970, "q", 500000)
        self.w(B + 0xAD08, "d", 1.0)
        self.ph = -45
        self.response = 0.5
        self.ref = 1.0
        self.autorange = False
        for pc in (
            0x4D18C,
            0x42CF0,
            0x49B08,
            0x3F948,
            0x3F160,
            0x63F04,
            0x63CD0,
            0x63CB0,
            0x4A510,
            0x63328,
            0x5F1F0,
            0x4C544,
            0x41918,
            0x342CC,
            0x342DC,
            0x3E6F4,
            0x2CCCC,
            0x2DC40,
            0x2EA38,
            0x2ECC4,
            0x2CE7C,
            0x2EBC8,
            0x2EBA8,
            0x38E40,
            0x3CD44,
            0x2D6D4,
            0x2D6F8,
            0x2D164,
        ):
            self.watch(pc, self.stub)
        for pc in (0x4191C, 0x419CC, 0x37AB8, 0x3A044, 0x3A53C, 0x3A51C, 0x3A504, 0x3A4E4):
            self.watch(pc, self.watchcall)

    def watch(self, pc, cb):
        def fn(m, a, size, user):
            cb(a - BASE, m)

        self.m.hook_add(UC_HOOK_CODE, fn, begin=BASE + pc, end=BASE + pc)

    def watchcall(self, pc, m):
        self.calls.append(pc)

    def stub(self, pc, m):
        if pc == 0x49B08 and self.stop == len(self.records):
            self.w(TOUCH + 0x15, "B", 1)
        if pc == 0x41918:
            f = self.r(GEN + 0x2EFC, "I")
            ticks = self.r(SYS + 0x590, "Q")
            step = self.r(SYS + 0x558, "I")
            n = self.r(SYS + 0x2B0, "I")
            samples_per_sec = self.r(SYS + 0x538, "Q") / 1000
            self.records.append((f, ticks, step, n, samples_per_sec))
            # Put generated data at the measured stride in the two stock buffers.
            assert 0 < step <= 50 and 0 < n <= 201000 and 0 < f and samples_per_sec > 0
            # Record the ADC clock above. Generate the injected Q6 pair on
            # the post-interpolation grid, as in the actual capture.
            p = self.r(SYS + 0x530, "Q") / (1000 * step * f)
            for k, phase in enumerate((0, self.ph)):
                a = bytearray()
                for j in range(0, n, step):
                    y = 250 + 100 * (self.ref if k == 0 else self.response) * math.sin(
                        2 * math.pi * j / (step * p) + math.radians(phase + len(self.records) * 41)
                    )
                    a.extend(struct.pack("<H", round(y * 64)) * min(step, n - j))
                raw = memoryview(a).cast("H")
                self.w(SYS + 0xB28 + 28 * k, "II", max(raw) // 64, min(raw) // 64)
                m.mem_write(DATA + 0x62250 * k, bytes(a))
            self.w(SYS + 0xB30, "I", 420 if self.autorange and len(self.records) == 1 else 250)
            self.w(SYS + 0xB4C, "I", 250)
            self.w(SYS + 0x910, "q", round(self.ref * 1e6))
            self.w(SYS + 0x970, "q", round(self.response * 1e6))
        if pc in (0x2D6D4, 0x2D6F8):
            raw = m.reg_read(UC_ARM_REG_R2)
            v = raw if raw < 2**31 else raw - 2**32
            self.rows.append(v / (10 ** self.r(m.reg_read(UC_ARM_REG_SP), "I")))
        if pc == 0x38E40:
            m.reg_write(UC_ARM_REG_R0, 64)
        if pc == 0x2D164:
            m.reg_write(UC_ARM_REG_R0, 40)
        m.reg_write(UC_ARM_REG_PC, m.reg_read(UC_ARM_REG_LR))


def check_lf():
    orig = ORIG.read_bytes()
    mod = OUT.read_bytes()
    assert sha(orig) == SHA and sha(mod) == PLUS_SHA
    _, syms = elfparts((BUILD / "bode.elf").read_bytes())
    expected = 20 * math.log10(0.5)

    def correct_gain(m, k):
        # Below 1 MHz the estimator now sees the quantized sine, not the
        # nominal injected Vpp. Keep the high-frequency check unchanged.
        limit = 0.0002 if m.records[3 * k][0] < 1_000_000 else 1e-8
        return abs(m.r(B + 0x3EE8 + 8 * k, "d") - expected) < limit

    print(
        "LF: real timing, timebase mode, dispatcher, math, scaling and formatting; mock full-record input."
    )
    old = LF(orig)
    old.run(0x37AB8)
    assert old.calls.count(0x4191C) == 13 and len(old.records) == 8
    assert math.isinf(old.r(B + 0x3EE8, "d")) and 999 in old.rows
    print("v0.2.7: stale CH1=0, CH2=500000 before 10..100 Hz, 13 Roll skips; cursor shows +999 dB.")
    # T1 comparison is optional, because its image is distributed separately.
    t1 = INPUTS / "DPOS350P_Bode_T1.iso"
    if t1.exists():
        assert (
            sha(t1.read_bytes())
            == "048bd0d89c80ff3f444b33fe9e56fca5e71c834fbb48efc42118494f14ad8e47"
        )
        q = LF(t1.read_bytes())
        q.run(0x37AB8)
        assert q.calls.count(0x4191C) == 39 and q.r(B + 0xAC88, "d") == -32768
        print("T1 comparison: 39 Roll skips, 13 missing gain points, invalid cursor suppressed.")
    for mode in [34, 35, 36]:
        fresh = LF(mod, mode)
        fresh.run(0x37AB8)
        assert len(fresh.records) == 63 and 0x4191C not in fresh.calls
        assert fresh.calls.count(0x3A4E4) == 63 and 0x3A504 not in fresh.calls
        assert fresh.calls.count(0x3A044) == 21 and fresh.calls.count(0x3A53C) == 42
        assert all(correct_gain(fresh, k) for k in range(21))
        assert all(fresh.r(B + 0x7D68 + 2 * k, "h") == -45 for k in range(21))
        assert fresh.rows[-6:] == [-6.02, -45, -6.02, -45, 0, 0] and 999 not in fresh.rows
        assert fresh.r(SYS + 0x2A9, "B") == 33
        print(
            "T10 mode %d, 10..100 Hz: 63 full-record calls, 21 valid points, cursor -6.02 dB / -45 deg."
            % mode
        )
    p = LF(mod)
    for f in range(10, 51):
        p.records.clear()
        p.run(syms["take"] | 1, f)
        assert len(p.records) == 1 and p.records[0][0] == f
        assert p.records[0][1] == (50000000000 if f < 40 else 20000000000)
        assert p.r(SYS + 0x28, "B") == 0 and p.r(SYS + 0x2A9, "B") == 33
        assert p.r(SYS + 0x2BC, "I") <= p.r(SYS + 0x520, "I")
    print("All integer frequencies 10..50 Hz requested unchanged, 50 and 20 ms/div, no Roll skips.")
    old50 = LF(orig)
    old50.w(B + 0x54, "III", 50, 1000, 20)
    old50.run(0x3A300)
    assert old50.records[0][0] == 49
    print("v0.2.7 requested 50 Hz, first generator command 49 Hz.")
    # The native editor clamps crossing endpoints to equality. The result
    # is a fixed-frequency measurement, including at the range limits.
    for lo, hi in [(10, 10), (10, 39), (39, 50), (50, 1000), (10, 20000), (50000000, 50000000)]:
        z = LF(mod)
        z.w(B + 0x54, "III", lo, hi, 20)
        if lo == hi:
            z.w(0x42E554B0 + 0x4C0 + 245 * 8, "d", 1.0)  # neutral gain at 50 MHz
            z.run(0x37AB8)
            assert z.rows[-6:] == [-6.02, -45, -6.02, -45, 0, 0]
            assert math.isclose(z.r(B + 0xAC70, "d"), lo) and z.r(B + 0xAC80, "d") == 0
        else:
            z.run(0x3A300)
        actual = [r[0] for r in z.records]
        required = [round(lo * (hi / lo) ** (j / 20)) for j in range(21) for _ in range(3)]
        assert actual == required and actual[0] == lo and actual[-1] == hi
        assert all(correct_gain(z, j) for j in range(21))
        assert all(z.r(B + 0x7D68 + 2 * j, "h") == -45 for j in range(21))
        print("T10 %d..%d Hz, 63 captures with nearest integer rounding: OK" % (lo, hi))
    p.w(SYS + 0x588, "B", 33)
    p.run(0x3BE78)
    assert p.r(SYS + 0x28, "B") == 1
    for cut in (0, 1, 2):
        stop = LF(mod)
        stop.stop = cut
        stop.run(0x3A300)
        assert len(stop.records) == cut and stop.r(B + 0x47, "B") == 0
        assert stop.r(SYS + 0x2A9, "B") == 33
    print("Normal Roll threshold restored including Stop on any of the three captures.")
    ar = LF(mod)
    ar.autorange = True
    ar.run(syms["take"] | 1, 10)
    assert len(ar.records) == 2 and ar.r(SYS + 0x41, "B") == 5 and ar.r(SYS + 0x2A9, "B") == 33
    print("Autorange repeated capture at 10 Hz: OK")
    for start in [10, 50]:
        s = LF(mod)
        s.ph = 0
        s.response = 1.0
        s.w(B + 0x54, "III", start, 1000, 30)
        s.run(0x37AB8)
        assert len(s.records) == 93 and s.records[0][0] == start
        assert all(
            s.r(B + 0x3EE8 + 8 * k, "d") == 0 and s.r(B + 0x7D68 + 2 * k, "h") == 0
            for k in range(31)
        )
        assert s.rows[-6:] == [0] * 6
        print("Matched inputs %d..1000 Hz, 31 points: 0 dB / 0 deg." % start)
    for a, b in [(0, 1), (1, 0), (0, 0)]:
        s = LF(mod)
        s.ref = a
        s.response = b
        s.run(0x37AB8)
        assert all(abs(v) < 999 for v in s.rows)
        assert s.r(B + 0xAC88, "d") == -32768
        assert not any(s.m.mem_read(B + 0x8D20, 867 * 2))
    print("Zero CH1, zero CH2, both zero: no fake gain or +/-999 label.")
    print("LF PASS")


if __name__ == "__main__":
    check_lf()
