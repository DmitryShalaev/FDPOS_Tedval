"""White dot through the native scope window, real Q6 commits and RF updates.

The test knows the physical upper and lower voltages before creating any
waveforms. No trigger or rise-time estimator supplies the expected result.
"""
import argparse
import struct
from itertools import product

from plus.armtest import BASE, DATA, SYS
from plus.gesture_test import Surface
from plus.lab import p
from plus.meter_touch_test import ACCEPTED
from plus.paths import OUT

TOOLBAR = 0x42E61FF8
KEY = TOOLBAR + 0x70
CAL = 0x40076F34
LEVELS = 0x43062780
FRAME = 0x430606D0
CLOCK = 0x42E68CD8
STATE = 0x4305DCC0
DOT = (987, 184)
GAINS = (200000, 500000)
ORIGIN = (350, 150)
RAILS = ((276, 344), (110, 294))


def surface():
    t = Surface(OUT.read_bytes())
    t.w(0x40095498, "I", 0x41BFBF68)
    t.w(SYS+0x7AC, "B", 3)
    # Establish the native window layout and register the toolbar keys.
    t.fake(0x346C0, lambda *_: 0)
    for pc in (0x4579C, 0x2CCD8, 0x19AF4, 0x3CF88, 0x37B48, 0x1C348, 0x19DB8, 0x1A708):
        t.call(pc)
    t.start()
    t.w(p["loaded"], "I", 1)
    t.w(SYS+0x27A, "B", 0)
    t.w(SYS+0x34, "I", 0)
    t.w(SYS+0x54F, "B", 0)
    t.w(SYS+0x530, "QQ", 95000000000, 95000000000)
    t.w(SYS+0x550, "H", 1)
    t.w(SYS+0x570, "q", 0)
    t.w(SYS+0x27E, "h", 338)
    t.w(SYS+0x38C, "I", 475)
    for k in range(2):
        t.w(SYS+0x1BC+168*k, "II", 6, 64)
        t.w(SYS+0x50+192*k, "Q", GAINS[k])
        t.w(SYS+0x60+192*k, "i", ORIGIN[k])
        t.w(SYS+0xE0+192*k, "I", 32)
    assert [t.r(KEY+i, "H") for i in range(2, 10, 2)] == [955, 150, 1019, 220]
    return t


def square(levels=RAILS, n=950):
    # Unequal mark ratios with opposite DC offsets, unrelated to 50% duty.
    return [[round(64*values[int(i >= (k+1)*n//10)]) for i in range(n)]
            for k,values in enumerate(levels)]


def commit(t, waves, first=0, bank=0):
    n = len(waves[0])
    assert n == len(waves[1]) and first+n <= 201000
    t.w(SYS+0x2B0, "I", n)
    t.w(SYS+0x2C4+bank*4, "I", first)
    t.w(SYS+0x454+bank*4, "I", n)
    t.w(SYS+0x550, "H", bank+1)
    for k,row in enumerate(waves):
        src = 0x40A00000 + k*0x80000
        block = struct.pack(f"<{n}H", *row)
        t.m.mem_write(src, block)
        t.w(SYS+0x7B4+4*k, "I", src)
        t.call(0x41094, k, bank)
        if t.r(SYS+0x3E+196*k, "B"):
            assert t.m.mem_read(DATA+402000*k+2*first, len(block)) == block


def touch(t, usb, phase, busy=False, ms=40):
    if usb:
        assert t.usb(phase, DOT) == ACCEPTED
    t.frame(None if usb or phase==2 else DOT, ms, busy)


def press(t, duration=60, down=True):
    # Frontend key state after a native touch, including a coalesced release.
    if down:
        t.w(KEY, "B", 1)
        t.call(0x52280)
    t.clock(duration)
    t.w(KEY, "B", 2)
    t.call(0x52280)
    assert not t.r(KEY, "B")


def redraw(t):
    t.w(FRAME, "I", (t.r(FRAME, "I")+1) & 0xFFFFFFFF)
    t.call(p["renderFrame"]-BASE, 0)


def transport(t, matrix):
    waves = square()
    commit(t, waves)
    t.w(0x43BE1000, "I", 4)
    t.call(p["eventReset"]-BASE, 1, 100)
    t.w(LEVELS, "dd", 0.125, -0.5)
    key_state = bytes(t.m.mem_read(LEVELS, 16))
    samples = [bytes(t.m.mem_read(DATA+402000*k, 1900)) for k in range(2)]
    before = bytes(t.m.mem_read(CAL, 16))
    count = 0
    for usb, busy, stop, source, mask in product(
            (False,True), (False,True), (0,1), (0,1), (0,3,12,15) if matrix else (15,)):
        t.w(SYS+0x3C, "B", stop)
        t.w(SYS+0x664, "B", 1-source)
        t.w(SYS+0x27C, "B", source)
        t.w(SYS+0x60, "i", ORIGIN[0])
        t.w(SYS+0x120, "i", ORIGIN[1])
        t.w(SYS+0x27E, "h", ORIGIN[source]-12)
        t.w(p["rfOptions"], "I", mask)
        redraw(t)
        start = t.position()
        touch(t, usb, 0, busy)
        assert t.r(KEY,"B")==1 and t.position()==start
        for _ in range(3 if matrix else 1):
            redraw(t)
        rf = bytes(t.m.mem_read(p["rfCache"], 192))
        touch(t, usb, 2, busy)
        z = (291,199)  # 350+251-310 and 150+251-202
        assert t.position()[2:] == (*z, z[source]-12), (usb,busy,stop,mask,t.position())
        assert not t.r(KEY, "B")
        assert bytes(t.m.mem_read(LEVELS,16))==key_state
        assert bytes(t.m.mem_read(p["rfCache"],192))==rf
        assert bytes(t.m.mem_read(CAL,16))==before
        assert all(t.m.mem_read(DATA+402000*k,1900)==samples[k] for k in range(2))
        count += 1
    print(f"White dot: {count} GT911/EP0 taps with intervening RF updates, preserved Q6, T and RF cache")


def scaling(t):
    t.w(SYS+0x3C, "B", 1)
    for rails, expected in (
        (((300,319), (141,170)), (421,386)),
        (((317.75,317.75), (169.875,169.875)), (256,242)),
        (((300.25,318.25), (141.75,169.75)), (426,384)),
    ):
        for k,base in enumerate((318,169)):
            t.w(SYS+0x60+192*k, "i", base)
            t.w(SYS+0x50+192*k, "Q", GAINS[k])
        commit(t, square(rails), first=37)
        for k in range(2):
            t.w(SYS+0x60+192*k, "i", 200)
            t.w(SYS+0x50+192*k, "Q", GAINS[k]//(10 if k else 20))
        t.w(SYS+0x27E, "H", 214)
        for i in range(3):
            press(t, down=i != 0)
            assert t.position()[2:] == (*expected, expected[0]+14), (rails,t.position())
    print("White dot: 10x/20x after STOP, fractional rails, DC, short release and repeated taps OK")


def guards(t):
    commit(t,square())
    t.w(SYS+0x3C, "B", 1)
    before = t.position()[2:]
    for offset,fmt,bad in ((0x550,"H",0),(0x550,"H",51),(0x454,"I",0),
                           (0x454,"I",201001),(0x2C4,"I",201000),(0x2C4,"I",0xFFFFFFFF)):
        address = SYS+offset
        prev = t.r(address, fmt)
        t.w(address, fmt, bad)
        press(t)
        assert t.position()[2:]==before
        t.w(address, fmt, prev)
    # A switched-off channel and the incomplete Roll tail do not contribute.
    t.w(SYS+0x102, "B", 0)
    t.w(SYS+0x28, "B", 1)
    t.w(SYS+0x6FC, "I", 0)
    press(t)
    assert t.position()[2:] == before
    t.w(SYS+0x6FC, "I", 90)
    press(t)
    assert t.position()[2:] == (325,150,313)
    t.w(SYS+0x28, "B", 0)
    t.w(SYS+0x102, "B", 1)
    # A full swing across two separate segments must still be centred.
    t.w(SYS+0x60, "i", ORIGIN[0])
    t.w(SYS+0x27E, "h", 338)
    for i in range(2):
        commit(t,[[64*row[i]]*950 for row in RAILS], first=i*950, bank=i)
    press(t)
    assert t.position()[2:] == (291,199,279)
    t.w(SYS+0x2C8, "I", 952)
    press(t)
    assert t.position()[2:] == (325,291,313)
    print("White dot: bounds, disabled CH2, live Roll prefix, multi-bank levels, stale tail excluded")


def source_switch(t):
    t.w(SYS+0x27C, "B", 1)
    t.w(SYS+0x27E, "h", 250)
    commit(t,square(((210,290),(400,460))))
    press(t)
    assert t.position()[2:] == (351,-29,71)
    for _ in range(3):
        for k,level in enumerate((351,71)):
            t.w(TOOLBAR+(0x5F2 if k else 0x5E8), "B", 2)
            t.call(0x53940)
            assert t.r(SYS+0x27C, "B")==k and t.r(SYS+0x27E, "h")==level
            redraw(t)
    print("White dot: negative origin, source changes and trigger voltage memory survive RF refresh")


def holds(t):
    commit(t, square())
    t.w(SYS+0x3C, "B", 1)
    start = t.position()[2:]
    for delay,mode in ((1001,0),(1999,0),(2000,1),(4000,1),(2100,2)):
        t.w(CLOCK, "I", 0xFFFFFF80)
        press(t, delay)
        assert t.position()[2:]==start and t.r(STATE,"I")==mode, (delay,t.position())
    print("White dot: long X-only and STOP shortcuts across timer wrap OK")


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--matrix", action="store_true")
    args = parser.parse_args()
    transport(surface(), args.matrix)
    scaling(surface())
    guards(surface())
    source_switch(surface())
    holds(surface())
