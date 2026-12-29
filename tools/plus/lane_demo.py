"""Generate sine fixtures through T10 RAW8, CSI, calibration and EP0."""
import argparse
import base64
import math
import struct
import zlib

from plus.csi_test import Analog, lanes, CAL, SYS, OUT, example
from plus.deep_test import deep_archive
from plus.events_test import FRAME, CLOCK
from plus.paths import ROOT

# Assigned by CSI selector, not by position in the interleave.
TIME_PS = (-28, 12, 8, 24, 4, -18, 30, -32)
OFFSET = (-.8, .2, .5, -.2, .65, -.55, .4, -.2)
GAIN = (.990, 1.005, 1.008, .997, 1.012, .994, .998, .996)
HZ = 37_191_000


class Tone(Analog):
    def __init__(self, img, mask, normalized=False):
        super().__init__(img, example("glitch"))
        self.w(FRAME, "I", 186)
        self.w(CLOCK, "I", 7240)
        self.w(CAL, "16i", *([4096]*8 + [0]*8))
        for k in (0, 1):
            self.w(SYS+0x1C4+k*80+28, "I", 2000)
        self.fs = 475e6 if mask == 3 else 950e6
        self.normalized = normalized
        self.signals = {}

    def payload(self, i, record, n):
        k = int(i >= 4) if self.mask == 3 else int(self.mask == 2)
        order = lanes(self.tb, self.mask, k)
        j = order.index(i)
        position = j - 100*len(order)
        if self.normalized:
            # Keep the error in units of sample spacing so that it remains
            # observable after 8-bit quantization even on the slowest sweep.
            self.fs = self.r(SYS+0x538, "Q")/1000
            rate = math.tau*HZ/950e6*len(order)
            angle = .671*record + .3 - 1.31*k + math.tau*HZ*(position/950e6 + TIME_PS[i]*1e-12)
        else:
            angle = .671*record + .3 - 1.31*k + math.tau*HZ*(position/self.fs + TIME_PS[i]*1e-12)
            rate = math.tau*HZ*len(order)/self.fs
        data = bytes(round(145 + OFFSET[i] + (74-16*k)*GAIN[i]*math.sin(angle + x*rate)) for x in range(n))
        self.signals[i] = data
        return data

    def raw(self, *_):
        pair = [[], []]
        for k in (0, 1):
            if self.mask & (1 << k):
                order = lanes(self.tb, self.mask, k)
                samples = zip(*(self.signals[i][100:-100] for i in order))
                pair[k] = [128*(x-20) for group in samples for x in group]
                assert len(pair[k]) == self.r(SYS+0x2B0, "I")
        self.source.append(pair)


def sine(img, mask, tb, normalized=False):
    b = Tone(img, mask, normalized)
    b.run_test(tb, mask, 0)
    h = b.header()
    assert h[66] == mask and h[69] == len(b.source)
    assert b.fs == struct.unpack_from("<Q", h, 24)[0]/1000
    return deep_archive(b)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--matrix", action="store_true")
    args = parser.parse_args()
    output = ROOT / "build/t10/lanes"
    output.mkdir(parents=True, exist_ok=True)
    for k in (1, 2, 3):
        data = sine(OUT.read_bytes(), k, 19)
        (output / f"arm-sine-{k}.fse").write_bytes(data)
        print(k, len(data), "bytes")
        if args.demo and k == 1:
            encoded = base64.b64encode(zlib.compress(data, 9)).decode("ascii")
            (ROOT / "web/fpga-sine-demo.mjs").write_text(
                "// Synthetic RAW8 on ARM. Recreate with plus.lane_demo --demo.\n"
                'export const sineExample = "' + encoded + '";\n', encoding="utf-8", newline="\n")
    if args.matrix:
        image = OUT.read_bytes()
        for tb in range(12, 29):
            for k in (1, 2, 3):
                data = sine(image, k, tb, True)
                (output / f"normalized-{tb}-{k}.fse").write_bytes(data)
            print("TB", tb, "RAW8, single x2 and dual")
