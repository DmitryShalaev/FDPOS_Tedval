"""Compare T10d with PLUS_FAST_PAIR in an offline Cortex-A7.

Requires the same two verified input images and STM32 GCC 13.3.1 as build-plus.py.
Run python -B tools/firmware-audit-pair.py [--inputs local/plus].
Neither image is written out. All files for the two links are temporary.
"""
import argparse
import random
import runpy
import shutil
import struct
import tempfile
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path

from plus import paths


def build(folder, inputs, fast, *, auto=False, active=False):
    # The test helpers import ELF symbols and paths once per interpreter.
    paths.BUILD = folder / 'obj'
    paths.BUILD.mkdir()
    paths.INPUTS = inputs
    paths.ORIG = inputs / 'FDPOS_Tedval_v0_2_7.iso'
    paths.DONOR = inputs / 'R41.iso'
    if fast or auto or active:
        # Keep the release compiler flags, section sizes and link scripts.
        src = folder / 'src'
        shutil.copytree(paths.SOURCE.parent, src)
        paths.SOURCE = src / 'plus'
        if fast:
            panel = paths.SOURCE / 'panel.c'
            panel.write_bytes(b'#define PLUS_FAST_PAIR 1\n' + panel.read_bytes())
        if auto:
            source = paths.SOURCE / 'autoset.inc'
            source.write_bytes(b'#define PLUS_AUTO_DENSE 1\n' + source.read_bytes())
        if active:
            rows = paths.SOURCE / 'measure_rows.inc'
            rows.write_bytes(b'#define PLUS_ACTIVE_ROWS 1\n' + rows.read_bytes())
    build_plus = runpy.run_path(str(paths.ROOT / 'tools/build-plus.py'))
    from plus import extend, pack
    base = build_plus['read_input'](paths.ORIG, pack.SHA)
    donor = build_plus['read_input'](paths.DONOR, pack.R41_SHA)
    build_plus['compile_modules']()
    image = pack.build(base, (paths.BUILD / 'bode.elf').read_bytes(), donor=donor, verbose=False)
    extend.image_symbols(image)
    if not fast and not auto and not active:
        assert pack.sha(image) == pack.PLUS_SHA and image == paths.CANDIDATE.read_bytes()
    flags = ['PLUS_FAST_PAIR'] if fast else []
    if auto:
        flags.append('PLUS_AUTO_DENSE')
    if active:
        flags.append('PLUS_ACTIVE_ROWS')
    print('+'.join(flags) or 'T10d', pack.sha(image), flush=True)
    return image


def measure(image):
    from plus import compare_test as cmp, raw_module_test as raw
    from plus.armtest import BASE
    from plus.fft_numeric_test import count
    from plus.module_arm import STATE

    samples = {}
    counts = {}
    b = raw.Signals(image)
    b.arm(12)
    b.w(STATE + 28, 'I', 7)  # demand both moments and the cross product
    rng = random.Random(19976)
    # All block tails, both single-halfword prologues and mixed alignment.
    for n in [*range(256, 272), 951, 952, 953, 47504, 51000]:
        rows = [[rng.randint(1, 32191) for _ in range(n)] for _ in range(2)]
        if n == 51000:
            rows = [[32191] * (n - 1) + [1], [1] + [32191] * (n - 1)]
        for shift in ([(0, 0)] if n == 51000 else [(0, 0), (1, 1), (0, 1), (1, 0)]):
            key = f'RAW n={n} align={shift}'
            raw.install(b, rows, shift)
            if n in (952, 47504, 51000):
                counts[key] = count(b, cmp.SYMBOLS['captureInputs'] - BASE, n)
            else:
                cmp.call(b, 'captureInputs', n)
            values = raw.vector(b)
            raw.check(values, raw.reference(b, rows))
            samples[key] = struct.pack('<15d', *values)

    dual = cmp.Signals(image)
    dual.w(STATE, 'I', cmp.MASK)
    cmp.tones(dual)
    cmp.pulses(dual)
    cmp.guard_cases(dual)
    for n, period in [(952, 96), (23752, 14), (23752, 47), (23752, 48),
                      (23752, 96), (23752, 475), (51000, 2500)]:
        key = f'CH2/CH1 n={n} period={period}'
        assert cmp.feed(dual, cmp.sine(n, period, .17), 1e6)[0] == cmp.OK
        counts[key] = count(dual, cmp.SYMBOLS['firstBank'] - BASE)
        _, status, gain, delay, phase = cmp.result(dual)
        assert status == cmp.OK
        samples[key] = struct.pack('<3d', gain, delay, phase)
    return samples, counts


def audit(inputs, fast):
    work = paths.ROOT / 'build/audit-fw'
    work.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        image = build(Path(tmp), inputs, fast)
        return measure(image)


def main():
    if not __debug__:
        raise SystemExit('Run without -O so that numerical checks are active.')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inputs', type=Path, default=paths.INPUTS)
    args = parser.parse_args()
    # Separate imports are required because relocating .aux changes the map.
    with ProcessPoolExecutor(max_workers=1, mp_context=get_context('spawn'),
                             max_tasks_per_child=1) as pool:
        old, before = pool.submit(audit, args.inputs.resolve(), False).result()
        new, after = pool.submit(audit, args.inputs.resolve(), True).result()
    assert old.keys() == new.keys()
    for key in old:
        assert old[key] == new[key], key
    print(len(old), 'bit-identical sets of results')
    print('Guest instruction counts from executed blocks (not wall-clock times)')
    for key, n in before.items():
        print(f'{key}: {n} -> {after[key]} ({100 * (after[key] / n - 1):+.2f}%)')
        assert after[key] < n, key


if __name__ == '__main__':
    main()
