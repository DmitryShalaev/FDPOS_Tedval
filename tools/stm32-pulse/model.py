"""Exercise the compiled image on a Cortex-M3 model. No peripheral transport."""
import hashlib
import math
import random
import struct
import unittest
from unittest.mock import patch
import zlib

import stim
import verify_capture as verify
from test_stim import Arm, CRL, DMA, TIM2, TIM3, RCC, BOX, BUFFER

FIX = stim.BUILD / "fixtures"
SCHEMES = {
    # (profile index, HSE clocks per transfer, transfers per DMA cycle)
    "uart": (29, 80, 64),
    "spi": (30, 40, 176),
    "i2c-pattern": (31, 40, 205),
    "marker": (32, 400, 320)
}


def select(a, i):
    req = stim.TAG | ((a.r(BOX+8) + 256) & 0xffff00) | i
    result = a.send(req)
    assert result[:4] == (stim.MAGIC, req, req, 8000000)
    return result[4:]


def waveform(a, name):
    """Model circular DMA from what the running ARM program actually wrote."""
    index, clocks, size = SCHEMES[name]
    assert stim.PROFILES[index] == name
    assert select(a, index) == (0, 1, clocks, size)
    assert a.r(CRL) == 0x44444422 and a.r(TIM3) == 0
    assert a.r(RCC + 0x14) & 1 and a.r(TIM2 + 0x0c) == 256
    assert (a.r(TIM2), a.r(TIM2+0x28), a.r(TIM2+0x2c)) == (1, 0, clocks-1)
    ccr, count, peripheral, memory = struct.unpack("<4I", a.cpu.mem_read(DMA+28, 16))
    assert count == a.started[-1] == size and peripheral == 0x40010810 and memory == BUFFER
    assert ccr & 1 and (ccr >> 4) & 15 == 11   # DIR, CIRC, no PINC, MINC
    assert (ccr >> 8) & 15 == 10 and not (ccr & 0x400e)  # 32-bit, no IRQ/MEM2MEM
    pins = 0xa5a4 | a.pins     # unrelated outputs are deliberately mixed
    states = []
    for j in range(2*count):
        mask = a.r(memory + 4*(j % count))
        assert not mask & ~0x30003 and ((mask >> 16) ^ (mask & 3)) == 3
        pins = (pins | (mask & 0xffff)) & ~(mask >> 16)
        assert pins & ~3 == 0xa5a4
        states.append(pins & 3)
    assert states[:count] == states[count:] and a.pins == states[-1]
    return clocks / 8, states[:count]


class Bus(unittest.TestCase):
    def test_idle_pwm_and_direct_profile_changes(self):
        a = Arm()
        for name in SCHEMES:
            for other in SCHEMES:
                waveform(a, name)
                waveform(a, other)
                self.assertEqual(select(a, 3), (0, 1, 8000, 4000 | 4000 << 16))
                self.assertEqual((a.r(DMA+28), a.r(TIM2+12), a.r(CRL)), (0, 0, 0x44444499))
                waveform(a, name)
                self.assertEqual(select(a, 0), (0, 0, 0, 0))
                self.assertEqual((a.r(DMA+28), a.r(TIM2+12), a.r(TIM2), a.pins), (0, 0, 0, 0))

    def test_malformed_commands_and_dma_error(self):
        a = Arm()
        waveform(a, "marker")
        self.assertEqual(select(a, len(stim.PROFILES))[0], 7)
        self.assertEqual((a.r(DMA+28), a.r(TIM2), a.pins), (0, 0, 0))
        waveform(a, "spi")
        a.w(DMA, 0x80)
        self.assertEqual(a.send(a.r(BOX+8))[4], 8)
        self.assertEqual((a.r(DMA+28), a.r(TIM2), a.pins, a.r(DMA)), (0, 0, 0, 0))
        self.assertEqual(select(a, 0), (0, 0, 0, 0))

    def test_channel_in_use(self):
        for enable, mask, reg, bit in ((0x14, 1, DMA+28, 1),
                                       (0x18, 1<<11, 0x40012c0c, 1<<9),
                                       (0x18, 1<<12, 0x40013004, 1),
                                       (0x1c, 1<<18, 0x40004814, 1<<7)):
            a = Arm()
            a.w(RCC+enable, a.r(RCC+enable) | mask)
            a.w(reg, bit)
            self.assertEqual(select(a, 30)[0], 8)
            self.assertEqual((a.r(TIM2), a.pins), (0, 0))
            self.assertEqual(a.r(reg), bit)
            self.assertEqual(select(a, 0)[0], 0)

    def test_pls3_refused_before_any_host_write(self):
        # Bypass the hardware constructor entirely and fail on any CLI call.
        source = object.__new__(stim.Source)
        with patch.object(stim, "cli", side_effect=AssertionError("transport forbidden")), \
                patch.object(source, "read", return_value=(0x33534c50, 0)):
            for name in SCHEMES:
                with self.assertRaisesRegex(RuntimeError, "updated SRAM"):
                    source.select(name)

    def test_known_octets(self):
        a = Arm()
        us, words = waveform(a, "uart")
        self.assertEqual(640, us*len(words))
        self.assertEqual([j for j, v in enumerate(words) if v & 1], list(range(14, 24)))
        tx = [(x >> 1) for x in words]
        self.assertEqual(tx[:14], [1]*14)
        for start, val in zip(range(14, 64, 10), (85, 166, 0, 255, 57)):
            self.assertEqual((tx[start], tx[start+9]), (0, 1))
            self.assertEqual(int("".join(map(str, tx[start+1:start+9][::-1])), 2), val)
        us, words = waveform(a, "spi")
        self.assertEqual(880, us*len(words))
        bits = [x >> 1 for j, x in enumerate(words) if x & 1 and not words[j-1] & 1]
        self.assertEqual("".join(map(str, bits)), f"{0x963da500ff:040b}")
        us, words = waveform(a, "i2c-pattern")
        self.assertEqual(1025, us*len(words))
        control, bits = [], []
        for j, state in enumerate(words):
            prev = words[j-1]
            self.assertNotEqual(state ^ prev, 3)
            if state & prev & 1 and (state ^ prev) & 2:
                control.append((j, state))
            if state & 1 and not (prev & 1) and state == words[(j+1) % len(words)]:
                bits.append(state >> 1)
        self.assertEqual(control, [(16, 1), (92, 1), (204, 3)])
        self.assertEqual("".join(map(str, bits)), "101001000000110010101001010100101100001111011")
        us, words = waveform(a, "marker")
        self.assertEqual(16000, us*len(words))
        for j in range(16):
            state = words[20*j:20*j+20]
            self.assertEqual(sum(v & 1 for v in state), 10)
            self.assertEqual([k for k, v in enumerate(state) if v & 2], list(range(2, 3+j)))


def timer_pair(a, rate, count):
    """Steady-state ideal pin levels from actual TIM2 registers, after UG.
    No GPIO delay, analogue transfer or ADC aperture is modelled here."""
    divider = a.r(TIM2 + 0x28) + 1
    wraps = a.r(TIM2 + 0x2c) + 1
    compare = (a.r(TIM2 + 0x34), a.r(TIM2 + 0x38))
    ccer = a.r(TIM2 + 0x20)
    modes = a.r(TIM2 + 0x18)
    assert a.r(TIM2) == 1 and ccer & 0x11 == 0x11
    channels = [[], []]
    for j in range(count):
        t = j * 8000000 // (rate * divider)
        for k, cc in enumerate(compare):
            mode = (modes >> (8*k+4)) & 7
            if mode == 3:  # Toggle once at CCR, every wrap
                level = ((t-cc) // wraps) % 2 == 0
            else:
                assert mode == 6 and (modes >> (8*k+3)) & 1
                level = t % wraps < cc
            inverted = bool(ccer & (2 << (4*k)))
            channels[k].append(21000 if level != inverted else 9000)
    return channels


class Timers(unittest.TestCase):
    def test_compare_profiles_against_capture_oracle(self):
        a = Arm()
        for index, name in ((17, "1m"), (33, "1m-toggle"), (34, "1m-inv1"),
                            (35, "1m-inv2"), (38, "10"), (39, "500k"),
                            (40, "1m-3-5"), (41, "1m-5-3")):
            with self.subTest(name=name):
                waveform(a, "marker")
                self.assertEqual(stim.PROFILES[index], name)
                self.assertEqual(select(a, index)[0], 0)
                self.assertEqual((a.r(DMA+28), a.r(TIM2+12), a.r(TIM3), a.r(CRL)),
                                 (0, 0, 0, 0x44444499))
                audit = verify.Audit(name)
                # Include non-integral ratios of ADC to timer clock.
                for rate in ((10000,) if index == 38 else (380000000, 950000000)):
                    channels = timer_pair(a, rate, 10000)
                    audit.raw(name, rate, channels, [1, 1], [0, 0])
                result = audit.report()
                self.assertEqual(result["code"], 0, result["errors"] or result["incomplete"])
                self.assertEqual(select(a, 0), (0, 0, 0, 0))
                self.assertEqual((a.r(TIM2), a.r(TIM3), a.pins), (0, 0, 0))

    def test_ten_hz_mixed_requires_two_scales(self):
        a = Arm()
        for index, name, slow in ((36, "10-1m", 0), (37, "1m-10", 1)):
            self.assertEqual(stim.PROFILES[index], name)
            waveform(a, "spi")
            self.assertEqual(select(a, index)[0], 0)
            self.assertEqual((a.r(DMA+28), a.r(TIM3)), (0, 1))
            divider = a.r(TIM3+0x28) + 1
            wrap = a.r(TIM3+0x2c) + 1
            # At 1 kS/s the actual emulated polling loop controls the slow
            # output. At 380 MS/s this short interval has no slow transition.
            for rate, n, measured in ((1000, 600, slow), (380000000, 4752, 1-slow)):
                channels = timer_pair(a, rate, n)
                if measured == slow:
                    for j in range(n):
                        a.w(TIM3+0x24, j*8000000 // (rate * divider) % wrap)
                        a.send(a.r(BOX+8))
                        channels[slow][j] = 21000 if a.pins & (1 << slow) else 9000
                audit = verify.Audit(name)
                row = audit.raw(name, rate, channels, [1, 1], [0, 0])
                self.assertFalse(row["errors"])
                self.assertAlmostEqual(row["channels"][measured]["hz"], 10 if measured == slow else 1e6)
                self.assertIsNone(row["channels"][1-measured])
                self.assertNotIn("rising", row)
                self.assertEqual(audit.report()["code"], 2)
            self.assertEqual(select(a, 0), (0, 0, 0, 0))
            self.assertEqual((a.r(TIM2), a.r(TIM3), a.pins), (0, 0, 0))


def pair(states, step, rate, count, seed, offset):
    """Independent sampling, uncertain initial phase, common data-clock error,
    ±1 HCLK of modelled transfer jitter and finite transitions. NOT a bound
    on the actual DMA arbitration latency, oscillator error or GPIO slew."""
    rng = random.Random(seed)
    jitter = [rng.choice((-.125, 0, .125)) for _ in range(4096)]
    channels = [[], []]
    for j in range(count):
        t = offset + j*1e6/rate * 1.00014
        slot = math.floor((t+.125) / step)
        edge = step*slot + jitter[slot % len(jitter)]
        v0, v1 = states[(slot-1) % len(states)], states[slot % len(states)]
        for k, zero in enumerate((154, 128)):
            rise = min(1., max(0., (t-edge-.03*k)/.32))
            v = ((v0>>k) & 1)*(1-rise) + ((v1>>k) & 1)*rise
            code = 64*zero + (13306-120*k)*v + rng.uniform(-45, 45)
            channels[k].append(round(code))
    return channels


def descriptor(index, waves):
    """Pack the selected CH1 edge evidence directly from sampled levels."""
    a, b = waves
    mid = (max(a)+min(a)+1)//2
    edges = []
    for k in range(1, len(a)):
        x, y = a[k-1]-mid, a[k]-mid
        if x < 0 <= y or x > 0 >= y:
            q = math.floor(65536*x/(x-y) + .5)
            edges.append(((k-1)*65536 + q, y > x))
    widths = [(v[0]-u[0], u[0], u[1]) for u, v in zip(edges, edges[1:])]
    width, pos, up = min(widths)
    high = min(x for x, _, sign in widths if sign)
    low = min(x for x, _, sign in widths if not sign)
    centre = pos//65536 + (64 if width >= 248*65536 else width//131072)
    start = min(len(a)-256, max(0, centre-128))
    info = struct.pack("<8H3I2H", index, 3 + up*64, min(a), min(b), max(a), max(b),
                       len(widths), 0, high, low, pos, start, mid)
    window = b"".join(struct.pack("<256H", *row[start:start+256]) for row in waves)
    return info, window, high, low, len(widths)


def archive(name, step, states):
    """Synthetic FSE2, populated independently from the JavaScript archive reader."""
    rate = 2375000 if name == "marker" else 4750000
    n, banks = 23752, 4
    seq, frame = 11, 35
    offsets = ((2.31, 5118.62, 10249.07, 14631.87) if name == "marker" else
               (2.31, 118.62, 249.07, 631.87))
    head, windows, deep = bytearray(1056), bytearray(), bytearray()
    head[:4], head[16:20], head[160:164] = b"FSE2", b"DME1", b"DSE1"
    struct.pack_into("<I", head, 12, 1)  # mandatory synthetic marker
    struct.pack_into("<5I", head, 164, seq, frame, 100, 1, 1)
    struct.pack_into("<QQIIIiiHH8BII", head, 184, 1000*rate, int(2375e12/rate),
                     n, 1000000, 1000000, 154, 128, 63, 64, 1, 0, 3, 7,
                     banks, banks, banks, 0, 15, 15)
    high, low, pulses = [], [], 0
    for i, offset in enumerate(offsets):
        waves = pair(states, step, rate, n, 910+i, offset)
        info, window, hi, lo, intervals = descriptor(i, waves)
        head[288+i*32:320+i*32] = info
        windows.extend(struct.pack("<4sIIHH", b"DTR1", seq, frame, i, 256) + info + window)
        deep.extend(b"".join(struct.pack(f"<{n}H", *row) for row in waves))
        high.append(hi)
        low.append(lo)
        pulses += intervals
    head[231] = min(range(banks), key=lambda k: min(high[k], low[k]))
    struct.pack_into("<8I", head, 240, pulses, 0, min(high), min(low), 0, 0, 1, 0)
    struct.pack_into("<BBH", head, 284, 255, 0, 6140)
    data = head + windows + deep
    struct.pack_into("<2I", data, 4, len(data), zlib.crc32(data[12:]))
    return data


def main():
    if not __debug__:
        raise SystemExit("use normal Python with assertions enabled")
    suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromTestCase(cls) for cls in (Bus, Timers))
    results = unittest.TextTestRunner(verbosity=2).run(suite)
    if not results.wasSuccessful():
        raise SystemExit(1)
    print("image", len(stim.BIN.read_bytes()), hashlib.sha256(stim.BIN.read_bytes()).hexdigest())
    FIX.mkdir(exist_ok=True)
    a = Arm()
    for name in SCHEMES:
        step, states = waveform(a, name)
        (FIX / f"{name}.fse").write_bytes(archive(name, step, states))
        # Deliberately wrong data, valid CRC and valid physical metadata.
        # Flip one UART bit, one MOSI bit, the final ACK or a width code.
        if name == "uart":
            states[15] ^= 2
        elif name == "spi":
            for j in range(16, 20):
                states[j] ^= 2
        elif name == "i2c-pattern":
            for j in range(198, 202):
                states[j] ^= 2
        else:
            for frame in (2, 10):
                states[20*frame + 2 + frame] ^= 2
        (FIX / f"{name}-bad.fse").write_bytes(archive(name, step, states))
        print(f"{name} {len(states)} steps @ {step:g} us, period {step*len(states):g} us")
    assert select(a, 0) == (0, 0, 0, 0)


if __name__ == "__main__":
    main()
