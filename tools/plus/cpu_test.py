"""Differential checks of the local R21 adapters with opcodes linked into Plus.

Run after building, with the simulator files and Node installed. Normal
usage from tools: python -B -m plus.cpu_test. Neither emulator needs USB.
"""
import argparse
import collections
import json
import math
import random
import re
import shutil
import struct
import subprocess
from pathlib import Path

from unicorn import UC_ARCH_ARM, UC_HOOK_MEM_READ, UC_MODE_ARM, Uc, arm_const as ac
from plus.paths import BUILD, ROOT

BASE = 0x40000000
GENERAL = [ac.UC_ARM_REG_R0+i for i in range(13)] + [ac.UC_ARM_REG_SP, ac.UC_ARM_REG_LR]
VFP = [ac.UC_ARM_REG_D0+i for i in range(32)]
REGS = GENERAL + VFP + [ac.UC_ARM_REG_CPSR, ac.UC_ARM_REG_FPSCR, ac.UC_ARM_REG_PC]
ELFS = ("base_fixes", "bode", "gate", "panel", "pc")


def listings(directory):
    for name in ELFS:
        if directory:
            yield (directory / (name+".assembly")).read_text(encoding="utf-8")
        else:
            tool = shutil.which("arm-none-eabi-objdump")
            if not tool:
                raise RuntimeError("Add the GNU Arm toolchain to PATH")
            yield subprocess.check_output([tool, "-d", "-Mreg-names-std", BUILD / (name+".elf")],
                                          encoding="utf-8")


def instructions(directory):
    # Replay arithmetic and VFP in isolation. Branches, calls and IT execution
    # are tested in the end-to-end harnesses. Retain the PC alignment for VLDR.
    prefixes = ("v", "mov", "add", "sub", "adc", "sbc", "rsb", "mul", "ml", "sml", "smu", "um", "usub", "sel",
                "udiv", "sdiv", "ubfx", "sbfx", "bfi", "bfc", "mvn", "orn", "bic", "orr",
                "and", "eor", "tst", "teq", "cmn", "cmp", "lsr", "lsl", "asr", "ror",
                "sxt", "uxt", "ssat", "usat", "clz", "rbit", "rev", "strd", "ldrd", "dsb", "dmb")
    pattern = re.compile(r"^([0-9a-f]{8}):\s+([0-9a-f]{4}(?: ?[0-9a-f]{4})?)\s*\t([^\s.][^\t]+)\s*(.*)")
    unique = {}
    seen = 0
    for text in listings(directory):
        for line in text.splitlines():
            m = pattern.match(line)
            if not m:
                continue
            addr, words, op, args = m.groups()
            if not op.startswith(prefixes) or re.match(r"pc\b",args):
                continue
            thumb = len(words)!=8
            offset = 0x800 + (int(addr,16) & 2)
            code = b"".join(bytes.fromhex(word)[::-1] for word in words.split())
            memory = op.startswith(("vld","vst","vpush","vpop","strd","ldrd"))
            if not memory:
                offset = 0x800
            key = (thumb, code, offset)
            register_offset = re.search(r"\[\w+, -?r(\d+)\]",args)
            unique[key] = dict(offset=offset, thumb=thumb, code=code.hex(), op=op,
                               index=int(register_offset[1]) if register_offset else None,
                               detail=line.split("@")[0].strip(), memory=memory)
            seen += 1
    assert len(unique)>800, "Incomplete disassembly"
    print(f"{seen} A32/T32 scalar/DSP/VFP instructions: {len(unique)} distinct cases in 5 ELFs.")
    return list(unique.values())


def samples(memory):
    rng = random.Random(351)
    for i, (n, ge) in enumerate(((0,3),(10,12),(7,5),(13,10),(2,0),(15,15),(9,9),(6,6))):
        reg = [rng.getrandbits(32) for _ in range(15)]
        if i==0:
            reg = [0,1,0x7fffffff,0x80000000,0xffffffff,0x7fff8000,0x80007fff,255,0,31,32,63,64,0,0x12345678]
        if i==1:
            reg = [0,0xffff,0x87654321,0x12345678,2,3,7,9,0xfffffffe,0x3f800000,
                   0xffff0000,1,0xcccccccc,0x11111111,0x80008000]
        if memory:
            reg = [BASE+0x1800+4*j for j in range(15)]
        lanes = []
        for j in range(32):
            # Two finite singles sharing each double. Include both signs
            # and fractional bits for conversions and multiply-accumulates.
            lo = rng.choice([.15625,-.75,1.3,1e-8,6.,-32768.,12345.25])
            hi = rng.choice([.5,-1.5,2.,-.25,1.75,2.25,-2.5])
            if i==2:
                lo,hi = 0.,float(1 + j % 4)
            if i==3:
                lo,hi = .125,-.125
            if i==4:
                lo,hi = -0.,0.
            if i==5:
                lo,hi = 1.75,3.75
            if i>=6:
                # Both 32- and 64-bit infinities, NaNs, signed zero,
                # subnormals and inputs that saturate integer conversion.
                pool = (0,0x80000000,1,0x80800000,0x7f800000,0xff800000,0x7fc00001,0x7fefffff,
                        0x7ff00000,0xfff00000,0x7fffffff,0x7f7fffff,0x4f000000,0x80000001,0x000fffff)
                lanes.extend(rng.choices(pool,k=2))
                continue
            lanes.extend(struct.unpack("<II",struct.pack("<ff",lo,hi)))
        yield dict(reg=reg,lanes=lanes,ge=ge,psr=n,fpscr=15-n)


def ge_mask(n):
    value = sum(255<<(8*i) for i in range(4) if n&(1<<i))
    return value-(1<<32) if value >= 1<<31 else value


def reference(m, case, seed, memory):
    addr = BASE+case["offset"]
    code = bytes.fromhex(case["code"])
    m.mem_write(BASE,memory)
    m.mem_write(addr,code)
    m.ctl_remove_cache(addr,addr+len(code))
    doubles = struct.unpack("<32Q",struct.pack("<64I",*seed["lanes"]))
    # Set ARM mode first so LR and SP refer to the correct register bank.
    m.reg_write(ac.UC_ARM_REG_CPSR,0x13 | seed["psr"]<<28 | seed["ge"]<<16)
    m.reg_write_batch(list(zip(GENERAL+VFP,seed["reg"]+list(doubles))))
    if case["index"] is not None:
        m.reg_write(GENERAL[case["index"]],24)
    m.reg_write(ac.UC_ARM_REG_FPSCR,0x02000000 | seed["fpscr"]<<28)
    try:
        m.emu_start(addr+int(case["thumb"]),addr+len(code),count=case.get("steps",1))
    except Exception as e:
        raise RuntimeError(case["detail"]) from e
    state = m.reg_read_batch(REGS)
    cpsr, fpscr, pc = state[-3:]
    assert pc == addr+len(code),case["detail"]
    words = struct.unpack("<64I",struct.pack("<32Q",*state[15:-3]))
    diff = {}
    for key, before, after in (("r",seed["reg"],state[:15]),("s",seed["lanes"],words)):
        for i,(a,b) in enumerate(zip(before,after)):
            if a!=b:
                diff[f"{key}{i}"]=b
    if cpsr>>28 != seed["psr"]:
        diff["nzcv"]=cpsr>>28
    if fpscr>>28 != seed["fpscr"]:
        diff["fpscr"]=fpscr>>28
    if cpsr&(1<<27):
        diff["q"]=1
    ge = (cpsr>>16)&15
    if ge != seed["ge"]:
        diff["geMask"]=ge_mask(ge)
    recorded = m.mem_read(BASE+0x1000,0x1000)
    if recorded != memory[0x1000:]:
        for pos in range(0,0x1000,4):
            if recorded[pos:pos+4] != memory[0x1000+pos:0x1004+pos]:
                diff["m"+str(0x1000+pos)] = struct.unpack_from("<I",recorded,pos)[0]
    return diff


def sequence_checks(m, memory, seeds):
    """Check both models against arithmetic independent of instruction decoding."""
    first = len(seeds)
    rng = random.Random(300)
    # Force carry, borrow, signed overflow and unsigned wrap at both word
    # boundaries. The high word sets Z even when the low word is nonzero.
    values = [0, 1, (1<<31)-1, 1<<31, (1<<32)-1, 1<<32, (1<<63)-1, 1<<63, (1<<64)-1]
    inputs = [(x,y) for x in values for y in values]
    inputs += [(rng.getrandbits(64),rng.getrandbits(64)) for _ in range(96)]
    floats = (0., -0., 1., -1., 1e-40, float("inf"), -float("inf"), float("nan"))
    for i, (x,y) in enumerate(inputs):
        reg = [rng.getrandbits(32) for _ in range(15)]
        reg[0:4] = [x & 0xffffffff,x>>32,y & 0xffffffff,y>>32]
        f = floats[i % len(floats)]
        g = floats[i // len(floats) % len(floats)]
        lanes = list(struct.unpack("<4I",struct.pack("<dd",f,g)))+[0]*60
        seeds.append(dict(reg=reg,lanes=lanes,ge=0,psr=i%16,fpscr=(i+1)%16))

    def signed(x, bits):
        return x-(1<<bits) if x >= 1<<(bits-1) else x

    def delta(seed, changes):
        result = {}
        for name,value in changes.items():
            old = seed["reg"][int(name[1:])] if name.startswith("r") else seed.get("psr" if name=="nzcv" else name,0)
            if value!=old:
                result[name]=value
        return result

    # Encodings are in CPU fetch order. The expected values below are
    # built using whole 64-bit operands and the mathematical result.
    programs = [
        ("plus",False,(0xe0904002,0xe0b15003)), ("plus",True,(0xeb10,0x0402,0xeb51,0x0503)),
        ("minus",False,(0xe0504002,0xe0d15003)), ("minus",True,(0xebb0,0x0402,0xeb71,0x0503)),
        ("cmp",False,(0xeeb40b41,0xeef1fa10)), ("cmp",True,(0xeeb4,0x0b41,0xeef1,0xfa10)),
        ("fpscr",False,(0xeee10a10,0xeef14a10)), ("fpscr",True,(0xeee1,0x0a10,0xeef1,0x4a10)),
        ("max",False,(0xe65ecf70,0xe68e0fb0)), ("min",True,(0xfad5,0xfe44,0xfaa4,0xf485)),
        ("endian",True,(0xba04,0xba55)), ("signed_rev",True,(0xbac6,0xbad7)),
        ("ctz",True,(0xfa90,0xf4a0,0xfab4,0xf584)),
        # T32 SBFX, two polar single bits, interior field and whole word.
        ("signs",True,(0xf340,0x0400,0xf341,0x75c0)),
        ("fields",True,(0xf342,0x1450,0xf343,0x051f)),
        # SSAT r4,#16,r0 and USAT r5,#16,r2, including sticky Q.
        ("saturate",False,(0xe6af4010,0xe6f05012)),
        ("saturate",True,(0xf300,0x040f,0xf382,0x0510)),
        ("extend",True,(0xfa00,0xf482,0xfa10,0xf5a2)),
        ("energy",False,(0xe70bba13,0xe7498313)),
        ("energy",True,(0xfb23,0xbb0a,0xfbc3,0x89c3))
    ]
    for top_a in range(2):
        for top_b in range(2):
            name = "half"+str(top_a)+str(top_b)
            a32 = (top_a << 5) | (top_b << 6)
            t32 = (top_a << 5) | (top_b << 4)
            programs.append((name,False,(0xe1076584 | a32,0xe10ba988 | a32)))
            programs.append((name,True,(0xfb14,0x6705 | t32,0xfb18,0xab09 | t32)))
    for name,thumb,words in programs:
        code = struct.pack(f"<{len(words)}H" if thumb else "<2I",*words)
        case = dict(offset=0x800,thumb=thumb,op=name,detail=name,steps=2,index=None,
                    code=code.hex(),first=first,results=[])
        for (x,y),seed in zip(inputs,seeds[first:]):
            r = seed["reg"]
            if name in ("plus","minus"):
                mult = 1 if name=="plus" else -1
                z = x + mult*y
                signed_sum = signed(x,64) + mult*signed(y,64)
                top = (z>>32) & 0xffffffff
                overflow = not -(1<<63) <= signed_sum < 1<<63
                carry = z>=1<<64 if mult==1 else z>=0
                changes = dict(r4=z & 0xffffffff,r5=top,nzcv=(top>>31)*8+4*(top==0)+2*carry+overflow)
            elif name=="ctz":
                bits = f"{r[0]:032b}"
                changes = dict(r4=int(bits[::-1],2), r5=32-len(bits.rstrip("0")))
            elif name=="endian":
                a = r[0].to_bytes(4,"little")
                b = r[2].to_bytes(4,"little")
                changes = dict(r4=int.from_bytes(a,"big"), r5=int.from_bytes(b[2:]+b[:2],"big"))
            elif name=="signed_rev":
                changes = {"r"+str(i+6): int.from_bytes(r[2*i].to_bytes(4,"little")[:2],
                                                      "big", signed=True) & 0xffffffff for i in (0,1)}
            elif name=="fpscr":
                # Cortex-A7 VFP keeps NZCV, QC, controls, stride and LEN,
                # IDC and the five cumulative IEEE exceptions. No traps.
                changes = dict(r4=r[0] & 0xfff7009f, fpscr=r[0] >> 28)
            elif name=="cmp":
                a,b = struct.unpack("<dd",struct.pack("<4I",*seed["lanes"][:4]))
                cc = 3 if math.isnan(a) or math.isnan(b) else 8 if a<b else 6 if a==b else 2
                changes = dict(nzcv=cc,fpscr=cc)
            elif name.startswith("half"):
                sx,sy = int(name[-2])*16,int(name[-1])*16
                changes = {"q":0}
                for i in (4,8):
                    a = signed((r[i]>>sx)&65535,16)
                    b = signed((r[i+1]>>sy)&65535,16)
                    value = a*b+signed(r[i+2],32)
                    changes["r"+str(i+3)] = value & 0xffffffff
                    changes["q"] |= int(not -(1<<31)<=value<1<<31)
            elif name=="signs":
                changes = dict(r4=-(r[0] % 2) & 0xffffffff,
                               r5=-(r[1] // 2**31) & 0xffffffff)
            elif name=="fields":
                changes = dict(r4=signed(r[2] // 32 % 2**17,17) & 0xffffffff, r5=r[3])
            elif name=="saturate":
                a,b = signed(r[0],32),signed(r[2],32)
                u,v = min(32767,max(-32768,a)),min(65535,max(0,b))
                changes = dict(r4=u & 0xffffffff, r5=v, q=int((a,b)!=(u,v)))
            elif name=="extend":
                changes = dict(r4=(r[0]+signed(r[2] % 65536,16)) & 0xffffffff,
                               r5=(r[0]+(r[2]>>16)) & 0xffffffff)
            elif name=="energy":
                a,b = (signed(v,16) for v in (r[3]&65535,r[3]>>16))
                c,d = (signed(v,16) for v in (r[10]&65535,r[10]>>16))
                accum = a*c+b*d+signed(r[11],32)
                energy = (r[9]<<32)+r[8]+a*a+b*b
                changes = dict(r8=energy & 0xffffffff, r9=energy>>32 & 0xffffffff,
                               r11=accum & 0xffffffff, q=int(not -(1<<31)<=accum<1<<31))
            else:
                a,b = (r[14],r[0]) if name=="max" else (r[5],r[4])
                select = max if name=="max" else min
                chosen = diff = ge = 0
                for shift in (0,16):
                    u,v = a>>shift & 65535,b>>shift & 65535
                    chosen |= select(u,v)<<shift
                    diff |= ((u-v)&65535)<<shift
                    ge |= (65535 if u>=v else 0)<<shift
                changes = (dict(r0=chosen,r12=diff) if name=="max" else dict(r4=chosen,r14=diff))
                changes["geMask"]=signed(ge,32)
            expected = delta(seed,changes)
            got = reference(m,case,seed,memory)
            assert got==expected,(name,thumb,x,y,expected,got)
            case["results"].append(expected)
        yield case


def it_test(memory, seeds):
    """A read observer in a Thumb IT block can change the next block in Unicorn 2.1.4."""
    m = Uc(UC_ARCH_ARM,UC_MODE_ARM)
    m.ctl_set_cpu_model(ac.UC_CPU_ARM_CORTEX_A7)
    m.mem_map(BASE,0x2000)
    first = len(seeds)
    seeds.append(dict(reg=[BASE+0x1000]+[0]*14,lanes=[0]*64,psr=0,fpscr=0,ge=0))
    # movs r2,#1 / it ne / ldrhne r3,[r0] / cmp r2,#1 / beq +0 /
    # skipped nop / movs r1,#7 / movs r2,#9 / nop
    words = (0x2201,0xbf18,0x8803,0x2a01,0xd000,0xbf00,0x2107,0x2209,0xbf00)
    case = dict(offset=0x800,thumb=True,op="it",detail="IT NE; LDRH; CMP; BEQ",steps=8,
                index=None,code=struct.pack("<9H",*words).hex(),first=first)
    expected = dict(r1=7,r2=9,r3=struct.unpack_from("<H",memory,0x1000)[0],nzcv=2)
    case["results"] = [expected]
    assert reference(m,case,seeds[first],memory) == expected
    hook = m.hook_add(UC_HOOK_MEM_READ,lambda *_:None,begin=BASE+0x1000,end=BASE+0x1001)
    m.ctl_flush_tb()
    observed = reference(m,case,seeds[first],memory)
    m.hook_del(hook)
    print("Unicorn IT read observer:", "transparent" if observed==expected else
          f"changes execution ({observed} vs {expected}). Guard outside the input only.")
    return case


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--listings",type=Path,help="read existing GNU .assembly listings")
    args = parser.parse_args()
    m = Uc(UC_ARCH_ARM,UC_MODE_ARM)
    m.ctl_set_cpu_model(ac.UC_CPU_ARM_CORTEX_A7)
    m.mem_map(BASE,0x2000)
    m.reg_write(ac.UC_ARM_REG_C1_C0_2,0xf00000)
    m.reg_write(ac.UC_ARM_REG_FPEXC,0x40000000)
    memory = random.Random(151).randbytes(8192)
    cases = instructions(args.listings)
    seeds = list(samples(False))+list(samples(True))
    count = len(seeds)//2
    for c in cases:
        c["first"] = count if c["memory"] else 0
        indices = range(c["first"],c["first"]+count)
        c["results"] = [reference(m,c,seeds[idx],memory) for idx in indices]
    steps = count*len(cases)
    checks = list(sequence_checks(m,memory,seeds))
    print(sum(len(c["results"]) for c in checks),"two-instruction traces checked against independent integer and float results")
    cases.extend(checks)
    cases.append(it_test(memory,seeds))
    node = ROOT / "local/tools/simulator/node/node.exe"
    out = subprocess.check_output([str(node) if node.exists() else "node",ROOT / "tools/plus-cpu-probe.cjs"],
            input=json.dumps(dict(samples=seeds,cases=cases,memory=memory.hex())),encoding="utf-8")
    failures = 0
    for name, result in json.loads(out).items():
        print(f"{name}: {steps} single steps plus paired instructions, {len(result)} mismatches")
        seen = set()
        counts = collections.Counter()
        for index,seed,actual in result:
            c=cases[index]
            expected=c["results"][seed]
            key=("T" if c["thumb"] else "A")+"/"+c["op"]
            counts[key]+=1
            if key not in seen:
                print(f"{key} #{seed} {c['detail']}: expected {expected}, got {actual}")
                seen.add(key)
        if result:
            print(counts)
        failures += len(result)
    if failures:
        raise SystemExit(1)


if __name__=="__main__":
    main()
