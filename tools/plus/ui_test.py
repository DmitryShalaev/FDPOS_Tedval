"""Exercise the actual GT911 latch, acquisition dispatcher and panel drawing."""

from unicorn import UC_HOOK_BLOCK, UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_R0

from plus.armtest import BASE, SYS, TOUCH
from plus.extend import EXT, GATE
from plus.lab import Rig, args, g
from plus.paths import ORIG, OUT
from plus.plus_test import FRAME, MODE, T, V, entry, near, rig, roll_strip, stage, tick, value, wizard


def gt911(m):
    """Only the physical I2C register read and acknowledgement are mocked."""
    def read(_, reg, buf, size, unused):
        if reg == 0x814E:
            assert size == 1
            m.w(buf, "B", 0x80 | int(point is not None))
        else:
            assert reg == 0x8150 and size == 4
            m.w(buf, "HH", *point)
        return 0

    def sample(pos, elapsed=16):
        nonlocal point
        point = pos
        m.w(tick, "I", (m.r(tick, "I") + elapsed) & 0xFFFFFFFF)
        m.run(0x498E4)

    point = None
    m.stub(0x498D4, read)
    m.stub(0x498C4, lambda *_: 0)
    return sample


def pointer():
    for image, patched in [(ORIG.read_bytes(), False), (OUT.read_bytes(), True)]:
        m = Rig(image)
        sample = gt911(m)
        sample((1022, 600))
        assert (m.r(TOUCH, "H"), m.r(TOUCH + 2, "H")) == ((1021, 599) if patched else (1022, 600))
        m.w(tick, "I", 0xFFFFFFF0)
        m.w(0x42E68C70, "I", 0xFFFFFFF0)
        sample(None, 15)
        assert m.r(TOUCH + 13, "B") == 1
        sample(None, 1)
        assert m.r(TOUCH + 13, "B") == int(not patched)
    assert m.start()
    m.scene(11)
    assert m.tap(104, 81)
    updates = []
    m.stub(0x3CDC0, lambda *_: updates.append(1))
    for pos in [(782, 71), (272, 160), (272, 160), None]:
        sample(pos)
        assert m.r(TOUCH + 4, "H") == 782
        m.action("poll")
    assert (value(m, "xwin"), value(m, "ywin")) == (152, 138)
    assert len(updates) == 1 and not value(m, "grab")
    # Even a quick release that moved outside the window must not open it.
    m.event(245, 227, 1)
    m.event(510, 225, 2, 245, 227)
    m.event(407, 158, 1)
    m.event(0, 0, 2, 0, 0)  # USB cancellation clears both latched points.
    assert m.r(MODE, "I") == 1
    m.event(393, 158, 1)
    m.event(389, 158, 2, 393, 158)
    assert m.r(MODE, "I") == 1
    assert m.tap(245, 227)
    m.event(935, 560, 1)
    m.event(760, 560, 2, 935, 560)
    assert m.r(MODE, "I") == 2
    print("GT911: 16 ms including wrap, LCD limits, real press/move/up, no stationary redraw OK")


def menus():
    m = rig()
    m.scene(17)
    assert m.tap(208, 190)
    m.w(T + 20, "II", 1, 123)
    m.w(SYS + 0x570, "Q", 456)
    for pos in [(195, 86), (208, 190), (330, 445), (305, 390), (270, 212)]:
        assert m.tap(*pos)
        assert m.r(T + 20, "I") == 1 and m.r(T + 24, "I") == 123 and m.r(SYS + 0x570, "Q") == 456
    m.event(208, 220, 1)
    m.event(208, 205, 2, 208, 220)
    assert m.r(T, "I") == 1 and m.r(T + 24, "I") == 123
    m.scene(6)
    m.tap(562, 118)
    m.tap(561, 216)
    m.event(558, 218, 1)
    m.event(565, 218, 2, 558, 218)
    assert not m.writes and value(m, "rfOptions") == 15
    m.scene(11)
    m.w(BASE + 0x1D314, "B", 1)
    assert not m.tap(640, 95) and not m.tap(640, 94) and m.tap(640, 93)
    assert m.tap(104, 101) and not m.r(MODE, "I")
    assert m.tap(104, 100)
    assert m.r(MODE, "I") == 1
    for addr, data in [(0x42E68BE0, 0x00020001), (0x42E68BE4, 17), (0x42E68C74, 0x42E65418)]:
        m.w(addr, "I", data)
        m.ui()
        assert m.r(addr, "I") == data
    print("TRI and System gaps, Measure with Math, stock font state OK")


def panel_labels():
    # Inspect the actual text passed to the stock glyph renderer. It can
    # omit a title altogether if it does not fit the slot at any font size.
    m = rig()
    strings = {}

    def drawn(cpu, *_):
        x, y, ptr, _ = args(cpu)
        strings[x, y] = bytes(cpu.mem_read(ptr, 64)).split(b"\0", 1)[0].decode("utf-8")

    def paint():
        strings.clear()
        m.ui()
        return {(y, s) for (x, y), s in strings.items()}

    text = BASE + 0x2CE7C
    m.mem.hook_add(UC_HOOK_CODE, drawn, begin=text, end=text)
    m.scene(11)
    assert m.tap(104, 81) and m.tap(706, 72)  # compact meter, CH2
    assert {(67, "Вольтметр"), (106, "DC"), (103, "500.00 mV")} <= paint()
    assert m.tap(780, 180) and m.tap(580, 565) and m.tap(421, 560) and m.tap(60, 560)
    assert m.r(MODE, "I") == 1
    for language, title in ((3, "Вольтметр AVG 4"), (1, "Voltmeter AVG 4")):
        m.w(SYS + 0x7AC, "B", language)
        assert {(67, title), (106, "DC REL"), (103, "0.000 V")} <= paint()
        near(m.r(V + 128 + 32, "d"), 0.5)
    assert m.tap(925, 71) and not m.r(MODE, "I")

    # Functions (10), Files (12) and the scroll strip (19) leave the GEN
    # footer visible. The file browser and dedicated screens own the LCD.
    for window in (5, 6, *range(10, 20)):
        m.scene(window)
        assert (580, "0 V") in paint(), window
    for window in (20, 24, 26, 32, 36, 40):
        m.scene(window)
        assert (580, "0 V") not in paint(), window
    m.scene(10)
    m.w(SYS + 0x7AC, "B", 3)
    assert (580, "0 В") in paint()
    m.w(BASE + 0x1D315, "B", 2)
    assert (580, "0 В") not in paint()
    m.w(BASE + 0x1D315, "B", 0)
    for window in (7, 8, 9, 29, 30, 31):
        m.w(TOUCH + 24, "10B", window, 6, 1, 2, 3, 4, 5, 6, window, 0)
        if window == 8:
            m.w(TOUCH + 25, "B", 7)
            m.w(TOUCH + 32, "BB", 7, 8)
        assert {(580, "0 В"), (317, "15 мин")} <= paint()
        assert not m.tap(600, 116) and not m.writes
    m.w(TOUCH + 33, "B", 0)
    m.scene(18)
    for language, zero, on in ((3, "GEN 0 В", "GEN Вкл."), (1, "GEN 0 V", "GEN On")):
        m.w(SYS + 0x7AC, "B", language)
        assert {(383, zero), (383, on)} <= paint()
    count = m.events.count(0x4D18C)
    for x, y, x1, y1 in [(165, 380, 172, 380), (175, 380, 162, 380),
                         (180, 408, 180, 422), (173, 370, 173, 368)]:
        m.event(x, y, 1)
        m.event(x1, y1, 2, x, y)
    assert not m.r(g["gen_enabled"], "I") and not stage(m)
    assert m.events.count(0x4D18C) == count
    for x, want in ((230, 1), (90, 0)):
        count += 1
        assert m.tap(x, 391) and m.tap(x, 391)
        assert m.r(g["gen_enabled"], "I") == want and m.events.count(0x4D18C) == count
        assert ((580, "0 V") in paint()) == (not want)
        m.scene(10)
        assert ((580, "0 V") in paint()) == (not want)
        m.scene(18)
    print("GEN panel: explicit On and 0 V, idle readout, repeat taps and boundary drags OK")

    wizard(m)
    assert m.wizardTap(600, 191) and m.wizardTap(819, 281)
    entry(m, 1010)
    for language, close, back in ((1, "Exit", "Back"), (3, "Выход", "Назад")):
        m.w(SYS + 0x7AC, "B", language)
        assert {(64, close), (407, back)} <= paint()
    assert m.wizardTap(627, 370) and value(m, "step") == 0 and stage(m) == 2
    assert m.wizardTap(880, 24) and not stage(m)
    print("Compact meter REL/AVG and distinct GEN wizard Exit/Back labels in RU and EN OK")


def acquisition():
    m = rig(watch=True)
    m.scene(11)
    assert m.tap(104, 81) and m.tap(780, 180)
    m.stub(0x3BEB4, m.service)
    m.stub(0x41918, lambda *_: m.w(SYS + 0x3C, "B", 1))
    before = m.r(FRAME, "I")
    m.action("sample_scope")
    m.action("sample_scope")
    assert m.r(FRAME, "I") == before + 1
    m.ui()
    m.w(SYS + 0x3C, "B", 0)
    m.w(SYS + 0x28, "B", 1)
    m.w(SYS + 0x588, "B", 36)
    m.w(SYS + 8, "H", 800)
    m.w(SYS + 0x700, "I", 800)
    # A skipped Roll with the previous screen's counters is not a new record.
    m.w(SYS + 0x27A, "B", 1)
    for flag in (13, 21):
        m.w(TOUCH + flag, "B", 1)
        m.action("sample_scope")
        assert m.r(FRAME, "I") == before + 1 and not m.r(SYS + 0x3C, "B")
        m.w(TOUCH + flag, "B", 0)

    def sweep(*_):
        m.w(SYS + 0x38, "B", 1)
        m.w(SYS + 0x700, "I", columns)

    columns = 125
    roll_strip(m)
    m.stub(0x3C520, sweep)
    m.action("sample_scope")
    m.w(TOUCH + 21, "B", 0)
    m.ui("pre")
    m.ui()
    assert m.r(SYS + 0x588, "B") == 36 and not m.r(SYS + 0x3C, "B")
    assert m.r(FRAME, "I") == before + 1 and not m.r(V + 121, "B")
    assert m.tap(580, 560) and not value(m, "refOn")
    columns = 800
    m.w(SYS + 0x27A, "B", 0)
    assert m.tap(420, 560) and m.tap(760, 560)
    for j in range(4):
        for ch, sign in enumerate([1, -1]):
            m.w(SYS + 0x9A8 + ch * 96, "qqqq", 2000000, -2000000, sign * j * 250000, 1000000)
        m.action("sample_scope")
        for _ in range(2):
            m.ui("pre")
            m.ui()
            for b in (V, V + 128):
                assert m.r(b + 120, "B") == (j + 1) % 4
                assert m.r(b + 122, "B") == int(j == 3)
    for b, dc in ((V, 0.375), (V + 128, -0.375)):
        for i in [32, 64, 72]:
            near(m.r(b + i, "d"), dc)
    # Each record is pure DC. Across the four records AC and total RMS
    # must both be 1 V. The first record before HOLD must not leak
    # into the new group. Keep the last complete readings visible.
    for j in range(-1, 4):
        dc = 3000000 if j < 0 else (-1) ** j * 1000000
        m.w(SYS + 0x9A8, "qqqq", dc, dc, dc, 1000000)
        m.action("sample_scope")
        m.ui()
        if j < 3:
            assert m.r(V + 121, "B") == 1
            near(m.r(V + 32, "d"), 0.375)
        if j < 0:
            assert m.r(V + 120, "B") == 1
            assert m.tap(260, 560) and m.tap(580, 560) and value(m, "refOn")
            m.ui()
            assert m.tap(580, 560) and m.tap(260, 560)
            for b in (V, V + 128):
                assert m.r(b + 120, "B") == 0
                assert m.r(b + 121, "B") == 1
        else:
            assert m.r(V + 120, "B") == (j + 1) % 4
    for off, expected in ((32, 0), (40, 1), (48, 1), (56, 0)):
        near(m.r(V + off, "d"), expected)
    m.action("sample_scope")
    m.ui()
    m.w(SYS + 0x3F, "B", 1)
    m.action("sample_scope")
    m.ui()
    assert m.r(V + 120, "B") == 1 and not m.r(V + 122, "B")
    assert m.r(V + 128 + 120, "B") == 2 and m.r(V + 128 + 122, "B")
    m.w(SYS + 0x3F, "B", 0)
    m.w(SYS + 0x27A, "B", 1)
    m.action("sample_scope")
    m.ui()
    assert m.r(SYS + 0x3C, "B") == 1 and not m.r(V + 120, "B")
    for off in (32, 64, 72):
        near(m.r(V + off, "d"), -1)
    assert m.tap(760, 560)
    assert m.tap(60, 560) and m.tap(780, 180)
    m.ui()
    assert not m.r(V + 122, "B")
    print("Single/STOP, skipped and partial Roll, AVG 4 RMS, HOLD/REL, coupling and MIN/MAX OK")


def roll_numbers():
    """The oracle uses the individual samples, not RMS^2 - DC^2."""
    import math
    import statistics
    from plus.lab import p

    m = rig(watch=True)
    m.w(MODE, "I", 2)
    m.w(SYS + 0x28, "B", 1)
    m.w(SYS + 0x3C, "B", 0)
    m.w(0x430606F8, "I", 1)
    last = [[], []]
    for group in ([(3000000, 4000000), (-600000, 800000), (0, 250000), (0, 0)],
                  [(150000001, 0), (149999999, 0)] * 2,
                  [(1234567, 0)] * 4):
        history = [[], []]
        for j, (mean, ac) in enumerate(group):
            rms = math.isqrt(mean * mean + ac * ac)
            assert rms * rms == mean * mean + ac * ac
            for k, dc in enumerate((mean, -mean)):
                history[k].extend([dc - ac, dc + ac])
                m.w(SYS + 0x9A8 + k * 96, "7q", dc + ac, dc - ac, dc, rms, dc + ac, 2 * ac,
                    123450 + k * 1000 + j)
            m.run(p["rollValues"] - BASE)
            for k, samples in enumerate(history):
                base = V + k * 128
                assert m.r(base + 120, "B") == (j + 1) % 4
                if j == 3:
                    last[k] = [statistics.mean(samples) * 1e-6,
                               math.sqrt(statistics.mean(v*v for v in samples)) * 1e-6,
                               statistics.pstdev(samples) * 1e-6,
                               statistics.mean(2 * a for _, a in group) * 1e-6, 123.453 + k]
                assert m.r(base + 121, "B") == bool(last[k])
                if last[k]:
                    for i, expected in enumerate(last[k]):
                        addr = 0x43060808 + 8 * k if i == 4 else base + 32 + 8 * i
                        near(m.r(addr, "d"), expected, 1e-11)
    print("Roll AVG4 vs independent samples: DC, RMS, AC, Vpp, F, partial groups, both inputs OK")


def divisors():
    m = rig(watch=True)
    # R41 __aeabi_uldivmod uses a separate shift helper above 32 bits.
    for a, b in [(2**60 + 123, 2**36 + 13), (2**64 - 1, 23), (123456, 789)]:
        for i, word in enumerate((a >> 32, b & 0xFFFFFFFF, b >> 32), 1):
            m.mem.reg_write(UC_ARM_REG_R0 + i, word)
        m.run(0x3061395, a & 0xFFFFFFFF)
        lq, hq, lr, hr = [m.mem.reg_read(UC_ARM_REG_R0 + i) for i in range(4)]
        assert (lq | hq << 32, lr | hr << 32) == divmod(a, b)
    print("Timing division with 32-bit and 64-bit operands OK")


def workload():
    # T7 ceilings measured on this exact path. Count executed ARM instructions
    # and requested fill areas (including overdraw), independent of host speed.
    gate_limit, meter_limit = 696_805, 681_872
    m = Rig()
    instructions = pixels = 0

    def count(cpu, address, size, user):
        nonlocal instructions
        instructions += size // 4

    def rectangle(_, x, y, w, h):
        nonlocal pixels
        assert x + w <= 1022 and y + h <= 600
        pixels += w * h

    # The installed startup call must reach the same gate we measure.
    pc = BASE + 0x3476C
    assert m.r(pc, "I") == 0xEB000000 | ((g["boot"] - pc - 8) >> 2)
    hook = m.mem.hook_add(UC_HOOK_BLOCK, count, begin=GATE, end=BASE + 0x477FF)
    try:
        assert m.start()
    finally:
        m.mem.hook_del(hook)
    assert m.r(EXT, "I") & 1 and 0x3E6F4 in m.events
    assert 0 < instructions <= gate_limit, (instructions, gate_limit)
    m.waves()
    m.scene(11)
    assert m.tap(104, 81) and m.tap(780, 180) and m.r(MODE, "I") == 2
    m.stub(0x2ECC4, rectangle)
    m.ui()
    assert 1022 * 600 < pixels <= meter_limit, (pixels, meter_limit)
    print(f"T10 startup gate {instructions} ARM instructions, full meter {pixels} fill pixels OK")


if __name__ == "__main__":
    for test in (pointer, menus, panel_labels, acquisition, roll_numbers, divisors, workload):
        test()
