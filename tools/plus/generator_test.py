"""ARM regressions for the GEN wizard and the two-slot setup journal."""

import itertools
import random
import statistics
import struct
import zlib
from fractions import Fraction

from unicorn import UC_HOOK_MEM_READ
from unicorn.arm_const import UC_ARM_REG_R0

from plus.armtest import BASE, DATA, SYS
from plus.extend import PC
from plus.lab import Rig, g, p
from plus.plus_test import FRAME, GEN0, entry, gen_record, rig, stage, tick, value, wizard


class Recorder(Rig):
    """Observe GEN programming and optionally fail one FAT read."""

    def __init__(self, files=None, fail=None):
        self.fail = fail
        self.programs = []
        super().__init__(files=files)
        assert self.start() == 1
        self.waves()
        self.ui()

    def service(self, f, a, b, c, d):
        if f == 0x59F7C and self.opened[a] == self.fail:
            self.fail = None
            return 1
        if f == 0x4D18C:
            self.programs.append((self.r(GEN0, "I"), self.r(g["gen_enabled"], "I")))
        return super().service(f, a, b, c, d)


def advance(m, ms):
    m.w(tick, "I", (m.r(tick, "I") + ms) & 0xFFFFFFFF)
    m.ui()


def settings():
    m = rig()
    m.scene(6)
    offsets = {0x60: -65, 0xE0: -2, 0x120: -111, 0x1A0: -320}
    for pos, n in offsets.items():
        m.w(SYS + pos, "i", n)
    assert m.tap(630, 118)
    m.scene(5)
    m.w(SYS + 0x41, "B", 6)
    m.failure = True
    advance(m, 1000)
    assert value(m, "retryLater")
    m.failure = False
    advance(m, 4999)
    assert len(m.writes) == 1
    advance(m, 1)
    assert m.writes == ["/T4RUN1.CFG", "/T4RUN0.CFG"] and not value(m, "retryLater")
    latest = "/T4RUN0.CFG"
    restored = rig(m.files.copy())
    assert restored.r(SYS + 0x41, "B") == 6
    for pos, n in offsets.items():
        assert restored.r(SYS + pos, "i") == n
    advance(restored, 5000)
    assert not restored.writes
    # CRC alone cannot catch an invalid channel/table index in a complete file.
    for pos in (12, 14, 15, 21, 22, 23, 25):
        damaged = bytearray(m.files[latest])
        damaged[pos] = 255
        struct.pack_into("<I", damaged, 64, zlib.crc32(damaged[:64]))
        alt = rig({**m.files, latest: bytes(damaged)})
        assert alt.r(SYS + 0x41, "B") == 4 and not alt.writes, pos
    for damaged in (m.files[latest][:-1], m.files[latest] + b"!", m.files[latest] * 2):
        alt = rig({**m.files, latest: damaged})
        assert alt.r(SYS + 0x41, "B") == 4 and not alt.writes and not alt.opened, len(damaged)
    for pos, fmt, n in [(30, "H", 65535), (56, "q", -(1 << 63)), (56, "q", 1 << 62),
                        (56, "q", 476 * 200_000_000), (56, "q", -476 * 200_000_000)]:
        damaged = bytearray(m.files[latest])
        struct.pack_into("<" + fmt, damaged, pos, n)
        struct.pack_into("<I", damaged, 64, zlib.crc32(damaged[:64]))
        alt = rig({**m.files, latest: bytes(damaged)})
        assert alt.r(SYS + 0x41, "B") == 4 and not alt.writes, (pos, n)
    for n in (-475, 0, 475):
        valid = bytearray(m.files[latest])
        struct.pack_into("<q", valid, 56, n * 200_000_000)
        struct.pack_into("<I", valid, 64, zlib.crc32(valid[:64]))
        alt = rig({**m.files, latest: bytes(valid)})
        assert alt.r(SYS + 0x570, "q") == n * 200_000_000 and not alt.writes
    alt = Recorder(m.files.copy(), latest)
    assert alt.fail is None and alt.r(SYS + 0x41, "B") == 4 and not alt.writes
    print("Setup: signed channel positions, retry delay, bad indexes and read fallback OK")


def setup_journal():
    """Never overwrite the last CFG after a partial load or changed card."""
    first, second = "/T4RUN1.CFG", "/T4RUN0.CFG"

    class Card(Recorder):
        def __init__(self, *args):
            self.cfg = []
            super().__init__(*args)

        def service(self, f, a, b, c, d):
            if f == 0x59B8C:
                name = bytes(self.mem.mem_read(b, 32)).split(b"\0")[0].decode()
                if name in (first, second):
                    self.cfg.append((name, c))
            return super().service(f, a, b, c, d)

    def revise(raw, seq, gain):
        body = bytearray(raw)
        struct.pack_into("<I", body, 4, seq)
        body[15] = gain
        struct.pack_into("<I", body, 64, zlib.crc32(body[:64]))
        return bytes(body)

    def choice(m, enabled):
        m.scene(6)
        assert m.tap(630 if enabled else 455, 122)
        m.scene(5)

    def idle(m):
        before = m.cfg.copy()
        for dt in (999, 1, 1000, 1000, 1000, 1000, 60000):
            advance(m, dt)
        m.ui("shutdown")
        assert m.cfg == before and not m.opened  # no background card polling

    m = Card()
    assert m.cfg == [(second, 1), (first, 1)]
    idle(m)
    choice(m, True)
    assert m.writes == [first]
    idle(m)
    m.cfg.clear()
    m.w(SYS + 0x41, "B", 6)
    advance(m, 1000)
    assert m.cfg == [(second, 1), (first, 1), (second, 10), (second, 1)]
    assert m.writes == [first, second]
    files = m.files.copy()
    idle(m)

    # Even though the older slot loads, its sequence is not safe for
    # autosave, an explicit choice or a write while shutting down.
    m = Card(files.copy(), second)
    assert m.fail is None and m.r(SYS + 0x41, "B") == 4 and value(m, "setupBlocked")
    m.w(SYS + 0x40, "B", 1)
    idle(m)
    choice(m, False)
    assert value(m, "setupBlocked") and value(m, "resumeOn") and value(m, "writeError")
    assert not m.writes and m.files == files
    idle(m)

    for fault in ("older", "read", "removed", "crc", "newer", "wrong-slot"):
        disk = {first: files[second]} if fault == "wrong-slot" else files.copy()
        m = Card(disk, first if fault == "older" else None)
        assert m.r(SYS + 0x41, "B") == 6
        if fault == "read":
            m.fail = first
        elif fault == "removed":
            m.files.clear()
        elif fault == "crc":
            m.files[second] = revise(files[second], 2, 5)
        elif fault == "newer":
            m.files[first] = revise(files[first], 3, 5)
        m.w(SYS + 0x41, "B", 7)
        expected = m.files.copy()
        advance(m, 1000)
        assert value(m, "setupBlocked") and not m.writes and m.files == expected, fault
        idle(m)
        if fault == "wrong-slot":
            continue
        # The operator restores the unchanged original card and explicitly retries.
        m.files = files.copy()
        choice(m, True)
        assert not value(m, "setupBlocked") and not value(m, "writeError")
        assert m.files[second] == files[second] and m.writes == [first]
        assert Card(m.files.copy()).r(SYS + 0x41, "B") == 7
        idle(m)

    # The new file can be present even if reading it back fails. A
    # retry after the five-second delay must not overwrite that slot.
    m = Card({first: files[first]})
    m.fail = second
    m.w(SYS + 0x41, "B", 8)
    advance(m, 1000)
    assert m.fail is None and value(m, "retryLater") and m.writes == [second]
    count = len(m.cfg)
    advance(m, 4999)
    assert len(m.cfg) == count
    advance(m, 1)
    assert value(m, "setupBlocked") and m.writes == [second] and m.files[first] == files[first]
    idle(m)

    # Valid old T4 flags are normalized in RAM, not rewritten. A genuine
    # setting change still works, including sequence rollover to zero.
    old = bytearray(files[first])
    old[28] |= 2
    old[29] = 0
    m = Card({first: revise(old, 0xFFFFFFFF, 4)})
    idle(m)
    m.w(SYS + 0x41, "B", 7)
    advance(m, 1000)
    assert m.writes == [second] and struct.unpack_from("<I", m.files[second], 4)[0] == 0
    assert Card(m.files.copy()).r(SYS + 0x41, "B") == 7
    print("CFG journal: stale slots, changed card, retry, legacy, rollover and no idle I/O OK")


def profiles():
    def record(seq, source, gain, bias):
        body = struct.pack(
            "<III5i", 0x31434750, seq, zlib.crc32(bytes(12)), source, gain, bias, 1000000, 0
        )
        return body + struct.pack("<I", zlib.crc32(body))

    first, second = "/T4GEN1.CAL", "/T4GEN0.CAL"
    files = {first: record(1, 1, 1000000, -5), second: record(2, 2, 1000000, 5)}
    assert value(rig(files), "live") == 2
    for damaged in (
        record(2, 4, 11, 0),  # A valid input-zero record, misplaced in a GEN slot.
        record(2, 2, 1000000, -2147483648),
        record(2, 2, 4000001, 0),
        files[second][:-1], files[second] + b"\0", files[second] * 2,
        bytes(len(files[second])),
    ):
        alt = rig({**files, second: damaged})
        assert value(alt, "live") == 1 and not alt.writes
    m = Recorder(files.copy(), second)
    assert m.fail is None and value(m, "live") == 1 and not m.writes
    wizard(m)
    # An unrelated action cancels a pending confirmation.
    assert m.wizardTap(824, 233) and m.wizardTap(510, 93) and m.wizardTap(824, 233)
    assert not m.writes and value(m, "live") == 1
    m.fail = second
    assert m.wizardTap(824, 233)
    assert m.fail is None and value(m, "issue") == 5 and value(m, "live") == 1
    assert m.files[first] == files[first] and not m.opened
    print("GEN: wrong record type, invalid gain/bias, failed reads and reset confirmation OK")


def rewind():
    m = Recorder()
    m.w(GEN0, "4i", 7331, 1200, -70, 430)
    m.w(g["gen_enabled"], "I", 1)
    wizard(m)
    assert m.wizardTap(600, 191)
    m.event(734, 327, 1)
    m.event(729, 327, 2, 734, 327)
    assert stage(m) == 9 and not value(m, "armed")
    assert m.wizardTap(819, 281)
    m.event(395, 230, 1)
    m.event(402, 230, 2, 395, 230)
    assert not value(m, "typed")
    for row in range(4):
        for col in range(3):
            x, y = 335 + 72 * col, 174 + 36 * row
            for dx, dy in ((66, 0), (71, 31), (0, 32), (65, 35)):
                assert m.wizardTap(x + dx, y + dy)
                assert not value(m, "typed") and not value(m, "negative")
    for j in range(9):
        x, y = 335 + 72 * (j % 3), 174 + 36 * (j // 3)
        assert m.wizardTap(x, y) and value(m, "magnitude") == j + 1
        assert m.wizardTap(544, 313) and not value(m, "typed")
        assert m.wizardTap(x + 65, y + 31) and value(m, "magnitude") == j + 1
        assert m.wizardTap(479, 282) and not value(m, "typed")
    assert m.wizardTap(745, 289) and value(m, "issue") == 2
    entry(m, 1010)
    assert m.wizardTap(627, 370) and value(m, "step") == 0
    entry(m, 1000)
    assert m.wizardTap(800, 370) and value(m, "step") == 0
    assert m.programs == [(0, 1)] * 5, m.programs
    assert m.wizardTap(880, 24) and not stage(m)
    assert m.programs[-1] == (7331, 1) and m.r(g["gen_enabled"], "I") == 1
    assert bytes(m.mem.mem_read(GEN0, 16)) == struct.pack("<4i", 7331, 1200, -70, 430)
    assert not m.writes
    print("GEN: keypad gaps, Back and Restart without a pulse, original output restored OK")


def samples():
    m = rig()
    wizard(m)
    assert m.wizardTap(407, 187) and m.wizardTap(812, 272)
    reads = 0

    def count(*_):
        nonlocal reads
        reads += 1

    size = 4096
    m.mem.hook_add(UC_HOOK_MEM_READ, count, begin=DATA, end=DATA + size * 2 - 1)
    m.signals([[16064] * size] * 2)
    m.w(SYS + 0x9B8, "q", -1000000)
    advance(m, 199)
    assert not reads
    advance(m, 1)
    assert reads == size and value(m, "stable") == 1
    m.ui()
    assert reads == size and value(m, "stable") == 1
    # A spurious high word must not look like the valid low word above.
    m.w(SYS + 0x9B8, "q", 2**32 - 1000000)
    m.w(FRAME, "I", m.r(FRAME, "I") + 1)
    m.ui()
    assert not value(m, "stable") and not value(m, "previewValid")
    print("GEN: one pass per fresh DC capture, no reads on repaint, invalid 64-bit mean OK")


def banks():
    m = rig()
    zero = 251 * 64
    result = 0x43070000
    for ch in (0, 1):
        m.w(SYS+0x60+192*ch, "I", 251)
        m.w(SYS+0x9D8+96*ch, "Q", 1000000)

        def capture(row, sign=0, paired=4, avg=0):
            m.signals([row, row])
            m.w(result, "i", -9999)
            m.w(SYS+0x9B8+96*ch, "q", avg)
            for i, v in enumerate((sign, paired, result), 1):
                m.mem.reg_write(UC_ARM_REG_R0+i, v)
            m.run(m.r(PC+24, "I")-BASE, ch)
            return m.mem.reg_read(UC_ARM_REG_R0), m.r(result, "i")

        assert capture([zero+55, zero-55]*4096) == (1, 0)
        assert capture([zero]*65535) == (1, 0)
        assert capture([zero]*65536) == (0, -9999)
        for rail in (0, 32192, 65535):
            row = [zero]*12000
            row[499] = rail
            assert capture(row) == (0, -9999)
        for sign in (-1, 1):
            row = ([zero-2015]*8 + [zero+2015]*8)*128
            assert capture(row, sign, 0, sign*410) == (1, sign*500)
            assert capture(row, sign, 0, -sign*410) == (1, sign*499)
    print("GEN calibration on both inputs: all banks, both rails and rounding before display OK")


def inverse_calibration():
    m = rig()
    rng = random.Random(351)
    points = (-1000, -750, 0, 750, 1000)
    fit, = (a for k, a in p.items() if k.split(".")[0] == "dcFit")
    for i in range(250):
        scale = Fraction(rng.randrange(650, 3200), 1000)
        offset = rng.randrange(-135, 136)
        y = [round(x*scale) + offset + rng.randrange(-2, 3) for x in points]
        y[i % 5] += rng.choice((-12, 12))  # one deviant observation
        m.w(p["before"], "7i", y[0], y[2], y[4], 0, 0, y[1], y[3])
        m.run(fit-BASE)
        assert m.mem.reg_read(UC_ARM_REG_R0), (i, y)
        slope = statistics.median(
            Fraction(b-a, v-u) for (a, u), (b, v) in itertools.combinations(zip(points, y), 2)
        )
        intercept = statistics.median(x-v*slope for x, v in zip(points, y))
        assert abs(m.r(p["trial"]+4, "i") - 1000000*slope) <= 1
        assert abs(m.r(p["trial"]+8, "i") - intercept) < 0.51
    print("Inverse DC fit vs exact pairwise slopes, medians and offsets on 250 sets OK")


def single_inputs():
    # The unselected input is deliberately silent. Only the selected channel
    # should supply DC readings, square plateaus and the frequency check.
    for ch in (0, 1):
        m = rig()
        wizard(m)
        if ch:
            assert m.wizardTap(550, 96)
        assert m.wizardTap(407, 187) and m.wizardTap(812, 272)
        for expected in (-1000, 0, 1000, 1000, -1000, -750, 750, 500, 500, -500, 0, 10, -10):
            dc, peak = m.r(GEN0 + 8, "i"), m.r(GEN0 + 4, "i") // 2
            assert dc + (peak if expected > 0 else -peak) == expected
            div = 5 if stage(m) == 4 and value(m, "step") >= 3 else 1000
            m.w(SYS + 0x50 + 192 * ch, "Q", div * 1000)
            m.w(SYS + 0x9B8 + 96 * ch, "q", dc * 1000)
            m.w(SYS + 0x9D8 + 96 * ch, "q", 1000000 if peak else 0)
            pair = [[251 * 64] * 64 for _ in range(2)]
            pair[ch] = [
                251 * 64 + round((dc + (peak if i % 16 < 8 else -peak)) * 63 * 64 / div)
                for i in range(64)
            ]
            for _ in range(5):
                m.signals(pair)
                advance(m, 250)
        assert stage(m) == 5 and value(m, "live") == (4 if ch else 1)
        assert m.writes == ["/T4GEN1.CAL"] and not m.r(g["gen_enabled"], "I")
    print("GEN: full CH1-only and CH2-only AUTO with silent alternate input OK")


def calibration_journal():
    """Never use a stale or unreadable T4*.CAL slot as the overwrite target."""
    first, second = "/T4GEN1.CAL", "/T4GEN0.CAL"
    old = gen_record(1, 1000000, -5)
    changed = gen_record(2, 1000000, 7)

    def numbered(record, seq):
        body = record[:4] + struct.pack("<I", seq) + record[8:-4]
        return body + struct.pack("<I", zlib.crc32(body))

    class Card(Recorder):
        open_fault = close_fault = None

        def service(self, f, a, b, c, d):
            if f == 0x59B8C and c == 1 and self.open_fault:
                if bytes(self.mem.mem_read(b, 32)).split(b"\0")[0].decode() == self.open_fault:
                    return 1
            if f == 0x5A694 and self.opened[a] == self.close_fault:
                super().service(f, a, b, c, d)
                return 1
            return super().service(f, a, b, c, d)

    def reset(m):
        wizard(m)
        assert m.wizardTap(824, 233) and m.wizardTap(824, 233)
        assert not m.opened

    for fault in ("boot", "open", "read", "close", "removed", "changed", "newer", "wrong-slot"):
        files = {second if fault == "wrong-slot" else first: old}
        m = Card(files.copy(), first if fault == "boot" else None)
        before = bytes(m.mem.mem_read(p["live"], 20))
        if fault == "open":
            m.open_fault = second  # inaccessible empty slot is not FR_NO_FILE
        elif fault == "read":
            m.fail = first
        elif fault == "close":
            m.close_fault = first
        elif fault == "removed":
            m.files.clear()
        elif fault == "changed":
            m.files[first] = changed  # same sequence, different CRC
        elif fault == "newer":
            m.files[second] = numbered(changed, 2)
        expected = m.files.copy()
        reset(m)
        assert value(m, "issue") == 5 and not m.writes and m.files == expected, fault
        assert bytes(m.mem.mem_read(p["live"], 20)) == before

    # Zero calibration previously overwrote the only valid slot on a
    # transient read error at boot. Exercise the automatic save path.
    zero = "/T4ZERO1.CAL"
    files = {zero: gen_record(4, 11, 3), first: old}
    m = Card(files.copy(), zero)
    assert m.fail is None
    wizard(m)
    assert m.wizardTap(420, 232) and m.wizardTap(820, 281)
    for div in (1000, 5, 5):
        m.w(SYS + 0x50, "Q", div*1000)
        m.w(SYS + 0x9B8, "q", 0)
        m.w(SYS + 0x9D8, "Q", 0)
        for _ in range(5):
            m.signals([[251*64]*64, [0]*64])
            advance(m, 250)
    assert stage(m) == 1 and value(m, "issue") == 5 and not value(m, "armed")
    assert not m.writes and m.files == files and not m.opened

    # A verification error may happen after a complete physical write.
    # Preserve the prior slot and leave the live profile untouched.
    m = Card({first: old})
    m.fail = second
    reset(m)
    assert m.fail is None and m.writes == [second] and m.files[first] == old
    assert value(m, "issue") == 5 and value(m, "live") == 1

    # A previous damaged slot is replaceable. Compare sequence numbers
    # modulo 2**32, including the wrap from slot 1 to slot 0.
    for seq in (1, 0xFFFFFFFF):
        good = numbered(old, seq)
        m = Card({first: good, second: old[:-1]})
        reset(m)
        assert not value(m, "issue") and m.writes == [second] and m.files[first] == good
        assert struct.unpack_from("<I", m.files[second], 4)[0] == (seq+1) & 0xFFFFFFFF
        assert not value(Card(m.files.copy()), "live")
    print("CAL journal: boot/read/close faults, swapped media, zero, verification and wrap OK")


def zero_confirmation():
    old_profile = gen_record(1, 968992, -4, 1001502)
    slots = ("/T4ZERO1.CAL", "/T4ZCH21.CAL", "/T4Z121.CAL")

    def snapshot(m):
        fields = [(0x3C, 1), (0x660, 1), (0x27A, 1), (0x27C, 1), (0x27E, 2), (0x588, 1), (0x570, 8)]
        for k in (0, 1):
            fields += [(0x3E + 196*k, 4), (0x46 + 196*k, 1), (0x60 + 192*k, 4), (0xE0 + 192*k, 4)]
        scope = b"".join(m.mem.mem_read(SYS + off, size) for off, size in fields)
        gen = bytes(m.mem.mem_read(GEN0 - 2, 18))
        return scope, gen, m.r(g["gen_enabled"], "I"), bytes(m.mem.mem_read(p["live"], 20))

    def modal():
        m = Recorder(files.copy())
        m.programs.clear()  # boot restored the saved profile before opening the wizard
        m.w(SYS + 0x7AC, "B", lang)
        m.w(SYS + 0x3C, "B", 1)
        m.w(SYS + 0x570, "q", -4000)
        m.w(SYS + 0x27E, "H", 172)
        m.w(GEN0, "4i", 7331, 1200, -70, 430)
        m.w(g["gen_enabled"], "I", enabled)
        for k in (0, 1):
            m.w(SYS + 0x3E + k*196, "4B", 1-k, 1, 1, 7)
            m.w(SYS + 0x60 + k*192, "i", -42 + 570*k)
        wizard(m)
        for _ in range(mode):
            assert m.wizardTap(550, 96)
        before = snapshot(m)
        assert before[-1] == old_profile[12:-4]
        assert m.wizardTap(420, 232)
        advance(m, 9000)
        assert stage(m) == 9 and not value(m, "armed")
        assert snapshot(m) == before and not m.programs and not m.writes and m.files == files
        return m, before

    def feed(m, mv):
        rows = []
        for k in (0, 1):
            if k != mode and mode != 2:
                rows.append([0] * 64)
                continue
            gain = m.r(SYS + 0x41 + 196*k, "B")
            div = 1000 if gain == 4 else 5 << (11 - gain)
            rows.append([251*64 + round(mv*4032/div)] * 64)
            m.w(SYS + 0x50 + 192*k, "Q", div*1000)
            m.w(SYS + 0x9B8 + 96*k, "q", mv*1000)
            m.w(SYS + 0x9D0 + 96*k, "Q", 0)
            m.w(SYS + 0x9D8 + 96*k, "Q", 0)
        for _ in range(5):
            m.signals(rows)
            advance(m, 250)

    for lang, mode in itertools.product((1, 3), range(3)):
        old_zero = gen_record(5 if mode == 2 else 4, 11, 3)
        files = {"/T4GEN1.CAL": old_profile, slots[mode]: old_zero}
        for enabled in (1, 0):
            m, before = modal()
            m.event(734, 327, 1)
            m.event(729, 327, 2, 734, 327)  # released just outside Start
            if enabled:
                assert m.wizardTap(820, 281)  # hidden button
            else:
                m.w(g["gen_enabled"], "I", 1)  # state changed after drawing
                assert m.wizardTap(820, 281)
                m.w(g["gen_enabled"], "I", 0)
            assert stage(m) == 9 and m.wizardTap(400, 281) and stage(m) == 1
            assert snapshot(m) == before and not m.programs and not m.writes and m.files == files
            assert m.wizardTap(420, 232) and m.wizardTap(880, 24) and not stage(m)
            assert snapshot(m) == before and not m.programs and not m.writes and m.files == files
        for outcome in ("exit", "timeout", "offset", "repeat", "file", "save"):
            m, before = modal()
            assert m.wizardTap(820, 281) and stage(m) == 6 and value(m, "armed")
            if outcome == "exit":
                feed(m, 2)
                assert m.wizardTap(880, 24) and not stage(m)
            elif outcome == "timeout":
                advance(m, 8000)
            elif outcome == "offset":
                feed(m, 120)
            else:
                feed(m, 2)
                feed(m, 0)
                assert value(m, "step") == 2 and not m.writes
                m.failure = outcome == "file"
                feed(m, 4 if outcome == "repeat" else 0)
            assert snapshot(m) == before and not value(m, "armed"), (lang, mode, outcome)
            assert m.programs and all(on == 0 for _, on in m.programs) and not m.opened
            if outcome == "save":
                target = slots[mode].replace("1.CAL", "0.CAL")
                assert stage(m) == 7 and m.writes == [target] and m.files[slots[mode]] == old_zero
                assert struct.unpack_from("<i", m.files[target], 20)[0] == 2
                assert m.wizardTap(408, 194) and stage(m) == 9 and not value(m, "armed")
                continue
            assert not m.writes and m.files == files
            if outcome == "file":
                assert stage(m) == 1 and value(m, "issue") == 5
            elif outcome != "exit":
                assert stage(m) == 8 and m.wizardTap(800, 370) and stage(m) == 9
                assert m.wizardTap(400, 281) and stage(m) == 1
                assert snapshot(m) == before and not m.writes and m.files == files
    print("GEN input zero RU/EN: CH1, CH2 and both, interlock, cancel, retry and storage OK")


if __name__ == "__main__":
    for check in (settings, setup_journal, profiles, rewind, samples, banks, inverse_calibration, single_inputs,
                  zero_confirmation, calibration_journal):
        check()
