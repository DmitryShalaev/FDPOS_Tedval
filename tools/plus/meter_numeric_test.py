"""Independent sample-cell integral, chirality, sine and DC tests of T10.

Input is synthetic Q6 at the calibrated display buffer. The optional
--archives run revisits previous PWM captures at their exported sample
rates, including the boxcar filtering already done before USB transfer.
"""

from fractions import Fraction
import gzip
import json
import math
import random
import statistics
import struct
import sys

from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE

from plus.meter_precision_test import ADC_RATE, DATA, FREQ, METER, MODE, SAMPLE1, SYS, Precision
from plus.pack import PLUS_SHA, sha
from plus.paths import OUT, ROOT


def meter(b, raw, *, scale=1000000, zero=251, k=0, rate=100000, offset=0, avg=0, guard=False):
    a = METER + 128*k
    b.w(MODE, "I", 2)
    b.w(0x430606F8, "I", avg)
    b.w(SYS+192*k+0x50, "Q", scale)
    b.w(SYS+192*k+0x60, "i", zero)
    b.w(SYS+0x454, "I", len(raw))
    b.w(SYS+0x2C4, "I", offset)
    b.w(ADC_RATE, "Q", round(rate*1000))
    start = DATA+402000*k+2*offset
    data = struct.pack(f"<{len(raw)}H", *raw)
    b.m.mem_write(start, data)
    if guard:
        def access(cpu, kind, addr, size, *_):
            assert start <= addr <= start+len(data)-size, (addr-start, size, len(data))

        # Unicorn 2.1.4 can leak the IT condition into a subsequent
        # block when a read callback fires inside a Thumb IT sequence.
        # Monitor both forbidden regions, and every write. The last
        # halfword is also checked for a crossing word load.
        hooks = [b.m.hook_add(UC_HOOK_MEM_READ, access, begin=DATA-16, end=start-1),
                 b.m.hook_add(UC_HOOK_MEM_READ, access, begin=start+len(data)-2, end=DATA+804000+16),
                 b.m.hook_add(UC_HOOK_MEM_WRITE, access, begin=DATA-16, end=DATA+804000+16)]
        b.m.ctl_flush_tb()
    b.call(SAMPLE1, k)
    if guard:
        for hook in hooks:
            b.m.hook_del(hook)
        b.m.ctl_flush_tb()
        assert b.m.mem_read(start, len(data)) == data
    values = struct.unpack("<4d", b.m.mem_read(a+32, 32))
    return b.r(a+121,"B"), values, b.r(FREQ+8*k, "d")


def integral(q, scale, zero, t0=None, t1=None):
    """Clip each cell in Q16 time. Python integers hold every moment exactly."""
    left = -32768 if t0 is None else t0
    right = len(q)*65536-32768 if t1 is None else t1
    total = sum1 = sum2 = 0
    for i, v in enumerate(q):
        first = i*65536-32768
        w = max(0, min(first+65536, right)-max(first, left))
        total += w
        z = v-zero*64
        sum1 += w*z
        sum2 += w*z*z
    assert total == right-left
    u = scale / 4032000000
    return (u*sum1/total, u*math.sqrt(sum2/total),
            u*math.sqrt(total*sum2-sum1**2)/total, u*(max(q)-min(q)))


def close(arm, reference):
    for a,r in zip(arm,reference):
        assert math.isclose(a, r, rel_tol=5e-14, abs_tol=3e-12), (arm, reference)


def levels(b):
    rng = random.Random(9504)
    count = 0
    for n in [*range(2,34), 1907, 8191, 23752, 47503, 47504]:
        for k in (0,1):
            zero = (0,503)[k]
            scale = (100000000,1000000000)[k]
            for offset in (0, 1, 201000-n):
                # Full positive/negative DC, unequal endpoints, then low ripple.
                base = 32191 if not k else 1
                raw = [base + (-1 if not k else 1)*rng.randrange(129) for _ in range(n)]
                if offset == 1:
                    raw = [base]*n
                if offset and offset != 1:
                    raw = [base]*n
                    raw[-1] += 1 if k else -1
                state, values, hz = meter(b, raw, zero=zero, scale=scale, k=k, offset=offset,
                                          guard=n < 34)
                assert state == 1 and hz == 0
                close(values, integral(raw,scale,zero))
                if offset == 1:
                    assert values[2] == 0
                count += 1
    for scale in (10**7,10**8,10**9):
        for v in (31801,31805):
            state, values, hz = meter(b,[v]*50,scale=scale)
            assert state == 1 and hz == 0 and values[2:] == (0,0)
    print("Meter Q6:",count,"aligned/unaligned records, one-code ripple, zero AC on constant input OK")

def calibration(b):
    # Signed electrical origins can fall outside the visible 504-pixel
    # grid. They are distinct from the allowable range of Q6 samples.
    raw = [5843 + i%71 for i in range(117)]
    cal = 0x40076f34
    for k in (0, 1):
        for zero in (-32768, -21, 503, 504, 32767):
            state, values, hz = meter(b, raw, k=k, zero=zero)
            assert state == 1 and hz == 0
            close(values, integral(raw, 1000000, zero))
        for zero in (-2147483648, -32769, 32768, 2147483647):
            assert meter(b, raw, k=k, zero=zero)[0] == 3
        for rail in (0, 32192, 65535):
            assert meter(b, raw + [rail], k=k, zero=-23)[0] == 4

    # Distinct calibrations for live display, retained frame, and file.
    # A STOP reread must not average the held record four times.
    b.w(SYS+0x3c, "B", 1)
    b.w(cal, "IiIi", 1000000, 87, 500000, 149)
    for k in (0, 1):
        b.w(SYS+0x58+192*k, "Q", 100000)
        b.w(SYS+0x64+192*k, "i", -32768 if k == 0 else 32767)
    for mode in ("capture", "gallery", "stored"):
        b.w(SYS+0x665, "B", int(mode == "gallery"))
        if mode == "stored":
            b.w(cal, "I", 0xffffffff)
        for k in (0, 1):
            gain, origin = ((1000000, 87), (500000, 149))[k] if mode == "capture" else (
                100000, (-32768, 32767)[k])
            for i, current in enumerate((0, 87, 148, 229, 504, -60)):
                state, values, hz = meter(b, raw, k=k, zero=current, scale=2000000, avg=i&1)
                assert state == 1 and hz == 0 and b.r(METER+128*k+120, "B") == 0
                close(values, integral(raw, gain, origin))
    b.w(SYS+0x58, "Q", (1 << 32) + 1000000)
    assert meter(b, raw)[0] == 3
    for gain, zero in ((0, 87), (2000000001, 87), (1000000, -32769), (1000000, 32768)):
        b.w(cal, "Ii", gain, zero)
        assert meter(b, raw)[0] == 3
    b.w(SYS+0x3c, "B", 0)
    print("Meter: signed origins, clipping, captured gain and zero, STOP AVG4 and fallback OK")


def code_limits(b):
    # The packed midpoint tests and the signed DSP products require the
    # whole bank to be valid. Verify both halfwords, the unaligned prefix
    # and the scalar tail before allowing any interval or moment work.
    from unicorn import UC_HOOK_CODE
    from plus.extend import EXT, loadpart
    symbols = loadpart("panel", EXT)[1]
    calls, hooks = [], []
    for name in ("meterInterval", "middleOnly", "meterMoments"):
        start = symbols[name] & ~1
        hooks.append(b.m.hook_add(UC_HOOK_CODE, lambda *args, x=name: calls.append(x),
                                  begin=start, end=start))
    b.m.ctl_flush_tb()
    cases = 0
    try:
        for k in (0, 1):
            for offset in (0, 1):
                for n in (256, 257):
                    # Only the rising edges repeat. The two valid control
                    # trains touch the lower and upper legal Q6 code.
                    for lo in (1, 32191-600):
                        q = [lo+300]*n
                        for i in range(8, n-28, 48):
                            q[i] = lo+600
                            q[i+(5 if i//48%2 else 28)] = lo
                        calls.clear()
                        ok, _, hz = meter(b, q, k=k, offset=offset, zero=250)
                        assert ok == 1 and not hz
                        assert calls == ["meterInterval", "middleOnly", "meterMoments"], calls
                        for code in (0, 32192, 32767, 32768, 65535):
                            for j in (0, 1, 8, 15, 16, 17, n-2, n-1):
                                old, q[j] = q[j], code
                                calls.clear()
                                state, _, _ = meter(b, q, k=k, offset=offset, zero=250)
                                assert state == 4 and not calls, (n, k, j, code, calls)
                                q[j] = old
                                cases += 1
    finally:
        for hook in hooks:
            b.m.hook_del(hook)
        b.m.ctl_flush_tb()
    print("Meter:", cases, "out-of-range Q6 inputs rejected before interval and moments")


def confidence_limits(b):
    # Both +/-149 and +/-150 exceed hysteresis on a 600-code span,
    # but exactly +/-150 is outside the open middle half. A fixed
    # rising train and a varying falling train invoke the confidence
    # test at every alignment and on either side of the 75% boundary.
    for n in (257, 512, 951, 952, 47503, 47504):
        target = (3*n+3)//4
        for offset in (0, 1):
            for count in (target-1, target, target+1):
                q = []
                for i in range(n):
                    sign = 1 if (i-8)%48 < (5 if (i-8)//48%2 else 28) else -1
                    width = 300 if i in (0, 8) else 149 if i >= n-count else 150
                    q.append(16000 + sign*width)
                state, _, hz = meter(b, q, offset=offset, rate=48000, guard=True)
                assert state == 1 and (not hz if count >= target else abs(hz-1000) < 1)
    # Strict inequalities at half hysteresis. Six reversals spaced
    # exactly one eighth of a period plus one must count, including
    # the last confirmation before the second main edge.
    for polarity in (-1, 1):
        for offset in (0, 1):
            for delta in (37, 38):
                q = [-300]*1000
                q[100:899] = [300]*799
                q[900:950] = [300]*50
                for j in range(6):
                    q[393+j*101] = (-1 if j%2==0 else 1)*delta
                raw = [16000 + polarity*x for x in q]
                state, _, hz = meter(b, raw, offset=offset, rate=80000, guard=True)
                assert state == 1 and (not hz if delta==38 else hz == 100)
    print("Meter: packed central half count, 75% boundary and strict reduced hysteresis OK")


def confidence(b):
    # Simulate pickup on both edges of an adjacent square wave. The narrow
    # positive/negative excursions cross different sides of hysteresis.
    # Only one polarity repeats. The true carrier, a small sine, and very
    # narrow PWM (including varying duty) must remain measurable.
    d, count, zero = 240, 40, 16064
    rate = 48000000
    n = d*count
    for polarity in (-1, 1):
        for k in (0, 1):
            def measure(q, expected, period=None):
                raw = [zero+polarity*x for x in q]
                state, values, hz = meter(b, raw, k=k, rate=rate)
                assert state == 1 and abs(hz-expected) < .001, (k, polarity, hz, expected)
                if expected == 0:
                    close(values, integral(raw, 1000000, 251))
                elif period is not None:
                    close(values, integral([zero+polarity*x for x in period], 1000000, 251))

            q = [0]*n
            for i in range(10, n, d):
                q[i:i+4] = [300]*4
                j = i + (12 if i//d%2 else 148)
                q[j:j+4] = [-300]*4
            measure(q, 0)
            # A weak train can have two regular but unpaired polarities.
            # Its idle level coincides with the midpoint rather than a rail.
            q = [0]*n
            q[33*d-8] = 300
            for i in range(33*d, 37*d, d):
                q[i:i+4] = [-300]*4
                if i < 36*d:
                    q[i+8:i+12] = [300]*4
            measure(q, 0)
            for span in (300, 1800):
                # A coherent packet has its own frequency and moments,
                # independent of the silence on either side.
                for count in (3, 5):
                    for width in (1, 4, d//2, d-1):
                        period = [span]*width + [0]*(d-width)
                        burst = [0]*n
                        burst[10*d:(10+count)*d] = period*count
                        measure(burst, rate/d, period)
                measure([round(span*math.sin(math.tau*i/d)) for i in range(n)], rate/d)
                for width in (1, 4, d-1, None):
                    def pulse(i):
                        return width if width is not None else (12 if i//d%2 else 148)
                    measure([span if (i-10)%d < pulse(i-10) else 0 for i in range(n)], rate/d)
    print("Meter: weak bipolar pickup, partial bursts, sine, single-sample and variable PWM OK")


def limited_periods(b):
    # Two rare excursions cannot establish a period if the signal
    # crosses intermediate thresholds repeatedly in between.
    for sign in (-1, 1):
        q = [16000 + sign*(200 if i%100 < 50 else 0) for i in range(1200)]
        q[110] = q[810] = 16000 + sign*350
        state, values, hz = meter(b, q, guard=True)
        assert state == 1 and not hz
        close(values, integral(q, 1000000, 251))
        for pp in (4, 8, 12):
            q = [16000 + sign*(pp*64 if (i-1000)%11875 < 2 else 0) for i in range(23752)]
            state, _, hz = meter(b, q, rate=118750)
            assert state == 1 and hz == 10
            for phase in (0, .125, .375, .75):
                rng = random.Random(349)
                q = [16000 + round(pp*32*math.sin(math.tau*(i/2375+phase)) + rng.gauss(0, 8))
                     for i in range(23752)]
                q[3771] += sign*pp*16
                state, _, hz = meter(b, q, rate=118750)
                assert state == 1 and abs(hz-50) < .15, (pp, phase, sign, hz)
    print("Meter: weak 4/8/12 px sine with noise and spike, 10 Hz narrow PWM, hidden cycles OK")


def step_signals(b):
    def boundary(i, a, b, span):
        pos = i-1 + Fraction(span-2*a,2*(b-a))
        return math.floor(pos*65536 + Fraction(1,2))
    rng = random.Random(31935)
    count = 0
    for flip in (False,True):
        for k in (0,1):
            for case in range(32):
                base = 8353
                span = 15000+case
                q = [base]*1095
                stamps = []
                for i in range(11,1095,100):
                    width = 25 if i%200 == 11 else 75
                    a = rng.randrange(2000)
                    z = span-rng.randrange(2000)
                    if case == 0:
                        a,z = 0,span
                    q[i-1:i+width] = [base+a,base+z]+[base+span]*(width-1)
                    stamps.append(boundary(i,a,z,span))
                if flip:
                    q = [base*2+span-v for v in q]
                rate = (2375000,475000000)[k]
                state, values, hz = meter(b,q,rate=rate,k=k,offset=case%2,guard=case<3)
                expected = integral(q,1000000,251,stamps[0],stamps[-1])
                target = rate*(len(stamps)-1)*65536/(stamps[-1]-stamps[0])
                assert state == 1 and math.isclose(hz,target,rel_tol=1e-14)
                close(values,expected)
                count += 1
    # Sparse and non-stationary inputs have no defensible repetition rate.
    for q in ([16064]*20+[19000]*400+[16064]*3,
              [16064]*4+[19000]*5+[16064]*3+[19000]*5+[16064]*200,
              ([16064]*12 + [19000]*34 + [16064]*21 + [19000]*9)*4):
        state,values,hz = meter(b,q)
        assert state == 1 and hz == 0
        close(values,integral(q,1000000,251))
    print("Meter Q6:",count,"fixed rises/falls, odd spans, fractional cell weights, irregular trains OK")


def average(b):
    rng = random.Random(4444)
    for k in (0,1):
        for scale in (10**5,10**6,10**8):
            groups = [[rng.randrange(500,31250) for _ in range(4)],
                      [31804,31805,31805,31805],[31805]*4]
            for group in groups:
                samples = []
                pps = []
                for i,v in enumerate(group):
                    raw = [v]*2047
                    if group[0] < 31800:
                        raw = [v+rng.randrange(64) for _ in raw]
                    _,values,hz = meter(b,raw,k=k,scale=scale,avg=1,offset=i)
                    assert b.r(METER+128*k+120,"B") == (i+1)%4
                    samples.extend(raw)
                    pps.append(max(raw)-min(raw))
                expect = integral(samples,scale,251)[:3] + (sum(pps)*scale/16128000000,)
                assert hz == 0
                close(values,expect)
    print("Meter AVG4: both signs, equal record weights, one-code shift and exact DC OK")


def sines(b):
    results = []
    for period in (8.25,10.1,13.07,15.95,19.5,23.08,31.25,37.39,53.01,100.2,207.7,500.3):
        for n in (int(period*8.6), int(period*17.27)):
            for phase in range(13):
                q = [19088+round(8064*math.sin(math.tau*(i/period+phase/13))) for i in range(n)]
                state,(dc,rms,ac,vpp),hz = meter(b,q,rate=475000000,k=phase%2)
                assert state == 1 and vpp == (max(q)-min(q))*(1/4032)
                errors = abs(dc-.75), abs(rms-math.sqrt(2+.75**2)), abs(ac-math.sqrt(2)), abs(hz*period/475e6-1)
                results.append(errors)
    worst = tuple(map(max, zip(*results)))
    assert all(v < limit for v,limit in zip(worst,(.0022,.0015,.001,.00028))), worst
    print("Meter analytic sine:",len(results),"cases. Max errors DC, total RMS, AC [V] and F [relative]",
          *(f"{v:.6g}" for v in worst))


def intervals(q):
    """Enumerate both polarities of clean archived steps without ARM hysteresis."""
    level = min(q)+max(q)
    for sign in (-1,1):
        times = []
        for i in range(1,len(q)):
            left,right = sign*(2*q[i-1]-level),sign*(2*q[i]-level)
            if left < 0 <= right:
                t = Fraction(-left,right-left)
                times.append((i-1)*65536+math.floor(t*65536 + Fraction(1,2)))
        if len(times) >= 2:
            yield len(times)-1,times[0],times[-1]


def recorded_pair(b,row):
    errors = []
    rate = round(row["rate"]*1000)/1000
    for k,suffix in enumerate(("1","2")):
        raw = row["ch"+suffix]
        scale = round(row["scale"+suffix]*4032e6)
        zero = row["zero"+suffix]//64
        assert row["zero"+suffix] == zero*64 and 2 <= len(raw) <= 47504
        assert math.isclose(row["scale"+suffix],scale/4032e6,rel_tol=1e-14)
        state,values,hz = meter(b,raw,scale=scale,zero=zero,k=k,rate=rate)
        assert state == 1
        errors.append(abs(hz/row["hz"]-1)*1e6)
        candidates = [integral(raw,scale,zero,t0,t1) for n,t0,t1 in intervals(raw)
                      if math.isclose(hz,rate*n*65536/(t1-t0),rel_tol=1e-14)]
        assert any(all(math.isclose(a,r,rel_tol=5e-14,abs_tol=3e-12)
                       for a,r in zip(values,target)) for target in candidates), (hz,values,candidates)
    return errors


def archives(b):
    groups = {"raw":[],"boxcar":[]}
    for path in sorted((ROOT/"build/t9").glob("t9?-pulse-*/sweep-pairs.gz")):
        with gzip.open(path,"rt",encoding="utf-8") as stream:
            for line in stream:
                row = json.loads(line)
                groups["raw" if row["boxcar"] == 1 else "boxcar"].extend(recorded_pair(b,row))
    assert any(groups.values()), "Missing optional captures in build/t9/"
    for name,errors in groups.items():
        if errors:
            assert max(errors)<300
            print(f"Archived PWM ({name}): {len(errors)//2} pairs, frequency vs nominal, "
                  f"median {statistics.median(errors):.3f}, maximum {max(errors):.3f} ppm")


def main():
    image = OUT.read_bytes()
    assert sha(image) == PLUS_SHA
    b = Precision(image,27,(7,7),prior=(0,0))
    levels(b)
    calibration(Precision(image,27,(7,7),prior=(0,0)))
    code_limits(b)
    confidence_limits(b)
    confidence(b)
    limited_periods(b)
    step_signals(b)
    average(b)
    sines(b)
    if "--archives" in sys.argv:
        archives(b)


if __name__ == "__main__":
    main()
