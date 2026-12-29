"""Independent FNIRSI WAV and RGB565 parsers against ARM + real virtual FatFs.

Only --archives reads local user files. --fixture writes a synthetic waveform
record to the build directory for Studio. Never open a physical device.
"""
import argparse
from array import array
import hashlib
from io import BytesIO
from pathlib import Path
import random
import struct
import sys
import zlib

from plus.armtest import DATA, SYS
from plus.events_test import Capture
from plus.paths import OUT, ORIG, ROOT
from plus.sd_test import CardBench
from plus.upstream_test import Bench

SERIAL = SYS + 0x360404
TILE = SYS + 0x109684
WIDTH, HEIGHT = 1022, 600
FRONT, PIXELS = 0x41FB8FE8, 0x42468A58
XY = (203, 138)
SIZE = 4+2*203*138
WAVE = b"/Waveform/"
BMP = b"/Screenshots/"
GUARD = b"GUARD012"
INDEX = b"number_table.sys"
CAPTURED = 0x40076F34
CH = (DATA, DATA + 402000)
DIMS = struct.pack("<HH", *XY)
BLANK = DIMS + bytes(SIZE-4)


def swap(data):
    a = array("H")
    a.frombytes(data)
    a.byteswap()
    return a.tobytes()


def u32(data, offset):
    return int.from_bytes(data[offset:offset+4], "big")


def u16(data, offset):
    return int.from_bytes(data[offset:offset+2], "big")


def reference(data, legacy=False):
    """Fixed offsets measured from the beginning of a file, not ARM symbols."""
    start, size, tile, length, samples, span, end = struct.unpack_from(">7I", data)
    assert end == len(data) == samples+span
    assert start == 50 and tile == size+50 and samples == tile+length
    assert length == SIZE and struct.unpack_from(">HH", data, tile) == XY
    n, k = u32(data, 288), u16(data, 420)
    m, odd = divmod(size-781-12*k, 2)
    assert 0 < k <= 50 and 0 <= m <= 48 and not odd
    assert tuple(struct.unpack_from(">III", data, 618)) == (0, n//2, n)
    if legacy:
        banks = 1
    else:
        assert data[28:32] == b"DSW1" and (u32(data, 28) ^ u32(data, 40)) == 0xFFFFFFFF
        assert data[34] == m and data[45] in (0, 1)
        assert k == u16(data, 417) == u16(data, 472) == 1
        assert u32(data, 304) == n
        assert u32(data, 36) == zlib.crc32(data[samples:])
        assert u32(data, 46) == zlib.crc32(data[:46]+bytes(4)+data[50:samples])
        banks = data[35]
        assert 1 <= banks <= data[44] <= 50
    channels = [ch for ch, i in enumerate((101, 166)) if data[i]]
    assert channels and 2*n*len(channels)*banks == span
    raw = {ch: bytearray() for ch in channels}
    for _ in range(banks):
        for ch in channels:
            raw[ch] += swap(data[samples:samples+2*n])
            samples += 2*n
    assert samples == end
    return n, banks, raw, swap(data[tile:tile+SIZE])


def captured(img, tb, mask, mode=0, stop=False):
    t = Capture(img)
    for off, v in ((0x27A, mode), (0x102, mask >> 1), (0x3E, mask & 1), (0x2A9, 43)):
        t.w(SYS+off, "B", v)
    t.capture(tb)
    t.w(SYS+0x754, "3H", 100, 300, 500)
    t.w(SYS+0x800, "B", 3)
    t.w(SYS+0x880, "3H", 7, 6, 3)
    if stop:  # Change the zoom, pan and scales after recording.
        t.w(SYS+0x3C, "B", 1)
        for off, gain, zero in ((0, 9, 212), (192, 4, 301)):
            t.w(SYS+0x41+(196 if off else 0), "B", gain)
            t.w(SYS+0x60+off, "I", zero)
        t.call(0x4A608)
        t.arm(tb-1)
    t.m.mem_write(TILE, DIMS + random.Random(100+tb).randbytes(SIZE-4))
    t.m.mem_write(SERIAL-8, GUARD)
    t.m.mem_write(SERIAL+500000, GUARD)
    size = t.call(0x45714)
    assert 56000 < size <= 500000 and size == t.r(SYS+0x774, "I"), (tb, mask, size)
    assert t.m.mem_read(SERIAL-8, 8) == t.m.mem_read(SERIAL+500000, 8) == GUARD
    return t, bytes(t.m.mem_read(SERIAL, size))


def playback(t, data, legacy=False):
    n, banks, raw, tile = reference(data, legacy)
    t.w(SYS+0x754, "3H", 22, 23, 24)
    t.w(SYS+0x8E4, "B", 0)
    t.m.mem_write(SERIAL, data)
    t.m.mem_write(TILE, b"\xff"*SIZE + GUARD)
    for ptr in CH:
        t.m.mem_write(ptr, b"\xA7"*(n*banks*2) + GUARD)
    assert t.call(0x456F4) == banks
    assert t.r(SYS+0x550, "H") == t.r(SYS+0x5D0, "H") == banks
    assert t.r(SYS+0x2C0, "I") == n*banks
    assert t.m.mem_read(SYS+0x754, 6) == struct.pack("<3H", 22, 23, 24)
    assert t.m.mem_read(TILE, SIZE+8) == tile+GUARD
    for i in range(banks):
        for off, value in ((0x2C4, i*n), (0x38C, i*n+n//2), (0x454, n)):
            assert t.r(SYS+off+i*4, "I") == value
    for ch, ptr in enumerate(CH):
        assert t.m.mem_read(ptr, n*banks*2+8) == raw.get(ch, b"\xA7"*(n*banks*2))+GUARD
    assert t.r(SYS+0x8E4, "B") == 24
    return n*banks*len(raw)


def crosscheck(img, matrix):
    target = Bench(img)
    old = Bench(ORIG.read_bytes())
    original = Bench(ORIG.read_bytes())
    total = frames = bank_count = 0
    cases = range(12, 43) if matrix else (13, 19, 21, 28, 42)
    for mask in (1, 2, 3):
        for tb in cases:
            t, data = captured(img, tb, mask, stop=tb==19)
            n, banks, raw, tile = reference(data)
            assert t.r(SYS+0x550, "H") == banks
            assert t.m.mem_read(TILE, SIZE) == tile
            assert set(raw) == {ch for ch in (0, 1) if mask & 1 << ch}
            for ch in raw:
                assert t.m.mem_read(CH[ch], 2*n*banks) == raw[ch]
                for off, p in ((0x50, 109), (0x58, 117), (0x60, 125), (0x64, 129)):
                    index = p+ch*65
                    size = 8 if p<125 else 4
                    assert data[index:index+size] == t.m.mem_read(SYS+off+192*ch, size)[::-1]
            total += playback(target, data)
            bank_count += banks
            frames += 1
            if tb not in (13, 19, 21, 28, 42):
                continue
            # Repack the same live image with the actual base encoder.
            # Apart from the explicit bank count and descriptor changes,
            # all 781 fixed bytes, IDs, pixels and bank zero must agree.
            for addr, length in ((SYS, 0xB00), (TILE, SIZE), *((CH[c], 2*n) for c in raw)):
                original.m.mem_write(addr, bytes(t.m.mem_read(addr, length)))
            original.call(0x45714)
            legacy = bytes(original.m.mem_read(SERIAL, original.r(SYS+0x774, "I")))
            old_tile, new_tile = u32(legacy, 8), u32(data, 8)
            offset = old_tile-new_tile
            assert legacy[50:304] == data[50:304] and legacy[308:417] == data[308:417]
            assert legacy[419] == data[419] and legacy[422:472] == data[422:472]
            assert legacy[474:630] == data[474:630]
            assert legacy[630+offset:] == data[630:len(legacy)-offset]
            playback(target, legacy, True)
            old.w(SYS+0x8E4, "B", 24)
            old.m.mem_write(SERIAL, data)
            old.call(0x456F4)
            assert old.r(SYS+0x550, "H") == old.r(SYS+0x5D0, "H") == 1
            assert old.m.mem_read(TILE, SIZE) == tile
            for ch in raw:
                assert old.m.mem_read(CH[ch], 2*n) == raw[ch][:2*n]
    print(f"WAV {frames} ARM frames, {bank_count} banks, {total} words, "
          "native v0.2.7 reader and writer, single, paired and STOP scales OK")


def card(img, blocks=None, cap=5):
    t = CardBench(img, {} if blocks is None else blocks)
    t.w(SYS+0x754, "HHH", cap, cap, 500)
    t.w(SYS+0xF9A, "H", 15)
    for pc in (0x34134, 0x34284, 0x3EF1C, 0x42CF0):
        t.fake(pc, lambda *_: 0)
    if blocks is None:
        assert not t.call(0x49BB4)
    assert not t.call(0x49B80)
    return t


def index(t, ids, wave=True):
    path = (WAVE if wave else BMP) + INDEX
    cap = t.r(SYS+0x754+2*wave, "H")
    t.write_file(path, struct.pack(f"<{1+len(ids)}H", len(ids), *ids).ljust(2+cap*2, b"\0"))
    assert t.call(0x358B8 if wave else 0x3486C)
    assert t.r(SYS+0xFA0, "H") == len(ids)
    t.w(SYS+0xFA4, "H", 0)


def fault_data(data):
    yield b""
    for end in (1, 27, 49, 903, 56922, len(data)-1):
        yield data[:end]
    yield data+b"x"
    for i in (0, 4, 8, 12, 16, 20, 24, 28, 32, 34, 35, 36, 40, 44, 49, 166,
              320, 420, 618, 820, 1024, 10493, 56922):
        bad = bytearray(data)
        bad[i] ^= 1
        yield bytes(bad)
    # Legacy has no checksum. Reject structural faults without a CRC oracle.
    legacy = bytearray(data)
    legacy[28:50] = bytes(22)
    for i in (0, 4, 8, 12, 16, 20, 24, 50, 54, 101, 104, 166, 169, 288, 292, 399, 420,
              u32(data, 8), u32(data, 8)+2):
        bad = legacy.copy()
        bad[i:i+4] = b"\xff"*4
        yield bytes(bad)

def fault_paths(img):
    _, data = captured(img, 17, 3)
    _, other = captured(img, 21, 2)
    t = card(img)
    assert t.call(0x358B8)
    index(t, [1, 2])
    t.write_file(WAVE+b"2.wav", other)
    t.w(SYS+0x3C, "B", 1)
    t.w(SYS+0x550, "H", 14)
    t.w(CAPTURED, "4I", 200000, 171, 10000000, 221)
    t.m.mem_write(DATA, random.Random(333).randbytes(804000))
    t.m.mem_write(0x43F01000-8, GUARD)
    t.m.mem_write(0x43FC5DE4, GUARD)

    def state():
        return tuple(bytes(t.m.mem_read(*span)) for span in (
            (SYS, 0xBB0), (CAPTURED, 16), (DATA, 804000),
        ))

    def reject():
        old = state()
        t.m.mem_write(TILE, b"\xff"*SIZE+GUARD)
        assert not t.call(0x366A0) and state() == old
        assert t.m.mem_read(TILE, SIZE+8) == b"\xff"*SIZE+GUARD
        t.call(0x35BC4, 1)
        assert not t.call(0x36260)
        assert t.m.mem_read(TILE, SIZE+8) == BLANK+GUARD

    original = state()
    reject()  # stale index, no file
    invalid = 1
    for bad in fault_data(data):
        t.write_file(WAVE+b"1.wav", bad)
        reject()
        invalid += 1
    # Payload-only corruption leaves a verified thumbnail. The waveform
    # itself must be rejected, with no change to the live capture.
    for i in (56923, len(data)-1):
        damaged = bytearray(data)
        damaged[i] ^= 0x40
        t.write_file(WAVE+b"1.wav", bytes(damaged))
        t.call(0x35BC4, 1)
        assert t.call(0x36260) and t.m.mem_read(TILE, SIZE) == reference(data)[3]
        assert not t.call(0x366A0) and state() == original
        invalid += 1
    t.write_file(WAVE+b"1.wav", data)
    sector = next(s for s, d in t.blocks.items() if d == data[1024:1536])
    t.fail_read = sector
    assert not t.call(0x366A0) and t.fail_read is None and state() == original
    t.fail_read = sector
    t.call(0x35BC4, 1)
    assert not t.call(0x36260) and t.fail_read is None
    t.call(0x365F4)
    for i, d in enumerate((data, other)):
        assert t.m.mem_read(SYS+0x12ED5C+0x256D8*i, SIZE) == reference(d)[3]

    for i, d in enumerate((data, other, data)):
        n, banks, raw, _ = reference(d)
        t.w(SYS+0xFA4, "H", i%2)
        assert t.call(0x366A0) == banks
        assert t.r(SYS+0x665, "B") == t.r(SYS+0x3C, "B") == 1
        for ch, row in raw.items():
            assert t.m.mem_read(CH[ch], 2*n*banks) == row
            assert t.r(CAPTURED+8*ch, "I") == u32(d, 121+65*ch)
            assert t.r(CAPTURED+8*ch+4, "I") == u32(d, 129+65*ch)
        # A failed open during viewing may not replace the first backup.
        t.w(SYS+0xFA4, "H", 65535)
        old = state()
        assert not t.call(0x366A0) and state() == old
    t.w(SYS+0x665, "B", 0)
    t.call(0x522DC)  # Actual RUN/STOP exit branch after flag clear.
    assert state() == original
    assert t.m.mem_read(0x43F01000-8, 8) == t.m.mem_read(0x43FC5DE4, 8) == GUARD
    print(f"ARM FatFs WAV {invalid} malformed/missing, data-sector fault, page, "
          "three successive opens and exact 804000-byte STOP restore OK")


def gallery_indices(img):
    for wave in (False, True):
        base, ext = (WAVE, b".wav") if wave else (BMP, b".bmp")
        load, save, delete, prune = ((0x358B8, 0x360F0, 0x361CC, 0x364E0) if wave
                                     else (0x3486C, 0x3506C, 0x350F4, 0x35434))
        t = card(img)
        assert t.call(load)
        # The file exists before its directory entry is present in RAM.
        name = base+b"1"+ext
        t.write_file(name, b"old-file")
        if wave:
            sample, data = captured(img, 19, 3, stop=True)
            for address, length in ((SYS+4, 0x750), (SYS+0x800, 0x2A0), (DATA, 804000)):
                t.m.mem_write(address, bytes(sample.m.mem_read(address, length)))
        t.call(save)
        assert t.read_file(name, 8) == b"old-file"
        assert t.r(SYS+0xFA0, "H") == 1 and t.r(SYS+0xFA6, "H") == 2
        path = base+b"2"+ext
        if wave:
            written = t.read_file(path, len(data))
            assert reference(written)[:3] == reference(data)[:3]
        else:
            assert t.read_file(path, 1300000)[:2] == b"BM"
        # Bypass the allocator to check FA_CREATE_NEW against races.
        t.call(0x35BC4 if wave else 0x34B78, 1)
        assert not t.call(0x35780 if wave else 0x5C3F0, SYS+0x88C0)
        assert t.read_file(name, 8) == b"old-file"

        index(t, [3, 2, 1], wave)
        t.call(prune)
        assert t.r(SYS+0xFA0, "H") == 2
        valid = struct.pack("<6H", 2, 2, 1, 0, 0, 0)
        assert t.read_file(base+INDEX, 12) == valid
        # I/O fault during prune, then locked/unavailable file on delete.
        broken = card(img, t.blocks.copy())
        assert broken.call(load)
        broken.fake(0x59B8C, lambda *_: 1)
        broken.fake(0x5AD8C, lambda *_: 7)
        broken.m.ctl_flush_tb()
        count = broken.writes
        broken.call(prune)
        broken.w(SYS+0x5DC6, "BB", 1, 1)
        broken.call(delete)
        assert broken.writes == count and broken.r(SYS+0xFA0, "H") == 2
        assert broken.m.mem_read(SYS+0xFA6, 6) == valid[2:8]
        # Real unlink must remove exactly the marked ID.
        t.w(SYS+0x5DC6, "BB", 1, 0)
        t.call(delete)
        assert t.read_file(base+INDEX, 12) == struct.pack("<6H", 1, 1, 0, 0, 0, 0)
        assert t.read_file(name, 8) == b"old-file"
        index(t, [1, 2], wave)
        t.call(prune)
        assert t.r(SYS+0xFA0, "H") == 1
        # Invalid or duplicate entries are never used as candidates, even
        # if a header contains a plausible number and an old stale tail.
        for bad in (b"", valid[:-1], valid+b"\0", struct.pack("<6H", 2, 2, 2, 0, 0, 0),
                    struct.pack("<6H", 1, 0, 0, 0, 0, 0), struct.pack("<6H", 1, 5, 0, 0, 0, 0)):
            t.write_file(base+INDEX, bad)
            prev = t.writes
            t.call(save)
            assert not t.r(SYS+0xFA0, "H") and prev == t.writes
            assert t.read_file(base+INDEX, len(bad)) == bad
        assert t.read_file(name, 8) == b"old-file"
    print("Both on-card indices: orphan, create race, prune, transient errors, "
          "marked delete, duplicate, reserved ID, oversized and truncated table OK")

def preview_reference(pixels, box):
    """Mean of each RGB component, with integer ties rounded up."""
    left, top, w, h = box
    words = array("H")
    words.frombytes(pixels)
    if sys.byteorder == "big":
        words.byteswap()
    result = bytearray(DIMS)
    for j in range(138):
        rows = range(top+j*h//138, top+(j+1)*h//138)
        for i in range(203):
            cols = range(left+i*w//203, left+(i+1)*w//203)
            colors = [words[y*WIDTH+x] for y in rows for x in cols]
            n = len(colors)
            color = 0
            for shift, maximum in ((11, 31), (5, 63), (0, 31)):
                total = sum((v >> shift) & maximum for v in colors)
                color |= ((2*total+n)//(2*n)) << shift
            result += struct.pack("<H", color)
    return bytes(result)


def bmp_reference(data, pillow):
    assert len(data)==1300000 and data[:2]==b"BM"
    assert struct.unpack_from("<6IHHI", data, 2) == (1300000, 0, 57000, 40, WIDTH, HEIGHT, 1, 16, 3)
    assert struct.unpack_from("<3I", data, 54) == (0xF800, 0x7E0, 31)
    row = WIDTH*2
    top_first = b"".join(data[57000+row*y:57000+row*(y+1)] for y in reversed(range(HEIGHT)))
    if pillow:
        from PIL import Image
        with Image.open(BytesIO(data)) as decoded:
            assert decoded.mode=="RGB" and decoded.size==(WIDTH, HEIGHT)
            rgb = decoded.tobytes()
            for i, (q,) in enumerate(struct.iter_unpack("<H", top_first)):
                assert rgb[i*3:i*3+3] == bytes(((q >> 11)*255//31, ((q>>5)&63)*255//63, (q&31)*255//31))
    return top_first


def bitmap(img, archives):
    t = card(img)
    assert t.call(0x3486C)
    pixels = random.Random(7).randbytes(2*WIDTH*HEIGHT)
    t.m.mem_write(FRONT, pixels)
    t.call(0x3506C)
    data = t.read_file(BMP+b"1.bmp", 1300000)
    assert bmp_reference(data, archives) == pixels
    assert data[70:70+SIZE] == preview_reference(pixels, (0, 0, WIDTH, HEIGHT))
    index(t, [1], False)
    first = data[57000:57000+len(pixels)]
    t.m.mem_write(PIXELS-8, GUARD)
    t.m.mem_write(PIXELS+len(pixels), GUARD)
    assert t.call(0x35624) == 1 and t.m.mem_read(PIXELS, len(pixels)) == first
    t.fail_read = next(s for s, d in t.blocks.items() if d == data[65536:66048])
    assert not t.call(0x35624) and t.fail_read is None and not any(t.m.mem_read(PIXELS, len(pixels)))
    for i in (0, 2, 10, 14, 18, 22, 26, 28, 30, 54, 58, 62, -1):
        bad = bytearray(data)
        if i >= 0:
            bad[i] ^= 0x80
        else:
            del bad[i:]
        t.write_file(BMP+b"1.bmp", bytes(bad))
        t.w(PIXELS, "I", 0xFFFFFFFF)
        t.w(PIXELS+len(pixels)-4, "I", 0xFFFFFFFF)
        assert not t.call(0x35624) and not any(t.m.mem_read(PIXELS, len(pixels)))
        t.call(0x35578)
        assert t.m.mem_read(SYS+0x12ED5C, SIZE) == BLANK
    assert t.m.mem_read(PIXELS-8, 8) == t.m.mem_read(PIXELS+len(pixels), 8) == GUARD
    t.m.mem_write(TILE-8, GUARD)
    t.m.mem_write(TILE+SIZE, GUARD)
    for box in ((0, 48, 950, 503), (0, 0, WIDTH, HEIGHT), (819, 462, 203, 138)):
        t.w(SYS+4, "4H", *box)
        t.call(0x35EE0)
        assert t.m.mem_read(TILE, SIZE) == preview_reference(pixels, box)
    for box in ((0, 0, 0, 0), (0, 48, 950, 553), (820, 462, 203, 138), (65535, 0, 204, 139)):
        t.w(SYS+4, "4H", *box)
        t.call(0x35EE0)
        assert t.m.mem_read(TILE, SIZE) == BLANK
    t.m.mem_write(FRONT, b"\x11\x77"*(WIDTH*HEIGHT))
    t.w(SYS+4, "4H", 0, 48, 950, 503)
    t.call(0x35EE0)
    assert t.m.mem_read(TILE, SIZE) == DIMS + b"\x11\x77"*(203*138)
    assert t.m.mem_read(TILE-8, 8)==t.m.mem_read(TILE+SIZE, 8)==GUARD
    print("RGB565: BMP header, full pixel matrix, four exact area previews, "
          "13 damaged images, data-sector fault, guards and blank tiles OK")

def partial(img):
    for mask, step in ((1, 50), (2, 50), (3, 25)):
        t, d = captured(img, 36, mask)
        n = u32(d, 288)
        t.w(SYS+0x28, "B", 1)
        for length in (0, step, step*2, n-1, n, n+step):
            t.w(SYS+0x6FC, "I", length)
            size = t.call(0x45714)
            if not length:
                assert not size and not t.r(SYS+0x774, "I")
                continue
            data = bytes(t.m.mem_read(SERIAL, size))
            count, banks, raw, _ = reference(data)
            assert banks==1 and count == min(n, length)
            for k, row in raw.items():
                assert row == t.m.mem_read(CH[k], 2*count)
            assert data[45] == (length<n)
            if length<n:
                assert not any(data[651:843]) and not data[630]
                u = Bench(img)
                playback(u, data)
                assert u.r(SYS+0x6FC, "I")==length
                u.w(SYS+0x665, "B", 1)
                assert u.call(0x45714)==size and u.r(SERIAL+45, "B")==1
    print("Roll: 18 prefix limits, single/dual inputs, no stale tail or completed stats, resave OK")


def page(img):
    t = card(img, cap=300)
    _, data = captured(img, 21, 3)
    assert t.call(0x358B8)
    index(t, list(range(1, 16)))
    for i in range(1, 16):
        t.write_file(WAVE+b"%d.wav"%i, data)
    reads = []
    # The SD hook was installed in __init__. Count the real FatFs requests
    # using the read entry, including boundary checks against full length.
    from unicorn import UC_HOOK_CODE
    from unicorn.arm_const import UC_ARM_REG_R2
    from plus.armtest import BASE

    def before_read(cpu, address, length, user):
        reads.append(cpu.reg_read(UC_ARM_REG_R2))

    t.m.hook_add(UC_HOOK_CODE, before_read, begin=BASE+0x59F7C, end=BASE+0x59F7C)
    t.m.ctl_flush_tb()
    t.call(0x365F4)
    tile = reference(data)[3]
    assert len(reads) == 15 and sum(reads) <= 15*58000
    for i in range(15):
        assert t.m.mem_read(SYS+0x12ED5C+0x256D8*i, SIZE) == tile
    print(f"ARM FatFs WAV 15/15 page thumbnails, {sum(reads)} vs {15*len(data)} bytes for full records")


def archives(img):
    t = card(img)
    assert t.call(0x3486C)
    index(t, [1], False)
    paths = ROOT/"local"/"dpos350p"
    total = 0
    for directory, pattern in (("Waveform", "*.wav"), ("Screenshots", "*.bmp")):
        files = sorted(paths.glob(f"*/files/{directory}/{pattern}"))
        unique = {hashlib.sha256(p.read_bytes()).digest(): p for p in files}
        assert unique, f"No local {directory} archives."
        for path in unique.values():
            data = path.read_bytes()
            if directory == "Waveform":
                total += playback(t, data, True)
                encoded = t.call(0x45714)
                d = bytes(t.m.mem_read(SERIAL, encoded))
                assert reference(d) == reference(data, True)
            else:
                bmp_reference(data, True)
                t.write_file(BMP+b"1.bmp", data)
                assert t.call(0x35624) == 1
                assert t.m.mem_read(PIXELS, 2*WIDTH*HEIGHT) == data[57000:57000+2*WIDTH*HEIGHT]
        print(f"Local {directory}: {len(unique)} unique of {len(files)} checksums verified")
    print(f"Legacy playback of {total} words, thumbnail, re-encode, Pillow RGB, real ARM viewer OK")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archives", action="store_true")
    parser.add_argument("--matrix", action="store_true")
    parser.add_argument("--fixture", type=Path, help="write only a synthetic DSW1 + legacy pair")
    args = parser.parse_args()
    img = OUT.read_bytes()
    if args.fixture:
        t, d = captured(img, 19, 3, stop=True)
        args.fixture.mkdir(exist_ok=True, parents=True)
        (args.fixture/"stop.wav").write_bytes(d)
        old = Bench(ORIG.read_bytes())
        for address, length in ((SYS, 0xB00), (TILE, SIZE), (DATA, 804000)):
            old.m.mem_write(address, bytes(t.m.mem_read(address, length)))
        old.call(0x45714)
        old_data = bytes(old.m.mem_read(SERIAL, old.r(SYS+0x774, "I")))
        assert reference(d)[3] == reference(old_data, True)[3]
        (args.fixture/"legacy.wav").write_bytes(old_data)
        return
    crosscheck(img, args.matrix)
    fault_paths(img)
    gallery_indices(img)
    bitmap(img, args.archives)
    page(img)
    partial(img)
    if args.archives:
        archives(img)


if __name__ == "__main__":
    main()
