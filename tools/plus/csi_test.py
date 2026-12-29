"""Exercise the V3s CSI driver from register writes to the paired ADC buffers.

A byte-producing model supplies the pins and an emulated CSI register page.
The image programs the line geometry, chooses the lane, programs the DMA
address, arms, executes the IRQ handler, calibrates, interleaves, filters and
publishes the data. This does not model cache coherence, bus contention or
the electrical setup/hold times of the physical parallel bus.
"""
import argparse
import struct

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP

from plus.adc_test import RAW, SIZE, CAL, calibration, configure
from plus.armtest import BASE, SP, SYS, RET
from plus.dpo_test import CH
from plus.events_test import Capture, FRAME, example
from plus.paths import OUT

CSI = 0x10000000  # virtual MMIO base, not an address used on the device
FAULTS = 0x43BE0FC0
CONTROLS = [("switch", 1), ("stop", 0), ("capture", 1), ("high", 0)]
RESTORE = [("start", 0), ("switch", 0)]
NORMAL = CONTROLS + [("ack", 2), ("low", 0)] + RESTORE
ABORT = CONTROLS + [("low", 0), ("capture", 0), ("ack", 2)] + RESTORE
GAIN = [3873+47*i for i in range(8)]
OFFSET = [1369*i-3803 for i in range(8)]


def lanes(tb, mask, k):
    # Time order of channels in the physical, unfiltered Q6 stream.
    if mask == 3:
        return [4*k+i for i in (1, 0, 3, 2)]
    if tb < 22:
        return [5, 1, 4, 0, 7, 3, 6, 2]
    if tb == 22:
        return [1, 5, 4, 0, 7, 3, 6, 2]
    return [1, 5, 4, 0, 3, 7, 6, 2]


def sequence(i, record):
    return bytes((29*j + 31*i + 19*record + 79) % 256 for j in range(256))


class Analog(Capture):
    def fake(self, pc, fn):
        if pc not in (0x63F04, 0x405E0):
            super().fake(pc, fn)

    def __init__(self, img, data=None):
        super().__init__(img, data)
        self.port = {}
        self.log = []
        self.banks = []
        self.drop = self.slow = -1
        self.w(0x42E68C50, "I", CSI)
        self.m.mmio_map(CSI, 0x1000, self.read, None, self.write, None)
        for pc, op in [(0x49094, "switch"), (0x42C40, "stop"), (0x3FA04, "low"), (0x42C1C, "start")]:
            self.fake(pc, lambda a,b,c,d,op=op: self.log.append((op, a if op != "low" else 0)))
        self.m.hook_add(UC_HOOK_CODE, self.high, begin=BASE+0x3F9F8, end=BASE+0x3F9F8)
        self.m.hook_add(UC_HOOK_CODE, self.raw, begin=BASE+0x4168C, end=BASE+0x4168C)
        self.w(CAL, "16i", *GAIN, *OFFSET)
        self.lut = {}
        for k in (0, 1):
            for i in range(8):
                params = (2000-119*k, GAIN[i], OFFSET[i], 20, 250, 32, 6, 64, 503)
                self.lut[k, i] = calibration(*params)
                configure(self, 7, k, *params)
        self.checked = 0

    def read(self, m, offset, size, data):
        assert size == 4
        return self.port.get(offset, 0)

    def write(self, m, offset, size, value, data):
        assert size == 4
        if offset == 0x74:
            self.port[offset] = self.port.get(offset, 0) & ~value
            self.log.append(("ack", value))
        else:
            self.port[offset] = value
            if offset == 8: self.log.append(("capture", value))

    def receive_byte(self, *args):
        if self.reg == 11:
            return 1
        return super().receive_byte(*args)

    def high(self, m, *_):
        self.log.append(("high", 0))
        i = self.regs[0x1F]
        assert self.port[0x50]*4 == RAW + i*SIZE and self.port[8] == 1
        n = self.r(SYS+0x640,"H")
        assert self.regs[34] == 20 + 2*(3+n)
        self.banks.append(i)
        if len(self.banks) == self.drop:
            m.reg_write(UC_ARM_REG_PC, m.reg_read(UC_ARM_REG_LR))
            return
        assert self.port[0x44] & 0xFF0000 == 0  # RAW8
        assert self.port[0x80] == (n+6) << 16 and self.port[0x84] == 1 << 16
        assert self.port[0x88] == n+6 and self.r(0x42E180C4, "I") == n+6
        payload = self.payload(i, (len(self.banks)-1)//8, n)
        m.mem_write(RAW+i*SIZE, bytes(3)+payload+b'\xff'*3)
        self.port[0x74] = 3
        self.port[8] = 0
        m.reg_write(UC_ARM_REG_PC, m.reg_read(UC_ARM_REG_LR) if len(self.banks)==self.slow else BASE+0x65EB0)

    def payload(self, i, record, n):
        return (sequence(i, record)*((n+255)//256))[:n]

    def inject(self, *_):
        pass

    def raw(self, *_):
        rec = len(self.starts)-1
        n = self.r(SYS+0x640, "H")
        for k in (0, 1):
            if not self.mask & (1 << k):
                continue
            order = lanes(self.tb, self.mask, k)
            raw = n * len(order)
            assert raw == self.r(SYS+0x7BC, "I")
            # Derive the entire interleaved record from the simulated pins
            # and rational calibration. Never use the firmware's lane map.
            cycle = [[self.lut[k, i][x] for x in sequence(i, rec)] for i in order]
            interleaved = [x for group in zip(*cycle) for x in group]
            sample = struct.pack(f"<{len(interleaved)}H", *interleaved)
            expected = (sample*((n+255)//256))[:raw*2]
            ptr = self.r(SYS+0x7B4+4*k, "I")
            assert self.m.mem_read(ptr, 2*raw) == expected, (self.tb, self.mask, rec, k)
            self.checked += raw

    def health(self):
        h = self.request(0x60, 5, 40)
        assert h[:4] == b"DHC1"
        return list(struct.unpack_from("<9I", h, 4))

    def run_test(self, tb=12, mask=3, mode=2, *, drop=0, slow=0, roll=False):
        self.starts, self.results, self.source, self.banks, self.log = [], [], [], [], []
        self.mask, self.tb, self.drop, self.slow = mask, tb, drop, slow
        self.w(SYS+0x2A9, "B", 33 if roll else 43)
        for off, value in [(0x3E, mask & 1), (0x102, mask >> 1), (0x27C, int(mask == 2)), (0x27A, mode)]:
            self.w(SYS+off, "B", value)
        self.arm(tb)
        assert bool(self.r(SYS+0x28, "B")) == roll
        self.blocks = self.r(SYS+0x550, "H")
        self.flags = [1]*self.blocks
        self.w(SYS+0x86E, "HHBB", 1, 1, 0, 0)
        self.w(SYS+0x70E, "B", 1)  # previous IRQ must not complete a new lane
        before = self.r(FRAME, "I")
        depth = self.r(SYS + 0x586, "H")
        self.m.reg_write(UC_ARM_REG_R0, 0)
        self.m.reg_write(UC_ARM_REG_SP, SP)
        self.m.reg_write(UC_ARM_REG_LR, RET)
        self.m.emu_start(self.gate_symbols['sample_scope'], RET, timeout=16000000)
        assert self.m.reg_read(UC_ARM_REG_PC) == RET and self.m.reg_read(UC_ARM_REG_SP) == SP
        assert self.log == NORMAL*(len(self.banks)-bool(drop)) + (ABORT if drop else [])
        assert self.banks == [i % 8 for i in range(len(self.banks))]
        assert not self.port[8] and not self.port.get(0x74, 0) & 2
        assert not self.r(SYS+0x70E, "B")
        assert self.r(SYS+0x38, "B") == int(not drop)
        assert self.r(SYS+0x3C, "B") == int(mode == 1 and not drop)
        assert self.r(FRAME, "I") == (before+int(not drop)) % (1 << 32)
        if drop:
            assert len(self.banks) == drop and not self.r(SYS+0x279, "B")
            if mode == 2:
                assert depth == self.r(SYS+0x586, "H")
            if roll:
                assert not self.r(SYS+0x700, "I")
        else:
            assert len(self.banks) == 8*(1 if mode == 2 else self.blocks)

def geometry(b):
    for poison in (0x12345678, 0xBADF00D, 0x05050505, 0, 0xFFFFFFFF):
        for width in (7, 14, 319, 444, 6144, 8000, 8191, 0, 8192):
            b.port = {o:poison for o in (0x80, 0x84, 0x88)}
            b.m.mem_write(SP-1024, struct.pack("<I", poison)*256)
            b.call(0x65FA8, width)
            assert b.r(0x42E180C4, "I") == (width if width < 8192 else 0)
            if 0 < width < 8192:
                assert b.port[0x80] == (poison & 0xE000E000) | (width << 16)
                assert b.port[0x84] == (poison & 0xE000E000) | 0x10000
                assert b.port[0x88] == (poison & 0xC000C000) | width
            else:
                assert all(b.port[o] == poison for o in (0x80, 0x84, 0x88))
    b.port.clear()
    print("CSI: 45 RAW8 geometry cases, poisoned stack and reserved bits OK")


def faults(image):
    from plus.events_test import archive
    b = Analog(image, example("glitch"))
    b.run_test(mode=0)
    old = archive(b)
    assert b.health() == [0]*9
    for pos in (1, 98, 187, 192):
        b.run_test(mode=0, drop=pos)
        assert archive(b) == old
    assert b.health() == [1, 1, 1, 0, 0, 0, 0, 1, 0]
    b.run_test(mode=0, slow=191)
    assert archive(b) != old and b.health()[-1] == 1
    assert b.request(0x60, 5, 39) is None and b.request(0x60, 5, 41) is None
    for mask in (1, 2, 3):
        b = Analog(image)
        b.run_test(mask=mask)
        b.run_test(mask=mask)
        old = [b.m.mem_read(c, 402000) for c in CH]
        for i in range(1, 9):
            b.run_test(mask=mask, drop=i)
            assert all(b.m.mem_read(c, 402000) == v for c, v in zip(CH, old))
        assert b.health() == [1]*8 + [0]
        b.run_test(mask=mask, slow=7)
        assert b.health() == [1]*9
        b.run_test(mask=mask, mode=1, drop=8)
        b.run_test(mask=mask, mode=1, slow=2)
        assert b.health() == [1]*7 + [2, 2]
        b = Analog(image)
        for tb in (33, 37, 42):
            for i in (1, 4, 8):
                b.run_test(tb, mask, mode=0, drop=i, roll=True)
        b.run_test(mask=mask)
        assert b.health() == [3, 0, 0, 3, 0, 0, 0, 3, 0]
    print("CSI: 58 dropped transfers, 7 delayed IRQs, timer, PE0, Auto, Normal, Single, Roll and EP0 OK")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--matrix", action="store_true")
    args = parser.parse_args()
    image = OUT.read_bytes()
    b = Analog(image)
    geometry(b)
    cases = 0
    for mask in (1, 2, 3):
        for tb in range(12, 43) if args.matrix else (12, 18, 22, 23, 42):
            b.run_test(tb, mask)
            cases += 1
    print(f"CSI: {cases} Y-T configurations, {b.checked} raw-byte to calibrated Q6 values exact")
    faults(image)


if __name__ == "__main__":
    main()
