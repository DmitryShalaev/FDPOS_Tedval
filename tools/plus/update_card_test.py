"""Execute application-side SD discovery and validation against RAM sectors.

Uses the application and its own FatFs on simulated removable media. The
flash flag, reset and deletion calls are trapped and never reach hardware.
"""
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R1, UC_ARM_REG_SP

from plus.armtest import BASE, SP, RET
from plus.module_arm import STATE
from plus.module_test import example
from plus.pack import PLUS_SHA, SHA, sha
from plus.paths import ORIG, OUT
from plus.sd_test import BLOCK, BUFFER, FILE, PATH, BootCard, CardBench

SCAN = 0x4F134
MODULE = b"/SCOPE.MOD"


def format_card(image):
    blocks = {}
    t = CardBench(image, blocks)
    assert not t.call(0x49BB4) and not t.call(0x49B80)
    return t


def list_root(t):
    t.m.mem_write(PATH,b"0:\0")
    assert t.call(0x5AA2C,FILE,PATH) == 0
    names = []
    while True:
        assert t.call(0x5AB48,FILE,BUFFER) == 0
        record = bytes(t.m.mem_read(BUFFER,282))
        name = record[26:].split(b"\0")[0]
        if not name:
            break
        names.append(name)
        assert len(names) < 300
    assert t.call(0x5AB20,FILE) == 0
    return names


def check_case(image, previous):
    t = format_card(image)
    # A true 8.3 entry uses separate FAT case bits for name and extension.
    # A mixed-case component also exercises the long-name branch.
    names = [b"a.ISO",b"B.iso",b"test01.MOD",b"abc1234.TXT",b"other",b"Mixed.IsO"]
    for n in range(1,9):
        for e in range(1,4):
            for a,x in ((b"c",b"E"),(b"D",b"f"),(b"g",b"h"),(b"J",b"K")):
                names.append(a*n+b"."+x*e)
    for name in names:
        t.write_file(b"/"+name,b"data")
    old = list_root(BootCard(previous,t.blocks))
    assert old[:4] == [b"a.iso",b"B.ISO",b"test01.moD",b"abc1234.tXT"],old
    assert list_root(BootCard(image,t.blocks)) == names
    print("FatFs on RAM sectors:",len(names),"case round trips, corrected",sum(x!=y for x,y in zip(names,old)))


def scan(t, new, reject_flag=False):
    # The long checksum loop needs a higher instruction budget than Bench.call.
    operations = []
    # In the stock v0.2.7 scanner FatFs receives a null byte-count
    # pointer. Expose a monitored page on the legacy run only. The new
    # scanner must complete with this page entirely unmapped.
    zero_writes = []
    if not new:
        t.m.mem_map(0,4096)
        def record(cpu, access, addr, size, value, *_):
            zero_writes.append((cpu.reg_read(UC_ARM_REG_PC),addr,size))
        t.m.hook_add(UC_HOOK_MEM_WRITE,record,begin=0,end=4095)
    def track(cpu, pc, *_):
        if pc == BASE+0x59B8C:
            name = bytes(cpu.mem_read(cpu.reg_read(UC_ARM_REG_R1),256)).split(b"\0")[0]
            operations.append(("open",name))
        if pc == BASE+0x5AB48 and new:
            assert "close" not in operations
        if pc == BASE+0x5AB20:
            operations.append("close")
    for pc in (0x59B8C,0x5AB48,0x5AB20):
        t.m.hook_add(UC_HOOK_CODE,track,begin=BASE+pc,end=BASE+pc)

    def simulate_flag(chip, sector, pointer, size):
        assert (chip,sector,size) == (0,0xA8000,4096)
        assert bytes(t.m.mem_read(pointer,size)) == bytes(size)
        operations.append("flag")
        return -1 if reject_flag else 0

    t.fake(0x43874,simulate_flag)
    t.fake(0x67574,lambda *_: operations.append("reset"))
    t.fake(0x5AD8C,lambda *_: operations.append("remove"))
    t.m.reg_write(UC_ARM_REG_SP,SP)
    t.m.reg_write(UC_ARM_REG_LR,RET)
    t.m.emu_start(BASE+SCAN,RET,count=60_000_000)
    assert t.m.reg_read(UC_ARM_REG_PC)==RET and t.m.reg_read(UC_ARM_REG_SP)==SP
    assert not t.writes
    if not new:
        assert len(zero_writes) == 62
        assert set(zero_writes) == {(BASE+0x59F94,0,4),(BASE+0x5A07C,0,4)}
    return operations

def process(image, previous):
    mod = example("glitch")
    name = OUT.name.encode("ascii")
    prior = b"FDPOS_Tedval_v0_2_7.iso"
    for running,target,iso in ((previous,name,image),(image,name,image),(image,prior,previous)):
        for first in (False,True):
            t = format_card(running)
            if first:
                t.write_file(b"/"+target,iso)
            t.write_file(MODULE,mod)
            t.write_file(b"/USER.CAL",b"cal")
            if not first:
                t.write_file(b"/"+target,iso)
            original = t.blocks.copy()
            guest = BootCard(running,t.blocks)
            assert scan(guest,running==image)==["close",("open",target),"flag","reset"]
            assert t.blocks == original and guest.read_file(MODULE,612)==mod
            assert guest.read_file(b"/USER.CAL",3)==b"cal"
    print("Application scan: v0.2.7 -> T10, T10 -> T10, T10 -> v0.2.7, module before/after ISO OK")

    # The scanner must not treat a directory, the module, or an inactive
    # name as the candidate. A bad image may not block ordinary boot.
    t = format_card(image)
    t.m.mem_write(PATH,b"/subdir.iso\0")
    assert t.call(0x5AED4,PATH)==0
    t.write_file(MODULE,mod)
    for other in (b"partial.iso.tmp",b"prior.v2.iso",b"temp1.ISO",b"DPOS350P_Plus_T9-d4951fb2.bak"):
        t.write_file(b"/"+other,b"inactive")
    guest = BootCard(image,t.blocks)
    assert scan(guest,True)==["close"]
    assert guest.boot() and guest.r(STATE+8,"I")==1 and not guest.writes
    t.write_file(b"/"+name,image)
    assert scan(BootCard(image,t.blocks),True)==["close",("open",name),"flag","reset"]
    assert scan(BootCard(image,t.blocks),True,reject_flag=True)==["close",("open",name),"flag"]
    # Fail one sector each in the header, payload and final partial read.
    for offset in (0,0x51000,len(image)//BLOCK*BLOCK):
        marker = image[offset:offset+BLOCK]
        sector, = (i for i,chunk in t.blocks.items() if chunk.startswith(marker))
        guest = BootCard(image,t.blocks)
        guest.fail_read = sector
        assert scan(guest,True)==["close",("open",name)]
        assert guest.fail_read is None and guest.boot() and guest.r(STATE+8,"I")==1
        assert not guest.writes and guest.read_file(MODULE,612)==mod
    for data in (image[:64],image[:-1],image[:-1]+bytes([image[-1]^1])):
        t.write_file(b"/"+name,data)
        guest = BootCard(image,t.blocks)
        assert scan(guest,True)==["close",("open",name)]
        assert guest.boot() and guest.r(STATE+8,"I")==1 and not guest.writes
        assert guest.read_file(b"/"+name,len(data))==data
    print("ARM FatFs scan: directories, temporary names, 3 sector faults, truncated and damaged files OK")


if __name__ == "__main__":
    image = OUT.read_bytes()
    previous = ORIG.read_bytes()
    assert sha(image) == PLUS_SHA and sha(previous) == SHA
    check_case(image,previous)
    process(image,previous)
