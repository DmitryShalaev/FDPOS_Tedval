"""Execute linked instructions of the patch IN the actual rebuilt image.
Peripheral acquisition and graphics sinks are synthetic; no instrument I/O.
Invoke with a normal Python interpreter, without -O.
"""

import math
import statistics
import struct

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import (
    UC_ARM_REG_D0,
    UC_ARM_REG_LR,
    UC_ARM_REG_PC,
    UC_ARM_REG_R0,
    UC_ARM_REG_R2,
    UC_ARM_REG_SP,
)

from plus.armtest import BASE, GEN, SYS, TOUCH, B, Machine, wave
from plus.extend import DISK, EXT, END, GATE, PC, loadpart
from plus.pack import SHA, PLUS_SHA, build, build_bode, elfparts, sha
from plus.paths import BUILD, DONOR, ORIG, OUT, ROOT
from plus.upstream import allowed

if not __debug__:
    raise SystemExit("Tests need assertions")
orig = ORIG.read_bytes()
mod = OUT.read_bytes()
elf = (BUILD / "bode.elf").read_bytes()
sections, syms = elfparts(elf)
assert sha(orig) == SHA and sha(mod) == PLUS_SHA
assert build(orig, elf, False) == mod
hooks = {
    0x6AF08, 0x6B2C4, 0x3A598, 0x4D340,
    0x18F70,
    0x8CB80,
    0x3476C,
    0x3477C,
    0x3CF5C,
    0x3CF78,
    0x346D0,
    0x4197C,
    0x4D19C,
    0x53A78,
    0x53AA8,
    0x53AB0,
    0x55F64,
    0x52314,
    0x417C8,
    0x4F0A4,
    0x4A270,
    0x4A43C,
}


def added(i):
    pc = i - 0x51020
    return (
        0x23000 <= i < 0x23000 + 58064
        or (pc & ~3) in hooks
        or (pc & ~3) in (0x498F4, 0x498F8, 0x498FC, 0x499C0, 0x499E4, 0x31C5C)
        or pc == 0x90315
        or allowed(pc)
        or 0x46680 <= pc < 0x47800
        or 0x80AA0 <= pc < 0x80AB4
    )


raw = build_bode(orig, elf, DONOR.read_bytes())
assert mod[0x51020 + 0x80AA0 : 0x51020 + 0x80AB5] == b"FDPOS_0.2.7_Plus_T8d\0"
changes = [i for i in range(len(raw) - 36) if raw[i] != mod[i]]
assert all(added(i) for i in changes)
assert {(i - 0x51020) & ~3 for i in changes} >= hooks
print("Compared with the pinned Bode stage: %d bytes in permitted T8 regions" % len(changes))
# Independent checks on each modified byte and all 9 checksum words.
parts = list(struct.unpack(">9I", orig[-36:]))
for i, (a, b) in enumerate(zip(orig[:-36], mod[:-36])):
    if a == b:
        continue
    pc = i - 0x51020
    assert (
        added(i)
        or 0x37AD8 <= pc < 0x39C00
        or (pc & ~3) in (0x39F1C, 0x39FC0, 0x3A004, 0x3A300, 0x3A304, 0x3A42C,
                          0x3A4C0, 0x3A51C, 0x3A538)
        or 0x39F70 <= pc < 0x39F88
        or 0x3A124 <= pc < 0x3A1A8
        or 0x3A4C8 <= pc < 0x3A4E4
        or 0x45974 <= pc < 0x48E84
        or 0x55FE0 <= pc < 0x55FE8
        or 0x2A54C <= pc < 0x2A55C
    ) and i >= 0x1000
    parts[0] += b - a
    for j in range(8):
        parts[8 - j] += ((b >> j & 1) - (a >> j & 1)) * (i - 0x1000)
assert [v % 2**32 for v in parts] == list(struct.unpack(">9I", mod[-36:]))
print("Image", sha(mod), "size", len(mod), "bytes; all 9 footer words verified.")
for lo, hi in [(0x39C08, 0x39F1C), (0x3A008, 0x3A124), (0x3A1A8, 0x3A300)]:
    region = slice(0x51020 + lo, 0x51020 + hi)
    assert mod[region] == orig[region]
print("Stock Bode delay calculation, save and acquisition routines preserved.")


def args(m):
    return [m.reg_read(UC_ARM_REG_R0 + k) for k in range(4)]


def dbl(m):
    return struct.unpack("<d", struct.pack("<Q", m.reg_read(UC_ARM_REG_D0)))[0]


class TestScope(Machine):
    def __init__(self, img):
        super().__init__(img)
        self.n = 0
        self.f = []
        self.events = 0
        self.on_event = None
        self.labels = []
        self.lines = []
        self.levels = []
        self.text = []
        self.ink = 0
        self.grid = []
        self.put = lambda k, f: (wave(-45), 1000000, 500000)
        self.w(SYS + 10, "H", 500)
        self.w(SYS + 0x1E, "H", 10)
        self.w(SYS + 0x41, "B", 6)
        self.w(SYS + 0x105, "B", 6)
        self.w(B, "8H", 90, 58, 840, 410, 280, 3, 41, 10)
        self.w(B + 0x4C, "I", 1000)
        self.w(B + 0x54, "III", 100, 100000, 10)
        self.w(0x42E554B0, "I", 1000000)
        self.w(B + 0xAD08, "d", 1.0)
        self.w(B + 0xACF8, "dd", 1e6, 0.5e6)
        self.w(GEN + 0x2EFC, "I", 1000)
        self.w(0x42E42898, "III", 50000000, 5000, 2500)
        self.w(B + 0xAC64, "II", 210, 630)
        for pc in (
            0x419CC,
            0x4D18C,
            0x42CF0,
            0x3E708,
            0x49B08,
            0x342CC,
            0x342DC,
            0x3E6F4,
            0x2CCCC,
            0x2DC40,
            0x2EA38,
            0x2ECC4,
            0x2CE7C,
            0x2EBC8,
            0x2EBA8,
            0x38DAC,
            0x38C00,
            0x38E40,
            0x3CD44,
        ):
            self.stub(pc, self.io)

    def stub(self, pc, f):
        def cb(m, a, size, u):
            f(a - BASE, m)
            m.reg_write(UC_ARM_REG_PC, m.reg_read(UC_ARM_REG_LR))

        self.m.hook_add(UC_HOOK_CODE, cb, begin=BASE + pc, end=BASE + pc)

    def io(self, p, m):
        x, y, v, d = args(m)
        if p == 0x419CC:
            freq = self.r(GEN + 0x2EFC, "I")
            self.f.append(freq)
            samples, a, b = self.put(self.n, freq)
            self.n += 1
            self.feed(samples, getattr(self, "step", 1))
            self.w(SYS + 0xB30, "I", 250)
            self.w(SYS + 0xB4C, "I", 250)
            self.w(SYS + 0x910, "q", a)
            self.w(SYS + 0x970, "q", b)
        elif p == 0x49B08:
            self.events += 1
            if self.on_event:
                self.on_event(self)
        elif p == 0x2EBC8:
            self.lines.append((self.ink, x, y, v))
        elif p == 0x2EA38:
            self.ink = x
        elif p == 0x38DAC:
            self.levels.append((x, y, dbl(m)))
        elif p == 0x38C00:
            self.labels.append((x, y, dbl(m)))
        elif p == 0x2CE7C:
            s = bytes(m.mem_read(v, 12)).split(b"\0")[0]
            self.text.append(s)
            self.w(0x42E68BE4, "H", len(s) * 8)
        elif p == 0x38E40:
            m.reg_write(UC_ARM_REG_R0, 64)

    def sym(self, name, i=0):
        self.run(syms[name] | 1, i)

    def point(
        self,
        angles,
        period=40,
        offset=15,
        noise=0,
        dc=0,
        amp=80,
        cal=0,
        step=1,
        idx=0,
        n=1024,
        seed=19,
    ):
        self.n = 0
        self.step = step
        if isinstance(angles, (int, float)):
            angles = [angles] * 3
        self.put = lambda k, f: (
            wave(angles[k], period, n, offset + 37 * k, noise, dc, amp, seed + 57 * k, step),
            1000000,
            500000,
        )
        self.w(B + 0x47, "B", 1)
        self.run(0x3A044, 1000)
        self.w(B + 0xAD10, "d", cal)
        # Match the factory point lookup for all three captures
        if cal:
            self.w(0x42E554B0, "4I", 1000, 1000, 100, 1)
            self.w(0x42E554B0 + 0x10, "I", 1000)
            self.w(0x42E554B0 + 0x4C0, "d", 1.0)
            self.w(0x42E554B0 + 0xE20, "d", cal)
        self.sym("measure", idx)
        self.w(0x42E554B0, "I", 1000000)
        assert self.n == 3 and self.f[-3:] == [1000] * 3
        return self.r(B + 0x7D68 + 2 * idx, "h")


def err(v, e):
    return abs((v - e + 180) % 360 - 180)


def check_bode_calibration():
    cal = 0x42E554B0
    inputs = wave(-45)
    frequencies = list(range(1_000_000, 50_000_001, 200_000))

    def run(img, lost_a=None, lost_b=None):
        scope, saves = TestScope(img), []
        scope.stub(0x43D54, lambda pc, m: saves.append(scope.n))
        scope.put = lambda k, f: (
            inputs,
            0 if k == lost_a else 1_000_000,
            0 if k == lost_b else 500_000,
        )
        # Non-neutral previous gain/delay, including a canary past the last entry.
        for i in range(len(frequencies) + 1):
            scope.w(cal + 0x4C0 + i * 8, "d", 0.8)
            scope.w(cal + 0xE20 + i * 8, "d", -2.0)
        before = scope.m.mem_read(cal + 0x4C0, 4800)
        scope.run(0x39EB8)
        assert scope.r(TOUCH + 0x16, "B") == 1
        return scope, saves, before

    factory = ROOT / "local/stock/DPOS350P-FNIRSI-2025619.iso"
    reference = orig
    if factory.is_file():
        reference = factory.read_bytes()
        assert sha(reference) == "6635ddd661fa6aa6a36672c1428e74d0f78913a24fd5a425cebedff0acefd58c"
        region = slice(0x51020 + 0x37AD8, 0x51020 + 0x3A680)
        assert reference[region] == orig[region]
        print("Verified FNIRSI 20250619 Bode routines against Tedval 0.2.7.")
    old, saves, _ = run(reference, 5)
    assert old.f == frequencies + [0] and saves == [247]
    assert math.isinf(old.r(cal + 0x4C0 + 5 * 8, "d"))
    print("Original Bode calibration: extra 0 Hz capture and infinite gain after one lost input.")
    for pair in [(0, None), (None, 5), (245, 245)]:
        scope, saves, before = run(mod, *pair)
        assert not saves and scope.r(B + 0x47, "B") == 0
        assert scope.m.mem_read(cal + 0x4C0, 4800) == before
    scope, saves, _ = run(mod)
    assert scope.f == frequencies and saves == [246]
    for i in range(247):
        assert scope.r(cal + 0x4C0 + i * 8, "d") == (0.5 if i < 246 else 0.8)
        assert scope.r(cal + 0xE20 + i * 8, "d") == (45 if i < 246 else -2)
    print("Calibration: 246 captures, one save. Missing inputs leave both old tables intact.")

    # A new normal sweep clears the calibration flag before using the table.
    scope.w(B + 0xAD18, "B", 0)
    for i in range(246):
        scope.w(cal + 0x4C0 + i * 8, "d", 0.5 + i / 1024)
        scope.w(cal + 0xE20 + i * 8, "d", i - 100)
    for f, index in [
        (999999, None),
        (1000000, 0),
        (1099999, 0),
        (1100000, 1),
        (1200001, 1),
        (50000000, 245),
        (50000001, None),
    ]:
        scope.run(0x3A044, f)
        gain, delay = (1, 0) if index is None else (0.5 + index / 1024, index - 100)
        assert scope.r(B + 0xAD08, "d") == gain and scope.r(B + 0xAD10, "d") == delay
        assert abs(scope.r(B + 0xAD00, "d") - 500000 / gain) < 1e-8
    print("Nearest Bode correction at the first/last record, midpoint and out of range: OK")


def check_sweep():
    scope = TestScope(mod)
    for lo, hi, n in [
        (0, 100, 20),
        (10, 100, 0),
        (10, 100, 501),
        (100, 10, 20),
        (10, 50000001, 20),
        (10, 100, 0xFFFFFFFF),
    ]:
        scope.w(B + 0x54, "III", lo, hi, n)
        scope.w(B + 0x47, "B", 1)
        scope.run(0x3A300)
        assert not scope.f and scope.r(B + 0x47, "B") == 0
    samples = wave(-45)
    scope.put = lambda k, f: (samples, 0 if k % 3 == 0 else 1000000, 500000)
    scope.w(B + 0x54, "III", 100, 1000, 20)
    scope.run(0x3A300)
    assert scope.text == [f"{i}%".encode() for i in range(0, 101, 5)]
    assert scope.r(B + 0xAD19, "B") == scope.r(B + 0xAD1A, "B") == 1
    assert all(scope.r(B + 0x68 + i * 8, "d") == 0.5 for i in range(21))
    scope.w(B + 0x47, "B", 0)
    scope.w(B + 0xAC60, "B", 1)
    scope.sym("plot")
    scope.sym("cursors")
    assert scope.r(B + 0xAC88, "d") == scope.r(B + 0xACA0, "d") == -32768
    assert not any(scope.m.mem_read(B + 0x8D20, 2 * 840))
    print("Invalid sweep guard, 0..100% progress, recovered repeats and cancelled rows: OK")


def check_shade():
    from plus.screen import FB, screen

    fast, stock = screen(mod), screen(mod)
    # Exercise a varying RGB565 background. Compare the entire LCD to
    # catch any off-by-one write outside the shaded rectangle.
    pixels = (struct.pack("<65536H", *range(65536)) * 10)[: 1022 * 600 * 2]
    for m in (fast, stock):
        m.m.mem_write(FB, pixels)
    for rows, width in [(3, 330), (5, 606)]:
        height = 17 * rows + 2
        x = fast.r(B, "H") + 6
        y = fast.r(B + 2, "H") + fast.r(B + 6, "H") - height - 4
        stock.run(0x2EA38, 0x50000000)
        for j, v in enumerate([y, width, height], 1):
            stock.m.reg_write(UC_ARM_REG_R0 + j, v)
        stock.run(0x2ECC4, x)
        fast.m.reg_write(UC_ARM_REG_R0 + 1, width)
        fast.run(syms["shade"] | 1, rows)
        assert fast.m.mem_read(FB, len(pixels)) == stock.m.mem_read(FB, len(pixels))
    print("Bode overlay blending matches the original RGB565 rectangle pixel for pixel.")


check_bode_calibration()
check_sweep()
check_shade()
m = TestScope(mod)
old = Machine(orig)
for phi in [0, -45, 45, -90, 90, -170, 179, 180]:
    base = old.old(phi, period=40, offset=15)
    p = m.point(phi)
    print("angle %4d: original %4d, patch %4d" % (phi, base, p))
    assert err(p, phi) <= 1 and p != -32768
print("20 log10(0.5) =", m.r(B + 0x3EE8, "d"))
assert abs(m.r(B + 0x3EE8, "d") + 6.020599913) < 1e-8


print("Calibration test, physical -55 and positive delay 10:", m.point(-55, cal=10))
assert m.point(-55, cal=10) == -45
assert m.point([178, -179, 179]) in (179, 180, -180)
assert m.point(-45, amp=0) == -32768
assert m.point(15, n=101) == -32768
assert m.point([0, 120, -120]) == -32768
assert m.point(-45, period=40, dc=110, step=3) == -45
print("Invalid phase, DC offset, circular average, stepped capture: OK")


# Trace update (including stock logarithmic sweep, numeric functions and drawing
# dispatch) with a 1st order synthetic RC lowpass, followed by a highpass.
def rc(f, hp=False):
    a = math.atan(f / 1000)
    return (90 * hp - math.degrees(a)), (math.sin(a) if hp else math.cos(a))


def sweep(hp):
    scope = TestScope(mod)
    _, gate = loadpart("gate", GATE)
    _, pc = loadpart("pc", PC)
    scope.m.mem_write(EXT, mod[DISK:DISK + END - EXT])
    scope.w(gate["ready"], "I", 1)
    scope.w(B + 0x54, "III", 100, 100000, 24)
    scope.w(B + 0xAC60, "B", 1)
    scope.w(B + 0xAC64, "II", 280, 560)

    def feed(k, f):
        p, r = rc(f, hp)
        return wave(p, period=37.91, offset=k * 37), 1000000, round(r * 1000000)

    scope.put = feed
    scope.run(0x37AB8)
    # Execute the native sweep exit hook, then compare the USB snapshot
    # with every displayed point, including both endpoints.
    assert scope.r(pc["table_id"], "B") != 0
    assert struct.unpack("<4I", scope.m.mem_read(pc["table_info"] + 8, 16)) == (25, 100, 100000, 1000)
    for j in range(25):
        assert scope.r(0x43BD0000 + j * 12, "d") == scope.r(B + 0x3EE8 + 8 * j, "d")
        assert scope.r(0x43BD0008 + j * 12, "i") == scope.r(B + 0x7D68 + 2 * j, "h")
    print("HP" if hp else "LP", scope.n, "acquisitions", scope.f[::3])
    assert scope.n == 75 and all(len(set(scope.f[i : i + 3])) == 1 for i in range(0, 75, 3))
    assert abs(scope.f[24] - 1000) <= 1
    assert len(scope.labels) == 14 and len(scope.levels) == 14, (scope.labels, scope.levels)
    print("Axis labels and cursor phase:", [round(v, 2) for _, _, v in scope.labels])
    assert abs(scope.labels[0][2] - scope.r(B + 0x20, "d")) < 1e-8
    for j in range(25):
        ph, gain = rc(scope.f[3 * j], hp)
        y = scope.r(B + 0x7D68 + 2 * j, "h")
        assert abs(y - ph) <= 1, (y, ph)
        assert abs(scope.r(B + 0x3EE8 + 8 * j, "d") - 20 * math.log10(gain)) < 0.001
    assert abs(scope.r(B + 0xACA0, "d") - (-45 + 90 * hp)) <= 1
    assert abs(scope.r(B + 0xAC88, "d") + 3.01) < 0.02
    assert abs(scope.r(B + 0xAC70, "d") - 1000) < 0.1
    assert abs(scope.labels[-3][2] - (-45 + 90 * hp)) <= 1
    assert all(t in scope.text for t in (b"C1 ", b"C2 ", b"DC ", b"deg")), scope.text
    for ink in (0x88FF, 0xFF8800):
        points = [(x, a, b) for c, x, a, b in scope.lines if c == ink]
        assert len(points) >= 835, (ink, len(points))
        assert all(58 <= a <= b <= 468 for x, a, b in points), points[:5]
    print(
        "RC cutoff cursor:",
        scope.r(B + 0xAC70, "d"),
        scope.r(B + 0xAC88, "d"),
        scope.r(B + 0xACA0, "d"),
    )
    return scope


lp = sweep(False)
hp = sweep(True)


# Exercise original and patched code across sub-sample alignment, offsets,
# near-Nyquist sampling in this instrument's specified range, and additive noise.

ee = []
oo = []
flipped = []
dropped = 0
for k in range(72):
    phi = ((-174.4 + 17.39 * k + 180) % 360) - 180
    t = [9.98, 12.41, 23.88, 52.6, 81.97, 117.51][k % 6]
    kw = dict(period=t, offset=37 * k, dc=8, noise=3, seed=k + 12)
    vo = old.old(phi, **kw)
    v = m.point(phi, **kw)
    if v == -32768:
        dropped += 1
        continue
    ee.append(err(v, phi))
    oo.append(err(vo, phi))
    flipped.append(err(-vo, phi))
print(
    "Noisy samples: %d/72 valid, original MAE %.3f, original with sign alone reversed %.3f"
    % (len(ee), statistics.mean(oo), statistics.mean(flipped))
)
print("Patched MAE %.3f, maximum %.3f degrees" % (statistics.mean(ee), max(ee)))
assert dropped == 0 and max(ee) <= 2
# Continuous crossing; no jumps through the middle of the graph
values = [m.point(v, idx=k) for k, v in enumerate([-154, -172, -179, 179, 174, 165])]
print("Phase unwrap:", values)
assert values == [-154, -172, -179, -181, -186, -195]
# Sanity checks on row and cursor bounds with an invalid sample.
m.w(B + 0x5C, "I", 5)
m.w(B + 0xAC64, "II", 168, 672)
m.w(B + 0xAC60, "B", 1)
m.w(B + 0x7D68 + 2, "h", -32768)
m.w(B + 0x3EE8 + 8, "d", -32768.0)
m.w(B + 0xAD19, "BB", 1, 1)
m.sym("plot")
m.sym("cursors")
assert m.r(B + 0xACA0, "d") == -32768 and m.r(B + 0xACA8, "d") == -186
assert m.r(B + 0xACB0, "d") == -32768 and m.r(B + 0x9CC0 + 336, "H") == 0
m.run(0x39254)
m.run(0x37C3C)
assert m.text.count(b"--") >= 4 and m.labels[-1][-1] == -186
assert all(a > 58 for c, x, a, b in m.lines if c == 0x88FF)
print("Gaps, missing cursor labels, phase outside +/-180: OK")
# Three distinct input ratios with a known arithmetic mean.
m2 = TestScope(mod)
m2.put = lambda k, f: (wave(-45), 1000000, [400000, 500000, 600000][k % 3])
m2.run(0x3A044, 1000)
m2.sym("measure")
assert abs(m2.r(B + 0x68, "d") - 0.5) < 1e-10
print("Gain mean of 0.4, 0.5, 0.6:", m2.r(B + 0x3EE8, "d"))
# A stop event during the first repeat must abort further capture.
m2.on_event = lambda s: s.w(TOUCH + 0x15, "B", 1)
m2.n = 0
m2.run(0x3A300)
assert m2.n == 0 and m2.r(B + 0x47, "B") == 0
m2.w(TOUCH + 0x15, "B", 0)
m2.on_event = lambda s: s.w(TOUCH + 0x15, "B", int(s.n == 1))
m2.run(0x3A300)
assert m2.n == 1 and m2.r(B + 0x47, "B") == 0
print("Abort at first capture and repeat: OK")
# Inclusive endpoint on a 500-step sweep; check interpolated last column.
m3 = TestScope(mod)
m3.w(B + 0xAC60, "B", 1)
m3.w(B + 0xAD19, "BB", 1, 1)
m3.w(B + 0x5C, "I", 500)
m3.w(B + 0x3EE8 + 500 * 8, "d", -20.0)
m3.w(B + 0x7D68 + 500 * 2, "h", -80)
m3.w(B + 0xAC64, "II", 0, 840)
m3.sym("plot")
m3.sym("cursors")
assert m3.r(B + 0xACA8, "d") == -80 and m3.r(B + 0xAC90, "d") == -20
assert m3.r(B + 0x8D20 + 2 * 839, "H") > m3.r(B + 0x8D20 + 2 * 838, "H")
assert m3.r(B + 0x18, "d") < -20 and m3.r(B + 0x28, "d") < -80
print("Scale and interpolation with 501 samples: OK")
m3.w(B + 0xAD19, "BB", 0, 1)
m3.sym("plot")
m3.sym("cursors")
assert m3.r(B + 0xACA8, "d") == m3.r(B + 0xAC90, "d") == -32768
assert not any(m3.m.mem_read(B + 0x8D20, 2 * 840)) and not any(m3.m.mem_read(B + 0x9CC0, 2 * 840))
print("No fake line after a failed sweep: OK")
# Replay in Hold, then a different response with the same scale controls.
hp.w(B + 0x45, "B", 1)
hp.labels.clear()
hp.run(0x37AB8)
assert hp.n == 75 and hp.labels[-3][2] == 45
hp.w(B + 0x45, "B", 0)
hp.put = lambda k, f: (wave(-90), 1000000, 1000000)
hp.labels.clear()
hp.run(0x37AB8)
assert hp.n == 150 and hp.labels[-3][2] == -90
assert abs((hp.labels[0][2] + hp.labels[10][2]) / 2 + 90) < 0.00001
assert hp.r(B + 0x18, "d") < 0 < hp.r(B + 0x10, "d")
print("Hold and changed response, first-frame axes and constant 0 dB: OK")
# Exercise the real degree formatter. Intercept only integer glyph and text draws.
fmt = Machine(mod)
nums = []


def format_sink(m, a, size, user):
    if a == BASE + 0x2D6D4:
        raw = args(m)[2]
        value = raw if raw < 2**31 else raw - 2**32
        digits = fmt.r(m.reg_read(UC_ARM_REG_SP), "I")
        nums.append(value / (10**digits))
    m.reg_write(UC_ARM_REG_PC, m.reg_read(UC_ARM_REG_LR))


for f in [0x2D6D4, 0x2CE7C]:
    fmt.m.hook_add(UC_HOOK_CODE, format_sink, begin=BASE + f, end=BASE + f)
for v in (-270.0, -185.0, -45.0, 0.0, 45.0, 185.0, 270.0):
    fmt.m.reg_write(UC_ARM_REG_R2, 1)
    fmt.m.reg_write(UC_ARM_REG_D0, struct.unpack("<Q", struct.pack("<d", v))[0])
    fmt.run(syms["angle"] | 1, 100)
    assert nums[-1] == v, (nums, v)
print("Numeric formatter input confirmed:", nums)
print("PASS")
