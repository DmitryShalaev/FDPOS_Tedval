"""Synthetic switching transient passed through ARM RAW8, CSI and USB EP0.

Run with PYTHONPATH=tools;local/plus/pylib, python -B -m plus.step_demo --demo.
This is a numerical input to the emulator, not a physical board measurement.
"""
import argparse
import base64
import math
import struct
import zlib

from plus.csi_test import lanes
from plus.deep_test import deep_archive
from plus.events_test import FRAME, CLOCK
from plus.lane_demo import Tone
from plus.paths import OUT, ROOT


def sample(x, k, bank):
    # 500 kHz at 475 MS/s, 50% duty, a small fractional trigger phase
    # per segment. CH2 is a delayed RC. CH1 has a damped response plus a
    # separate short perturbation before the edge (e.g. coupling).
    u = x - 162 - 0.125*bank - 22*k
    edge = math.floor(u / 475)
    t = u - 475*edge
    if k:
        v = 1 - math.exp(-t/14)
    else:
        z = 0.30 if bank == 3 and edge == 4 else 0.49 + 0.02*(bank % 4)
        w = (0.102 + 0.004*bank)*t
        d = math.sqrt(1-z*z)
        v = 1 - math.exp(-w*z)*(math.cos(w*d) + z/d*math.sin(w*d))
        v += 0.065*math.exp(-0.5*((t-461)/3)**2)
    return round(145 + 57*(1-v if edge % 2 else v))


class Step(Tone):
    def __init__(self, image):
        super().__init__(image, 3)
        self.w(FRAME, "I", 534)
        self.w(CLOCK, "I", 4120)

    def payload(self, i, record, n):
        k = int(i >= 4)
        x0 = lanes(self.tb, self.mask, k).index(i) - 400
        self.signals[i] = bytes(sample(x, k, record) for x in range(x0, x0+4*n, 4))
        return self.signals[i]


def capture(image):
    b = Step(image)
    b.run_test(19, 3, 0)
    assert len(b.source) == 8 and len(b.source[0][0]) == 4752
    assert struct.unpack_from("<Q", b.header(), 24)[0] == 475000000000
    return deep_archive(b)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo", action="store_true")
    args = parser.parse_args()
    data = capture(OUT.read_bytes())
    output = ROOT / "build/t10/studio"
    output.mkdir(parents=True, exist_ok=True)
    (output / "step-arm.fse").write_bytes(data)
    compressed = base64.b64encode(zlib.compress(data, 9)).decode("ascii")
    print("RAW8 steps:", len(data), "bytes,", len(compressed), "base64")
    if args.demo:
        (ROOT / "web/fpga-step-demo.mjs").write_text(
            "// Synthetic RAW8 on ARM. Recreate with plus.step_demo --demo.\n"
            'export const stepExample = "' + compressed + '";\n', encoding="utf-8", newline="\n")
