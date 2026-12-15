"""Line-oriented EP0 bridge for the Node WebUSB tests.

Feed one [opcode, value, length] array per line. Receive a base64-encoded
control reply, or '-' for STALL. Only the simulated ARM image is accessed.
"""

import base64
import json
import math
import struct
import sys

from plus.armtest import B, SYS
from plus.paths import OUT
from plus.pc_capture_test import FRAME, G
from plus.pc_usb_test import Bus, NEXT_FRAME, POSTED, START, STATUS, STOP, STOPPING, WAITING


class Fixture(Bus):
    def __init__(self):
        super().__init__(OUT.read_bytes(), native_setup=True)
        self.w(B + 0x47, "B", 1)
        self.w(B + 0x4C, "I", 1000)
        self.w(B + 0x54, "III", 10, 1000, 2)
        self.w(B + 0xAD19, "BB", 1, 1)
        for i in range(3):
            self.w(B + 0x3EE8 + 8*i, "d", 20 * math.log10(8))
            self.w(B + 0x7D68 + 2*i, "h", -32768 if i == 1 else -45)
        self.gate("pc_remember")

    def sine(self, hz, dc_mv):
        step = math.tau * hz * 1000 / self.r(SYS + 0x530, "Q")
        offset = (self.r(FRAME, "I") % 11) * 0.35

        def waveform(channel, count):
            # Keep the original synthetic 250/63 Vpp fixture and 8x AC
            # response. Both inputs see the signed DC bias. A large bias
            # may force the ARM autoranger to change either channel.
            phase = offset - channel * math.pi / 4
            gain_uv = self.r(SYS + 0x50 + 192 * channel, "I")
            amplitude = (125, 1000)[channel] * 64 * 1_000_000 / gain_uv
            center = 251 * 64 + dc_mv * 63 * 64 * 1000 / gain_uv
            return struct.pack(f"<{count}H", *(
                max(0, min(32192, round(center + amplitude * math.sin(step * i + phase))))
                for i in range(count)
            ))

        self.record(delay=200, waveform=waveform)

    def transfer(self, opcode, value, length):
        if opcode == STATUS:
            s = self.status()
            if s.phase == WAITING:
                self.sine(s.hz, 0 if s.external else self.r(G + 8, "i"))
                self.poll()
        answer = self.request(opcode, value, length)
        if answer and opcode in (START, NEXT_FRAME, STOP) and answer[4] in (POSTED, STOPPING):
            self.poll()
        return answer


def main():
    fixture = Fixture()
    for line in sys.stdin:
        opcode, value, length = json.loads(line)
        data = fixture.transfer(opcode, value, length)
        print(base64.b64encode(data).decode("ascii") if data else "-", flush=True)


if __name__ == "__main__":
    main()
