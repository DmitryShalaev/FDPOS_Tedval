"""Cross-check raw SCOPE.MOD operands with unrounded paired sample vectors.

The reference converts every individual code to volts and uses centred
sums on the host. A separate CSI test reconstructs inputs from the known
eight-lane stimulus without consulting either the raw or the display buffer.
"""
import argparse
import math
import random
import struct
from collections import Counter

from unicorn import UC_HOOK_CODE
from plus.adc_test import DST
from plus.armtest import BASE, SYS
from plus.compare_test import ADC, Signals, SYMBOLS, call, toggle
from plus.events_test import FRAME
from plus.module_arm import STATE, VECTOR
from plus.module_test import agree, example, mod, source
from plus.pack import PLUS_SHA, sha
from plus.paths import OUT

NAMES = ("raw_dc1 raw_rms1 raw_ac1 raw_min1 raw_max1 "
         "raw_dc2 raw_rms2 raw_ac2 raw_min2 raw_max2 "
         "raw_product raw_cov raw_corr raw_samples raw_latched").split()


def read(b):
    return mod.decode_report(b.request(0x60, 2, 144))


def values(b):
    return [v['value'] for v in read(b)['outputs']]


def check(got, expected):
    agree(expected, got, abs_tol=2e-12, rel_tol=1e-10)


def vector(b):
    call(b, 'moduleInputs', VECTOR)
    raw = struct.unpack('<15d', b.m.mem_read(VECTOR+320, 120))
    return [None if math.isnan(x) else x for x in raw]


def reference(b, rows, latched=1):
    volts = []
    result = []
    n = len(next(v for v in rows if v is not None))
    for k, row in enumerate(rows):
        if row is None or min(row) <= 0 or max(row) >= 503*64:
            volts.append(None)
            result += [None] * 5
            continue
        step = b.r(SYS+0x50+192*k, 'I') / 1e6 / 63
        zero = b.r(SYS+0x60+192*k, 'i')
        v = [(x/64-zero)*step for x in row]
        volts.append(v)
        dc = math.fsum(v)/n
        ac = 0 if min(v) == max(v) else math.sqrt(math.fsum((x-dc)**2 for x in v)/n)
        result += [dc, math.sqrt(math.fsum(x*x for x in v)/n), ac, min(v), max(v)]
    if None in volts:
        result += [None]*3
    else:
        a, c = volts
        product = math.fsum(x*y for x,y in zip(a, c))/n
        cov = math.fsum((x-result[0])*(y-result[5]) for x,y in zip(a, c))/n
        den = result[2]*result[7]
        result += [product, cov, cov/den if den else None]
    return result + [n, latched]


def install(b, rows, shift=(0, 0), scales=(1_000_000, 500_000), zeros=(250, 250)):
    n = len(rows[0])
    pad = min(319, (51000 - n - max(shift))//2)
    raw = n + 2*pad
    b.w(SYS+0x2b0, 'II', n, raw)
    b.w(SYS+0x7bc, 'I', raw)
    b.w(SYS+0x279, 'B', 1)
    for k, row in enumerate(rows):
        start = DST + 102000*k + 2*shift[k]
        b.w(SYS+0x7b4+4*k, 'I', start)
        b.w(SYS+0xb60+40*k, 'II', max(row), min(row))
        b.w(SYS+0x50+192*k, 'Q', scales[k])
        b.w(SYS+0x60+192*k, 'i', zeros[k])
        b.w(start, f'{raw}H', *([0]*pad + row + [32192]*pad))
    return n


def moments(image, extended, profile):
    b = Signals(image, example('power'))
    b.arm(12)
    cases = 0
    rng = random.Random(57031)
    for n in ([256, 257, 952, 953, 47504, 51000] if extended else [257, 952, 51000]):
        mid = [16000]*n
        a = [rng.randrange(1,32192) for _ in range(n)]
        c = [rng.randrange(1,32192) for _ in range(n)]
        pairs = [(mid,mid), (a,c), (a,a), (a,[32192-x for x in a]),
                 ([32190]*(n-1)+[32191], [28000]*(n-1)+[27999]),
                 ([0]+a[1:],c), (a,c[:-1]+[32192])]
        for j, rows in enumerate(pairs):
            shifts = (0,0) if n==51000 else (j&1, (j>>1)&1)
            install(b, rows, shifts, zeros=(0,503) if j==4 else (251,245))
            call(b, 'captureInputs', n)
            check(vector(b), reference(b, rows))
            cases += 1
        if profile and n in (952,47504,51000):
            from plus.fft_numeric_test import count
            for name in ('ripple','power'):
                t = Signals(image, example(name))
                t.arm(12)
                install(t, (a,c))
                print('raw', name, n, 'instructions', count(t, SYMBOLS['captureInputs']-BASE, n))
    print(cases, 'physical Q6 banks, odd origins, signed covariance, zero variance and rails OK')


def offscreen(image):
    b = Signals(image, example('power'))
    b.arm(27)
    # Both traces are entirely within the ADC rails. Only the electrical
    # zeros lie outside the visible graticule, including the setup limits.
    rows = ([2200, 17001, 27000, 17531]*238, [28931, 17001, 10020, 7654]*238)
    for zeros in ((-1, 504), (504, -1), (-32768, 32767), (32767, -32768), (-321, 701)):
        n = install(b, rows, zeros=zeros)
        call(b, 'captureInputs', n)
        check(vector(b), reference(b, rows))
    for k in (0, 1):
        for bad in (-32769, 32768, 0x7fffffff, -0x80000000):
            zeros = [504, -1]
            zeros[k] = bad
            n = install(b, rows, zeros=zeros)
            call(b, 'captureInputs', n)
            expected = list(rows)
            expected[k] = None
            check(vector(b), reference(b, expected))
        for rail in (0, 503*64):
            clipped = [list(v) for v in rows]
            clipped[k][31] = rail
            n = install(b, clipped, zeros=(-200, 816))
            call(b, 'captureInputs', n)
            check(vector(b), reference(b, clipped))
    print("Signed off-screen zeros, both signs, setup limits, invalid words and ADC rails OK")


def vm(image):
    # All fifteen input indexes must reach the VM and USB report in order.
    assert list(mod.INPUTS[40:]) == NAMES
    for start in range(0,len(NAMES),4):
        program = mod.compile_module(source(*NAMES[start:start+4]))
        b = Signals(image, program)
        b.capture(12, flags=[0]+[1]*23)
        expected = reference(b, b.source[0], 0)
        check(values(b), expected[start:start+4])
    b = Signals(image, example('power'))
    calls = Counter()
    for name in ('captureInputs','rawProduct','compareTrain'):
        p = SYMBOLS[name] & ~1
        b.m.hook_add(UC_HOOK_CODE, lambda *_, tag=name: calls.update((tag,)), begin=p, end=p)
    for mode in (False, True):
        if mode:
            toggle(b)
        for enabled in (False, True):
            if enabled:
                from plus.event_stop_test import button
                button(b,188,302)
            for latched in (0,1):
                calls.clear()
                flags = [latched]+[1]*23
                b.capture(12, flags=flags)
                expected = reference(b,b.source[0],latched)
                check(vector(b), expected)
                v, i, p = expected[1], expected[6]*10, expected[10]*10
                check(values(b), [v, i, p, p/(v*i)])
                assert calls['captureInputs']==calls['rawProduct']==1 and bool(calls['compareTrain'])==mode
            if enabled:
                button(b,112,302)
    previous = read(b)
    b.w(SYS+0x3c, 'B', 1)
    b.gate('sample_scope')
    assert read(b)==previous | {'stopped': True}
    assert vector(b) == [None]*15
    b.w(SYS+0x3c, 'B', 0)
    b.capture(12, cancel=True)
    assert read(b)['updates']==previous['updates']
    print('SCM1: 15 raw operands, first forced/triggered bank, compact comparison, event mode and STOP OK')


def csi(image, extended):
    b = ADC(image)
    b.m.mem_write(STATE, bytes(Signals(image,example('power')).m.mem_read(STATE,4096)))
    cases = 0
    for mode in (0,2,1):
        for mask in (1,2,3):
            for tb in ((12,17,22,28,34) if extended else (12,)):
                b.w(SYS+0x3c, 'B', 0)
                b.run_test(tb=tb, mode=mode, mask=mask)
                n, raw = b.sizes
                pair = []
                for k, amplitude in enumerate((48,24)):
                    # The first CH2 bank is delayed 1/6 cycle; subsequent
                    # banks lead by 1/8, so a last-bank substitution fails.
                    samples = [(round(143 + amplitude*math.sin(math.tau*(
                        (j + (raw-n)//2)/96 - k/6)))-20)*128 for j in range(n)]
                    pair.append(samples if (1<<k)&mask else None)
                check(vector(b), reference(b,pair))
                assert read(b)['frame'] == b.r(FRAME, 'I')
                cases += 1
    b.w(SYS+0x3c, 'B', 0)
    b.run_test(tb=12, mode=0)
    for lost in (1,8,77,192):
        before = read(b)
        b.run_test(tb=12, mode=0, drop=lost)
        assert before == read(b)
    b.run_test(tb=12, mode=0)
    assert read(b)['updates'] == before['updates'] + 1
    print(cases, 'real CSI paths with synthetic RAW8, missing inputs, dropped lanes and recovery OK')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--matrix',action='store_true')
    parser.add_argument('--profile',action='store_true')
    args = parser.parse_args()
    image = OUT.read_bytes()
    assert sha(image) == PLUS_SHA
    moments(image, args.matrix, args.profile)
    offscreen(image)
    vm(image)
    csi(image, args.matrix)
