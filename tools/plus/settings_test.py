"""Exercise native settings, service preflight and menu on a RAM-backed NOR.

The all-ones image is a virtual blank device. No USB, SPI or file device.
"""
import argparse
import random
import struct
import zlib

from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_SP

from plus.armtest import SYS, GEN, BASE, RET, SP, TOUCH
from plus.paths import OUT, ORIG
from plus.upstream_test import Bench

PAGE, STATUS, STAGES = 0x408A526C, 0x40043E58, 0x42E68AE0
E, F, LANG, G, C, D = 0x1F5000, 0x1F3000, 0x1F4000, 0x1F2000, 0x1EC000, 0x1F0000
SLOTS = list(range(0x1FA000,0x1F5000,-4096))
MAGIC = [0x5A5555A5,0xA5AA555A,0x5A5AA5AA,0xA5A5AA55]
NATIVE, EXT = 317, 4028


class Store(Bench):
    def __init__(self, img, flash=None):
        super().__init__(img)
        self.flash = bytearray(flash) if flash is not None else bytearray(b"\xff")*0x200000
        self.reads, self.writes, self.alerts = [], [], []
        self.failure = self.reset = self.partial = self.broken = 0
        self.fail_once = False
        self.factory = []
        self.fake(0x43620, self.read)
        self.fake(0x43874, self.write)
        self.fake(0x356e4, self.fill)
        self.fake(0x34134, self.dialog)
        for pc in (0x34284,0x342dc,0x34454,0x42cf0,0x3ce50,0x3cdc0,
                   0x3e708,0x4d18c,0x2fd3c):
            self.fake(pc, lambda *_: 0)
        self.fake(0x498e4,lambda *_: self.w(TOUCH+12,"B",2))
        for pc in (0x50fe0,0x51578,0x519e4):
            self.fake(pc, lambda *_,pc=pc: self.factory.append(pc))
        self.fake(0x67574,self.restart)
        self.call(0x3efac)
        self.w(0x42c2fe74+0xaaa0,"I",0x43000000)
        self.m.mem_write(0x43000000,b"OK\x00")

    def dialog(self, x, y, msg, style):
        self.alerts.append(bytes(self.m.mem_read(msg,70)).split(b"\0")[0])

    def restart(self,*_):
        self.reset += 1
        self.m.emu_stop()

    def fill(self,ptr,val,n,_):
        self.m.mem_write(ptr,bytes([val&255])*n)
        return ptr

    def read(self, dev, a, dst, size):
        assert not dev and 0x1eb000 <= a <= 0x200000-size and size > 0
        self.reads.append((a,size))
        if self.failure == a:
            if self.fail_once:
                self.failure = 0
            self.m.mem_write(dst, b"\xff\xff\xff\xff")
            return -1
        self.m.mem_write(dst,bytes(self.flash[a:a+size]))

    def write(self,dev,a,src,size):
        assert not dev and 0x1eb000 <= a <= 0x200000-size and not a%4096 and size == 4096
        self.writes.append(a)
        if self.broken == a:
            return -1
        self.flash[a:a+size] = self.m.mem_read(src,size)
        if self.partial == a:
            self.flash[a+size-1] ^= 128

    def run_reset(self,pc):
        self.m.reg_write(UC_ARM_REG_R0,0)
        self.m.reg_write(UC_ARM_REG_SP,SP)
        self.m.emu_start(BASE+pc,RET,count=10000000)
        assert self.reset == 1

    def select(self,i):
        self.w(SYS+0x7c0,"B",i)

    def prepare(self,i):
        self.select(i)
        self.w(SYS+0x60,"i",i*90-20)
        self.w(SYS+0x120,"i",600-i*50)
        self.w(GEN+0x2efc,"I",i*100003)

    def values(self):
        return self.r(SYS+0x60,'i'),self.r(SYS+0x120,'i'),self.r(GEN+0x2efc,'I')

    def page(self,addr):
        return self.flash[addr:addr+4096]

    def click(self,j,mode):
        self.w(0x42e64587,"B",mode)
        self.w(0x42e61ff8+0x124+10*(j-1),"B",2)
        self.call(0x55798)
        assert not self.r(0x42e61ff8+0x124+10*(j-1),"B")


def installed(img):
    t = Store(img)
    rng = random.Random(159)
    profiles = []
    for i, a in enumerate(SLOTS,1):
        saved = rng.randbytes(4096)
        t.flash[a:a+4096] = saved
        t.prepare(i)
        profiles.append(t.values())
        t.call(0x4435c)
        raw = t.page(a)
        marker, inverse, value, check = struct.unpack_from("<4I",raw,320)
        assert raw[320:324] == b"DFP1" and marker^inverse == value^check == 0xffffffff
        assert value == zlib.crc32(raw[:NATIVE])^a
        assert int.from_bytes(raw[26:30],"big",signed=True) == profiles[-1][0]
        assert int.from_bytes(raw[171:175],"big") == profiles[-1][-1]
        assert raw[NATIVE:320] == saved[NATIVE:320] and raw[336:EXT] == saved[336:EXT]
        # An unrelated use of the shared serializer cannot force another write.
        t.m.mem_write(PAGE,rng.randbytes(4096))
        t.call(0x4435c)
        assert t.page(a) == raw and t.writes == SLOTS[:i]
    t.select(3)
    t.call(0x43eec)
    t.w(SYS+0x7ac,"B",3)
    t.w(SYS+0x658,"I",45)
    t.call(0x43a80)
    t.flash[E:E+16] = struct.pack(">4I",*MAGIC)
    assert t.writes == SLOTS+[F,LANG]
    return t.flash,profiles


def startup(img,flash,profiles):
    before = ORIG.read_bytes()
    writes = []
    for adr,pc in ((E,0x43e34),(LANG,0x43ab4)):
        t = Store(before,flash)
        t.failure = adr
        if adr == E:
            t.call(pc)
        else:
            t.run_reset(pc)
        assert set(SLOTS) <= set(t.writes)
        writes.append(len(t.writes))
    assert writes == [7,11]
    for fault in [0,E,F,LANG,G,C,D,*SLOTS,0x1eb000,0x1fb000]:
        t = Store(img,flash)
        t.failure = fault
        original = t.values()
        t.call(0x44794)
        assert not t.writes and t.flash == flash and not t.reset
        assert t.values() == (original if fault == SLOTS[2] else profiles[0 if fault == F else 2])
        assert t.r(SYS+0x7ac,"B") == (2 if fault == LANG else 3)
        assert t.r(SYS+0x658,"I") == (0 if fault == LANG else 45)
        if fault == E:
            t.run_reset(0x51cf0)
            assert not t.factory and not t.writes and b"SPI error" in t.alerts[-1]
        else:
            t.call(0x51cf0)
            assert not t.factory
    t = Store(img,flash)
    t.failure, t.fail_once = E,True
    t.call(0x44794)
    t.call(0x51cf0)
    assert not t.writes and t.values() == profiles[2] and not t.reset
    assert t.reads.count((E,4096)) == 2
    for j in (0,1,6,255):
        t = Store(img,flash)
        t.flash[LANG+8] ^= 1
        if j != 1:
            t.flash[F] = j
        else:
            t.flash[LANG] = 9
        version = t.r(SYS,"I")
        t.call(0x44794)
        assert t.r(SYS,"I") == version and not t.writes and not t.reset
        assert t.values() == profiles[2 if j==1 else 0]
        assert t.r(SYS+0x7ac,"B") == (2 if j==1 else 3)
    print("Original E / B errors: 7 / 11 writes. Candidate: 0. Cold start, retries, version, 13 read faults OK.")

def service(img,flash):
    t = Store(img)
    t.call(0x44794)
    assert t.writes == SLOTS+[F,LANG]
    t.run_reset(0x51cf0)
    steps = [0x50fe0,0x51578,0x519e4]
    assert t.factory == steps and t.writes == SLOTS+[F,LANG,E,E,E]
    assert t.flash[E:E+16] == struct.pack(">4I",*MAGIC)
    for k in (1,2):
        t = Store(img,flash)
        t.flash[E:E+16] = struct.pack(">4I",0xffffffff,*MAGIC[1:k+1],*([0xffffffff]*(3-k)))
        t.call(0x44794)
        t.run_reset(0x51cf0)
        assert t.factory == steps[k:] and t.writes == [E]*(3-k)
        assert t.flash == flash
    # A missing marker with user data, an unreadable neighbour, a damaged
    # signature or an interrupted reset cannot start a second reset.
    for a in SLOTS+[F,LANG]:
        for broken in (0,1):
            t = Store(img)
            if broken:
                t.failure = a
            else:
                t.flash[a+4095] = 0xfe
            t.call(0x44794)
            t.run_reset(0x51cf0)
            assert not t.factory and not t.writes and b"SPI error" in t.alerts[0]
    t = Store(img,flash)
    t.flash[E+2] ^= 16
    t.call(0x44794)
    t.run_reset(0x51cf0)
    assert not t.factory and not t.writes
    t = Store(img,flash)
    t.call(0x44794)
    t.run_reset(0x447c8)
    assert t.writes == SLOTS[::-1]+[F,LANG] and t.flash[F] == 1 and t.flash[LANG] == 3
    assert t.flash[E:E+4096] == flash[E:E+4096]
    print("Blank storage, three factory stage calls, two interrupted stages, explicit reset and 15 protected starts OK.")


def integrity(img,flash,profiles,full):
    t = Store(img,flash)
    t.call(0x44794)
    a = SLOTS[1]
    t.select(2)
    def reject():
        t.call(0x443d4)
        assert t.r(STATUS,"B") and t.values() == profiles[2]
    checks = 0
    for j in [*range(NATIVE),*range(320,336)]:
        for bit in (range(8) if full else [j%8]):
            t.flash[a+j] ^= 1 << bit
            reject()
            t.flash[a+j] ^= 1 << bit
            checks += 1
    t.flash[a:a+4096] = t.page(SLOTS[0])
    reject()
    t.flash[a:a+4096] = b"\xff"*4096
    reject()
    bad = [0,1,2,3,4,5,13,21,22,23,24,26,30,31,32,33,34,36,40,41,42,43,45,46,47,48,49,50,
           170,171,175,179,183,202,206,214,222,230,238,246,280,284,288,292,296]
    for j in bad:
        t.flash[a:a+4096] = flash[a:a+4096]
        t.flash[a+320:a+336] = bytes(16)
        t.flash[a+j] = 0x7f if j in (5,13,26,36,179,238,246,284) else 0xff
        reject()
    t.flash[a:a+4096] = flash[a:a+4096]
    t.flash[a+320:a+336] = b"\xff"*16
    t.call(0x443d4)
    assert not t.r(STATUS,"B") and t.values() == profiles[1]
    t.w(SYS+0x7cc,"I",0x1fb000)
    n = len(t.reads)
    t.call(0x4435c)
    t.call(0x443d4)
    assert len(t.reads) == n and not t.writes and t.r(STATUS,"B")
    print(f"DFP1 {checks} bit flips, foreign and erased slots, {len(bad)} invalid legacy values and wrong address rejected.")


def cursor_edges(img,flash,profiles):
    # Corrupted cursor coordinates came from otherwise valid stock drag
    # operations. The checked page must be read before any correction.
    a = SLOTS[1]
    groups = [(53,SYS+0x808,12,938),(61,SYS+0x810,12,488),
              (194,0x42e68668+0x5c,0,965),(309,0x42e180c8+0xac64,2,865)]
    tested = 0
    for sealed in (False,True):
        t = Store(img,flash)
        t.select(2)
        for below,above in [(0,0),(-48,971),(-2**31,2**31-1),(38,192)]:
            for reverse in [False,True]:
                raw = [below,above][::(-1 if reverse else 1)]
                for field,_,_,_ in groups:
                    struct.pack_into('>ii',t.flash,a+field,*raw)
                if sealed:
                    check = zlib.crc32(t.flash[a:a+NATIVE])^a
                    struct.pack_into('<II',t.flash,a+328,check,0xffffffff^check)
                else:
                    t.flash[a+320:a+336] = bytes(16)
                original = t.page(a)
                t.call(0x443d4)
                assert not t.r(STATUS,"B") and t.values() == profiles[1]
                for field,addr,lo,hi in groups:
                    for j,v in enumerate(raw):
                        assert t.r(addr+4*j,'i') == min(hi,max(lo,v)), (hex(addr),j,v)
                        tested += 1
                assert not t.writes and t.page(a)==original
        for field,addr,lo,hi in groups:
            t.w(addr,'ii',-1234,10000)
        t.call(0x4435c)
        raw = t.page(a)
        assert not t.r(STATUS,"B") and t.writes == [a]
        assert zlib.crc32(raw[:NATIVE])^a == struct.unpack_from('<I',raw,328)[0]
        for field,addr,lo,hi in groups:
            assert struct.unpack_from('>2i',raw,field)==(lo,hi)
    print(f"Grid, FFT and Bode marker stops: {tested} restored, no flash writes on load, explicit saves sealed.")


def menu(img,flash,profiles):
    t = Store(img,flash)
    t.call(0x44794)
    for i in [3,4,1,2,5]:
        t.click(i,2)
        assert t.alerts.pop() == b"OK" and t.values() == profiles[i-1]
        assert t.r(SYS+0x7c0,"B") == 3 and not t.writes
        t.click(i,1)
        assert t.alerts.pop() == b"OK" and not t.writes
    t.click(1,3)
    assert t.writes == [F] and t.flash[F] == 1 and t.values() == profiles[0]
    t.failure = SLOTS[2]
    t.click(3,3)
    assert b"SPI" in t.alerts[-1] and t.writes == [F] and t.values() == profiles[0]
    t.failure = 0
    t.broken = SLOTS[3]
    t.click(4,1)
    assert b"SPI" in t.alerts[-1] and t.page(SLOTS[3]) == flash[SLOTS[3]:SLOTS[3]+4096]
    t.partial = SLOTS[4]
    t.click(5,1)
    assert b"SPI" in t.alerts[-1] and t.r(SYS+0x7c0,"B") == 1
    for pc,a,n in ((0x43a80,LANG,9),(0x43eec,F,1),(0x43c68,C,14724),
                   (0x43d54,D,6016),(0x4472c,G,12)):
        t = Store(img,flash)
        t.call(0x44794)
        t.w(SYS+0x7ac,"B",1)
        t.select(4)
        m = (n+4095)&~4095
        t.flash[a:a+m] = random.Random(a).randbytes(m)
        original = bytes(t.flash[a:a+m])
        t.failure = a
        t.call(pc)
        assert not t.writes and t.r(STATUS,"B")
        t.failure = 0
        t.call(pc)
        assert not t.r(STATUS,"B") and t.writes == list(range(a,a+m,4096))
        assert t.flash[a+n:a+m] == original[n:]
        t.call(pc)
        assert t.writes == list(range(a,a+m,4096))
    print("Save, read, startup selection, failed read/write and readback, 5 record types and unchanged-sector skips OK.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--matrix", action="store_true")
    img = OUT.read_bytes()
    flash,profiles = installed(img)
    startup(img,flash,profiles)
    service(img,flash)
    integrity(img,flash,profiles,parser.parse_args().matrix)
    cursor_edges(img,flash,profiles)
    menu(img,flash,profiles)


if __name__ == "__main__":
    main()
