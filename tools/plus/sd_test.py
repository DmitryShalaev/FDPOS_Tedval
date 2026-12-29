"""Exercise the installed ARM FatFs, capture and BMP code on an in-memory SD."""

import struct

from plus.armtest import BASE, GEN, SYS
from plus.extend import DISK, END, EXT, GATE, loadpart
from plus.paths import OUT
from plus.upstream_test import Bench

BLOCK = 512
SECTORS = 131072  # Same 64 MiB disk geometry as tools/simulator-sd.js.
ZERO = bytes(BLOCK)
INDEX = b"/Captures/num_table.sys"
DATA = b"/Captures/data.cap"
BMP = b"/T7.BMP"
SLOTS, STRIDE = 500, 950
TABLE = SYS + 0xD744
LENGTH = SYS + 0x3DA53C
PATH, FILE, BUFFER, DONE = 0x43100000, 0x43100200, 0x43100600, 0x43300000


class CardBench(Bench):
    """Only sector I/O and the final GEN hardware update leave the guest."""

    def __init__(self, image, blocks):
        super().__init__(image)
        self.blocks = blocks
        self.writes = 0
        self.fail_read = None
        self.fail_write = None
        self.install_disk()
        self.fake(0x4D18C, lambda *_: None)
        self.w(SYS + 0x758, "H", SLOTS)
        self.w(SYS + 0xF9A, "H", 6)
        self.w(LENGTH + 8, "I", STRIDE)

    def install_disk(self):
        self.fake(0x49C38, lambda drive, *_: int(drive != 0))
        self.fake(0x49C78, self.read_blocks)
        self.fake(0x49CE8, self.write_blocks)
        self.fake(0x49D68, self.ioctl)

    def ioctl(self, drive, cmd, pointer, unused):
        assert drive == 0 and cmd <= 3
        if cmd:
            self.w(pointer, "H" if cmd == 2 else "I", (0, SECTORS, BLOCK, 1)[cmd])

    def read_blocks(self, drive, pointer, start, count):
        assert drive == 0 and count and start + count <= SECTORS
        if self.fail_read is not None and start <= self.fail_read < start + count:
            self.fail_read = None
            return 1  # RES_ERROR on exactly one disk_read.
        self.m.mem_write(pointer, b"".join(self.blocks.get(k, ZERO) for k in range(start, start + count)))

    def write_blocks(self, drive, pointer, start, count):
        assert drive == 0 and count and start + count <= SECTORS
        if self.fail_write is not None and start <= self.fail_write < start + count:
            self.fail_write = None
            return 1
        self.writes += count
        for i in range(count):
            block = bytes(self.m.mem_read(pointer + i * BLOCK, BLOCK))
            if block == ZERO:
                self.blocks.pop(start + i, None)
            else:
                self.blocks[start + i] = block

    def write_file(self, name, data):
        """Create a regular file via the firmware FAT implementation."""
        self.m.mem_write(PATH, name + b"\0")
        assert self.call(0x59B8C, FILE, PATH, 10) == 0, name
        if data:
            self.m.mem_write(BUFFER, data)
            assert self.call(0x5A1D4, FILE, BUFFER, len(data), DONE) == 0
            assert self.r(DONE, "I") == len(data), name
        assert self.call(0x5A694, FILE) == 0

    def read_file(self, name, size):
        self.m.mem_write(PATH, name + b"\0")
        assert self.call(0x59B8C, FILE, PATH, 1) == 0, name
        # Ask for an extra byte so a file with a stale tail fails as well.
        assert self.call(0x59F7C, FILE, BUFFER, size + 1, DONE) == 0
        assert self.call(0x5A694, FILE) == 0
        assert self.r(DONE, "I") == size, name
        return bytes(self.m.mem_read(BUFFER, size))

    def save_capture(self, payload):
        # Enter the native save path with a prepared Math selection.
        count = len(payload) // 2
        self.w(0x40028308, "B", 1)
        self.w(LENGTH - 8, "III", 2, 2 + count, count)
        self.m.mem_write(LENGTH + 12, payload)
        self.call(0x373E0)


class BootCard(CardBench):
    """Run the gate with a mounted virtual disk, no FatFs stubs."""
    def __init__(self, image, blocks):
        super().__init__(image, blocks)
        self.image = image
        self.flash_reads = []
        self.fail_flash = None
        self.fake(0x51CF0, lambda *_: 0)  # factory calibration and peripherals
        self.fake(0x3E6F4, lambda *_: 0)
        self.fake(0x43620, self.flash)
        _, self.gate = loadpart("gate", GATE)
        _, self.panel = loadpart("panel", EXT)
        assert not self.call(0x49B80)

    def flash(self, chip, offset, dst, size):
        assert not chip and 0 < size < 65536
        assert offset == 0x7A000 + dst - EXT and EXT <= dst < dst + size <= END
        self.flash_reads.append((dst, size))
        if self.fail_flash == len(self.flash_reads):
            return 1
        i = DISK + dst - EXT
        self.m.mem_write(dst, self.image[i:i + size])

    def boot(self):
        self.call(self.gate["boot"] - BASE)
        return self.r(self.gate["ready"], "I")

    def extension(self, name, *args):
        return self.call(self.panel[name] - BASE, *args)


def journal(image):
    import zlib
    blocks = {}
    t = CardBench(image, blocks)
    assert not t.call(0x49BB4) and not t.call(0x49B80)
    for slot, path, length in ((8, b"/T4RUN0.CFG", 72), (1, b"/T4GEN1.CAL", 36)):
        body = bytes((33 * i + 19) & 255 for i in range(length))
        end = 64 if slot >= 8 else 32
        body = body[:end] + struct.pack("<I", zlib.crc32(body[:end])) + body[end + 4:]
        for data in (body[:-1], body + b"!", body * 2, b"", body):
            t.write_file(path, data)
            r = BootCard(image, blocks)
            assert r.boot() == 1
            r.m.mem_write(BUFFER, bytes([0xA5]) * (length + 4))
            ok = r.extension("disk", slot, BUFFER, length, 0)
            assert ok == (data == body), (slot, len(data), ok)
            expected = body if ok else bytes([0xA5]) * length
            assert r.m.mem_read(BUFFER, length + 4) == expected + b"\xa5" * 4
            assert not r.writes
        sector = next(k for k, page in blocks.items() if page.startswith(body))
        r = BootCard(image, blocks)
        assert r.boot()
        r.fail_read = sector
        assert not r.extension("disk", slot, BUFFER, length, 0)
        assert r.fail_read is None and not r.writes
        r = BootCard(image, blocks)
        assert r.boot()
        r.m.mem_write(BUFFER, body[::-1])
        assert r.extension("disk", slot, BUFFER, length, 1)
        assert r.writes
        r = BootCard(image, blocks)
        assert r.boot() and r.read_file(path, length) == body[::-1]
    print("ARM FatFs: exact CFG/CAL sizes, extra byte, failed sector, write and remount OK")


def capture_failure(image):
    """A failed data transfer must not advertise a new, empty capture."""
    blocks = {}
    t = CardBench(image, blocks)
    assert not t.call(0x49BB4) and not t.call(0x49B80)
    t.call(0x4D164)
    first = struct.pack("<4H", 300, 400, 500, 700)
    second = struct.pack("<4H", 3000, 4000, 5000, 7000)
    t.save_capture(first)
    before = t.read_file(INDEX, 4 + 2 * SLOTS)
    payload = next(k for k, page in blocks.items() if first in page)
    for sector in (payload, payload + 3, payload + 8):
        trial = blocks.copy()
        u = CardBench(image, trial)
        assert not u.call(0x49B80)
        u.fail_write = sector
        u.save_capture(second)
        assert u.fail_write is None
        r = CardBench(image, trial)
        assert not r.call(0x49B80)
        r.call(0x4D164)
        assert r.read_file(INDEX, len(before)) == before
        r.call(0x36EA4, 1)
        assert r.r(LENGTH, "I") == 4 and r.m.mem_read(LENGTH + 12, 8) == first
    print("ARM FatFs: CAP data errors at three sectors leave the old list and first record intact")


def file_capacity(image):
    """A full screenshot or waveform index must never reuse the previous file ID."""
    for capacity, save, load in ((0x754, 0x3506C, 0x3486C), (0x756, 0x360F0, 0x358B8)):
        blocks = {}
        t = CardBench(image, blocks)
        assert t.call(0x49BB4) == 0 and t.call(0x49B80) == 0
        # Five slots include the reserved ID zero. Bypass the progress
        # dialog and prepare a deterministic serialized waveform payload.
        t.w(SYS + capacity, "H", 5)
        t.w(SYS + 0x774, "I", 8192)
        t.w(SYS + 0xF9A, "H", 15)
        for pc in (0x34134, 0x34284, 0x35EE0, 0x45714, 0x42CF0):
            t.fake(pc, lambda *_: None)
        for n in range(1, 6):
            previous = t.writes
            t.m.mem_write(0x41FB8FE8, bytes([n]) * (1022 * 600 * 2))
            t.m.mem_write(SYS + 0x360404, bytes([n]) * 8192)
            t.call(save)
            assert t.r(SYS + 0xFA0, "H") == min(n, 4)
            assert (t.writes > previous) == (n <= 4)

        u = CardBench(image, blocks)
        assert u.call(0x49B80) == 0
        u.w(SYS + capacity, "H", 5)
        u.w(SYS + 0xF9A, "H", 15)
        u.call(load)
        assert u.r(SYS + 0xFA0, "H") == 4
        assert u.m.mem_read(SYS + 0xFA6, 10) == struct.pack("<5H", 4, 3, 2, 1, 0)
        if capacity == 0x754:
            u.call(0x35578)  # Read the page from the saved BMP files.
            for k in range(4):
                tile = SYS + 0x12ED5C + k * 0x256D8
                assert u.m.mem_read(tile, 4) == struct.pack("<HH", 203, 138)
                assert u.m.mem_read(tile + 4, 203 * 138 * 2) == bytes([4 - k]) * (203 * 138 * 2)
        else:
            for n in range(1, 5):
                assert u.read_file(b"/Waveform/%d.wav" % n, 8192) == bytes([n]) * 8192
    print("ARM FatFs full BMP and WAV indices, remount and preview cache OK")


def main():
    image = OUT.read_bytes()
    blocks = {}
    t = CardBench(image, blocks)
    assert t.call(0x49BB4) == 0 and blocks  # Format the sparse virtual disk.
    assert t.call(0x49B80) == 0
    table_bytes = SLOTS * STRIDE
    index_bytes = 4 + 2 * SLOTS
    t.m.mem_write(TABLE, b"\xaa" * (table_bytes + 4))
    t.call(0x4D164)  # Gen_Init creates the two missing files on first boot.
    assert t.read_file(INDEX, index_bytes) == struct.pack("<HH", 0, 1) + bytes(2 * SLOTS)
    assert t.read_file(DATA, table_bytes) == bytes(table_bytes)
    assert t.r(TABLE + table_bytes, "I") == 0xAAAAAAAA

    short = struct.pack("<4H", 65535, 12, 15, 0)
    full = bytes((17 * i + 9) % 256 for i in range(2 * (STRIDE - 4)))
    t.save_capture(short)
    t.save_capture(full)

    rows = [struct.pack("<H", y * 97) * 1022 for y in range(600)]
    t.m.mem_write(0x41FB8FE8, b"".join(rows))
    t.call(0x34E94)
    t.m.mem_write(PATH, BMP + b"\0")
    assert t.call(0x5C3F0, PATH) == 1

    # Remount with fresh RAM. Only disk sectors survive the restart.
    u = CardBench(image, blocks)
    assert u.call(0x49B80) == 0
    u.call(0x4D164)
    assert u.r(GEN + 0x2EF8, "H") == 4 and u.m.mem_read(GEN + 0x1F56, 8) == short
    u.call(0x36EA4, 2)
    assert u.r(LENGTH, "I") == 946 and u.m.mem_read(LENGTH + 12, len(full)) == full
    assert u.read_file(INDEX, index_bytes) == struct.pack("<4H", 2, 1, 2, 1).ljust(index_bytes, b"\0")
    first = struct.pack("<4H", 0, 1, 0, 4) + short
    second = struct.pack("<4H", 0, 2, 3, 178) + full
    expected = first.ljust(2 * STRIDE, b"\0") + second
    assert u.read_file(DATA, table_bytes) == expected.ljust(table_bytes, b"\0")
    bitmap = u.read_file(BMP, 1_300_000)
    assert bitmap[:2] == b"BM" and struct.unpack_from("<I", bitmap, 2)[0] == len(bitmap)
    assert struct.unpack_from("<I", bitmap, 10)[0] == 57000
    assert struct.unpack_from("<HH", bitmap, 70) == (203, 138)
    assert bitmap[57000:] == b"".join(reversed(rows)).ljust(len(bitmap) - 57000, b"\0")

    # Fail the sector containing record 1. No stale samples or writes are
    # allowed until a successful reload of the same volume.
    u.fail_read = next(k for k, block in blocks.items() if block.startswith(first))
    u.call(0x4D164)
    assert u.fail_read is None and not u.r(LENGTH, "I") and not u.r(GEN + 0x2EF8, "H")
    u.call(0x36C54)
    u.call(0x36D10)
    assert u.writes == 0
    u.call(0x4D164)
    assert u.r(GEN + 0x2EF8, "H") == 4 and u.m.mem_read(GEN + 0x1F56, 8) == short
    print("ARM FatFs: format, mount, 4/946-sample CAP, GEN restore, BMP, failed sector and retry OK")
    file_capacity(image)
    journal(image)
    capture_failure(image)


if __name__ == "__main__":
    main()
