"""Physical-rate, paired FPGA banks via the real register reader and T10 EP0.

Only the GPIO/parallel data pins, register bytes and touch hardware are
synthetic. The trigger pointer, timeout, bank selection, Q6 extrema, edge
logic, resampler, display filter and USB interrupt run on emulated ARM.
"""

import argparse
import base64
import math
import random
import struct
import zlib
from fractions import Fraction

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_PC, UC_ARM_REG_SP

from plus.armtest import BASE, RET, SP, SYS, TOUCH
from plus.dpo_window_test import RegisterBus
from plus.module_arm import STATE, VirtualModule
from plus.module_test import example, source
from plus.pack import PLUS_SHA, sha
from plus.pc_capture_test import FRAME, CLOCK
from plus.paths import OUT, ROOT
from plus.scope_module import compile_module, decode_report

HEAD = struct.Struct("<4s5IQQIIIiiHH8B13IBBH")
INFO = struct.Struct("<8HIIIHH")
PREVIEW = struct.Struct("<4sIIHH")
POINTS = 256
SCALE = 1 << 16
assert (HEAD.size, INFO.size, PREVIEW.size) == (128, 32, 16)


def fixture(i, k, n, narrow=12):
    # The narrow pulse is in a forced bank. One latched bank is flat,
    # one companion is saturated, and one bank is entirely quiet.
    if i == 14 or (i == 9 and not k):
        return [9400 + k*240] * n
    low, high = (9824 + i, 23984+i) if not k else (8000+i, 20600+i)
    delay = 4*k
    offset = n//2 + delay
    samples = [high if (x-offset) % 120 < 32 else low for x in range(n)]
    if not k and i == 3:
        samples[offset+120+narrow:offset+152] = [low]*(32-narrow)
    if i == 7:
        samples[offset-40] = 0 if k else 32192
    return samples


class Capture(RegisterBus):
    def fake(self, pc, fn):
        # Keep the original geometry, both trigger searches and filters.
        if pc not in (0x4A510, 0x40030, 0x4003C, 0x3FFE4, 0x40114, 0x4006C,
                      0x3FE14, 0x40F18, 0x40FC4, 0x403AC):
            super().fake(pc, fn)

    def __init__(self, img, data=None):
        super().__init__(img)
        for pc in (0x3CDC0, 0x2F86C, 0x3CD44):
            self.fake(pc, lambda *_: 0)
        self.m.hook_add(UC_HOOK_CODE, self.inject, begin=BASE+0x41578, end=BASE+0x41578)
        self.cancel = False
        self.blocks = 0
        self.wave = fixture
        for k in (0, 1):
            self.w(SYS+0x3e+k*196, "4B", 1, 0, 1, 7)
            self.w(SYS+0x60+k*192, "I", 250)
        if data:
            t = VirtualModule(data).device
            self.m.mem_write(STATE, bytes(t.m.mem_read(STATE, 8192)))

    def receive_byte(self, *args):
        if self.reg == 24:
            return self.flags[len(self.starts)-1] | 0xA4  # only bit zero is the latch
        return super().receive_byte(*args)

    def sample(self, *_):
        i = len(self.starts)-1
        assert self.r(SYS+0x279, "B") == self.flags[i]
        end = 0x1234 if self.flags[i] else self.starts[-1]
        pre, post = self.regs[27], self.regs[28]
        ring = self.r(SYS+0x520, "I")
        assert self.regs[32] == (end-post-pre-self.r(SYS+0x6F2, "H")) % ring
        self.results.append((end-post) % ring)

    def inject(self, *_):
        i = len(self.starts)-1
        raw, n = self.r(SYS+0x7bc, "I"), self.r(SYS+0x2b0, "I")
        assert raw == self.r(SYS+0x2b4, "I") and not self.r(SYS+0x644, "H")
        pad = (raw-n)//2
        # The margins intentionally contain levels outside the signal.
        pair = []
        for k in (0, 1):
            start = self.r(SYS+0x7b4+k*4, "I")
            row = self.wave(i, k, n)
            assert len(row) == n
            pair.append(row)
            self.m.mem_write(start, struct.pack(f"<{raw}H", *([9800]*pad + row + [24700]*pad)))
        self.source.append(pair)

    def before_filter(self, *_):
        pass

    def capture(self, tb=12, *, cancel=False, flags=None):
        self.starts, self.results, self.source = [], [], []
        self.cancel = cancel
        self.w(TOUCH+21, "B", 0)
        self.arm(tb)
        self.w(SYS+0x644, "H", 0)
        self.blocks = self.r(SYS+0x550, "H")
        self.flags = flags if flags is not None else [int(i not in (3, 5, 14)) for i in range(self.blocks)]
        assert self.blocks == len(self.flags)
        self.w(SYS+0x86E, "HHBB", 1, 1, 0, 0)
        self.m.reg_write(UC_ARM_REG_R0, 0)
        self.m.reg_write(UC_ARM_REG_SP, SP)
        self.m.reg_write(UC_ARM_REG_LR, RET)
        self.m.emu_start(self.gate_symbols["sample_scope"], RET, timeout=12000000)
        assert self.m.reg_read(UC_ARM_REG_PC) == RET and self.m.reg_read(UC_ARM_REG_SP) == SP
        return self.report()

    def header(self):
        return self.request(0x60, 3, 896)

    def preview(self, index):
        return self.request(0x60, 4 if index == -1 else 0x100+index, 1072)


def archive(b):
    h = b.header()
    payload = struct.pack("<I", 1) + b.request(0x60, 2, 144) + h
    for i in range(h[69]):
        if not (struct.unpack_from("<I", h, 100)[0] & (1 << i)):
            payload += b.preview(i)
    if h[124] != 255:
        payload += b.preview(-1)
    return struct.pack("<4sII", b"FSE1", len(payload)+12, zlib.crc32(payload)) + payload


def write_demo(data):
    encoded = base64.b64encode(zlib.compress(data, 9)).decode("ascii")
    (ROOT / "web/fpga-demo.mjs").write_text(
        "// Synthetic Q6 and register inputs on ARM. Rebuild with plus.events_test --demo.\n"
        'export const eventExample = "' + encoded + '";\n', encoding="utf-8", newline="\n")


def reference(row):
    """Independent rational calculation. Enumerate excursions out of the dead
    band first, then locate the last crossing between each opposite pair."""
    vmin, vmax = min(row), max(row)
    if vmin <= 0 or vmax >= 32192 or vmax - vmin < 512:
        return []
    middle = math.ceil((vmin + vmax) / 2)
    band = max(128, math.ceil((vmax - vmin) / 10))
    instants, last = [], None
    for i, v in enumerate(row):
        if abs(v-middle) < band:
            continue
        if last is not None and (v < middle) != (row[last] < middle):
            rising = v > middle
            a = max(j for j in range(last, i) if (row[j] < middle if rising else row[j] > middle))
            edge = a + Fraction(middle-row[a], row[a+1]-row[a])
            instants.append((edge, rising))
        last = i
    return [(v-u, state, u) for (u,state),(v,_) in zip(instants, instants[1:])]


def verify_page(b, header, dpo):
    (magic, seq, frame, tick, epoch, limit, rate, division, n, gain1, gain2, zero1, zero2, ydiv, unit,
     mode, channel, enabled, state, request, captured, accepted, best, latched, kept, pulses, violations,
     pos, neg, clipped, invalid, frames, total, savedseq, savedframe, savedwidth, savedindex, savedflags,
     ring) = HEAD.unpack_from(header)
    assert magic == b"DSE1" and seq == dpo[1] and state == 5 and not invalid
    assert (request, captured, accepted) == dpo[3:6]
    assert (ydiv, unit) == (63, 64) and ring == 6140
    assert enabled & (1 << channel)
    assert kept & ~latched == 0 and kept.bit_count() == accepted
    assert latched == sum(v << i for i,v in enumerate(b.flags[:captured]))
    assert len(b.source) == captured
    assert not any(header[128 + captured*32:])
    all_widths = []
    for i, pair in enumerate(b.source):
        v = INFO.unpack_from(header, 128 + i*32)
        location, flags, lo1, lo2, hi1, hi2, count, hits, high, low, cross, first, mid = v
        assert location == b.results[i]
        assert (flags & 3) == (b.flags[i] | ((kept >> i & 1) << 1))
        assert bool(clipped & (1 << i)) == bool(flags & (4 << channel))
        raw = b.preview(i)
        assert PREVIEW.unpack_from(raw) == (b"DTR1", seq, frame, i, POINTS)
        assert INFO.unpack_from(raw,16) == v
        for k, row in enumerate(pair):
            assert 0 <= first <= n - POINTS
            data = list(struct.unpack_from("<256H", raw, 48+512*k))
            if enabled & (1 << k):
                assert ((lo1, lo2)[k], (hi1, hi2)[k]) == (min(row), max(row))
                assert data == row[first:first+POINTS]
            else:
                assert not any(data) and (lo1,lo2)[k] == (hi1,hi2)[k] == 0
        w = reference(pair[channel])
        assert len(w) == count
        assert hits == sum(x * 10**12 < limit * rate for x,_,_ in w), (hits, limit, rate)
        for side, actual in ((True,high),(False,low)):
            expect = min((x for x,s,_ in w if s == side), default=0)
            assert abs(actual - expect*SCALE) <= 1, (side, actual, expect)
        if w:
            expected, polarity, start = min(w, key=lambda a:a[0])
            assert bool(flags & 64) == polarity and abs(cross - start*SCALE) <= 1
            assert bool(flags & 32) == (expected < 4)
            assert mid == math.ceil((min(pair[channel])+max(pair[channel]))/2)
        all_widths.extend((x,side,i) for x,side,_ in w)
    assert pulses == len(all_widths) and total >= violations
    assert violations == sum(x * 10**12 < limit * rate for x,_,_ in all_widths)
    for side, q in ((True,pos),(False,neg)):
        expect = min((x for x,s,_ in all_widths if s == side), default=0)
        assert abs(q - expect*SCALE) <= 1
    assert best == (min(all_widths,key=lambda v:v[0])[2] if all_widths else 255)
    return pulses

def example_capture(img):
    b = Capture(img, example("glitch"))
    b.w(FRAME, "I", 126)
    b.w(CLOCK, "I", 5010)
    dpo = b.capture()
    h = b.header()
    verify_page(b, h, dpo)
    assert h[70:72] == bytes([20, 3])
    return archive(b)


def lifecycle(img):
    b = Capture(img, example("glitch"))
    for v,n in ((3,895),(3,897),(4,1072),(0x100,1072),(3,144),(0x118,1072)):
        assert b.request(0x60,v,n) is None
    h = b.header()
    assert h[:4] == b"DSE1" and h[64] == 1 and not (h[67] & 4)
    dpo = b.capture()
    h = b.header()
    assert verify_page(b, h, dpo) == 294
    initial = b.preview(3)
    assert b.preview(-1) == initial and h[124] == 3 and h[125] == 64
    b.gate("pc_misc", 1)
    assert b.preview(3) is None and b.preview(-1) is None
    assert b.header() == h and b.preview(-1) == initial
    # A range change before the new acquisition invalidates the live
    # indication. The immutable capture remains available as history.
    gain = b.r(SYS+0x50, "I")
    b.w(SYS+0x50, "I", 2*gain)
    assert b.header()[67] == 4 and b.preview(3) == initial
    assert not (b.request(0x60, 2, 144)[6] & 2)
    b.w(SYS+0x50, "I", gain)
    assert b.header()[67] == 5
    report = decode_report(b.request(0x60, 2, 144))
    assert [v["value"] for v in report["outputs"]] == [21, 1, 12e9/475e6, 1]
    # Do not refresh the page for four frames. The previously pinned
    # bytes have to survive reuse of all other foreground slots.
    for width in (21, 22, 32, 19):  # 19 intervals == 40 ns exactly
        b.wave = lambda i,k,n: fixture(i,k,n,width)
        dpo = b.capture()
        assert b.preview(3) == b.preview(-1) == initial
    h = b.header()
    assert verify_page(b,h,dpo) == 294
    assert b.preview(3) != initial and b.preview(-1) == initial
    assert struct.unpack_from("<II", h, 104) == (5, 1)
    assert h[124:126] == bytes((3,64))
    # Exactly two physical periods, flagged as sparse even on a 40x LCD.
    b.wave = lambda i,k,n: fixture(i,k,n,2)
    dpo = b.capture()
    h = b.header()
    verify_page(b, h, dpo)
    assert b.preview(-1) == b.preview(3)
    assert h[125] == 96
    assert struct.unpack_from("<II", h, 104) == (6,2)
    b.capture(cancel=True)
    assert b.header() == h  # no publication on partial acquisition
    b.w(TOUCH+21,"B",0)
    b.w(SYS+0x3c, "B", 1)
    b.gate("sample_scope")
    stopped = b.header()
    assert stopped[67] & 2 and stopped[:67] == h[:67] and stopped[68:] == h[68:]
    b.w(SYS+0x3c, "B", 0)
    b.wave = fixture
    dpo = b.capture(27)
    h2 = b.header()
    verify_page(b,h2,dpo)
    assert h2[124] == 255 and b.preview(-1) is None
    assert struct.unpack_from("<II",h2,104) == (1,0) and h2[16:20] != h[16:20]
    assert b.preview(3) is None
    print("DSE1: short missed bank, latch vs alignment, clipped partner, frozen USB across four frames, exact threshold, STOP and cancel")


def long_previews(img):
    """One exact pulse, across the change to leading-edge-only storage."""
    data = compile_module(source("forced", "pulses", "min_low_ns", "min_high_ns") | dict(watch="ch1"))
    b = Capture(img, data)
    def signal(i,k,n):
        x = 340 + 4*k
        width = 240 + i
        a, z = (9000, 23000) if not i%2 else (23000, 9000)
        return [a]*x + [z]*width + [a]*(n-x-width)
    b.wave = signal
    dpo = b.capture()
    h = b.header()
    assert verify_page(b,h,dpo) == 24
    for i in range(24):
        row = INFO.unpack_from(h,128+32*i)
        assert row[10] == 339*SCALE+SCALE//2
        assert row[11] == (339+(240+i)//2-128 if i<8 else 339-64)
        assert max(row[8:10]) == (240+i)*SCALE
    print("DSE1: long positive/negative intervals from 240 to 263 samples, preview boundary OK")
    return archive(b)


def fractional(img):
    # Several near-threshold samples on the same ramp. Reject in-band
    # chatter, drop both partial intervals, use the final 50% crossing.
    b = Capture(img, example("glitch"))
    def signal(i,k,n):
        data = [6000]*(n//2)
        data += [12000,16200,15900,16990,24000,26000]
        data += [26000]*(i+6) + [17050,16000,14390,6000]
        data += [6000]*7 + [13999,18100,23000]
        return data + [24000]*(n-len(data))
    b.wave = signal
    dpo = b.capture()
    h = b.header()
    assert verify_page(b,h,dpo) == 48
    b.wave = lambda i,k,n: [15950 + (x%3)*50 for x in range(n)]
    dpo = b.capture()
    h = b.header()
    assert verify_page(b,h,dpo) == 0
    assert h[71] == 255
    print("DSE1: 48 rational widths on noisy ramps within one Q16.16 unit, flat records and partial edges discarded")


def scanner(img):
    """Compare every output of the packed-lane search to a scalar rational
    oracle. Guard the two ends of the record at both halfword alignments."""
    from plus.lab import p
    from plus.pc_usb_test import Bus
    b = Bus(img)
    entry = next(v for key, v in p.items() if key.startswith("scanEdges")) - BASE
    info, raw = 0x43300000, 0x43310000
    rng = random.Random(1837)
    def guarded(cpu, access, addr, size, *_):
        assert start <= addr and addr + size <= end, (start, end, addr, size)
    b.m.hook_add(UC_HOOK_MEM_READ, guarded, begin=raw-64, end=raw+1024)
    def q(t):
        return math.floor(t*SCALE + Fraction(1,2))
    cases = []
    for n in range(3, 34):
        for i in range(1, n-1):
            for lo,hi in ((1,32191), (32191,31679)):
                row = [lo]*n
                row[i] = hi
                cases.append(row)
    for i in range(320):
        lo = rng.randint(1,31000)
        hi = rng.randint(lo+512,32191)
        mid, h = (lo+hi+1)//2, max(128,(hi-lo+9)//10)
        choices = [lo,hi,mid,mid-1,mid+1,mid-h,mid+h,mid-h+1,mid+h-1]
        cases.append([lo,hi]+[rng.choice(choices) for _ in range(rng.randrange(2,243))])
    for i,row in enumerate(cases):
        edges = [(q(t+dt)-q(t), side, q(t)) for dt,side,t in reference(row)]
        limit = (1+i%19)*SCALE
        b.w(0x43be201c, "I", limit)
        for shift in (0,2):
            start = raw + shift
            end = start + 2*len(row)
            b.m.mem_write(start, struct.pack(f"<{len(row)}H", *row))
            b.m.mem_write(info, INFO.pack(0,0,min(row),0,max(row),0,*([0]*7)))
            b.call(entry, info, start, len(row), 0)
            result = INFO.unpack(b.m.mem_read(info,INFO.size))
            assert result[6:8] == (len(edges),sum(dt<limit for dt,_,_ in edges))
            assert result[8:10] == tuple(min((dt for dt,s,_ in edges if s==w),default=0)
                                         for w in (True,False))
            if edges:
                dt, positive, t = min(edges,key=lambda v:v[0])
                assert result[10] == t and result[1] == (64*positive | 32*(dt < 4*SCALE))
    print(f"DSE1: {2*len(cases)} guarded lane scans, isolated spikes, boundary values and both alignments")


def matrix(img, full, collect=None):
    total = banks = pulses = 0
    for mask, watch in ((3,"ch1"),(1,"ch1"),(2,"ch2"),(3,"trigger")):
        data = compile_module(source("forced", "pulses", "min_low_ns", "min_high_ns") | dict(watch=watch))
        b = Capture(img,data)
        b.w(SYS+0x3e, "B", mask&1)
        b.w(SYS+0x102, "B", mask>>1)
        b.w(SYS+0x27c, "B", int(mask==2 or watch=="trigger"))
        for tb in range(12,29) if full else (13,18,27):
            dpo = b.capture(tb)
            h = b.header()
            pulses += verify_page(b,h,dpo)
            total += 1
            banks += h[69]
            assert h[66] == mask and h[65] == int(mask==2 or watch=="trigger")
            assert h[124] < h[69] and b.preview(-1) == b.preview(h[124])
            assert struct.unpack_from("<I", h, 108)[0] == 0
            if collect:
                collect(archive(b))
    print(f"DSE1: {total} setups, {banks} real-rate simulated banks, {pulses} widths, all paired previews byte-exact")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo", action="store_true", help="write the synthetic, offline Studio capture")
    parser.add_argument("--matrix", action="store_true", help="all 17 segmented Auto timebases")
    args = parser.parse_args()
    image = OUT.read_bytes()
    assert sha(image) == PLUS_SHA
    data = example_capture(image)
    if args.demo:
        write_demo(data)
    encoded = (ROOT / "web/fpga-demo.mjs").read_text(encoding="utf-8").split('"')[1]
    assert zlib.decompress(base64.b64decode(encoded, validate=True)) == data
    scanner(image)
    lifecycle(image)
    fractional(image)
    matrix(image,args.matrix)
    long_previews(image)


if __name__ == "__main__":
    main()
