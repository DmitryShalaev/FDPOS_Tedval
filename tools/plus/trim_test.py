"""Independent per-lane crossing sums, trim failure and persistence checks."""

from fractions import Fraction
import math
import random
import struct

from plus.armtest import SYS
from plus.paths import OUT, ORIG
from plus.pc_capture_test import Scope

FLAGS = 0x42E68AE0
TRIM = 0x1EB000


def reference(records, n):
    bins = [[] for _ in range(n)]
    for v in records:
        for i, (a, b) in enumerate(zip(v[50:-50], v[51:-49]), 50):
            if (a-16000)*(b-16000) < 0:
                bins[i % n].append(abs(b-a))
    steps = [Fraction(sum(points), len(points)) for points in bins]
    return [3600*k//n - int(3600*sum(steps[:k])/sum(steps)) for k in range(n)]


class Phase(Scope):
    def __init__(self, img, source="sine", freq=.0817):
        super().__init__(img)
        for pc in (0x3E708, 0x3F948, 0x49094, 0x3FA10, 0x3FAB8, 0x405E0, 0x63CB0):
            self.fake(pc, lambda *_: 0)
        for pc in (0x406DC, 0x406FC, 0x4071C):
            self.fake(pc, lambda *_: int(self.source != "broken"))
        self.fake(0x3FCC0, self.ready)
        self.fake(0x3F9D0, self.ready)
        for pc in (0x408FC, 0x40A5C, 0x40B20):
            self.fake(pc, self.write)
        self.fake(0x4D18C, self.gen)
        self.fake(0x43874, self.store)
        self.fake(0x43620, self.load)
        self.source, self.freq = source, freq
        self.i, self.records = 0, [[], []]
        self.flash = random.Random(217).randbytes(4096)
        self.initial, self.written, self.programs = self.flash, [], 0
        self.n = 8

    def gen(self, *_):
        self.programs += 1

    def store(self, unit, addr, ptr, size):
        assert not unit and addr == TRIM and size == 4096
        self.written.append(addr)
        self.flash = bytes(self.m.mem_read(ptr, size))
        if self.source == "spi":
            self.flash = bytes(4096)

    def load(self, unit, addr, ptr, size):
        assert not unit and addr == TRIM and size in (64, 4096)
        self.m.mem_write(ptr, self.flash[:size])
        return int(self.source == "read")

    def ready(self, *_):
        self.w(SYS+0x38, "B", 1)

    def write(self, addr, k, n, *_):
        assert n == 5000 and addr == 0x42C62AF4 + k*102000
        x = range(n*self.n)
        j = self.i
        self.i += 1
        if self.source in ("flat", "equal") or (self.source == "missing" and k):
            v = [17000 if self.source == "flat" else 16000]*len(x)
        elif self.source == "alternate":
            v = [12000 if i % 2 else 20000 for i in x]
        elif self.source == "sparse":
            v = [17000 if i < 270 or i > 1000 else 13000 for i in x]
        else:
            f = self.freq
            skew = (1, -3, 5, -12, 9, 2, 8, -8)
            v = [16000+round(11111*math.sin(1+j*.73+2*math.pi*(i+skew[i % self.n]*.001)*f))
                 for i in x]
        self.records[k].append(v)
        self.m.mem_write(addr, struct.pack(f"<{len(x)}H", *v))

    def phase(self, n):
        self.n = n
        addr = 0x43B34000
        self.m.mem_write(addr, b"\x33"*64)
        r = self.call(0x64E0C if n == 8 else 0x6529C, addr, addr+16)
        return r, list(struct.unpack("<8i", self.m.mem_read(addr, 32)))


def phase_tests(img):
    for n in (4, 8):
        old = Phase(ORIG.read_bytes(), "flat").phase(n)[1]
        assert old == [3600*(i % n)//n for i in range(8)]
        for fault in ("flat", "equal", "sparse", "broken") + (("missing",) if n == 4 else ()):
            assert Phase(img, fault).phase(n)[0] == 0
        for f in (.04987, .0817, .1031, .12332, .22151):
            b = Phase(img, freq=f)
            ok, values = b.phase(n)
            assert ok and values == [x for rec in b.records if rec for x in reference(rec, n)]
        assert Phase(img, "alternate").phase(n) == (1, [0]*8)
        b = Phase(img, "flat")
        b.n = n
        assert b.call(0x6453C if n == 8 else 0x647F4, 11, 0 if n == 8 else 4, 1) == 0
    print("Trim: rational 4+4 and 8 phase steps, 10 sine cases, equal intervals, missing lanes and interrupted banks OK")


def persistence(img):
    for fault in ("flat", "read", "spi", None):
        b = Phase(img, fault)
        if fault != "flat":
            # Use explicit synthetic pass signals to isolate the store.
            for pc in (0x64C28, 0x64CF0):
                b.fake(pc, lambda *_: 1)
        previous = bytes(range(72))
        b.m.mem_write(SYS+0x67C, previous)
        b.call(0x64DC0)
        assert b.programs == (5 if fault == "flat" else 1)
        assert b.r(FLAGS+0x45, "B") == int(not fault)
        if fault:
            assert b.m.mem_read(SYS+0x67C, 72) == previous
            assert bool(b.written) == (fault == "spi")
        else:
            assert b.written == [TRIM]
            assert b.flash[64:] == b.initial[64:]
            expected = bytes(b.m.mem_read(SYS+0x684, 64))
            assert expected == b.flash[:64]
            assert b.call(0x439D8) == 1 and b.written == [TRIM]
            b.m.mem_write(SYS+0x684, b"\x35"*64)
            assert b.call(0x43A0C) == 1 and b.m.mem_read(SYS+0x684, 64) == expected
            b.flash = b"\xff"*4096
            assert b.call(0x43A0C) == 0 and b.m.mem_read(SYS+0x684, 64) == expected
    print("Trim: 64-byte format, preserved sector tail, readback, rollback and final generator command OK")


if __name__ == "__main__":
    image = OUT.read_bytes()
    phase_tests(image)
    persistence(image)
