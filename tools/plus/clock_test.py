"""MS5351M clocks from the installed ISO, including the GPIO bit stream.

No USB device. CLK0/CLK1 are checked by register decoding with rational
numbers. Only the data sheet, crystal frequency and the scope clock
requests are inputs to the oracle.
"""
import argparse
from fractions import Fraction
import random
import struct
from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_PC

from plus.armtest import BASE, GEN, SYS
from plus.dpo_test import SegmentBus
from plus.extend import loadpart, GATE
from plus.paths import OUT, ORIG
from plus.upstream_test import Bench

CRYSTAL, MAX_DEN, ACQ = 25_000_000, 1_048_575, 94_973_751
STATUS, TICK, CLK0, CLK1, G = 0x4005F530, 0x42E68CD8, 0x5F1F0, 0x5F38C, GEN + 0x2EFC
CFG, DATA, PULL = 0x898, 0x8A0, 0x8B0


def decode(regs, channel):
    """MS5351M data sheet 3.3/3.5. Input is a 256-byte register image."""
    def unpack(a):
        u = [regs[j] for j in range(a, a+8)]
        p3 = (u[5] >> 4) * 65536 + u[0]*256 + u[1]
        p2 = (u[5] % 16) * 65536 + u[6]*256 + u[7]
        p1 = (u[2] % 4) * 65536 + u[3]*256 + u[4]
        assert p3 > 0 and p2 < p3 and not u[2] & 128
        return 4 + Fraction(p1*p3+p2, p3*128), p3

    main = 26+channel*8
    output = 42+channel*8
    assert regs[16+channel] == (0x4F, 0x6F)[channel] and not regs[main+2] & 0xFC
    pll, denom = unpack(main)
    divider, integer = unpack(output)
    assert integer == 1 and divider.denominator == 1 and not divider.numerator & 1
    control = regs[output+2]
    assert control & 12 == (12 if divider == 4 else 0)
    r = 2 ** (control >> 4)
    vco = CRYSTAL * pll
    return vco/divider/r, vco, int(divider), r, denom


def verify(registers, ch, target):
    actual, vco, div, r, _ = decode(registers, ch)
    assert div in (4, 6) or 8 <= div <= 1800
    assert 600_000_000 < vco <= 900_000_000 and 1 <= r <= 128
    assert (target > 150_000_000) == (div == 4)
    ratio = Fraction(target * div * r, CRYSTAL)
    best = max(24 + Fraction(1, MAX_DEN), ratio.limit_denominator(MAX_DEN))
    assert abs(ratio - vco/CRYSTAL) == abs(ratio-best), (target, actual, best, vco)
    ppm = abs(float(actual/target-1))*1e6
    assert ppm < 0.034, (target, actual, ppm)
    return ppm


class Planner(SegmentBus):
    """Use actual TB and generator software, replacing only the I2C transfer."""
    def fake(self, pc, fn):
        if pc == 0x4927C:
            fn = self.select
        elif pc == 0x49214:
            fn = lambda v, *_: self.fpga[self.selector].append(v&255)
        if pc not in (CLK0, 0x4D18C, 0x4ED18):
            super().fake(pc, fn)

    def __init__(self, img):
        self.regs, self.history, self.fpga = {}, [], {}
        super().__init__(img)
        self.fake(0x5F014, self.transfer)
        self.fake(0x4EC98, lambda *_: 0)
        self.call(0x3ED28)
        # Keep the FPGA setup including count and prescaler. The upload of
        # individual DAC words is checked separately by gen_signal_test.
        self.m.hook_add(UC_HOOK_CODE, lambda m,*_: m.reg_write(UC_ARM_REG_PC, BASE+0x4EECC),
                        begin=BASE+0x4EE60, end=BASE+0x4EE60)

    def select(self, reg, *_):
        self.selector = reg
        self.fpga[reg] = bytearray()

    def transfer(self, reg, data, n, _):
        assert (reg in (26, 34, 42, 50) and n == 8) or (reg in (16, 17, 177) and n == 1)
        self.history.append(reg)
        for i, v in enumerate(self.m.mem_read(data, n)):
            self.regs[reg+i] = v

    def check(self, ch, hz):
        assert self.history == [26+ch*8, 42+ch*8, 177, 16+ch], self.history
        self.history.clear()
        assert self.regs[177] == (32, 128)[ch]
        assert self.r(STATUS+8+4*ch, "I") == hz and not self.r(STATUS+16+4*ch, "I")
        if not ch:
            assert self.r(SYS+0x5F0, "I") == hz
        return verify(self.regs, ch, hz)


def matrix(img, full):
    t = Planner(img)
    freq = set(range(2500, 4001, 1 if full else 37))
    freq.update((0, 1, 0xFFFFFFFF, 20_000, ACQ, 95_000_000, 100_000_000))
    # Exercise changes of VCO divisor and output post-divider from both sides.
    for d in range(4, 1801, 2 if full else 28):
        for delta in (-1, 0, 1):
            freq.add(900_000_000//d+delta)
    for f in [*(16_000 << i for i in range(7)), 2605, 3500, 3906, 112_500_000,
              125_000_000, 150_000_000, 200_000_000]:
        freq.update(range(f-6, f+7))
    rng = random.Random(5351)
    freq.update(rng.randrange(2605, 200_000_001) for _ in range(5000 if full else 100))
    errors = []
    for ch in (0, 1):
        for f in sorted(freq):
            assert not t.call((CLK0, CLK1)[ch], f)
            target = max(2605, min(200_000_000, f))
            errors.append(t.check(ch, target))
            if ch:
                _, _, divider, r, _ = decode(t.regs, ch)
                assert t.r(0x42E68C68, "I") == target * r * divider
    print(f"MS5351: {len(errors)} direct plans, both PLLs, {errors.count(0.0)} exact, max {max(errors):.6f} ppm")


def paths(img):
    t = Planner(img)
    for mask in (1, 2, 3):
        t.w(SYS+0x3E, "B", mask&1)
        t.w(SYS+0x102, "B", mask>>1)
        for tb in range(12, 43):
            t.w(SYS+0x5F0, "I", 0)
            t.arm(tb)
            t.check(0, ACQ)
            t.arm(tb)
            assert not t.history
    print("MS5351: 93 Y-T paths, 93 unchanged clock skips")

    # Run the DAC update to capture the programmed point count, prescaler
    # and rate independently of the requested waveform.
    gate = t.gate_symbols
    t.w(gate["gen_enabled"], "I", 1)
    t.w(G-4, "H", 10)
    t.w(GEN+0x1F56, "10H", *range(10))
    n = 0
    for kind, limit in enumerate((50,10,5,5,5,5,10,10,3,5,3,5,5,5,3)):
        for f in (1, 2, 3, 10, 125, 999, 17777, 62500, 62501, 1000001, limit*1000000):
            t.w(G-2, "B", kind)
            t.w(G, "4i", f, 1000, 0, 500)
            t.call(0x4CF34)
            t.call(0x4D18C)
            assert t.r(G, "I") == f
            m = t.r(G-6, "H")
            factor = 10 if t.r(G+16, "B") else 1
            assert factor == (10 if f == 1 else 1), (kind, f, m, factor)
            assert 2 <= m <= 2000 and 4000 <= m*f*factor <= 125_000_000
            assert int.from_bytes(t.fpga[0x41], "big") + 2 == m
            assert list(t.fpga[0x3C]) == [int(factor == 10)]
            t.check(1, m*f*factor)
            hz = decode(t.regs, 1)[0]/m/factor
            assert abs(float(hz/f-1))*1e6 < 0.034
            n += 1
    print(f"MS5351: {n} generator settings to FPGA, all 15 native waveforms")


class Pins:
    """Open-drain SCL/SDA slave at 0x60. Decode every edge without
    calling the firmware serializer. Keep unrelated parallel GPIO bits."""
    def __init__(self, t):
        t.fake(0x42D0C, self.delay)
        t.m.mmio_map(0x01C20000, 0x1000, self.read, None, self.write, None)
        self.time, self.last = 0, -1000
        self.cfg, self.output, self.pull = 0x12004433, 0x8000782C, 0x00304001
        self.busy = self.slave = self.stuck = self.absent = False
        self.sda, self.scl = 1, 1
        self.acks = self.nack = self.stretch = self.ready = 0
        self.blocks, self.regs = [], {}

    def delay(self, us, *_):
        self.time += us
        if self.ready and self.time >= self.ready:
            self.ready = 0
            self.update()

    def read(self, m, offset, width, _):
        assert width == 4 and offset in (CFG, DATA, PULL)
        if offset == DATA:
            return self.output | (self.scl << 20) | (self.sda << 21)
        return self.cfg if offset == CFG else self.pull

    def write(self, m, offset, width, val, _):
        assert width == 4 and offset in (CFG, DATA, PULL)
        if offset == CFG:
            assert val & ~0x110000 == 0x12004433, hex(val)
            if self.cfg & (1<<16) and not val & (1<<16) and self.stretch:
                self.ready = self.time+self.stretch
            self.cfg = val
        elif offset == PULL:
            assert val == self.pull
        else:
            assert val == self.output
        self.update()

    def update(self):
        scl = int(not (self.cfg & (1<<16) or self.stuck or self.ready))
        sda = int(not (self.cfg & (1<<20) or self.slave))
        if self.scl and scl and self.sda != sda:
            assert self.time-self.last >= 1
            if sda:
                assert self.busy and self.n == 1
                self.busy = False
                self.blocks.append(bytes(self.values))
            else:
                assert not self.busy
                self.busy = True
                self.values, self.n, self.byte = [], 0, 0
        if not self.scl and scl:
            assert self.time-self.last >= 2
            if self.busy:
                if self.n == 8:
                    assert not self.cfg & (1<<20)
                    assert sda == (self.absent or self.acks == self.nack)
                    if not sda:
                        self.values.append(self.byte)
                        if len(self.values) == 1:
                            assert self.byte == 0xC0
                        if len(self.values) >= 3:
                            self.regs[self.values[1]+len(self.values)-3] = self.byte
                else:
                    self.byte = (self.byte<<1) | sda
                self.n += 1
            self.last = self.time
        if self.scl and not scl:
            assert self.time-self.last >= 1
            if self.busy:
                if self.n == 8:
                    self.acks += 1
                    self.slave = not self.absent and self.acks != self.nack
                elif self.n == 9:
                    self.n = self.byte = 0
                    self.slave = False
            self.last = self.time
        self.scl = scl
        self.sda = int(not (self.cfg & (1<<20) or self.slave))

    def verify(self, ch, target):
        frames = self.blocks[-4:]
        assert all(m[0] == 0xC0 for m in frames)
        assert [len(m) for m in frames] == [10, 10, 3, 3]
        assert [m[1] for m in frames] == [26+8*ch, 42+8*ch, 177, 16+ch]
        assert frames[-2][-1] == (32, 128)[ch]
        assert self.cfg == 0x12004433 and self.scl and self.sda and not self.busy
        return verify(self.regs, ch, target)


def links(img):
    b = Bench(img)
    pin = Pins(b)
    b.call(0x490B8)
    duration = pin.time
    assert pin.acks == 52 and len(pin.blocks) == 8
    verify(pin.regs, 0, 95_000_000)
    pin.verify(1, 10_000_000)
    assert b.r(SYS+0x5F0, "I") == 95_000_000
    print(f"MS5351: both startup clocks, four blocks per PLL, requested delays {duration//2} us/clock")
    for ch in [0, 1]:
        pc = (CLK0, CLK1)[ch]
        for j in range(1, 27):
            pin.nack = pin.acks+j
            assert not b.call(pc, 101_000_000+j)
            assert pin.acks-pin.nack == 26
            pin.verify(ch, 101_000_000+j)
            assert b.r(STATUS+4*ch, "I") == j
        pin.nack = 0
        pin.stretch = 3
        assert not b.call(pc, 77_777_777)
        pin.verify(ch, 77_777_777)
        pin.stretch = 0
        before = pin.time
        pin.stuck = True
        assert b.call(pc, 40_000_000)
        assert b.r(STATUS+16+4*ch, "I") == 1 and not b.r(STATUS+8+4*ch, "I")
        assert pin.time-before < 500 and pin.cfg == 0x12004433
        pin.stuck = False
        assert not b.call(pc, 37_191_000)
        pin.verify(ch, 37_191_000)
        assert not b.r(STATUS+16+4*ch, "I")
    print("MS5351: 52 injected NACKs, PLL-specific resets, stretch and stuck bus with recovery OK")


class Physical(Planner):
    def fake(self, pc, fn):
        if pc not in (0x5F014, 0x42CF0, 0x41918, 0x49F1C):
            super().fake(pc, fn)


def failure(img):
    b = Physical(img)
    pin = Pins(b)
    ready = []
    Bench.fake(b, 0x41918, lambda *_: ready.append(1))
    delays = []
    commits = []
    Bench.fake(b, 0x49F1C, lambda job, *_: commits.append((job, b.gen_dc[-1])))
    Bench.fake(b, 0x42CF0, lambda us, *_: delays.append(us))
    b.w(TICK, "I", 0xFFFFFF80)
    b.w(SYS+0x38, "B", 1)
    b.w(SYS+0x279, "B", 1)
    pin.absent = True
    assert b.call(CLK0, ACQ)
    assert pin.acks == 2 and b.r(SYS+0x5F0, "I") == 0
    assert not b.r(SYS+0x3C, "B")
    for dt in (0, 499, 500, 999):
        b.w(TICK, "I", (0xFFFFFF80+dt) & 0xFFFFFFFF)
        b.call(0x419CC)
        assert not b.r(SYS+0x38, "B") and not b.r(SYS+0x279, "B")
        assert pin.acks == (2 if dt < 500 else 4) and not ready and not delays
    pin.absent = False
    b.w(TICK, "I", (0xFFFFFF80+1000) & 0xFFFFFFFF)
    b.call(0x419CC)
    assert ready == [1] and delays == [5]
    pin.verify(0, ACQ)
    gate = b.gate_symbols
    b.w(gate["gen_enabled"], "I", 1)
    b.w(G-2, "B", 1)
    b.w(G, "4i", 1_000_000, 1200, 370, 500)
    b.call(0x4CF34)
    pin.absent = True
    b.call(0x4D18C)
    assert b.r(gate["gen_enabled"], "I") == 0
    assert b.r(G-6, "H") == 2000 and b.m.mem_read(GEN+0xFB6, 4000) == b"\x00\x20"*2000
    assert b.gen_dc[-1] == 0
    assert commits[-2:] == [(0xB7, 370), (0xB7, 0)]
    assert b.r(G+4, "I") == 1200 and b.r(G+8, "I") == 370
    def status():
        reply = b.request(0x60, 5, 80)
        assert reply[:4] == b"DHC3"
        assert struct.unpack_from("<4I", reply, 64) == tuple(b.r(0x40049FE8+4*i, "I") for i in range(4))
        return struct.unpack_from("<4I", reply, 48)
    assert status() == (4, 2, ACQ, 0)
    b.w(0x40049FE8, "4I", 4, 1, 2, 0x4004)
    assert status() == (4, 2, ACQ, 0)
    b.w(0x40049FE8, "4I", 0, 0, 0, 0)
    pin.absent = False
    b.call(0x4D18C)
    pin.verify(1, 2605)
    assert not b.r(gate["gen_enabled"], "I")
    assert status() == (4, 2, ACQ, 2605)
    print("MS5351: clock loss, blocked ADC, 500 ms retry with rollover, 0 V DAC request, DHC3 OK")


def profile(img):
    for image, new in ((ORIG.read_bytes(), False), (img, True)):
        b = Bench(image)
        delay = steps = 0

        def wait(us, *_):
            nonlocal delay
            delay += us

        def instruction(*_):
            nonlocal steps
            steps += 1

        if new:
            pins = Pins(b)
        else:
            b.m.mem_map(0x01C20000, 4096)
            b.fake(0x42D0C, wait)
        b.call(0x5F1BC)
        b.m.hook_add(UC_HOOK_CODE, instruction)
        b.m.ctl_flush_tb()
        counts = []
        for f in (ACQ, 20_000_000, 125_000_000, 2500, 100_000_000):
            delay = steps = 0
            if new:
                start = pins.time
            b.call(CLK1, f)
            counts.append(steps)
            assert (pins.time-start if new else delay) == (742 if new else 1152)
        print("MS5351 instructions", "T10" if new else "base", counts)
        if new:
            assert max(counts) < min(original)*0.7
        else:
            original = counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--matrix", action="store_true")
    args = parser.parse_args()
    image = OUT.read_bytes()
    matrix(image, args.matrix)
    links(image)
    failure(image)
    paths(image)
    profile(image)
