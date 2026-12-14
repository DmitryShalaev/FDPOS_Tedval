"""Run extracted DPOS350P code on a Cortex-A7 with synthetic inter-channel phase."""

import math
import struct

from unicorn import UC_ARCH_ARM, UC_MODE_ARM, Uc
from unicorn.arm_const import (
    UC_ARM_REG_C1_C0_2,
    UC_ARM_REG_D8,
    UC_ARM_REG_FPEXC,
    UC_ARM_REG_FPSCR,
    UC_ARM_REG_LR,
    UC_ARM_REG_PC,
    UC_ARM_REG_R0,
    UC_ARM_REG_R4,
    UC_ARM_REG_SP,
    UC_CPU_ARM_CORTEX_A7,
)

from plus.paths import ORIG

BASE = 0x40000000
SYS = 0x40544E68
DATA = 0x42AC7CF4
B = 0x42E180C8
TOUCH = 0x42E68BB0
GEN = 0x42E3F984
RET = 0x40100000
SP = 0x43F00000


def wave(phi=0, period=40, n=1024, offset=0, noise=0, dc=0, amp=80, seed=19, step=1):
    import random

    r = random.Random(seed)

    def sig(phase, am, d):
        v = [
            round(
                64
                * (
                    250
                    + d
                    + am
                    * math.sin(2 * math.pi * i / (step * period) + math.radians(phase + offset))
                    + r.gauss(0, noise)
                )
            )
            for i in range(n * step)
        ]
        return struct.pack("<%dH" % len(v), *v)

    return sig(0, 100, 0), sig(phi, amp, dc)


class Machine:
    def __init__(self, img):
        m = self.m = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        m.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_A7)
        m.mem_map(BASE, 0x4000000)
        m.mem_write(BASE, img[0x51020:0xE6800])
        m.reg_write(UC_ARM_REG_C1_C0_2, 0xF00000)
        m.reg_write(UC_ARM_REG_FPEXC, 0x40000000)
        m.reg_write(UC_ARM_REG_FPSCR, 0x02000000)
        self.w(SYS + 14, "H", 250)
        self.w(SYS + 0x1BC, "I", 6)
        self.w(SYS + 0x554, "I", 1 << 16)
        self.w(B + 0x47, "B", 1)
        self.w(B + 0x5C, "I", 100)
        self.w(B + 4, "HH", 840, 410)

    def w(self, addr, fmt, *args):
        self.m.mem_write(addr, struct.pack("<" + fmt, *args))

    def r(self, addr, fmt):
        return struct.unpack("<" + fmt, self.m.mem_read(addr, struct.calcsize("<" + fmt)))[0]

    def feed(self, samples, step=1):
        a, b = samples
        self.w(SYS + 0x558, "I", step)
        self.w(SYS + 0x2B0, "I", len(a) // 2)
        self.m.mem_write(DATA, a)
        self.m.mem_write(DATA + 0x62250, b)

    def run(self, addr, arg=0):
        m = self.m
        m.reg_write(UC_ARM_REG_SP, SP)
        m.reg_write(UC_ARM_REG_LR, RET)
        m.reg_write(UC_ARM_REG_R0, arg)
        regs = [UC_ARM_REG_R4 + i for i in range(8)] + [UC_ARM_REG_D8 + i for i in range(8)]
        for i, k in enumerate(regs):
            m.reg_write(k, 0x12345600 + i)
        try:
            m.emu_start(BASE + addr, RET, count=20000000)
        except Exception:
            print("Emulation stopped at", hex(m.reg_read(UC_ARM_REG_PC)))
            raise
        assert m.reg_read(UC_ARM_REG_PC) == RET and m.reg_read(UC_ARM_REG_SP) == SP
        for i, k in enumerate(regs):
            assert m.reg_read(k) == 0x12345600 + i, (i, k)

    def old(self, phi, **kw):
        self.feed(wave(phi, **kw), kw.get("step", 1))
        self.run(0x39C08)
        return self.r(B + 0x7D68, "h")


if __name__ == "__main__":
    src = Machine(ORIG.read_bytes())
    for i in (0, -45, 45, -90, 90, -170, 179, 180):
        print(i, [src.old(i, period=p, offset=15) for p in (10, 16, 35.8, 40, 80)])
    for i in (0, 5, -45):
        print("noise", i, [src.old(i, period=52.6, offset=j * 47, noise=3, dc=8) for j in range(6)])
