"""Run the actual ARM/Thumb UI and the original touch handlers without hardware.
Inputs are synthetic. Firmware images are checked before Unicorn execution."""

import math
import struct

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_D0, UC_ARM_REG_R0, UC_ARM_REG_SP

from plus.armtest import BASE, SYS, TOUCH, B, Machine
from plus.catalog import index
from plus.pack import END, R41_SHA, SHA, PLUS_SHA, SLOTS, START, TABLE, build, elfparts, sha, strings
from plus.paths import BUILD, DONOR, ORIG, OUT, UI_INDEX
from plus.screen import FB, M, render, response, screen
from plus.touch_driver_test import PRESS, RELEASE, panel

if not __debug__:
    raise SystemExit("Run tests without -O")
base = ORIG.read_bytes()
mod = OUT.read_bytes()
donor = DONOR.read_bytes()
elf = (BUILD / "bode.elf").read_bytes()
assert (sha(base), sha(mod), sha(donor)) == (SHA, PLUS_SHA, R41_SHA)
assert build(base, elf, False) == mod
assert index(base) == UI_INDEX.read_text("ascii")
sections, sy = elfparts(elf)
print("Verified base, R41 donor and rebuilt image. Reproduced original text index.")


def active(m, language):
    m.w(SYS + 0x7AC, "B", language)
    m.run(0x457B0)

    def row(j):
        a = M + j * 416
        assert m.r(a, "I") == a + 4 + (language - 1) * 100
        return (bytes(m.m.mem_read(m.r(a, "I"), 100)).split(b"\0")[0], m.r(a + 404, "H"))

    return [row(j) for j in range(141)]


def check_text():
    # Include the 564 pointer/offset headers as well as strings. Each
    # packed string must terminate before the new Thumb slot starts.
    table = strings(base, donor)
    header = 141 * 4 * 4
    first, last = SLOTS[".extra"]
    assert last + 8 * 16 + 4 == END and first + len(sections[".extra"]) <= last
    assert mod[START + TABLE : START + first] == table[: first - TABLE]
    assert mod[START + last : START + END] == table[last - TABLE :]
    for offset, _, _ in struct.iter_unpack("<Hbb", table[:header]):
        if offset & 0x8000:
            i = header + (offset & 0x7FFF)
            assert i < first - TABLE and b"\0" in table[i : first - TABLE]
    # No stock ARM branch may reach the skipped part of the old caption.
    lo, hi = SLOTS[".drawline"]
    for i in range(0x19AF4, 0x957E0, 4):
        word = struct.unpack_from("<I", base, START + i)[0]
        if (word >> 25) & 7 == 5:
            dest = i + 8 + (((word & 0xFFFFFF) ^ 0x800000) - 0x800000) * 4
            assert not lo <= dest < hi, (hex(i), hex(dest))
        assert not BASE + lo <= word < BASE + hi
    dev, ref, src = [Machine(img) for img in (mod, donor, base)]
    for m in (dev, ref, src):
        m.run(0x45974)
    for language in [3, 1, 2, 4, 3]:
        current = active(dev, language)
        expected = active(ref if language == 3 else src, language)
        assert expected[76][0].decode() == ("频率计数", "Frequency count", "Число точек", "F contagem")[language - 1]
        expected[76] = (("区间数", "Intervals", "Интервалы", "Intervalos")[language - 1].encode(), expected[76][1])
        assert current == expected
    old = active(src, 3)
    changed = sum(a[0] != b[0] for a, b in zip(current, old))
    assert changed == 114
    print("RU 140 R41 labels and interval caption, 114 changed vs v0.2.7.")
    print("Other languages 420 v0.2.7 labels and three interval captions, switching back to Russian OK.")
    glyphs = set("".join(f.decode("utf-8") for f, h in current) + "5 уровнейДля пуска нажмите II")
    dev.run(0x2CCD8)
    dev.run(0x2CCCC, 0x42E658D8)
    for c in sorted(glyphs):
        dev.run(0x2DD70, ord(c))
        assert dev.m.reg_read(UC_ARM_REG_R0) < 0xFFFF, c
    print("Supported codepoints in RU labels:", len(glyphs))
    assert current[21][0].decode() == "Анализатор АЧХ/ФЧХ"


check_text()


def tap(m, x=596):
    m.w(TOUCH + 4, "hh", x, 26)
    for event, pressed in [(1, 1), (2, 0)]:
        m.w(TOUCH + 12, "BB", event, pressed)
        m.run(0x55F2C)
    m.w(TOUCH + 12, "BB", 0, 0)


def drag(m, x, shift):
    # GT911 and EP0 update TOUCH+0. TOUCH+4 is the latched press,
    # TOUCH+8 the release position. Exercise the real polling routine.
    if not hasattr(m, "pins"):
        m.pins = panel(mod)
    for status, px in ((PRESS, x), (PRESS, x + shift), (RELEASE, x + shift)):
        m.pins.poll(status, (px, 60))
        m.m.mem_write(TOUCH, bytes(m.pins.t.m.mem_read(TOUCH, 14)))
        m.run(0x56214)
    m.w(TOUCH + 12, "BB", 0, 0)


def hook(m, pc, fn):
    def cb(cpu, addr, size, user):
        args = [cpu.reg_read(UC_ARM_REG_R0 + j) for j in range(3)]
        fn(*args)

    m.m.hook_add(UC_HOOK_CODE, cb, begin=BASE + pc, end=BASE + pc)


def current_text(m, p):
    return bytes(m.m.mem_read(p, 96)).split(b"\0")[0].decode()


def test_ready():
    m = screen(mod)
    text = []
    hook(m, 0x2CE7C, lambda x, y, p: text.append((x, y, current_text(m, p))))
    m.run(sy["prepare_bode"] | 1)
    for p in (0x2A184, 0x2A7F4, 0x37AB8):
        m.run(p)
    assert any(y == 290 and word == "Для пуска нажмите II" for _, y, word in text)
    assert m.r(B + 0x45, "B") == 1 and not m.r(B + 0x47, "B")
    for expected in [0, 1, 0, 1]:
        tap(m, 937)
        assert m.r(B + 0x45, "B") == expected and not m.r(B + 0x47, "B")
    # Changing any drive or axis setting must invalidate a held trace.
    for offset in range(0x4C, 0x60, 4):
        m = screen(mod)
        response(m)
        render(m, sy)
        m.w(B + 0x45, "B", 1)
        m.run(0x37AB8)
        assert m.r(B + 0x47, "B") == 1
        m.w(B + offset, "I", m.r(B + offset, "I") + 1)
        m.run(0x37AB8)
        assert m.r(B + 0x45, "B") == 1 and m.r(B + 0x47, "B") == 0
    print("Explicit Run/Stop touch, ready prompt and Hold invalidation for all five fields: OK")


test_ready()


def test_flags():
    old, new = screen(base), screen(mod)
    text = []
    hook(new, 0x2CE7C, lambda x, y, p: text.append((x, y, current_text(new, p))))
    for m in (old, new):
        m.w(B + 0xAC60, "B", 1)
        m.run(0x37C3C)
    # Compare both flags and all dashed lines, above the readouts.
    assert old.m.mem_read(FB, 1022 * 465 * 2) == new.m.mem_read(FB, 1022 * 465 * 2)
    text.clear()
    new.w(B + 0xAC64, "II", 450, 450)
    new.run(0x37C3C)
    assert [y for x, y, word in text if word == "C"] == [50, 76], text
    print("Stock C1/C2 flag geometry and colour match RGB565. Colliding labels stay readable.")


test_flags()


def test_clearance():
    m = screen(mod)
    lines, words = [], []
    hook(m, sy["dashes"], lambda x, y, end: lines.append((x, y, end)))
    hook(m, 0x2CE7C, lambda x, y, p: words.append((x, y, current_text(m, p))))
    n = 500
    m.w(B + 0x5C, "I", n)
    response(m)
    # Draw the real grid, trace and legend before exercising the overlays.
    for pc in (sy["plot"] | 1, 0x39254):
        m.run(pc)
    x0, y0, w, h = [m.r(B + k, "H") for k in range(0, 8, 2)]
    right, bottom = x0 + w, y0 + h

    def pixels(x, y, width, height):
        return b"".join(m.m.mem_read(FB + 2 * (row * 1022 + x), 2 * width)
                        for row in range(y, y + height))

    legend = right - 64, y0, 64, 51
    original = pixels(*legend)
    orange, blue, gray = 0xFC40, 0x045F, 0xBDD7
    assert all(struct.pack("<H", c) in original for c in (orange, blue))
    background = bytes(m.m.mem_read(FB, 1022 * 600 * 2))
    # Widths in the stock small face, including the black margin on both sides.
    widths = {}
    m.run(0x2CCCC, 0x42E65418)
    m.run(0x2DC40, 1)
    for word in ("0dB", "-3dB", "-6dB", "-10dB", "-20dB", "C1", "C2"):
        m.m.mem_write(0x43123400, word.encode() + b"\0")
        m.run(0x2D164, 0x43123400)
        widths[word] = m.m.reg_read(UC_ARM_REG_R0) + 2
    assert max(widths.values()) <= 38
    m.run(0x2CCCC, 0x42E658D8)
    def check(p, count):
        m.w(B + 0xAC60, "BB", int(p == 2), p)
        m.m.mem_write(FB, background)
        lines.clear()
        words.clear()
        m.run(0x37C28)
        assert pixels(*legend) == original, (p, lines)
        tags = [(x, y, s) for x, y, s in words if y < y0 + 140 and s not in ("1", "2")]
        assert len(tags) == len(lines) == count, (tags, lines)
        boxes = []
        width = 354 if p < 2 else 478 if p == 2 else 476
        top = bottom - (91 if p == 1 else 57)
        for (x, y, s), (at, start, end) in zip(tags, lines):
            assert start == y and x0 <= at <= right
            if x0 + 6 <= at < x0 + 6 + width:
                assert end < top
            if p == 2:
                assert s == "C" and m.r(FB + 2 * ((y + 24) * 1022 + at), "H") == gray
                left, span, height = x - 5, 17, 25
            else:
                left, span, height = x - 1, widths[s], 13
                # Other dashes, grid lines and curves must not cross the tag.
                colors = {v for v, in struct.iter_unpack("<H", pixels(left, y, span, height))}
                assert colors == {0, orange if p < 2 else gray}, (p, s, colors)
            assert x0 <= left < left + span <= right + 1 and y0 <= y < y + height < top
            for a, b, c, d in boxes:
                assert left >= c or a >= left + span or y >= d or b >= y + height, tags
            boxes.append((left, y, left + span, y + height))

    # Endpoints, labels flipped to either side, same-pixel crossings and
    # clusters straddling the protected corner on both filter polarities.
    for peak in (0, 1, 25, 115, 245, 439, 440, 441, 480, 499, 500):
        gains = [max(-180, 2 - 60 * abs(i - peak)) for i in range(n + 1)]
        m.w(B + 0x3EE8, "501d", *gains)
        check(0, 3)
        check(1, 5)
        check(4, 1 if peak in (0, n) else 2)
    for a, b in ((0, 0), (0, w), (w, 0), (w, w), (w, w - 1), (w - 73, w - 72),
                 (w - 72, w - 73), (10, 28), (66, 280), (450, 450)):
        m.w(B + 0xAC64, "II", a, b)
        m.run(sy["cursors"] | 1)
        check(2, 2)
        assert [x for x, y, end in lines] == [x0 + a, x0 + b]
        assert (m.r(B + 0xAC64, "I"), m.r(B + 0xAC68, "I")) == (a, b)
    print("Sharp peaks, stock legend pixels, uncluttered tags and cursor edges: OK")


test_clearance()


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
            any(w == word for x, y, w in text) for word in ("Калибровка", "Снимок", "Интервалы")
        )
        assert m.r(B + 0xAC60, "B") == int(p == 2)
        assert m.r(B + 0xAC61, "B") == p
        frame = bytes(m.m.mem_read(FB, 1022 * 600 * 2))
        frames.append(sha(frame))
        shown = [w for x, y, w in text if y > 425]
        if p == 0:
            assert "-6dB" in shown and "-10dB" not in shown
        if p == 1:
            assert "-20dB" in shown and "-10dB" in shown
        if p == 2:
            assert "dB/dec" in shown and "dB/oct" in shown
            assert [w for x, y, w in text if 500 < x < 600 and 48 <= y < 70] == ["C", "1", "C", "2"]
            assert all(t in shown for t in ["C1 ", "C2 ", "dC "])
            assert (
                abs(m.r(B + 0xAC80, "d") - abs(m.r(B + 0xAC78, "d") - m.r(B + 0xAC70, "d"))) < 1e-7
            )
            drag(m, 521, -17)
            assert xy() == (434, 514)
            drag(m, 584, 25)
            assert xy() == (434, 539)
            m.w(B + 0x46, "B", 1)  # Fine: truncate towards zero.
            drag(m, 504, 59)
            drag(m, 609, -79)
            assert xy() == (439, 532)
            m.w(B + 0x46, "B", 0)
            m.run(sy["cursors"] | 1)
            grid = [round(50000 * 10 ** (i / 200)) for i in range(201)]
            for j, x in enumerate(xy()):
                i, r = divmod(x * 200, 867)
                log_f = (867 - r) * math.log(grid[i]) + r * math.log(grid[i + 1])
                assert abs(m.r(B + 0xAC70 + 8 * j, "d") - math.exp(log_f / 867)) < 1e-7
            start = xy()
        else:
            drag(m, 70 + start[0], 14)
            assert xy() == start
        if p >= 3:
            assert all(s in shown for s in ["BW", "Fpk", "Max", "Q", "C1", "C2"])
        assert before == m.m.mem_read(B + 0x3EE8, 201 * 8)
        tap(m)
    assert len(set(frames)) == 8 and m.r(B + 0xAC61, "B") == 0
    assert xy() == (439, 532)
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


def test_cursor_limits():
    m = screen(mod)
    response(m)
    m.w(B + 0xAC60, "B", 1)
    render(m, sy)
    x0, width = m.r(B, "H"), m.r(B + 4, "H")
    for a, b in ((451, 514), (514, 451)):
        m.w(B + 0xAC64, "II", a, b)
        for x in (a, b):
            drag(m, x0 + x, (0 if x < 500 else 1021) - x0 - x)
        expected = (2, width - 2) if a < b else (width - 2, 2)
        assert struct.unpack("<II", m.m.mem_read(B + 0xAC64, 8)) == expected


test_cursor_limits()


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

    def slopes(gains, a, b, hi=1000):
        data(gains)
        m.w(B + 0x8D08, "ddd", 1.0, math.log10(hi), math.log10(hi / 10))
        m.w(B + 0xAC60, "B", 1)
        m.w(B + 0xAC64, "II", a, b)
        m.run(sy["cursors"] | 1)
        draw(2)
        m.w(B + 0xAC60, "B", 0)
        return nums.get((430, 473)), nums.get((430, 490))

    for sign in (-1, 1):
        gains = [sign * 20 * math.log10(round(10 * 100 ** (k / 20)) / 10) for k in range(21)]
        for a, b in ((0, 867), (867, 0), (69, 722)):
            dec, octave = slopes(gains, a, b)
            close(dec, sign * 20)
            close(octave, sign * 20 * math.log10(2))
        assert slopes(gains, 270, 270) == (None, None)
        gains[0] = -32768
        assert slopes(gains, 0, 867) == (None, None)
    # Only five distinct generator commands, distributed over 501 records.
    grid = [round(10 * 1.4 ** (i / 500)) for i in range(501)]
    ramp = [20 * math.log10(f / 10) for f in grid]
    for a, b, f1, f2 in ((340, 672, 11, 13), (460, 340, 12, 11), (0, 867, 10, 14)):
        dec, octave = slopes(ramp, a, b, 14)
        close(dec, 20)
        close(octave, 20 * math.log10(2))
        close(m.r(B + 0xAC70, "d"), f1)
        close(m.r(B + 0xAC78, "d"), f2)
        close(m.r(B + 0xAC80, "d"), abs(f1 - f2))
    assert slopes(ramp, 440, 460, 14) == (None, None)
    close(m.r(B + 0xAC80, "d"), 0)
    print("Signed roll-off, repeated setpoints, swapped and interpolated cursors, missing gain: OK")

    # Symmetric triangle in log(f), deliberately +8 dB peak. Width
    # and phase are known analytically, including noninteger crossings.
    refbw = 100 * (10 ** (3 / 25) - 10 ** (-3 / 25))
    for n in (20, 500):
        # Generate the ramp at the actual integer excitation frequencies.
        # Repeated setpoints have identical input data.
        hz = [round(10 * 100 ** (i / n)) for i in range(n + 1)]
        phase = {f: round(-500 * math.log10(f / 100)) for f in hz}
        data([8 - 25 * abs(math.log10(f / 100)) for f in hz], [phase[f] for f in hz])

        def phase_at(f):
            a = max(x for x in hz if x <= f)
            b = min(x for x in hz if x >= f)
            t = math.log(f / a) / math.log(b / a) if a != b else 0
            return phase[a] * (1 - t) + phase[b] * t

        for p, drop in enumerate([3, 6, 10, 20], 4):
            lo, hi, bw, pk, q = draw(p)
            a, b = 100 * 10 ** (-drop / 25), 100 * 10 ** (drop / 25)
            close(lo, a)
            close(hi, b)
            close(bw, b - a)
            close(pk, 100)
            close(q, round(100 / refbw, 2))
            close(nums[248, 473], phase_at(a))
            close(nums[248, 490], phase_at(b))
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
    close(hi, math.sqrt(13 * 16))
    close(pk, 13)
    close(q, round(pk / (hi - lo), 2))
    # Touching the threshold inside the band must not create an edge.
    clean = [-8] * 6 + [-6, -2, -2, -1, 0, -1, -2, -2, -4] + [-8] * 6
    data(clean)
    expected = draw(4)
    for i in (8, 9, 12):
        clean[i] = -3
    data(clean)
    assert draw(4) == expected

    # A narrow sweep has only five distinct setpoints. Duplicating them
    # must not shift the displayed peak frequency or bandwidth.
    for n in (20, 100, 500):
        hz = [round(10 * 1.4 ** (i / n)) for i in range(n + 1)]
        data([-6 * abs(f - 12) for f in hz])
        m.w(B + 0x8D08, "ddd", 1.0, math.log10(14), math.log10(1.4))
        lo, hi, bw, pk, q = draw(4)
        close(lo, math.sqrt(11 * 12))
        close(hi, math.sqrt(12 * 13))
        close(pk, 12)
        close(bw, hi - lo)
        close(q, round(12 / (hi - lo), 2))
    data([0 if i == 250 else -6 for i in range(501)])
    m.w(B + 0x8D08, "ddd", 1.0, math.log10(14), math.log10(1.4))
    assert draw(4) == (None, None, None, 12.0, None)
    print("Integer GEN setpoints, repeated frequencies and internal tangency OK")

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
