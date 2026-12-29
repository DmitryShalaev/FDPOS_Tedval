"""AutoSet source changes on the ARM acquisition path, with synthetic Q6 inputs."""
import struct

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import (UC_ARM_REG_CPSR, UC_ARM_REG_LR, UC_ARM_REG_R4,
                               UC_ARM_REG_R11, UC_ARM_REG_SP)

from plus.armtest import BASE, SYS
from plus.autoset_test import Capture
from plus.paths import ORIG, OUT
from plus.upstream import START

if not __debug__:
    raise SystemExit("Tests require assertions")


class Source(Capture):
    def fake(self, pc, fn):
        # The range-only test skips the final crossing score. Run it here.
        if pc != 0x6382C:
            return super().fake(pc, fn)

    def __init__(self, image, enabled, source, hz, dc):
        super().__init__(image, enabled)
        self.frequency, self.dc = hz, dc
        self.w(SYS + 0x27C, "B", source)
        self.trace = []
        self.scored = 0
        self.entry = self.r(BASE + 0x63830, "I") & ~1
        assert BASE + 0x63834 <= self.entry < BASE + 0x63A38
        for pc in (0x4CDAC, 0x4CE20, 0x4CE3C, 0x6382C, self.entry - BASE, 0x4CE40):
            self.m.hook_add(UC_HOOK_CODE, self.observe, begin=BASE + pc, end=BASE + pc)

    def adc(self, *args):
        super().adc(*args)  # 3.26 Vpp, 50% / 25%, recompute rate and gain on every capture
        if not self.dc:
            return
        for k, hz in enumerate(self.frequency):
            if hz or not self.r(SYS + 0x3E + 196 * k, "B"):
                continue
            gain = self.r(SYS + 0x50 + 192 * k, "Q") / 1e6
            zero = self.r(SYS + 0x60 + 192 * k, "i") * 64
            code = max(0, min(501 * 64, round(zero + self.dc * 63 * 64 / gain)))
            address = self.r(SYS + 0x7B4 + 4 * k, "I")
            self.m.mem_write(address, struct.pack("<H", code) * self.r(SYS + 0x2B0, "I"))

    def observe(self, cpu, pc, *_):
        if pc in (BASE + 0x4CE3C, BASE + 0x6382C, self.entry, BASE + 0x4CE40):
            # BL and the LDR PC veneer preserve the ARM return address at
            # Thumb entry. POP {...,pc} can leave any temporary in LR.
            assert bool(cpu.reg_read(UC_ARM_REG_CPSR) & 32) == (pc == self.entry)
            regs = tuple(cpu.reg_read(r) for r in range(UC_ARM_REG_R4, UC_ARM_REG_R11 + 1))
            state = (cpu.reg_read(UC_ARM_REG_SP), regs)
            if pc == BASE + 0x4CE3C:
                self.saved = state
            else:
                assert self.saved == state
                if pc == BASE + 0x4CE40:
                    self.scored += 1
                else:
                    assert cpu.reg_read(UC_ARM_REG_LR) == BASE + 0x4CE40
            return
        channel = self.r(SYS + 0x27C, "B")
        block = self.r(cpu.reg_read(UC_ARM_REG_SP) + 4, "I")
        assert block in (SYS + 0xB28, SYS + 0xB44)
        if pc == BASE + 0x4CDAC:
            assert self.r(SYS + 0x27E, "H") == self.r(block + 12, "I")
        self.trace.append((channel, int(block == SYS + 0xB44),
                           self.r(SYS + 0x27E, "H"), self.r(SYS + 0x588, "B")))

    def run_auto(self):
        ranges = self.action()
        flags = tuple(self.r(SYS + 0x3E + 196 * k, "B") for k in (0, 1))
        return flags, ranges, self.r(SYS + 0x27C, "B"), self.r(SYS + 0x27E, "H"), self.r(SYS + 0x588, "B")


def ringing_auto(image):
    class Rail(Source):
        def adc(self, *args):
            super().adc(*args)
            if self.r(SYS + 0x588, "B") != 24:
                return
            # Add overshoot only after the actual timebase switch. AutoSet
            # must keep the centre of both plateaus at 50% and 25% duty.
            n = self.r(SYS + 0x2B0, "I")
            for k in (0, 1):
                ptr = self.r(SYS + 0x7B4 + 4 * k, "I")
                row = struct.unpack(f"<{n}H", self.m.mem_read(ptr, 2 * n))
                lo, hi = min(row), max(row)
                self.w(ptr + 2 * row.index(lo, 10, n - 10), "H", lo - undershoot * 64)
                self.w(ptr + 2 * row.index(hi, 10, n - 10), "H", hi + 28 * 64)

    for undershoot in (24, 31):
        for source in (0, 1):
            t = Rail(image, (1, 1), source, (10000, 10000), 0)
            _, _, active, level, tb = t.run_auto()
            assert (active, level, tb) == (source, (271, 231)[source], 24), (source, level, tb)
            assert t.scored == 1 and t.trace[0][3] != tb
            assert t.r(SYS + 0x27E, "H") == level


def main():
    image = OUT.read_bytes()
    ringing_auto(image)
    old = bytearray(image)
    original = ORIG.read_bytes()
    # Restore the source check and six original words. Keep the same vertical
    # headroom, calibration, measurement engine and other firmware fixes.
    for pc in (0x4CD4C, 0x4CD58, 0x4CD68, 0x4CD6C, 0x4CD70, 0x4CD74, 0x4CD78):
        area = slice(START + pc, START + pc + 4)
        assert image[area] != original[area]
        old[area] = original[area]
    reference = bytes(old)
    both = (1, 1)
    for enabled, source, hz, dc in (
        (both, 1, (1000, 0), 0.125), (both, 0, (0, 1000), -0.125),
        ((1, 0), 1, (1000, 0), 0), ((0, 1), 0, (0, 1000), 0),
        ((1, 0), 0, (1000, 0), 0), ((0, 1), 1, (0, 1000), 0),
        (both, 0, (1000, 2000), 0), (both, 1, (1000, 2000), 0),
        (both, 1, (0, 0), 0),
    ):
        active = [k for k in (0, 1) if enabled[k] and hz[k]]
        selected = active[0] if len(active) == 1 else source
        before, after = (Source(blob, enabled, source, hz, dc) for blob in (reference, image))
        a, b = before.run_auto(), after.run_auto()
        assert b[:4] == a[:4] and b[0] == enabled and b[2] == selected, (a, b)
        assert before.scored == after.scored == int(bool(active))
        assert all(row[:2] == (selected, selected) for row in after.trace)
        if selected != source:
            assert all(row[:2] == (selected, source) for row in before.trace)
            assert before.trace[0][2] != after.trace[0][2] == b[3]
            assert a[4] == 32 and b[4] == 27 and before.records == after.records + 5
        else:
            assert a == b and before.trace == after.trace and before.records == after.records
        print("AUTO", enabled, "Hz", hz, "DC", dc, "source", source + 1, "->", selected + 1,
              "TB", a[4], "->", b[4], "captures", before.records, "->", after.records, flush=True)


if __name__ == "__main__":
    main()
