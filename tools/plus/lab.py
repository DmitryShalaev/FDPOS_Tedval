"""Invoke T8 exports in Unicorn with a virtual flash, display and file slots."""

import math

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0

from plus.armtest import BASE, DATA, GEN, SYS, TOUCH
from plus.extend import DISK, END, EXT, GATE, PC, loadpart
from plus.paths import BUILD, OUT
from plus.screen import FB, export, screen

gate, g = loadpart("gate", GATE)
panel, p = loadpart("panel", EXT)
VRAM = 0x41BFBF68


def args(cpu, n=4):
    return [cpu.reg_read(UC_ARM_REG_R0 + k) for k in range(n)]


class Rig:
    def __init__(self, img=None, files=None):
        if img is None:
            img = OUT.read_bytes()
        self.img = img
        self.m = m = screen(img)
        self.mem = m.m
        self.w = m.w
        self.r = m.r
        self.run = m.run
        self.files = {} if files is None else files
        self.failure = None
        self.opened = {}
        self.flash = True
        self.writes = []
        self.events = []
        for f in [
            0x51CF0,
            0x43620,
            0x3E6F4,
            0x59B8C,
            0x59F7C,
            0x5A1D4,
            0x5A694,
            0x4A510,
            0x3E708,
            0x3A984,  # acquisition timing and GPIO, executed separately by meter_trigger_test
            0x4EEEC,
            0x4D18C,
            0x4ED18,
            0x3D6E4,
            0x3D6AC,
            0x4A1B4,
            0x4472C,
            0x4A448,
            0x3F0E0,
        ]:
            self.stub(f, self.service)
        self.scene(5)
        self.w(SYS + 0x38, "B", 1)
        self.w(SYS + 0x20, "H", 63)
        self.w(SYS + 0x550, "H", 1)
        self.w(SYS + 0x654, "BB", 80, 1)
        self.w(SYS + 0x778, "B", 8)
        self.w(SYS + 0x454, "I", 2000)
        self.w(SYS + 0x2C4, "I", 0)
        self.w(SYS + 0x590, "Q", 1000000000)
        self.w(SYS + 0x530, "Q", 100000000)
        self.w(SYS + 0x538, "Q", 100000000)
        self.w(SYS + 0x588, "B", 26)
        self.w(SYS + 0x27E, "H", 250)
        for k in range(2):
            j = 0xC4 * k
            self.w(SYS + 0x3E + j, "BBBB", 1, 0, 0, 4)
            self.w(SYS + 0x50 + 192 * k, "Q", 1000000)
            self.w(SYS + 0x60 + 192 * k, "I", 250)
            self.w(SYS + 0x68 + 192 * k, "Q", 1000000)
            self.w(SYS + 0xE0 + 192 * k, "I", 32)
            self.w(SYS + 0x1BC + 168 * k, "II", 6, 64)
        self.w(SYS + 0x9D8, "Q", 1000000)
        self.w(SYS + 0xA38, "Q", 2500000)
        self.w(0x42E68C94, "fff", 100.0, 0.0, 0.0)
        self.w(0x42E68CA4, "I", 40)
        self.stub(0x68E74, lambda *_: 40)  # LRADC during trigger waits
        self.w(0x42E68CD8, "I", 5000)
        self.w(GEN + 4, "I", GEN + 2)
        self.w(0x42E42880, "iiii", 1000, 1000, 0, 500)
        self.w(0x42E4289C, "ii", 5000, 2500)
        self.w(0x42E428A8, "ii", 2500, -2500)
        self.w(0x40095498, "I", VRAM)

    def scene(self, scene):
        self.w(
            TOUCH + 24, "9B", scene, 4 + (scene != 5), 1, 2, 3, 4, 5, scene if scene != 5 else 0, 0
        )

    def stub(self, pc, fn):
        addr = pc if pc > BASE else BASE + pc

        def callback(cpu, a, size, user):
            v = fn(a - BASE, *args(cpu))
            if v is not None:
                cpu.reg_write(UC_ARM_REG_R0, v)
            cpu.reg_write(UC_ARM_REG_PC, cpu.reg_read(UC_ARM_REG_LR))

        return self.mem.hook_add(UC_HOOK_CODE, callback, begin=addr, end=addr)

    def service(self, f, a, b, c, d):
        self.events.append(f)
        if f == 0x43620:
            assert not a and EXT <= c < c + d <= END and d < 65536 and b == 0x7A000 + c - EXT
            if self.flash:
                i = DISK + c - EXT
                self.mem.mem_write(c, self.img[i : i + d])
            return int(not self.flash)
        if f == 0x59B8C:
            name = bytes(self.mem.mem_read(b, 48)).split(b"\0")[0].decode()
            assert name.startswith("/T4") or (name == "/SCOPE.MOD" and c == 1), name
            if c == 1 and name not in self.files:
                return 4
            self.opened[a] = name
            return 0
        if f in (0x59F7C, 0x5A1D4):
            name = self.opened[a]
            if f == 0x59F7C:
                # FatFs may return FR_OK and a short count at EOF.
                c = min(c, len(self.files[name]))
                if c:
                    self.mem.mem_write(b, self.files[name][:c])
            else:
                if self.failure:
                    return 1
                self.files[name] = bytes(self.mem.mem_read(b, c))
                self.writes.append(name)
            self.w(d, "I", c)
            return 0
        if f == 0x5A694:
            self.opened.pop(a, None)
        return 0

    def start(self):
        self.run(g["boot"] - BASE)
        return self.r(g["ready"], "I")

    def action(self, name):
        self.run(g[name] - BASE)

    def ui(self, name="paint"):
        i = ["touch", "pre", "paint", "corrected", "shutdown", "verify"].index(name)
        self.run(self.r(EXT + i * 4, "I") - BASE)
        return self.mem.reg_read(UC_ARM_REG_R0)

    def event(self, x, y, n, x0=None, y0=None):
        # Match gt911_poll: current coordinates go to +0/+2, the press
        # stays at +4/+6, and the final coordinates latch at +8/+10.
        self.w(
            TOUCH,
            "6hBB",
            x if n != 2 else 0,
            y if n != 2 else 0,
            x if x0 is None else x0,
            y if y0 is None else y0,
            x,
            y,
            n,
            int(n == 1 or n == 0),
        )
        return self.ui("touch")

    def tap(self, x, y):
        self.event(x, y, 1)
        a = self.event(x, y, 2)
        self.w(TOUCH + 12, "BB", 0, 0)
        return a

    def wizardTap(self, x, y):
        # Wizard-local positions are relative to the R41 layout. The GEN panel
        # itself is aligned below the toolbar, unlike the donor overlay.
        return self.tap(x - 5, y + 45)

    def screen(self, name):
        self.mem.mem_write(FB, bytes(self.mem.mem_read(VRAM, 1022 * 600 * 2)))
        export(self.m, BUILD / (name + ".png"))

    def display(self, name):
        self.run(0x3CF58)
        raw = bytes(self.mem.mem_read(0x41FB8FE8, 1022 * 600 * 2))
        assert raw == bytes(self.mem.mem_read(VRAM, len(raw)))
        self.mem.mem_write(FB, raw)
        export(self.m, BUILD / (name + ".png"))

    def clear(self):
        self.mem.mem_write(VRAM, b"\0" * (1022 * 600 * 2))

    def signals(self, channels):
        n = len(channels[0])
        self.w(SYS + 0x454, "I", n)
        self.w(SYS + 0x2B0, "I", n)
        self.w(SYS + 0x558, "I", 1)
        for k, samples in enumerate(channels):
            self.w(DATA + k * 402000, str(n) + "H", *(int(v) for v in samples))
        self.w(0x430606D0, "I", self.r(0x430606D0, "I") + 1)

    def waves(self):
        self.signals(
            [
                [16000 + (8064 if i % 100 < 50 else -8064) for i in range(2000)],
                [18016 + round(4032 * math.sin(math.tau * i / 40)) for i in range(2000)],
            ]
        )


def demo():
    m = Rig()
    assert m.start() == 1
    m.waves()
    for addr in [0x4927C, 0x49B08, 0x42CF0]:
        m.stub(addr, m.service)

    def acquire(f, a, b, c, d):
        for k in (0, 1):
            zero = m.r(SYS + 0x60 + k * 192, "I") * 64

            def at(i):
                return (
                    2016 + round(4032 * math.sin(math.tau * i / 40))
                    if k
                    else (8064 if i % 100 < 50 else -8064)
                )

            m.w(DATA + k * 402000, "2000H", *(zero + at(i) for i in range(2000)))

    m.stub(0x419CC, acquire)
    m.run(0x3CDC0)
    m.display("scope")
    # Exercise the native renderer with a simulated active PC sweep.
    _, pc = loadpart("pc", PC)
    preview = m.stub(pc["frequency"] & ~1, lambda *_: 30_000_000)
    m.display("pc")
    m.mem.hook_del(preview)
    for ident, name in [(6, "system"), (17, "trigger"), (11, "measure")]:
        m.scene(ident)
        m.run(0x3CDC0)
        if ident == 17:
            assert m.tap(206, 184)
        m.display(name)
        print(name, "OK")
    assert m.tap(104, 81) and m.r(0x430606dc, 'I') == 1
    m.display("window")
    assert m.tap(780, 180) and m.r(0x430606dc, 'I') == 2
    m.display("meter")
    assert abs(m.r(0x43060730, "d") - 2.0) < 0.0001
    assert m.tap(763, 562)
    m.ui()
    m.screen("reset")
    assert m.tap(935, 560)
    m.display("exit")
    m.scene(18)
    m.run(0x3CDC0)
    m.display("genmenu")
    assert m.tap(100, 440)
    m.display("wizard")
    assert m.wizardTap(400, 190)
    m.display("confirmation")
    assert m.wizardTap(399, 280) and m.wizardTap(878, 26)
    m.display("return")
    assert m.r(TOUCH + 24, "B") == 18 and not m.files
    print("Native redraw and framebuffer copy, measurement, GEN menu return OK")


if __name__ == "__main__":
    demo()
