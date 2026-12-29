"""Exercise complete pre-filter records from guest DPO and EP0, no hardware."""

import argparse
import base64
import gzip
import json
import struct
import zlib

from plus.events_test import (Capture, OUT, ROOT, PLUS_SHA, sha, SYS, TOUCH, FRAME, CLOCK,
                              example, compile_module, source, fixture, archive, verify_page)

BLOCK = struct.Struct("<4sIIHH")
WORDS = (4096-BLOCK.size)//2
STREAM, STICKY = 0x43CD0000, 0x43E00000
GUARD = b"\x97\xad"*32


def protect(b):
    def guards():
        for start, step, used in ((STREAM,0x64000,402000),(STICKY,0x32000,204000)):
            for i in range(3):
                yield start + i*step - len(GUARD)
                yield start + i*step + used
            yield start + 3*step
    for p in guards():
        b.m.mem_write(p, GUARD)

    def verify():
        for p in guards():
            assert b.m.mem_read(p,len(GUARD)) == GUARD, hex(p)
    return verify


def source_bytes(rows, mask):
    return b"".join(struct.pack(f"<{len(row)}H", *row) for pair in rows
                    for k,row in enumerate(pair) if mask & 1<<k)


def stream(b, head, *, saved=False, observe=None):
    assert head[69] and head[66] and (not saved or head[124] != 255)
    seq, frame = struct.unpack_from("<II", head, 112 if saved else 4)
    words = struct.unpack_from("<I",head,40)[0] * head[66].bit_count() * (1 if saved else head[69])
    assert 0 < words <= (102000 if saved else 201000)
    first = 0x300 if saved else 0x200
    output = bytearray()
    for i,offset in enumerate(range(0,words,WORDS)):
        value = first+i
        packet = b.request(0x60,value,4096)
        count = min(WORDS, words-offset)
        assert packet and BLOCK.unpack_from(packet) == (b"DBC1",seq,frame,value,count)
        assert not any(packet[16+2*count:]), "non-zero USB padding"
        output.extend(packet[16:16+2*count])
        if observe:
            observe(i)
    assert b.request(0x60,value+1,4096) is None
    return bytes(output)


def deep_archive(b, earlier=None):
    short = archive(b)
    head = short[160:1056]
    data = stream(b, head)
    assert data == source_bytes(b.source, head[66])
    if head[124] != 255:
        saved = stream(b,head,saved=True)
        if head[4:12] == head[112:120]:
            assert saved == source_bytes([b.source[head[124]]], head[66])
        else:
            assert saved == earlier
            data += saved
    rest = short[12:] + data
    return struct.pack("<4sII",b"FSE2",12+len(rest),zlib.crc32(rest)) + rest


def deep_demo(image):
    b = Capture(image,example("glitch"))
    b.w(FRAME,"I",126)
    b.w(CLOCK,"I",5010)
    dpo = b.capture()
    verify_page(b,b.header(),dpo)
    return deep_archive(b)


def lifecycle(image):
    b = Capture(image, example("glitch"))
    guards = protect(b)
    for value in (0x100,0x117,0x200,0x300,0x400,0xffff):
        assert b.request(0x60,value,4096) is None
    b.capture()
    assert b.request(0x60,0x200,4096) is None  # DSE1 must pin a page first
    h = b.header()
    rows = b.source
    earlier = source_bytes([rows[3]],3)
    for value,size in ((0x200,4095),(0x200,4097),(0x300,1072),(3,4096),(0x400,4096)):
        assert b.request(0x60,value,size) is None
    b.wave = lambda i,k,n: fixture(i,k,n,25)
    b.capture()
    f = deep_archive(b,earlier)
    h = b.header()
    assert h[4:12] != h[112:120]
    pinned = b.source
    first = b.request(0x60,0x200,4096)

    def publish(i):
        if i >= 5:
            return
        b.wave = lambda j,k,n: fixture(j,k,n,10-i)
        b.capture()
        guards()

    # Publish a new record minimum five times while the host is reading
    # a pinned page with both a current and an older complete segment.
    assert stream(b,h,observe=publish) == source_bytes(pinned,3)
    assert stream(b,h,saved=True) == earlier
    assert b.request(0x60,0x200,4096) == first
    head = b.header()
    assert stream(b,head,saved=True) == source_bytes([b.source[3]],3)
    latest = stream(b,head)
    b.capture(cancel=True)
    b.w(TOUCH+21,"B",0)
    assert b.header() == head and stream(b,head) == latest
    b.w(SYS+0x3c,"B",1)
    b.gate("sample_scope")
    stopped = b.header()
    assert stopped[67]&2 and stream(b,stopped) == latest
    b.gate("pc_misc",1)
    for value in (0x200,0x300):
        assert b.request(0x60,value,4096) is None
    b.w(SYS+0x3c,"B",0)
    b.wave = fixture
    b.capture(27)
    h2 = b.header()
    assert h2[124] == 255 and b.request(0x60,0x300,4096) is None
    assert stream(b,h2) == source_bytes(b.source,3)
    guards()
    print("DBC1: 5 intervening minima, frozen old bank + current page, cancel, STOP, reset, no stale bytes")
    return f


def matrix(image, full=False, collect=None):
    cases = banks = words = peak = 0
    for mask, watch in ((3,"ch1"),(1,"ch1"),(2,"ch2"),(3,"trigger")):
        data = compile_module(source("forced","pulses","min_low_ns","min_high_ns") | dict(watch=watch))
        b = Capture(image,data)
        guards = protect(b)
        for k in (0,1):
            b.w(SYS+0x3e+k*196,"B",mask>>k & 1)
        b.w(SYS+0x27c,"B",int(mask==2 or watch=="trigger"))
        for tb in range(12,29) if full else (12,21):
            b.capture(tb)
            h = b.header()
            expected = struct.unpack_from("<I",h,40)[0] * h[69] * mask.bit_count()
            assert h[66] == mask and expected <= 190016
            payload = deep_archive(b)
            if collect:
                collect(payload)
            guards()
            cases += 1
            banks += h[69]
            words += expected
            peak = max(peak,expected)
    assert peak == 190016
    print(f"DBC1: {cases} setups, {banks} complete pre-filter segments, {words} Q6 codes byte-exact, max {peak}")


def archives(image):
    """Replay the raw T9b/T9c pairs. Never resample a USB boxcar result."""
    pairs = pages = 0
    layouts = {475000000:(19,8),237500000:(22,4),23750000:(25,4),2375000:(28,2)}
    for path in sorted((ROOT/"build/t9").glob("t9[bc]-pulse-*/sweep-pairs.gz")):
        with gzip.open(path,"rt",encoding="utf-8") as f:
            rows = [json.loads(line) for line in f]
        rate = rows[0]["rate"]
        assert all(r["boxcar"] == 1 and r["rate"] == rate for r in rows)
        tb, n = layouts[rate]
        for j in range(0,len(rows),n):
            for watch in ("ch1","ch2"):
                b = Capture(image,compile_module(source("forced","pulses") | dict(watch=watch)))
                # Only four old pairs are available for the eight-bank row.
                # Leave the extra banks flat, without crossings or clipping.
                b.wave = lambda i,k,ns: rows[j+i][f"ch{k+1}"] if j+i<len(rows) else [16000]*ns
                d = b.capture(tb)
                h = b.header()
                assert struct.unpack_from("<Q",h,24)[0] == rate*1000
                verify_page(b,h,d)
                deep_archive(b)
                pages += 1
        pairs += len(rows)
    if not pairs:
        raise FileNotFoundError("Expected the optional build/t9/t9[bc]-pulse-*/sweep-pairs.gz archives")
    print(f"DBC1: {pairs} archived pairs at original rate and depth, both channels, {pages} pages OK")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--matrix", action="store_true")
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--archives", action="store_true")
    args = parser.parse_args()
    image = OUT.read_bytes()
    assert sha(image) == PLUS_SHA
    file = deep_demo(image)
    path = ROOT / "web/fpga-deep-demo.mjs"
    if args.demo:
        encoded = base64.b64encode(zlib.compress(file,9)).decode("ascii")
        path.write_text("// Synthetic ARM capture. Rebuild with plus.deep_test --demo.\n"
                        'export const deepExample = "' + encoded + '";\n', encoding="utf-8",newline="\n")
    assert zlib.decompress(base64.b64decode(path.read_text().split('"')[1],validate=True)) == file
    lifecycle(image)
    matrix(image,args.matrix)
    if args.archives:
        archives(image)
