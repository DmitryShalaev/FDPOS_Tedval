"""Exercise PC sweep acquisition in ARM with fake FPGA endpoints and clock."""

import struct

from plus.armtest import BASE, DATA, GEN, SYS
from plus.extend import GATE, loadpart
from plus.paths import OUT
from plus.upstream_test import Bench

PC = 0x4305DCE0
FRAME = 0x430606D0
CLOCK = 0x42E68CD8
METADATA = 0x43100000
G = GEN + 0x2EFC


class Scope(Bench):
    def __init__(self, image):
        super().__init__(image)
        code, self.symbols = loadpart("pc", PC)
        self.m.mem_write(PC, bytes(code))
        _, gate = loadpart("gate", GATE)
        self.gen_enabled = gate["gen_enabled"]
        self.selectors = []
        self.programmed = []
        self.gen_dc = []
        self.trigger_levels = []
        for pc in (0x4927C, 0x49214, 0x5F1F0, 0x42CF0, 0x49F1C):
            self.fake(pc, lambda *_: 0)
        self.fake(0x49EC4, self.fpga_param)
        self.fake(0x4EEEC, lambda *_: self.selectors.append(self.r(G + 100, "B")))
        self.fake(0x4ED18, self.program)
        for pc in (0x3E738, 0x3A680, 0x4A550, 0x3EB40):
            self.call(pc)
        self.w(SYS + 0x5F0, "I", 0x5A92F37)
        self.w(SYS + 0x3C, "B", 1)
        self.w(SYS + 0x3E, "4B", 0, 1, 0, 7)
        self.w(SYS + 0x102, "4B", 1, 1, 1, 3)
        self.w(SYS + 0x60, "I", 195)
        self.w(SYS + 0x120, "I", 310)
        self.w(SYS + 0xE0, "I", 64)
        self.w(SYS + 0x1A0, "I", 96)
        self.w(SYS + 0x27A, "3B", 2, 1, 1)
        self.w(SYS + 0x27E, "H", 390)
        self.w(SYS + 0x570, "q", -123456)
        self.w(SYS + 0x660, "B", 8)
        self.w(SYS + 0x86E, "HH", 7, 9)
        self.w(G - 2, "B", 3)
        self.w(G, "IIiI", 50_000, 432, -345, 325)
        self.w(self.gen_enabled, "I", 1)
        self.w(CLOCK, "I", 0xFFFFFF80)
        self.w(FRAME, "I", 0xFFFFFFFE)
        self.initial = self.settings()

    def fpga_param(self, job, size, value, _):
        if job == 0x14 and size == 4:
            self.gen_dc.append(value if value < 2**31 else value - 2**32)
        if job == 0x10 and size == 2:
            self.trigger_levels.append(value & 65535)

    def program(self, *_):
        self.programmed.append((self.r(G, "I"), self.r(G + 4, "I"), self.r(G - 6, "H")))
        assert self.r(G + 100, "B") == 0  # stock selector, not output enable
        if not self.r(self.gen_enabled, "I"):
            assert self.programmed[-1] == (0, 0, 2000) and self.gen_dc[-1] == 0
            assert self.m.mem_read(GEN + 0xFB6, 4000) == b"\x00\x20" * 2000

    def settings(self):
        return (
            *(self.r(SYS + i, "B") for i in (
                0x3C, 0x3E, 0x3F, 0x40, 0x41, 0x46, 0x102, 0x103, 0x104, 0x105, 0x10A,
                0x274, 0x275, 0x27A, 0x27B, 0x27C, 0x284, 0x2A9, 0x2AA, 0x54F, 0x588,
                0x652, 0x660)),
            *(self.r(SYS + i, "I") for i in (0x60, 0x120, 0xE0, 0x1A0, 0x86E)),
            self.r(SYS + 0x27E, "H"), self.r(SYS + 0x570, "q"),
            self.r(G - 2, "B"), bytes(self.m.mem_read(G, 16)),
        )

    def pc(self, name, *args):
        word = self.call(self.symbols["pc_" + name] - BASE, *args)
        return word if word < 2**31 else word - 2**32

    def clock(self, delta):
        self.w(CLOCK, "I", (self.r(CLOCK, "I") + delta) & 0xFFFFFFFF)

    def record(self, a=125, b=110, delay=50, start=37, waveform=None):
        count = self.r(SYS + 0x2B0, "I")
        self.w(SYS + 0x38, "B", 1)
        self.w(SYS + 0x2C4, "I", start)
        self.w(SYS + 0x454, "I", count)
        for k, amplitude in enumerate((a, b)):
            if waveform is None:
                data = struct.pack("<HH", (251 - amplitude) * 64, (251 + amplitude) * 64)
                samples = (data * ((count + 1) // 2))[:2 * count]
            else:
                samples = waveform(k, count)
                assert len(samples) == 2 * count
            self.m.mem_write(0x43200000, samples)
            self.w(SYS + 0x7B4 + 4 * k, "I", 0x43200000)
            self.call(0x41094, k, 0)  # real Q6 commit and calibration snapshot
            assert self.m.mem_read(DATA + 0x62250 * k + start * 2, count * 2) == samples
        self.call(0x3BEB4)
        self.clock(delay)
        self.w(FRAME, "I", (self.r(FRAME, "I") + 1) & 0xFFFFFFFF)

    def restored(self, external=False):
        assert not self.pc("active")
        assert self.settings() == self.initial, (self.settings(), self.initial)
        assert self.r(self.gen_enabled, "I") == int(external)
        if external:
            assert not self.selectors and not self.programmed
        else:
            assert not any(self.selectors)
            assert self.gen_dc[-1] == 0 and self.programmed[-1] == (0, 0, 2000)


def points(image):
    t = Scope(image)
    for hz in (10, 1000, 1907, 62500, 125000, 10_000_000, 30_000_000):
        t.w(G, "I", hz)
        t.call(0x4D1B4)
        assert t.r(G - 6, "H") == min(2000, 125_000_000 // hz)
    t.w(G, "I", 50_000)
    for hz, mv, tb in ((10, 10, 33), (1907, 1000, 27), (30_000_000, 5000, 17)):
        assert t.pc("point", hz, mv, 100, 0) == 0
        # gen_wave_build selects the native two-entry sine above 25 MHz.
        assert t.programmed[-1] == (hz, mv, 2 if hz >= 25_000_000 else 2000)
        assert t.selectors[-1] == 0 and t.r(t.gen_enabled, "I") == 1
        assert t.pc("active") and not t.pc("frame", METADATA)
        assert t.r(SYS + 0x588, "B") == tb and t.r(SYS + 0x28, "B") == 0
        assert not t.pc("poll")
        for expected in (0, 0, 1):
            t.record()
            assert t.pc("poll") == expected
        assert t.pc("frame", METADATA) == 1
        meta = struct.unpack("<IIIIQIIiiII", t.m.mem_read(METADATA, 48))
        assert meta == (
            t.r(FRAME, "I"), 37, t.r(SYS + 0x2B0, "I"), t.r(SYS + 0x558, "I"),
            t.r(SYS + 0x530, "Q"), 1_000_000, 10_000_000, 251, 251, 63, 64
        ), meta
        programmed = len(t.programmed)
        assert not t.pc("next") and not t.pc("poll") and not t.pc("frame", METADATA)
        t.record(242, 18)
        assert t.pc("poll") == 1 and t.pc("frame", METADATA)
        assert t.r(METADATA, "I") != meta[0] and len(t.programmed) == programmed
        assert t.r(SYS + 0x41, "B") == t.r(SYS + 0x105, "B") == 4
    t.pc("end")
    t.restored()
    before = len(t.programmed)
    t.pc("end")
    assert len(t.programmed) == before


def offsets(image):
    t = Scope(image)
    for mv, offset in ((10, -2500), (1000, 2500), (1001, -2499), (5000, 500), (4999, -500)):
        for dc in (offset, -offset):
            assert not t.pc("point", 1000, mv, 0, dc)
            assert t.gen_dc[-1] == dc and t.r(G + 8, "i") == dc
            for expected in (0, 1):
                t.record()
                assert t.pc("poll") == expected
            assert not t.pc("next")
            t.record()
            assert t.pc("poll") == 1 and t.r(G + 8, "i") == dc
    t.pc("end")
    t.restored()
    assert t.gen_dc[-1] == 0 and t.r(G + 8, "i") == -345

    for mv, dc in ((1000, 2501), (1001, 2500), (5000, 501), (0, 1)):
        for off in (dc, -dc):
            t = Scope(image)
            assert t.pc("point", 1000, mv, 0, off) < 0
            t.restored(True)

    # Unexpected changes before enabling or during capture fail closed.
    class Changed(Scope):
        def program(self, *args):
            super().program(*args)
            if self.r(G + 8, "i") == -250:
                self.w(G + 8, "i", 0)

    t = Changed(image)
    assert t.pc("point", 1000, 500, 0, -250) == -5
    assert not any(t.selectors)
    t.restored()
    assert not t.pc("point", 1000, 500, 0, 250)
    t.w(G + 8, "i", -250)
    assert t.pc("poll") == -5
    t.restored()


def trigger_bias(image):
    t = Scope(image)

    def frame(lo, hi):
        def samples(k, count):
            # CH2 has the opposite bias and must never set the trigger.
            pair = struct.pack("<HH", 91 * 64, 219 * 64) if k else struct.pack("<HH", lo, hi)
            return (pair * ((count + 1) // 2))[:2 * count]

        t.record(waveform=samples)
        return t.pc("poll")

    def level(expected):
        assert t.r(SYS + 0x27E, "H") == t.trigger_levels[-1] == expected

    assert not t.pc("point", 100, 400, 0, 300)
    level(251)
    for _ in range(2):
        assert not frame(252 * 64, 300 * 64)  # narrow CH1 first
    assert t.r(SYS + 0x41, "B") == 5
    level(251)
    for _ in range(2):
        assert not frame(283 * 64, 411 * 64)
    level(347)
    # Neither a fresh post-apply record nor averaging may chase noise.
    for expected in (0, 1):
        assert frame(288 * 64, 416 * 64) == expected
    assert not t.pc("next") and frame(283 * 64, 411 * 64) == 1
    level(347)

    for dc, lo, hi, count, want in (
        (300, 285 * 64, 413 * 64, 2, 347),  # two-pixel dead band
        (-300, 91 * 64 + 32, 219 * 64 + 32, 4, 156),
        (300, 347 * 64, 348 * 64, 2, 156),  # too little AC
        (0, 283 * 64, 411 * 64, 2, 251),
    ):
        assert not t.pc("point", 110, 400, 0, dc)
        for i in range(count):
            assert frame(lo, hi) == (i == count - 1)
        level(want)
    t.pc("end")
    t.restored()
    level(390)

    assert not t.pc("point", 100, 0, 0, 0)
    for expected in (0, 1):
        assert frame(283 * 64, 411 * 64) == expected
    level(251)
    t.pc("end")
    level(390)


def external(image):
    # Widely separated inputs on the 1-2-5 ladder. Skip only ranges whose
    # upper peak bound is below 30%, and keep the first new frame discarded.
    t = Scope(image)
    assert not t.pc("point", 10, 0, 0, 0)
    for pair, want in [((12, 27), (4, 4)), ((12, 27), (7, 6)),
                       ((5, 5), (7, 6)), ((122, 132), (7, 6))]:
        t.record(*pair)
        assert t.pc("poll") == (pair == (122, 132))
        assert (t.r(SYS + 0x41, "B"), t.r(SYS + 0x105, "B")) == want
    t.pc("end")
    t.restored(True)
    t = Scope(image)
    assert not t.pc("point", 12000, 0, 0, 0)
    t.record()
    assert not t.pc("poll")
    t.record(241, 36)
    assert not t.pc("poll")
    assert t.r(SYS + 0x41, "B") == 3 and t.r(SYS + 0x105, "B") == 5
    for expected in (0, 1):
        t.record()
        assert t.pc("poll") == expected
    assert t.pc("frame", METADATA)
    assert struct.unpack("<2I", t.m.mem_read(METADATA + 24, 8)) == (2_000_000, 5_000_000)
    t.pc("end")
    t.restored(True)


def stability(image):
    t = Scope(image)
    for tb, hz in enumerate((
        4_000_000, 1_600_000, 800_000, 400_000, 160_000, 80_000, 40_000, 16_000,
        8_000, 4_000, 1_600, 800, 400, 160, 80, 40, 16
    ), 17):
        assert not t.pc("point", hz, 0, 0, 0)
        assert t.r(SYS + 0x588, "B") == tb
        for expected in (0, 1):
            t.record()
            assert t.pc("poll") == expected
        assert t.pc("frame", METADATA)
        count, step, rate = struct.unpack("<IIQ", t.m.mem_read(METADATA + 8, 16))
        assert count // step >= 950 and rate >= hz * 4_000 * step
        assert rate == t.r(SYS + 0x538, "Q") <= 475_000_000_000

    # CH1 noise on the 500/200 mV step would keep swapping between
    # ranges indefinitely. The first request for more headroom wins.
    assert not t.pc("point", 12000, 0, 0, 0)
    for a, gain, result in ((70, 5, 0), (74, 6, 0), (206, 5, 0), (71, 5, 1)):
        t.record(a)
        assert not t.pc("poll")
        t.record(a)
        assert t.pc("poll") == result
        assert t.r(SYS + 0x41, "B") == gain and t.r(SYS + 0x105, "B") == 4
    t.pc("end")
    t.restored(True)


def failures(image):
    t = Scope(image)
    t.pc("end")
    t.restored(True)
    for request in ((9, 1000, 0, 0), (30_000_001, 1000, 0, 0), (10, 9, 0, 0),
                    (10, 5001, 0, 0), (10, 5000, 60001, 0), (10, 0, 0, 2)):
        assert t.pc("point", *request) < 0 and not t.pc("active")
        assert not t.programmed
    for mode in ("timeout", "stop", "data", "slow", "interpolated", "gen", "cancel", "switch", "invalid"):
        assert not t.pc("point", 1000, 500, 0, 0)
        if mode == "cancel":
            t.pc("end")
        elif mode == "switch":
            assert t.pc("point", 1000, 0, 0, 0) == -2
        elif mode == "invalid":
            assert t.pc("point", 1, 1000, 0, 0) == -1
        else:
            t.record()
            assert not t.pc("poll")
            t.record()
            if mode == "timeout":
                t.clock(5001)
            elif mode == "stop":
                t.w(SYS + 0x3C, "B", 1)
            elif mode == "data":
                t.w(SYS + 0x2C4, "I", 201000)
            elif mode == "slow":
                t.w(SYS + 0x5A8, "Q", 2000000)
            elif mode == "interpolated":
                t.w(SYS + 0x5A8, "Q", t.r(SYS + 0x538, "Q") * 2)
            else:
                t.w(t.gen_enabled, "I", 0)
            assert t.pc("poll") < 0, mode
        t.restored()


def main():
    image = OUT.read_bytes()
    points(image)
    offsets(image)
    trigger_bias(image)
    external(image)
    stability(image)
    failures(image)
    print("PC Bode: native GEN length, 10 Hz to 30 MHz, Q6, repeats, external, stop and restore OK")


if __name__ == "__main__":
    main()
