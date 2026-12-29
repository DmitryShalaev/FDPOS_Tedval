"""GT911 slave and wire-level checks, including negative acknowledgements.

Only AVS microsecond delays, the pin inputs and USB FIFOs are modeled.
The image controls SDA/SCL, polls and arbitrates local and USB touches.
"""
import struct

from plus.armtest import TOUCH
from plus.paths import OUT
from plus.upstream_test import Bench
from plus.pc_usb_test import Bus

TICK, LAST = 0x42E68CD8, 0x42E68C70
CFG, DAT = 0x8D8, 0x8E8
REST, OTHER = 0x00765401, 0x2019
RELEASE, PRESS = 0x80, 0x81


class Pins:
    def __init__(self, t):
        t.fake(0x42d0c, self.delay)
        t.m.mmio_map(0x01c20000, 0x1000, self.read, None, self.write, None)
        self.cfg, self.output = 0x11000000 | REST, 0xC0 | OTHER
        self.sda = self.scl = 1
        self.busy = False
        self.t = t
        self.time = self.last = self.at = self.acks = self.scl_pulses = 0
        self.slave = self.stuck = self.stretched = False
        self.stretch = self.bus_clear = self.nack = 0
        self.status = RELEASE
        self.point = (0, 0)
        self.history = []
        self.ready = 0

    def delay(self, us, *_):
        self.time += us
        if self.stretched and self.time >= self.ready:
            self.stretched = False
            self.update()

    def read(self, m, offset, width, _):
        assert width == 4 and offset in (CFG, DAT)
        if offset == CFG:
            return self.cfg
        return OTHER | self.scl << 7 | self.sda << 6

    def write(self, m, offset, width, val, _):
        assert width == 4 and offset in (CFG, DAT)
        if offset == CFG:
            assert val & ~0x11000000 == REST
            if (self.cfg & 1<<28) and not (val & 1<<28) and self.stretch:
                self.stretched = True
                self.ready = self.time + self.stretch
            self.cfg = val
        else:
            assert val == OTHER, hex(val)  # all other port bits preserved
            self.output = val
        assert not self.cfg >> 24 & 1 or not self.output & 64
        assert not self.cfg >> 28 & 1 or not self.output & 128
        self.update()

    def update(self):
        scl = int(not (self.cfg >> 28 & 1 or self.stuck or self.stretched))
        sda = int(not (self.cfg >> 24 & 1 or self.slave or self.bus_clear))
        if self.scl and scl and sda != self.sda:
            assert self.time-self.last >= 1
            if not sda:
                if not self.busy:
                    self.history.append([])
                else:
                    assert self.at == 1
                    if self.strict:
                        expected = 0x50 if self.status == PRESS and len(self.history)==2 else 0x4e
                        assert self.history[-1] == ["S",0xba,0x81,expected]
                self.history[-1].append("Sr" if self.busy else "S")
                self.busy = True
                self.at = self.word = self.pos = 0
                self.sending = False
            elif self.busy:
                assert self.at == 1
                self.history[-1].append("P")
                if self.history[-1] == ["S",0xba,0x81,0x4e,0,"P"]:
                    self.status = 0
                self.busy = False
        if scl!=self.scl:
            elapsed = self.time-self.last
            if scl:
                # Fast mode: >=1.3 us low, >=0.6 us high.
                assert elapsed >= 2, (elapsed,self.history)
                self.scl_pulses += 1
                if self.busy:
                    self.rising(sda)
            else:
                assert elapsed >= 1 or self.time==0
                if self.busy:
                    self.falling()
                elif self.bus_clear:
                    self.bus_clear -= 1
            self.last = self.time
        self.scl = scl
        self.sda = int(not (self.cfg >> 24 & 1 or self.slave or self.bus_clear))

    def rising(self, bit):
        if self.at < 8:
            if self.sending:
                assert not self.cfg >> 24 & 1, "master must release SDA while reading"
            self.word = self.word*2 + bit
        else:
            if self.sending:
                assert self.word == self.bytes[self.pos]
                self.history[-1].append((self.word, "N" if bit else "A"))
                self.pos += 1
                assert bit == (self.pos == len(self.bytes))
            else:
                assert not self.cfg >> 24 & 1, "master owns ACK slot"
                self.history[-1].append(self.word)
                if bit: self.history[-1].append("N")
                assert bit == (self.acks == self.nack)
        self.at += 1

    def falling(self):
        self.slave = False
        if self.at == 9:
            if self.sending:
                self.sending = self.pos < len(self.bytes)
            elif self.history[-1][-2:] == ["Sr", 0xbb]:
                reg = self.history[-1][-3]
                assert reg in (0x4e,0x50)
                self.bytes = bytes([self.status]) if reg==0x4e else struct.pack("<HH",*self.point)
                self.sending = True
            self.at = self.word = 0
        if self.at == 8:
            if not self.sending:
                self.acks += 1
                self.slave = self.acks != self.nack
        elif self.sending:
            self.slave = not (self.bytes[self.pos] & (0x80 >> self.at))

    def poll(self, status, point=(111,222), elapsed=16, nack=0):
        self.point = point
        self.status = status
        self.strict = status in (PRESS, RELEASE, 0, 1)
        self.acks = 0
        self.history = []
        self.nack = nack
        self.time += 1000*elapsed
        t = self.t
        t.w(TICK, "I", (t.r(TICK,"I")+elapsed)&0xffffffff)
        t.w(TOUCH+12,"B",0)
        before = self.time
        t.call(0x498e4)
        self.duration = self.time-before
        assert self.duration < 2000, self.duration
        assert not self.busy and self.cfg == REST and self.output == OTHER
        x,y,a,b,c,d,edge,held = struct.unpack("<6HBB", t.m.mem_read(TOUCH,14))
        self.latched = (a,b)
        return edge,held,((c,d) if edge==2 else (x,y))


def panel(img, t=None):
    if t is None: t=Bench(img)
    for reg in (TICK, LAST): t.w(reg, "I", 0xffffffe0)
    return Pins(t)


def packets(img):
    b = panel(img)
    pt = (0x321,0x120)
    assert b.poll(PRESS,pt) == (1,1,pt)
    # Compare complete wire frames, including every master ACK.
    assert b.history == [
        ["S",186,129,78,"Sr",187,(129,"N"),"P"],
        ["S",186,129,80,"Sr",187,(33,"A"),(3,"A"),(32,"A"),(1,"N"),"P"],
        ["S",186,129,78,0,"P"]]
    press = b.duration
    assert b.status == 0
    assert b.poll(1,(34,45)) == (0,1,pt)
    assert b.history == [["S",186,129,78,"Sr",187,(1,"N"),"P"]]
    idle = b.duration
    assert b.poll(0) == (0,1,pt)
    assert b.latched == pt
    assert b.poll(PRESS,(1023,600)) == (0,1,(1021,599))
    assert b.poll(RELEASE) == (2,0,(1021,599))
    assert b.poll(1,(34,45)) == (0,0,(0,0))
    assert b.poll(PRESS,(9,8),15) == (0,0,(0,0)) and not b.history
    assert b.poll(PRESS,(9,8),1) == (1,1,(9,8))
    assert b.poll(0,elapsed=249) == (0,1,(9,8))
    assert b.poll(0) == (2,0,(0,0)) and b.latched == (0,0)
    assert b.poll(PRESS,(9,8)) == (0,0,(0,0))
    assert b.poll(RELEASE) == (0,0,(0,0))
    for k in (0x82,0x85,0xc0,0xc1,0x8f,0xff,PRESS):
        assert b.poll(PRESS,pt) == (1,1,pt)
        assert b.poll(k,(65535,65535)) == (2,0,(0,0))
        assert b.latched == (0,0)
        assert b.poll(PRESS,pt) == (0,0,(0,0))
        assert b.poll(RELEASE) == (0,0,(0,0))
    print("GT911: register frames, last NACK, poll and wrap, contact cancellation. Requested delays, us",press,idle)


def faults(img):
    pt=(633,471)
    b = panel(img)
    for i in range(1,13):
        assert b.poll(PRESS,pt,nack=i) == (0,0,(0,0)), i
        assert b.acks == i and b.history[-1][-2:] == ["N","P"]
        assert b.poll(PRESS,pt) == (1,1,pt)
        assert b.poll(PRESS,(1,1),nack=i) == (0,1,pt)
        assert b.poll(RELEASE) == (2,0,pt)
    b.stretch=3
    assert b.poll(PRESS,pt) == (1,1,pt)
    b.stretch=0
    b.stuck=True
    assert b.poll(RELEASE) == (0,1,pt) and b.duration<200
    b.stuck=False
    assert b.poll(RELEASE) == (2,0,pt)
    for i in range(1,10):
        b.bus_clear = i
        b.sda = 0
        assert b.poll(PRESS,pt) == (1,1,pt)
        assert b.poll(RELEASE) == (2,0,pt)
    b.bus_clear=2000
    b.sda=0
    clocks=b.scl_pulses
    assert b.poll(PRESS,pt)==(0,0,(0,0)) and b.scl_pulses-clocks<=10
    print("GT911: 24 NACK insertions, clock stretch, stuck lines, 9 SDA release points OK")


def remote(img):
    t = Bus(img,native_setup=True)
    t.m.mem_map(0x01c19000,0x1000)
    assert t.request(9,1,0,kind=0)==b""
    b = panel(img,t)
    def usb(action):
        status=t.request(0x80+16*action+(80>>6),((80&63)<<10)|403,4)
        return status[0]
    assert usb(0)==usb(2)==1
    assert b.poll(0)==(1,1,(403,80))
    assert b.poll(0)==(2,0,(403,80))
    assert usb(0)==1
    assert b.poll(0,nack=1)==(1,1,(403,80))
    assert b.poll(PRESS)==(2,0,(0,0))
    assert b.poll(0)==(1,1,(111,222))
    assert usb(0)==0
    assert b.poll(RELEASE)==(2,0,(111,222))
    assert usb(0)==1
    print("GT911: independent EP0 latch during no-data, missing controller and local takeover OK")


if __name__=="__main__":
    image=OUT.read_bytes()
    packets(image)
    faults(image)
    remote(image)
