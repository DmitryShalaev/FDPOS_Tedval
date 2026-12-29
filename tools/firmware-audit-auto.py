"""Exercise the T10d AUTO entry point and the optional PLUS_AUTO_DENSE on ARM.

python -B tools/firmware-audit-auto.py [--inputs local/plus] [--fast-pair]
Uses the two verified build-plus images, STM32 GCC 13.3.1, Unicorn and NumPy.
Only temporary build products are created. No device or USB access.
"""
import argparse
import random
import runpy
import tempfile
from pathlib import Path

import numpy as np
from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R4, UC_ARM_REG_R6, UC_ARM_REG_SP

from plus import paths


def boundaries(image, dense):
    from plus.armtest import BASE, SP, SYS, Machine
    from plus.autoset_priority_test import boundary

    boundary(image)  # all original 8:1 and 64-bit tests
    machine = Machine(image)
    rng = random.Random(1601)
    n = 23752
    edge = n // 4 + 6
    cases = [(n, 100000, vpp, 0, 19971802, mine, other)
             for vpp in (399999, 400000, 799999, 800000)
             for mine in (0, 1) for other in (5, 6, edge, edge+1)]
    for _ in range(1000):
        n = rng.randint(120, 51000)
        small = rng.randint(1, 2000000)
        big = rng.randint(1, 10) * small + rng.randint(-1, 1)
        cases.append((n, small + rng.choice((0, 0, 0, 1 << 32)),
                      big + rng.choice((0, 0, 0, 1 << 32)),
                      rng.choice((0, 0, 0, 0, 16, 1 << 32)),
                      rng.choice((0, 17, 1 << 32, 1 << 33)),
                      rng.choice((0, 0, 1, rng.randrange(n))), rng.randrange(n)))
    for selected in (0, 1):
        for n, a, b, p, q, ca, cb in cases:
            use_dense = dense and ca == 0 and 4 * (cb - 6) > n
            choose = (not p and q and cb >= 6 and a < 2**32 and b < 2**32
                      and b >= (4 if use_dense else 8) * a)
            machine.w(SYS + 0x27C, 'B', selected)
            machine.w(SYS + 0x2B0, 'I', n)
            for k, volts, period, crossings in ((selected, a, p, ca), (1-selected, b, q, cb)):
                machine.w(SYS + 0x910 + 96*k, 'Q', volts)
                machine.w(SYS + 0x920 + 96*k, 'Q', period)
                machine.w(SYS + 0xB38 + 28*k, 'I', crossings)
            machine.w(SP + 4, 'I', SYS + 0xB28 + 28*selected)
            machine.w(SP + 24, 'I', 1)
            machine.w(SP + 48, 'I', 1)
            cpu = machine.m
            cpu.reg_write(UC_ARM_REG_R4, SYS)
            cpu.reg_write(UC_ARM_REG_R6, 1)
            cpu.reg_write(UC_ARM_REG_SP, SP)
            cpu.emu_start(BASE + 0x4CD4C, BASE + 0x4CD80, count=64)
            assert cpu.reg_read(UC_ARM_REG_PC) == BASE + 0x4CD80
            assert cpu.reg_read(UC_ARM_REG_SP) == SP
            expected = 1-selected if choose else selected
            assert machine.r(SYS + 0x27C, 'B') == expected, (selected, n, a, b, p, q, ca, cb)
            assert machine.r(SP + 4, 'I') == SYS + 0xB28 + 28*expected
            assert machine.r(SP + 24, 'I') == machine.r(SP + 48, 'I') == 1
    print('AUTO:', 2 * len(cases), 'independent boundary and randomized decisions passed')


def mixed(before, after):
    from plus.armtest import BASE, SYS
    from plus.autoset_source_test import Source
    from plus.meter_trigger_test import TriggerMeter

    class Mixed(Source):
        def __init__(self, image, selected, signal):
            self.selected, self.signal = selected, signal
            super().__init__(image, (1, 1), selected, (0, 0), 0)
            for pc in (0x4CD28, 0x4CE20):
                self.m.hook_add(UC_HOOK_CODE, self.reading, begin=BASE+pc, end=BASE+pc)

        def reading(self, cpu, pc, *_):
            fast = 1 - self.selected
            self.rate = self.r(SYS + 0x530, 'Q') / 1000
            self.hz = self.r(SYS + 0x918 + 96*fast, 'Q') / 1000
            if pc == BASE + 0x4CD28:
                self.inputs = tuple((self.r(SYS + 0x910 + 96*k, 'Q'),
                                     self.r(SYS + 0x920 + 96*k, 'Q'),
                                     self.r(SYS + 0xB38 + 28*k, 'I'))
                                    for k in (self.selected, fast))

        def adc(self, *args):
            TriggerMeter.adc(self, *args)
            n = self.r(SYS + 0x2B0, 'I')
            rate = self.r(SYS + 0x530, 'Q') / 1000
            # 1 MHz with a 70 ppm relative clock error. Recalculate both
            # waveforms at every native gain, zero and timebase change.
            t = np.arange(n) / rate * 1.00007
            rng = np.random.default_rng(8411 + self.records)
            phase = (t * 1e6 + .155) % 1
            sign = np.where(phase < .5, 1., -1.)
            pickup = sign * np.exp(-(phase % .5) / .004)
            fast = 1.635 + 1.635*sign + .535*pickup
            if self.signal == '50Hz':
                slow = np.where((t*50 + .234) % 1 < .5, 3.27, 0.)
            elif self.signal == 'pickup':
                slow = .275*pickup
            else:
                dc = 3.24 if self.signal == 'high' else 0
                slow = dc + rng.normal(0, .072, n)
            for k, row in ((self.selected, slow), (1-self.selected, fast)):
                zero = self.r(SYS + 0x60 + 192*k, 'i') * 64
                gain = self.r(SYS + 0x50 + 192*k, 'Q')
                volts = row + rng.normal(0, .004, n)
                codes = np.rint(zero + volts * (63 * 64 * 1e6 / gain))
                samples = np.clip(codes, 0, 501 * 64).astype('<u2')
                self.m.mem_write(self.r(SYS + 0x7B4 + 4*k, 'I'), samples.tobytes())

    for selected, signal in ((1, 'low'), (0, 'low'), (1, 'high'), (1, 'pickup'), (1, '50Hz')):
        old, new = (Mixed(image, selected, signal) for image in (before, after))
        a, b = old.run_auto(), new.run_auto()
        assert old.inputs == new.inputs and a[:2] == b[:2] and a[2] == selected
        assert old.scored == new.scored == 1
        print(f'AUTO: CH{selected+1} {signal}, Vpp/period/crossings {old.inputs}, '
              f'CH{a[2]+1} TB{a[4]} {old.hz:.3f} Hz -> CH{b[2]+1} TB{b[4]} {new.hz:.3f} Hz',
              flush=True)
        if signal == '50Hz':
            # A real selected slow signal retains the timebase. Its fast
            # companion remains undersampled and cannot be recovered here.
            assert old.inputs[0][1] and a == b and a[4] == 31 and old.trace == new.trace
            continue
        (mine, p, crossings), (other, q, count) = old.inputs
        assert 4*mine <= other < 8*mine and not p and not crossings and q and count > 6000
        if signal != 'pickup':
            assert a[4] == 32 and old.rate == 118750
            alias = abs(1000070 - 8 * old.rate)
            assert abs(old.hz - alias) < 2
        assert b[2] == 1-selected and b[4] == 18 and new.rate == 380000000
        # The first short record has only 2.5 periods. Limit the frequency
        # error to one ADC interval over a pair of cycles.
        assert abs(new.hz - 1000070) <= 1000070**2 / (2 * new.rate)
        assert all(channel == block == 1-selected for channel, block, *_ in new.trace)


def main():
    if not __debug__:
        raise SystemExit('Run without -O so that numerical checks are active.')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inputs', type=Path, default=paths.INPUTS)
    parser.add_argument('--fast-pair', action='store_true')
    args = parser.parse_args()
    helper = Path(__file__).with_name('firmware-audit-pair.py')
    build = runpy.run_path(str(helper))['build']
    work = paths.ROOT / 'build/audit-fw'
    work.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        after = build(Path(tmp), args.inputs.resolve(), args.fast_pair, auto=True)
        from plus import pack
        before = paths.CANDIDATE.read_bytes()
        assert pack.sha(before) == pack.PLUS_SHA
        boundaries(before, False)
        boundaries(after, True)
        mixed(before, after)


if __name__ == '__main__':
    main()
