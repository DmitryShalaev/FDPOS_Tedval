"""Keyboard and spectrum axis tests. Integer/Fraction inputs, independent interval oracle."""
import argparse
from fractions import Fraction
import math
import random
import struct

from plus.armtest import TOUCH
from plus.paths import OUT, ORIG
from plus.spectrum_test import FFT
from plus.upstream_test import Bench

KEY = 0x42e68a88
UNITS = {1:(1,1000,1000000),2:(1,),3:(1,),4:(1,1000),5:(1,),6:(10,)}


class Keys(Bench):
    def __init__(self,img):
        super().__init__(img)
        self.closed = self.changes = 0
        self.fake(0x3ce50,self.close)
        self.fake(0x3cdfc,lambda *_: 0)
        self.fake(0x90000,self.apply)

    def close(self,*_):
        self.closed += 1

    def apply(self,*_):
        self.changes += 1

    def key(self,key):
        self.call(0x5fe94,key)

    def begin(self,mode):
        self.call(0x5fb4c)
        self.w(KEY+1,"B",mode)
        self.w(KEY+0x40,"qi",4321,1234)
        self.w(KEY+0x4c,"II",1,0x40090000)

    def enter(self,text,mode=1,unit=16):
        self.begin(mode)
        for c in text:
            self.key(2 if c=="." else 1 if c=="-" else ord(c)-45)
        self.key(unit)
        return self.r(KEY+0x38,"d"),self.r(KEY+0x40,"q"),self.r(KEY+0x48,"i")


def keyboard(img,matrix):
    t = Keys(img)
    old = Keys(ORIG.read_bytes())
    for i,mode,unit,places in ((249,1,16,6),(1001,4,15,3)):
        s = f"{i/10**places:.{places}f}"
        assert old.enter(s,mode,unit)[2] == i-1
        assert t.enter(s,mode,unit) == (i,i,i)
    if matrix:
        counts = []
        for mode,unit,places in ((1,16,6),(4,15,3)):
            bad = 0
            for i in range(1,2400):
                s = f"{i/10**places:.{places}f}"
                bad += old.enter(s,mode,unit)[1] != i
                assert t.enter(s,mode,unit) == (i,i,i)
            counts.append(bad)
        assert counts == [43,24],counts
        print("4798 whole Hz / mV: original -1 errors 43 (MHz) and 24 (V), new 0.")
    rng = random.Random(802)
    n = 0
    for mode,scale in UNITS.items():
        for unit,factor in enumerate(scale,14):
            for j in range(300 if matrix else 48):
                digits = rng.randint(1,9)
                neg = mode in (2,3,4) and rng.randrange(2)
                text = str(rng.randrange(10**digits))
                pos = rng.randint(0,len(text))
                if j%5:
                    text = text[:pos]+"."+text[pos:]
                if neg:
                    text = "-"+text[:9]
                expected = Fraction(text)*factor
                integer = min(2147483647,max(-2147483647,int(expected)))
                c,h = t.changes,t.closed
                got = t.enter(text,mode,unit)
                assert got == (float(expected),integer,integer),(mode,unit,text,expected,got)
                assert t.changes == c+1 and t.closed == h+1
                n += 1
        for key in range(14+len(scale),17):
            c,h = t.changes,t.closed
            assert t.enter("42",mode,key)[1:] == (4321,1234)
            assert t.changes == c and t.closed == h
    for partial in ("","-",".","-."):
        c = t.changes
        assert t.enter(partial,4,15)[1:] == (4321,1234)
        assert t.changes == c
    assert t.enter("9999999999",1,16) == (9999999999*1e6,2147483647,2147483647)
    assert t.enter("1..012",4,15) == (1012,1012,1012)
    assert t.enter("-2.499",4,15) == (-2499,-2499,-2499)
    t.begin(4)
    for k in (3,1,1,1,2,9,13,13,13,13,13,2,4,13,6):
        t.key(k)
    t.key(15)
    assert t.r(KEY+0x48,"i")==300
    before = t.changes
    for malformed in (b"3a",b"1.2.3",b"12345678901",b"7\x004"):
        t.begin(4)
        t.m.mem_write(KEY+3,malformed)
        t.w(KEY+23,"B",len(malformed))
        t.key(14)
        assert t.r(KEY+0x48,"i") == 1234 and before == t.changes
    t.begin(4)
    t.w(KEY+23,"B",0xff)
    for k in (3,13,2,1,14):
        t.key(k)
    assert t.r(KEY+0x50,"I")==0x40090000 and t.changes == before
    t.call(0x5fb4c)
    assert t.r(KEY+0x4c,"B")==0 and t.r(KEY+0x50,"I")==0
    print(f"Keypad: {n} rational references, all modes and units, sign, lengths, cancellation, stale callback OK.")


def window(t,mode,v,limit,div=2,top=40):
    t.w(FFT+0x108,"q",limit)
    t.w(FFT+0x18c,"I",mode)
    t.w(FFT+0x120,"4q2d",*v,div,top)
    t.call(0x617ac)
    return struct.unpack("<4q2d",t.m.mem_read(FFT+0x120,48))


def ranges(img,matrix):
    t = Keys(img)
    o = Keys(ORIG.read_bytes())
    v = [0,0,11,15]
    assert window(o,4,v,100)[:4] == (4,18,11,15)
    assert window(t,4,v,100)[:4] == (4,19,11,15)
    # Exhaust possible integer intervals and minimize distance, rather
    # than duplicating the firmware's expression for an odd centre.
    checked = 0
    for limit in range(1,22 if matrix else 10):
        intervals = [(a,b,(a+b)//2,b-a) for a in range(limit) for b in range(a+1,limit+1)]
        for centre in range(limit):
            for width in range(1,limit+1):
                for mode in (3,4):
                    first,second = (2,3) if mode==3 else (3,2)
                    target = (0,0,centre,width)
                    expected = min(intervals,key=lambda x:(abs(x[first]-target[first]),abs(x[second]-target[second])))
                    assert window(t,mode,target,limit)[:4] == expected
                    checked += 1
    rng = random.Random(3917)
    signals = [-(1<<63),-1,0,1,1001,237500000,475000000,500000000,(1<<63)-1]
    vertical = [-math.inf,math.nan,math.inf,-70,-60,0,1,2.1,259.9,260,261]
    for j in range(1000 if matrix else 130):
        mode = rng.randrange(6)
        upper = rng.choice([0,475000000,237500000,500000000])
        raw = rng.choices(signals,k=4)
        div,top = rng.choices(vertical,k=2)
        result = window(t,mode,raw,upper,div,top)
        lo,hi,c,w,d,r = result
        assert 0<=lo<hi<=(upper or 500000000)
        assert (lo+hi)//2 == c and hi-lo == w
        assert 1 <= d <= 260 and -60 <= r <= 260
        assert window(t,mode,result[:4],upper,d,r) == result
        checked += 1
    t.w(TOUCH+23,"B",1)
    assert window(t,1,[3,2,1,0],100)[:4] == (3,2,1,0)
    t.w(TOUCH+23,"B",0)
    # The acquisition has its own integration tests. Substitute a completed
    # spectrum here to cover empty, odd, over-wide and missing AUTO data.
    for pc in (0x612fc,0x60fe8,0x60dc8,0x61f10):
        t.fake(pc,lambda *_: 0)
    for centre,want in [(0,100),(math.nan,100),(7.5,15),(35,70),(75,100)]:
        t.w(FFT+4,"B",1)
        t.w(FFT+0x10,"4d",58,1,10,-10)
        t.w(FFT+0x48,"d",centre)
        t.call(0x62e14)
        a,b,c,w = struct.unpack("<4q",t.m.mem_read(FFT+0x120,32))
        assert (a,b,c,w)==(0,want,want//2,want)
    old = t.m.mem_read(FFT+0x120,48)
    t.w(FFT+4,"B",0)
    t.call(0x62e14)
    assert t.m.mem_read(FFT+0x120,48)==old
    print(f"Analyzer: {checked} intervals, independent integer optima, stable redraws, DC/Nyquist and AUTO failures OK.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--matrix",action="store_true")
    full = parser.parse_args().matrix
    image = OUT.read_bytes()
    keyboard(image,full)
    ranges(image,full)
