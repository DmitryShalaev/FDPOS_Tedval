"""Run with python -B tools/stm32-pulse/test_verify_capture.py. No hardware.
Append --bench build/device/bench-20261228 for the optional recorded matrix.
"""
import csv
import gzip
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import zlib

import verify_capture as v


def pulse(duty=50, lag=0, period=100, n=600):
    return [21000 if (j - lag) % period < duty else 9000 for j in range(n)]


def pair(seq=10, lag=25):
    # The requested frequency is deliberately wrong. Only the chosen profile
    # determines the nominal period, never the sweep configuration.
    return dict(sequence=seq, hz=48, rate=100000, boxcar=1,
                scale1=.000275, scale2=.000275, zero1=9000, zero2=9000,
                ch1=pulse(), ch2=pulse(lag=lag))


def seal(b):
    struct.pack_into("<II", b, 4, len(b), zlib.crc32(b[12:]))
    return b


def archive(earlier=False):
    """Two 600-point, paired segments, optionally with an old saved trace."""
    count = 2 + int(earlier)
    pos = 1056 + count*1072
    b = bytearray(pos + count*2400)
    b[:4], b[16:20], b[160:164] = b"FSE2", b"DME1", b"DSE1"
    struct.pack_into("<II", b, 164, 32, 54)
    struct.pack_into("<QQIIIiiHH8BII", b, 184, 100000000, 600000000, 600, 1000000, 1000000,
                     130, 130, 63, 64, 1, 0, 3, 7, 2, 2, 2, 0, 3, 3)
    if earlier:
        struct.pack_into("<IIIBB", b, 272, 27, 49, 50*65536, 1, 3)
    for i in range(count):
        p = 1056 + i * 1072
        ident = (32, 54, i) if i < 2 else (27, 49, 1)
        struct.pack_into("<4sIIHH", b, p, b"DTR1", *ident, 256)
        struct.pack_into("<8H2I", b, p+16, i, 3, 9000, 9000, 21000, 21000, 10, 0,
                         50*65536, 50*65536)
        if i < 2:
            b[288+i*32:320+i*32] = b[p+16:p+48]
        for k, wave in enumerate((pulse(), pulse(lag=25 if i < 2 else 0))):
            struct.pack_into("<256H", b, p+48+512*k, *wave[:256])
            struct.pack_into("<600H", b, pos, *wave)
            pos += 1200
    return seal(b)


def dhc(lost=0):
    return struct.pack("<4s19I", b"DHC3", lost, *([0]*12), 94973751, 2605, 0, 0, 0, 0)


class Tests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)

    def verify(self, profile="1k-lag"):
        return v.verify(profile, [self.root])

    def gz(self, *rows):
        f = self.root / "sweep-pairs.gz"
        f.write_bytes(b"".join(gzip.compress((json.dumps(x)+"\n").encode()) for x in rows))
        return f

    def csv(self, seq=10, phase=-90, lag=.00025, edge="rising", duty=(50, 50), hz=1000):
        d = dict(sequence=seq, sample_rate_hz=100*hz, boxcar=1, matched=5, delay_s=lag, phase_deg=phase)
        for k, pct in enumerate(duty, 1):
            values = dict(valid="true", reason="", hz=hz, duty=pct, cycles=5,
                          high_s=pct/(100*hz), low_s=(100-pct)/(100*hz), timing_edge=edge)
            d.update({f"CH{k}_{key}": val for key, val in values.items()})
        with (self.root / "pulse.csv").open("w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=d, delimiter=";")
            w.writeheader()
            w.writerow(d)

    def test_exact_timer_and_signed_phase(self):
        self.assertAlmostEqual(v.reference("953")["hz"][0], 8_000_000/8394)
        self.assertEqual(v.reference("100k-lead")["rising"]["phase_deg"], 90)
        self.assertAlmostEqual(v.reference("10k-narrow")["falling"]["phase_deg"], 7.2)
        self.gz(pair())
        self.csv()
        r = self.verify()
        self.assertEqual(r["status"], "PASS")
        self.assertEqual(r["summary"]["gz"]["phase_checks"], 2)
        # CH1 is already high at the left boundary, CH2 rises 25 samples later.
        self.assertEqual(r["summary"]["gz"]["edges"]["rise10"]["sparse"], 5 + 6)
        self.assertEqual(self.verify("1k")["status"], "FAIL")

    def test_wrapped_falling_polarity(self):
        a = pair()
        a.update(ch1=pulse(25), ch2=pulse(75))
        self.gz(a)
        for sign in (-1, 1):
            self.csv(phase=180*sign, lag=-.0005*sign, edge="falling", duty=(25, 75))
            self.assertEqual(self.verify("1k-asym")["status"], "PASS")
        self.csv(phase=0, lag=0, edge="falling", duty=(25, 75))
        self.assertEqual(self.verify("1k-asym")["status"], "FAIL")

    def test_pls5_opposed_clocks_and_wrap_boundary(self):
        a = pair(lag=50)
        a.update(rate=100000000)
        self.gz(a)
        for profile, sign in (("1m-inv1", 1), ("1m-inv2", -1)):
            ref = v.reference(profile)
            self.assertEqual(ref["rising"], ref["falling"])
            self.assertEqual(ref["rising"]["phase_deg"], 180*sign)
            self.assertEqual(ref["rising"]["delay_s"], -5e-7*sign)
            for edge in ("rising", "falling"):
                for phase in (-180, -179.9, 179.9, 180):
                    self.csv(phase=phase, lag=-phase/360e6, edge=edge, hz=1000000)
                    result = self.verify(profile)
                    self.assertEqual(result["code"], 0, result["errors"])
                    self.assertLessEqual(result["csv_vs_raw"][0]["phase_deg"], .100001)
                for phase, lag in ((0, 0), (180, 0), (180, 1.5e-6), (540, -.5e-6)):
                    self.csv(phase=phase, lag=lag, edge=edge, hz=1000000)
                    self.assertEqual(self.verify(profile)["code"], 1)
        (self.root / "pulse.csv").unlink()
        self.assertEqual(self.verify("1m-toggle")["code"], 1)
        for delay in (49, 50, 51):
            a.update(ch2=pulse(lag=delay))
            self.gz(a)
            self.assertEqual(self.verify("1m-inv2")["code"], 0)
        for delay in (0, 47, 53):
            a.update(ch2=pulse(lag=delay))
            self.gz(a)
            self.assertEqual(self.verify("1m-inv2")["code"], 1)

    def test_pls5_crossed_widths_and_time_bias(self):
        a = pair(lag=0)
        # A common clock mismatch changes neither duty nor high-time bias
        # relative to the measured period. A shortened pulse does.
        a.update(rate=800080000, ch1=pulse(300, 0, 800, 6400), ch2=pulse(500, 0, 800, 6400))
        self.gz(a)
        for profile, lag in (("1m-3-5", 250e-9), ("1m-5-3", -250e-9)):
            result = self.verify(profile)
            self.assertEqual(result["code"], 0, result["errors"])
            row = result["rows"][0]
            self.assertAlmostEqual(row["rising"]["phase_deg"], 0)
            self.assertAlmostEqual(row["falling"]["phase_deg"], -360e6*lag)
            self.assertAlmostEqual(row["falling"]["delay_s"]*1e9, lag*1e9/1.0001)
            for x in row["channels"]:
                self.assertAlmostEqual(x["high_bias_ns"], 0)
            a["ch1"], a["ch2"] = a["ch2"], a["ch1"]
            self.gz(a)
            self.assertEqual(self.verify(profile)["code"], 1)
        a.update(ch1=pulse(298, 0, 800, 6400), ch2=pulse(498, 0, 800, 6400))
        self.gz(a)
        result = self.verify("1m-3-5")
        self.assertEqual(result["code"], 1)
        row = result["rows"][0]
        self.assertAlmostEqual(row["falling"]["phase_error_deg"], 0)
        for x in row["channels"]:
            self.assertAlmostEqual(x["high_bias_ns"], -2.5/1.0001)

    def test_pls5_ten_hz_and_half_megahertz(self):
        a = pair(lag=0)
        for profile, hz in (("10", 10), ("500k", 500000), ("1m-toggle", 1000000)):
            a.update(rate=100*hz)
            self.gz(a)
            self.assertEqual(self.verify(profile)["code"], 0)
            a.update(rate=50*hz)
            self.gz(a)
            self.assertEqual(self.verify(profile)["code"], 1)
        for profile, i in (("10-1m", 0), ("1m-10", 1)):
            for rate, valid in ((1000, i), (100000000, 1-i)):
                a.update(rate=rate)
                self.gz(a)
                result = self.verify(profile)
                self.assertEqual(result["code"], 2)
                self.assertNotIn("rising", result["reference"])
                self.assertEqual(result["rows"][0]["channels"][valid]["hz"], rate/100)
                self.assertIsNone(result["rows"][0]["channels"][1-valid])

    def test_compare_identical_clocks(self):
        self.gz(pair())
        # A 4-degree mismatch is inside the 1.5-sample absolute limit but
        # outside one sample when testing two views of the very same data.
        self.csv(phase=-86, lag=86/360000)
        r = self.verify()
        self.assertAlmostEqual(r["csv_vs_raw"][0]["phase_deg"], 4)
        self.assertTrue(any("phase differs from raw" in e for e in r["errors"]))

    def test_short_sample_clipping_and_missing_edge(self):
        for bad in [0, 503*64]:
            a = pair()
            a["ch1"][231] = bad
            self.gz(a)
            self.assertIn("clipping", self.verify()["errors"][0])
        a = pair()
        a["ch1"][200:250] = [9000]*50
        self.gz(a)
        self.assertEqual(self.verify()["code"], 1)

    def test_timing_boundary_and_slew(self):
        # 50% crossing visible while the lower 10% crossing is outside.
        edges = v.edge_counts([40, 60, 100], [.5], True, 0, 100, 10)
        self.assertEqual(edges["boundary"], 1)
        edges = v.edge_counts(list(range(101)), [50], True, 0, 100, 20)
        self.assertEqual(edges["resolved"], 1)
        a = pair()
        a["rate"] = 1500
        self.gz(a)
        self.assertEqual(self.verify()["code"], 2)

    def test_multiple_gzip_members_and_manifest(self):
        f = self.gz(pair(10), pair(34))
        self.assertEqual(self.verify()["code"], 0)  # unrelated scope frames can intervene
        self.csv(10)
        self.assertTrue(any("sequences" in s for s in self.verify()["errors"]))
        self.gz(pair(10), pair(10))
        self.assertTrue(any("duplicate" in s for s in self.verify()["errors"]))
        self.gz(pair())
        f.write_bytes(f.read_bytes()[:-3])
        self.assertEqual(self.verify()["code"], 1)
        self.gz(pair())
        (self.root / "result.json").write_text(json.dumps(dict(mode="pulse", points=[pair()],
            config={"partial": False}, valid=1, captures=1, savedPairs=2)))
        self.assertIn("manifest", self.verify()["errors"][0])

    def test_fse_archive_duplicates_and_history(self):
        b = archive(earlier=True)
        for name in ("real.fse", "capture.fse"):
            (self.root / name).write_bytes(b)
        r = self.verify()
        self.assertEqual(r["code"], 0, r["errors"])
        self.assertEqual(len(r["rows"]), 2)
        self.assertEqual(r["frames"][0]["excluded_earlier"], 1)
        self.assertIn("duplicate", r["notes"][0])

    def test_fse_crc_metadata_and_preview(self):
        f = self.root / "capture.fse"
        for offset in (-1, 288, 1056+48):
            b = archive()
            b[offset] ^= 1
            f.write_bytes(seal(b) if offset != -1 else b)
            self.assertEqual(self.verify()["code"], 1)
        b = archive()
        b[:4] = b"FSE1"
        f.write_bytes(b)
        self.assertEqual(self.verify()["code"], 2)

    def test_bad_device_width_with_valid_crc(self):
        b = archive()
        # Both descriptors and the CRC agree, only the actual samples
        # reveal that the shortest positive pulse did not last 25 ticks.
        for offset in (288+16, 1056+16+16):
            struct.pack_into("<I", b, offset, 25*65536)
        (self.root / "bad.fse").write_bytes(seal(b))
        r = self.verify()
        self.assertIn("DSE1 widths", r["errors"][0])
        self.assertEqual(r["summary"]["FSE2"]["failed"], 1)

    def test_mixed_period_range(self):
        a = pair(lag=0)
        a["ch2"] = [9000] * 600
        self.gz(a)
        r = self.verify("1k-50")
        self.assertEqual(r["code"], 2)
        self.assertIn("two nominal periods", r["incomplete"][0])
        a.update(ch1=pulse(n=12000), ch2=pulse(duty=1000, period=2000, n=12000))
        self.gz(a)
        r = self.verify("1k-50")
        self.assertEqual(r["code"], 0)
        self.assertEqual(r["summary"]["gz"]["phase_checks"], 0)

    def test_health_and_trigger_counts(self):
        self.gz(pair())
        free = struct.pack("<4s7I", b"DPA9", 43, 4800, 4, 4, 0, 4, 2500)
        f = self.root / "health.bin"
        f.write_bytes(dhc() + free + free + dhc())
        r = self.verify()
        self.assertEqual(r["code"], 0, r["errors"])
        self.assertEqual(len(r["triggers"]), 1)
        self.assertEqual(r["triggers"][0]["misses"], 4)
        self.assertEqual(r["health"][-1]["delta"]["lost"], 0)
        f.write_bytes(dhc(0xffffffff) + dhc(2))
        r = self.verify()
        self.assertEqual(r["code"], 1)
        self.assertEqual(r["health"][-1]["delta"]["lost"], 3)
        f.write_bytes(dhc(200) + dhc())
        self.assertEqual(self.verify()["code"], 2)
        f.write_bytes(struct.pack("<4s7I", b"DPA9", 12, 42, 4, 2, 3, 2, 2500))
        self.assertIn("DPA9", self.verify()["errors"][0])

    def test_trigger_log(self):
        self.gz(pair())
        f = self.root / "trigger.csv"
        f.write_text("host_utc,sequence,time_ms,requested,captured,triggered,displayed,window_us,host_elapsed_ms\n"
                     "2026-12-28T00:00:00Z,1,44,4,3,2,2,1000,0\n")
        r = self.verify()
        self.assertEqual(r["code"], 1)
        self.assertEqual(r["triggers"][0]["missing"], 1)
        self.assertEqual(r["triggers"][0]["misses"], 1)

    def test_dpw9_independent_negative_control(self):
        bad = [22] + [0]*17
        good = [22] + [0]*11 + [1000000, 10**9, 500000000, 500000000, 5000, 5000]
        d = dict(rows=[bad, good], ps=500000000, flags=47)
        f = self.root / "state.json"
        f.write_text(json.dumps(dict(samples=[d, d])))
        r = self.verify("1k")
        self.assertEqual(r["summary"]["DPW9"]["failed_channels"], [1, 0])
        self.assertEqual(r["code"], 1)
        d["rows"] = [good, good]
        f.write_text(json.dumps(dict(samples=[d])))
        self.assertEqual(self.verify("1k")["code"], 2)  # phase information absent

    def test_single_dc_and_sweep(self):
        a = pair()
        a.update(rate=1000000, ch1=pulse(100, 20, 600), ch2=pulse(20, 100, 600))
        self.gz(a)
        self.assertEqual(self.verify("single")["code"], 0)
        a.update(ch1=[21000]*600, ch2=[9000]*600)
        self.gz(a)
        self.assertEqual(self.verify("dc1")["code"], 0)
        self.assertEqual(self.verify("dc2")["code"], 1)
        a.update(rate=100000, ch1=pulse(35), ch2=pulse(65))
        self.gz(a)
        self.assertEqual(self.verify("1k-sweep")["code"], 0)
        a.update(ch2=pulse(70))
        self.gz(a)
        self.assertEqual(self.verify("1k-sweep")["code"], 1)


class RecordedTests(unittest.TestCase):
    root = None

    def setUp(self):
        if self.root is None:
            self.skipTest("optional --bench directory")

    def test_pairs(self):
        names = {"14-test-1k": "1k", "15-lag": "1k-lag", "16-asym": "1k-asym", "17-953": "953",
                 "19-10k": "10k", "20-10k-lag": "10k-lag", "21-100k": "100k",
                 "22-100k-lead": "100k-lead", "23-1m": "1m", "24-1m-asym": "1m-asym"}
        for folder, profile in names.items():
            with self.subTest(folder=folder):
                r = v.verify(profile, [self.root / folder])
                self.assertEqual(r["code"], 0, r["errors"] or r["incomplete"])
                self.assertEqual(len(r["csv_vs_raw"]), 8)
                self.assertEqual(r["summary"]["gz"]["phase_checks"], 16)

    def test_segments(self):
        names = {"34-10k-1v": "10k", "35-10k-lag": "10k-lag",
                 "36-10k-narrow": "10k-narrow", "45-100k-lead": "100k-lead"}
        for folder, profile in names.items():
            with self.subTest(folder=folder):
                paths = [self.root / folder]
                if folder.startswith("45"):
                    paths.append(self.root / "45-cli")
                r = v.verify(profile, paths)
                self.assertEqual(r["code"], 0, r["errors"] or r["incomplete"])
                self.assertEqual(len(r["rows"]), 4)
                self.assertEqual(r["health"][1]["delta"]["lost"], 0)
                self.assertEqual(sum(t["misses"] for t in r["triggers"]), 0)
        self.assertEqual(v.verify("100k-lead", [self.root / "45-cli-preview"])["code"], 2)

    def test_dpw9_and_trigger_failures(self):
        for folder, groups, failed, misses in (("19-on-rail", 61, 61, 264),
                                               ("19-middle", 45, 45, 292), ("19-exact", 28, 0, 0)):
            with self.subTest(folder=folder):
                r = v.verify("10k", [self.root / (folder + ".json")])
                self.assertEqual(r["code"], 1 if failed else 2)
                self.assertEqual(r["summary"]["DPW9"]["channels"], [groups]*2)
                self.assertEqual(r["summary"]["DPW9"]["failed_channels"], [failed, 0])
                self.assertEqual(sum(t["misses"] for t in r["triggers"]), misses)

    def test_t10a_pre_pls5_high_time_offset(self):
        path = self.root.parent / "bench-t10a-20261228/44-full/capture.fse"
        if not path.is_file():
            self.skipTest("optional pre-PLS5 capture 44-full")
        r = v.verify("1m", [path])
        self.assertEqual(r["code"], 1)
        self.assertEqual(len(r["rows"]), 8)
        frame = r["frames"][0]
        self.assertEqual((frame["frame"], frame["rate"], frame["excluded_earlier"]),
                         (21977, 950000000, 1))
        for row in r["rows"]:
            self.assertEqual(row["errors"], ["CH1 duty"])
            self.assertIsNone(row["channels"][1])
            self.assertNotIn("rising", row)
            x = row["channels"][0]
            self.assertTrue(-2.68 < x["high_bias_ns"] < -2.52)
            self.assertEqual((x["rise_count"], x["fall_count"], row["DSE1"]["pulses"]), (5, 5, 9))
            for edge in ("rise10", "fall10"):
                self.assertEqual(x["edges"][edge]["sparse"], 5)


if __name__ == "__main__":
    if "--bench" in sys.argv:
        index = sys.argv.index("--bench")
        if index+1 == len(sys.argv):
            raise SystemExit("--bench requires the recorded directory")
        RecordedTests.root = Path(sys.argv[index+1])
        del sys.argv[index:index+2]
    unittest.main()
