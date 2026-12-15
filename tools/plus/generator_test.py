"""ARM regressions for the GEN wizard and the two-slot setup journal."""

import struct
import zlib

from unicorn import UC_HOOK_MEM_READ

from plus.armtest import DATA, SYS
from plus.lab import Rig, g
from plus.plus_test import FRAME, GEN0, entry, rig, stage, tick, value, wizard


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
    alt = Recorder(m.files.copy(), latest)
    assert alt.fail is None and alt.r(SYS + 0x41, "B") == 4 and not alt.writes
    print("Setup: signed channel positions, retry delay, bad indexes and read fallback OK")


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
        files[second][:-1],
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


if __name__ == "__main__":
    for check in (settings, profiles, rewind, samples, single_inputs):
        check()
