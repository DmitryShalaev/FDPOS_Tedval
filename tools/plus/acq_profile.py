"""Measure the firmware's ACQ profiles using deterministic synthetic Q6 inputs.

Run with python -m plus.acq_profile from tools, with the Plus test environment.
No hardware, Bode reconfiguration, NumPy or additional captures are required.
The normal adjacent-point smoother remains on. Only the centre of a record is
used for shape/noise, separately from the readings produced by the scope.
"""
import argparse
import csv
import hashlib
import math
import random
import statistics
import struct
import sys
from itertools import accumulate
from pathlib import Path

from plus.acq_bank_test import Bank, DISPLAY, OUT, SYS, legacy_image, read
from plus.armtest import BASE
from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_R0

FS = 4_750_000
ZERO = 16000
SCALE = 4032  # 1 V/div, 63 px/div, 64 fixed-point units per pixel
HALF = 9500   # exactly 4/40 full cycles at 1/10 kHz
PERIODS = (4750, 475, 64)


def crossing(row, fraction):
    y = ZERO + (2 * fraction - 1) * SCALE
    i = next(i for i, t in enumerate(row) if t >= y)
    assert i and row[i - 1] < y <= row[i]
    return (i - 1) + (y - row[i - 1]) / (row[i] - row[i - 1])


class Profile(Bank):
    def __init__(self, image, bits):
        # Normal requests one bank. No DPO blend in the results below.
        super().__init__(image, 2, bits)
        assert self.r(SYS + 0x70D, "B") == 1
        assert self.r(SYS + 0x538, "Q") == FS * 1000
        self.bw = self.r(SYS + 0x68, "Q")
        assert self.bw == self.r(SYS + 0x128, "Q")
        self.checked = 0
        self.m.hook_add(UC_HOOK_CODE, self.verify_mean, begin=BASE + 0x416D0, end=BASE + 0x416D0)
        self.m.hook_add(UC_HOOK_CODE, self.measured, begin=BASE + 0x32E0C, end=BASE + 0x32E0C)

    def verify_mean(self, cpu, *_):
        # Compare *every* valid result of 0x40f18 with an independent
        # prefix-sum implementation, before 0x40fc4 touches the array.
        for start, addr in zip(self.start, self.work):
            w = max(1, self.width)
            src = struct.unpack_from(f"<{self.span}H", self.wave, addr - start)
            total = list(accumulate(src, initial=0))
            count = self.span - w + 1
            expect = [(total[j + w] - total[j]) // w for j in range(count)]
            assert bytes(cpu.mem_read(addr, 2 * count)) == struct.pack(f"<{count}H", *expect)
            self.checked += count

    def measured(self, cpu, *_):
        k = cpu.reg_read(UC_ARM_REG_R0)
        assert k == len(self.arrays)
        addr = self.r(SYS + 0x7B4 + 4 * k, "I")
        assert self.r(SYS + 0x7BC, "I") == self.n
        self.arrays.append(struct.unpack(f"<{self.n}H", cpu.mem_read(addr, 2 * self.n)))

    def inject(self, samples):
        self.arrays = []
        self.run_samples(samples)
        assert len(self.arrays) == 2 and self.arrays[0] == self.arrays[1]
        # The trigger input uses the trigger voltage, the other input its
        # own midpoint. Width and duty may differ on the same shallow edge.
        # Different crossing times also change the full-cycle DC/RMS
        # interval for the legacy, non-stationary end of a capture.
        first, second = [read(self, DISPLAY, k) for k in (0, 1)]
        assert first[:2] == second[:2] and first[4:6] == second[4:6]
        if not (legacy_image(OUT.read_bytes()) and self.width == 256):
            assert first[2:4] == second[2:4]
        mid = self.n // 2
        return self.arrays[0][mid - HALF:mid + HALF], read(self, DISPLAY, 0)


def specimen(image, bits):
    def acquire(samples):
        device = Profile(image, bits)
        result = device.inject(list(samples))
        assert device.checked > 0
        assert len(device.margins) == 2
        for left, right in device.margins:
            if bits > 8 and legacy_image(image):
                assert right < 0
            elif bits > 8:
                assert min(left, right) >= 0
        return device, result

    # 24552 converted words per input are present *before* trigger alignment.
    x = range(-12276, 12276)
    rng = random.Random(350)
    # A hypothetical 128 Q6/count scale, Gaussian noise of sigma 2 counts,
    # rounded to whole counts. This is not a DPOS350P noise or ENOB rating.
    noise = [ZERO + 128 * round(rng.gauss(0, 2)) for _ in x]
    d, (row, _) = acquire(noise)
    sd = statistics.pstdev(row) * 1000 / SCALE
    fields = dict(bits=bits, window=d.width, bw_hz=d.bw, noise_mV=round(sd, 5))
    _, (row, _) = acquire(ZERO + (SCALE if i >= 0 else -SCALE) for i in x)
    rise = (crossing(row, .9) - crossing(row, .1)) * 1e6 / FS
    fields["rise_us"] = round(rise, 5)
    pwm, (row, val) = acquire(ZERO + (SCALE if i % 475 < 5 else -SCALE) for i in x)
    fields["pulse_ch1_duty_pct"] = val[10] / 100 if val[6] else ""
    val2 = read(pwm, DISPLAY, 1)
    fields["pulse_ch2_duty_pct"] = val2[10] / 100 if val2[6] else ""
    fields["pulse_5_samples_pct"] = round(100 * (max(row) - min(row)) / (2 * SCALE), 4)
    for p in PERIODS:
        _, (row, values) = acquire(round(ZERO + SCALE * math.sin(math.tau * i / p)) for i in x)
        label = f"{FS / p:g}Hz"
        row = row[:len(row) // p * p]
        re = math.fsum((v - ZERO) * math.cos(math.tau * i / p) for i, v in enumerate(row))
        im = math.fsum((v - ZERO) * math.sin(math.tau * i / p) for i, v in enumerate(row))
        gain = 2 * math.hypot(re, im) / (len(row) * SCALE)
        w = max(1, d.width)
        average = abs(math.sin(math.pi * w / p) / (w * math.sin(math.pi / p)))
        # The secondary, bounded smoother attenuates fast signals too.
        # At 1 and 10 kHz it has a much smaller effect than the long boxcar.
        if p >= 475:
            assert abs(gain - average) < 0.001, (bits, p, gain, average)
        if p == 64 and w >= p:
            assert gain == 0
            if not legacy_image(image):
                assert values[3] == values[5] == values[6] == 0
        fields[label + "_body_pct"] = round(100 * gain, 4)
        fields[label + "_vpp_uV"] = values[5]
        fields[label + "_freq_mHz"] = values[6]
    return fields


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path)
    args = parser.parse_args()
    image = OUT.read_bytes()
    print(f"ARM {hashlib.sha256(image).hexdigest()} dual 500 us/div, synthetic Q6", file=sys.stderr)
    results = [specimen(image, b) for b in range(8, 17)]
    for left, right in zip(results, results[1:]):
        assert left["noise_mV"] > right["noise_mV"]
        assert left["rise_us"] <= right["rise_us"]
        right["noise_reduction"] = round(results[0]["noise_mV"] / right["noise_mV"], 4)
    results[0]["noise_reduction"] = 1.0
    f = args.csv.open("w", encoding="ascii", newline="") if args.csv else sys.stdout
    try:
        table = csv.DictWriter(f, fieldnames=results[0])
        table.writeheader()
        table.writerows(results)
    finally:
        if args.csv:
            f.close()


if __name__ == "__main__":
    main()
