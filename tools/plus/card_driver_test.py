"""Run FatFs and the installed SMHC driver against a register-level card.

Only board clocks, delays and the device side of the registers are synthetic.
No SD API, device discovery or operating-system drive is used here.
"""

import struct

from plus.armtest import BASE
from plus.module_arm import STATE, create_card
from plus.module_test import example
from plus.paths import OUT
from plus.sd_test import BLOCK, BUFFER, SECTORS, ZERO, BootCard, CardBench

SMHC = 0x01C0F000
DESCRIPTOR = 0x42E5D010
INFO, KIND, RCA, COUNT = 0x42E68A18, 0x42E68CB8, 0x42E68CBC, 0x42E68CC0
ENABLE = 0x40095490
SCRATCH = 0x427EB680
SDHC, SDSC, MMC = 1, 2, 3
ID = 0x87190000
SERIAL = 0xDA437916
# Construct register values by published 128-bit positions, independently
# of the split into ARM words used by the firmware.
CID = (0xAC << 120 | int.from_bytes(b"MFTEST8", "big") << 64 | 0x23 << 56
       | SERIAL << 24 | 0x19C << 8 | 1)
CSD = (1 << 126) | (9 << 80) | (16383 << 48)
LEGACY = (9 << 80) | (4095 << 62) | (3 << 47)
assert (4095 + 1) * 2**(3 + 2) * 2**9 == SECTORS * 512


class SDBus(BootCard):
    def __init__(self, image, blocks=None, *, kind=SDHC, boot=False):
        self.kind = kind
        self.csd, self.cid = (CSD if kind == SDHC else LEGACY), CID
        self.limit = 1 << 24 if kind == SDHC else SECTORS
        self.rca = 0x10000 if kind == MMC else ID
        self.log, self.dma, self.ms = [], [], 0
        self.init_wait, self.ready_wait = 2, 0
        self.fault_op = self.bad_idma = self.bad_r1 = self.never_reset = None
        self.fault_end = self.wrong_echo = False
        self.fault_rint = 1 << 6
        self.widths, self.app_ack, self.clock_fail = 5, True, 0
        self.clock_calls = 0
        blocks = {} if blocks is None else blocks
        if boot:
            super().__init__(image, blocks)
        else:
            CardBench.__init__(self, image, blocks)

    def install_disk(self):
        self.m.mem_map(0x01C00000, 0x40000)
        self.w(0x01C20028, "I", 24 << 8 | 1 << 4)
        self.fake(0x6773C, self.update_clock)
        for pc in (0x675A8, 0x675B0, 0x680B0, 0x6709C):
            self.fake(pc, lambda *_: 0)
        self.fake(0x675AC, self.delay)
        self.fake(0x675A0, self.writel)

    def update_clock(self, *_):
        self.clock_calls += 1
        return -1 if self.clock_calls == self.clock_fail else 0

    def delay(self, ms, *_):
        self.ms += ms

    def writel(self, addr, value, *_):
        reg = addr - SMHC
        if reg in (0x38, 0x88):
            value = self.r(addr, "I") & ~value  # W1C
        if reg == 0x80 and not self.never_reset:
            value &= ~1
        self.w(addr, "I", value)
        if reg != 0x18:
            return

        op = value & 63
        arg = self.r(SMHC + 0x1C, "I")
        width = (value >> 6) & 7
        self.log.append((op, arg, width))
        assert value >> 31
        if (op == self.fault_op or (op == 7 and not arg and self.fault_end)
                or (op == 8 and self.kind != SDHC) or (op == 55 and self.kind == MMC)):
            self.w(SMHC + 0x38, "I", self.fault_rint)
            return
        assert width == (0 if op == 0 or op == 7 and not arg else
                         7 if op in (2, 9, 10) else 1 if op in (1, 41) else 5), (op, width)
        mask, response = 4, 0x900
        if op in (1, 41):
            if op == 41:
                assert self.log[-2][0] == 55
            response = 0xff8000 | (int(self.kind == SDHC) << 30)
            if self.init_wait:
                self.init_wait -= 1
            else:
                response |= 1 << 31
        elif op == 8:
            response = arg ^ self.wrong_echo
        elif op in (2, 9, 10):
            response = self.csd if op == 9 else self.cid
        elif op == 3:
            response = 0x700 if self.kind == MMC else ID | 0x700
        elif op == 13 and self.ready_wait:
            self.ready_wait -= 1
            response = 7 << 9  # PRG
        elif op in (17, 18, 24, 25):
            mask |= self.transfer(op, arg, value)
        elif op == 55 and self.app_ack:
            response |= 32
        elif op == 51:
            assert self.log[-2] == (55, self.rca, 5)
            self.w(SMHC + 0x200, "I", 2 | (self.widths << 8))
            mask |= 8
        elif op == 6:
            assert self.widths & 4 and arg == 2 and self.log[-2] == (55, self.rca, 5)
        if op in (7, 9, 10, 13) and arg:
            assert arg == self.rca
        if self.bad_r1 and op == self.bad_r1[0]:
            response |= self.bad_r1[1]
        self.m.mem_write(SMHC + 0x20, response.to_bytes(16, "little"))
        self.w(SMHC + 0x38, "I", mask)

    def transfer(self, op, arg, value):
        write = op in (24, 25)
        n = self.r(SMHC + 0x14, "I")
        blocks, excess = divmod(n, BLOCK)
        assert not excess and blocks and self.r(SMHC + 0x10, "I") == BLOCK
        assert bool(value & 0x400) == write and value & 0x200
        assert bool(value & 0x1000) == (blocks > 1) == (op in (18, 25))
        start, excess = divmod(arg, 1 if self.kind == SDHC else BLOCK)
        assert not excess and start + blocks <= self.limit
        assert self.r(SMHC + 0x80, "I") == 0x82
        assert self.r(SMHC + 0x8C, "I") == (1 if write else 2)
        desc = self.r(SMHC + 0x84, "I")
        assert desc == DESCRIPTOR
        payload = bytearray()
        for i in range(0, n, 4096):
            control, length, ptr, link = struct.unpack("<4I", self.m.mem_read(desc, 16))
            assert length == min(n - i, 4096)
            last = i + length == n
            assert control == (0x80000010 | (8 if i == 0 else 0) | (0x24 if last else 2))
            assert link == (0 if last else desc + 16)
            if not i:
                base = ptr
            assert ptr == base + i
            desc = link
            if write:
                payload += self.m.mem_read(ptr, length)
            else:
                self.m.mem_write(ptr, b"".join(self.blocks.get(k, ZERO) for k in
                                 range(start + i//BLOCK, start + (i + length)//BLOCK)))
        self.dma.append((op, start, blocks, base))
        fault = self.fail_write if write else self.fail_read
        if fault is not None and start <= fault < start + blocks:
            if write:
                self.fail_write = None
            else:
                self.fail_read = None
            return 0x80
        if write and self.bad_idma is None and not self.bad_r1:
            for i in range(blocks):
                self.blocks[start + i] = bytes(payload[i*BLOCK:(i+1)*BLOCK])
            self.writes += blocks
        done = 0x101 if write else 0x102
        self.w(SMHC + 0x88, "I", done if self.bad_idma is None else self.bad_idma)
        return 0x4000 if blocks > 1 else 8

    def initialize(self):
        assert self.call(0x49C38, 0) == 0, self.log[-10:]
        assert self.r(COUNT, "I") == self.r(INFO + 4, "I") == self.limit
        assert self.r(KIND, "I") == self.kind and self.r(RCA, "I") == self.rca
        self.log.clear()

def geometry(image):
    t = SDBus(image)
    cases = 0

    def check(kind, csd, sectors):
        nonlocal cases
        t.kind = kind
        t.w(KIND, "II", kind, t.rca)
        t.csd = csd
        assert t.call(0x68134, 0, BUFFER, INFO) == 0
        assert t.r(COUNT, "I") == t.r(INFO + 4, "I") == sectors
        assert t.r(INFO + 8, "I") == sectors // 2 and t.r(INFO + 12, "I") == 512
        assert t.r(INFO + 16, "B") == 0xAC
        assert t.m.mem_read(INFO + 48, 6) == b"TEST8\0"
        assert t.r(INFO + 80, "I") == SERIAL
        cases += 1

    for size in (0xfff, 0xffff, 0x10000, 0x1abcd, 0x3ffffe):
        check(SDHC, 1 << 126 | 9 << 80 | size << 48, (size + 1) * 512 * 1024 // 512)
    for size in (12, 512, 1323, 4095):
        for bits in (9, 10, 11):
            for mul in range(8):
                capacity = (size + 1) * pow(2, mul + 2) * pow(2, bits)
                check(SDSC, bits << 80 | size << 62 | mul << 47, capacity // 512)
    for kind, csd in ((SDHC, 1 << 126 | 0x3fffff << 48),
                      (SDHC, 2 << 126), (SDSC, 8 << 80), (SDSC, 12 << 80), (SDSC, CSD)):
        t.w(KIND, "I", kind)
        t.csd = csd
        assert t.call(0x68134, 0, BUFFER, INFO) and not t.r(COUNT, "I")
        assert t.m.mem_read(INFO + 4, 12) == bytes(12)
        cases += 1
    return cases


def initialization(image):
    cases = 0
    for kind in (SDHC, SDSC, MMC):
        t = SDBus(image, kind=kind)
        t.initialize()
        assert 2 <= t.ms < 500
        for op in range(4):
            t.m.mem_write(BUFFER, b"-----")
            assert t.call(0x49D68, 0, op, BUFFER) == 0
            value = (b"", struct.pack("<I", t.limit), b"\0\2", b"\1\0\0\0")[op]
            assert t.m.mem_read(BUFFER, 5) == value.ljust(5, b"-")
        for drive, op, ptr in ((0, 4, BUFFER), (0, 1, 0), (1, 0, 0)):
            assert t.call(0x49D68, drive, op, ptr) == 4
        t.w(ENABLE, "I", 0)
        assert t.call(0x49D68, 0, 1, BUFFER) == 3
        assert t.call(0x49C38, 0) & 1 and not t.log
        assert t.call(0x49C38, 1) & 1 and not t.log
        cases += 1

    for fault in (0, 55, 41, 2, 3, 9, 10, 7, 51, 6, 16, "end", "echo", "busy", "r1"):
        t = SDBus(image)
        t.initialize()
        t.fault_op = fault
        t.fault_end, t.wrong_echo = fault == "end", fault == "echo"
        if fault == "busy":
            t.init_wait = 2000
        if fault == "r1":
            t.bad_r1 = (16, 1 << 29)
        assert t.call(0x49C38, 0) & 1, (fault, t.log[-3:])
        assert not t.r(INFO + 4, "I") and not t.r(COUNT, "I")
        assert len(t.log) <= 2410 and not t.dma
        assert t.call(0x49C78, 0, BUFFER, 0, 1) == 3
        cases += 1
    return cases


def clocks(image):
    cases = 0
    t = SDBus(image)
    for n in range(1, 33):
        for k in range(1, 5):
            for bypass in (0, 1):
                t.w(0x01C20028, "I", bypass << 25 | (n-1) << 8 | (k-1) << 4)
                hz = 24_000_000 if bypass else 24_000_000 * n * k // 2
                assert t.call(0x677A8) == hz
                cases += 1
    for kind in (SDHC, SDSC, MMC):
        t = SDBus(image, kind=kind)
        for widths in (1, 5):
            for mul, factor in ((9, 2), (21, 2), (25, 2), (24, 3), (16, 4), (32, 4)):
                t.widths = widths
                t.w(0x01C20028, "I", (mul-1) << 8 | (factor-1) << 4)
                t.initialize()
                reg = t.r(0x01C20088, "I")
                assert reg >> 31
                expected = 0 if kind == MMC else 1
                assert (reg >> 24) & 3 == expected
                hz = 24_000_000 * mul * factor // 2 if expected else 24_000_000
                div = ((reg & 15) + 1) * 2**((reg >> 16) & 3)
                assert hz <= div * (25_000_000 if expected else 400_000)
                assert t.r(SMHC + 12, "I") == (kind != MMC and bool(widths & 4))
                cases += 1
    for when in (1, 2, 3, "app", "width", "scr"):
        t = SDBus(image)
        t.clock_fail = when
        if when == "app":
            t.app_ack = False
        if when in ("width", "scr"):
            t.bad_r1 = (6 if when == "width" else 51, 1 << 22)
        assert t.call(0x49C38, 0) & 1 and not t.r(COUNT, "I")
        if when in ("app", "width", "scr"):
            assert not t.r(SMHC + 12, "I")
        cases += 1
    return cases


def roundtrip(image):
    cases = 0
    for kind in (SDHC, SDSC, MMC):
        t = SDBus(image, kind=kind)
        t.initialize()
        for count in (1, 2, 7, 8, 9, 127, 128, 129, 259):
            start = t.limit - count
            buf = BUFFER + count % 4
            data = b"".join(struct.pack("<I", start + i)*128 for i in range(count))
            t.m.mem_write(buf-4, b"keep" + data + b"keep")
            t.ready_wait = 2
            t.dma.clear()
            assert t.call(0x49CE8, 0, buf, start, count) == 0
            assert not t.ready_wait and t.log[-1] == (7, 0, 0)
            assert t.m.mem_read(buf-4, len(data)+8) == b"keep" + data + b"keep"
            assert b"".join(t.blocks[k] for k in range(start, t.limit)) == data
            t.m.mem_write(buf, bytes(len(data)))
            assert t.call(0x49C78, 0, buf, start, count) == 0
            assert t.m.mem_read(buf-4, len(data)+8) == b"keep" + data + b"keep"
            chunks = [(i, min(128, t.limit-i)) for i in range(start, t.limit, 128)]
            assert [(i, n) for _, i, n, _ in t.dma] == chunks * 2
            assert all(p == SCRATCH for _, _, _, p in t.dma)
            cases += 1
        t.log.clear()
        for pc in (0x49C78, 0x49CE8):
            for drive, buf, start, n in (
                (1, BUFFER, 0, 1), (0, 0, 0, 1), (0, BUFFER, 0, 0),
                (0, BUFFER, t.limit, 1), (0, BUFFER, t.limit-1, 2),
                (0, BUFFER, 0xffffffff, 2), (0, BUFFER, 1, 0xffffffff),
            ):
                assert t.call(pc, drive, buf, start, n) == 4
                cases += 1
            for start, n, buf in ((0, 2049, BUFFER), (0, 1, BUFFER+1), (t.limit, 1, BUFFER)):
                assert t.call(0x6866C if pc == 0x49C78 else 0x68794, 0, start, n, buf)
                cases += 1
            t.w(ENABLE, "I", 0)
            assert t.call(pc, 0, BUFFER, 4, 1) == 3
            t.w(ENABLE, "I", 1)
        assert not t.log
    return cases


def faults(image):
    cases = 0
    for write, pc in enumerate((0x49C78, 0x49CE8)):
        for mode in ("select", "data", "end", "r1", "reset", "idma_busy", "direction",
                     2, 4, 5, 9, 10, "partial", "second", *(("status", "prg", "late") if write else ())):
            t = SDBus(image)
            t.initialize()
            t.fault_op = {"select": 7, "data": 25 if write else 18, "status": 13}.get(mode)
            t.fault_end = mode == "end"
            t.never_reset = mode == "reset"
            t.ready_wait = 1001 if mode == "prg" else 0
            if mode == "late":
                t.bad_r1 = (13, 1 << 26)
            if mode == "r1":
                t.bad_r1 = (25 if write else 18, 1 << 23)
            if isinstance(mode, int):
                t.bad_idma = (1 << mode) | 3
            if mode in ("idma_busy", "direction"):
                t.bad_idma = 0 if mode == "idma_busy" else (2 if write else 1)
            if mode in ("partial", "second"):
                setattr(t, "fail_write" if write else "fail_read", 18 if mode == "partial" else 145)
            n = 130 if mode == "second" else 2
            old = b"KEEP" * (128 * n)
            t.m.mem_write(BUFFER, old)
            t.m.mem_write(SCRATCH, b"STAL" * 256)
            assert t.call(pc, 0, BUFFER, 17, n) == 1, (write, mode, t.log[-4:])
            if mode != "select":
                assert t.log[-1] == (7, 0, 0), t.log[-2:]
            assert not t.r(SMHC + 0x80, "I") and not t.r(SMHC + 0x8C, "I")
            assert not t.r(SMHC + 0x88, "I") and not t.r(SMHC + 0x38, "I")
            assert t.m.mem_read(BUFFER + (n-2)*512, 1024) == old[-1024:]
            if not write and mode == "second":
                assert t.m.mem_read(BUFFER, 65536) == bytes(65536)
            assert len(t.log) < 1010
            cases += 1
    return cases


def mount(image):
    data = example("gain")
    blocks = create_card(image, data)
    for bad in (None, data[:512], data[512:]):
        t = SDBus(image, blocks, boot=True)
        assert t.boot() and t.r(STATE + 8, "I") == 1 and t.r(STATE, "I")
        if bad:
            t.fail_read = next(k for k, page in blocks.items() if page.startswith(bad))
            t.m.mem_write(SCRATCH, bad.ljust(512, b"\0"))
            assert t.boot() and t.fail_read is None and not t.r(STATE, "I")
            assert t.r(STATE + 8, "I") == 2
        assert not t.writes
    # Also exercise writes, flushing, mounting and reading a whole file
    # with no FatFs, disk_* or mmc_* data stubs.
    t = SDBus(image, blocks, kind=SDSC, boot=True)
    file = data * 13
    t.write_file(b"/TRACE.BIN", file)
    assert t.writes
    t = SDBus(image, blocks, kind=SDSC, boot=True)
    assert t.read_file(b"/TRACE.BIN", len(file)) == file and not t.writes
    return 4


def free_space(image):
    t = CardBench(image, {})
    def report(drive, out, fs, *_):
        if clusters is None:
            return 1
        t.w(out, "I", clusters)
        t.w(fs, "I", BUFFER)
        t.w(BUFFER + 10, "H", size)
    t.fake(0x5ABC0, report)
    for clusters, size in ((0, 1), (1, 1), (3, 1), (0x7fffff, 1), (0x800000, 1),
                           (0x1000000, 2), (0x80000001, 64)):
        assert t.call(0x49BE4) == min(clusters * size * 512, 0xffffffff)
    clusters = None
    assert t.call(0x49BE4) == 0
    return 8


if __name__ == "__main__":
    image = OUT.read_bytes()
    for test in (geometry, initialization, clocks, roundtrip, faults, mount, free_space):
        print(f"SMHC {test.__name__}: {test(image)} passed", flush=True)
