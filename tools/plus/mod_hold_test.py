"""ARM regression for the captured physical pair in STOP.

Use the 500 us/div, 4.75 MS/s setup and coincident origins from bench
frame 2802. The two Q6 meanders are synthetic. The host knows the delay
and the actual low/high voltages independently of the panel and DME1.
"""
import math
import struct

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R3

from plus.armtest import DATA, SYS, TOUCH
from plus.center_test import CAL, KEY, TOOLBAR
from plus.compare_test import ADDRESS, OK, SYMBOLS, Signals, call, result, toggle
from plus.deep_test import source_bytes, stream
from plus.events_test import FRAME
from plus.gesture_test import HIDDEN, MATH, PICK, Surface
from plus.module_arm import STATE
from plus.module_test import example, mod, source
from plus.pack import PLUS_SHA, sha
from plus.paths import OUT
from plus.plus_test import T
from plus.raw_module_test import check, read


class Hold(Signals):
    # Exercise the installed plot handler, white-dot shortcut and both
    # actual card renderers. Only the unrelated LCD drawing is stubbed.
    event, stroke, position = Surface.event, Surface.stroke, Surface.position

    def __init__(self, image, name="ripple", source=0):
        super().__init__(image, name if isinstance(name, bytes) else example(name))
        self.wave = lambda i, k, n: [
            9750 + 13000 * ((x - 2380 - 200*k) % 4750 < 2375) for x in range(n)]
        toggle(self)
        self.w(FRAME, "I", 2801)
        self.w(SYS+0x27c, "B", source)
        for k in (0, 1):
            self.w(SYS+0x60+k*192, "i", 148)
        self.capture(27)
        self.w(SYS+0x3c, "B", 1)
        self.gate("sample_scope")
        self.w(0x40095498, "I", 0x41bfbf68)
        self.w(SYS+0x24, "2H", 430, 475)
        self.w(SYS+0x580, "B", 1)
        self.w(SYS+0x654, "B", 50)
        self.w(PICK+4, "I", 8)
        self.w(SYS+0x274, "BB", 1, 1)
        self.w(MATH, "B", 0)
        self.w(HIDDEN, "B", 0)
        self.taps = []
        Surface.grid(self)
        for pc in (0x3bdb0, 0x3bde8, 0x4245c, 0x42470):
            self.fake(pc, lambda *_, site=pc: self.taps.append(site))
        self.w(SYMBOLS["loaded"], "I", 1)
        self.w(SYMBOLS["rfOptions"], "I", 0)
        for pc in (0x3a654, 0x2ecc4, 0x2ce7c, 0x2d0d4):
            self.fake(pc, lambda *_: 0)
        self.fake(0x2d164, lambda *_: 10)
        at = SYMBOLS["at"] & ~1
        self.texts = []
        self.tags = []
        self.m.hook_add(UC_HOOK_CODE, self.observe, begin=at, end=at)

    def observe(self, cpu, *_):
        ptr = cpu.reg_read(UC_ARM_REG_R3)
        text = bytes(cpu.mem_read(ptr, 40)).split(b"\0")[0].decode("utf-8")
        # CH1 and CH2 share the native font when their zero tags touch.
        # Those two glyphs may separate while the acquired card values hold.
        if cpu.reg_read(UC_ARM_REG_R0) < 20 and text in ("1", "2"):
            self.tags.append(text)
        else:
            self.texts.append(text)

    def render(self):
        self.texts.clear()
        self.tags.clear()
        call(self, "renderFrame", 0)
        return tuple(self.texts)

    def center(self):
        self.w(KEY, "B", 2)
        call(self, "centerButton", TOOLBAR)

    def captured(self):
        return tuple(bytes(self.m.mem_read(addr, size)) for addr, size in (
            (CAL, 16), (STATE+32, 80), (ADDRESS, 112),
            (DATA, 3*23752*2), (DATA+402000, 3*23752*2)))


def movements(image):
    for source in (0, 1):
        b = Hold(image, source=source)
        snapshot = b.captured()
        report, labels = read(b), b.render()
        assert b.tags == ["1", "2"]
        assert report["frame"] == 2802 and report["stopped"] and report["active"]
        assert b.r(SYS+0x538, "Q") == 4750000000 and len(b.source) == 3
        assert b.r(SYS+0x27c, "B") == source
        volts = [(v/64 - 148)/63 for v in b.source[0][0]]
        dc = math.fsum(volts) / len(volts)
        ac = math.sqrt(math.fsum((v-dc)**2 for v in volts)/len(volts))
        check([v["value"] for v in report["outputs"]], [
            dc, ac*1000, (max(volts)-min(volts))*1000, 100*ac/dc])
        frame, status, gain, delay, phase = result(b)
        assert frame == 2802 and status == OK
        check([gain, delay, phase], [0, 200e9/4750000, -360*200/4750])
        assert f"{dc:.5f}" in labels and f"{ac*1000:.4f}" in labels
        assert "+42.11 us" in labels and "-15.16 deg" in labels

        def held():
            assert read(b) == report
            assert b.render() == labels
            assert b.captured() == snapshot

        # The coincident arrows are independently grabbable above/below.
        b.stroke((8, 415), (8, 335))
        assert b.position()[2:4] == (148, 228)
        held()
        assert not b.tags
        b.stroke((8, 403), (8, 454))
        assert b.position()[2:4] == (97, 228)
        held()
        # Returning only T to its original pixel changes its electrical
        # value after a channel drag. This is not a translated annotation.
        level = b.r(SYS+0x27e, "h")
        b.w(SYS+0x27e, "h", 250)
        assert not read(b)["active"] and "-15.16 deg" not in b.render()
        b.w(SYS+0x27e, "h", level)
        held()
        b.center()
        assert b.position()[2:4] == (145, 145)
        held()
        b.w(SYS+0x570, "q", -12900000000)
        held()

        # Preserve acquisition/epoch comparisons. Only a read of the held
        # physical pair tolerates translations, never a new capture.
        assert call(b, "changedLayout", ADDRESS, 23752, 0)
        fields = ((FRAME, "I"), (SYS+0x3c, "B"), (SYS+0x2b0, "I"),
                  (SYS+0x50, "I"), (SYS+0x110, "I"), (SYS+0x538, "Q"),
                  (SYS+0x588, "B"), (SYS+0x660, "B"), (SYS+0x70d, "B"),
                  (SYS+0x27c, "B"), (SYS+0x27e, "H"), (SYS+0x27a, "B"),
                  (SYS+0x3f, "B"), (SYS+0x104, "B"), (SYS+0x102, "B"),
                  (SYS+0x46, "B"), (SYS+0x10a, "B"))
        for addr, fmt in fields:
            before = b.r(addr, fmt)
            b.w(addr, fmt, before ^ 1)
            assert not read(b)["active"], hex(addr)
            words = b.render()
            assert words.count("--") >= 4 and "-15.16 deg" not in words, (hex(addr), words)
            b.w(addr, fmt, before)
            held()
        b.w(SYS+0x3c, "B", 0)
        b.capture(27)
        new = read(b)
        assert new["active"] and new["epoch"] == report["epoch"] + 1 and new["updates"] == 1
        assert new["frame"] == report["frame"] + 1
    print("Both trigger sources, markers, white dot, pan, 34 invalidations, repaint and reacquisition OK")


def bandwidth(image):
    # Bench 15/16: STABILITY and ACQ CH1, 16 pairs at 500 ns/div.
    # Increase the width so an old sticky minimum cannot pass by accident.
    b = Signals(image, example("stability"))
    call(b, "eventInit", 1, 0)
    for k in (0, 1):
        b.w(SYS+0x60+k*192, "i", 148+k)
    for epoch, levels in enumerate(((1, 1), (2, 1), (2, 2), (1, 1)), 1):  # 150 / 20 MHz
        for addr, value in zip((SYS+0x46, SYS+0x10a), levels):
            b.w(addr, "B", value)
        if epoch > 1:
            assert not read(b)["active"] and b.header()[67] == 4
            assert b.preview(-1) == saved
        shortest = 104 + 8*epoch
        for count in (1, 2):
            width = shortest + 4*(count-1)
            b.wave = lambda i, k, n: [
                148*64 + 13000*((x-953+k) % 380 < width) for x in range(n)]
            assert b.capture(18, flags=[1]*16)[3:7] == (16, 16, 16, 16)
            r, h = read(b), b.header()
            assert r["active"] and r["epoch"] == epoch and r["updates"] == count
            assert h[67] == 5 and struct.unpack_from("<I", h, 16)[0] == epoch
            assert struct.unpack_from("<I", h, 104)[0] == count
            assert struct.unpack_from("<I", h, 120)[0] == shortest << 16
            dc, _, sigma, span = (v["value"] for v in r["outputs"])
            if count == 1:
                first, saved = dc, b.preview(-1)
            delta = (dc-first)*1000
            assert (delta > 0) == (count == 2) and b.preview(-1) == saved
            check([sigma, span], [delta/2, delta])
    print("Both bandwidth controls invalidate ACQ minima and module statistics once per change")


def dependencies(image):
    mixed = mod.compile_module(source("raw_ac1", "vpp2"))
    for name in ("pair", "power", "gain", "glitch", mixed):
        b = Hold(image, name)
        original = read(b)
        assert original["active"]
        b.stroke((8, 415), (8, 335))
        assert read(b) == original | {"active": name in ("pair", "power")}
        assert "+42.11 us" in b.render()
        if name == "glitch":
            assert not (b.header()[67] & 1)
    print("Physical pair and power retained, original stateful/event invalidation unchanged")


class Qualified(Hold):
    def fake(self, pc, fn):
        # The STOP-only fixture stubs the arming path after its first sweep.
        # Subsequent groups here must run the real deadline and bank setup.
        if pc != 0x3a654:
            super().fake(pc, fn)

    def pause(self, stop):
        self.w(0x42e61ff8+0x5c, "B", 2)
        self.call(0x52280)  # real RUN/STOP release
        self.w(TOUCH+23, "B", 0)
        assert self.r(SYS+0x3c, "B") == stop

    def __init__(self, image, name="ripple"):
        super().__init__(image, name)
        self.pause(False)
        self.w(T, "8I", 5, 100, 2, 0, 0, 0, 0xffffffff, 4)  # SHORT, one division
        call(self, "eventInit", 1, 0)

    def pulse(self, phase, width, cancel=False, full=False):
        self.wave = lambda i, k, n: [
            9750 + 13000 * ((x-2380-200*k-phase) % 4750 < width) for x in range(n)]
        dpo = self.capture(27, cancel=cancel)
        if cancel:
            assert len(self.source) == 2 and not dpo[1] and self.r(TOUCH+21, "B")
            self.w(TOUCH+21, "B", 0)
        elif full:
            assert len(self.source) == 3 and self.r(SYS+0x38, "B") and not dpo[1]
        else:
            assert dpo[3:7] == (3, 3, 3, 3)
            call(self, "beforeFrame")

    def meter(self, mode=0):
        if mode:
            call(self, "meterMode", mode)
        self.render()
        return self.request(0x5e, 0, 160)


def qualified_history(image):
    program = mod.compile_module(source("lowest(min_high_ns)", "mean(min_high_ns)"))
    b = Qualified(image, program)
    widths = (950, 1188, 1260)
    pans = []
    for i, width in enumerate(widths, 1):
        b.pulse(1300*(i-1), width)
        r, h = read(b), b.header()
        if i == 1:
            epochs, saved = (r["epoch"], h[16:20]), b.preview(-1)
        assert r["active"] and h[67] == 5 and b.r(T+20, "I") == 1
        assert (r["epoch"], h[16:20]) == epochs
        assert r["updates"] == struct.unpack_from("<I", h, 104)[0] == i
        assert b.preview(-1) == saved and struct.unpack_from("<I", h, 120)[0] == 950 << 16
        check([v["value"] for v in r["outputs"]], [200000, sum(widths[:i])*1e9/4750000/i])
        assert "+42.11 us" in b.render()
        pans.append(b.position()[0])
    assert min(pans) < 0 < max(pans) and len(set(pans)) == 3

    # Every explicit qualifier setting, source/slope/level, both words
    # of the pan, and a return to zero must invalidate the previous pair.
    for address, fmt, value in ((T, "I", 6), (T+4, "I", 512), (T+8, "I", 255), (T+28, "I", 0),
                                (SYS+0x27c, "B", 1), (SYS+0x27b, "B", 1), (SYS+0x27e, "H", 251),
                                (SYS+0x570, "q", 0), (SYS+0x570, "q", pans[-1]+1),
                                (SYS+0x570, "q", pans[-1]+2**32)):
        old = b.r(address, fmt)
        b.w(address, fmt, value)
        assert not read(b)["active"] and b.header()[67] == 4 and "+42.11 us" not in b.render()
        b.w(address, fmt, old)
        assert read(b) == r and b.header() == h

    # A real horizontal gesture followed by alignment to the identical
    # screen position is still a user change. Reacquire exactly once.
    assert b.stroke((250, 90), (267, 90))[0] != pans[-1]
    call(b, "beforeFrame")
    assert b.position()[0] == pans[-1] and not read(b)["active"] and b.header()[67] == 4
    b.pulse(300, 1425)
    assert read(b)["epoch"] == r["epoch"] + 1 and read(b)["updates"] == 1
    assert b.header()[16:20] != h[16:20] and b.preview(-1) != saved
    # 0.20 division = 100 us. No hit must retain the pan and keep
    # counting the new series, without resurrecting the old minimum.
    b.w(T+4, "I", 20)
    pan = b.position()[0]
    for i in (1, 2):
        b.pulse(400*i, 1425)
        assert not b.r(T+20, "I") and b.position()[0] == pan
        assert read(b)["active"] and read(b)["updates"] == i and read(b)["epoch"] == r["epoch"] + 2
        assert struct.unpack_from("<I", b.header(), 120)[0] == 1425 << 16
    print("TRI history, signed shifts, held minimum, manual pan, settings and no-hit recovery OK")


def interrupted_stop(image):
    for case in ("complete", "full", "via_window", "window_read", "full_read", "window_pending", "full_pending"):
        b = Qualified(image)
        b.pulse(0, 950)
        first = b.source
        b.pulse(1300, 1188)
        pair, h, r, pan = b.source, b.header(), read(b), b.position()[0]
        prior = None
        if case.endswith(("_read", "_pending")):
            call(b, "meterMode", 1 if case.startswith("window") else 2)
            if case.endswith("_read"):
                prior = b.meter()
                assert prior[22:24] == bytes((1, 1))
        if case != "complete":
            b.pulse(3700, 230, cancel=True)
        b.pause(True)
        b.gate("sample_scope")
        if case in ("complete", "full", "via_window"):
            call(b, "beforeFrame")
        if case == "full":
            stopped, old = b.header(), read(b)
            assert stopped == h[:67] + bytes([6]) + h[68:]
            assert old == r | {"active": False, "stopped": True}
            assert stream(b, stopped) == source_bytes(pair, 3)
            assert stream(b, stopped, saved=True) == source_bytes([first[h[124]]], 3)
            assert b.position()[0] == pan and not b.r(T+20, "I")
            labels = b.render()
            assert labels.count("--") >= 4 and "+42.11 us" not in labels
        if case == "via_window":
            assert b.meter(1)[22:24] == bytes(2)
        full = b.meter(2)
        assert full[20] == 2 and full[21] & 8
        if case == "complete":
            assert full[22:24] == bytes((1, 1))
            assert abs(struct.unpack_from("<d", full, 32)[0] - 0.87533939) < 1e-6
        elif prior:
            assert full[4:16] == prior[4:16] and full[22:24] == prior[22:24] and full[32:] == prior[32:]
        else:
            assert full[22:24] == bytes(2) and full[32:] == bytes(128)
        b.pause(False)
        b.pulse(470, 1220, full=True)
        new = b.meter()
        assert new[22:24] == bytes((1, 1)) and struct.unpack_from("<II", new, 8) == (r["frame"]+1,)*2
        assert abs(struct.unpack_from("<d", new, 32)[0] - 0.89706036) < 1e-6
    print("TRI STOP and 2/3 abort, raw pair, retained DBC1, compact/full meter and fresh RUN OK")


if __name__ == "__main__":
    data = OUT.read_bytes()
    assert sha(data) == PLUS_SHA
    movements(data)
    bandwidth(data)
    dependencies(data)
    qualified_history(data)
    interrupted_stop(data)
