"""Exercise the base firmware fixes as installed, using ARM and synthetic FAT I/O."""

import struct

from unicorn import UC_HOOK_BLOCK, UC_HOOK_CODE, UC_HOOK_MEM_READ
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0

from plus.armtest import BASE, GEN, SP, SYS, Machine
from plus.paths import ORIG, OUT

if not __debug__:
    raise SystemExit("Tests require assertions")


class Bench(Machine):
    def call(self, pc, *args):
        for i, value in enumerate(args[1:], 1):
            self.m.reg_write(UC_ARM_REG_R0 + i, value & 0xFFFFFFFF)
        self.run(pc, args[0] if args else 0)
        return self.m.reg_read(UC_ARM_REG_R0)

    def count(self, pc):
        instructions = 0

        def block(cpu, addr, length, data):
            nonlocal instructions
            instructions += length // 4

        hook = self.m.hook_add(UC_HOOK_BLOCK, block)
        try:
            self.call(pc)
        finally:
            self.m.hook_del(hook)
        return instructions

    def fake(self, pc, fn):
        def hook(cpu, addr, size, data):
            result = fn(*(cpu.reg_read(UC_ARM_REG_R0 + i) for i in range(4)))
            cpu.reg_write(UC_ARM_REG_R0, result or 0)
            cpu.reg_write(UC_ARM_REG_PC, cpu.reg_read(UC_ARM_REG_LR))

        self.m.hook_add(UC_HOOK_CODE, hook, begin=BASE + pc, end=BASE + pc)


def display(image):
    t = Bench(image)
    front, scene = 0x41FB8FE8, 0x41BFBF68
    size = 1022 * 600 * 2
    pattern = (bytes(range(256)) * (size // 256 + 1))[:size]
    guard = b"-guard-!"
    t.m.mem_write(front - 8, guard + bytes(size) + guard)
    t.m.mem_write(scene - 8, guard + pattern + guard)
    t.w(0x40095498, "I", scene)
    cache = []
    t.fake(0x3E6F4, lambda *_: cache.append(True))
    copied = t.count(0x3442C)
    assert cache == [True]
    assert t.m.mem_read(front - 8, size + 16) == guard + pattern + guard
    assert t.m.mem_read(scene - 8, size + 16) == guard + pattern + guard
    cleared = t.count(0x34454)
    assert t.m.mem_read(scene - 8, size + 16) == guard + bytes(size) + guard
    assert t.m.mem_read(front - 8, size + 16) == guard + pattern + guard
    return copied, cleared, t.count(0x34E94)


def readings(image):
    t = Bench(image)
    out = 0x43100000
    t.w(SP, "III", out, out + 8, out + 12)
    for kind in (8, 9, 10):
        for ps, digits, decimals, prefix in (
            (25_000_000, 25, 0, 2),
            (99_500_000_000_000, 995, 1, 4),
            (100_000_000_000_000, 100, 0, 4),
            (123_450_000_000_000, 12345, 2, 4),
            (500_000_000_000_000, 500, 0, 4),
        ):
            for sign in (-1, 1):
                t.w(out, "qii", -777, -777, -777)
                t.call(0x301E0, kind, 0, sign * ps, (sign * ps) >> 32)
                assert struct.unpack("<qii", t.m.mem_read(out, 16)) == (
                    sign * digits, decimals, prefix
                )
    labels = []

    def text(x, y, ptr, unused):
        labels.append(bytes(t.m.mem_read(ptr, 8)).split(b"\0")[0])

    for pc in (0x2DC40, 0x2EA38, 0x2CCCC, 0x2D6D4, 0x2D6F8):
        t.fake(pc, lambda *_: None)
    t.fake(0x2CE7C, text)
    for ch in (0, 1):
        for value, unit in ((1_000, b"mV"), (1_000_000, b"V"), (2_000_000_000, b"kV")):
            t.w(SYS + 0x9A8 + 96 * ch, "q", value)
            labels.clear()
            t.call(0x30AF8, 0, 0, ch, 1)
            assert labels[-1] == unit, labels
            labels.clear()
            t.w(SP, "qI", value, 0)
            t.call(0x3270C, 0, 0, 25, ch)
            assert labels[-1] == unit, labels


def power(image):
    t = Bench(image)
    expired = []

    def before_shutdown(cpu, addr, size, data):
        expired.append(True)
        cpu.reg_write(UC_ARM_REG_PC, 0x4004A274)

    t.m.hook_add(UC_HOOK_CODE, before_shutdown, begin=0x4004A234, end=0x4004A234)
    t.w(SYS + 0x658, "I", 1)
    for start in (1, 0x7FFFF000, 0xFFFFF000):
        t.w(0x42E68CD8, "I", start)
        t.call(0x4A1D0)
        for delta in (0, 59999, 60000, 60001):
            t.w(0x42E68CD8, "I", (start + delta) & 0xFFFFFFFF)
            expired.clear()
            t.call(0x4A1F4)
            assert bool(expired) == (delta > 60000)


def generator(image):
    t = Bench(image)
    t.w(GEN + 0x2EFC, "I", 1_000)
    t.w(GEN + 0x2F30, "I", 1_000)
    t.w(GEN + 0x2F48, "I", 8_191)
    t.w(GEN + 0xFB0, "H", 240)
    t.w(GEN + 0xFB4, "H", 1)

    def build(kind):
        t.w(GEN + 0x2EFA, "B", kind)
        for addr, length in buffers:
            t.m.mem_write(addr, b"\xff" * (2 * length + 2))
        t.call(0x4D880)
        arrays = []
        for addr, length in buffers:
            assert t.r(addr + 2 * length, "H") == 0xFFFF
            arrays.append(struct.unpack(f"<{length}H", t.m.mem_read(addr, 2 * length)))
        return arrays

    for n, preview in ((1, 200), (25, 193), (34, 196), (49, 201), (61, 246), (101, 173), (2000, 300)):
        t.w(GEN + 0x2EF6, "H", n)
        t.w(GEN + 0xFAE, "H", preview)
        buffers = ((GEN + 0xFB6, n), (GEN + 14, preview))
        rising = build(3)
        assert build(4) == [samples[::-1] for samples in rising]
        steps = n // 5 if 25 <= n < 50 else 10
        if n < 200 and n % steps > 5:
            steps += 1
        for samples, base, span in zip(build(5), (7191, 0), (2000, 240)):
            height = span // (steps - 1)
            for i, sample in enumerate(samples):
                assert sample == base + (i * steps // len(samples)) * height
                assert base <= sample <= base + span


def screenshot(image):
    t = Bench(image)
    bmp, length, offset = 0x41D3E3A8, 1_300_000, 57_000
    screen, line = 0x42210D20, 2 * 1022
    pixels = (bytes(range(253)) * (line * 600 // 253 + 1))[:line * 600]
    source = memoryview(pixels).cast("H")
    preview = bytearray(struct.pack("<HH", 203, 138))
    for y in range(138):
        y0, y1 = y * 600 // 138, (y + 1) * 600 // 138
        for x in range(203):
            x0, x1 = x * 1022 // 203, (x + 1) * 1022 // 203
            n = (y1 - y0) * (x1 - x0)
            r = g = b = n // 2
            for row in range(y0, y1):
                for p in source[row * 1022 + x0:row * 1022 + x1]:
                    r += p >> 11
                    g += (p >> 5) & 63
                    b += p & 31
            preview.extend(struct.pack("<H", (r // n << 11) | (g // n << 5) | b // n))
    t.m.mem_write(0x41FB8FE8, pixels)
    t.m.mem_write(SYS + 0x109684 + len(preview), b"\xff" * 10)
    overread = []
    end = screen + len(pixels)
    t.m.hook_add(UC_HOOK_MEM_READ, lambda *_: overread.append(1), begin=end, end=end + 3)
    t.call(0x34E94)
    assert not overread and t.m.mem_read(screen, len(pixels)) == pixels
    assert t.m.mem_read(SYS + 0x109684, len(preview) + 10) == preview + b"\xff" * 10
    guard = b"-guard-!"
    t.m.mem_write(bmp - 8, guard + b"\xaa" * length + guard)
    saved = []

    def write(fp, src, count, written):
        assert src == bmp and count == length and written
        saved.append(count)
        t.w(written, "I", count - short)
        return error

    t.fake(0x59B8C, lambda *_: 0)
    t.fake(0x5A1D4, write)
    t.fake(0x5A694, lambda *_: close_error)
    for error, short, close_error in ((0, 0, 0), (0, 1, 0), (1, 0, 0), (0, 0, 1)):
        saved.clear()
        assert t.call(0x5C3F0) == (not error and not short and not close_error)
        assert saved == [length]
    data = bytes(t.m.mem_read(bmp, length))
    assert data[:2] == b"BM" and t.r(bmp + 2, "I") == length
    assert struct.unpack_from("<IIIIHHII", data, 10) == (offset, 40, 1022, 600, 1, 16, 3, len(pixels))
    assert struct.unpack_from("<III", data, 54) == (0xF800, 0x07E0, 0x001F)
    assert data[70:offset] == preview.ljust(offset - 70, b"\0")
    for y in range(600):
        start = offset + line * (599 - y)
        assert data[start:start + line] == pixels[line * y:line * (y + 1)]
    assert not any(data[offset + len(pixels):])
    assert t.m.mem_read(bmp - 8, 8) == t.m.mem_read(bmp + length, 8) == guard
    t.w(SYS + 0x109684, "HH", 65535, 65535)
    saved.clear()
    assert not t.call(0x5C3F0) and not saved

    # Read the saved file back through the 5x3 browser, including its
    # cached tile header and the last two RGB565 pixels.
    t = Bench(image)
    tile = SYS + 0x12ED5C
    t.w(SYS + 0xF9A, "H", 15)
    t.w(SYS + 0xFA6, "HH", 1, 0)
    closed = []

    def open_bmp(fp, path, mode, unused):
        assert mode == 1
        t.w(fp+16, "Q", length)
        return open_error

    def read(fp, dest, size, received):
        nonlocal cursor
        assert size in (70, len(preview))
        if read_error and cursor:
            return read_error
        piece = file[cursor:cursor + size]
        t.m.mem_write(dest, piece)
        t.w(received, "I", len(piece))
        cursor += len(piece)

    t.fake(0x59B8C, open_bmp)
    t.fake(0x59F7C, read)
    t.fake(0x5A694, lambda *_: closed.append(1))
    for file, open_error, read_error in (
        (data, 0, 0), (data[:71], 0, 0), (data[:130], 0, 0),
        (data[:70] + b"\xff" * 4, 0, 0), (data, 1, 0), (data, 0, 1),
    ):
        cursor = 0
        closed.clear()
        t.m.mem_write(tile, b"\xff" * len(preview) + guard)
        t.call(0x35578)
        valid = file == data and not open_error and not read_error
        expected = preview if valid else preview[:4] + bytes(len(preview) - 4)
        assert t.m.mem_read(tile, len(preview) + 8) == expected + guard
        assert len(closed) == (not open_error)


def file_indices(image):
    """Run the screenshot and waveform Save handlers, including their slot lookup."""
    for save, remove, write, capacity in (
        (0x3506C, 0x34A0C, 0x5C3F0, 0x754),
        (0x360F0, 0x35A58, 0x35780, 0x756),
    ):
        t = Bench(image)
        t.w(SYS + capacity, "H", 5)
        t.w(SYS + 0xF9A, "H", 15)
        t.w(SYS + 0x774, "I", 8192)
        selected = []

        def read(fp, dest, size, received):
            assert received
            assert size == 12
            payload = struct.pack("<6H", count, *ids)
            t.m.mem_write(dest, payload)
            t.w(received, "I", len(payload) - short)

        def save_file(path, *_):
            selected.append(t.r(SYS + 0xF9C, "H"))
            return 0  # stop before committing a new index

        def open_entry(fp, path, mode, unused):
            assert mode == 1
            if path == SYS+0x88C0:
                return 4  # FR_NO_FILE, independent of the index
            t.w(fp+16, "Q", 12)
            return error

        t.fake(0x59B8C, open_entry)
        t.fake(0x59F7C, read)
        t.fake(0x49BE4, lambda *_: 1 << 20)
        t.fake(write, save_file)
        for pc in (0x34E94, 0x34134, 0x34284, 0x35EE0, 0x45714, 0x5A694, 0x42CF0):
            t.fake(pc, lambda *_: None)
        sentinel = SYS + 0x8924 + 0xFFFF * 2
        t.w(sentinel, "H", 0xCAFE)
        for count, ids, error, short, expect in (
            (4, (4, 3, 2, 1, 0), 0, 0, []),
            (5, (4, 3, 2, 1, 3), 0, 0, []),
            (3, (4, 0xFFFF, 1, 0, 0), 0, 0, []),
            (3, (4, 2, 2, 0, 0), 0, 0, []),
            (3, (4, 0, 2, 0, 0), 0, 0, []),
            (65535, (0,) * 5, 0, 0, []),
            (0, (0,) * 5, 1, 0, []),
            (0, (0,) * 5, 0, 1, []),
            (0, (0,) * 5, 0, 0, [1]),
            (3, (3, 1, 4, 0, 0), 0, 0, [2]),
        ):
            t.w(SYS + 0xF9C, "H", 3)
            selected.clear()
            t.call(save)
            assert selected == expect, (save, count, ids, selected)
            assert t.r(sentinel, "H") == 0xCAFE
        t.call(remove, 5)
        assert t.r(SYS + 0xFA0, "H") == 3
        t.call(remove, 1)
        assert t.r(SYS + 0xFA0, "H") == 2
        assert t.m.mem_read(SYS + 0xFA6, 6) == struct.pack("<3H", 3, 4, 0)

    t = Bench(image)
    t.w(SYS + 0x774, "I", 8192)

    def write_wave(fp, ptr, size, written):
        assert ptr == SYS + 0x360404 and size == 8192
        t.w(written, "I", size - short)
        return error

    t.fake(0x59B8C, lambda *_: 0)
    t.fake(0x5A1D4, write_wave)
    t.fake(0x5A694, lambda *_: close_error)
    for error, short, close_error in ((0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)):
        assert t.call(0x35780) == (not error and not short and not close_error)


def records(image):
    t = Bench(image)
    table, length, index = SYS + 0xD744, SYS + 0x3DA53C, SYS + 0xFA6
    stride = 950
    t.w(SYS + 0x758, "H", 500)
    t.w(length + 8, "I", stride)
    payload = bytes(range(236)) * 8 + b"\xFE\xCA\xEF\xBE"
    assert len(payload) == (stride - 4) * 2
    record = table + 249 * stride * 2
    sentinel = b"\xAA" * 8
    t.m.mem_write(record - 8, sentinel)
    t.w(record, "4H", 1, 2, 3, 178)
    t.m.mem_write(record + 8, payload)
    t.w(record + stride * 2, "4H", 1, 3, 0, 1)  # beyond persisted data
    t.call(0x36EA4, 258)
    assert t.r(length, "I") == 946 and t.r(SYS + 0xF9C, "H") == 258
    assert t.m.mem_read(length + 12, len(payload)) == payload
    t.call(0x3754C, 258)
    assert t.r(SYS + 0x109684, "H") == 193
    t.call(0x3754C, 259)
    assert t.r(SYS + 0x109684, "H") == 0 and t.r(length, "I") == 0
    t.w(record + 6, "H", 179)  # one sample too long
    for malformed in (0, 3, 950, 951):
        t.w(length + 8, "I", malformed)
        t.w(length, "I", 42)
        t.call(0x36EA4, 258)
        assert t.r(length, "I") == 0
    t.w(length + 8, "I", stride)
    t.call(0x37020, 259)
    assert t.m.mem_read(record + 8, len(payload)) == payload
    t.call(0x37020, 258)
    assert t.m.mem_read(record, stride * 2) == bytes(stride * 2)
    assert t.m.mem_read(record - 8, 8) == sentinel
    assert t.r(record + stride * 2, "H") == 1
    t.w(SYS + 0xFA0, "H", 3)
    t.w(index, "4H", 3, 2, 1, 0xCAFE)
    t.call(0x36F74, 9)
    assert t.r(SYS + 0xFA0, "H") == 3
    t.call(0x36F74, 2)
    assert t.r(SYS + 0xFA0, "H") == 2
    assert struct.unpack("<4H", t.m.mem_read(index, 8)) == (3, 1, 0, 0xCAFE)


def filesystem(image):
    t = Bench(image)
    out = 0x43100000
    for fn in (0x59F7C, 0x5A1D4):
        for ptr in (0, out):
            t.w(out, "I", 999)
            assert t.call(fn, 0, 0, 2, ptr) == 9  # FR_INVALID_OBJECT
            assert t.r(out, "I") == (0 if ptr else 999)
    # Install the synthetic file calls before the first translation of each block.
    t = Bench(image)
    files = []
    t.w(SYS + 0x758, "H", 500)
    t.w(SYS + 0xF9A, "H", 6)
    t.w(SYS + 0x3DA544, "I", 950)

    def read(fp, dest, length, received):
        assert received
        if dest == SYS + 0xFA0:
            t.w(dest, "H", count)
        t.w(received, "I", length - short)

    def opened(fp, name, mode, unused):
        files.append(mode)
        return error

    def write(fp, src, length, written):
        t.w(written, "I", length - short_write)

    short_write = 0
    t.fake(0x59B8C, opened)
    t.fake(0x59F7C, read)
    t.fake(0x5A1D4, write)
    for fn in (0x5A6CC, 0x5A694):
        t.fake(fn, lambda *_: None)
    for error, short, count in ((1, 0, 5), (0, 1, 5), (0, 0, 501), (0, 0, 251), (0, 0, 250), (0, 0, 5)):
        t.call(0x36B00)
        t.call(0x36BDC)
        valid = not error and not short and count <= 250
        assert t.r(SYS + 0xFA0, "H") == (count if valid else 0)
        files.clear()
        t.call(0x36C54)
        t.call(0x36D10)
        assert files == ([3, 3] if valid else [])
    for error, short_write in ((0, 1), (1, 0), (4, 0)):
        files.clear()
        t.call(0x36C54)
        t.call(0x36D10)
        assert files == [3]
        error = 0
        t.call(0x36B00)
        t.call(0x36BDC)


def capture_pair(image):
    """Run the native CAP create, allocate, save and reload paths on an in-memory file pair."""
    t = Bench(image)
    index, data = 0x4008E2EC, 0x4008E8D4
    table, length = SYS + 0xD744, SYS + 0x3DA53C
    slots, stride = 500, 950
    t.w(SYS + 0x758, "H", slots)
    t.w(SYS + 0xF9A, "H", 6)
    t.w(length + 8, "I", stride)
    t.m.mem_write(table, b"\xaa" * (slots * stride + 4))
    files = {}
    opened = {}

    def open_file(fp, path, mode, unused):
        assert path in (index, data)
        if mode == 11:
            files[path] = bytearray()
        if path not in files:
            return 4
        opened[fp] = [files[path], 0]

    def close_file(fp, *unused):
        del opened[fp]

    def seek(fp, unused, pos, hi):
        assert hi == 0
        opened[fp][1] = pos

    def read(fp, dest, size, received):
        file, pos = opened[fp]
        result = file[pos:pos + size]
        t.m.mem_write(dest, bytes(result))
        opened[fp][1] += len(result)
        t.w(received, "I", len(result))

    def write(fp, src, size, written):
        file, pos = opened[fp]
        file[pos:pos + size] = t.m.mem_read(src, size)
        opened[fp][1] += size
        if written:
            t.w(written, "I", size)

    t.fake(0x5AED4, lambda *_: 0)
    t.fake(0x5B130, lambda *_: 0)
    t.fake(0x59B8C, open_file)
    t.fake(0x5A694, close_file)
    t.fake(0x5A6CC, seek)
    t.fake(0x59F7C, read)
    t.fake(0x5A1D4, write)

    def load():
        t.call(0x36B00)
        t.call(0x36BDC)
        assert not opened

    load()
    assert files[index] == struct.pack("<HH", 0, 1) + bytes(2 * slots)
    assert files[data] == bytes(slots * stride)
    assert t.r(table + slots * stride, "I") == 0xAAAAAAAA
    # The save button has already prepared a Math payload at this point.
    t.w(0x40028308, "B", 1)
    payload = struct.pack("<4H", 0xFFFF, 12, 15, 0)
    t.w(length - 8, "III", 10, 14, 4)
    t.m.mem_write(length + 12, payload)
    t.call(0x373E0)
    assert not opened
    assert files[index][:6] == struct.pack("<3H", 1, 1, 1)
    assert files[data][:16] == struct.pack("<4H", 0, 1, 0, 4) + payload
    t.m.mem_write(table, bytes(slots * stride))
    t.m.mem_write(length + 12, bytes(8))
    load()
    t.call(0x36EA4, 1)
    assert t.m.mem_read(length + 12, 8) == payload
    for missing in (index, data):
        saved = files.pop(missing)
        before = {name: bytes(body) for name, body in files.items()}
        load()
        t.call(0x36C54)
        t.call(0x36D10)
        assert files == before
        files[missing] = saved


def scanner(image):
    """Run only the directory scan. Stop at f_open, before the update handler."""
    t = Bench(image)
    names = iter((b"file.v1.iso", OUT.name.encode("ascii"), b""))
    requests = []

    def next_file(folder, info, *_):
        t.m.mem_write(info + 13, b"ALIAS~1.ISO\0")
        t.m.mem_write(info + 26, next(names) + b"\0")

    def opened(handle, path, *_):
        requests.append(bytes(t.m.mem_read(path, 64)).split(b"\0")[0])
        return 4

    t.fake(0x5AA2C, lambda *_: 0)
    t.fake(0x5AB20, lambda *_: 0)
    t.fake(0x5AB48, next_file)
    t.fake(0x59B8C, opened)
    t.call(0x4F134)
    assert requests == [OUT.name.encode("ascii")], requests


def usb_product(image):
    t = Bench(image)
    transfers = []
    t.fake(0x6711C, lambda *_: 0)
    t.fake(0x6AA28, lambda ep, data, size, *_: transfers.append((ep, data, size)))
    product = b"\x20\x03" + "V3S USB Devices".encode("utf-16le")
    assert len(product) == 32
    for n in (0, 1, 2, 4, 17, 30, 31, 32, 33, 38, 255, 65535):
        t.w(0x42E68C58, "BBHHH", 128, 6, 0x302, 0x409, n)
        t.call(0x6D078, 0x42E68C58)
        ep, addr, length = transfers.pop()
        assert (ep, length) == (0, min(n, 32))
        assert bytes(t.m.mem_read(addr, 32)) == product
    print("USB File Sharing: product length 32, short probes, no adjacent string data OK")


def main():
    image = OUT.read_bytes()
    usb_product(image)
    for reference in (ORIG.read_bytes(), image):
        scanner(reference)
    print("Both ARM update scanners recognized", OUT.name)
    before = display(ORIG.read_bytes())
    after = display(image)
    assert all(2 * new < old for new, old in zip(after, before))
    print("LCD bytes and cache call OK. ARM instructions (copy, clear, preview)", before, "->", after)
    readings(image)
    power(image)
    generator(image)
    screenshot(image)
    file_indices(image)
    records(image)
    filesystem(image)
    capture_pair(image)
    print("SI units, long time, auto-off wrap, ramps, staircase, BMP, WAV, CAP and FAT checks OK.")


if __name__ == "__main__":
    main()
