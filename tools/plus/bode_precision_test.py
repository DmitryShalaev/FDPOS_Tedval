"""Replay paired Q6 samples through the ARM voltage meter and native Bode.

Run with no arguments for the deterministic fixtures. Optionally add one or
more paths to *-pairs.gz alongside the corresponding *.json PC results.
For scope-bench's sweep-pairs.gz, result.json is used only if sweep.json
is absent. Only uncalibrated points below 1 MHz are compared in that format.
Recorded pairs are already decimated and cannot be re-ranged.
No USB connection, generator operation or firmware writes are involved.
"""

import gzip
import json
import math
import random
import struct
import sys
from pathlib import Path
from statistics import fmean

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_D0, UC_ARM_REG_D1

from plus.armtest import B, BASE, DATA, SYS
from plus.pack import BODE_SHA, PLUS_SHA, SLOTS, START, elfparts, sha
from plus.paths import BUILD, OUT
from plus.upstream_test import Bench

CAL = 0x42E554B0
MISSING = (-32768, -32768)
# Also allow direct comparison with the last Vpp-only T9a implementation.
LEGACY = BODE_SHA == "8de28467384c14c6dfaabe633c5bcea8884cbb4bbc15fe7a96c414c058c38640"


class Replay(Bench):
    def __init__(self):
        image = OUT.read_bytes()
        assert sha(image) == PLUS_SHA
        parts, self.syms = elfparts((BUILD / "bode.elf").read_bytes())
        for name, blob in parts.items():
            pos = START + SLOTS[name][0]
            assert image[pos : pos + len(blob)] == blob, name
        super().__init__(image)
        # A separate CPU can run the real patched meter inside the acquisition hook.
        self.meter = Bench(image)
        for obj in (self, self.meter):
            for addr in (0x3E738, 0x3A680, 0x4A550, 0x37B48):
                obj.run(addr)
            obj.w(SYS + 0x86E, "HH", 1, 1)
            obj.w(SYS + 0x27E, "H", 250)
            obj.w(SYS + 0x590, "Q", 10**9)
        for pc in (0x4D18C, 0x42CF0, 0x49B08, 0x3E708):
            self.fake(pc, lambda *_: None)
        self.fake(0x419CC, self.acquire)
        self.w(B + 0x47, "B", 1)
        self.w(B + 0xAD08, "d", 1.0)
        self.w(CAL + 0x4C0, "246d", *([1.0] * 246))
        self.w(CAL + 0xE20, "246d", *([0.0] * 246))
        self.probes(1, 1)
        pc = BASE + self.syms["degrees"]
        self.m.hook_add(UC_HOOK_CODE, self.angle, begin=pc, end=pc)

    def probes(self, a, b):
        self.w(SYS + 0x40, "BB", a, 6)
        self.w(SYS + 0x104, "BB", b, 6)

    def angle(self, cpu, pc, size, user):
        # Obtain the phase of the averaged vector before UI rounding or calibration.
        def value(reg):
            return struct.unpack("<d", struct.pack("<Q", cpu.reg_read(reg)))[0]

        self.phi = math.degrees(math.atan2(value(UC_ARM_REG_D1), value(UC_ARM_REG_D0)))

    def acquire(self, *_):
        meter = self.meter
        for off in (0x40, 0x104):
            meter.w(SYS + off, "H", self.r(SYS + off, "H"))
        meter.run(0x4A608)
        gains = [meter.r(SYS + off, "Q") for off in (0x50, 0x110)]
        row = self.source(len(self.amps), gains)
        n = len(row["ch1"])
        assert n == len(row["ch2"]) and 120 <= n <= 201000
        step = row.get("step", 1)
        packed = tuple(struct.pack(f"<{n}H", *row[key]) for key in ("ch1", "ch2"))
        # These arrays replace the post-interpolation Q6 pair.
        self.w(SYS + 0x530, "QQ", round(1000 * row["rate"]),
               round(1000 * row.get("adc", row["rate"])))
        self.feed(packed, step)
        meter.feed(packed, step)
        meter.w(SYS + 0x7B4, "III", DATA, DATA + 0x62250, n)
        peaks = []
        for k in (0, 1):
            gain = round(row[f"scale{k + 1}"] * 64 * 63 * 1e6)
            zero = row[f"zero{k + 1}"] // 64
            for obj in (self, meter):
                obj.w(SYS + 0x50 + 192 * k, "Q", gain)
                obj.w(SYS + 0x60 + 192 * k, "i", zero)
            meter.run(0x32E0C, k)
            peak = SYS + 0x910 + 96 * k
            limits = SYS + 0xB28 + 28 * k
            amp = meter.r(peak, "q")
            self.w(peak, "q", amp)
            self.m.mem_write(limits, bytes(meter.m.mem_read(limits, 12)))
            if self.lock:
                # Replay the captured range even for a weak signal.
                self.w(limits + 8, "I", 250)
            data = row[f"ch{k + 1}"][10:-10]
            ideal = (max(data) - min(data)) * gain / (64 * 63)
            assert abs(amp - ideal) <= 1.0001, (k, amp, ideal)
            peaks.append(amp)
        self.amps.append(peaks)

    def point(self, hz, source, lock=True):
        self.source = source
        self.lock = lock
        self.amps = []
        self.phi = None
        self.run(self.syms["take"] | 1, hz)
        self.run(self.syms["measure"] | 1, 0)
        return self.r(B + 0x3EE8, "d"), self.r(B + 0x7D68, "h")

    def vpp_db(self, coefficient=1):
        assert self.lock and len(self.amps) == 3
        return db(fmean(b / a for a, b in self.amps) / coefficient)


def db(r):
    return 20 * math.log10(r)

def frame(hz, gains=(200000, 200000), vpp=(1.0, 0.5), dc=(0.10, -0.03), phi=-35,
          period=37.91, step=1, harmonic=0, noise=0, off=0, seed=13, detune=1):
    """Generate interleaved unsigned Q6 samples from physical voltages."""
    rng = random.Random(seed)
    row = dict(rate=hz * period * step, step=step)
    for k in (1, 2):
        scale = row[f"scale{k}"] = gains[k - 1] / (64 * 63 * 1e6)
        zero = row[f"zero{k}"] = 250 * 64
        data = row[f"ch{k}"] = []
        for i in range(1024 * step):
            t = math.tau * i / (step * period)
            t = off + (t if k == 1 else t * detune + math.radians(phi))
            ac = math.sin(t) + (harmonic * math.sin(3 * t) if k == 2 else 0)
            if noise:
                ac += noise * rng.gauss(0, 1)
            raw = zero + (dc[k - 1] + vpp[k - 1] * ac / 2) / scale
            data.append(max(0, min(32192, round(raw))))
    return row


def test_gain(rig):
    for hz, probes, step, period in (
        (10, (1, 1), 25, 95.35),
        (999, (0, 1), 5, 58.86),
        (55000, (1, 0), 1, 93.07),
        (999999, (2, 1), 1, 37.91),
    ):
        rig.probes(*probes)
        gain, phase = rig.point(
            hz, lambda i, gs: frame(hz, gs, period=period, step=step, off=i * 0.21), lock=False
        )
        assert len(rig.amps) > 3  # Actual range changes, not a pre-scaled fixture.
        assert abs(gain - db(0.5)) < 0.003 and phase == -35, (hz, gain, phase)
        assert abs(rig.phi + 35) < 0.03
    rig.probes(1, 1)
    for dc in ((0, 0), (0.45, -0.5)):
        for vpp, phase in (((0.6, 0.3), -50), ((0.3, 0.6), 50)):
            row = frame(13750, (500000, 250000), vpp, dc, phase, period=29.47)
            gain, angle = rig.point(13750, lambda *_: row)
            target = rig.vpp_db() if LEGACY else db(vpp[1] / vpp[0])
            assert abs(gain - target) < (1e-10 if LEGACY else 0.0005) and angle == phase, (gain, angle)
    hz = 999999
    for noise in (0, 0.02):
        rows = [frame(hz, harmonic=0.02, noise=noise, seed=13 + i) for i in range(3)]
        gain, phase = rig.point(hz, lambda i, _: rows[i])
        if LEGACY:
            assert abs(gain - rig.vpp_db()) < 1e-10
        else:
            assert abs(gain - db(0.5)) < (0.025 if noise else 0.001), gain
        if not noise:
            assert abs(rig.vpp_db() - db(0.5)) > 0.15
        assert phase == -35, phase


def test_rejection(rig):
    hz = 13000
    good = frame(hz)
    clipped = frame(hz, step=5)
    clipped["ch2"][401] = 32192  # A bank outside the DFT stride.
    wrong_clock = dict(good, rate=1.05 * good["rate"])
    for bad in (
        frame(hz, vpp=(1, 0)),
        frame(hz, vpp=(1, 0.002)),
        frame(hz, vpp=(0.002, 0.5)),
        frame(hz, harmonic=0.35),
        frame(hz, detune=1.5),
        frame(hz, noise=0.3),
        wrong_clock,
        clipped,
    ):
        for rows in ((good, bad, good), (bad, good, bad)):
            result = rig.point(hz, lambda i, _: rows[i])
            if rows[0] is good:
                assert abs(result[0] - db(0.5)) < 0.001 and result[1] == -35, result
            else:
                assert result == MISSING, result
    assert rig.point(hz, lambda i, _: frame(hz, phi=120 * i)) == MISSING


def test_calibration(rig):
    gains = [0.82 + i / 1000 for i in range(246)]
    delays = [i % 13 - 6 for i in range(246)]
    rig.w(CAL + 0x4C0, "246d", *gains)
    rig.w(CAL + 0xE20, "246d", *delays)
    before = rig.m.mem_read(CAL, 0xE20 + 246 * 8)
    # Include the half-bin tie. Distortion makes use of uncalibrated DFT
    # amplitude here detectable even when both voltage scales are the same.
    for hz in [1099999, 1100000] + [1000000 + 200000 * i for i in range(246)]:
        k = (hz - 1000000 + 100000) // 200000
        row = frame(hz, phi=-35, period=10.125 + k % 7, harmonic=0.03)
        gain, phase = rig.point(hz, lambda *_: row)
        assert abs(gain - rig.vpp_db(gains[k])) < 1e-10, (hz, gain)
        assert phase == -35 + delays[k], (hz, phase, rig.phi)
    # First frequency on each faster stock timebase. Integer divisions
    # in the period calculation make these slightly lower than the bin.
    for cut, index in ((1599998, 3), (3999985, 15), (7999937, 35),
                       (15999745, 75), (39998401, 195)):
        for hz, k in ((900000 + 200000 * index, index - 1),
                      (cut - 1, index - 1), (cut, index)):
            row = frame(hz, phi=-35, period=63.5, harmonic=0.03)
            gain, phase = rig.point(hz, lambda *_: row)
            assert abs(gain - rig.vpp_db(gains[k])) < 1e-10, (hz, gain)
            assert phase == -35 + delays[k], (hz, phase, k)
    assert before == rig.m.mem_read(CAL, len(before))


def paired_results(path):
    """Keep archived names authoritative, including their original frequency checks."""
    assert path.name.endswith("-pairs.gz")
    report = path.with_name(path.name.removesuffix("-pairs.gz") + ".json")
    bench = path.name == "sweep-pairs.gz" and not report.exists()
    if bench:
        report = path.with_name("result.json")
    data = json.loads(report.read_text(encoding="utf-8"))
    pc = {p["hz"]: p for p in data["points"]}
    config = data.get("config", {})
    if bench and config.get("source", "usb") not in ("usb", "demo"):
        raise ValueError(f"{path}: result.json must describe a USB sweep or demo")
    groups, counts = {}, {}
    with gzip.open(path, "rt", encoding="utf-8") as file:
        for line in file:
            row = json.loads(line)
            hz = row["hz"]
            if bench:
                counts[hz] = counts.get(hz, 0) + 1
                # The calibrated table belongs to the physical instrument
                # and is not included in the exported Q6 pairs.
                if hz >= 1000000:
                    continue
                if config.get("source") == "demo":
                    # The simulator encodes DC with a fractional zero.
                    # Native zero is an integer pixel. Vpp is unaffected.
                    for field in ("zero1", "zero2"):
                        row[field] = 64 * round(row[field] / 64)
            groups.setdefault(hz, []).append(row)
    if bench:
        if config.get("partial") or len(pc) != len(data["points"]) or counts.keys() != pc.keys():
            raise ValueError(f"{path}: incomplete or mismatched sweep and result.json")
        n = sum(counts.values())
        if any(data.get(field, n) != n for field in ("captures", "savedPairs")):
            raise ValueError(f"{path}: number of captures differs from result.json")
        for hz, count in counts.items():
            if pc[hz].get("count", count) != count:
                raise ValueError(f"{path}: capture count differs at {hz} Hz")
        if not groups:
            raise ValueError(f"{path}: no frequency below 1 MHz to replay")
        for hz, rows in groups.items():
            if pc[hz].get("code", 0):
                raise ValueError(f"{path}: rejected PC result at {hz} Hz")
            if len(rows) < 3:
                raise ValueError(f"{path}: need at least three captures at {hz} Hz, use --avg 4")
            for key in ("gain", "phase"):
                value = pc[hz].get(key)
                if type(value) not in (int, float) or not math.isfinite(value):
                    raise ValueError(f"{path}: invalid PC {key} at {hz} Hz")
        print(f"{path}: {config.get('source', 'scope-bench')}, "
              f"skipped {len(pc) - len(groups)} points at or above 1 MHz")
    return pc, groups


def compare_pc(rig, path):
    """Report differences on overlapping triples vs the full PC point."""
    pc, groups = paired_results(path)
    gain_err, raw_err, phase_err, vpp_err = [], [], [], []
    for hz, rows in groups.items():
        assert hz in pc and hz < 1000000 and len(rows) >= 3, hz
        for start in range(len(rows) - 2):
            gain, phase = rig.point(hz, lambda i, _: rows[start + i])
            assert gain != -32768 and phase != -32768 and rig.phi is not None, hz
            gain_err.append(gain - pc[hz]["gain"])
            vpp_err.append(rig.vpp_db() - pc[hz]["gain"])
            raw_err.append(math.remainder(rig.phi - pc[hz]["phase"], 360))
            phase_err.append(math.remainder(phase - pc[hz]["phase"], 360))
    assert gain_err
    print(f"{path.name}: {len(groups)} points, {len(gain_err)} triples vs PC")
    for label, errors in (
        ("gain/dB", gain_err), ("Vpp/dB", vpp_err),
        ("raw/deg", raw_err), ("rounded/deg", phase_err),
    ):
        print(f"  {label}: mean {fmean(errors):+.5f}, max abs {max(map(abs, errors)):.5f}")


def main():
    rig = Replay()
    test_gain(rig)
    if not LEGACY:
        test_rejection(rig)
    for name in sys.argv[1:]:
        compare_pc(rig, Path(name))
    test_calibration(rig)
    mode = "legacy Vpp" if LEGACY else "DFT below 1 MHz"
    print(f"BODE PRECISION PASS ({mode}, 246 calibration bins)")


if __name__ == "__main__":
    main()
