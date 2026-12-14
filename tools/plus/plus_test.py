"""Trace exported T5 ARM functions from the ISO. Run with assertions enabled.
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
from plus.extend import DISK, END, EXT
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
        ranges = [(EXT, EXT + len(panel))] + [
            (0x43000000 + a, 0x43000000 + b)
            for a, b in (
                (0x5AE74, 0x5B620),
                (0x5C0CC, 0x5C390),
                (0x5D17C, 0x5D200),
                (0x5D240, 0x5DC40),
                (0x5DC80, 0x5DCE0),
                (0x5EE48, 0x5EE80),
                (0x5F870, 0x5FD60),
                (0x6018C, 0x601A6),
                (0x606D0, 0x60820),
                (0x61258, 0x61432),
                (0x61964, 0x6196C),
                (0x61EB8, 0x62534),
                (0x62588, 0x6258D),
                (0x62710, 0x62748),
                (0x62770, 0x62798),
                (0x628A2, 0x62E30),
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
    good = rig()
    assert not good.files
    assert good.r(g["required_crc"], "I") == zlib.crc32(block[DISK : DISK + END - EXT])
    print("Boot: CRC32 and flash error fallback, no startup writes OK")


def meter():
    m = rig(watch=True)
    m.scene(11)
    assert not m.tap(384, 145)
    m.w(TOUCH, "6hBB", 607, 76, 607, 76, 607, 76, 2, 0)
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
    assert m.tap(691, 111) and value(m, "sel") == 1
    assert m.event(767, 110, 1) and m.event(272, 160, 0, 767, 110)
    assert m.event(272, 160, 2, 767, 110) and value(m, "xwin") == 152 and value(m, "ywin") == 138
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
    assert m.tap(635, 76) and m.tap(780, 180)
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
    m.w(SYS + 0x60, "I", 218)
    m.w(SYS + 0x120, "I", 284)
    for e in [1, 2]:
        m.w(0x42E61FF8 + 0x70, "B", e)
        m.run(0x52280)
    assert m.r(SYS + 0x60, "I") == m.r(SYS + 0x120, "I") == 251 and m.r(SYS + 0x27E, "H") == 237
    m.w(SYS + 0x28, "B", 1)
    m.w(SYS + 0x27A, "B", 1)
    m.w(SYS + 8, "H", 800)
    m.stub(0x419CC, m.service)
    for count, stop in [(799, 0), (800, 1)]:
        m.w(SYS + 0x700, "I", count)
        m.action("sample_scope")
        assert m.r(SYS + 0x3C, "B") == stop
    print(
        "TRI: time/div, GAP, interval, skip, video, single GAP and ROLL gates, centering, channel level memory OK"
    )


def indicators():
    m = rig(watch=True)
    rf = bytes(m.mem.mem_read(0x43062718, 48))
    assert rf.count(b"<2DT") == 2 and rf.count(b"71.2us") == 2, rf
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
    assert not any(block[DISK + 0x43061C96 - EXT : DISK + 0x43061EB8 - EXT])
    assert b"Battery on plot" not in panel and "Заряд на графике".encode() not in panel
    m.scene(6)
    for x, want in [(460, 1), (636, 0)]:
        assert m.tap(x, 215) and not m.tap(x, 315)
        assert value(m, "rfOff") == want
    print("Rise/fall numeric and <2DT indicators, no plot battery readout or switch OK")


def restore():
    m = rig()
    m.scene(6)
    m.tap(450, 215)
    m.tap(630, 118)
    assert value(m, "resumeOn") == 1 and m.writes == ["/T4RUN1.CFG"]
    # The retired plot battery flag in a valid T4 setup must not cause
    # a write or change the remaining R/F switch.
    cfg = bytearray(m.files["/T4RUN1.CFG"])
    cfg[28] |= 2
    struct.pack_into("<I", cfg, 64, zlib.crc32(cfg[:64]))
    legacy = rig({"/T4RUN1.CFG": bytes(cfg)})
    legacy.ui()
    assert value(legacy, "resumeOn") and value(legacy, "rfOff") and not legacy.writes
    m.scene(5)
    m.w(SYS + 0x41, "B", 6)
    m.w(tick, "I", 7100)
    m.w(GEN0 + 100, "B", 1)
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
    assert m.r(SYS + 0x41, "B") == 6 and m.r(GEN0, "I") == 570 and m.r(GEN0 + 100, "B") == 0
    assert value(m, "rfOff") == 1 and not m.writes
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
    m.w(GEN0 + 100, "B", 1)
    m.run(0x3F034)
    m.w(GEN0, "I", 38425)
    m.w(GEN0 + 100, "B", 0)
    m.w(TOUCH + 4, "hh", 85, 25)
    m.w(TOUCH + 12, "BB", 2, 0)
    m.run(0x55F2C)
    assert (
        m.events[-2:] == [0x4D18C, 0x3D6AC] and m.r(GEN0, "I") == 1000 and m.r(GEN0 + 100, "B") == 1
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
        and m.r(GEN0 + 100, "B") == 1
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
        and m.r(GEN0 + 100, "B") == 0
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


def capture(m, dc=0, square=0):
    fullscale = 1000 if square >= 50 else 50
    n = 64
    samples = [
        251 * 64 + round((square if i % 16 < 8 else -square) * 4032 / fullscale) for i in range(n)
    ]
    m.signals([samples, samples])
    for k in [0, 1]:
        m.w(SYS + 0x9B8 + 96 * k, "q", dc * 1000)
        m.w(SYS + 0x9D8 + 96 * k, "q", 1000000 if square else 0)
        m.w(SYS + 0x50 + 192 * k, "Q", fullscale * 1000)
    for j in range(5):
        m.w(tick, "I", m.r(tick, "I") + 250)
        m.w(FRAME, "I", m.r(FRAME, "I") + 1)
        m.ui()


def automatic():
    m = rig()
    wizard(m)
    for _ in range(2):
        m.wizardTap(550, 96)
    assert value(m, "inputMode") == 2
    m.wizardTap(420, 232)
    assert stage(m) == 6 and m.r(GEN0 + 100, "B") == 0
    for _ in range(3):
        capture(m)
    assert stage(m) == 7 and m.writes == ["/T4Z121.CAL"]
    m.wizardTap(408, 194)
    m.wizardTap(810, 278)
    assert value(m, "zeroUsed") == 1 and value(m, "armed")
    for dc, ac in [
        (-1000, 0),
        (0, 0),
        (1000, 0),
        (0, 1000),
        (0, 1000),
        (-750, 0),
        (750, 0),
        (500, 0),
        (0, 500),
        (0, 500),
        (0, 0),
        (0, 10),
        (0, 10),
    ]:
        capture(m, dc, ac)
    assert stage(m) == 5 and value(m, "live") == 5 and not value(m, "armed"), (
        stage(m),
        value(m, "step"),
        value(m, "issue"),
    )
    assert (
        m.writes == ["/T4Z121.CAL", "/T4GEN1.CAL"]
        and m.r(SYS + 0x588, "B") == 26
        and m.r(GEN0 + 100, "B") == 0
    )
    v = rig()
    wizard(v)
    v.wizardTap(550, 96)
    v.wizardTap(550, 96)
    v.wizardTap(407, 187)
    v.wizardTap(812, 272)
    v.w(tick, "I", 15000)
    v.ui()
    assert stage(v) == 8 and not value(v, "armed") and v.r(GEN0 + 100, "B") == 0
    v.wizardTap(410, 213)
    assert value(v, "inputMode") == 0 and stage(v) == 9 and not value(v, "armed")
    v.wizardTap(812, 272)
    assert value(v, "armed")
    v.wizardTap(880, 24)
    assert not value(v, "armed") and not stage(v) and not v.writes and v.r(GEN0 + 100, "B") == 0
    print(
        "GEN: automatic zero and CH1+CH2 fit/verify, timeout, fallback to one channel and exit restore OK"
    )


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
    print("T5 SHA256", sha(block))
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
        syscal,
    ):
        check()
    print("All T5 emulator checks passed. No physical peripheral was exercised.")
