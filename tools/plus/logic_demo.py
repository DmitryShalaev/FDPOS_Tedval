"""Generate three known protocol captures through T10 RAW8, CSI and USB.

The transmitters schedule pin levels only. They never call Studio or a
decoder. Times restart at the beginning of each physical FPGA bank.
"""
import argparse
import base64
from bisect import bisect_right
from fractions import Fraction
import struct
import zlib

from plus.lane_demo import Tone, FRAME, CLOCK, OUT, ROOT, deep_archive, lanes

RATE = 23_750_000
PROTOCOLS = ("uart", "i2c", "spi")


class Pins:
    def __init__(self, a, b):
        self.x, self.values = [-10000], [(a, b)]
        self.pos = 0

    def hold(self, a, b, count):
        self.x.append(self.pos)
        self.values.append((a, b))
        self.pos += count

    def get(self, j, k):
        return self.values[bisect_right(self.x, j) - 1][k]


def uart(record):
    frame = (b"DPOS350P", b"Plus T10", b"FPGA!\r\n", bytes.fromhex("00 55 AA FF 42"))[record]
    a = [1, 1]
    b = [0]*5
    for i, word in enumerate(frame):
        a.extend([0] + [(word >> j) & 1 for j in range(8)] + [int((record, i) != (2, 4))])
    if record == 3:
        a.extend([1, 1] + [0]*13)
    for i, word in enumerate([1, 0x33, 0x77, 0x88, 0xff]):
        parity = word.bit_count() % 2 ^ int((record, i) == (3, 1))
        b.extend([1] + [1 - ((word >> j) & 1) for j in range(8)] + [1-parity, 0, 0])
    n = max(len(a), len(b)) + 1
    a.extend([1]*(n-len(a)))
    b.extend([0]*(n-len(b)))
    bus = Pins(1, 0)
    bus.pos = Fraction(record*23 + 4, 7)
    for x, y in zip(a, b):
        bus.hold(x, y, Fraction(RATE, 115200))
    return bus


def i2c(record):
    bus = Pins(1, 1)
    bus.hold(1, 1, 213 + 13*record)

    def start():
        if bus.values[-1][0] == 0:
            bus.hold(0, 1, 120)
            bus.hold(1, 1, 98)
        bus.hold(1, 0, 93)
        bus.hold(0, 0, 30)

    def send(value, ack=True, stretch=False):
        for j in range(8, -1, -1):
            bit = (value >> (j-1)) & 1 if j else int(not ack)
            bus.hold(0, bit, 960 if stretch and j == 6 else 104)
            bus.hold(1, bit, 103)
            bus.hold(0, bit, 30)

    start()
    if record < 2:
        send(0xd0)
        send(0x75, stretch=bool(record))
        start()
        send(0xd1)
        send(0x68, False)
    elif record == 2:
        send(0xf4)
        send(0x87)
        start()
        send(0xf5)
        send(0xab)
        send(0xcd, False)
    else:
        send(0x6a, False)
    bus.hold(0, 0, 120)
    bus.hold(1, 0, 95)
    bus.hold(1, 1, 90)
    return bus


def spi(record):
    bus = Pins(0, 0)
    for msg in [b"MOSI", bytes([0x9f, 0x12, 0x34, 0xbc + record])]:
        bus.hold(0, 0, 510 + record)
        for word in msg:
            for j in range(7, -1, -1):
                bit = (word >> j) & 1
                bus.hold(0, bit, 11)
                bus.hold(1, bit, 12)
                bus.hold(0, bit, 1)
    bus.hold(0, 0, 700)
    return bus


class Digital(Tone):
    def __init__(self, img, protocol):
        super().__init__(img, 3)
        self.generate = dict(zip(PROTOCOLS, (uart, i2c, spi)))[protocol]
        self.w(FRAME, "I", 480 + 10*PROTOCOLS.index(protocol))
        self.w(CLOCK, "I", 12639)
        self.buses = {}

    def payload(self, i, record, n):
        if record not in self.buses:
            self.buses[record] = self.generate(record)
        bus = self.buses[record]
        assert bus.pos < (n-200)*4
        k = int(i >= 4)
        first = lanes(self.tb, self.mask, k).index(i) - 400
        # The background perturbation and slope are generated per physical
        # sample before splitting the two channels into four lanes each.
        data = bytearray()
        for x in range(first, first+4*n, 4):
            high = 2*bus.get(x, k) + bus.get(x-1, k)
            data.append(145 + 34*high + (x+record+k) % 3 - 1)
        self.signals[i] = bytes(data)
        return self.signals[i]


def capture(img, protocol):
    b = Digital(img, protocol)
    b.run_test(25, 3, 0)
    assert len(b.source) == 4 and len(b.source[0][0]) == 23752
    assert struct.unpack_from("<Q", b.header(), 24)[0] == RATE*1000
    return deep_archive(b)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo", action="store_true")
    args = parser.parse_args()
    output = ROOT / "build/t10/logic"
    output.mkdir(parents=True, exist_ok=True)
    lines = ["// Synthetic RAW8 on ARM. Recreate with plus.logic_demo --demo.", "export const logicExamples = {"]
    for protocol in PROTOCOLS:
        data = capture(OUT.read_bytes(), protocol)
        (output / f"arm-{protocol}.fse").write_bytes(data)
        encoded = base64.b64encode(zlib.compress(data, 9)).decode("ascii")
        lines.append('  ' + protocol + ': "' + encoded + '",')
        print(protocol, len(data), "bytes;", len(encoded), "encoded")
    if args.demo:
        (ROOT / "web/fpga-logic-demo.mjs").write_text("\n".join(lines + ["};", ""]), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
