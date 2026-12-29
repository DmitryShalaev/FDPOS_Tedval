"""Run V3s SPI0 and the app NOR protocol against a memory-only peripheral.

Byte counters, FIFO depth, optional four-byte addressing, chip select
boundaries, BUSY/WEL and NOR page wrap are independent of the driver.
"""
import argparse
import random
from plus.fft_numeric_test import count
from plus.armtest import SYS
from plus.paths import OUT, ORIG
from plus.settings_test import SLOTS, STATUS, installed
from plus.upstream_test import Bench

SPI, START, TICK = 0x01c68000, 1 << 31, 0x42e68cd8
FLASH, BUF = 0x200000, 0x43000000
READ, WRITE = 0x43620,0x43874
CONFIG = 0x1fa000


class Spi(Bench):
    def __init__(self,img,initial=None,addr4=False,fault=None):
        super().__init__(img)
        self.m.mem_map(0,4096)  # low-page canary for TX-only transfers
        self.m.mem_write(0,b'X'*64)
        self.flash = bytearray(initial) if initial else bytearray(b"\xff")*FLASH
        self.cmd = []
        self.log = []
        self.erase = self.program = self.ack = self.busy = self.wel = 0
        self.selected = False
        self.addr4,self.fault = addr4,fault
        self.reads = self.writes = self.polls = self.transactions = 0
        self.pause = self.stop = self.delay = self.slow = 0
        self.v = {4:0,8:0x87,0x18:0,0x14:0,0x1c:0}
        self.m.mmio_map(SPI,0x1000,self.read,None,self.write,None)
        self.w(0x42e68cd4,"I",int(addr4))
        self.w(TICK,"I",0xfffffffc)
        self.fake(0x42e8c,lambda *_:80000000)
        self.fake(0x6709c,lambda *_:0)
        self.fake(0x356e4,self.fill)
        self.call(0x42f00,0)
        if fault != "reset":
            assert self.v[4]&131 == 131 and self.v[8]&0x44 == 0x44

    def fill(self,ptr,val,n,_):
        self.m.mem_write(ptr,bytes([val&255])*n)
        return ptr

    def address(self):
        return int.from_bytes(bytes(self.cmd[1:4+int(self.addr4)]),"big")

    def end(self):
        cmd = self.cmd[0]
        self.log.append(bytes(self.cmd))
        if cmd == 5:
            return
        assert not self.busy
        if cmd == 6:
            assert len(self.cmd) == 1
            self.wel = int(self.fault != "enable")
            return
        size = 4+int(self.addr4)
        a = self.address()
        assert 0 <= a < FLASH
        if cmd in (0x03,0x13,0x3b,0x3c):
            assert cmd == (0x13 if self.addr4 else 3) or cmd == (0x3c if self.addr4 else 0x3b)
            assert len(self.cmd) == size+int(cmd in (0x3b,0x3c))
            return
        assert self.wel
        self.wel = int(self.fault == "stuck-wel")
        if cmd == 0x20+int(self.addr4):
            assert len(self.cmd) == size and not a%4096
            self.flash[a:a+4096] = b"\xff"*4096
            self.busy = 3
            self.erase += 1
        else:
            assert cmd == (0x12 if self.addr4 else 2) and 0 < len(self.cmd)-size <= 256
            self.busy = 2
            self.program += 1
            for i,byte in enumerate(self.cmd[size:]):
                self.flash[(a&~255)+((a+i)&255)] &= byte
            if self.fault == "data":
                self.flash[a+19] ^= 0x20

    def received(self,n):
        if self.cmd[0] == 5:
            assert n == 1 and len(self.cmd) == 1
            self.ack += 1
            self.w(TICK,"I",(self.r(TICK,"I")+(300 if self.fault == "busy" else 1)) & 0xffffffff)
            out = int(self.busy > 0 or self.fault == "busy") + self.wel*2
            self.busy = max(0,self.busy-1)
            return bytes([out])
        a = self.address()
        assert not self.busy and self.cmd[0] in (3,0x13,0x3b,0x3c)
        assert self.v[0x38] >> 28 == (1 if self.cmd[0] in (0x3b,0x3c) else 0)
        return self.flash[a:a+n]

    def read(self,cpu,reg,size,_):
        if reg == 0x300:
            assert self.selected and size in (1,4) and self.left >= size
            self.reads += 1
            self.left -= size
            v = self.data[self.pos:self.pos+size]
            self.pos += size
            assert len(v) == size
            return int.from_bytes(v,"little")
        assert size == 4
        if reg == 0x1c:
            self.polls += 1
            if self.fault == "full":
                return 64 << 16
            if self.fault == "starve" or self.transactions == self.stop:
                return 0
            if self.pause:
                self.pause -= 1
                return 64 << 16
            return min(len(self.data)-self.pos,64)
        if reg == 8 and self.v[8]&START and self.exchanged == self.v[0x30]:
            if self.delay:
                self.delay -= 1
            elif self.fault != "exchange":
                self.v[8] &= ~START
        return self.v[reg]

    def write(self,cpu,reg,size,value,_):
        if reg == 0x200:
            assert self.selected and self.v[8]&START and size in (1,4)
            self.writes += 1
            data = value.to_bytes(size,"little")
            self.cmd.extend(data)
            self.exchanged += size
            assert self.exchanged <= self.v[0x34]
            self.data.extend(bytes(size))
            assert len(self.data)-self.pos <= 64
            return
        assert size == 4
        if reg == 0x14:
            self.v[reg] &= ~value
            return
        if reg == 4 and value&START:
            self.selected = False
            if self.fault != "reset":
                value &= ~START
                self.v[8] = 0x87
        if reg == 0x18:
            value &= ~0x80008000
        if reg == 8:
            if value&START:
                assert self.selected
                n,tx = self.v[0x30],self.v[0x34]
                assert n and (tx==n or not tx) and self.v[0x38]&0xffffff == tx
                self.exchanged = 0 if tx else n
                self.data = bytearray() if tx else self.received(n)
                self.pos,self.left = 0,n
                self.transactions += 1
                self.delay = self.pause = self.slow
                if isinstance(self.fault,int):
                    self.v[0x14] |= self.fault
            elif not value&128 and value&64:
                assert not self.selected
                self.selected,self.cmd = True,[]
            elif self.selected:
                assert not self.left
                self.end()
                self.selected = False
        self.v[reg] = value

def reads(img,matrix):
    rng = random.Random(2315)
    src = rng.randbytes(65536)
    guard = b"--guard--"
    checks = 0
    for addr4 in (False,True):
        t = Spi(img,addr4=addr4)
        t.flash[0x78000:0x88000] = src
        for dual in (0,1):
            t.slow = 5 * dual
            sizes = list(range(1,131)) if matrix else [1,2,3,4,8,31,32,33,63,64,65,123]
            for n in sizes + [256,257,4095,4096,4097,16384,61440,65535]:
                t.w(0x42e68cc4,"I",dual)
                addr = BUF+(n%4)
                t.m.mem_write(addr-len(guard),guard+bytes(n)+guard)
                assert t.call(READ,0,0x78000,addr,n)==0
                assert t.m.mem_read(addr-len(guard),n+2*len(guard)) == guard+src[:n]+guard
                assert t.r(0x42e68cc4,"I")==0 and not t.selected
                assert t.m.mem_read(0,64)==b"X"*64
                assert t.log[-1][1:4+int(addr4)] == (0x78000).to_bytes(3+int(addr4),"big")
                checks += 1
    print(f"SPI controller: {checks} reads, 3/4 address bytes, normal/dual and delayed FIFO, through 65535 bytes OK.")


def writes(img,matrix):
    rng = random.Random(1409)
    checks = 0
    for addr4 in (False,True):
        for first in (True,False):
            t = Spi(img,addr4=addr4)
            base = 0x1ec000
            src = bytes([255])*16384 if first else rng.randbytes(16384)
            cases = [(0,1),(255,2),(254,511),(4095,3),(7,8193),(0,4096),(0,16384),(16382,2)]
            if matrix:
                cases.extend((rng.randrange(7900),rng.randrange(1,4598)) for _ in range(24))
            for start,n in cases:
                old = bytearray(src)
                t.flash[base:base+16384] = src
                data = rng.randbytes(n)
                old[start:start+n] = data
                t.m.mem_write(BUF+1,data)
                w,e = t.program,t.erase
                assert t.call(WRITE,0,base+start,BUF+1,n)==0
                assert t.flash[base:base+16384] == old
                sectors = (start+n-1)//4096 + 1 - start//4096
                assert t.erase-e == (0 if first else sectors)
                assert t.program-w <= sectors*16
                w,e = t.program,t.erase
                assert t.call(WRITE,0,base+start,BUF+1,n)==0
                assert (w,e)==(t.program,t.erase)
                assert not t.selected and not t.wel and not t.busy
                assert t.m.mem_read(0,64)==b"X"*64
                checks += 1
    print(f"SPI NOR: {checks} read/modify/write cases with page/sector crossings. Exact neighbours, repeated write skips OK.")


def faults(img):
    stale = ORIG.read_bytes()
    for current,blob in enumerate([stale,img]):
        t = Spi(blob)
        t.call(READ,0,CONFIG,BUF,64)
        assert t.m.mem_read(0,64) == (b"X"*64 if current else bytes(4)+b"X"*60)
        t.fault = "exchange"
        t.m.mem_write(BUF,b"\x03\x1f\xa0\x00")
        t.call(0x4302c,0)
        assert t.call(0x43330,0,BUF,0,4)==(0xffffffff if current else 4)
    for fault in ("reset","exchange","full","starve",0x100,0x200,0x400,0x800,"enable","busy","stuck-wel"):
        t = Spi(img,fault=fault)
        assert t.call(WRITE,0,CONFIG,BUF,4096)==0xffffffff
        assert t.polls <= 65537 and not t.erase and t.program == int(fault == "stuck-wel")
        if fault == "busy":
            assert t.ack == 4
        if fault not in ("busy","enable","stuck-wel"):
            # No resume on a half-complete FIFO transfer.
            assert t.call(READ,0,CONFIG,BUF,4096)==0xffffffff
    for pos in (1,2,3,4,5,8,9,10,26,32):
        t = Spi(img)
        t.stop = pos
        assert t.call(WRITE,0,CONFIG,BUF,4096)==0xffffffff
        assert t.transactions == pos and not t.erase and t.program < 4
    t = Spi(img)
    for a,p,n in [(0,BUF,0),(0,0,4),(1,0x43ffffff,4),(CONFIG,0x42e5e010,4),
                  (CONFIG,0x43bdc000-1,4),(0x200000,BUF,1),(FLASH-1,BUF,2),
                  (0xfffffffe,BUF,3),(0,BUF,0xffffffff)]:
        assert t.call(WRITE,0,a,p,n)==0xffffffff
    assert not t.transactions
    for broken in (None,"data"):
        t = Spi(img,fault=broken)
        assert t.call(WRITE,0,0xa8000,BUF,4096) == (0xffffffff if broken else 0)
    print("Original silent timeout and 4 null-address stores reproduced. 11 controller/status faults, 10 stalls, 9 range checks, flag readback OK.")


def profiles(img):
    flash,values = installed(img)
    t = Spi(img,flash)
    t.call(0x3efac)
    t.call(0x44794)
    assert t.r(SYS+0x60,'i') == values[2][0]
    assert t.r(SYS+0x7ac,"B")==3 and t.r(SYS+0x658,"I")==45
    assert not t.program and not t.erase
    t.w(SYS+0x60,"i",-246)
    t.call(0x4435c)
    assert not t.r(STATUS,"B") and t.erase==1 and t.program==16
    assert t.flash[:SLOTS[2]]==flash[:SLOTS[2]] and t.flash[SLOTS[2]+4096:]==flash[SLOTS[2]+4096:]
    t.w(SYS+0x60,"i",17)
    t.call(0x443d4)
    assert t.r(SYS+0x60,"i")==-246
    t.call(0x4435c)
    assert t.erase==1 and t.program==16
    t.fault = "data"
    t.w(SYS+0x60,"i",200)
    t.call(0x4435c)
    assert t.r(STATUS,"B")
    t.call(0x443d4)
    assert t.r(SYS+0x60,"i")==200 and t.r(STATUS,"B")
    print("Serializer through real ARM register driver: boot slot 3, changed, unchanged, SPI bit corruption and refusal to decode OK.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--matrix",action="store_true")
    parser.add_argument("--profile",action="store_true")
    options = parser.parse_args()
    full = options.matrix
    image = OUT.read_bytes()
    reads(image,full)
    writes(image,full)
    faults(image)
    profiles(image)
    if options.profile:
        for path in (ORIG,OUT):
            t = Spi(path.read_bytes())
            t.m.mem_write(BUF,b"P"*4096)
            print(path.name,"write, repeated write, read 4 KiB, read 60 KiB:",
                  count(t,WRITE,0,CONFIG,BUF,4096),count(t,WRITE,0,CONFIG,BUF,4096),
                  count(t,READ,0,CONFIG,BUF,4096),count(t,READ,0,0x7a000,BUF,61440))
