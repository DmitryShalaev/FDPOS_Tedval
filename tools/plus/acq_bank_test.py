"""Run ACQ menu, FIR, measurements and DPO on complete synthetic Q6 banks.

With --legacy, reproduce the unfiltered tail in the T9d image.
No hardware, external signals or generated archives are required.
"""

import argparse
import math
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP

from plus.armtest import BASE, RET, SP, SYS
from plus.dpo_test import SegmentBus
from plus.measure_test import DISPLAY, INSTANT, read
from plus.paths import OUT


def legacy_image(image):
    return image.startswith(b"FDPOS_0.2.7_Plus_T9d\0", 0x51020 + 0x80AA0)


class Bank(SegmentBus):
    def fake(self, pc, fn):
        # Keep the stock acquisition setup, work pointers, both trigger
        # searches, resampler, high-resolution and smoothing stages.
        if pc not in (0x4A510, 0x3FB90, 0x40030, 0x4003C, 0x3FFE4, 0x40114,
                      0x4006C, 0x3FE14, 0x40F18, 0x40FC4, 0x403AC):
            super().fake(pc, fn)

    def __init__(self, image, trigger, bits):
        super().__init__(image)
        self.fake(0x3FAB8, lambda *_: 0)  # physical FIFO
        self.fake(0x3CDC0, lambda *_: 0)
        self.fake(0x2F86C, lambda *_: 0)
        self.fake(0x3CD44, lambda *_: 0)
        for k in (0, 1):
            self.w(SYS + 0x3E + 196 * k, "4B", 1, 0, 1, 7)  # 1 V/div, DC, 10x
            self.w(SYS + 0x60 + 192 * k, "I", 250)
        self.w(SYS + 0x27A, "B", trigger)
        self.arm(27)  # 500 us/div, ADC 4.75 MS/s on each input
        self.w(0x42E61FF8 + 0x55C + 10 * (bits - 8), "B", 2)
        self.call(0x537C4)
        assert self.r(SYS + 0x660, "B") == bits - 8
        self.width = self.r(SYS + 0x662, "H")
        assert self.width == (0 if bits == 8 else 1 << (bits - 8))
        assert self.r(SYS + 0x530, "Q") == 4750000000
        self.w(SYS + 0x644, "H", 0)  # supply already converted Q6
        self.w(SYS + 0x29C, "I", 0)
        self.call(0x40030)
        self.n = self.r(SYS + 0x2B0, "I")
        self.raw = self.r(SYS + 0x2B4, "I")
        assert (self.n, self.raw) == (23752, 24552)
        self.start = [self.r(SYS + 0x7B4 + 4 * k, "I") for k in (0, 1)]
        for pc, fn in ((0x416A8, self.whole), (0x416C0, self.before_mean),
                       (0x416F4, self.after_mean)):
            self.m.hook_add(UC_HOOK_CODE, fn, begin=BASE + pc, end=BASE + pc)
        self.margins = []

    def adc(self, *_):
        self.w(SYS + 0x279, "B", 1)
        for address in self.start:
            self.m.mem_write(address, self.wave)

    def whole(self, cpu, *_):
        # Both genuine 400-word margins exist before cropping. Do not
        # synthesize pads by repeating or extrapolating displayed points.
        assert self.r(SYS + 0x7BC, "I") == self.raw
        for k, address in enumerate(self.start):
            assert self.r(SYS + 0x7B4 + 4 * k, "I") == address
            assert bytes(cpu.mem_read(address, 2 * self.raw)) == self.wave

    def before_mean(self, cpu, *_):
        self.span = self.r(SYS + 0x7BC, "I")
        self.work = [self.r(SYS + 0x7B4 + 4 * k, "I") for k in (0, 1)]
        for source, target in zip(self.start, self.work):
            off = target - source
            assert 0 <= off <= 2 * (self.raw - self.span)
            assert bytes(cpu.mem_read(target, 2 * self.span)) == self.wave[off:off + 2 * self.span]

    def after_mean(self, *_):
        assert self.r(SYS + 0x7BC, "I") == self.n
        for k, address in enumerate(self.work):
            offset = (self.r(SYS + 0x7B4 + 4 * k, "I") - address) // 2
            end = self.span - offset - self.n - max(self.width - 1, 0)
            self.margins.append((offset, end))

    def before_filter(self, *_):
        # Display-only DPO blending runs after committing the measurements.
        pass

    def run_bank(self, period):
        samples = [round(16000 + 4032 * math.sin(math.tau * (i - self.raw // 2) / period))
                   for i in range(self.raw)]
        return self.run_samples(samples)

    def run_samples(self, samples):
        assert len(samples) == self.raw
        self.wave = struct.pack(f"<{self.raw}H", *samples)
        # A wall-time bound avoids a per-instruction hook on three full
        # 24552-word captures per input, while still catching a hang.
        self.m.reg_write(UC_ARM_REG_R0, 0)
        self.m.reg_write(UC_ARM_REG_SP, SP)
        self.m.reg_write(UC_ARM_REG_LR, RET)
        self.m.emu_start(BASE + 0x413C8, RET, timeout=12000000)
        assert self.m.reg_read(UC_ARM_REG_PC) == RET and self.m.reg_read(UC_ARM_REG_SP) == SP
        return self.report()


def check(image, trigger, bits, period, legacy):
    b = Bank(image, trigger, bits)
    dpo = b.run_bank(period)
    assert len(b.margins) == (2 if trigger else 6)
    if bits > 8:
        if legacy:
            assert all(right == 1 - b.width for _, right in b.margins)
        else:
            assert all(min(left, right) >= 0 for left, right in b.margins)
    if trigger == 0:
        missed = legacy and bits == 16 and period == 475
        # A true hardware latch can precede a zero of the FIR. The
        # resulting constant bank is unalignable even at exactly midscale.
        null = not legacy and bits == 16 and 256 % period == 0
        assert b.r(SYS + 0x279, "B") == 1
        assert dpo[3:7] == (3, 3, 0 if missed or null else 3, 3), dpo
        if null:
            for ptr in (0x42AC7CF4, 0x42B29F44):
                assert b.m.mem_read(ptr, 6*b.n) == struct.pack("<H", 16000) * (3*b.n)
    for k in (0, 1):
        values = read(b, DISPLAY, k)
        assert values == read(b, INSTANT, k)
        rms, vpp, f = values[3], values[5], values[6]
        if legacy and bits == 16 and period <= 256:
            assert vpp > 1900000 and rms > 70000
            if period < 256:
                assert f == 4750000000 // period
        elif bits == 16 and period <= 256:
            assert vpp == rms == 0 and values[6:] == (0,) * 6
        elif legacy and bits == 16 and period == 475:
            assert vpp > 1500000 and f > 10100000
        else:
            assert abs(f - 4750000000 / period) <= 0.51
            assert abs(values[10] - 5000) <= 1
            if bits == 16:
                factor = math.sin(math.pi * b.width / period) / (b.width * math.sin(math.pi / period))
                assert abs(vpp - 2000000 * factor) < 1500
                assert abs(rms - 1000000 * factor / math.sqrt(2)) < 1000
            else:
                assert 1940000 <= vpp <= 2000000 and 696000 <= rms <= 708000


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso", type=Path, nargs="?", default=OUT)
    parser.add_argument("--legacy", action="store_true")
    args = parser.parse_args()
    image = args.iso.read_bytes()
    args.legacy = args.legacy or legacy_image(image)
    for trigger in (0, 1, 2):
        for period in (64, 475):
            check(image, trigger, 16, period, args.legacy)
    for period in (128, 256, 4750):
        check(image, 0, 16, period, args.legacy)
    check(image, 0, 8, 64, args.legacy)
    print("ACQ: menu, full Q6 margins, both channels, 1/10 kHz, nulls and DPO OK")
