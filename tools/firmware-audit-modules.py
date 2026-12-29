"""Compare every T10d .MOD on a virtual SD card with direct numerical oracles.

Build the verified T10d and run python -B tools/firmware-audit-modules.py.
Optionally pass --captures DIR to replay Q6 in the first physical segment of
each capture.fse (raw-input modules only). No USB or physical SD card access.
"""
import argparse
import json
import math
import random
import statistics
from pathlib import Path

from plus import scope_module
from plus.module_arm import VirtualModule
from plus.module_replay import decode_capture, raw_inputs
from plus.paths import CANDIDATE, ROOT


def samples():
    yield from json.loads((ROOT / 'modules/frames.json').read_text(encoding='utf-8'))
    yield {}
    rng = random.Random(1601)
    for i in range(120):
        # Exercise 45/55 exactly, interrupted state, static and negative DC,
        # vanishing reference, zero load, anti-correlation and independent noise.
        x = (0., 1., -1., 3.2, rng.uniform(-5., 5.))[i % 5]
        ac = 0. if i % 11 == 0 else rng.uniform(.002, 2.)
        y = 0. if i % 13 == 0 else rng.uniform(-3., 3.)
        ac2 = 0. if i % 13 == 0 else rng.uniform(.01, 1.)
        corr = rng.uniform(-.97, .97) if ac and ac2 else None
        cov = (corr or 0.) * ac * ac2
        frame = dict(vpp1=2*ac, vpp2=2*ac2, dc1=x, rms1=math.hypot(x, ac),
                     hz1=(50., 1000., 1e6, 40e6)[i % 4],
                     duty1=(0., 1., 44.99, 45., 50., 55., 55.01, 99., 100.)[i % 9],
                     latched=20, rejected=i % 4, min_high_ns=(39.999, 40., 40.001)[i % 3],
                     violations=int(i % 3 == 0), raw_dc1=x, raw_dc2=y,
                     raw_rms1=math.hypot(x, ac), raw_rms2=math.hypot(y, ac2),
                     raw_ac1=ac, raw_ac2=ac2, raw_min1=x-1.5*ac, raw_max1=x+1.5*ac,
                     raw_product=x*y+cov, raw_corr=corr, raw_cov=cov)
        if i % 7 == 0:
            frame.pop('duty1')
        if i % 17 == 0:
            frame.pop('dc1')
        yield frame


def safe(fn):
    try:
        return fn()
    except (TypeError, ArithmeticError, ValueError):
        return None


def reference(name, f, history):
    get = f.get
    if name == 'gain':
        a, b = get('vpp1'), get('vpp2')
        gain = safe(lambda: 20 * (math.log10(b) - math.log10(a)))
        if gain is not None:
            history.append(gain)
        return a, b, gain, statistics.fmean(history) if gain is not None else None
    if name == 'glitch':
        return tuple(map(get, ('latched', 'rejected', 'min_high_ns', 'violations')))
    if name == 'pwm':
        duty = get('duty1')
        delta = duty-history[-1] if history and duty is not None else None
        if duty is not None:
            history.append(duty)
        count = sum(x < 45 or x > 55 for x in history) if duty is not None else None
        return safe(lambda: get('hz1') / 1000), duty, delta, count
    if name == 'stability':
        dc = get('dc1')
        if dc is None:
            return (None,) * 4
        history.append(dc)
        ac = safe(lambda: 1000 * math.sqrt(max(0, get('rms1')**2 - dc**2)))
        return dc, ac, 1000*statistics.pstdev(history), 1000*(max(history)-min(history))
    x, y = get('raw_dc1'), get('raw_dc2')
    a, b = get('raw_ac1'), get('raw_ac2')
    if name == 'pair':
        cov = get('raw_cov')
        slope = safe(lambda: cov/(a*a))
        residual = safe(lambda: 1000*math.sqrt(max(0, b*b - slope*cov)))
        return get('raw_corr'), slope, safe(lambda: y - slope*x), residual
    if name == 'power':
        u, v, p = get('raw_rms1'), get('raw_rms2'), get('raw_product')
        return u, safe(lambda: v*10), safe(lambda: p*10), safe(lambda: p/(u*v))
    assert name == 'ripple'
    return (x, safe(lambda: a*1000), safe(lambda: 1000*(get('raw_max1')-get('raw_min1'))),
            safe(lambda: 100*a/abs(x)))


def archives(folder):
    """Derive physical expectations by centring voltage samples, independently of integer sums."""
    if not folder:
        return
    import numpy as np
    for path in sorted(folder.rglob('capture.fse')):
        cap = decode_capture(path.read_bytes())
        assert not cap.synthetic
        h = cap.h
        volts = []
        for k, row in enumerate(cap.first):
            if row is None or min(row) == 0 or max(row) >= 32192:
                volts.append(None)
            else:
                scale = (h.gain1, h.gain2)[k] / 1e6 / h.ydiv
                volts.append((np.asarray(row)/h.unit - (h.zero1, h.zero2)[k]) * scale)
        a, b = volts
        output = {}
        if a is not None:
            ac = np.std(a)
            output['ripple'] = (a.mean(), 1000*ac, 1000*np.ptp(a),
                                100*ac/abs(a.mean()) if a.mean() else None)
        if a is not None and b is not None:
            u, i = np.sqrt(np.mean(a*a)), 10*np.sqrt(np.mean(b*b))
            p = 10*np.mean(a*b)
            output['power'] = u, i, p, p/(u*i) if u*i else None
            if np.ptp(a) and np.ptp(b):
                slope, offset = np.linalg.lstsq(np.column_stack((a, np.ones_like(a))), b, rcond=None)[0]
                residual = 1000*np.sqrt(np.mean((b - offset - slope*a)**2))
                output['pair'] = np.corrcoef(a, b)[0, 1], slope, offset, residual
        yield path, raw_inputs(h, cap.first), output


def main():
    if not __debug__:
        raise SystemExit('Run without -O so that numerical checks are active.')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--captures', type=Path)
    folder = parser.parse_args().captures
    frames = list(samples())
    records = list(archives(folder))
    if folder:
        assert records, 'No capture.fse under the specified path'
    names = set()
    for path in sorted((CANDIDATE.parent / 'modules').glob('*.MOD')):
        name = 'stability' if path.stem == 'STABLE' else path.stem.lower()
        names.add(name)
        source = scope_module.read_source(ROOT / 'modules' / (name + '.json'))
        data = path.read_bytes()
        assert scope_module.compile_module(source) == data
        arm = VirtualModule(data)
        history, errors = [], []

        def check(inputs, expected, label):
            found = arm.frame(inputs)
            assert len(found) == len(expected) == 4
            for v, ref in zip(found, expected):
                if ref is None:
                    assert v is None, (label, found, expected)
                else:
                    assert v is not None and math.isclose(v, ref, rel_tol=1e-10, abs_tol=1e-8), (
                        label, found, expected)
                    errors.append(abs(v-ref))

        for i, frame in enumerate(frames):
            check(frame, reference(name, frame, history), (path.name, i))
        additional = 0
        for filename, frame, values in records:
            if name in values:
                check(frame, values[name], filename)
                additional += 1
        print(f'{path.name} identical binary, {len(frames)} vectors + {additional} FSE2, '
              f'{len(errors)} numeric results, max absolute error {max(errors):.4g}')
    assert names == {'stability', 'gain', 'glitch', 'pair', 'power', 'pwm', 'ripple'}


if __name__ == '__main__':
    main()
