"""ARM peripheral fixture for bench-bridge-test.mjs. Never enumerates or opens USB."""

import argparse
import contextlib
import math
import struct
import sys

from plus import bench_winusb as bench
from plus.armtest import B, BASE, SYS
from plus.lab import Rig
from plus.paths import OUT
from plus.pc_capture_test import FRAME, G
from plus.pc_usb_test import Bus


FRONT = 0x41fb8fe8


def lcd(image):
    """Draw the normal scope view using the local firmware's native widgets."""
    rig = Rig(image)
    assert rig.start() == 1
    rig.waves()
    for pc in (0x4927C, 0x49B08, 0x42CF0, 0x419CC):
        rig.stub(pc, lambda *_: 0)
    rig.run(0x3CDC0)
    rig.run(0x3CF58)
    return bytes(rig.mem.mem_read(FRONT, bench.FRAME))


class Fixture(Bus):
    def __init__(self, mode):
        image = OUT.read_bytes()
        super().__init__(image, native_setup=True)
        self.mode = mode
        self.drive = bench.Drive(600, 400, 10, 100000) if mode in ("cli", "cancel") else (
            None if mode == "passive" else bench.Drive(1000, -500, 10, 30_000_000))
        self.w(SYS + 0x40, "B", 1)  # Match the second 10x input.
        if mode in ("external", "pulse"):
            self.drive = bench.External(1000)
        self.initial = self.settings()
        self.m.mem_map(0x01c19000, 0x1000)
        self.w(0x42e68cf4, "I", 1)
        self.w(0x42e68d20, "B", 3)
        self.fake(0x3cf58, lambda *_: 0)  # Completed UI frame supplied by lcd().
        self.fake(0x6ccb4, lambda *_: 0)  # EP1 FIFO ready.
        self.fifo = bytearray()
        self.sent = []
        self.tx = self.branch(0x6b498)
        self.present = self.branch(0x34780)
        assert self.request(9, 1, 0, kind=0) == b""
        dev = self.request(6, 0x100, 18, kind=0x80)
        conf = self.request(6, 0x200, 25, kind=0x80)
        product = self.request(6, 0x302, 50, kind=0x80, index=0x409)[2:].decode("utf-16-le")
        fdss = self.request(bench.INFO, 0, 16)
        self.hello = [product, dev.hex(), conf.hex(), fdss.hex()]
        if mode in ("passive", "cli", "cancel", "external", "pulse"):
            self.m.mem_write(FRONT, lcd(image))
            self.refresh()
        if mode == "passive":
            self.table()
        elif mode == "foreign":
            self.other = self.start(hz=2000, mv=600, dc=100)
            self.poll()

    def branch(self, pc):
        # Follow the installed BL hooks instead of tying the test to one ELF layout.
        word = self.r(BASE + pc, "I")
        assert word >> 24 == 0xeb
        return pc + 8 + (((word & 0xffffff) ^ 0x800000) - 0x800000) * 4

    def refresh(self):
        self.clock(15)
        self.call(self.present)

    def transmit(self, fifo, size, ptr, other):
        if fifo == 0x01c19004:
            assert 0 < size <= 512
            self.fifo.extend(self.m.mem_read(ptr, size))
        else:
            super().transmit(fifo, size, ptr, other)

    def ack(self, ep, last, *rest):
        if ep == 2:
            assert last == 1
        else:
            super().ack(ep, last, *rest)

    def bulk(self, size):
        # START_BULK enqueues the first packet; every following packet is the
        # result of a TX completion IRQ. Only the controller FIFO is faked.
        while len(self.fifo) < size:
            n = len(self.fifo)
            self.call(self.tx, 1)
            assert len(self.fifo) > n
        assert len(self.fifo) == size
        data = bytes(self.fifo)
        self.fifo.clear()
        return data

    def table(self):
        # Exercise the split at byte 4096 inside a twelve-byte record.
        self.w(B + 0x47, "B", 1)
        self.w(B + 0x4c, "I", 1200)
        self.w(B + 0x54, "III", 1000, 1_000_000, 500)
        self.w(B + 0xad19, "BB", 1, 1)
        for i in range(501):
            self.w(B + 0x3ee8 + 8 * i, "d", i / 64 - 7)
            self.w(B + 0x7d68 + 2 * i, "h", i - 250 if i != 176 else -32768)
        self.gate("pc_remember")

    def signal(self, k, n):
        # In the EOF scenario both probes see GEN directly. The sweep adds a
        # known transfer on CH2 so a channel swap or phase error is visible.
        # Recompute ADC counts after each real firmware auto-range adjustment.
        hz, mv, dc = self.r(G, "I"), self.r(G + 4, "I"), self.r(G + 8, "i")
        if self.mode in ("external", "pulse"):
            assert (hz, mv, dc) == (50_000, 432, -345) and not self.programmed
            hz, mv, dc = self.drive.low, 1000, -500
        else:
            assert (mv, dc) == (self.drive.mv, self.drive.offset)
        step = math.tau * hz * 1000 / self.r(SYS + 0x530, "Q")
        gain = self.r(SYS + 0x50 + 192 * k, "Q")
        filtered = k == 1 and self.mode in ("sweep", "external")
        scale = 1000 * self.r(SYS + 0x20, "H") * 64 / gain / (2 if filtered else 1)
        zero = self.r(SYS + 0x60 + 192 * k, "I") * 64
        phase = (self.r(FRAME, "I") % 16) * 0.3 - (math.pi / 6 if filtered else 0)
        if self.mode == "pulse":
            period = self.r(SYS + 0x530, "Q") // (1000 * hz)
            samples = (round(zero + scale * (0 if (i - k * (period // 4)) % period <
                         (period // 4 if not k else 3 * period // 4) else -1000)) for i in range(n))
            return struct.pack(f"<{n}H", *samples)
        samples = (round(zero + scale * (dc + mv * 0.5 * math.sin(step * i + phase)))
                   for i in range(n))
        return struct.pack(f"<{n}H", *samples)

    def __call__(self, code, value, size):
        self.sent.append(code)
        if code == -1:
            return self.bulk(size)
        if code == bench.STATUS and self.status().phase == bench.WAITING:
            self.record(waveform=self.signal)
            self.poll()
        raw = self.request(code, value, size)
        if code in (bench.BEGIN, bench.RLE):
            self.refresh()
        if code in (bench.START, bench.NEXT, bench.STOP):
            self.poll()
        return raw

    def verify(self):
        if self.mode == "passive":
            assert self.sent.count(-1) == 2 and self.sent.count(bench.ROWS) == 2
            assert self.sent.count(bench.END) == 3 and self.sent.count(bench.TIMING) == 1
            assert not any(bench.MV <= q <= bench.CH2 or q == bench.OFFSET for q in self.sent)
            self.restored(True)
        elif self.mode == "foreign":
            assert self.status().token == self.other and self.status().phase == bench.WAITING
            assert self.pc("active") and bench.STOP not in self.sent
        else:
            assert self.sent.count(bench.STOP) == 1 and self.status().phase == bench.IDLE
            if self.mode == "sweep":
                assert self.sent.count(bench.NEXT) >= 3
            elif self.mode == "cancel":
                assert self.sent.count(bench.START) == 1 and bench.CH1 not in self.sent
            elif self.mode == "cli":
                assert self.sent.count(bench.START) == 17 and self.sent.count(bench.NEXT) == 51
                assert self.sent.count(bench.END) == 2
            if self.mode in ("external", "pulse"):
                assert self.sent.count(bench.START) == 1 and self.sent.count(bench.NEXT) == 3
                assert not self.gen_dc and bench.OFFSET not in self.sent
            self.restored(self.mode in ("external", "pulse"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("passive", "sweep", "eof", "foreign", "cli", "cancel", "external", "pulse"))
    mode = parser.parse_args().mode
    # Keep any emulator diagnostics out of the line protocol.
    output = sys.stdout
    with contextlib.redirect_stdout(sys.stderr):
        wire = Fixture(mode)
        bench.serve(bench.Bridge(wire, wire.drive, sleep=lambda _: wire.poll()), sys.stdin, output)
        wire.verify()


if __name__ == "__main__":
    main()
