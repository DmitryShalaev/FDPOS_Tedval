"""Exercise EP0, gate.repaint, R41 autorange and the stock FPGA trigger latch.

Use a DC ADC model with no trigger crossing. In Auto, register 26 allows a
fresh sample. A blocked Normal or Single needs a neutral tap after three
seconds of virtual time. Leave the actual register encoder and wait loop in
the ARM image, including a real Single completion and the STOP logic.
"""

import struct

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_SP

from plus.armtest import BASE, DATA, SYS, TOUCH
from plus.extend import EXT
from plus.lab import p
from plus.pack import PLUS_SHA, sha
from plus.paths import OUT
from plus.pc_usb_test import Bus

MODE, FRAME = 0x430606DC, 0x430606D0
TRIGGER, STOP, STREAM = SYS + 0x27A, SYS + 0x3C, SYS + 0x28
AUTO, SINGLE, NORMAL = 0, 1, 2
FRONT, STRIDE = 0x41FB8FE8, 1022 * 2


class TriggerMeter(Bus):
    def __init__(self, image, trigger=NORMAL, stopped=False, *, redraw=False):
        super().__init__(image, native_setup=True)
        self.m.mem_map(0x01C19000, 0x1000)
        assert self.request(9, 1, 0, kind=0) == b""
        self.w(0x40095498, "I", 0x41BFBF68)
        self.w(SYS + 0x7AC, "B", 3)
        for pc in (0x4579C, 0x2CCD8, 0x19AF4, 0x3CF88, 0x37B48):
            self.call(pc)
        self.w(TOUCH + 22, "B", 1)
        self.w(TOUCH + 24, "9B", 5, 4, 1, 2, 3, 4, 5, 0, 0)
        self.w(FRAME, "I", 934)
        self.w(0x42E68CD8, "I", 10000)
        self.w(p["loaded"], "I", 1)
        # One active input, 200 mV/div. The stale sample memory contains
        # a square wave despite the new input being DC, trigger ~-290 mV.
        for off, val in ((0x3C, stopped), (0x38, 0), (0x3E, 1), (0x102, 0), (0x28, 0),
                         (0x27A, trigger), (0x27B, 0), (0x27C, 0), (0x54F, 0),
                         (0x274, 1), (0x275, 1), (0x660, 0)):
            self.w(SYS + off, "B", int(val))
        self.w(SYS + 0x27E, "H", 159)
        self.w(SYS + 0x570, "Q", 0)
        for k in (0, 192):
            self.w(SYS + 0x60 + k, "I", 250)
            self.w(SYS + 0x50 + k, "Q", 200000)
            self.w(SYS + 0x68 + k, "Q", 200000)
            self.w(SYS + 0xE0 + k, "I", 32)
        self.w(SYS + 0x9D8, "Q", 0)
        self.w(SYS + 0xA38, "Q", 0)
        self.call(0x3BE50, 28)  # 1 ms/div
        self.w(SYS + 0x454, "I", 2000)
        self.w(SYS + 0x2B0, "I", 2000)
        self.w(SYS + 0x2C4, "I", 0)
        self.w(SYS + 0x530, "Q", 100000000)
        self.m.mem_write(DATA, struct.pack("<HH", 6000, 26000) * 1000)
        self.m.mem_write(DATA + 0x62250, struct.pack("<HH", 7000, 25000) * 1000)
        self.writes, self.layouts = [], []
        self.waits = self.records = 0
        self.abort = self.edge = False
        for pc in (0x4D18C, 0x42CF0, 0x49B08, 0x3F160, 0x63F04, 0x63CD0, 0x63CB0, 0x4A510,
                   0x5F1F0, 0x4C544, 0x6338C, 0x3FA10, 0x3FB90, 0x40030, 0x405E0, 0x3FE14,
                   0x3FFE4, 0x40114, 0x4003C, 0x4006C, 0x40F18, 0x40FC4, 0x403AC, 0x41A4C,
                   0x3E6F4, 0x4A448):
            self.fake(pc, lambda *_: 0)
        if not redraw:
            self.fake(0x3CDC0, lambda *_: 0)
        self.fake(0x3F9D0, self.complete)
        self.fake(0x3FAE4, self.adc)
        self.fake(0x1302C, self.service)
        self.m.hook_add(UC_HOOK_CODE, self.fpga, begin=BASE + 0x636B8, end=BASE + 0x636B8)
        self.m.hook_add(UC_HOOK_CODE, lambda *_: self.layouts.append(self.r(TRIGGER, "B")),
                        begin=BASE + 0x413DC, end=BASE + 0x413DC)

    def fpga(self, cpu, *_):
        # Last branch of the stock register 26 encoder before the GPIO write.
        self.writes.append((self.r(TRIGGER, "B"), cpu.reg_read(UC_ARM_REG_R0)))

    def complete(self, *_):
        if not self.abort and (self.edge or self.writes[-1][1] == 0):
            self.w(SYS + 0x38, "B", 1)

    def service(self, *_):
        self.waits += 1
        self.clock(100)
        if self.waits == 4:
            self.midwait = bytes(self.m.mem_read(FRONT, STRIDE * 600))
        if self.waits >= 31:
            self.w(TOUCH + 21, "B", 1)

    def pause(self, mode):
        # Inspect the live front buffer during the blocking wait, before
        # the simulated neutral tap can resume painting.
        before = bytes(self.m.mem_read(FRONT, STRIDE * 600))
        frame = self.r(FRAME, "I")
        self.midwait = None
        self.waits = 0
        self.w(TOUCH + 21, "B", 0)
        self.abort = True
        self.call(0x3CF58)
        self.abort = False
        self.w(TOUCH + 21, "B", 0)
        assert self.waits == 31 and self.midwait is not None, self.waits
        self.waits = 0
        during = self.midwait
        assert self.report()[20] == mode and self.r(FRAME, "I") == frame
        if mode == 2:
            assert before[540 * STRIDE:] == during[540 * STRIDE:]
            assert len(set(before[540 * STRIDE:])) >= 3
            if self.r(TRIGGER, "B") == SINGLE:
                assert before[:STRIDE * 45] != during[:STRIDE * 45]
            else:
                assert before == during
        else:
            assert before != during
            assert before[:STRIDE * 540] == during[:STRIDE * 540]
            for y in range(540, 600):
                row = STRIDE * y
                assert before[row:row+800] == during[row:row+800]
                assert before[row+1080:row+STRIDE] == during[row+1080:row+STRIDE]

    def adc(self, *_):
        self.records += 1
        n = self.r(SYS + 0x2B0, "I")
        assert 120 <= n <= 51000
        a = 0x42C62AF4 + (51000 - n)
        self.w(SYS + 0x7B4, "III", a, a + 102000, n)
        self.w(SYS + 0x644, "H", 0)
        self.w(SYS + 0x279, "B", int(self.edge))
        for k in range(2):
            sample = self.r(SYS + 0x60 + 192 * k, "i") * 64
            self.m.mem_write(a + 102000 * k, struct.pack("<H", sample) * n)

    def report(self):
        return self.request(0x5E, 0, 160)

    def command(self, op):
        assert self.request(0x5F, op, 4) == bytes([op]) + b"AK9"
        self.poll()
        assert self.report()[27] == op

    def close(self):
        self.w(TOUCH + 21, "B", 0)
        self.command(2)
        assert self.r(MODE, "I") == 0
        self.call(self.r(EXT + 4, "I") - BASE)  # restore the R41 ranges
        self.call(0x3E708)


def captures(image):
    for trigger, stopped, abort in ((NORMAL, False, False), (NORMAL, False, True),
                                    (NORMAL, True, False), (AUTO, False, False),
                                    (SINGLE, False, False)):
        b = TriggerMeter(image, trigger, stopped)
        b.abort = abort
        before = b.r(SYS + 0x588, "B")
        b.command(1)
        assert b.r(MODE, "I") == 2
        b.call(0x3CF58)
        data = b.report()
        assert data[20] == 2 and b.r(TRIGGER, "B") == trigger
        assert b.r(STOP, "B") == stopped
        if trigger == NORMAL and not stopped:
            assert b.writes == [(AUTO, 0), (NORMAL, 1)]
            assert b.layouts == [AUTO]
        else:
            assert b.writes == [(trigger, int(trigger != AUTO))]
        if stopped:
            assert not b.layouts and not b.records and not b.waits and data[21] & 8
        elif trigger == SINGLE or abort:
            assert not b.records and not data[22] and not any(data[32:96])
            assert b.r(FRAME, "I") == 934
            if trigger == SINGLE:
                b.pause(2)
                b.w(TOUCH + 21, "B", 0)
                b.edge = True
                b.call(0x3CF58)
                assert b.records == 1 and b.r(FRAME, "I") == 935
                assert b.r(STOP, "B") == 1 and b.writes[-1] == (SINGLE, 1)
        else:
            assert not b.waits and b.records == 1 and data[22] == 1
            assert struct.unpack_from("<I", data, 8)[0] == b.r(FRAME, "I") == 935
            assert struct.unpack_from("<d", data, 56)[0] == 0.0
        if trigger == NORMAL and not stopped and not abort:
            b.pause(2)
            # Call the actual grid repaint once. The previous meter frame
            # must be retired before the next unbounded Normal wait.
            b.command(2)
            b.call(0x3CF58)
            assert b.report()[20] == 0 and not b.r(p["lcdMeter"], "I")
            assert b.r(FRAME, "I") == 935 and b.waits <= 1
            b.pause(0)
        else:
            b.close()
        assert b.r(TRIGGER, "B") == trigger and b.r(SYS + 0x27E, "H") == 159
        assert b.writes[-1] == (trigger, int(trigger != AUTO))
        assert b.r(SYS + 0x588, "B") == before
    print("Meter: fresh DC through EP0, Normal register restore, abort, Auto, Single and STOP OK")


def compact_roll(image):
    for trigger in (NORMAL, SINGLE):
        for roll in (False, True):
            b = TriggerMeter(image, trigger)
            if roll:
                b.call(0x3BE50, 33)
                b.call(0x3E708)
                assert b.r(STREAM, "B") == 1
                b.command(1)
            else:
                # The Measure menu opens the compact meter.
                b.w(TOUCH + 24, "9B", 11, 5, 1, 2, 3, 4, 5, 11, 0)
                for event in (1, 2):
                    b.w(TOUCH + 4, "4HBB", 104, 81, 104, 81, event, int(event == 1))
                    b.poll()
            assert b.r(MODE, "I") == (2 if roll else 1)
            grid = []
            b.fake(0x3CA88, lambda *_: grid.append(b.r(TRIGGER, "B")))
            b.writes.clear()
            b.call(0x3CF58)
            assert grid == [trigger] and not b.writes and b.r(TRIGGER, "B") == trigger
            data = b.report()
            assert data[20] == (2 if roll else 1) and not data[22] and not any(data[32:96])
    print("Meter: untouched Roll and compact grid, no stale samples in Normal/Single OK")


def footer(image):
    # The stock dispatcher paints panel 3 before it refreshes acquisition
    # timing in panel 5. Check the first restored HOR argument as well
    # as the displayed ACQ digits and unit for two active inputs.
    for usb, freq, compact in ((True, False, False), (False, False, True),
                                (True, True, False), (False, True, False)):
        b = TriggerMeter(image, AUTO, redraw=True)
        b.w(b.gen_enabled, "I", 0)
        b.w(SYS + 0x27E, "H", 250)
        for k in range(2):
            b.w(SYS + 0x3E + 196 * k, "4B", 1, 0, 1, 9)  # 200 mV/div, DC, 10x
            b.w(SYS + 0x9D8 + 96 * k, "Q", 1000000 * int(freq))
        b.call(0x3BE50, 27)  # 500 us/div
        b.call(0x3E708)
        labels = []

        def label(cpu, pc, *_):
            number = cpu.reg_read(UC_ARM_REG_R0 + 2)
            if pc == BASE + 0x1B910:
                labels.append(bytes(cpu.mem_read(number, 8)).split(b"\0")[0])
                return
            number |= cpu.reg_read(UC_ARM_REG_R0 + 3) << 32
            if pc == BASE + 0x1B8E0:
                labels.append((number, b.r(cpu.reg_read(UC_ARM_REG_SP), "I")))
            else:
                labels.append(number)

        for pc in (0x1B42C, 0x1B8E0, 0x1B910):
            b.m.hook_add(UC_HOOK_CODE, label, begin=BASE + pc, end=BASE + pc)
        # Suppress the grid acquisition that follows the footer. It would
        # refresh the timing cache too late to fix this displayed frame.
        for pc in (0x346C0, 0x3442C, 0x3570C, (p["fullMeter"] & ~1) - BASE):
            b.fake(pc, lambda *_: 0)

        def tap(x, y):
            for event in (1, 2):
                b.w(TOUCH, "6HBB", x, y, x, y, x, y, event, int(event == 1))
                b.poll()

        if usb:
            b.command(1)
        else:
            b.w(TOUCH + 24, "9B", 11, 5, 1, 2, 3, 4, 5, 11, 0)
            tap(104, 81)
            tap(780, 175)
        assert b.r(MODE, "I") == 2
        frames = 4 if usb and not freq else 1
        for _ in range(frames):
            b.clock(2500)
            b.call(0x3CF58)
            assert b.r(SYS + 0x588, "B") == (27 if freq else 32)
        assert b.r(FRAME, "I") == 934 + frames
        if usb:
            b.command(2)
        else:
            tap(50 if compact else 910, 570)
        assert b.r(MODE, "I") == int(compact)
        b.call(0x3CF58)
        assert labels == [500000000, (475, 2), b"MS/s"], labels
        assert b.r(SYS + 0x588, "B") == 27 and not b.r(0x4305DC94, "I")
    print("Meter: first HOR/ACQ after DC or signal, USB and button exits OK")


if __name__ == "__main__":
    image = OUT.read_bytes()
    assert sha(image) == PLUS_SHA
    captures(image)
    compact_roll(image)
    footer(image)
