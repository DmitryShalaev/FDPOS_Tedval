"""Trace exported T10 ARM functions from the ISO. Run with assertions enabled.
FAT files, ADC, scope samples, timers and physical generator I/O are virtual.
"""

import math
import struct
import zlib

from unicorn import UC_HOOK_BLOCK, UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn.arm_const import (
    UC_ARM_REG_D0,
    UC_ARM_REG_PC,
    UC_ARM_REG_R0,
    UC_ARM_REG_R1,
    UC_ARM_REG_R2,
    UC_ARM_REG_R5,
    UC_ARM_REG_R6,
    UC_ARM_REG_R10,
    UC_ARM_REG_SP,
)

from plus.armtest import BASE, GEN, RET, SP, SYS, TOUCH
from plus.extend import DISK, END, EXT, FIRST_READ, PANEL_SLOTS
from plus.lab import VRAM, Rig, g, p, panel
from plus.pack import PLUS_SHA, sha
from plus.paths import OUT

if not __debug__:
    raise SystemExit("Run without -O")
block = OUT.read_bytes()
assert PLUS_SHA == sha(block)
GEN0 = GEN + 0x2EFC
tick = 0x42E68CD8
T = 0x4305DCC0
MODE = 0x430606DC
FRAME = 0x430606D0
V = 0x43060700


def value(m, k, fmt="I"):
    return m.r(p[k], fmt)


def stage(m):
    return value(m, "page")


def near(a, b, tol=1.0e-6):
    assert abs(a - b) < tol, (a, b)


def rig(files=None, watch=False):
    m = Rig(files=files)
    assert m.start() == 1
    if watch:
        # Unused gaps between transplanted code and data must not be referenced.
        ranges = [(EXT, EXT + len(panel)), *PANEL_SLOTS.values()] + [
            (0x43000000 + a, 0x43000000 + b)
            for a, b in (
                (0x5C0CC, 0x5C390),
                (0x5D17C, 0x5D200),
                (0x5D240, 0x5DC40),
                (0x5DC80, 0x5DCE0),
                (0x5DCE0, 0x5F870),
                (0x6018C, 0x601A6),
                (0x606D0, 0x60820),
                (0x61234, 0x613C2),
                (0x62780, 0x62790),
                (0x629A8, 0x62E30),
            )
        ]

        def access(cpu, a, n):
            if not any(a >= lo and a + n <= hi for lo, hi in ranges):
                raise AssertionError(
                    ("unexpected address", hex(a), n, "pc", hex(cpu.reg_read(UC_ARM_REG_PC)))
                )

        m.mem.hook_add(
            UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE,
            lambda c, t, a, n, v, u: access(c, a, n),
            begin=EXT + len(panel),
            end=END - 1,
        )
        m.mem.hook_add(
            UC_HOOK_BLOCK, lambda c, a, n, u: access(c, a, 1), begin=EXT + len(panel), end=END - 1
        )
        # R41 keeps constants between the two docking sections and the
        # measurement records just after them. Neither section is writable.
        def unexpected_write(cpu, event, a, n, data, user):
            raise AssertionError(("write to dock code", hex(a), n, hex(cpu.reg_read(UC_ARM_REG_PC))))

        for section in (".dock_edges", ".dock_fit"):
            start, end = PANEL_SLOTS[section]
            m.mem.hook_add(UC_HOOK_MEM_WRITE, unexpected_write, begin=start, end=end-1)
    m.waves()
    m.ui()
    return m


def loader():
    bad = bytearray(block)
    bad[DISK + 230] ^= 1
    for fail in (True, False):
        m = Rig(block if fail else bytes(bad))
        m.flash = not fail
        assert m.start() == 0
        m.action("channel1")
        assert m.r(SYS + 0x27C, "B") == 1
        m.action("channel0")
        assert not m.r(SYS + 0x27C, "B")
        m.stub(0x419CC, m.service)
        m.action("sample_scope")
        assert m.events[-1] == 0x419CC
        assert not m.files and 0x3E6F4 not in m.events
    for index in (0, FIRST_READ-1, FIRST_READ, END - EXT - 1):
        bad = bytearray(block)
        bad[DISK + index] ^= 0x80
        failed = Rig(bytes(bad))
        assert not failed.start() and 0x3E6F4 not in failed.events
    good = rig()
    assert not good.files
    assert good.r(g["required_crc"], "I") == zlib.crc32(block[DISK : DISK + END - EXT])
    import random

    blob = random.Random(350).randbytes(8196)
    buf = 0x41300000
    good.mem.mem_write(buf, blob)
    for base in range(4):
        for size in (0, 1, 3, 4, 9, 64, 1023, 1024, 1025, 1026, 1027, 8192):
            good.mem.reg_write(UC_ARM_REG_R1, size)
            good.run(g["crc"] - BASE, buf + base)
            assert good.mem.reg_read(UC_ARM_REG_R0) == zlib.crc32(blob[base:base + size])
    assert good.mem.mem_read(buf, len(blob)) == blob
    print("Boot: CRC32 incl. unaligned/tail, flash error fallback, no startup writes OK")


def meter():
    m = rig(watch=True)
    m.scene(11)
    assert not m.tap(384, 145)
    m.w(TOUCH, "6hBB", 104, 81, 104, 81, 104, 81, 2, 0)
    m.action("poll")
    assert m.r(TOUCH + 24, "B") == 5 and m.r(TOUCH + 12, "B") == 0 and m.r(MODE, "I") == 1
    m.ui("pre")
    m.ui()
    for k, (dc, rms, ac, vpp, f) in enumerate(
        ((0, 2, 2, 4, 1000), (0.5, math.sqrt(0.75), math.sqrt(0.5), 2, 2500))
    ):
        b = V + k * 128
        assert m.r(b + 121, "B") == 1
        for j, want in enumerate((dc, rms, ac, vpp, dc, dc)):
            near(m.r(b + 32 + 8 * j, "d"), want, 0.0001)
        near(m.r(0x43060808 + 8 * k, "d"), f)
    assert m.tap(706, 72) and value(m, "sel") == 1
    assert m.event(782, 71, 1) and m.event(272, 160, 0, 782, 71)
    assert m.event(272, 160, 2, 782, 71) and value(m, "xwin") == 152 and value(m, "ywin") == 138
    assert not m.tap(630, 210)
    assert m.tap(245, 227) and m.r(MODE, "I") == 2
    old = [m.r(SYS + j, "I") for j in (0x60, 0x120, 0xE0, 0x1A0)]
    tb = m.r(SYS + 0x588, "B")
    m.ui("pre")
    m.ui()
    assert m.r(0x4305DC94, "I") == 1 and m.r(SYS + 0x588, "B") == tb  # detected frequency

    # Range selection has moved the channel zero to 251 px. Supply a new capture in this scale.
    m.signals([[v * 64 for v in ([125, 377] * 500)], [251 * 64] * 1000])
    m.ui("pre")
    m.ui()
    assert m.tap(260, 560) and m.r(0x430606F0, "I") == 1
    m.signals([[18016] * 1000, [16000] * 1000])
    m.ui("pre")
    m.ui()
    near(m.r(V + 32, "d"), 0)
    assert m.tap(580, 565) and value(m, "refOn") == 1
    m.tap(260, 560)
    m.ui("pre")
    m.ui()
    near(m.r(V + 32, "d"), (0.5 - 1 / 63))
    assert m.tap(763, 562)
    for b in (V, V + 128):
        assert not m.r(b + 120, "B") and not m.r(b + 122, "B")
    m.tap(421, 560)
    assert m.r(0x430606F8, "I") == 1
    for j in range(4):
        m.signals([[251 * 64 + 1008 * j] * 1000, [251 * 64] * 1000])
        m.ui()
    for b, dc in ((V, 0.375), (V + 128, 0)):
        assert m.r(b + 122, "B")
        for offset in (32, 64, 72):
            near(m.r(b + offset, "d"), dc)
    m.tap(60, 560)
    m.ui("pre")
    m.ui()
    assert m.r(MODE, "I") == 1 and not m.r(0x4305DC94, "I")
    assert [m.r(SYS + j, "I") for j in (0x60, 0x120, 0xE0, 0x1A0)] == old and m.r(
        SYS + 0x588, "B"
    ) == tb
    m.w(SYS + 0x9D8, "Q", 0)
    m.w(SYS + 0xA38, "Q", 0)
    m.tap(310, 213)
    m.ui("pre")
    assert m.r(MODE, "I") == 2 and m.r(SYS + 0x588, "B") == 32
    m.tap(60, 560)
    m.ui("pre")
    assert m.r(SYS + 0x588, "B") == tb
    m.w(SYS + 0x28, "B", 1)
    m.ui("pre")
    m.ui()
    assert m.tap(415, 155) and not m.r(MODE, "I")
    print(
        "Meter: two channels, DC, AC RMS, total RMS, Vpp, F, limits, drag, HOLD, REL, AVG 4, ROLL, range restore OK"
    )


def meter_reset():
    m = rig(watch=True)
    m.scene(11)
    assert m.tap(104, 81) and m.tap(780, 180)
    channels = (V, V + 128)

    def capture(dc):
        m.signals([[16000 + round(x * 4032)] * 320 for x in (dc, -dc)])
        m.ui()

    def waiting(count=0):
        for b in channels:
            assert m.r(b + 120, "B") == count and not m.r(b + 122, "B")

    def limits(lo, hi):
        for b, a, z in ((V, lo, hi), (V + 128, -hi, -lo)):
            assert m.r(b + 122, "B")
            near(m.r(b + 64, "d"), a)
            near(m.r(b + 72, "d"), z)

    for x in (1, -1, 0.25):
        capture(x)
    limits(-1, 1)
    # Exercise the installed touch gate. The release starts a new epoch.
    for event in (1, 2):
        m.w(TOUCH, "6hBB", 763, 562, 763, 562, 763, 562, event, int(event == 1))
        m.action("poll")
        assert m.r(TOUCH + 12, "B") == 0
        if event == 1:
            limits(-1, 1)
    waiting()
    lines = []

    def drawn(cpu, addr, size, data):
        y = cpu.reg_read(UC_ARM_REG_R1)
        ptr = cpu.reg_read(UC_ARM_REG_R2)
        lines.append((y, bytes(cpu.mem_read(ptr, 32)).split(b"\0", 1)[0]))

    text = BASE + 0x2CE7C
    hook = m.mem.hook_add(UC_HOOK_CODE, drawn, begin=text, end=text)
    m.ui()
    waiting()
    for y in (363, 425):
        assert lines.count((y, b"--")) == 2
    assert (561, "Сброшено".encode()) in lines
    m.w(tick, "I", m.r(tick, "I") + 700)
    m.ui()
    assert (561, "Сброс MIN/MAX".encode()) in lines
    m.mem.hook_del(hook)
    waiting()
    capture(0.75)
    limits(0.75, 0.75)
    capture(0.5)
    limits(0.5, 0.75)

    # Discard three pre-reset captures. Neither a repaint nor a partial
    # average may contribute to the first point after a reset.
    assert m.tap(411, 561)
    for _ in range(3):
        capture(-1)
    assert all(m.r(b + 120, "B") == 3 for b in channels)
    assert m.tap(763, 562)
    for j in range(4):
        m.ui()
        waiting(j)
        capture(1)
    limits(1, 1)
    assert m.tap(411, 561) and m.tap(580, 565) and m.tap(260, 560)
    assert m.tap(763, 562)
    capture(-0.25)
    waiting()
    assert value(m, "refOn") and m.r(0x430606F0, "I")
    # Reset again while paused with a more recent frame already buffered.
    assert m.tap(763, 562) and m.tap(260, 560)
    m.ui()
    waiting()
    capture(-0.5)
    limits(-0.5, -0.5)
    m.w(SYS + 0x3C, "B", 1)
    assert m.tap(763, 562)
    m.ui()
    waiting()
    m.w(SYS + 0x3C, "B", 0)
    m.w(SYS + 0x102, "B", 0)
    capture(0.5)
    assert m.r(V + 122, "B") and not m.r(V + 128 + 122, "B")
    m.w(SYS + 0x102, "B", 1)
    capture(0.5)
    limits(0.5, 0.5)
    print("Meter reset: real touch, fresh DC limits, AVG 4, HOLD, REL, STOP and CH2 re-enable OK")


def roll_strip(m):
    # Exit the inner Roll loop after one synthetic strip. Preserve the
    # branch through roll_start and the stock dispatcher around it.
    for pc in (0x417E4, 0x3C9F4, 0x1542C, 0x3F910, 0x3F8E0):
        m.stub(pc, m.service)
    m.stub(0x49B08, lambda *_: m.w(TOUCH + 21, "B", 1))


def trigger():
    m = rig(watch=True)
    m.scene(17)
    assert m.tap(208, 190)
    assert m.r(T, "I") == 1 and m.r(T + 28, "I") == 4
    m.tap(216, 440)
    assert m.r(T + 28, "I") != 4
    m.tap(380, 440)
    assert m.r(T + 28, "I") == 4
    old = m.r(T + 4, "I")
    m.tap(449, 390)
    assert m.r(T + 4, "I") > old
    m.tap(200, 390)
    assert m.r(T + 4, "I") == old
    for mode, x in [(1, 100), (2, 200), (3, 300)]:
        m.scene(17)
        m.tap(201, 141 + 47 * mode)
        m.scene(5)
        m.ui("pre")
        assert m.r(T, "I") == mode and m.r(T + 20, "I") == 1 and m.r(T + 24, "I") == x, (
            mode,
            m.r(T + 24, "I"),
        )
    m.scene(17)
    m.tap(202, 327)
    m.scene(5)
    m.ui("pre")
    assert m.r(T, "I") == 4 and not m.r(T + 20, "I")
    m.w(SYS + 0x530, "Q", 10000000000)
    m.signals([[8000 if 300 <= i % 640 < 345 else 24000 for i in range(2000)]] * 2)
    m.ui("pre")
    assert m.r(T + 20, "I")
    m.waves()
    m.w(SYS + 0x530, "Q", 100000000)
    m.scene(17)
    m.tap(200, 185)
    m.scene(5)
    m.w(SYS + 0x27A, "B", 1)
    for threshold, want in [(100, 0), (50, 1)]:
        m.w(T + 4, "I", threshold)
        m.w(SYS + 0x3C, "B", 0)
        # Enter the real single-shot completion block with its saved register frame.
        c = m.mem
        c.reg_write(UC_ARM_REG_SP, SP - 40)
        m.w(SP - 4, "I", RET)
        c.reg_write(UC_ARM_REG_R5, SYS)
        c.emu_start(BASE + 0x417B0, RET, count=1000000)
        assert c.reg_read(UC_ARM_REG_PC) == RET and c.reg_read(UC_ARM_REG_SP) == SP
        assert m.r(SYS + 0x3C, "B") == want
    m.w(SYS + 0x3C, "B", 0)
    m.w(SYS + 0x27A, "B", 0)
    m.scene(17)
    m.tap(212, 146)
    m.scene(5)
    for init, name, result in [
        (310, "channel1", 250),
        (270, "channel0", 310),
        (265, "channel1", 270),
    ]:
        m.w(SYS + 0x27E, "H", init)
        m.w(0x42E61FF8 + (0x5F2 if name == "channel1" else 0x5E8), "B", 2)
        m.run(0x53940)
        assert m.r(SYS + 0x27E, "h") == result
    # Different vertical midpoints and duties. The selected T follows
    # CH2 by +27 pixels, even if both zeros were dragged after capture.
    m.w(SYS + 0x60, "I", 218)
    m.w(SYS + 0x120, "I", 284)
    m.w(0x40076F34, "IiIi", 1_000_000, 180, 1_000_000, 266)
    m.signals([[64*(hi if i%100 < duty else lo) for i in range(2000)]
               for lo,hi,duty in ((200,280,25),(106,306,75))])
    for e in [1, 2]:
        m.w(0x42E61FF8 + 0x70, "B", e)
        m.run(0x52280)
    assert (m.r(SYS + 0x60, "I"), m.r(SYS + 0x120, "I"), m.r(SYS + 0x27E, "H")) == (191, 311, 270 + 27)
    m.w(SYS + 0x28, "B", 1)
    m.w(SYS + 0x27A, "B", 1)
    m.w(SYS + 8, "H", 800)
    m.stub(0x3C520, lambda *_: m.w(SYS + 0x38, "B", 1))
    m.stub(0x3BEB4, m.service)
    roll_strip(m)
    for count, stop in [(799, 0), (800, 1)]:
        m.w(TOUCH + 21, "B", 0)
        m.w(SYS + 0x700, "I", count)
        m.action("sample_scope")
        assert m.r(SYS + 0x3C, "B") == stop
    print(
        "TRI: time/div, GAP, interval, skip, video, single GAP and ROLL gates, centering, channel level memory OK"
    )


def indicators():
    m = rig(watch=True)
    rf = p["rfCache"]
    assert m.r(rf+16, "I") == m.r(rf+20, "I") == 2  # unresolved step
    assert m.r(rf+112, "I") == m.r(rf+116, "I") == 6  # sine, no plateaux
    m.scene(11)
    assert m.tap(150, 210)
    m.scene(5)
    m.ui()
    assert m.r(rf+112, "I") == m.r(rf+116, "I") == 1
    for pos in (96,104):
        near(m.r(rf+pos, "d")/1e6, math.asin(.8)*.4/math.pi, .0005)
    m.scene(11)
    assert m.tap(58, 210)
    m.scene(5)
    # Keep every pixel under the former overlay intact at normal and low charge.
    row = b"\xa5\x5a" * 170
    starts = [VRAM + (y * 1022 + 762) * 2 for y in range(49, 76)]
    for addr in starts:
        m.mem.mem_write(addr, row)
    for mv in (3460, 4010):
        m.w(0x42E68C94, "fff", mv / 40, 0.0, 0.0)
        m.w(tick, "I", m.r(tick, "I") + 800)
        m.ui()
        assert all(m.mem.mem_read(addr, len(row)) == row for addr in starts)
    assert b"<2DT" not in block[DISK:DISK+END-EXT]
    assert b"Battery on plot" not in panel and "Заряд на графике".encode() not in panel
    m.scene(6)
    for x in (460, 636):
        assert m.tap(x, 215) and m.tap(x, 310)
        assert not m.tap(x, 311) and not m.tap(x, 445)
        assert not m.writes and value(m, "rfOptions") == 15
    m.scene(11)
    for want in (14, 15):
        assert m.tap(612, 80)
        assert value(m, "rfOptions") == want
    m.scene(16)
    for mode in (1, 2, 3, 0):
        assert m.tap(112+76*mode, 302)
        assert m.r(0x43BE1000, "I") == (2 if mode else 0)
    assert not m.writes and value(m, "rfOptions") == 15
    print("Rise/fall numeric, plateau and sparse flags, no plot battery readout or switch OK")


def restore():
    m = rig()
    m.scene(11)
    for x in (612, 697):
        for y in (80, 310):
            assert m.tap(x,y)
    assert not value(m, "rfOptions")
    m.scene(6)
    m.tap(630, 118)
    assert value(m, "resumeOn") == 1 and m.writes == ["/T4RUN1.CFG"]
    # The retired plot battery flag in a valid T4 setup must not cause
    # a write or change the remaining R/F switch.
    cfg = bytearray(m.files["/T4RUN1.CFG"])
    cfg[28] |= 2
    cfg[29] = 0  # old T4 padding
    struct.pack_into("<I", cfg, 64, zlib.crc32(cfg[:64]))
    legacy = rig({"/T4RUN1.CFG": bytes(cfg)})
    legacy.ui()
    assert value(legacy, "resumeOn") and not value(legacy, "rfOptions") and not legacy.writes
    m.scene(5)
    m.w(SYS + 0x41, "B", 6)
    m.w(tick, "I", 7100)
    m.w(g["gen_enabled"], "I", 1)
    m.w(GEN0, "I", 570)
    m.w(TOUCH + 13, "B", 1)
    m.ui()
    assert len(m.writes) == 1
    m.w(TOUCH + 13, "B", 0)
    m.ui()
    assert m.writes[-1] == "/T4RUN0.CFG"
    m.w(tick, "I", 8500)
    m.ui()
    assert len(m.writes) == 2
    m.w(SYS + 0x41, "B", 8)
    m.failure = True
    m.ui()
    assert len(m.writes) == 2
    m = rig(m.files)
    assert m.r(SYS + 0x41, "B") == 6 and m.r(GEN0, "I") == 570 and m.r(g["gen_enabled"], "I") == 0
    assert value(m, "rfOptions") == 0 and not m.writes
    dup = m.files.copy()
    dup["/T4RUN0.CFG"] = bytes(len(dup["/T4RUN0.CFG"]))
    alt = rig(dup)
    assert alt.r(SYS + 0x41, "B") == 4 and value(alt, "resumeOn") == 1
    m.w(GEN0, "I", 924)
    m.action("shutdown")
    assert m.events[-1] == 0x4A1B4 and m.writes[-1] == "/T4RUN1.CFG"
    m.scene(6)
    m.tap(455, 122)
    off = rig(m.files)
    assert not value(off, "resumeOn") and off.r(GEN0, "I") == 1000
    print(
        "Setup: opt-in, last settings, GEN off on restore, display flags, no drag writes, write error, CRC fallback, shutdown and opt-out OK"
    )


def bode():
    m = rig()
    m.run(0x2A184)
    for a in [0x3EF1C, 0x34454, 0x3CF0C]:
        m.stub(a, m.service)
    m.w(g["gen_enabled"], "I", 1)
    m.action("bode_enter")
    assert m.r(g["gen_enabled"], "I") == 0 and m.events[-1] == 0x4D18C
    m.w(GEN0, "I", 38425)
    m.w(TOUCH + 4, "hh", 85, 25)
    m.w(TOUCH + 12, "BB", 2, 0)
    m.run(0x55F2C)
    assert (
        m.events[-2:] == [0x4D18C, 0x3D6AC] and m.r(GEN0, "I") == 1000 and m.r(g["gen_enabled"], "I") == 1
    )
    print(
        "Bode: real exit gesture restores saved GEN state and calls hardware apply before redraw OK"
    )


def wizard(m):
    m.scene(18)
    assert m.tap(115, 441) and stage(m) == 1
    m.ui()


def entry(m, v):
    for c in str(v):
        j = 9 if c == "-" else 10 if c == "0" else int(c) - 1
        assert m.wizardTap(362 + j % 3 * 72, 188 + j // 3 * 36)
    assert m.wizardTap(745, 289)


def external():
    m = rig()
    wizard(m)
    assert m.wizardTap(600, 191) and stage(m) == 9 and not value(m, "armed")
    assert m.wizardTap(427, 277) and stage(m) == 1
    assert (
        m.wizardTap(600, 191)
        and m.wizardTap(819, 281)
        and stage(m) == 2
        and m.r(g["gen_enabled"], "I") == 1
    )
    assert m.wizardTap(744, 287) and value(m, "issue") == 2
    entry(m, 1030)
    assert value(m, "step") == 1
    assert m.wizardTap(627, 370) and value(m, "step") == 0
    for v in [1010, 760, 10, -740, -990, -500, 0, 500]:
        entry(m, v)
    assert (
        stage(m) == 5
        and value(m, "armed") == 0
        and m.r(g["gen_enabled"], "I") == 0
        and m.r(GEN0, "I") == 1000
    )
    assert m.writes == ["/T4GEN1.CAL"] and value(m, "live") == 3
    assert m.r(p["live"] + 8, "i") == -10
    u = rig(m.files)
    assert value(u, "live") == 3
    u.stub(0x4D1B4, u.service)
    u.w(GEN0 - 2, "B", 13)
    u.w(GEN0 + 8, "i", 500)
    u.action("gen_calc")
    assert value(u, "effectiveOff") == 490 and u.r(GEN0 + 8, "i") == 500
    u.w(GEN0 + 104, "I", 1)
    u.action("gen_calc")
    assert value(u, "effectiveOff") == 500
    u.w(GEN0 + 104, "I", 0)
    wizard(u)
    assert u.wizardTap(592, 232) and not value(u, "live")
    assert u.wizardTap(592, 232) and value(u, "live") == 3
    u.failure = True
    assert u.wizardTap(592, 232) and value(u, "issue") == 5 and value(u, "live") == 3
    u.failure = False
    assert u.wizardTap(824, 233) and value(u, "live") == 3
    assert u.wizardTap(824, 233) and not value(u, "live")
    v = rig()
    wizard(v)
    v.wizardTap(792, 193)
    v.wizardTap(818, 277)
    for i in [-1000, 0, 1000, 1000, -1000, -750, 750, 500, 500, -500, 0, 10, -10]:
        entry(v, i)
    assert stage(v) == 5 and value(v, "live") == 2 and v.writes == ["/T4GEN1.CAL"]
    print(
        "GEN: confirmation, cancel, external DC and DC+AC, edit, verify, correction and coefficient binding, enable/disable, I/O error, reset OK"
    )


def gen_pair(m, dc1, dc2, peak1=0, peak2=0, *, fine=False, frames=5, vavg=None):
    """Fresh paired Q6 records, optionally with separate stock Vavg readings, in mV."""
    gain = m.r(SYS + 0x41, "B")
    assert gain in ((9, 10, 11) if fine else (4,))
    div = (5 << (11 - gain)) if fine else 1000
    ydiv = m.r(SYS + 0x20, "H")
    assert ydiv == 63
    channels = []
    for k, (dc, peak) in enumerate(((dc1, peak1), (dc2, peak2))):
        assert m.r(SYS + 0x41 + 196 * k, "B") == gain
        zero = m.r(SYS + 0x60 + 192 * k, "I")
        assert zero == 251
        levels = [zero * 64 + round(mv * ydiv * 64 / div) for mv in (dc + peak, dc - peak)]
        channels.append([levels[(i // 8) % 2] for i in range(64)])
        m.w(SYS + 0x50 + 192 * k, "Q", div * 1000)
        m.w(SYS + 0x9B8 + 96 * k, "q", (dc if vavg is None else vavg[k]) * 1000)
        m.w(SYS + 0x9D0 + 96 * k, "Q", 2 * peak * 1000)
        m.w(SYS + 0x9D8 + 96 * k, "q", 1000000 if peak else 0)
    for _ in range(frames):
        m.signals(channels)
        m.w(tick, "I", m.r(tick, "I") + 250)
        m.ui()


def paired_coarse(m, bias1, bias2):
    # A real +5 mV GEN offset and (+5, -6) mV input offsets give +10/-1 mV.
    # The source offset must survive the channel-agreement check.
    for dc, ac in ((0, 0), (-1000, 0), (1000, 0), (0, 1000), (0, 1000), (-750, 0), (750, 0)):
        assert stage(m) == 2 and m.r(GEN0 + 8, "i") == dc
        gen_pair(m, dc + 5 + bias1, dc + 5 + bias2, ac, ac)
    assert stage(m) == 4 and -6 <= m.r(p["live"] + 8, "i") <= -4
    for dc, ac in ((500, 0), (0, 500), (0, 500)):
        gen_pair(m, dc + bias1, dc + bias2, ac, ac)
    assert stage(m) == 4 and value(m, "step") == 3


def paired_fine(m):
    # The two inputs agree on the fine range. Never carry the coarse bias here.
    gen_pair(m, 0, 0, fine=True)
    for _ in range(2):
        gen_pair(m, 0, 0, 10, 10, fine=True)
    assert stage(m) == 5 and value(m, "live") == 5 and not value(m, "armed")


def automatic():
    m = rig()
    wizard(m)
    for _ in range(2):
        m.wizardTap(550, 96)
    assert value(m, "inputMode") == 2
    assert m.wizardTap(420, 232) and stage(m) == 9 and not value(m, "armed")
    assert m.wizardTap(810, 278)
    assert stage(m) == 6 and m.r(g["gen_enabled"], "I") == 0
    gen_pair(m, 5, -6)
    for _ in range(2):
        gen_pair(m, 0, 0, fine=True)
    assert stage(m) == 7 and m.writes == ["/T4Z121.CAL"]
    assert struct.unpack_from("<i", m.files["/T4Z121.CAL"], 12)[0] == 5
    m.wizardTap(408, 194)
    m.wizardTap(810, 278)
    assert value(m, "zeroUsed") == 1 and value(m, "armed")
    paired_coarse(m, 5, -6)
    paired_fine(m)
    assert (
        m.writes == ["/T4Z121.CAL", "/T4GEN1.CAL"]
        and m.r(SYS + 0x588, "B") == 26
        and m.r(g["gen_enabled"], "I") == 0
    )
    assert value(rig(m.files.copy()), "live") == 5
    v = rig()
    wizard(v)
    v.wizardTap(550, 96)
    v.wizardTap(550, 96)
    v.wizardTap(407, 187)
    v.wizardTap(812, 272)
    v.w(tick, "I", 15000)
    v.ui()
    assert stage(v) == 8 and not value(v, "armed") and v.r(g["gen_enabled"], "I") == 0
    v.wizardTap(410, 213)
    assert value(v, "inputMode") == 0 and stage(v) == 9 and not value(v, "armed")
    v.wizardTap(812, 272)
    assert value(v, "armed")
    v.wizardTap(880, 24)
    assert not value(v, "armed") and not stage(v) and not v.writes and v.r(g["gen_enabled"], "I") == 0
    print(
        "GEN: automatic zero and CH1+CH2 fit/verify, timeout, fallback to one channel and exit restore OK"
    )


def gen_record(source, gain, bias, ac_gain=1000000):
    body = struct.pack("<III5i", 0x31434750, 1, zlib.crc32(bytes(12)), source, gain, bias, ac_gain, 0)
    return body + struct.pack("<I", zlib.crc32(body))


def paired_headroom():
    # +5 mV source, +16/+5 mV on the coarse range only. After the DC
    # retry the AC centre is still -11 mV. A -21 mV plateau must fit.
    m = rig()
    m.w(SYS + 0x27E, "H", 293)
    wizard(m)
    for _ in range(2):
        m.wizardTap(550, 96)
    assert m.wizardTap(408, 194) and stage(m) == 9
    m.ui()
    m.screen("auto-gen-confirm")
    assert m.wizardTap(810, 278)
    for dc, ac in ((0, 0), (-1000, 0), (1000, 0), (0, 1000), (0, 1000), (-750, 0), (750, 0)):
        gen_pair(m, dc + 21, dc + 10, ac, ac)
    assert m.r(p["live"] + 8, "i") == -16 and value(m, "pairZero", "i") == 11
    for dc, ac in ((500, 0), (0, 500), (0, 500)):
        gen_pair(m, dc + 5, dc - 6, ac, ac)
    assert value(m, "fineGain") == 10
    gen_pair(m, -11, -11, fine=True)
    gen_pair(m, 0, 0, fine=True)
    gen_pair(m, -11, -11, 10, 10, fine=True, frames=1)
    assert m.r(SYS + 0x27E, "H") in (181, 182) and not value(m, "stable")
    for _ in range(2):
        gen_pair(m, -11, -11, 10, 10, fine=True)
    assert value(m, "acRetries") == 1 and not m.writes
    assert m.r(SYS + 0x27E, "H") == 251
    for dc, ac in ((500, 0), (0, 500), (0, 500)):
        gen_pair(m, dc + 16, dc + 5, ac, ac)
    paired_fine(m)
    assert m.r(SYS + 0x27E, "H") == 293
    assert m.r(p["live"] + 8, "i") == -5 and m.r(p["live"] + 16, "i") == 0
    m.ui()
    m.screen("auto-gen-dual")
    print("GEN: 11 mV range shift, 20 mVpp headroom and independent DC/AC retries OK")


def paired_legacy_zero():
    # Both files contain the same 3 mV zero. Source 4 uses stock Vavg,
    # source 5 uses the paired Q6 mean. Exercise the file reader on boot.
    for source, corrected in ((4, 7), (5, 1)):
        files = {"/T4Z121.CAL": gen_record(source, 11, 3)}
        m = rig(files.copy())
        wizard(m)
        for _ in range(2):
            m.wizardTap(550, 96)
        assert m.wizardTap(408, 194) and m.wizardTap(810, 278)
        assert value(m, "zeroUsed") == 1
        gen_pair(m, 4, 4, vavg=(9, 11))
        assert value(m, "step") == 1 and m.r(p["before"] + 4, "i") == corrected
        assert m.wizardTap(880, 24) and not m.writes and m.files == files
    print("GEN: legacy paired zero uses Vavg, new paired zero uses Q6 OK")


def paired_errors():
    old = gen_record(1, 968992, -4, 1001502)
    files = {"/T4GEN1.CAL": old}
    m = rig(files.copy())

    def unchanged():
        assert m.mem.mem_read(p["live"], 20) == old[12:-4]
        assert m.files == files and not m.writes

    unchanged()
    wizard(m)
    for _ in range(2):
        m.wizardTap(550, 96)

    def begin():
        assert m.wizardTap(408, 194) and m.wizardTap(810, 278)
        assert value(m, "inputMode") == 2 and not value(m, "zeroUsed")

    def reject(*pair, **options):
        step = value(m, "step")
        gen_pair(m, *pair, **options)
        if stage(m) != 8:
            # A rejected point may wait for a better frame until the timeout.
            assert value(m, "step") == step
            m.w(tick, "I", m.r(tick, "I") + 8001)
            m.ui()
        assert stage(m) == 8 and not value(m, "armed")
        unchanged()
        assert not m.r(g["gen_enabled"], "I") and m.wizardTap(880, 24)
        wizard(m)

    begin()
    reject(10, -7)  # initial difference exceeds 16 mV
    begin()
    gen_pair(m, 0, 0)
    gen_pair(m, -100, -100)
    assert value(m, "step") == 2
    reject(100, 100)  # two physical 10x probes agree but report only 200 mV span
    begin()
    for delta in (-6, 6, -6, 6):
        gen_pair(m, delta, -delta, frames=1)
    reject(0, 0, frames=1)  # perfectly stable sum conceals a 12 mV spread on each input
    begin()
    m.w(SYS + 0x104, "B", 1)  # CH2 probe setting changed during acquisition
    gen_pair(m, 0, 0, frames=1)
    assert value(m, "validInputs") == 1 and not value(m, "stable")
    reject(0, 0)
    for ch2 in (0, -987):  # missing CH2, then drift hidden by a small raw difference
        begin()
        gen_pair(m, 10, -1)
        reject(-990, ch2)
    begin()
    paired_coarse(m, 5, -6)
    reject(5, -6, fine=True)  # a fresh 11 mV difference is unacceptable here

    begin()
    gen_pair(m, 10, -1)
    assert m.wizardTap(880, 24) and not value(m, "armed")
    unchanged()
    wizard(m)
    begin()
    paired_coarse(m, -6, 5)
    paired_fine(m)
    assert m.writes == ["/T4GEN0.CAL"] and m.files["/T4GEN1.CAL"] == old
    assert value(rig(m.files.copy()), "live") == 5
    print("GEN: paired offsets, disconnection, drift, fine limits, cancel and reversed bias OK")


def syscal():
    m = rig()
    m.stub(0x42CF0, m.service)

    def capture(f, a, b, c, d):
        y = m.r(GEN0 + 64, "I")
        m.w(SYS + 0x8F8, "i", int((8300 * 0.1 + y * 0.2 + 2) * 1000))

    m.stub(0x419CC, capture)

    def check(a, b, c):
        x, y, z = struct.unpack("<III", struct.pack("<fff", a, b, c))
        m.mem.reg_write(UC_ARM_REG_R1, y)
        m.mem.reg_write(UC_ARM_REG_R2, z)
        m.run(g["qualify"] - BASE, x)
        return m.mem.reg_read(UC_ARM_REG_R0)

    assert check(0.1, 0.2, 2) == 1 and value(m, "rejected") == 0
    assert check(0.1, 0.3, 2) == 0 and value(m, "rejected") == 1
    assert check(0.1, float("nan"), 2) == 0 and check(0, 0, 0) == 0
    for coefficient, accept in ((0.3, False), (0.2, True)):
        # ABI at the stock store instruction, including the original VFP frame.
        c = m.mem
        mem = 0x40B00000
        m.w(mem, "III", 0, 0, 0)
        m.w(SP - 4, "I", RET)
        for r, n in [
            (UC_ARM_REG_SP, SP - 72),
            (UC_ARM_REG_R0, mem),
            (UC_ARM_REG_R2, mem),
            (UC_ARM_REG_R6, GEN0),
            (UC_ARM_REG_R10, TOUCH),
            (UC_ARM_REG_R5, 0),
        ]:
            c.reg_write(r, n)
        for reg, num in ((0, 0.1), (1, coefficient), (8, 2.0)):
            c.reg_write(UC_ARM_REG_D0 + reg, struct.unpack("<Q", struct.pack("<d", num))[0])
        count = m.events.count(0x4472C)
        c.emu_start(BASE + 0x4F0A4, RET, count=1000000)
        assert c.reg_read(UC_ARM_REG_PC) == RET and c.reg_read(UC_ARM_REG_SP) == SP
        assert m.events.count(0x4472C) - count == int(accept)
        assert bytes(c.mem_read(mem, 12)) == (
            struct.pack("<fff", 0.1, 0.2, 2.0) if accept else bytes(12)
        )
    print(
        "GEN: SysCal gate accepts matching synthetic response, rejects mismatches, NaN and zero coefficients OK"
    )


if __name__ == "__main__":
    print("T10 SHA256", sha(block))
    for check in (
        loader,
        meter,
        meter_reset,
        trigger,
        indicators,
        restore,
        bode,
        external,
        automatic,
        paired_headroom,
        paired_legacy_zero,
        paired_errors,
        syscal,
    ):
        check()
    print("All T10 panel checks passed. No physical peripheral was exercised.")
