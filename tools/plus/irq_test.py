"""Interrupt the real Cortex-A7 foreground without using the driver's own call stubs.

Only IAR/EOIR, device registers and USB packet bytes are fixtures. Execute the
on-image exception entry, GIC dispatcher, timer, CSI, USB and exception return.
"""
import struct

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.arm_const import (UC_ARM_REG_CPSR, UC_ARM_REG_D0, UC_ARM_REG_FPSCR,
                               UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0,
                               UC_ARM_REG_SP, UC_ARM_REG_SPSR)

from plus.armtest import BASE, DATA, RET, SYS
from plus.extend import EXT, loadpart
from plus.paths import OUT
from plus.pc_usb_test import Bus

GIC, CSI, TIMER = 0x01C80000, 0x10000000, 0x01C20C04
TICK, TABLE, CONFIG = 0x42E68CD8, 0x42E67954, 0x42E68BF0
DRIVERS = {0x32: 0x40042C64, 0x74: 0x40065EB0, 0x67: 0x4006B290}
REGS = (*range(UC_ARM_REG_R0, UC_ARM_REG_R0+13), UC_ARM_REG_SP, UC_ARM_REG_LR,
        UC_ARM_REG_PC, UC_ARM_REG_CPSR, UC_ARM_REG_FPSCR,
        *range(UC_ARM_REG_D0, UC_ARM_REG_D0+16))


class Interrupts(Bus):
    def __init__(self):
        super().__init__(OUT.read_bytes())
        m = self.m
        # Run the actual stack setup up to the first CP15 access.
        m.emu_start(0x4008CB28, 0x4008CB44, count=10)
        self.svc = m.reg_read(UC_ARM_REG_SP)
        m.reg_write(UC_ARM_REG_CPSR, 0xd2)
        self.top = m.reg_read(UC_ARM_REG_SP)
        m.reg_write(UC_ARM_REG_CPSR, 0x13)
        assert self.svc == 0x42FE8D28 and self.top == EXT - 8
        self.low = self.top
        self.entry = self.r(BASE+0x38, "I")
        assert self.entry == 0x4008CCF4
        m.mem_map(GIC, 0x4000)
        m.mem_map(CSI, 0x1000)
        m.mem_map(TIMER & ~4095, 0x1000)
        self.w(CONFIG, "IIII", GIC, 0, 32, 0x9c)
        for source, driver in DRIVERS.items():
            self.w(TABLE+source*4, "I", driver)
        self.w(0x42E68C50, "I", CSI)
        self.w(0x42E68D20, "B", 3)
        for pc in (0x6C5C0, 0x6C558, 0x6C564, 0x6C510):
            self.fake(pc, lambda *_: 0)
        self.fake(0x6C4EC, lambda arg, *_: int(arg == 2))
        self.stack_checks = self.handled = self.scrub = 0
        self.in_irq = False
        for pc in (0x400668E4, *DRIVERS.values(), 0x4006ADBC):
            m.hook_add(UC_HOOK_CODE, self.observe, begin=pc, end=pc)
        m.hook_add(UC_HOOK_MEM_WRITE, self.store, begin=0x42E68D28, end=EXT-1)
        m.ctl_flush_tb()

    def store(self, cpu, _, addr, size, value, arg):
        if self.in_irq:
            assert self.svc <= addr < self.top and addr+size <= self.top, hex(addr)
            self.low = min(self.low, addr)

    def observe(self, m, pc, size, data):
        sp = m.reg_read(UC_ARM_REG_SP)
        assert self.in_irq and sp % 8 == 0 and self.svc < sp < self.top, (hex(pc), hex(sp))
        assert m.reg_read(UC_ARM_REG_CPSR) & 0x9f == 0x92
        self.stack_checks += 1
        if pc == DRIVERS[0x32]:
            # Exercise the entire scratch set of a conforming hard-float
            # callback, even though today's timer only needs integer code.
            assert m.reg_read(UC_ARM_REG_FPSCR) == 0x02000000
            for i in range(8):
                m.reg_write(UC_ARM_REG_D0+i, 0xFA000000BA000000+i)
            m.reg_write(UC_ARM_REG_FPSCR, 0xA0400010)
            self.scrub += 1

    def context(self):
        return tuple(self.m.reg_read(r) for r in REGS)

    def signal(self, source):
        m = self.m
        pc, psr = m.reg_read(UC_ARM_REG_PC), m.reg_read(UC_ARM_REG_CPSR)
        assert not psr & 0x80
        before = self.context()
        self.w(GIC+0x200C, "I", source+32)
        self.w(GIC+0x2010, "I", 0)
        m.reg_write(UC_ARM_REG_CPSR, 0xd2)
        assert m.reg_read(UC_ARM_REG_SP) == self.top
        m.reg_write(UC_ARM_REG_SPSR, psr)
        m.reg_write(UC_ARM_REG_LR, pc+4)
        self.in_irq = True
        # A previous translation may cross the interrupted PC without
        # stopping at this new Unicorn "until" boundary.
        m.ctl_flush_tb()
        m.emu_start(self.entry, pc, count=1000000)
        self.in_irq = False
        m.ctl_flush_tb()
        after = self.context()
        assert before == after, [(i, hex(a), hex(b)) for i, (a, b) in enumerate(zip(before, after)) if a != b]
        assert self.r(GIC+0x2010, "I") == source+32
        self.handled += 1

    def packet(self):
        self.setup = struct.pack("<BBHHH", 0xc1, 0x60, 5, 0, 80)
        self.setup_pending = True
        self.result = bytearray()
        self.last = None
        self.signal(0x67)
        assert self.last == 0 and len(self.result) == 64
        self.signal(0x67)
        assert self.last == 1 and len(self.result) == 80 and self.result[:4] == b"DHC3"

    def camera(self):
        self.w(SYS+0x70e, "B", 0)
        self.w(CSI+0x74, "I", 0x0b)
        self.signal(0x74)
        assert self.r(SYS+0x70e, "B") == 1 and self.r(CSI+0x74, "I") == 2

    def tick(self):
        value = self.r(TICK, "I")
        self.signal(0x32)
        assert self.r(TICK, "I") == (value+1) & 0xffffffff


def check_state(t):
    m = t.m
    t.w(TICK, "I", 0xffffffff)
    for mode in (0x13, 0x1f):
        for thumb in (0, 32):
            for misalign in (0, 4):
                m.reg_write(UC_ARM_REG_CPSR, mode)
                m.reg_write(UC_ARM_REG_SP, (t.svc if mode == 0x13 else 0x42EE8D28)-misalign)
                m.reg_write(UC_ARM_REG_LR, 0x4003AA35)
                m.reg_write(UC_ARM_REG_PC, RET+thumb//16)
                m.reg_write(UC_ARM_REG_CPSR, 0xa80d0000 | mode | thumb)
                m.reg_write(UC_ARM_REG_FPSCR, 0x60400010)
                for i in range(13):
                    m.reg_write(UC_ARM_REG_R0+i, 0xac031900+i)
                for i in range(16):
                    m.reg_write(UC_ARM_REG_D0+i, 0x8012345600000000+i)
                t.tick()
                t.camera()
                t.packet()
    assert t.handled == 32 and t.scrub == 8


def measure(t, interrupt):
    _, symbols = loadpart("panel", EXT)
    # A 40-sample linear rise and 80-sample fall at 475 MS/s.
    data = [8000+200*max(0, min(80, 2*(j-80), 600-j)) for j in range(1000)]
    t.w(DATA, "1000H", *data)
    t.w(SYS+0x530, "QQ", 475000000000, 475000000000)
    t.w(SYS+0x550, "H", 1)
    t.w(SYS+0x1bc, "II", 6, 64)
    t.w(SYS+0x454, "I", len(data))
    t.w(symbols["rfOptions"], "I", 3)
    t.w(0x430606D0, "I", 7+interrupt)
    m = t.m
    m.reg_write(UC_ARM_REG_CPSR, 0x13)
    m.reg_write(UC_ARM_REG_FPSCR, 0x02000000)
    m.reg_write(UC_ARM_REG_SP, t.svc)
    m.reg_write(UC_ARM_REG_LR, RET)
    m.reg_write(UC_ARM_REG_R0, 0)
    addr = symbols["rfRead"]
    for i in range(1000):
        m.emu_start(addr, RET, count=997 if interrupt else 2000000)
        pc = m.reg_read(UC_ARM_REG_PC)
        if pc == RET:
            break
        assert interrupt
        addr = pc | ((m.reg_read(UC_ARM_REG_CPSR) >> 5) & 1)
        if i % 5 == 0:
            t.packet()
        elif i % 5 == 1:
            t.camera()
        t.tick()
    assert pc == RET and m.reg_read(UC_ARM_REG_SP) == t.svc
    result = bytes(m.mem_read(symbols["rfCache"], 64))
    rise, fall = struct.unpack_from("<dd", result)
    assert abs(rise-32/0.475) < 1e-8 and abs(fall-64/0.475) < 1e-8
    if interrupt:
        print(f"RF interrupted at {i} instruction boundaries. Rise {rise:.4f} ns, fall {fall:.4f} ns.")
    return result


def main():
    t = Interrupts()
    check_state(t)
    reference = measure(t, False)
    assert measure(t, True) == reference and t.scrub > 20
    print(f"IRQ: {t.handled} returns, {t.stack_checks} aligned calls, "
          f"{t.top-t.low} bytes IRQ stack high-water. Rise/fall byte-exact.")


if __name__ == "__main__":
    main()
