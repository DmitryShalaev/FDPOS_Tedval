"""Local FPGA bank viewer, exercised in the installed ARM poll and display path.

No external device, file on the target, host application or SCOPE.MOD is used.
The GPIO fixture feeds the acquisition loop. Expected pixels and interval widths
come from those input arrays, without interpreting the guest's preview as truth.
"""
from fractions import Fraction
import struct

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ
from unicorn.arm_const import UC_ARM_REG_R0

from plus.armtest import BASE
from plus.cursor_cards_test import SIZE, STRIDE, VRAM, p
from plus.event_stop_test import Capture, OUT, SYS, TOUCH, button, fixture

STATE, SELECT = 0x43BE2000, 0x43BE2024
CH = (0xFEE0, 0x06FF)
REPORT, PREVIEW = 896, 1072


class Board(Capture):
    def __init__(self, data, channel=0, limit=False):
        super().__init__(data)
        self.w(p["loaded"], "I", 1)
        self.w(0x40095498, "I", VRAM)
        self.w(SYS+0x7AC, "B", 3)
        self.labels = []

        def text(cpu, *_):
            ptr = cpu.reg_read(UC_ARM_REG_R0+2)
            if cpu.reg_read(UC_ARM_REG_R0) > 600:
                raw = bytes(cpu.mem_read(ptr, 40)).split(b"\0")[0]
                self.labels.append(raw.decode("utf-8"))

        self.m.hook_add(UC_HOOK_CODE, text, begin=0x4002CE7C, end=0x4002CE7C)
        button(self, 178+76*channel, 302)
        if limit:
            button(self, 352, 393)  # 1 ns, narrower than every test pulse

    def draw(self):
        self.labels.clear()
        self.m.mem_write(VRAM, bytes(SIZE))
        self.call(p["renderFrame"]-BASE)
        mask = self.r(p["cardMask"], "H")
        assert mask & 16
        self.summary = struct.unpack("<4H", self.m.mem_read(p["cards"]+16, 8))
        self.detail = struct.unpack("<4H", self.m.mem_read(p["cards"]+24, 8)) if mask & 32 else None

    def stop(self):
        self.w(SYS+0x3C, "B", 1)
        self.draw()
        self.page = self.r(STATE, "I")

    def tap(self, dx=None, dy=None, shift=0, drag=0):
        x, y, w, h = self.summary if dx is None else self.detail
        x += dx if dx is not None else w//2
        y += dy if dy is not None else h//2
        self.w(TOUCH+4, "4HB", x, y, x+shift, y, 1)
        self.poll()
        if drag:
            self.w(TOUCH, "HH", x+drag, y)
            self.w(TOUCH+12, "BB", 0, 1)
            self.poll()
        self.w(TOUCH+12, "BB", 2, 0)
        self.poll()
        self.draw()
        return self.r(SELECT, "I")

    def pixel(self, x, y):
        return self.r(VRAM+2*(STRIDE*y+x), "H")

    def inspect(self, source, index, *, minimum=False, prior=False):
        """For rectangular fixture levels, half-level crossings bisect two samples."""
        x, y, w, h = self.detail
        left, top, *_ = self.summary
        assert w == 276 and h in (70, 90, 110)
        n = len(source)
        sig = source[index]
        k = self.r(self.page+65, "B")
        enabled = self.r(self.page+66, "B")
        rate = self.r(self.page+24, "Q")
        row = sig[k]
        clipped = min(row) <= 0 or max(row) >= 503*64
        edges = [] if clipped else [i for i in range(1,len(row)) if row[i] != row[i-1]]
        choices = [(b-a, a) for a,b in zip(edges, edges[1:])]
        if choices:
            width, start = min(choices)
            sign = "+" if row[start] > row[start-1] else "-"
            assert ("MIN" if minimum else "T")+sign in self.labels, self.labels
            ns = Fraction(width*10**12, rate)
            unit = "ns" if ns < 10000 else "us"
            tenths = int((ns if unit == "ns" else ns/1000)*10 + Fraction(1,2))
            assert f"{tenths//10}.{tenths%10} {unit}" in self.labels, self.labels
            center = start-1+(64 if width >= 248 else width//2)
        else:
            assert ("CLIP" if clipped else "T --") in self.labels, self.labels
            center = len(row)//2
        first = max(0, min(len(row)-256, center-128))
        tag = f"MIN S{index+1}" if minimum else f"S{index+1}/{n}"
        assert tag in self.labels, self.labels
        assert ("Ранее" in self.labels) == prior, self.labels
        if not prior:
            kept = self.r(self.page+76, "I") & (1 << index)
            status = "TRI" if kept else "TRI?" if self.flags[index] else "Своб."
            assert status in self.labels, self.labels
        assert any(t.startswith("dt ") for t in self.labels), self.labels
        assert "Y Авто" in self.labels, self.labels
        for i in range(n):
            highlighted = self.pixel(left+11+(216//n)*i, top+36) == CH[k]
            assert highlighted == (i == index and not prior), (i, index, prior)
        lane = 27 if h == 90 else 37
        for ch, samples in enumerate(sig):
            if not enabled & (1 << ch):
                continue
            lo, hi = min(samples), max(samples)
            for column, q in enumerate(samples[first:first+256]):
                projected = ((q-lo)*(lane-5)+(hi-lo)//2)//(hi-lo) if hi > lo else (lane-5)//2
                assert self.pixel(x+10+column, y+22+lane-projected) == CH[ch], (index, ch, column)
            # No trace lies in the first two raster rows. Check every
            # highlighted column independently, including a clipped tail.
            for j in range(256):
                chosen = bool(choices) and start <= first+j < start+width
                assert bool(self.pixel(x+10+j,y+25)) == chosen, (index, ch, j, chosen)
            y += lane+3


def no_minimum(data):
    b = Board(data, limit=True)
    b.capture()
    b.draw()
    assert not b.tap() and not b.detail  # no review during RUN
    b.stop()
    h = b.header()
    assert h[124] == 255 and h[69] == 24
    reads = []
    hook = b.m.hook_add(UC_HOOK_MEM_READ, lambda cpu, access, addr, size, *_: reads.append(size),
                        begin=0x43CD0000, end=0x43DFFFFF)
    # The stock block copy was already translated before this memory hook.
    b.m.ctl_flush_tb()
    assert b.tap() == 2  # no retained minimum, open S1
    assert sum(reads) == 1024  # only the selected pair, no other physical samples
    b.draw()
    assert sum(reads) == 1024  # repaint never rescans or copies a bank
    b.m.hook_del(hook)
    for i in range(24):
        b.inspect(b.source, i)
        assert b.tap(275, 0) == 2+(i+1)%24
    assert b.tap(63, 109) == 25
    assert b.tap(212, 109) == 2
    for x, delta in ((63,1),(64,-1),(211,1),(212,-1)):
        assert b.tap(x, shift=delta) == 2, (x,delta)
    assert b.tap(42, drag=42) == 2
    assert b.tap(212, drag=-175) == 2
    assert b.tap(64) == 0 and not b.detail
    assert b.tap() == 2 and b.tap(211) == 0
    assert b.tap() == 2 and b.tap() == 0
    assert b.header() == h
    for tb in (18, 20, 23, 24, 26, 27, 28):
        b.w(SYS+0x3C, "B", 0)
        b.capture(tb)
        b.stop()
        assert not b.detail and b.tap() == 2
        b.inspect(b.source, 0)
        assert b.tap(0) == len(b.source)+1
        b.inspect(b.source, len(b.source)-1)
    print("All 24 banks, 8 timebases, 512 Q6 pixels per view, clipping, flat banks and hit boundaries OK")


def previous(data):
    b = Board(data)
    b.capture()
    earlier = b.source
    first = b.header()
    pinned = b.preview(3)
    b.wave = lambda i,k,n: fixture(i,k,n,25)
    b.capture()
    b.stop()
    assert b.r(b.page+4, "I") != int.from_bytes(first[4:8], "little")
    assert b.tap() == 1
    b.inspect(earlier, 3, minimum=True, prior=True)
    assert b.tap(0) == 25
    b.inspect(b.source, 23)
    assert b.tap(272) == 1
    for i in range(4):
        assert b.tap(260) == 2+i
    b.inspect(b.source, 3)
    assert b.preview(3) == pinned
    # Reading an unrelated preview must never change the selected pair.
    assert b.preview(2) != pinned
    b.draw()
    b.inspect(b.source, 3)
    h = b.header()
    assert h[4:12] != h[112:120]
    assert b.preview(-1) == pinned and b.preview(3) != pinned
    b.w(SYS+0x3C, "B", 0)
    b.capture()
    b.draw()
    assert not b.r(SELECT,"I") and not b.detail
    print("Earlier minimum, same numbered current bank, pinned packet and restart OK")


def invalid(data):
    b = Board(data, limit=True)
    b.capture()
    b.stop()
    base = b.page
    original = bytes(b.m.mem_read(base, 1980))
    for off, fmt, value in ((4,"I",0), (24,"Q",0), (68,"B",25), (69,"B",0),
                            (69,"B",25), (100,"I",1), (66,"B",0), (1968,"I",0),
                            (1976,"I",1), (1976,"I",0xFFFFFFFF)):
        b.w(base+off, fmt, value)
        b.draw()
        assert b.tap() == 0 and not b.detail, (off, value)
        b.m.mem_write(base, original)
    for off, value in ((130,128), (130,256), (156,65535), (154,65535), (132,65535)):
        b.w(base+off, "H", value)
        b.draw()
        assert b.tap() == 3  # S1 invalid, the first usable bank is S2.
        assert b.tap(10) == 25  # skip S1 in reverse too
        assert not b.tap()
        b.m.mem_write(base, original)
    # The unarmed path can see only one valid segment. Its detail
    # closes anywhere, without offering a next/previous pair of keys.
    b.w(base+69, "B", 1)
    b.draw()
    assert b.tap() == 2
    x, y, *_ = b.detail
    assert b.pixel(x+9, y+12) != CH[1] and b.tap(2) == 0
    b.m.mem_write(base, original)
    gain = b.r(SYS+0x50,"I")
    b.w(SYS+0x50, "I", 2*gain)
    b.draw()
    assert not b.tap()
    print("Bad layout, channel, sequence, rate, count, Q6 bounds, flags, stride and pointer rejected")
    b = Board(data)
    b.capture()
    b.stop()
    base = b.page
    original = bytes(b.m.mem_read(base, 1980))
    for off, fmt, value in ((896,"I",0), (900,"I",0), (904,"I",1),
                            (908,"H",28), (910,"H",257), (914,"H",128), (120,"I",3)):
        b.w(base+off, fmt, value)
        b.draw()
        assert b.tap() == 2
        assert not any(t.startswith("MIN") for t in b.labels)
        assert not b.tap()
        b.m.mem_write(base, original)
    print("Single available bank and fallback from seven invalid retained previews OK")


def one_input(data):
    b = Board(data, channel=1, limit=True)
    b.w(SYS+0x3E, "B", 0)
    b.wave = lambda i,k,n: [32192-q for q in fixture(i,k,n)]
    b.capture()
    b.stop()
    assert b.tap() == 2 and b.detail[3] == 70
    b.inspect(b.source, 0)
    # A pulse longer than the 256-sample window highlights only the
    # visible portion. The displayed duration must cover the entire pulse.
    b.w(SYS+0x3C, "B", 0)
    b.wave = lambda i,k,n: [22000 if 200 <= j < 620 else 6800 for j in range(n)]
    b.capture()
    b.stop()
    assert b.tap() == 2
    b.inspect(b.source, 0)
    print("CH2 only, negative pulse and truncated 420-sample high interval OK")


if __name__ == "__main__":
    image = OUT.read_bytes()
    no_minimum(image)
    previous(image)
    invalid(image)
    one_input(image)
