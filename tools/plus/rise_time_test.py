"""ARM rise/fall measurements with analytical oracles and a virtual LCD.

The oracle does not call any acquisition or signal generator in the ISO.
Optionally replay stored T9 pulse pairs and count guest instructions.
"""
import argparse
import gzip
import json
import math
import random
import struct
from collections import Counter
from fractions import Fraction
from types import SimpleNamespace

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ

from plus.armtest import BASE, DATA, SYS
from plus.fft_numeric_test import count
from plus.lab import Rig, p
from plus.pack import PLUS_SHA, sha
from plus.paths import OUT, ROOT

NONE, OK, FAST, AGAIN, CLIP, LOW, LEVEL, WAIT, RANGE = range(9)
FRAME, BOTH, MIDDLE, PEAK = 0x430606D0, 15, 16, 32
RF, OPTION = p["rfCache"], p["rfOptions"]


def start():
    m = Rig()
    assert m.start()
    return m


def field(m, k=0):
    return struct.unpack("<dd4I4d", m.mem.mem_read(RF+96*k,64))


def read(m, values, rate=475e6, *, ch=0, options=0, adc=None, start=0):
    n = len(values)
    assert 0 < n <= 201000-start
    m.w(OPTION,"I",BOTH|options)
    m.w(SYS+0x530,"QQ",round(rate*1000),round((rate if adc is None else adc)*1000))
    m.w(SYS+0x2c4,"I",start)
    m.w(SYS+0x454,"I",n)
    m.w(DATA+402000*ch+2*start, f"{n}H", *values)
    m.w(FRAME,"I",(m.r(FRAME,"I")+1) % (1<<32))
    m.run(p["rfRead"]-BASE,ch)
    return field(m,ch)


def trapezoid(r=40,f=80,t=80,u=520,n=1000,base=8000,amp=16000):
    return [base+round(amp*max(0,min(1,(j-t)/r,(u+f-j)/f))) for j in range(n)]


def rational(v, low, high, fifths, descending=False):
    """Solve both intersections as rational numbers on a single ramp."""
    crossings = []
    for level in (1+fifths,9-fifths):
        x = (10-level)*low+level*high
        times = []
        for i,(a,b) in enumerate(zip(v,v[1:])):
            if a == b or (a>b) != descending:
                continue
            if 10*min(a,b) <= x <= 10*max(a,b):
                times.append(i+Fraction(x-10*a,10*(b-a)))
        assert times
        crossings.append(times[-1] if level < 5 and not descending else times[0])
    return abs(crossings[1]-crossings[0])


def ramps(m,full):
    n = 0
    worst = 0
    for fs in (2.375,2375,4.75e6,475e6,950e6):
        for rise,fall in ((9,177),(25,40),(160,80),(61,15)):
            for delay in ((0,.125,.25,.5,.75,.9375) if full else (0,.25)):
                for inv in (0,1):
                    v = trapezoid(rise,fall,t=80+delay,u=520-delay)
                    if inv: v = [32000-x for x in v]
                    for j in (0,1):
                        ref = (rise,fall)[::1-2*inv]
                        out = read(m,v,fs,ch=n%2,options=MIDDLE*j,start=n%3)
                        assert out[2:6] == (OK,OK,8000,24000), out
                        for k in (0,1):
                            duration = Fraction(4-j,5)*ref[k]
                            err = abs(float(duration)-out[k]*fs/1e9)
                            worst = max(worst,err)
                            exact = rational(v,8000,24000,j,bool(k))
                            assert abs(float(exact)-out[k]*fs/1e9)<1e-9, (fs,ref,out,exact)
                            # Where an interval includes the corner of
                            # the ramp there is also interpolation error.
                            corner = max(0,1-ref[k]*(1+j)/10)
                            assert err <= corner+ref[k]/15900+1e-8, (fs, ref, out, err)
                            assert abs(out[7+2*k]-out[6+2*k]-out[k]*fs/1e9)<1e-9
                        n += 1
    print(f"Linear ramps: {n} pairs, both polarities and threshold sets, "
          f"worst absolute error {worst:.6f} grid intervals")


def analytic(m,full):
    # First-order RC step duration tau * ln((1-p)/p) in sample intervals.
    # No interpolation routine is used by this reference.
    rc, sin, tri = [], [], []
    for j in (0,1):
        for r in ((5,8,11,14,20,24,32,49) if full else (5,20,49)):
            for dx in ((0,.1,.25,.5,.75,.9) if full else (.25,.75)):
                def response(t):
                    if t < 0: return 0
                    if t < 1200: return -math.expm1(-t/r)
                    return math.exp(-(t-1200)/r)
                a = [6000+round(response(i-80-dx)*20000) for i in range(2500)]
                ref = math.log(9 if not j else 4)*r
                out = read(m,a,options=MIDDLE*j)
                assert out[2:4] == (OK,OK), (r,dx,out)
                for k in (0,1):
                    exact = rational(a,*out[4:6],j,bool(k))
                    assert abs(float(exact)-out[k]*.475)<1e-9
                rc.extend(abs(t*.475-ref) for t in out[:2])
        for length in ((40,64,100,128,400,2000) if full else (40,400)):
            for dx in (0,.1,.25,.5):
                s = [16000+round(13000*math.sin(math.tau*(i-dx)/length)) for i in range(3*length)]
                out = read(m,s,options=MIDDLE*j|PEAK)
                assert out[2:4] == (OK,OK), (length,out)
                ref = math.asin(.8-.2*j)*length/math.pi
                sin.extend(abs(t*.475-ref) for t in out[:2])
            a = [3000+round(26000*(1-abs(2*(i%length)/length-1))) for i in range(2*length)]
            out = read(m,a,options=MIDDLE*j|PEAK)
            assert out[2:4] == (OK,OK), (length,out)
            tri.extend(abs(t*.475-length*(.4-.1*j)) for t in out[:2])
    print("Maximum errors vs analytic continuous reference (intervals):",
          {name:(len(x),round(max(x),6)) for name,x in (("RC",rc),("sine",sin),("triangle",tri))})
    assert max(rc)<.1 and max(sin)<.05 and max(tri)<.01


def boundaries(m):
    # A pulse containing just one overshoot, plus asymmetry and ringing.
    a = trapezoid()
    a[170] = 30000
    r = read(m,a,100000)
    assert r[:6] == (320000.,640000.,OK,OK,8000,24000), r
    for offset in range(10):
        a[130+offset] = 28000-150*offset
    assert read(m,a,100000)[:6] == r[:6]
    for code in (0,32192,65535):
        b=a.copy()
        b[810] = code
        assert read(m,b)[2:4] == (CLIP,CLIP)
    for code in (1,256,16000,32191):
        assert read(m,[code]*100)[2:4] == (LOW,LOW)
    for amp in (511,512):
        out = read(m,trapezoid(amp=amp))
        assert out[2:4] == (LOW,LOW) if amp == 511 else out[2:4] == (OK,OK)
    for code in (1,4,0):
        b = [4000]*500+[22500]*code+[4000]*200
        assert read(m,b)[2] == (LEVEL if code else LOW)
    # The first falling edge belongs to a previous pulse. The complete
    # positive pulse has 40/80 intervals, and is the one to report.
    a = trapezoid(t=250)
    a[:200] = [24000]*40 + [24000-i*500 for i in range(32)] + [8000]*128
    assert read(m,a,100000)[:4] == (320000.,640000.,OK,OK)
    a = trapezoid()
    assert read(m,a[:501])[2:4] == (OK,NONE)
    assert read(m,a[160:])[2:4] == (NONE,OK)
    a[102] = 13500
    assert read(m,a)[2:4] == (AGAIN,OK)
    # Equality at either end uses the closest part of a flat threshold.
    a = [8000]*100+[9600]*10+[9600+i*800 for i in range(1,16)]+[22400]*12+[24000]*150
    assert read(m,a,1e6)[0] == 16000
    assert read(m,a[::-1],1e6)[1] == 16000
    assert read(m,trapezoid(),adc=0)[2] == WAIT
    assert read(m,trapezoid(),19e9,adc=475e6)[2:4] == (FAST,FAST)
    # Exactly five physical intervals survive. A 0.1% lower physical
    # clock means that fewer than five independent intervals remain.
    for step in (1,2,4,8,20,40):
        # A plateau at least five physical times wide can be resolved
        # by either method. Test the reference gate independently too.
        v = trapezoid(r=6.25*step,f=6.25*step,amp=16000,u=540)
        for factor,want in ((1,OK),(.999,FAST)):
            for mode in (0,PEAK):
                out = read(m,v,475e6*step,adc=475e6*factor,options=mode)
                assert out[2:4] == (want,want), (step,factor,out)
    # At 40x the shorter plateau is only 4.75 ADC intervals. It cannot
    # override the half-sample estimator. The peak range is still defined.
    v = trapezoid(r=250,f=250,u=520)
    assert read(m,v,19e9,adc=475e6,options=PEAK)[2:4] == (OK,OK)
    assert read(m,v,19e9,adc=475e6)[2:4] == (FAST,FAST)
    # One histogram bin holds 197000 values whose sum exceeds 2**32.
    # Its exact mean must survive reduction modulo 2**32 on both channels.
    v = [10501]*4000 + [31254]*197000
    for k in (0,1):
        assert read(m,v,2.375,ch=k)[2:6] == (FAST,NONE,10501,31254)
    print("Isolated, truncated, inverted, ringing, plateaux, saturation, 1..40x stretch and limits OK")

def lifecycle(m):
    m.w(FRAME,"I",0xffffffff)
    m.w(SYS+0x3c,"B",1)
    v = trapezoid()
    # Offsets need not be multiples of four bytes. Frame zero is valid.
    out = read(m,v,start=201000-len(v))
    assert m.r(FRAME,"I")==0 and out[2:4]==(OK,OK)
    addr = p["rfRead"]-BASE
    calls=[]
    fn = p["rfMeasure"] & ~1
    hook = m.mem.hook_add(UC_HOOK_CODE,lambda *_: calls.append(1),begin=fn,end=fn)
    m.mem.ctl_flush_tb()
    m.run(addr)
    assert not calls and field(m)==out
    m.w(OPTION,"I",MIDDLE|BOTH)
    m.run(addr)
    assert len(calls)==1 and field(m)[:2]==(24/.475,48/.475)
    m.w(SYS+0x665,"B",1)
    m.run(addr)
    m.w(SYS+0x665,"B",0)
    m.run(addr)
    assert len(calls)==3
    m.mem.hook_del(hook)
    m.mem.ctl_flush_tb()
    # The unused Roll tail belongs to an earlier sweep. Do not combine
    # a rise in the current record with an unrelated fall in the tail.
    m.w(SYS+0x28,"B",1)
    m.w(SYS+0x6fc,"I",400)
    assert read(m,v)[2:4]==(OK,NONE)
    m.w(SYS+0x6fc,"I",0)
    m.run(addr)
    assert field(m)[2:4]==(NONE,NONE)
    m.w(SYS+0x28,"B",0)
    m.w(SYS+0x3c,"B",0)
    # A bad descriptor cannot even read a neighbour.
    def unexpected(*args):
        raise AssertionError("Unexpected input sample")
    hooks=[m.mem.hook_add(UC_HOOK_MEM_READ,unexpected,begin=DATA,end=DATA+804000-1)]
    m.mem.ctl_flush_tb()
    for start_,n in ((10,0),(0,201001),(201000,1),(200001,1000),(0xffffffff,2000)):
        m.w(SYS+0x454,"I",n)
        m.w(SYS+0x2c4,"I",start_)
        for k in (0,1):
            m.run(addr,k)
            assert field(m,k)[2:4]==(NONE,NONE)
    for hook in hooks: m.mem.hook_del(hook)
    m.mem.ctl_flush_tb()
    print("Counter wrap, repeat STOP, threshold recalc, gallery, partial Roll and bad descriptors OK")


def touch():
    m=start()
    m.signals([trapezoid(),trapezoid(80,40)])
    m.w(SYS+0x3c,"B",1)
    m.ui()
    before = bytes(m.mem.mem_read(DATA,804000))
    for k in range(2):
        for j in range(2):
            assert m.tap(109+94*j,84+23*k)
            assert m.r(p["rfFocus"],"I")==1+2*k+j
            m.ui()
            assert m.tap(109+94*j,84+23*k)
            assert not m.r(p["rfFocus"],"I")
    assert bytes(m.mem.mem_read(DATA,804000))==before
    m.scene(11)
    for math_on in (0,1):
        m.w(BASE+0x1d314,"B",math_on)
        for k in (0,1):
            y=(54+153*k) if math_on else (60+230*k)
            for j in (0,1):
                x=572+85*j
                for a,b in ((0,0),(79,39)):
                    assert m.tap(x+a,y+b)
                    assert m.r(OPTION,"I")==BOTH ^ ((1<<(2*k+j)) if not a else 0)
                for a,b in ((-1,0),(80,0),(5,-1),(5,40)):
                    assert not m.tap(x+a,y+b)
                m.event(x+1,y+1,1)
                m.event(x+2,y+41,2,x+1,y+1)
                assert m.r(OPTION,"I")==BOTH
    m.tap(150,165)
    m.tap(150,210)
    m.tap(612,73)
    m.tap(695,228)
    assert m.r(OPTION,"I")==54
    m.scene(6)
    assert m.tap(630,118)
    assert len(m.writes)==1
    restored = Rig(files=m.files.copy())
    assert restored.start()
    restored.ui()
    assert restored.r(OPTION,"I")==54 and not restored.writes
    print("All CH1/CH2 buttons with/without Math, detail selection, no signal changes, T4 persistence OK")


def archives(m):
    stats=Counter()
    for path in sorted((ROOT/"build/t9").glob("t9[bc]-pulse-*/sweep-pairs.gz")):
        with gzip.open(path,"rt",encoding="utf-8") as rows:
            for line in rows:
                a=json.loads(line)
                assert a["boxcar"]==1
                for k in (0,1):
                    for mode in (0,MIDDLE):
                        out=read(m,a[f"ch{k+1}"],a["rate"],ch=k,options=mode)
                        for j in (0,1):
                            stats[out[2+j]]+=1
                            assert out[j]==0 and out[2+j]==FAST,(path.name,k,out)
    assert stats[FAST]>0
    print(f"Archived PWM: all {stats[FAST]} transitions too fast for a numeric duration")


def noise(m):
    rng = random.Random(350)
    errors=[]
    for step in (0,1):
        for i in range(48):
            # Additive noise, slow linear drift and an isolated positive spike.
            a=trapezoid(t=80+rng.random(),u=520+rng.random())
            b=[v+round(rng.gauss(0,20)+.04*j) for j,v in enumerate(a)]
            b[rng.randrange(200,490)] += rng.randint(2000,6000)
            out=read(m,b,options=MIDDLE*step,ch=i%2)
            assert out[2:4]==(OK,OK),out
            errors.extend(abs(out[j]*.475-(.8-.2*step)*(40+40*j)) for j in (0,1))
    print(f"Noise, drift and overshoot: {len(errors)} transitions, max {max(errors):.5f} intervals")
    assert max(errors)<.75


def range_guards(m, matrix=False):
    """Slow edges, underdamped steps and deliberately misplaced Min-Max levels."""
    checked = refused = 0

    def verify(samples, fraction, expected, tolerance=.15):
        nonlocal checked, refused
        for invert in (0, 1):
            values = [32000-x for x in samples] if invert else samples
            v = read(m, values, ch=invert, options=PEAK | (MIDDLE if fraction == .2 else 0))
            assert v[4:6] == (min(values), max(values))
            if expected is None:
                assert v[2:4] == (RANGE, RANGE), v
                assert v[:2] == (0, 0) and v[6:] == (0, 0, 0, 0)
                refused += 2
            else:
                assert v[2:4] == (OK, OK), v
                assert all(abs(q*.475-expected) < tolerance for q in v[:2]), (v, expected)
                checked += 2

    for width in ((64, 512, 2048) if matrix else (512,)):
        # Symmetric pair of RC steps, time constant = width.
        rc = []
        for j in range(28*width):
            t = (j-2*width)/width
            x = 0 if t < 0 else -math.expm1(-t) if t < 13 else math.exp(13-t)
            rc.append(10000+round(12000*x))
        for fraction in (.1, .2):
            expected = width*math.log((1-fraction)/fraction)
            verify(rc, fraction, expected, .04+width*.0006)
        period = 4*width
        sine = [16000-round(6000*math.cos(2*math.pi*j/period)) for j in range(2*period)]
        for fraction in (.1, .2):
            expected = period*math.asin(1-2*fraction)/math.pi
            verify(sine, fraction, expected, .04+period*.00008)

        # A constant-slope trapezoid and a piecewise-linear one with a
        # deliberately slow shoulder. Each corner has a known voltage.
        for shoulder in (False, True):
            ramp = []
            for j in range(width):
                u = j/width
                x = min(3*u, .75+(u-.25)/3) if shoulder else u
                ramp.append(10000+round(12000*x))
            row = [10000]*width+ramp+[22000]*width+ramp[::-1]+[10000]*width
            for fraction in (.1, .2):
                start, stop = ((fraction/3, 1-3*fraction) if shoulder
                               else (fraction, 1-fraction))
                verify(row, fraction, (stop-start)*width, .01+width*.0002)

    # Signed, underdamped unit step. At pi the overshoot is exactly
    # exp(-a*pi). 13 peak times between alternating edges provide real
    # plateaux. Above 12.5% symmetric overshoot the measured 10/90 levels
    # lie beyond both states. The 20/80 levels are still inside.
    for peak in ((24, 128, 512) if matrix else (128,)):
        for ratio in (.05, .10, .15, .25):
            a = -math.log(ratio)/math.pi

            def step(u):
                t = math.pi*max(0, u)
                return 1-math.exp(-a*t)*(math.cos(t)+a*math.sin(t))

            def root(value):
                lo, hi = 0., 1.
                for _ in range(48):
                    mid = (lo+hi)/2
                    if step(mid) < value: lo = mid
                    else: hi = mid
                return (lo+hi)/2

            samples = []
            for j in range(52*peak+30):
                u = (j-.41)/peak
                x = sum((-1)**k*step(u-2-13*k) for k in range(4))
                samples.append(10000+round(12000*x))
            for fraction in (.1, .2):
                level = fraction*(1+2*ratio)-ratio
                dt = None if level < 0 else peak*(root(1-level)-root(level))
                verify(samples, fraction, dt, .15+.0007*peak)
            v = read(m, samples)
            assert v[2:4] == (OK, OK)
            ref = peak*(root(.9)-root(.1))
            assert max(abs(x*.475-ref) for x in v[:2]) < .2+peak*.002
    print("Explicit range guards, valid analytical edges", checked, "unreliable", refused)


def profile(m):
    # lifecycle() ends with the deliberately invalid start 0xffffffff.
    # Restore a real descriptor before timing the two RF paths.
    m.w(SYS+0x2c4,"I",0)
    m.w(SYS+0x530,"QQ",475000000000,475000000000)
    bench = SimpleNamespace(m=m.mem,call=m.run)
    for n in (952,47504):
        for name,signal in (("square",[8000 if j%64<32 else 24000 for j in range(n)]),
                            ("step",[8000]*(n//2)+[24000]*(n//2))):
            m.signals([signal])
            totals=[]
            for opts in (BOTH,PEAK|BOTH):
                m.w(OPTION,"I",opts)
                a=count(bench,p["rfRead"]-BASE,0)
                cached=count(bench,p["rfRead"]-BASE,0)
                assert cached<130
                totals.append(a)
            print(f"{n} {name}: states {totals[0]}, Min-Max {totals[1]}, STOP {cached}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("matrix","archives","profile"):
        parser.add_argument("--"+name,action="store_true")
    args = parser.parse_args()
    assert sha(OUT.read_bytes())==PLUS_SHA
    m=start()
    ramps(m,args.matrix)
    analytic(m,args.matrix)
    boundaries(m)
    noise(m)
    range_guards(m,args.matrix)
    lifecycle(m)
    touch()
    if args.archives: archives(m)
    if args.profile: profile(m)


if __name__=="__main__":
    main()
