"""Two-point system calibration with a synthetic front end and virtual SPI.

No real flash access. Run both the 0.2.7 and candidate instruction streams.
Independently recover every table from the model's raw bytes using fractions.
"""
import random
import struct
from fractions import Fraction

from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_SP

from plus.armtest import SYS, TOUCH, SP, BASE, RET
from plus.csi_test import Analog
from plus.paths import OUT, ORIG
from plus.pc_capture_test import Scope

CAL = 0x42E53A0C
FLASH = 0x1FB000
TABLE_BYTES = 6720


class Cal(Scope):
    def __init__(self, img, inverse=0, fault=None):
        super().__init__(img)
        self.w(SYS+0x3C, "B", 0)
        self.w(SYS+0x1B2, "B", inverse)
        self.inverse, self.fault = inverse, fault
        self.log, self.saves, self.post = [], [], []
        self.volts, self.dac, self.raw = {}, {}, {}
        self.count = self.reads = 0
        self.original = random.Random(551).randbytes(6800)
        self.m.mem_write(CAL, self.original)
        self.flash = bytearray(random.Random(661).randbytes(0x5000))
        self.base = bytes(self.flash)
        for pc in (0x4AA94, 0x4ABCC, 0x4AA24, 0x3FA10, 0x3F948):
            self.fake(pc, lambda *_: 0)
        self.fake(0x3E708, self.apply)
        self.fake(0x419CC, self.frame)
        self.fake(0x3F9D0, self.ready)
        self.fake(0x40638, self.sample)
        self.fake(0x43620, self.read_flash)
        self.fake(0x43874, self.write_flash)

    def read_flash(self, dev, addr, ptr, size):
        assert dev == 0 and FLASH <= addr <= 0x200000-size
        self.reads += 1
        if self.fault == ("read", self.reads):
            return 1
        offset = addr-FLASH
        self.m.mem_write(ptr, bytes(self.flash[offset:offset+size]))
        return 0

    def write_flash(self, dev, addr, ptr, size):
        assert dev == 0 and FLASH <= addr <= 0x200000-size
        self.saves.append((addr, size))
        a = addr-FLASH
        self.flash[a:a+size] = self.m.mem_read(ptr, size)
        if self.fault == ("write", len(self.saves)):
            self.flash[a+size-1] ^= 0x80

    def apply(self, *_):
        self.row = self.r(SYS+0x41, "B")
        self.tb = self.r(SYS+0x588, "B")
        self.dual = self.r(SYS+0x102, "B")
        self.level = self.r(SYS+0x60, "I")
        self.log.append((self.row, self.tb, self.dual, self.level, self.r(SYS+0x3A, "B")))

    def ready(self, *_):
        if self.fault == "wait":
            self.w(0x42E68CD8, "I", (self.r(0x42E68CD8, "I")+2) & 0xFFFFFFFF)
        else:
            self.w(SYS+0x38, "B", 1)

    def frame(self, *_):
        post = self.level in (170, 30)
        if post:
            self.post.append((self.row, self.level))
        lost = self.fault == "prepare" or self.fault == ("mux", len(self.post))
        self.w(SYS+0x38, "B", int(not lost))
        for k in (0, 1):
            # Leave plausible stale data in place on an incomplete transfer.
            error = post and self.fault == ("channel", k)
            self.w(SYS+0xB34+28*k, "I", self.level + 3*error)

    def sample(self, i, addr, *_):
        self.count += 1
        assert addr == 0x429D3AB4 and self.r(SYS+0x640, "H") == 2020
        if self.fault == ("lane", self.count):
            return 0
        dac = self.r(SYS+0x3A, "B") == 1
        if dac:
            k = self.r(SYS+0x100, "B")-1
            x = self.r(SYS+(0x108 if k else 0x44), "H")
            v = (10000-x if self.inverse else x)/20 + (k*2-1)*11
            if self.fault == "constant":
                v = 250
        else:
            k = int(i >= 4 and self.dual)
            v = self.level
            if self.fault == "flat" and i == 7 and self.dual:
                v = 250
        gain = self.r(SYS+0x1C4+k*80+self.row*4, "I")//10
        raw = round(100*v/gain)+(i % 3)-1+20
        raw = max(0, min(255, raw))
        self.m.mem_write(addr, bytes([raw])*2000)
        if dac:
            if v < 100 or v > 400:
                self.dac[self.row, k, int(v > 250)] = x
            self.volts[self.row, k, x, i] = raw
        else:
            self.raw[self.dual, self.tb, i, self.level] = raw
        return 1

    def calibrate(self):
        self.m.reg_write(UC_ARM_REG_R0, 0)
        self.m.reg_write(UC_ARM_REG_SP, SP)
        self.m.reg_write(UC_ARM_REG_LR, RET)
        self.m.emu_start(BASE+0x4C6B4, RET, timeout=30000000)
        assert self.m.reg_read(UC_ARM_REG_PC) == RET and self.m.reg_read(UC_ARM_REG_SP) == SP
        assert self.r(TOUCH+22, "B") == 1
        return self.m.reg_read(UC_ARM_REG_R0)

    def reference(self):
        coefficients = [0]*1680
        for k in (0, 1):
            for r in range(13):
                j = min(r, 11)
                q = self.r(SYS+0x1C4+80*k+4*j, "I")//10
                x, y = [self.dac[j, k, side] for side in (0, 1)]
                a, b = [sum(q*max(0, self.volts[j, k, u, i]-20) for i in range(8))//8 for u in (x, y)]
                gain = int(Fraction(100000*(y-x), b-a))
                bias = x*1000 - int(Fraction(gain*a, 100))
                coefficients[20*k+r] = gain
                coefficients[40+20*k+r] = bias
        for dual in (0, 1):
            for i in range(8):
                k = int(dual and i >= 4)
                q = self.r(SYS+0x1C4+80*k+4*6, "I")//10
                for tb in range(11, 32):
                    a, b = [max(0, self.raw[dual, tb, i, v]-20)*q for v in (50, 450)]
                    gain = int(Fraction(400*4096*100, b-a))
                    bias = int(Fraction(450*4096*100-gain*b, 100))
                    idx = 80+dual*800+50*i+tb-11
                    coefficients[idx], coefficients[idx+400] = gain, bias
        return struct.pack("<1680i", *coefficients)

    def picks(self):
        for dual in (0, 1):
            for tb in (0, 10, 11, 12, 20, 30, 31, 32, 42, 255):
                self.w(SYS+0x100, "B", 1-dual)
                self.w(SYS+0x588, "B", tb)
                self.call(0x4C544)
                for k, row in enumerate((7, 3)):
                    for table, active in ((80, 0), (240, 8)):
                        assert self.r(CAL+active+4*k, "i") == self.r(CAL+table+80*k+4*row, "i")
                for i in range(8):
                    offset = 400+3200*dual+200*i+4*max(0, min(20, tb-11))
                    assert self.r(CAL+16+4*i, "i") == self.r(CAL+offset, "i")
                    assert self.r(CAL+48+4*i, "i") == self.r(CAL+offset+1600, "i")


def paired(image):
    for inverse in (0, 1):
        a, b = Cal(ORIG.read_bytes(), inverse), Cal(image, inverse)
        assert a.calibrate() == b.calibrate() == 1
        assert a.log == b.log and a.post == b.post == [(r, x) for r in range(11) for x in (170, 30)]
        assert a.count == b.count == 2208 and a.dac == b.dac and a.raw == b.raw
        expect = b.reference()
        assert a.m.mem_read(CAL+80, TABLE_BYTES) == b.m.mem_read(CAL+80, TABLE_BYTES) == expect
        assert a.flash[:TABLE_BYTES] == b.flash[:TABLE_BYTES]
        assert a.flash[TABLE_BYTES:] != a.base[TABLE_BYTES:]
        assert b.flash[TABLE_BYTES:] == b.base[TABLE_BYTES:]
        assert a.saves == [(FLASH, 20480)] and b.saves == [(FLASH, 4096), (FLASH+4096, 4096)]
        # Repeated validation must not wear out two more sectors.
        b.saves.clear()
        assert b.call(0x44680) == 1 and not b.saves
        # The original decoder must restore every coefficient, without
        # a dependency on the unused RAM tail of the serializer.
        b.m.mem_write(CAL+80, b"\x7e"*TABLE_BYTES)
        b.call(0x446B4)
        assert b.m.mem_read(CAL+80, TABLE_BYTES) == expect
        b.picks()
        b.flash[6500] ^= 8
        assert b.call(0x44680) == 1 and b.saves == [(FLASH+4096, 4096)]
        assert a.flash[:TABLE_BYTES] == b.flash[:TABLE_BYTES]
    print("System calibration: 2 DAC directions, 4416 raw transfers, 3360 rational coefficients, 40 lookups OK")
    print("Serialized bytes match the original. 2 / 0 / 1 virtual SPI sector writes and preserved tail OK")


def aborts(image):
    for fault in ("prepare", "wait", "flat", "constant", ("lane", 1), ("lane", 91), ("lane", 2208),
                  ("mux", 1), ("mux", 22), ("channel", 0), ("channel", 1), ("read", 1),
                  ("read", 2), ("read", 3), ("write", 1), ("write", 2), "range", "rows", "address"):
        b = Cal(image, fault=fault)
        if fault == "range":
            b.w(SYS+0x1B9, "BB", 21, 21)
        elif fault == "rows":
            b.w(SYS+0x6EC, "BB", 0, 50)
        elif fault == "address":
            b.w(SYS+0x7E0, "I", 0)
        expected = 0xFFFFFFFF if fault == ("channel", 0) else 0xFFFFFFFE if fault == ("channel", 1) else 0
        assert b.calibrate() == expected, fault
        assert b.m.mem_read(CAL, 6800) == b.original, fault
        written = {("read", 2): 1, ("read", 3): 2, ("write", 1): 1, ("write", 2): 2}.get(fault, 0)
        assert len(b.saves) == written, fault
        if not written:
            assert b.flash == b.base
    print("19 failures: trigger, capture, equal references, mux, table bounds, readback and RAM rollback OK")

class Physical(Analog):
    """Use the original trigger, CSI, DMA address and IRQ for calibration."""

    def sample(self, *_):
        # The factory trigger uses a different capture origin.
        pass

    def raw(self, *_):
        pass

    def high(self, m, *_):
        addr = self.port[0x50]*4
        i = self.regs[0x1F]
        self.banks.append(i)
        if len(self.banks) == self.drop:
            m.reg_write(UC_ARM_REG_PC, m.reg_read(UC_ARM_REG_LR))
            return
        if addr == 0x429D3AB4:
            assert self.r(SYS+0x640, "H") == 2020
            k = int(i >= 4 and self.r(SYS+0x102, "B"))
            if self.r(SYS+0x3A, "B"):
                k = self.r(SYS+0x100, "B")-1
                v = self.r(SYS+(0x108 if k else 0x44), "H")/20+(k*2-1)*11
            else:
                v = self.r(SYS+0x60, "I")
            row = self.r(SYS+0x41+196*k, "B")
            q = self.r(SYS+0x1C4+80*k+4*row, "I")//10
            value = round(v*100/q)+20
            self.points += 1
            m.mem_write(addr, bytes([min(255, max(0, value))])*2000)
        else:
            assert addr == 0x42DF76D4+8500*i
            n = self.r(SYS+0x640, "H")
            m.mem_write(addr, bytes([110])*(n+6))
        self.port[0x74] = 3
        self.port[8] = 0
        m.reg_write(UC_ARM_REG_PC, BASE+0x65EB0)

    def check(self, offset, drop):
        self.points, self.drop = 0, drop
        self.flags = [1]*5000
        self.w(SYS+0x6EC, "BB", 12, 13)
        self.m.reg_write(UC_ARM_REG_R0, 0)
        self.m.reg_write(UC_ARM_REG_SP, SP)
        self.m.reg_write(UC_ARM_REG_LR, RET)
        self.m.emu_start(BASE+offset, RET, timeout=16000000)
        assert self.m.reg_read(UC_ARM_REG_PC) == RET and self.m.reg_read(UC_ARM_REG_SP) == SP
        if offset == 0x4F5E4:
            assert self.m.mem_read(0x42E68AE0+0x18, 9) == bytes(9)
        else:
            assert self.m.reg_read(UC_ARM_REG_R0) == int(not drop)
        assert not self.port[8]
        if drop:
            assert len(self.banks) == drop and sum(self.health()[:8]) == 1
        else:
            assert self.points == (128 if offset == 0x4BFC8 else 64)


def transfers(image):
    for offset in (0x4BFC8, 0x4B0A0):
        for drop in (0, 2, 33, 52):
            Physical(image).check(offset, drop)
    for drop in (1, 23):
        Physical(image).check(0x4F5E4, drop)
    print("System calibration / ADC POST: 10 paths from real trigger code to simulated CSI including interruptions OK")


if __name__ == "__main__":
    img = OUT.read_bytes()
    paired(img)
    aborts(img)
    transfers(img)
