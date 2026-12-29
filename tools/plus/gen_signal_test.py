"""Verify the generator commands on the emulated GPIO bus, including early boot."""

import zlib

from unicorn import UC_HOOK_MEM_WRITE
from unicorn.arm_const import UC_ARM_REG_PC

from plus.armtest import BASE, GEN, TOUCH
from plus.extend import DISK, END, EXT, GATE, loadpart
from plus.paths import OUT
from plus.upstream_test import Bench

G = GEN + 0x2EFC
PE_DATA = 0x01C208A0
BODE_CALL = 0x3A084


class Generator(Bench):
    """Run the actual Gen_Init, gen_update, FPGA loader and GPIO write routines."""

    def __init__(self, image):
        super().__init__(image)
        self.commands = []
        self.last = 0
        self.jobs = {}
        self.m.mem_map(PE_DATA & ~4095, 4096)
        self.m.hook_add(UC_HOOK_MEM_WRITE, self.strobe, begin=PE_DATA, end=PE_DATA)
        self.fake(0x5F38C, lambda *_: 0)  # MS5351 clock
        self.fake(0x4A0B0, self.job)  # external SMEC, after the firmware's job cache

        def flash(chip, offset, dst, size):
            assert not chip and EXT <= dst < dst + size <= END and size < 65536
            assert offset == 0x7A000 + dst - EXT
            i = DISK + dst - EXT
            self.m.mem_write(dst, image[i:i + size])

        self.fake(0x43620, flash)
        self.fake(0x59B8C, lambda *_: 4)  # No optional module on the virtual card.
        self.w(0x42E68AE0, "I", 0x5A5555A5)  # Factory testing already completed.
        self.call(0x3E738)
        self.call(0x3ED28)

    def job(self, index, value, *_):
        self.jobs[index] = value

    def strobe(self, cpu, access, address, size, value, user):
        # PE0 rising edge clocks PE15:8. PE3 distinguishes selector and data.
        if value & 1 and not self.last & 1:
            byte = (value >> 8) & 255
            if value & 8:
                self.commands.append([byte])
            else:
                self.commands[-1].append(byte)
        self.last = value

    def update(self, entry=0x4D18C, expected_dc=0, signal=False):
        self.commands.clear()
        settings = self.m.mem_read(G - 2, 18)
        if entry == BODE_CALL:
            # Execute the original BL so gen_update sees the native sweep's
            # real return address. Stop at the next instruction, before ADC I/O.
            self.m.emu_start(BASE + entry, BASE + entry + 4, count=20000000)
            assert self.m.reg_read(UC_ARM_REG_PC) == BASE + entry + 4
        else:
            self.call(entry)
        assert self.m.mem_read(G - 2, 18) == settings, "Changed the operator's settings"
        assert self.r(G + 100, "B") == 0
        assert [c for c in self.commands if c[0] == 0x63] == [[0x63, 0]]
        assert self.jobs[0x14] == expected_dc & 0xFFFFFFFF, (self.jobs, expected_dc)
        words = [int.from_bytes(c[1:], "big") for c in self.commands if c[0] == 0x40]
        lengths = [2 + int.from_bytes(c[1:], "big") for c in self.commands if c[0] == 0x41]
        assert words and lengths == [len(words)], (len(words), lengths)
        if signal:
            assert min(words) < 8192 < max(words)
        else:
            assert set(words) == {8192}, (self.r(G - 2, "B"), min(words), max(words))


def main():
    image = OUT.read_bytes()
    _, gate = loadpart("gate", GATE)
    _, panel = loadpart("panel", EXT)
    # Stock Gen_Init runs before the SPI extension is available. Exercise the
    # factory square wave and a preset with nonzero amplitude and negative DC.
    for preset in (False, True):
        t = Generator(image)
        if preset:
            t.w(G - 2, "B", 9)
            t.w(G, "4i", 53000, 1750, -375, 500)
        assert not t.r(gate["ready"], "I")
        t.update(0x4D164)
    t.call(gate["boot"] - BASE)
    assert t.r(gate["ready"], "I") == 1 and not t.r(gate["gen_enabled"], "I")

    # A nonzero correction must affect only an explicitly enabled output.
    t.w(panel["current"] + 8, "I", zlib.crc32(t.m.mem_read(G + 104, 12)))
    t.w(panel["live"], "5i", 1, 1000000, 20, 1000000, 9)
    t.w(panel["loaded"], "I", 1)
    t.w(GEN + 0x2EF8, "H", 10)
    t.w(GEN + 0x1F56, "10H", *range(10))
    for wave in range(15):
        t.w(G - 2, "B", wave)
        t.update()
    t.w(G - 2, "B", 0)
    # Run the actual GEN panel release handler all the way to GPIO. The
    # corrected settings remain editable while both AC and DC are muted.
    t.w(TOUCH + 24, "9B", 18, 5, 1, 2, 3, 4, 5, 18, 0)
    for x, active in ((210, True), (80, False)):
        t.w(TOUCH, "6hBB", 0, 0, x, 386, x, 386, 2, 0)
        t.update(t.r(EXT, "I") - BASE, -375 + 20 + 9 if active else 0, active)
        assert t.r(gate["gen_enabled"], "I") == active
    t.update(BODE_CALL, expected_dc=-375 + 20 + 9, signal=True)
    assert not t.r(gate["gen_enabled"], "I"), "Native sweep enabled manual output"
    t.update(gate["pc_remember"] - BASE)
    print("GEN GPIO: boot, preset, 15 muted waveforms, corrected signal, native Bode and 0 V OK")


if __name__ == "__main__":
    main()
