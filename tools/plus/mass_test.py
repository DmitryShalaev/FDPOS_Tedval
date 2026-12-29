"""USB BOT host -> ARM EP1 callbacks -> real MMC driver -> synthetic SD."""

import struct

from plus.card_driver_test import COUNT, ENABLE, SDBus
from plus.module_arm import STATE, create_card
from plus.module_test import example
from plus.paths import OUT
from plus.sd_test import BLOCK, BUFFER

STAGE, MODE = 0x42E68D1D, 0x42E68D1F
SCRATCH = 0x42E08080
TAG = 0xE2150CE3


def command(op, start=0, count=0, extra=0):
    return struct.pack(">BBIBHB", op, extra, start, 0, count, 0)


def cbw(cdb, size, incoming=True, lun=0):
    return struct.pack("<4sIIBBB16s", b"USBC", TAG, size, int(incoming)*128, lun, len(cdb), cdb)


def pattern(start, blocks):
    return b"".join(struct.pack("<I", index)*128 for index in range(start, start+blocks))


class Mass(SDBus):
    def __init__(self, image, blocks=None, mps=512):
        super().__init__(image, blocks)
        self.initialize()
        self.packets, self.control, self.stalls = [], [], []
        self.timeout, self.ep = False, 0
        self.fake(0x6AB30, self.send)
        self.fake(0x6AA28, self.ep0)
        self.fake(0x6C5C0, lambda *_: self.ep)
        self.fake(0x6C5CC, self.select)
        self.fake(0x6C8B4, lambda which, *_: self.stalls.append((self.ep, which)))
        self.fake(0x6C558, lambda *_: 4)
        self.fake(0x6ACDC, lambda x, *_: x)
        for pc in (0x6AC40, 0x6AC5C, 0x6AB24, 0x6C4EC, 0x6C564, 0x6ACB8, 0x6C76C):
            self.fake(pc, lambda *_: 0)
        self.mps = mps
        self.w(MODE, "B", 4)
        self.w(0x40095474, "I", mps)
        self.call(0x6A98C)
        assert not self.stage and self.r(0x42E68D10, "I") == self.limit
        assert self.r(0x42E68C60, "Q") == self.limit * BLOCK

    @property
    def stage(self):
        return self.r(STAGE, "B")

    def send(self, ep, ptr, size, _):
        assert ep == 1 and 0 < size <= self.mps
        if self.timeout:
            return -1
        self.packets.append(bytes(self.m.mem_read(ptr, size)))

    def ep0(self, ep, ptr, size, _):
        assert not ep and size == 1
        self.control.append(bytes(self.m.mem_read(ptr, size)))

    def select(self, ep, *_):
        self.ep = ep

    def request(self, typ, op, n, value=0, index=0):
        self.w(BUFFER, "BBHHH", typ, op, value, index, n)
        self.call(0x6D5E8, BUFFER, 8)

    def send_out(self, data):
        self.m.mem_write(BUFFER, data + b"~"*BLOCK)
        self.call(0x6B9F0, BUFFER, len(data))

    def status(self, code, residue):
        expected = struct.pack("<4sIIB", b"USBS", TAG, residue, code)
        assert self.stage == 4 and self.packets[-1] == expected, (
            self.stage, self.packets[-1][-13:].hex(), expected.hex())
        self.call(0x6B9D8)
        assert not self.stage
        result = b"".join(self.packets[:-1])
        self.packets.clear()
        return result

    def transfer_host(self, cmd, size=0, *, payload=None, code=0, residue=0):
        assert not self.stage and not self.packets
        self.send_out(cbw(cmd, size, payload is None))
        if payload is not None:
            assert len(payload) == size
            for i in range(0, size, self.mps):
                assert self.stage == 1 and not self.packets
                self.send_out(payload[i:i+self.mps])
        else:
            for i in range(0, size, self.mps):
                assert self.stage in (2, 3) and len(self.packets[-1]) == min(self.mps, size-i)
                self.call(0x6B9D8)
        return self.status(code, residue)

    def sense(self, key, asc):
        expected = bytes([0x70, 0, key, 0, 0, 0, 0, 10, 0, 0, 0, 0, asc, 0, 0, 0, 0, 0])
        assert self.transfer_host(b"\x03\0\0\0\x12\0", 18) == expected


class Fifo(Mass):
    """Use the guest USB interrupt handlers down to endpoint FIFO transfers."""

    def fake(self, pc, fn):
        if pc not in (0x6AB30, 0x6AA28, 0x6AC40, 0x6AC5C, 0x6AB24):
            super().fake(pc, fn)

    def __init__(self, image):
        super().__init__(image)
        self.rx = None
        self.w(0x42E68CF4, "I", 1)
        self.fake(0x6CD10, self.push_fifo)
        self.fake(0x6CD54, self.pop_fifo)
        self.fake(0x6CC94, lambda *_: int(self.rx is not None))
        self.fake(0x6CCE0, lambda *_: len(self.rx))
        for pc in (0x6CC3C, 0x6CCB4, 0x6C85C, 0x6C974, 0x6C978,
                   0x6C98C, 0x6C788, 0x6711C):
            self.fake(pc, lambda *_: 0)

    def push_fifo(self, fifo, size, ptr, _):
        assert fifo == 0x1C19000 + self.ep * 4
        if self.ep == 1:
            return self.send(1, ptr, size, 0)
        self.ep0(0, ptr, size, 0)

    def pop_fifo(self, fifo, size, ptr, _):
        assert fifo == 0x1C19000 + self.ep * 4 and len(self.rx) == size
        self.m.mem_write(ptr, self.rx)
        self.rx = None

    def send_out(self, data):
        self.rx = data
        self.call(0x6B17C, 1)
        assert self.rx is None

    def setup(self, typ, op, n):
        self.rx = struct.pack("<BBHHH", typ, op, 0, 0, n)
        self.call(0x6ADBC)
        assert self.rx is None


def endpoints(image):
    t = Fifo(image)
    t.setup(0xa1, 0xfe, 1)
    assert t.control == [b"\0"]
    t.send_out(cbw(command(0x2a, 21, 2), 1024, False))
    t.send_out(b"Z"*BLOCK)
    assert t.stage == 1 and not t.writes
    t.setup(0x21, 0xff, 0)
    assert not t.stage and not t.writes
    assert t.r(0x1c19082, "H") == 0x48  # service RX and DATAEND
    t.send_out(cbw(command(0x2a, 21, 2), 1024, False))
    for k in (21, 22):
        t.send_out(pattern(k, 1))
    assert t.packets.pop() == struct.pack("<4sIIB", b"USBS", TAG, 0, 0)
    t.call(0x6B0E0, 1)
    assert not t.stage and t.writes == 2
    t.send_out(cbw(command(0x28, 21, 2), 1024))
    for k in (21, 22):
        assert t.packets.pop() == pattern(k, 1)
        t.call(0x6B0E0, 1)
    assert t.packets.pop() == struct.pack("<4sIIB", b"USBS", TAG, 0, 0)
    t.call(0x6B0E0, 1)
    assert not t.stage and not t.stalls
    return 4


def identification(image):
    t = Mass(image)
    t.request(0xa1, 0xfe, 1)
    assert t.control == [b"\0"]
    for bad in ((0xa1, 0xfe, 2), (0x21, 0xff, 1), (0x21, 0xff, 0, 0, 1)):
        t.request(*bad)
    assert t.stalls == [(0, 1)] * 3 and t.control == [b"\0"]
    t.transfer_host(bytes(6))
    t.transfer_host(command(0x35))
    inquiry = t.transfer_host(b"\x12\0\0\0\xff\0", 255, residue=219)
    assert inquiry[4] == 31 and inquiry[8:16] == b"XTQKJ   " and inquiry[36:] == bytes(219)
    assert t.transfer_host(b"\x12\1\0\0\x05\0", 5) == b"\0\0\0\1\0"
    assert t.transfer_host(b"\x1a\0\x3f\0\4\0", 4) == b"\3\0\0\0"
    assert t.transfer_host(command(0x5a, count=8), 8) == b"\0\6" + bytes(6)
    assert t.transfer_host(command(0x25), 8) == struct.pack(">II", t.limit-1, BLOCK)
    assert t.transfer_host(command(0x23, count=12), 12) == struct.pack(">III", 8, t.limit, 0x02000200)
    t.transfer_host(command(0x2f, 18, 2))
    t.transfer_host(command(0x2f, 18, 2, 2), code=1)
    t.sense(5, 0x24)
    t.transfer_host(command(0x04), code=1)
    t.sense(5, 0x20)
    t.sense(0, 0)
    t.w(ENABLE, "I", 0)
    t.transfer_host(bytes(6), code=1)
    t.sense(2, 0x3a)
    t.call(0x6A98C)
    assert not t.r(0x42E68D10, "I") and not t.r(0x42E68C60, "Q")
    assert not t.writes
    return 22


def streaming(image):
    cases = 0
    for mps in (512, 64):
        t = Mass(image, mps=mps)
        guard = b"-guard!!"
        t.m.mem_write(SCRATCH-8, guard)
        t.m.mem_write(SCRATCH+32768, guard)
        for n in (0, 1, 7, 63, 64, 65, 128, 129, 259):
            start = t.limit-n
            payload = pattern(start, n)
            t.dma.clear()
            assert not t.transfer_host(command(0x2a, start, n), len(payload), payload=payload)
            assert b"".join(t.blocks[k] for k in range(start, t.limit)) == payload
            assert t.transfer_host(command(0x28, start, n), len(payload)) == payload
            chunks = [(s, min(64, t.limit - s)) for s in range(start, t.limit, 64)]
            assert [(s, k) for op, s, k, buf in t.dma] == chunks * 2
            assert not t.stalls
            assert t.m.mem_read(SCRATCH-8, 8) == guard == t.m.mem_read(SCRATCH+32768, 8)
            cases += 2
    return cases

def errors(image):
    cases = 0
    t = Mass(image)
    for start, n in ((t.limit, 1), (t.limit-1, 2), (0xffffffff, 2)):
        size = n * BLOCK
        result = t.transfer_host(command(0x28, start, n), size, code=1, residue=size)
        assert result == bytes(size)
        t.sense(5, 0x21)
        t.transfer_host(command(0x2a, start, n), size, payload=b"X"*size, code=1, residue=size)
        t.sense(5, 0x21)
        cases += 2
    assert not t.dma

    for size, data in ((0, b""), (255, b"U"*255), (511, b"Y"*511), (512, b"E"*512)):
        t.transfer_host(command(0x2a, 1, 2), size, payload=data, code=2, residue=size)
        assert t.transfer_host(command(0x28, 1, 2), size, code=2, residue=size) == bytes(size)
        cases += 2
    t.transfer_host(command(0x28, 1, 1), 512, payload=b"P"*512, code=2, residue=512)
    assert t.transfer_host(command(0x2a, 1, 1), 512, code=2, residue=512) == bytes(512)
    assert not t.dma
    t.transfer_host(command(0x2a, 9, 1), 1024, payload=b"P"*512 + b"~"*512, residue=512)
    assert t.transfer_host(command(0x28, 9, 1), 1024, residue=512) == b"P"*512 + bytes(512)
    assert t.blocks == {9: b"P"*512}
    cases += 4

    for bad, good in ((0, 0), (63, 0), (64, 64), (125, 64), (128, 128)):
        n, start = 130, 123
        data = pattern(start, n)
        size, useful = n*BLOCK, good*BLOCK
        t = Mass(image)
        t.fail_write = start + bad
        t.transfer_host(command(0x2a, start, n), size, payload=data, code=1, residue=size-useful)
        assert t.writes == good and len(t.dma) == 1 + good//64
        assert b"".join(t.blocks.values()) == data[:useful]
        t.sense(3, 0x0c)
        t.dma.clear()
        t.fail_read = start + bad
        t.m.mem_write(SCRATCH, b"?"*32768)
        result = t.transfer_host(command(0x28, start, n), size, code=1, residue=size-useful)
        assert result == data[:useful] + bytes(size-useful)
        assert len(t.dma) == 1 + good//64
        t.sense(3, 0x11)
        t.sense(0, 0)
        cases += 2
    return cases


def recovery(image):
    t = Mass(image)
    valid = cbw(bytes(6), 0)
    cases = 0
    for bad in (b"", valid[:-1], valid + b"\0", b"!" + valid[1:], cbw(b"", 0),
                cbw(bytes(17), 0), cbw(bytes(6), 0, lun=1)):
        t.send_out(bad)
        assert t.stage == 6 and not t.packets and t.stalls.pop() == (1, 2)
        t.send_out(valid)
        assert not t.packets
        t.request(0x21, 0xff, 0)
        t.transfer_host(bytes(6))
        cases += 1
    for size in (0, 1, 31, 64, 511):
        t.send_out(cbw(command(0x2a, 1, 2), 1024, False))
        t.send_out(b"A"*512)
        t.send_out(b"B"*size)
        t.status(2, 1024)
        assert not t.writes
        t.request(0x21, 0xff, 0)
        cases += 1
    for hardware in (False, True):
        for write in (False, True):
            t.send_out(cbw(command(0x2a if write else 0x28, 1, 2), 1024, not write))
            if write:
                t.send_out(b"A"*512)
            else:
                assert t.packets.pop() == bytes(512)
            if hardware:
                t.call(0x6B290)
            else:
                t.request(0x21, 0xff, 0)
            assert not t.stage and not t.writes
            t.transfer_host(bytes(6))
            cases += 1
    t.timeout = True
    t.send_out(cbw(command(0x28, 1, 1), 512))
    assert t.stage == 6 and not t.packets and t.stalls.pop() == (1, 2)
    t.timeout = False
    t.request(0x21, 0xff, 0)
    t.transfer_host(command(0x2a, 24, 1), 512, payload=b"Z"*512)
    assert t.blocks == {24: b"Z"*512} and not t.stalls
    return cases + 1


def upload(image):
    old, new = example("gain"), example("pwm")
    blocks = create_card(image, old)
    t = Mass(image, blocks)
    for i in range(0, len(old), BLOCK):
        page = old[i:i+BLOCK]
        k = next(k for k, buf in blocks.items() if buf.startswith(page))
        data = new[i:i+BLOCK].ljust(BLOCK, b"\0")
        t.transfer_host(command(0x2a, k, 1), BLOCK, payload=data)
        assert t.transfer_host(command(0x28, k, 1), BLOCK) == data
        s = SDBus(image, blocks, boot=True)
        assert s.boot() and not s.writes
        # A reboot after only one of the two sectors must not start a
        # mixture of modules. Both sectors are required for a valid CRC.
        assert bool(s.r(STATE, "I")) == bool(i)
        assert s.r(STATE+8, "I") == (1 if i else 5)
    assert t.writes == 2
    return 2


if __name__ == "__main__":
    image = OUT.read_bytes()
    for test in (identification, streaming, errors, recovery, upload, endpoints):
        print(f"BOT {test.__name__}: {test(image)} passed", flush=True)
