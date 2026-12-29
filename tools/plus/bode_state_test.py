"""Exercise Bode entry, cancellation and Back in the linked ARM image.

The ADC, touch sample and physical FPGA write are virtual. The manual
output gate, settings backup, waveform dispatch and touch handlers are real.
"""

import struct

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC

from plus.armtest import B, BASE, GEN, SYS, TOUCH, wave
from plus.extend import DISK, END, EXT, GATE, PC, loadpart
from plus.pack import PLUS_SHA, elfparts, sha
from plus.paths import BUILD, OUT
from plus.screen import screen

if not __debug__:
    raise SystemExit("Run without -O")

image = OUT.read_bytes()
assert sha(image) == PLUS_SHA
_, gate = loadpart("gate", GATE)
_, pc = loadpart("pc", PC)
_, native = elfparts((BUILD / "bode.elf").read_bytes())
GEN0 = GEN + 0x2EFC


class Fixture:
    def __init__(self, ready):
        self.ready = ready
        self.scope = m = screen(image)
        if ready:
            m.m.mem_write(EXT, image[DISK : DISK + END - EXT])
        m.w(gate["ready"], "I", ready)
        self.commands = []
        self.n = 0
        self.cut = None
        self.samples = wave(0, period=8, n=160, amp=100)
        self.inputs = True
        self.saves = 0
        self.redraws = []
        for offset in (
            0x16E20,
            0x34454,
            0x3D6AC,
            0x3EF1C,
            0x4EEEC,
            0x4ED18,
            0x49EC4,
            0x49F1C,
            0x3E708,
            0x419CC,
            0x42CF0,
            0x49B08,
            0x342CC,
            0x342DC,
            0x3E6F4,
            0x43D54,
        ):
            m.m.hook_add(UC_HOOK_CODE, self.stub, begin=BASE + offset, end=BASE + offset)

    def drive(self):
        m = self.scope
        return (m.r(GEN0 - 2, "B"), *struct.unpack("<4i", m.m.mem_read(GEN0, 16)))

    def enabled(self):
        return self.scope.r(gate["gen_enabled"], "I")

    def stub(self, cpu, addr, size, data):
        m = self.scope
        offset = addr - BASE
        if offset == 0x4ED18:
            self.commands.append((self.n, self.enabled(), self.drive()))
        elif offset == 0x3D6AC:
            self.redraws.append(len(self.commands))
        elif offset == 0x49B08 and self.n == self.cut:
            m.w(TOUCH + 0x15, "B", 1)
        elif offset == 0x419CC:
            self.n += 1
            m.feed(self.samples)
            rate = m.r(GEN0, "I") * 8000
            m.w(SYS + 0x530, "QQ", rate, rate)
            for ch in range(2):
                m.w(SYS + 0x50 + 192 * ch, "Q", 315000)
                m.w(SYS + 0xB28 + 28 * ch, "II", 350, 150)
            for idx in (0xB30, 0xB4C):
                m.w(SYS + idx, "I", 250)
            m.w(SYS + 0x910, "q", 1_000_000)
            m.w(SYS + 0x970, "q", 1_000_000 if self.inputs else 0)
        elif offset == 0x43D54:
            self.saves += 1
        cpu.reg_write(UC_ARM_REG_PC, cpu.reg_read(UC_ARM_REG_LR))

    def tap(self, x):
        m = self.scope
        m.run(0x2A184)
        m.w(TOUCH + 4, "hh", x, 25)
        for event, down in [(1, 1), (2, 0)]:
            m.w(TOUCH + 12, "BB", event, down)
            m.run(0x55F2C)
        m.w(TOUCH + 12, "BB", 0, 0)

    def enter(self, enabled):
        m = self.scope
        # Distinguishable manual waveform, negative offset, asymmetric
        # duty, independent channel ranges and pre-existing timebase.
        m.w(GEN0 - 2, "B", 2)
        m.w(GEN0, "4i", 7331, 1200, -175, 432)
        m.w(gate["gen_enabled"], "I", enabled)
        m.w(SYS + 0x40, "BB", 1, 7)
        m.w(SYS + 0x104, "BB", 2, 5)
        m.w(SYS + 0x588, "B", 25)
        m.run(0x4D18C)
        self.saved = self.drive()
        self.was_on = enabled
        assert self.saved == (2, 7331, 1200, -175, 432)
        assert self.commands[-1][2] == (self.saved if enabled else (13, 0, 0, 0, 432))
        self.commands.clear()
        self.redraws.clear()
        # Bode menu tile release through the original handler, both
        # backups, initialisation, Bode toolbar setup and first frame.
        m.w(0x42E61FF8 + 0x23C, "B", 2)
        m.run(0x527C0)
        m.w(B + 0x44, "B", 1)
        m.w(B + 0x4C, "5i", 900, 25, 10, 120, 20)
        m.run(0x37AB8)
        assert self.commands == ([(0, 0, (13, 0, 0, 0, 432))] if enabled else [])
        assert self.enabled() == 0 and not self.n
        assert m.r(B + 0x45, "B") == 1 and not m.r(B + 0x47, "B")

    def run(self, cut):
        m = self.scope
        old_id = m.r(pc["table_id"], "B")
        previous = m.m.mem_read(0x43BD0000, 21 * 12)
        self.commands.clear()
        self.n = 0
        self.cut = cut
        self.tap(937)
        assert not m.r(B + 0x45, "B")
        m.run(0x37AB8)
        assert self.n == (63 if cut is None else cut)
        assert self.commands[-1] == (self.n, 0, (13, 0, 0, 0, 500))
        assert all(
            not on and drive[0] == 0 and drive[2:] == (900, 25, 500)
            for _, on, drive in self.commands[:-1]
        )
        assert self.commands[0][2][1] == 10
        if cut is None:
            assert self.commands[-2][2][1] == 120
            assert [n for n, _, _ in self.commands[:-1]] == list(range(0, 63, 3))
        if cut is not None:
            m.w(TOUCH + 0x15, "B", 0)
            self.tap(937)
        assert m.r(B + 0x45, "B") == 1
        assert m.r(B + 0x47, "B") == (cut is None)
        if self.ready and cut is None:
            assert m.r(pc["table_id"], "B") not in (0, old_id)
        else:
            assert m.r(pc["table_id"], "B") == old_id
            assert m.m.mem_read(0x43BD0000, 21 * 12) == previous
        # Repainting Hold never re-enables the last stimulus.
        n = len(self.commands)
        m.run(0x37AB8)
        assert len(self.commands) == n and self.enabled() == 0

    def failed_calibration(self):
        m = self.scope
        self.commands.clear()
        self.inputs = False
        m.run(native["calibrate"] | 1)
        assert self.n == 1 and not self.saves
        assert self.commands == [(0, 0, (0, 1_000_000, 1000, 0, 500)), (1, 0, (13, 0, 0, 0, 500))]
        assert m.r(B + 0x45, "B") == 1 and m.r(B + 0x47, "B") == 0
        assert m.r(B + 0x4C, "i") == 900 and m.r(B + 0x50, "i") == 25

    def back(self):
        m = self.scope
        prior = len(self.commands)
        self.tap(85)
        assert self.enabled() == self.was_on and self.drive() == self.saved
        assert len(self.commands) == prior + 1 and self.redraws[-1] == prior + 1
        expected = self.saved if self.was_on else (13, 0, 0, 0, 432)
        assert self.commands[-1] == (self.n, self.was_on, expected)
        assert m.r(SYS + 0x40, "H") == 0x0701 and m.r(SYS + 0x104, "H") == 0x0502
        assert m.r(SYS + 0x588, "B") == 25 and not self.saves


def check():
    for ready in (False, True):
        for enabled in (False, True):
            for mode in ("hold", "stop", "complete", "calibration"):
                fixture = Fixture(ready)
                fixture.enter(enabled)
                if mode == "stop":
                    fixture.run(2 if enabled else 1)
                elif mode == "complete":
                    fixture.run(0)
                    fixture.run(None)
                elif mode == "calibration":
                    fixture.failed_calibration()
                fixture.back()
        print(f"RAM extension {ready}, manual GEN off/on, Hold, Stop, restart and failed calibration OK")
    # A late abort must leave the last complete USB snapshot intact.
    fixture = Fixture(True)
    fixture.enter(True)
    fixture.run(None)
    fixture.samples = wave(-60, period=8, n=160)
    fixture.run(62)
    fixture.back()
    print("BODE STATE PASS")


if __name__ == "__main__":
    check()
