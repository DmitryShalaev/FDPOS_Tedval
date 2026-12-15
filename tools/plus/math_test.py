"""Compare the native Math projection with the twelve measurement fields."""

import math
import struct

from plus.armtest import DATA, SYS
from plus.lab import Rig
from plus.paths import ORIG, OUT


def zoom(image, patched):
    m = Rig(image)
    for off, fmt, val in (
        (8, "H", 951), (12, "H", 475), (0x1C, "H", 95), (0x20, "H", 63),
        (0x1C0, "I", 64), (0x454, "I", 400), (0x38C, "I", 199),
        (0x3C, "B", 1), (0x3E, "B", 1), (0x102, "B", 0),
        (0x530, "Q", 19_000_000_000), (0x590, "Q", 5000),
    ):
        m.w(SYS + off, fmt, val)
    m.w(0x40076F30, "IIIII", 1_000_000, 1_000_000, 250, 0, 0)
    m.w(0x4001D316, "B", 0)
    m.w(DATA + 198 * 2, "HHHH", 7936, 16000, 24064, 24064)
    columns = []

    def plot(_, x, low, high, context):
        assert low == high
        columns.append(low if low < 2**31 else low - 2**32)

    def measure(delay=0):
        m.w(SYS + 0x570, "q", delay)
        m.run(0x18DE8, 0x43200100)
        return struct.unpack("<12q", m.mem.mem_read(0x43200100, 96))

    m.stub(0x6DEB0, plot)
    m.run(0x76E80, 0x43200000)
    assert len(columns) == 950 and columns[0] == -60 and columns[-1] == 60
    result = measure()
    if patched:
        # A linear ramp over the 950 visible Q12 column positions.
        a, b = -1956 / 2048 * 1e6, 1959 / 2048 * 1e6
        assert result[:2] == (round(b), round(a))
        assert result[2] == round((a + b) / 2)
        assert result[3] == round(math.sqrt((a*a + a*b + b*b) / 3))
        assert result[4:6] == (956543, 1911621) and not any(result[6:])
        # Exercise both slopes of a local maximum and a negative peak.
        for sign in (-1, 1):
            m.w(DATA + 198 * 2, "HHH", 16000, 16000 + sign * 8064, 16000)
            v = measure()
            assert v[4] == sign * 2_000_000 and v[5] == 956543
            assert 0 < sign * v[2] < v[3] < 2_000_000 and not any(v[6:])
        # A clipped record holds the final word, with no fetch beyond the end.
        m.w(SYS + 0x2C4, "I", 199)
        m.w(SYS + 0x454, "I", 1)
        assert measure() == (2_000_000,) * 5 + (0,) * 7
        m.w(SYS + 0x2C4, "I", 0)
        m.w(SYS + 0x454, "I", 400)
        m.w(DATA + 198 * 2, "HHHH", 7936, 16000, 24064, 24064)
    else:
        assert not any(result)
    # Unchanged endpoints between words and the normal multi-sample path.
    between = measure(-2_500_000)
    assert between[5] == 1911133
    m.w(SYS + 0x590, "Q", 100_000)
    normal = measure()
    assert normal[5] > 0
    return between, normal


if __name__ == "__main__":
    assert zoom(ORIG.read_bytes(), False) == zoom(OUT.read_bytes(), True)
    print("Math STOP: visible ramp 0 -> 1911621 uVpp, DC/RMS, peaks, clipping and normal window OK")
