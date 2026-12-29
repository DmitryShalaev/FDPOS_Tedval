"""Exercise the LRADC path with exact host arithmetic and a silent FPGA."""
from fractions import Fraction
import random

from unicorn import UC_HOOK_MEM_READ

from plus.armtest import SYS, TOUCH
from plus.extend import DISK, EXT, END, GATE, loadpart
from plus.paths import OUT, ORIG
from plus.upstream_test import Bench

CLOCK = 0x42E68CD8
GAIN = 0x42E68C94
START = 0xFFFFFE0C
READING = 0x40031A84
LEVEL = SYS + 0x778
PIN = 0x01C2280C
SUM, MEAN, COUNT, LAST = range(0x42E68CA0, 0x42E68CB0, 4)
KNOTS = [3500, 3560, 3690, 3730, 3760, 3790, 3840, 3900, 3970, 4080, 4150]


def expected(raw, mv):
    if not 1 <= raw <= 63 or not 2500 <= mv <= 4500:
        return 0
    pct = 0
    for a, b in zip(KNOTS, KNOTS[1:]):
        if mv <= a:
            break
        if mv >= b:
            pct += 10
        else:
            pct += int(Fraction(10 * (mv - a), b - a) + Fraction(1, 2))
            break
    return (pct << 16) | ((mv + 5) // 10)


def averaging(image):
    ref, dut = Bench(ORIG.read_bytes()), Bench(image)
    for t in (ref, dut):
        t.call(0x4A2A0)
        t.fake(0x4A278, lambda *_: 0)
        t.fake(0x4A3C0, lambda *_: 0)
        t.fake(0x4A1F4, lambda *_: 0)
        t.fake(0x3CD44, lambda *_: 0)
        t.w(CLOCK, "I", (START + 1001) & 0xFFFFFFFF)
    gain, offset, trim = (Fraction(dut.r(GAIN+i, "f")) for i in (0, 4, 8))
    assert tuple(map(float, (gain, offset, trim))) == (32.94736862182617, 2565.73681640625, 170.0)
    cases = [(n, v) for n in (3, 5, 11, 16) for v in range(63*n+1)]
    rng = random.Random(350)
    for _ in range(1000):
        n = rng.randrange(3, 1_000_000)
        cases.append((n, rng.randrange(63*n+1)))
    codes, levels, changed, errors = set(), set(), 0, []
    for n, total in cases:
        for t in (ref, dut):
            t.w(SUM, "4I", total, 0xAA55, n, START)
            t.call(0x4A448)
            assert t.r(MEAN, "I") == total // n
            assert not (t.r(COUNT, "I") or t.r(SUM, "I"))
            assert t.r(LAST, "I") == t.r(CLOCK, "I")
        assert ref.r(LEVEL, "B") == dut.r(LEVEL, "B")
        levels.add(dut.r(LEVEL, "B"))
        codes.add(total // n)
        correct = gain * total / n + offset + trim
        replacement = dut.r(READING, "I")
        assert replacement == expected(total // n, int(correct)), (n, total, correct, replacement)
        old = ref.r(READING, "I")
        changed += old != replacement
        if old and replacement:
            errors.append([abs(float(correct) - 10*(value & 65535)) for value in (old, replacement)])
    # Default gain takes integer codes 31..32 straight from level 3 to
    # 5. check-system-battery.cjs injects all 2003 mV, covering level 4.
    assert len(codes) == 64 and levels == set(range(11)) - {4} and changed > 1000
    assert max(e[1] for e in errors) <= 5 and max(e[0] for e in errors) > 30
    print(f"LRADC: {len(cases)} exact means, {changed} telemetry updates, 64 codes, 10 reachable levels preserved",
          "max display errors (mV)", *(round(max(column), 4) for column in zip(*errors)))


def during_wait(image, mode, reason, enabled):
    b = Bench(image)
    if enabled:
        _, g = loadpart("gate", GATE)
        b.m.mem_write(EXT, image[DISK:DISK+END-EXT])
        b.w(g["ready"], "I", 1)
    b.m.mem_map(0x01C22000, 0x1000)
    b.w(CLOCK, "I", START)
    b.w(LAST, "I", START)
    b.w(PIN, "I", 0xDEADBE00 + (18 if reason == "low" else 41))
    b.w(SYS+0x27A, "B", mode)
    b.w(SYS+0x658, "I", int(reason == "idle"))
    b.call(0x4A2A0)
    b.call(0x4A1D0)
    log = []
    calls = 0

    def service(*_):
        nonlocal calls
        calls += 1
        b.w(CLOCK, "I", (START + calls*125) & 0xFFFFFFFF)
        if calls == 510 or any(r[1] == 0x4A1B4 for r in log):
            b.w(TOUCH+21, "B", 1)
        assert calls <= 510

    b.fake(0x1302C, service)
    for pc in (0x4A1B4, 0x42C40, 0x342CC, 0x34134, 0x42CF0, 0x3CD44, 0x4A278, 0x4927C):
        b.fake(pc, lambda a, *_, pc=pc: log.append((calls, pc, a)))
    b.fake(0x3F9D0, lambda *_: 0)
    b.m.hook_add(UC_HOOK_MEM_READ, lambda *_: log.append((calls, PIN, 0)), begin=PIN, end=PIN)
    b.call(0x3FCC0)
    assert not b.r(SYS+0x38, "B")
    assert b.r(SYS+0x27A, "B") == mode
    assert not any(pc in (0x4A278, 0x4927C) for _, pc, _ in log)
    sampled = [i for i, pc, _ in log if pc == PIN]
    assert sampled[:4] == [1, 3, 5, 7] and all(a+2 <= z for a, z in zip(sampled, sampled[1:]))
    assert b.r(LEVEL, "B") == (0 if reason == "low" else 9)
    assert b.r(READING, "I") == (333 if reason == "low" else 91 << 16 | 409)
    times = [i*125 for i, pc, _ in log if pc == 0x4A1B4]
    if reason == "normal":
        assert not times and calls == 510
    else:
        assert len(times) == 1 and (1000 if reason == "low" else 60000) < times[0] <= (1250 if reason == "low" else 61250)
        assert [a for _, pc, a in log if pc == 0x42CF0] == [3000]


if __name__ == "__main__":
    image = OUT.read_bytes()
    averaging(image)
    for mode in (1, 2):
        for reason in ("low", "idle", "normal"):
            for enabled in (False, True):
                during_wait(image, mode, reason, enabled)
    print("LRADC: 12 Normal/Single waits, timer wrap, silent FPGA, low battery, idle and USB gate OK")
