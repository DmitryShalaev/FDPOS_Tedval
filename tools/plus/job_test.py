"""Run the setting transport to the actual FPGA byte primitives.

The model supplies only the ordinary CH, trigger and generator request/
response latches. It does not simulate or patch the board identity check.
"""
import struct
from collections import Counter

from plus.armtest import SYS
from plus.extend import loadpart, GATE
from plus.paths import OUT, ORIG
from plus.upstream_test import Bench

TICK = 0x42E68CD8
STATE = 0x40049FE8
VALID = 0x42E62C2C + 0x7F8
CACHE = 0x42E62C2C + 0x3FC
UPDATE, COMMIT, SEND = 0x49EC4, 0x49F1C, 0x4A0B0
GROUPS = {0xB5:(8, 10, 12), 0xB6:(9, 11, 13), 0xB7:(20, 21, 22, 23, 24),
          0xB8:(14, 15, 16, 17, 18, 19), **{0xB9+i:(25+i,) for i in range(11)}}


class Peripheral(Bench):
    def __init__(self, img):
        super().__init__(img)
        self.w(TICK, "I", 0xFFFFFF80)
        self.history, self.wire, self.active = [], [], {}
        self.values, self.delays = {}, []
        self.after = self.frames = 0
        self.fault, self.position, self.ignore = 0, 0, set()
        self.response = 0
        self.freeze = False
        self.samples = False
        self.started = False
        self.errors = Counter()
        self.stalls = (1, 2)
        self.fake(0x4927C, self.select)
        self.fake(0x49214, self.write)
        self.fake(0x491B8, self.read)
        self.fake(0x42CF0, lambda v,*_: self.delays.append(v))
        self.fake(0x41918, self.acquire)
        self.call(0x49F44)

    def time(self, t):
        self.w(TICK, "I", (0xFFFFFF80+t)&0xFFFFFFFF)

    def diag(self):
        return struct.unpack("<6I", self.m.mem_read(STATE, 24))

    def acquire(self, *_):
        self.frames += 1
        self.w(SYS+0x38, "B", 1)

    def select(self, reg, *_):
        self.reg = reg
        self.word = self.n = 0

    def write(self, byte, *_):
        assert 0 <= byte <= 255
        a = self.reg
        assert a in (0x68, 0x69, 0x6A, 0x6B) or self.samples
        self.n += 1
        self.word = 256*self.word + byte
        self.wire.append((a, byte))
        if a == 0x69 and self.n == 2:
            self.timing = self.word
        elif a == 0x6A:
            self.index = byte
        elif a == 0x6B and self.n == 4:
            self.data = self.word
        elif a == 0x68:
            assert self.started != bool(byte)
            self.started = bool(byte)
            if self.started:
                assert 8 <= self.index <= 35 or self.index in GROUPS
                self.history.append((self.index, self.data, self.timing))
                self.busy = list(self.stalls)
                self.bad = self.fault if self.index in self.ignore else 0
                self.position = self.polls = 0
                if self.bad:
                    self.errors[self.bad] += 1
                    if self.after and self.errors[self.bad] == self.after:
                        self.ignore.clear()

    def read(self, *_):
        a = self.reg
        if a in (0x64, 0x65):
            assert (a == 0x64) == self.started
            self.polls += 1
            if self.bad == a:
                if not self.freeze:
                    self.w(TICK, "I", (self.r(TICK, "I")+1)&0xFFFFFFFF)
                return 0xFE
            i = a-0x64
            self.busy[i] -= 1
            return 0xFF if self.busy[i] < 0 else 0xFE
        if a == 0x68:
            return self.index ^ int(self.bad == 0x68)
        if a == 0x67:
            return 0xFE if self.bad == 0x67 else 0xFF
        assert a == 0x66 and not self.bad and self.position < 4
        self.position += 1
        if self.position == 4:
            if self.index in GROUPS:
                assert not self.data
                for i in GROUPS[self.index]:
                    if i in self.values:
                        self.active[i] = self.values[i]
            else:
                self.values[self.index] = self.data
        return self.response >> (32-self.position*8) & 255

    def apply(self, group, seed=0):
        result = {}
        for i in GROUPS[group]:
            n = 1 if i >= 25 else 2 if i == 16 else 4
            word = (0xF0324100 + seed + i) & ((1 << (n*8))-1)
            self.call(UPDATE, i, n, word if n == 4 else 0xCDCDCDCD, word if n != 4 else 0xADAD)
            result[i] = word
        self.call(COMMIT, group)
        return result


def confirmed(image):
    ref = Peripheral(ORIG.read_bytes())
    b = Peripheral(image)
    for result in (0xA1F02CF9, 0):
        for t in (b, ref):
            t.response = result
            assert t.call(SEND, 20, 0xFEDCBAEF) == result
            assert t.history[-1] == (20, 0xFEDCBAEF, 2000)
            assert t.wire[-9:] == [(0x69,7), (0x69,208), (0x6A,20), (0x6B,254),
                                  (0x6B,220), (0x6B,186), (0x6B,239), (0x68,1), (0x68,0)]
    for mark, indices in GROUPS.items():
        for seed in (0, 1, 128, 65535):
            for t in (b, ref):
                expected = t.apply(mark, seed)
                last = len(t.history)
                assert [h[0] for h in t.history[-len(indices)-1:]] == [*indices, mark]
                t.apply(mark, seed)
                assert len(t.history) == last
                assert all(t.active[i] == v for i, v in expected.items())
                assert all(t.r(VALID+i, "B") and t.r(CACHE+i*4, "I") == v for i,v in expected.items())
            assert b.wire == ref.wire
    assert b.diag() == (0,)*6
    for bad in (0x67, 0x68):
        for t in (b, ref):
            t.fault, t.ignore, t.after = bad, {18}, 3
            n = len(t.history)
            t.apply(0xB8, bad)
            assert [v for i, _, v in t.history[n:] if i == 18] == list(range(2000 if bad == 0x67 else 2300,
                2400 if bad == 0x67 else 2700, 100))
        assert b.wire == ref.wire
    assert b.diag() == (0,)*6
    print("FPGA jobs: all 15 groups, cache, valid zero, bytes and adaptive retries match original")


def failures(image):
    cases = 0
    for mark, indices in GROUPS.items():
        for bad in (0x64, 0x65, 0x67, 0x68):
            for target in (*indices, mark):
                b = Peripheral(image)
                b.fault, b.ignore = bad, {target}
                values = b.apply(mark)
                cases += 1
                active = 1 << (mark-0xB5)
                assert b.diag()[:5] == (1, int(bad==0x64), int(bad==0x65), active, 0)
                assert not b.started and not b.active
                assert not any(b.r(VALID+i, "B") for i in indices)
                assert b.errors[bad] == (1 if bad < 0x67 else 14)
                n = len(b.history)
                b.ignore.clear()
                if mark == 0xB7:
                    # No spontaneous GEN retry on scope repaint.
                    b.time(500)
                    b.call(0x419CC)
                    assert len(b.history) == n and b.frames == 1
                    b.apply(mark)
                else:
                    at = b.diag()[5]
                    b.w(SYS+0x38, "B", 1)
                    b.w(SYS+0x279, "B", 1)
                    for delay in (0, 249, 250):
                        b.w(TICK, "I", (at+delay)&0xFFFFFFFF)
                        b.call(0x419CC)
                        assert not b.frames and not b.r(SYS+0x38, "B") and not b.r(SYS+0x279, "B")
                        if delay < 250:
                            assert len(b.history) == n
                        else:
                            assert b.delays == ([60] if mark < 0xB7 else [])
                    b.call(0x419CC)
                    assert b.frames == 1
                assert b.diag()[3:5] == (0, 0)
                assert [v[0] for v in b.history[n:]] == [*indices, mark]
                assert b.active == values
                old = len(b.history)
                b.apply(mark)
                assert len(b.history) == old
    print(f"FPGA jobs: {cases} missing accept / ready, wrong echo, invalid response, retry and frame fence OK")


def frozen(image):
    b = Peripheral(image)
    b.freeze = True
    b.ignore = {0xB5, 0xB6}
    b.fault = 0x64
    b.apply(0xB5)
    assert b.polls == 32768
    b.fault = 0x65
    b.apply(0xB6)
    assert b.polls == 32770
    assert b.diag()[:5] == (2,1,1,3,0) and not b.started
    b.ignore.clear()
    b.time(250)
    b.call(0x419CC)
    assert b.diag()[3] == 2 and not b.frames
    b.call(0x419CC)
    assert b.diag()[3] == 0 and not b.frames
    b.call(0x419CC)
    assert b.frames == 1
    print("FPGA jobs: stopped IRQ clock bounded, two failed groups and ordered recovery OK")


def neutral(image):
    # No test stimulus may remain requested on a failed internal GEN job.
    for target in (*GROUPS[0xB7], 0xB7):
        b = Peripheral(image)
        b.samples = True
        b.fake(0x5F38C, lambda *_: 0)
        b.fake(0x4EC98, lambda *_: 0)
        b.call(0x3E738)
        b.call(0x3ED28)
        _, gate = loadpart("gate", GATE)
        b.w(gate["gen_enabled"], "I", 1)
        g = 0x42E42880
        b.w(g-2, "B", 0)
        b.w(g, "4i", 1_000_000, 1200, 375, 500)
        b.fault, b.ignore, b.after = 0x64, {target}, 1
        b.call(0x4D18C)
        assert not b.r(gate["gen_enabled"], "I")
        assert b.diag()[:5] == (1,1,0,0,0)
        assert b.history[-2][0:2] == (20, 0) and b.history[-1][0:2] == (0xB7, 0)
        assert b.active[20] == 0
        assert bytes(v for a,v in b.wire if a == 0x40) == b"\x20\x00"*2000
    print("FPGA jobs: six failed GEN settings, neutral table, cleared DC and explicit apply OK")


if __name__ == "__main__":
    img = OUT.read_bytes()
    confirmed(img)
    failures(img)
    frozen(img)
    neutral(img)
