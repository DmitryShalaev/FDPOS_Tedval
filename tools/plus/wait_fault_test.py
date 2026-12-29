"""A missing ready bit must not become a strip, a trigger or a measurement."""
from fractions import Fraction
import struct

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_R4, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_SP

from plus.armtest import BASE, RET, SP, SYS, TOUCH
from plus.csi_test import Analog
from plus.events_test import CLOCK, FRAME
from plus.paths import OUT

START = 0xffffff80


class Ready(Analog):
    running = False

    def fake(self, pc, fn):
        if pc in (0x49b08, 0x1302c):
            fn = lambda *_: self.service(pc)
        return super().fake(pc, fn)

    def receive_byte(self, *args):
        if self.running and self.reg in (10, 11):
            assert self.reg == 10 + self.roll
            self.polls += 1
            if (self.roll and self.polls >= self.limit) or (not self.roll and len(self.starts) >= self.limit):
                return 0xfe
            return 0xff
        return super().receive_byte(*args)

    def service(self, pc):
        if not self.running or not self.polls or pc == 0x49B08:
            return
        self.calls += 1
        assert self.calls < 6
        if self.tap:
            self.w(TOUCH+21, "B", 1)
            self.w(TOUCH+23, "B", 1)
        self.w(CLOCK, "I", (START+(4999, 5000, 10000, 4500000, 4500001)[self.calls-1]) & 0xFFFFFFFF)

    def diagnostics(self):
        data = self.request(0x60, 5, 48)
        assert data[:4] == b"DHC2"
        result = struct.unpack_from("<11I", data, 4)
        assert result[:9] == tuple(self.health())
        return result[9:]

    def prepare(self, tb, mask, mode, roll):
        self.starts, self.results, self.source, self.banks, self.log = [], [], [], [], []
        self.mask, self.tb, self.drop, self.slow = mask, tb, -1, -1
        self.polls, self.calls = 0, 0
        self.roll = roll
        self.w(TOUCH+21, "B", 0)
        self.w(TOUCH+23, "B", 0)
        self.w(SYS+0x2a9, "B", 33 if roll else 43)
        for off, value in [(0x3e, mask & 1), (0x102, mask >> 1), (0x27c, int(mask == 2)), (0x27a, mode)]:
            self.w(SYS+off, "B", value)
        self.arm(tb)
        assert self.r(SYS+0x28, "B") == roll
        self.blocks = self.r(SYS+0x550, "H")
        self.flags = [1]*self.blocks
        self.w(SYS+0x86E, "HHBB", 1, 1, 0, 0)
        self.w(CLOCK, "I", START)

    def capture_wait(self, tb, mask=3, *, roll=True, tap=False, limit=1):
        self.prepare(tb, mask, 0, roll)
        self.w(SYS+0x279, "B", 1)
        self.tap, self.limit = tap, limit
        start = self.r(FRAME, "I")
        errors = self.diagnostics()
        self.running = True
        if not roll and limit > 4:
            # Retain the full firmware delays and the real GPIO sequence,
            # which exceed Machine.run's short unit-test instruction cap.
            self.m.reg_write(UC_ARM_REG_SP, SP)
            self.m.reg_write(UC_ARM_REG_LR, RET)
            self.m.emu_start(self.gate_symbols["sample_scope"], RET, timeout=16000000)
            assert self.m.reg_read(UC_ARM_REG_PC) == RET and self.m.reg_read(UC_ARM_REG_SP) == SP
        else:
            self.gate("sample_scope")
        self.running = False
        assert self.calls == (1 if tap else 2 if roll else 3)
        assert self.r(FRAME, "I") == start and not self.r(SYS+0x38, "B")
        assert not self.r(SYS+0x279, "B")
        assert not self.r(SYS+0x3c, "B")
        assert self.banks == list(range(8))*(limit-1)
        if roll:
            assert self.r(SYS+0x6fc, "I") == self.r(SYS+0x6f6, "H")*(limit-1)
            assert self.r(SYS+0x700, "I") == self.r(SYS+0x6f8, "H")*max(0, limit-3)
        else:
            assert len(self.starts) == limit
            assert self.r(SYS + 0x30, "Q") == self.regs[14] + 2 == self.starts[0]
            assert self.report()[1:] == (0,) * 7
        assert self.diagnostics() == tuple(e+int(i == int(roll) and not tap) for i, e in enumerate(errors))


def wait_cases(image):
    for mask in (1, 2, 3):
        for tb in (33, 37, 42):
            for tap in (True, False):
                for steps in (1, 4):
                    b = Ready(image)
                    b.capture_wait(tb, mask, tap=tap, limit=steps)
    for tb, count in ((12, 24), (28, 2)):
        for limit in (1, count):
            b = Ready(image)
            b.capture_wait(tb, roll=False, limit=limit)
            assert b.diagnostics() == (1, 0)
            b.run_test(tb=tb, mode=0)
            assert b.diagnostics() == (1, 0)
    print("FPGA ready: 36 Roll waits, 4 lost Auto arms, deadline restore and successful retry OK")


def boundaries(image):
    b = Ready(image)
    for tb in range(12, 43):
        for mask in (1, 2, 3):
            b.prepare(tb, mask, 0, False)
            rate = Fraction(b.r(SYS+0x528, "Q"), 1000)
            count = b.regs[14]+2
            limit = 5000 + int(4000*count/rate)
            b.gate("wait_begin")
            for elapsed in (1, 4999, limit-1, limit):
                b.w(CLOCK, "I", (START+elapsed) & 0xFFFFFFFF)
                assert b.gate("trigger_service") == int(elapsed == limit), (mask, tb, elapsed, limit)
    assert b.diagnostics() == (93, 0)
    for mode in (1, 2):
        b.prepare(15, 3, mode, False)
        b.gate("wait_begin")
        for elapsed in (4999, 5000, 100000000, 0xffffffff, 2**32+720000000):
            b.w(CLOCK, "I", (START+elapsed) & 0xffffffff)
            assert not b.gate("trigger_service")
    assert b.diagnostics() == (93, 0)
    # Force just the counter, never the return code, near exhaustion to
    # avoid spending 2^20 iterations in a transfer stub.
    b.prepare(12, 3, 0, False)
    b.gate("wait_begin")
    assert not b.gate("trigger_service")
    b.w(b.gate_symbols["stationary"], "I", 0xffffe)
    assert not b.gate("trigger_service")
    assert b.gate("trigger_service")
    assert b.diagnostics() == (94, 0)
    for n in (39, 41, 47, 49):
        assert b.request(0x60, 5, n) is None
    print("FPGA ready: 93 Auto deadline boundaries, Normal and Single indefinite, frozen tick and EP0 OK")


def counter_wrap(image):
    b = Ready(image)
    b.prepare(20, 3, 1, False)
    b.running, b.limit, b.tap = True, 1, False
    b.starts = [0]
    services = []

    def boundary(cpu, *_):
        services.append(b.polls)
        if len(services) == 1:
            cpu.reg_write(UC_ARM_REG_R4, 0x7fffffff)
        if len(services) == 2:
            b.tap = True

    pc = BASE + 0x3fcf8
    b.m.hook_add(UC_HOOK_CODE, boundary, begin=pc, end=pc)
    b.call(0x3fcc0)
    assert services == [2500, 2501] and b.calls == 2
    assert b.diagnostics() == (0, 0)
    print("FPGA ready: long Single retains UI service at the signed counter boundary")


if __name__ == "__main__":
    image = OUT.read_bytes()
    boundaries(image)
    counter_wrap(image)
    wait_cases(image)
