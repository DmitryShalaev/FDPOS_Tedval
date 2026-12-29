"""Replay the native dual-channel measurement and WinUSB SETUP on an emulated A7."""
import csv
import ctypes
import io
import runpy
import struct
from contextlib import redirect_stderr
from types import SimpleNamespace

from plus.armtest import BASE, DATA, SYS, TOUCH
from plus.extend import loadpart, EXT
from plus.measure_test import DISPLAY, read
from plus.pack import PLUS_SHA, sha
from plus.paths import OUT, ROOT
from plus.pc_capture_test import FRAME, CLOCK
from plus.pc_usb_test import Bus

IMAGE = OUT.read_bytes()
assert sha(IMAGE) == PLUS_SHA
PANEL = loadpart("panel", EXT)[1]
EP = (0x60, 1, 248)
HEADER = struct.Struct("<4sIIIQ")
ROW = struct.Struct("<IIIHBB12q")
ZERO = (0,) * 12
BLANK = b"DPW9" + bytes(244)


class Bench(Bus):
    def __init__(self):
        super().__init__(IMAGE, native_setup=True)
        self.m.mem_map(0x01C19000, 0x1000)
        assert self.request(9, 1, 0, kind=0) == b""
        self.w(self.gen_enabled, "I", 0)
        for ch in range(2):
            self.w(SYS + (0x3E, 0x102)[ch], "3B", 1, 0, 1)
            self.w(SYS + 0x50 + 0xC0 * ch, "q", 500_000)
            self.w(SYS + 0x60 + 0xC0 * ch, "i", 250)
        self.w(SYS + 0x3C, "B", 0)
        self.w(SYS + 0x1C, "H", 40)
        self.w(SYS + 0x20, "H", 50)
        self.w(SYS + 0x1C0, "I", 64)
        self.w(SYS + 0x558, "I", 1)
        self.w(SYS + 0x590, "q", 10**9)
        self.w(SYS + 0x7B4, "III", DATA, DATA + 0x80000, 420)
        self.w(SYS + 0x27E, "h", 250)
        self.w(SYS + 0x86E, "HH", 1, 1)
        self.w(CLOCK, "I", 23)

    def sample(self, duty=(25, 75), levels=(90, 50)):
        for k, cycle in enumerate((40, 20)):
            high = cycle * duty[k] // 100
            pulse = [250 + levels[k]] * high + [250 - levels[k]] * (cycle - high)
            words = [64 * pulse[i % cycle] for i in range(420)]
            self.m.mem_write(DATA + 0x80000 * k, struct.pack("<420H", *words))
        self.call(PANEL["measureSegment"] - BASE)

    def post(self, advance=True, active=True):
        if advance:
            self.w(FRAME, "I", (self.r(FRAME, "I") + 1) & 0xFFFFFFFF)
            self.clock(1)
        self.call(PANEL["publishMeter"] - BASE, int(active))

    def report(self):
        data = self.request(*EP)
        header = HEADER.unpack_from(data)
        assert header[0] == b"DPW9"
        return header, [ROW.unpack_from(data, 24 + i * ROW.size) for i in range(2)]


def packets():
    m = Bench()
    assert m.request(*EP) == BLANK
    for bad in ((0x60, 1, 32), (0x60, 0, 248), (0x60, 1, 247), (0x60, 1, 249),
                (0x60, 0x101, 248), (0x60, 2, 248)):
        assert m.request(*bad) is None
    m.sample()
    m.post()
    before = m.settings()
    header, rows = m.report()
    assert header == (b"DPW9", 24, 0xFFFFFFFF, 47, 10**9), header
    for k in range(2):
        assert rows[k][:6] == (0xFFFFFFFF, 24, 500000, 1, 1, 0)
        assert rows[k][6:] == read(m, DISPLAY, k)
    assert rows[0][6:] == (900000, -900000, -450000, 900000, 900000, 1800000,
                           1000000, 1000000000, 250000000, 750000000, 2500, 7500)
    assert rows[1][6:] == (500000, -500000, 250000, 500000, 500000, 1000000,
                           2000000, 500000000, 375000000, 125000000, 7500, 2500)
    assert m.request(0x60, 0, 32) == b"DPA9" + bytes(28)
    assert m.request(0x5E, 0, 160)[:4] == b"DMT9"
    assert m.settings() == before
    print("Both channels: display-exact 1/2 kHz, 25/75%, 1.8/1.0 Vpp, routing, no settings writes")


def concurrent():
    m = Bench()
    m.sample()
    m.post()
    old = m.request(*EP)
    free = m.r(PANEL["pwmPosted"], "I") ^ 1
    addr = PANEL["pwmReports"] + free * 248
    m.m.mem_write(addr, b"\xCE" * 248)
    assert m.request(*EP) == old  # unpublished slot midway through a write
    m.setup = struct.pack("<BBHHH", 0xC1, 0x60, 1, 0, 248)
    m.setup_pending = True
    m.result = bytearray()
    packets = []
    for i in range(4):
        start = len(m.result)
        m.call(0x6ADBC)
        packets.append(len(m.result) - start)
        assert m.last == (i == 3)
        if not m.last:
            # Overwrite both foreground slots between consecutive IN tokens.
            for j in range(2):
                m.sample((75, 25), (30 + i, 50 + j))
                m.post()
    assert packets == [64, 64, 64, 56] and m.result == old
    header, rows = m.report()
    assert header[2] == 5 and rows[0][-2:] == (7500, 2500)
    assert rows[1][-2:] == (2500, 7500)
    print("EP0 64/64/64/56 immutable through six foreground updates and frame wrap")


def freshness():
    # The sampling loop may finish several, independent groups per input
    # before one screen update. Report the last completed group size, not
    # the adaptive target already selected for the next partial group.
    pair = Bench()
    pair.w(SYS + 0x86E, "HH", 2, 3)
    pair.w(SYS + 0x87C, "I", 5000)
    for _ in range(8):
        pair.sample()
    pair.post()
    assert [r[3] for r in pair.report()[1]] == [3, 4]
    assert [pair.r(SYS + i, "H") for i in (0x86E, 0x870)] == [4, 5]
    m = Bench()
    m.w(FRAME, "I", 10)
    m.w(SYS + 0x86E, "HH", 2, 3)
    for n, expected in enumerate(((0, 0), (12, 0), (12, 13)), 1):
        m.sample()
        m.post()
        header, rows = m.report()
        assert tuple(s[0] for s in rows) == expected, (header, rows)
        for ch, f in enumerate(expected):
            assert bool(header[3] & (4 << ch)) == bool(f)
            assert rows[ch][6:] == (read(m, DISPLAY, ch) if f else ZERO)
    # The last segment did not finish a group, but the previous one did.
    m.w(SYS + 0x86E, "HH", 2, 3)
    m.w(SYS + 0x86A, "HH", 0, 0)
    m.w(SYS + 0x872, "BB", 0, 0)
    m.w(SYS + 0x87C, "I", 5000)
    for _ in range(3):
        m.sample()
    assert not m.r(SYS + 0x872, "B")
    m.post()
    header, rows = m.report()
    assert rows[0][0] == rows[1][0] == 14
    for k, off in enumerate((0x3E, 0x102)):
        m.w(SYS + off, "B", 0)
        m.post(False)
        h, r = m.report()
        assert not h[3] & (5 << k) and r[k][6:] == ZERO
        m.w(SYS + off, "B", 1)
        m.post(False)
        h, r = m.report()
        assert not h[3] & (4 << k) and r[k][6:] == ZERO
    m.w(SYS + 0x86E, "HH", 1, 1)
    m.w(SYS + 0x872, "BB", 0, 0)
    m.sample((50, 25))
    m.post()
    h, r = m.report()
    assert h[3] == 47 and r[0][-2] == 5000 and r[1][-2] == 2500
    m.w(SYS + 0x3C, "B", 1)
    m.post(False)
    h, frozen = m.report()
    assert h[3] == 63 and frozen == r
    m.w(SYS + 0x3C, "B", 0)
    m.w(SYS + 0x50, "I", 200000)
    m.post(False)
    h, r = m.report()
    assert h[3] == 43 and r[0][6:] == ZERO and r[1] == frozen[1]
    m.post(False, False)
    assert m.report()[0][3] == 3
    for off in (0x28, 0x652):
        m.w(SYS + off, "B", 1)
        m.sample()
        m.post()
        h, r = m.report()
        assert not h[3] & 12 and all(row[6:] == ZERO for row in r)
        m.w(SYS + off, "B", 0)
    print("Independent groups, mid-frame averaging, OFF, STOP, scale, overlay, Roll, XY OK")


def resets():
    m = Bench()
    m.sample()
    m.post()
    m.w(TOUCH + 24, "B", 13)
    assert m.request(*EP) == BLANK
    m.w(TOUCH + 24, "B", 5)
    assert m.request(0x5F, 1, 4) == b"\x01AK9"
    assert m.request(*EP) == BLANK
    assert m.request(11, 0, 0, kind=1) == b""
    assert m.request(*EP) == BLANK
    m.post(False)
    assert m.report()[0][3] == 35  # active, no new measurement
    m.sample()
    assert m.request(11, 0, 0, kind=1) == b""
    m.post()
    assert m.report()[0][3] == 35  # partially delivered record belongs to old session
    m.sample()
    m.post()
    assert m.report()[0][3] == 47
    m.call(PANEL["startGroup"] - BASE)
    assert m.request(*EP) == BLANK
    m.post(False)
    assert m.report()[0][3] == 35
    m.sample()
    m.post()
    assert m.report()[0][3] == 47
    m.w(SYS + 0x54f, "B", 0)
    m.w(SYS + 0x27a, "B", 2)
    m.call(PANEL["checkLayout"] - BASE, 1)
    assert m.request(*EP) == BLANK
    print("Menu, DMT9 queue, SET_INTERFACE during capture, startGroup and Normal arm invalidate DPW9")


def host():
    mod = runpy.run_path(str(ROOT / "tools/scope-pwm.py"))
    capture, decode, snapshot = (mod[s] for s in ("capture", "decode", "snapshot"))
    m = Bench()

    def control(handle, packet, buf, size, got, pending):
        assert handle == 123 and pending is None and size == 248
        assert struct.pack("<Q", packet) == struct.pack("<BBHHH", 0xC1, 0x60, 1, 0, 248)
        ctypes.memmove(buf, m.request(*EP), size)
        ctypes.cast(got, ctypes.POINTER(ctypes.c_uint32))[0] = size
        return 1

    ep = SimpleNamespace(handle=123, _control=control)
    parse = mod["parse"]
    args = parse("--hz 1000 --duty 25 --vpp 1.8 --count 1 --timeout 1".split())
    m.sample()
    m.post()
    first = snapshot(ep)
    assert decode(first)[2] == 47
    for bad in (first[:-1], first + b"\0", b"DMT9" + first[4:],
                first[:12] + struct.pack("<I", 4) + first[16:],
                first[:12] + struct.pack("<I", 512) + first[16:]):
        try:
            decode(bad)
        except ValueError:
            pass
        else:
            raise AssertionError("bad report accepted")
    m.clock(10)
    m.sample()
    m.post()
    stale = snapshot(ep)
    assert decode(stale)[2:] == decode(first)[2:]
    m.sample()
    m.post()
    second = snapshot(ep)
    stream = io.StringIO()
    inputs = iter((first, first, stale, second))
    assert capture(lambda: next(inputs), args, stream, sleep=lambda _: None) == 0
    rows = list(csv.DictReader(io.StringIO(stream.getvalue())))
    a, b = rows
    assert a["channel"] == "1" and b["channel"] == "2"
    assert all(r["group_frame"] == "1" and None not in r and r["status"] == "ok" for r in rows)
    assert float(a["frequency_error_ppm"]) == float(a["period_error_ppm"]) == 0
    assert float(a["duty_error_pp"]) == float(a["vpp_error_pct"]) == 0
    assert float(b["frequency_error_ppm"]) == 1_000_000 and float(b["period_error_ppm"]) == -500_000
    assert float(b["duty_error_pp"]) == 50 and abs(float(b["vpp_error_pct"]) + 400/9) < 1e-10
    assert a["snapshot"] == b["snapshot"] == "0" and float(a["vpp_div"]) == 3.6
    assert b["ref_duty_pct"] == a["ref_duty_pct"]

    def once(request, options="", code=0):
        opts = parse(["--snapshot", *options.split()])
        stream = io.StringIO()
        packets = iter([request])
        assert capture(lambda: next(packets), opts, stream) == code
        rows = list(csv.DictReader(io.StringIO(stream.getvalue())))
        assert all(r["snapshot"] == "1" and None not in r for r in rows)
        return rows

    m.w(SYS + 0x3C, "B", 1)
    m.post(False)
    stopped = snapshot(ep)
    a, b = once(stopped)
    assert all(r["stop"] == "1" and not r["ref_hz"] and not r["ref_duty_pct"] and
               not r["frequency_error_ppm"] and not r["vpp_error_pct"] and r["status"] == "ok"
               for r in (a, b))
    a, b = once(stopped, "--hz 1000 --hz2 2000 --duty 25 --duty2 75 --vpp 1.8 --vpp2 1")
    for r in (a, b):
        assert all(float(r[key]) == 0 for key in ("frequency_error_ppm", "period_error_ppm",
                                                   "duty_error_pp", "vpp_error_pct"))
    a, b = once(stopped, "--duty2 75")
    assert not a["duty_error_pp"] and float(b["duty_error_pp"]) == 0 and not b["ref_hz"]
    assert once(stopped, "--channel 2 --hz 2000")[0]["channel"] == "2"
    m.w(SYS + 0x102, "B", 0)
    m.post(False)
    assert [r["channel"] for r in once(snapshot(ep))] == ["1"]
    m.w(SYS + 0x102, "B", 1)
    m.w(SYS + 0x3C, "B", 0)
    m.call(PANEL["startGroup"] - BASE)
    m.sample((0, 0))
    m.post()
    inputs = iter((second, snapshot(ep)))
    stream = io.StringIO()
    assert capture(lambda: next(inputs), args, stream, sleep=lambda _: None) == 2
    for row in csv.DictReader(io.StringIO(stream.getvalue())):
        assert row["status"] == "no_period" and not row["frequency_error_ppm"]
    assert all(r["status"] == "no_period" for r in once(snapshot(ep)))
    print("CLI: passive and frozen exports, separate CH1/2 references, stale groups, missing periods OK")


def resolution():
    from plus.lowfreq import LF

    cli = runpy.run_path(str(ROOT / "tools/scope-pwm.py"))
    rate = cli["nominal_adc_hz"]
    # Use the stock ARM timebase selection. The synthetic record in Bench
    # has an arbitrary divisor and is not an oracle for the real ADC clock.
    m = LF(IMAGE, mode=5)
    for mask in (1, 2, 3):
        m.w(SYS + 0x3E, "B", mask & 1)
        m.w(SYS + 0x102, "B", mask >> 1)
        for tb in range(12, 43):
            m.run(0x3BE50, tb)
            m.run(0x3E708)
            ps = m.r(SYS + 0x590, "Q")
            assert 1000 * rate(ps, mask) == m.r(SYS + 0x538, "Q")
    assert rate(500_000, 3) == 380_000_000 and rate(500_000, 1) == 950_000_000
    assert rate(5000, 3) == 475_000_000 and rate(5000, 0) is None

    def report(ch1_high, ch2_high, *, mask=3, channel="both", ps=500_000_000):
        flags = 32 | mask | (mask << 2)
        packet = HEADER.pack(b"DPW9", 123, 42, flags, ps)
        for width in (ch1_high, ch2_high):
            duty = round(width / 100) if width else 0
            timing = ((10**9, 10**6, width, 10**6 - width, duty, 10000 - duty)
                      if width else (0,) * 6)
            packet += ROW.pack(42, 123, 10**6, 8, 1, 0, 3_300_000, 0, 0, 0, 3_300_000, 3_300_000, *timing)
        out, err = io.StringIO(), io.StringIO()
        args = cli["parse"](["--snapshot", "--channel", channel])
        with redirect_stderr(err):
            assert cli["capture"](lambda: packet, args, out) == 0
        return list(csv.DictReader(io.StringIO(out.getvalue()))), err.getvalue().splitlines()

    (a, b), warnings = report(750000, 229000)
    assert len(warnings) == 1 and "CH1" in warnings[0] and "CH2" in warnings[0]
    assert float(a["short_samples"]) == 1.1875 and float(b["short_samples"]) == 1.08775
    for row in (a, b):
        assert row["enabled_mask"] == "3" and float(row["nominal_adc_hz"]) == 4_750_000
        assert row["status"] == "ok" and row["pwm_warning"] == "short_pulse_lt_2_samples"
        assert float(row["frequency_hz"]) == 1_000_000
    assert float(b["duty_pct"]) == 22.9 and int(b["high_ps"]) == 229000
    (b,), warnings = report(0, 229000, channel="2")
    assert b["enabled_mask"] == "3" and len(warnings) == 1 and "CH1" not in warnings[0]
    (b,), warnings = report(0, 229000, mask=2)
    assert not warnings and float(b["nominal_adc_hz"]) == 9_500_000 and not b["pwm_warning"]
    (a, b), warnings = report(421052, 421053)
    assert float(a["short_samples"]) < 2 < float(b["short_samples"])
    assert len(warnings) == 1 and "CH1" in warnings[0] and "CH2" not in warnings[0]
    (a, b), warnings = report(0, 229000, ps=123456)
    assert not warnings and not b["nominal_adc_hz"] and not b["short_samples"]
    (a, b), warnings = report(0, 500000)
    assert not warnings and a["status"] == "no_period" and not a["short_samples"]
    print("DPW9: ADC clocks on 93 ARM layouts, pulse resolution and per-pair warnings OK")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O")
    packets()
    concurrent()
    freshness()
    resets()
    host()
    resolution()
