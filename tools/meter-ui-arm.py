"""Generate EP0 replies for the offline Studio meter UI test from the current ARM image."""

import base64
import json

from unicorn.arm_const import UC_ARM_REG_R1

from plus.armtest import BASE
from plus.lab import Rig, g, p


def build():
    m = Rig()
    assert m.start() == 1
    m.w(0x42E68D1F, "B", 5)
    m.w(0x400141DC, "B", 1)
    m.w(0x40031A84, "I", 91 << 16 | 409)
    output = []

    def send(_, buf, length, requested, unused):
        assert requested == length
        output.append(bytes(m.mem.mem_read(buf, length)))

    m.stub(0x13128, send)
    m.stub(0x13108, lambda *_: output.append(None))

    def request(op=0x5E, value=0, size=160):
        m.w(0x43F00100, "BBHHH", 0xC1, op, value, 0, size)
        m.mem.reg_write(UC_ARM_REG_R1, 8)
        m.run(g["pc_setup"] - BASE, 0x43F00100)
        assert len(output) == 1
        data = output.pop()
        assert data and len(data) == size, (op, value, size)
        return base64.b64encode(data).decode("ascii")

    def snapshot():
        m.w(0x42E68CD8, "I", m.r(0x42E68CD8, "I") + 125)
        m.waves()
        m.ui()
        return request()

    packets = {"open": request(0x50, 0, 64), "limits": request(0x5C, 0, 8), "idle": snapshot()}
    for op in (1, 2):
        ack, queued = request(0x5F, op, 4), request()
        m.run(p["monitorPoll"] - BASE)
        frames = [snapshot() for _ in range(6 if op == 1 else 2)]
        header = base64.b64decode(frames[0])
        assert header[27] == op and header[20] == (0 if op == 2 else 2)
        assert not header[26]
        packets[op] = {"ack": ack, "queued": queued, "frames": frames}
    return packets


if __name__ == "__main__":
    print(json.dumps(build()))
