"""T10b: select just one optional .MOD using the actual guest FAT and touch handler."""

import struct
from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_R1, UC_ARM_REG_R2

from plus.armtest import BASE, SYS, TOUCH
from plus.compare_test import Signals
from plus.module_arm import STATE
from plus.module_test import alter, example
from plus.pack import PLUS_SHA, sha
from plus.paths import OUT
from plus.scope_module import decode_report
from plus.sd_test import PATH, BootCard
from plus.update import MODULE_FILES
from plus.update_card_test import format_card, list_root


EVENTS = STATE + 4096
MENU, ON, OFF, BACK = (89, 414), (643, 475), (445, 474), (688, 81)
NEXT, PREV = (286, 479), (66, 474)


def entry(row):
    return 125, 141 + row*53


def mount(image, items):
    writer = format_card(image)
    for name, data in items:
        path = ("/" + name).encode("ascii")
        if data is None:
            writer.m.mem_write(PATH, path+b"\0")
            assert writer.call(0x5AED4, PATH) == 0
        else:
            writer.write_file(path, data)
    return writer


class TestCard(BootCard):
    def __init__(self, image, blocks):
        super().__init__(image, blocks)
        self.files, self.dirs, self.transfers = [], [], []
        self.original = blocks.copy()

        def trace(cpu, pc, size, data):
            if pc == BASE+0x59B8C:
                name = bytes(cpu.mem_read(cpu.reg_read(UC_ARM_REG_R1), 128)).split(b"\0")[0]
                self.files.append((name, cpu.reg_read(UC_ARM_REG_R2)))
            if pc == BASE+0x5AA2C:
                self.dirs.append("open")
            if pc == BASE+0x5AB20:
                self.dirs.append("close")

        for addr in [0x59B8C, 0x5AA2C, 0x5AB20]:
            self.m.hook_add(UC_HOOK_CODE, trace, begin=BASE+addr, end=BASE+addr)
        self.fake(0x13128, self.receive)
        self.m.ctl_flush_tb()
        assert self.boot()
        assert [(n,w) for n,w in self.files if n.upper().endswith(b".MOD")] == [(b"/SCOPE.MOD", 1)]
        assert not self.dirs
        self.files.clear()
        self.c = self.panel["catalog"]
        self.w(SYS+0x3c, "B", 1)
        self.w(TOUCH+24, "9B", 5,4,1,2,3,4,5,0,0)

    def receive(self, ptr, size, length, unused):
        assert size == length == 144
        self.transfers.append(bytes(self.m.mem_read(ptr, size)))

    def report(self):
        n = len(self.transfers)
        self.extension("modReport")
        assert len(self.transfers) == n+1
        return decode_report(self.transfers[-1])

    def touch(self, xy, release=None):
        x,y = xy
        a,b = release or xy
        for ev in (1, 2):
            self.w(TOUCH, "6H2B", x,y,x,y,a,b,ev,0)
            assert self.extension("panelTouch"), (ev,xy,release)
        assert not self.writes and self.blocks == self.original

    def drift_back(self, xy):
        x,y = xy
        for a,b,ev in ((x,y,1), (x+45,y-34,0), (x,y,0), (x,y,2)):
            self.w(TOUCH,"6H2B",a,b,x,y,x,y,ev,int(ev!=2))
            assert self.extension("panelTouch")
        assert not self.writes and self.blocks == self.original

    def start(self):
        self.w(TOUCH+24, "9B", 11,5,1,2,3,4,5,11,0)
        self.touch(MENU)
        assert self.r(self.c,"I") == 1

    def names(self):
        return [bytes(self.m.mem_read(self.c+32+32*k, 32)).split(b"\0")[0].decode("ascii")
                for k in range(self.r(self.c+8,"I"))]

    def closed(self, root=5):
        assert self.r(TOUCH+24,"B") == root
        assert not any(self.m.mem_read(self.c,840))
        assert not self.writes and self.blocks == self.original

    def choose(self, i, expected=1):
        name = self.names()[i]
        before = self.runtime()
        files = len(self.files)
        self.touch(entry(i))
        assert self.files[files:] == [(("/"+name).encode(),1)]
        assert self.runtime() == before
        assert self.r(self.c+24,"I") == i+1
        assert self.r(self.c+28,"I") == expected, (name, self.r(self.c+28,"I"),expected)
        if expected != 1:
            assert not any(self.m.mem_read(self.c+224,616))

    def runtime(self):
        return bytes(self.m.mem_read(STATE,4096))

    def check_active(self, data, flags):
        assert self.r(STATE,"I") == flags
        self.report()
        pkt = self.transfers[-1]
        assert pkt[4] == bool(data)
        if data:
            assert pkt[8:12] == data[-4:] and pkt[24:40] == data[16:32]
            assert pkt[6] & 1 == data[6] and pkt[5] == data[5]
            assert not pkt[7] and not any(pkt[12:24])
        else:
            assert not any(pkt[5:136]) and not any(pkt[140:])


def pages(image):
    ripple = example("ripple")
    valid = ["read me.MoD", "X"*27+".MOD"] + [f"v{i:02}.mod" for i in range(12)]
    writer = mount(image, [("Notes.txt",b"OK"), ("Subdir.MOD",None), ("Subdir.MOD/test.MOD",ripple),
                           ("X"*28+".MOD",ripple), ("other.mod.bin",ripple),
                           *((k,ripple) for k in valid)])
    disk = [name.decode() for name in list_root(writer)]
    expected = [n for n in disk if n.lower() in [k.lower() for k in valid]]
    assert len(expected) == 14
    dev = TestCard(image, writer.blocks)
    dev.check_active(None,0)
    dev.start()
    original = dev.runtime()
    assert dev.r(dev.c+20,"I") == 1  # long name skipped, no alias
    assert dev.names() == expected[:6]
    for step, i in [(NEXT,6), (NEXT,12), (NEXT,12), (PREV,6), (PREV,0), (PREV,0)]:
        dev.touch(step)
        assert dev.names() == expected[i:i+6]
    assert not dev.files and dev.dirs == ["open","close"]*5
    dev.touch(entry(0), entry(1))
    dev.touch((614,78), (600,78))
    dev.touch(ON)
    dev.touch(OFF)
    assert not dev.files and dev.runtime() == original and dev.r(dev.c,"I")
    dev.choose(0)
    dev.touch(ON,(640,388))
    assert dev.runtime() == original
    dev.touch(BACK)
    dev.closed(11)
    assert dev.runtime() == original
    dev.touch(MENU)
    dev.choose(1)
    dev.touch(ON)
    dev.closed()
    dev.check_active(ripple,9)
    assert len(dev.files) == 2
    TestCard(image, writer.blocks).check_active(None,0)
    print("On-demand .MOD: actual FAT, nested files, mixed case, 31/32 chars, 3 pages, cancelled taps, reboot OK")

def faults(image):
    ripple, pwm = example("ripple"), example("pwm")
    damaged = [(b"",3), (pwm[:-1],3), (pwm+b"x",3), (alter(pwm,4,b"\x04"),4),
               (alter(pwm,40,b"X",False),5), (alter(pwm,16,b"A"*16),6),
               (alter(pwm,352,b"\xff"),7)]
    writer = mount(image,[("SCOPE.MOD",ripple),("PWM.MOD",pwm),
                          *((f"bad{n}.mod",buf) for n,(buf,_) in enumerate(damaged))])
    dev = TestCard(image, writer.blocks)
    dev.start()
    original = dev.runtime()
    for i,(_,error) in enumerate(damaged,2):
        if i==6:
            dev.touch(NEXT)
        dev.choose(i%6,error)
        dev.touch(ON)
        assert dev.r(dev.c,"I") and dev.runtime() == original
    dev.touch(PREV)
    for part in (pwm[:512], pwm[512:]):
        dev.fail_read = next(k for k,v in writer.blocks.items() if v.startswith(part))
        dev.choose(1,2)
        assert dev.fail_read is None and dev.runtime() == original
        dev.touch(ON)
    dev.choose(1)
    dev.touch((903,392))  # dismiss the picker; do not activate or close Measure
    dev.closed(11)
    assert dev.runtime() == original
    dev.touch(MENU)
    dev.fake(0x59B8C,lambda *_:4)   # gone since the directory read
    dev.m.ctl_flush_tb()
    dev.choose(1,0)
    dev.touch(ON)
    assert dev.r(dev.c,"I") and dev.runtime() == original
    dev.touch(BACK)
    dev.closed(11)

    for func in (0x5AA2C, 0x5AB48, 0x5AB20):
        dev = TestCard(image,writer.blocks)
        dev.fake(func,lambda *_:1)
        dev.m.ctl_flush_tb()
        dev.start()
        assert dev.r(dev.c+16,"I")==1 and not dev.names()
        assert dev.dirs == (["open"] if func == 0x5AA2C else ["open","close"])
        dev.touch(ON)
        dev.touch(BACK)
        dev.check_active(ripple,9)

    dev = TestCard(image,writer.blocks)
    reads = []
    def repeat(dirptr, info, *unused):
        reads.append(dirptr)
        dev.m.mem_write(info,bytes(26)+b"sample.bin\0")
    dev.fake(0x5AB48,repeat)
    dev.m.ctl_flush_tb()
    dev.start()
    assert len(reads)==4096 and dev.r(dev.c+16,"I")==2 and not dev.names()
    assert dev.dirs==["open","close"] and not dev.files
    dev.touch(BACK)
    dev.check_active(ripple,9)
    print("On-demand .MOD: invalid size/version/CRC/labels/opcode, vanished file, two bad sectors,")
    print("  failed directory open/read/close and bounded 4096-entry scan leave the prior module intact")


def watch(image):
    glitch, gain, power, ripple = [example(k) for k in ("glitch","gain","power","ripple")]
    hidden = alter(power,6,b"\0")
    writer = mount(image,[("SCOPE.MOD",ripple), ("GLITCH.MOD",glitch), ("GAIN.MOD",gain),
                          ("HIDDEN.MOD",hidden), ("WATCH.MOD",alter(glitch,7,b"\x02"))])
    dev = TestCard(image,writer.blocks)
    dev.check_active(ripple,9)
    # Independently selected CH2/CH1 and ACQ configuration, armed for stop.
    dev.w(STATE, "I", 9|4)
    dev.extension("eventReset", 1, 200)
    dev.w(EVENTS+32, "I", 1)
    watch_state = lambda: tuple(dev.r(EVENTS+i,"I") for i in [12,16,32])
    assert watch_state()==(1,200,1)
    dev.start()
    dev.drift_back(entry(1))
    assert not dev.files
    dev.choose(1)
    assert watch_state()==(1,200,1)
    dev.drift_back(ON)
    dev.drift_back(OFF)
    assert dev.r(dev.c,"I")==1 and watch_state()==(1,200,1)
    dev.check_active(ripple,15)
    dev.touch(BACK)
    dev.touch(MENU)
    dev.choose(2)
    dev.touch(ON)
    dev.closed()
    dev.check_active(gain,7)
    assert watch_state()==(1,200,1)
    # A different threshold takes effect only at confirmation.
    dev.start()
    dev.choose(1)
    assert watch_state()==(1,200,1)
    dev.touch(ON)
    dev.closed()
    dev.check_active(glitch,7)
    assert watch_state()==(1,40,0)
    dev.w(EVENTS+32, "I", 1)
    for i,data,flags in [(3,hidden,15), (1,glitch,7), (0,ripple,15)]:
        dev.start()
        dev.choose(i)
        dev.touch(ON)
        dev.closed()
        dev.check_active(data,flags)
        assert watch_state()==(1,40,1)
    dev.start()
    dev.choose(4)
    dev.touch(ON)
    assert watch_state()==(2,40,0)
    dev.w(EVENTS+32, "I", 1)
    dev.start()
    dev.touch(OFF)
    dev.closed()
    dev.check_active(None,6)
    assert watch_state()==(2,40,1)
    TestCard(image,writer.blocks).check_active(ripple,9)
    print("On-demand .MOD: Compare/ACQ/stop arm retained, explicit ACQ replacement, hidden RAW, disable and reboot OK")

def manual(image):
    from unicorn import UC_HOOK_MEM_WRITE
    choices = [(name,example(key)) for key,name in MODULE_FILES.items()]
    writer = mount(image,choices)
    dev = TestCard(image,writer.blocks)
    assert not dev.r(STATE,"I") and not dev.r(STATE+8,"I")
    assert all(data not in image for name,data in choices)
    # First show that a corrupt startup file does not prevent manual selection.
    invalid = TestCard(image,mount(image,[("SCOPE.MOD",b"old"), *choices]).blocks)
    assert invalid.r(STATE+8,"I")==3 and not invalid.r(STATE,"I")
    invalid.start()
    invalid.choose(1)
    invalid.touch(ON)
    invalid.closed()
    invalid.check_active(choices[0][1],1)

    bus = Signals(image)
    for i,(name,data) in enumerate(choices):
        dev.start()
        for _ in range(i//6):
            dev.touch(NEXT)
        assert dev.names()[i%6] == name
        dev.choose(i%6)
        before = dev.report()
        # At a file replacement, take an intermediate RAM image of the
        # active program and ask a second guest to service the DME1 IRQ.
        saved = []
        def halfway(cpu, access, addr, size, value, _):
            if not saved:
                saved.append(bytes(cpu.mem_read(STATE,4096)))
        file = dev.runtime().find(b"SCM1")
        if file>=0:
            hook = dev.m.hook_add(UC_HOOK_MEM_WRITE,halfway,begin=STATE+file+60,end=STATE+file+75)
            dev.m.ctl_flush_tb()
        dev.touch(ON)
        dev.closed()
        if file>=0:
            dev.m.hook_del(hook)
            assert saved
            invalid.w(TOUCH+24,"9B",11,5,1,2,3,4,5,11,0)
            invalid.m.mem_write(STATE,saved[0])
            assert invalid.report()==before
        assert len(dev.files)==i+1
        report = dev.report()
        assert report["status"]==1 and report["crc"]==struct.unpack_from("<I",data,608)[0]
        assert report["updates"]==0 and all(row["value"] is None for row in report["outputs"])
        assert report["stopped"]
        active = dev.r(STATE,"I")
        assert active & 1 and bool(active & 8) == (name in ["RIPPLE.MOD","POWER.MOD","PAIR.MOD"])
        # Continue with the real acquisition loop. Only the peripheral
        # signal source is simulated. Both guests run the same ISO bytes.
        bus.m.mem_write(STATE,bytes(dev.m.mem_read(STATE,8192)))
        bus.wave = lambda i,k,n: [8000 if j%80<40 else 24000 for j in range(n)]
        bus.capture(16)
        fresh = decode_report(bus.request(0x60,2,144))
        assert fresh["updates"]==1 and fresh["crc"]==report["crc"] and fresh["active"]
        assert any(row["value"] is not None for row in fresh["outputs"]),fresh
        if name=="PWM.MOD":
            assert [v["value"] for v in fresh["outputs"]]==[5937.5,50,None,0]
    assert len(dev.files)==len(choices)
    # No automatic selection is saved even if the same card remains inserted.
    TestCard(image,writer.blocks).check_active(None,0)
    print(f"On-demand .MOD: {len(choices)} independent files, manual recovery, DME1 during replacement and fresh frames OK")


def staged(image):
    ripple,pwm,gain = [example(k) for k in ("ripple","pwm","gain")]
    writer = mount(image,[("SCOPE.MOD",ripple), ("PWM.MOD",pwm)])
    dev = TestCard(image,writer.blocks)
    dev.start()
    dev.choose(1)
    # The card changes after preview. No second open is allowed at
    # confirmation. Only the reviewed bytes may become the active file.
    writer.write_file(b"/PWM.MOD",gain)
    dev.original = writer.blocks.copy()
    dev.touch(ON)
    dev.closed()
    assert dev.files == [(b"/PWM.MOD",1)]
    dev.check_active(pwm,1)
    dev.start()
    dev.choose(1)
    dev.w(dev.c+224+608,"I",0)  # damage staged RAM after preview
    dev.touch(ON)
    assert dev.r(dev.c,"I")==1
    dev.touch(BACK)
    dev.check_active(pwm,1)
    print("On-demand .MOD: card change after preview, damaged staging buffer and no re-open at confirmation OK")


def main():
    image=OUT.read_bytes()
    assert sha(image)==PLUS_SHA
    for test in (pages, faults, watch, manual, staged):
        test(image)


if __name__=="__main__":
    main()
