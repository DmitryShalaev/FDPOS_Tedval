"""Run T5's actual ARM/Thumb UI and the original touch handlers without hardware.
Inputs are synthetic. Firmware images are checked before Unicorn execution."""

import math
import struct

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_D0, UC_ARM_REG_R0, UC_ARM_REG_SP

from plus.armtest import BASE, SYS, TOUCH, B, Machine
from plus.catalog import index
from plus.pack import R41_SHA, SHA, PLUS_SHA, build, elfparts, sha
from plus.paths import BUILD, DONOR, ORIG, OUT, UI_INDEX
from plus.screen import FB, M, render, response, screen

if not __debug__:
    raise SystemExit("Run tests without -O")
base = ORIG.read_bytes()
mod = OUT.read_bytes()
donor = DONOR.read_bytes()
elf = (BUILD / "bode.elf").read_bytes()
assert (sha(base), sha(mod), sha(donor)) == (SHA, PLUS_SHA, R41_SHA)
assert build(base, elf, False) == mod
assert index(base) == UI_INDEX.read_text("ascii")
_, sy = elfparts(elf)
print("Verified base, R41 donor and rebuilt T5; reproduced original text index.")


def active(m, language):
    m.w(SYS + 0x7AC, "B", language)
    m.run(0x457B0)

    def row(j):
        a = M + j * 416
        assert m.r(a, "I") == a + 4 + (language - 1) * 100
        return (bytes(m.m.mem_read(m.r(a, "I"), 100)).split(b"\0")[0], m.r(a + 404, "H"))

    return [row(j) for j in range(141)]


def check_text():
    dev, ref, src = [Machine(img) for img in (mod, donor, base)]
    for m in (dev, ref, src):
        m.run(0x45974)
    for language in [3, 1, 2, 4, 3]:
        current = active(dev, language)
        expected = active(ref if language == 3 else src, language)
        assert current == expected
    old = active(src, 3)
    changed = sum(a[0] != b[0] for a, b in zip(current, old))
    assert changed == 114
    print("RU 141/141 text and alignment records match R41, 114 changed vs v0.2.7.")
    print("Other languages 423/423 match v0.2.7, including after switching back to Russian.")
    glyphs = set("".join(f.decode("utf-8") for f, h in current) + "5 уровней")
    dev.run(0x2CCD8)
    dev.run(0x2CCCC, 0x42E658D8)
    for c in sorted(glyphs):
        dev.run(0x2DD70, ord(c))
        assert dev.m.reg_read(UC_ARM_REG_R0) < 0xFFFF, c
    print("Supported codepoints in RU labels:", len(glyphs))
    assert current[21][0].decode() == "Анализатор АЧХ/ФЧХ"


check_text()


def tap(m):
    m.w(TOUCH + 4, "hh", 596, 26)
    for event, pressed in [(1, 1), (2, 0)]:
        m.w(TOUCH + 12, "BB", event, pressed)
        m.run(0x55F2C)
    m.w(TOUCH + 12, "BB", 0, 0)


def drag(m, x, shift):
    m.w(TOUCH, "4h", x, 60, x, 60)
    for event, pressed in [(1, 1), (0, 1), (2, 0)]:
        if not event:
            m.w(TOUCH + 4, "h", x + shift)
        m.w(TOUCH + 12, "BB", event, pressed)
        m.run(0x56214)
    m.w(TOUCH + 12, "BB", 0, 0)


def hook(m, pc, fn):
    def cb(cpu, addr, size, user):
        args = [cpu.reg_read(UC_ARM_REG_R0 + j) for j in range(3)]
        fn(*args)

    m.m.hook_add(UC_HOOK_CODE, cb, begin=BASE + pc, end=BASE + pc)


def current_text(m, p):
    return bytes(m.m.mem_read(p, 96)).split(b"\0")[0].decode()


def test_screen():
    m = screen(mod)
    response(m)
    text = []
    frames = []
    hook(m, 0x2CE7C, lambda x, y, p: text.append((x, y, current_text(m, p))))

    def xy():
        return tuple(m.r(B + k, "I") for k in (0xAC64, 0xAC68))

    start = xy()
    titles = [
        "0/-3/-6 dB",
        "5 уровней",
        "C1 / C2",
        "Fpk / BW",
        "BW -3 dB",
        "BW -6 dB",
        "BW -10 dB",
        "BW -20 dB",
    ]
    before = m.m.mem_read(B + 0x3EE8, 201 * 8)
    for p, label in enumerate(titles):
        text.clear()
        render(m, sy)
        assert any(513 <= x < 679 and y == 25 and word == label for x, y, word in text), label
        assert all(
            any(w == word for x, y, w in text) for word in ("Калибровка", "Снимок", "Число точек")
        )
        assert m.r(B + 0xAC60, "B") == int(p == 2)
        assert m.r(B + 0xAC61, "B") == p
        frame = bytes(m.m.mem_read(FB, 1022 * 596 * 2))
        frames.append(sha(frame))
        shown = [w for x, y, w in text if y > 425]
        if p == 0:
            assert "-6dB" in shown and "-10dB" not in shown
        if p == 1:
            assert "-20dB" in shown and "-10dB" in shown
        if p == 2:
            assert [w for x, y, w in text if 500 < x < 600 and 48 <= y < 70] == ["C", "1", "C", "2"]
            assert all(t in shown for t in ["C1 ", "C2 ", "DC "])
            assert (
                abs(m.r(B + 0xAC80, "d") - abs(m.r(B + 0xAC78, "d") - m.r(B + 0xAC70, "d"))) < 1e-7
            )
            drag(m, 521, -17)
            assert xy() == (468, 514)
            drag(m, 584, 25)
            assert xy() == (468, 489)
            m.run(sy["cursors"] | 1)
            assert abs(m.r(B + 0xAC70, "d") - 50000 * 10 ** (468 / 867)) < 1e-7
            assert abs(m.r(B + 0xAC78, "d") - 50000 * 10 ** (489 / 867)) < 1e-7
            start = xy()
        else:
            drag(m, 70 + start[0], 14)
            assert xy() == start
        if p >= 3:
            assert all(s in shown for s in ["BW", "Fpk", "Peak", "Q", "C1", "C2"])
        assert before == m.m.mem_read(B + 0x3EE8, 201 * 8)
        tap(m)
    assert len(set(frames)) == 8 and m.r(B + 0xAC61, "B") == 0
    assert xy() == (468, 489)
    print(
        "All 8 distinct RGB565 screens, live caption, manual C1/C2 tags, drag, wrap and isolation: OK"
    )
    # Hold redraw through the stock trace chain, without a new acquisition.
    for _ in range(4):
        tap(m)
    m.w(B + 0x45, "B", 1)
    text.clear()
    m.run(0x37AB8)
    assert "BW" in [w for x, y, w in text] and before == m.m.mem_read(B + 0x3EE8, 201 * 8)
    print("Hold redraw through 0x40037ab8: OK")


test_screen()


def values():
    m = screen(mod)
    nums = {}
    strings = {}

    def watch_number(f):
        def read(x, y, k):
            v = struct.unpack("<d", struct.pack("<Q", m.m.reg_read(UC_ARM_REG_D0)))[0]
            nums[(x, y)] = v

        hook(m, f, read)

    watch_number(0x38E40)
    watch_number(0x38C00)

    def fixed(x, y, raw):
        if (x, y) == (460, 507):
            assert m.r(m.m.reg_read(UC_ARM_REG_SP), "I") == 2
            nums[x, y] = raw / 100

    hook(m, 0x2D6F8, fixed)
    hook(m, 0x2CE7C, lambda x, y, p: strings.update({(x, y): current_text(m, p)}))
    m.run(0x2CCCC, 0x42E658D8)

    def draw(p):
        nums.clear()
        strings.clear()
        m.w(B + 0xAC61, "B", p)
        m.run(0x37C28)
        return (
            nums.get((128, 473)),
            nums.get((128, 490)),
            nums.get((128, 507)),
            nums.get((448, 473)),
            nums.get((460, 507)),
        )

    def data(gains, ph=None):
        n = len(gains) - 1
        m.w(B + 0x5C, "I", n)
        m.w(B + 0x8D08, "ddd", 1.0, 3.0, 2.0)
        m.w(B + 0x3EE8, str(n + 1) + "d", *gains)
        m.w(B + 0x7D68, str(n + 1) + "h", *(ph if ph else [0] * (n + 1)))

    def close(a, b):
        assert a is not None and math.isclose(a, b, abs_tol=1e-8, rel_tol=1e-10), (a, b)

    # Symmetric triangle in log(f), deliberately +8 dB peak. Width
    # and phase are known analytically, including noninteger crossings.
    refbw = 100 * (10 ** (3 / 25) - 10 ** (-3 / 25))
    for n in (20, 500):
        data(
            [8 - 25 * abs(2 * i / n - 1) for i in range(n + 1)],
            [int(500 - 1000 * i / n) for i in range(n + 1)],
        )
        for p, drop in enumerate([3, 6, 10, 20], 4):
            lo, hi, bw, pk, q = draw(p)
            a, b = 100 * 10 ** (-drop / 25), 100 * 10 ** (drop / 25)
            close(lo, a)
            close(hi, b)
            close(bw, b - a)
            close(pk, 100)
            close(q, round(100 / refbw, 2))
            close(nums[248, 473], drop * 20)
            close(nums[248, 490], -drop * 20)
            close(nums[460, 490], 8)
            if n == 20:
                print(
                    "-%2d dB: %.5f .. %.5f Hz, BW %.5f, Fpk %.1f, Q(-3) %.6f"
                    % (drop, lo, hi, bw, pk, q)
                )
        draw(3)
        for k, drop in enumerate([3, 6, 10, 20]):
            y = 439 + 17 * (k + 1)
            close(nums[146, y], 100 * 10 ** (-drop / 25))
            close(nums[264, y], 100 * 10 ** (drop / 25))
            close(nums[382, y], 100 * (10 ** (drop / 25) - 10 ** (-drop / 25)))
    print("Analytical log ramp, 21 and 501 samples, signed phase >180 deg, all summary values: OK")
    # One side missing on both polarities of a monotone filter.
    for sign in (-1, 1):
        data([sign * k for k in range(21)])
        lo, hi, bw, pk, q = draw(4)
        assert (lo is None) == (sign < 0) and (hi is None) == (sign > 0)
        assert bw is q is None and strings[128, 507] == strings[460, 507] == "--"
        draw(1)
        assert sum(x == 146 for x, y in nums) == 5
    # Exact threshold at sample 0, nearest crossings despite another peak.
    data([-3, 0, -6, -1, -11] + [-22] * 16)
    lo, hi, bw, pk, q = draw(4)
    close(lo, 10)
    close(hi, 10**1.15)
    close(pk, 10**1.1)
    close(q, round(pk / (hi - lo), 2))
    # Missing phase does not invalidate amplitude, and missing amplitude
    # does not permit interpolation across the hole.
    v = [-abs(k - 10) for k in range(21)]
    ph = [0] * 21
    ph[7] = -32768
    data(v, ph)
    assert draw(4)[2] > 0 and strings[248, 473] == "--"
    v[8] = -32768
    data(v)
    lo, hi, bw, pk, q = draw(4)
    assert lo is bw is q is None and hi > 0
    data([0.0] * 21)
    assert draw(4) == (None, None, None, 10.0, None)
    data([-min(abs(k - 10), 4) for k in range(21)])
    assert draw(7)[2] is None and draw(7)[4] > 0
    data([-32768] * 21)
    draw(4)
    assert not strings and not nums
    data([0.0] * 21)
    for where in (B + 0x47, B + 0xAD19, B + 0xAD1A, TOUCH + 0x17):
        old = m.r(where, "B")
        m.w(where, "B", 1 - old)
        draw(4)
        assert not strings and not nums
        m.w(where, "B", old)
    print("One-sided, missing, flat, edge, multiple peaks, missing phase, cancelled, no signal: OK")
    # Reproduce the sample data used by the UI screenshot.
    m.w(B + 0x5C, "I", 200)
    response(m)
    lo, hi, bw, pk, q = draw(4)
    print("Bandpass model: C1 %.3f, C2 %.3f, BW %.3f, Fpk %.3f Hz, Q %.5f" % (lo, hi, bw, pk, q))
    assert abs(pk - 180000) < 1100 and abs(bw - 30000) < 200 and q == round(pk / bw, 2) == 5.99


values()
print("PAGES PASS")
