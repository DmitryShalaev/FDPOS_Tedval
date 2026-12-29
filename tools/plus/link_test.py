"""Check installed instruction bytes, direct branches and ARM/Thumb state.

The base application contains A32, T32 and data. A word scan in it is a
conservative extra check, not a reconstruction of indirect control flow.
Run after linking with GNU Arm tools, or use --listings for saved objdump -d.
"""

import argparse
import re
import struct
from pathlib import Path

from plus.cpu_test import ELFS, listings
from plus.extend import DISK, EXT, END, GATE
from plus.pack import SLOTS as BODE
from plus.paths import ORIG, OUT
from plus.upstream import START, BASE, SLOTS


# External direct entries in the pinned v0.2.7 base application. Recheck
# the state against the stock assembly or the base ELF when adding one.
# These include continuation addresses inside functions (labels.S).
# A --just-symbols import may turn an A32 function into an untyped
# absolute address. A Thumb BL to e.g. __aeabi_ldivmod (0x3453C) then
# links successfully but the processor enters it in the wrong state.
ARM_ENTRIES = frozenset((
    0x17728, 0x18D4C, 0x1B84C, 0x1D9DC, 0x2CE7C, 0x2D0D4, 0x2D6F8, 0x2DC40,
    0x301E0, 0x3093C, 0x30DB8, 0x30DEC, 0x30E6C, 0x31A3C, 0x31A68, 0x31A6C,
    0x321B0, 0x32244, 0x32A58, 0x32E10, 0x32F04, 0x32F24, 0x32FF8,
    0x33CF0, 0x34040, 0x34048, 0x34058, 0x34284, 0x3442C, 0x3453C, 0x34590, 0x350EC,
    0x356E4, 0x356FC, 0x35714, 0x35724, 0x35730, 0x361C0, 0x36958, 0x36B04, 0x36BB0,
    0x36C54, 0x36D08, 0x36D10, 0x36D80, 0x36DE4, 0x38DAC, 0x3BCD0, 0x3F9F8, 0x3FA04, 0x3FA94,
    0x3FAB8, 0x414F4,
    0x4178C, 0x419C4, 0x419CC, 0x419E4, 0x42C1C, 0x42C40, 0x49094, 0x49954, 0x4A0F0,
    0x4A274, 0x4A490, 0x4B074, 0x4CBD0, 0x4CD50, 0x4CD54, 0x4CFA0, 0x4D050, 0x4D148,
    0x4ED8C, 0x4F23C, 0x4F248, 0x4F570, 0x4F888, 0x55914, 0x5594C, 0x56A04, 0x58ECC,
    0x59B8C, 0x59F80, 0x5A1D8, 0x5A694, 0x5A6CC, 0x5AA2C, 0x5AB20, 0x5AB48, 0x5C55C,
    0x5C5DC, 0x5DE6C, 0x5DF54, 0x5E0DC, 0x5FB44, 0x5FF70, 0x6053C, 0x60DC8, 0x60E74,
    0x60FD8, 0x61358, 0x621EC, 0x62284, 0x6233C, 0x62A48, 0x62A78, 0x62B48, 0x62C6C, 0x62C7C,
    0x62F20, 0x631D4, 0x64674, 0x647E0, 0x64988, 0x64C18, 0x65894, 0x65EA0, 0x65EAC,
    0x65EB0, 0x66030, 0x660AC, 0x66108, 0x665A8, 0x668E4, 0x67574, 0x67C9C, 0x67CF4, 0x67E4C,
    0x67EA0, 0x67F48, 0x67FEC, 0x68998, 0x689D8, 0x7308C, 0x730D8, 0x7A798,
))
THUMB_ENTRIES = frozenset((
    0x3A5D8, 0x3DF94, 0x5DAD0, 0x66534,
))


def test(fw, folder):
    installed = {}
    branches = []
    pattern = re.compile(r"^([0-9a-f]{8}):\s+([0-9a-f]{4}(?: ?[0-9a-f]{4})?)\s*\t(\S+)\s*(.*)")
    for name, listing in zip(ELFS, listings(folder)):
        for line in listing.splitlines():
            match = pattern.match(line)
            if not match:
                continue
            pos, words, op, args = match.groups()
            if op.startswith("."):
                continue
            address = int(pos, 16)
            thumb = len(words) != 8
            raw = b"".join(bytes.fromhex(w)[::-1] for w in words.split())
            disk = DISK + address - EXT if EXT <= address < END else START + address - BASE
            assert fw[disk:disk+len(raw)] == raw, (name, line)
            assert address not in installed, (name, line)
            installed[address] = thumb
            if op.startswith(("b", "cb")):
                direct = re.search(r"(?:^|,\s*)([0-9a-f]{8})\b", args)
                if direct:
                    branches.append((int(direct[1], 16), thumb ^ op.startswith("blx"), line))
    assert len(installed) > 20000 and len(branches) > 3500

    occupied = set(range(GATE, BASE+0x47800))
    for a, end in [*BODE.values(), *((a, a+n) for a, n in SLOTS.values())]:
        region = range(BASE+a, BASE+end)
        assert occupied.isdisjoint(region), hex(a)
        occupied.update(region)

    def linked(dst):
        return EXT <= dst < END or dst in occupied

    base = ORIG.read_bytes()
    assert ARM_ENTRIES.isdisjoint(THUMB_ENTRIES)
    internal = 0
    for target, thumb, line in branches:
        if linked(target):
            assert installed.get(target) == thumb, line
            internal += 1
        else:
            offset = target - BASE
            assert offset in (THUMB_ENTRIES if thumb else ARM_ENTRIES), line
            i = START + offset
            assert fw[i:i+4] == base[i:i+4], line

    def pointer(ptr):
        assert installed.get(ptr & ~1) == bool(ptr & 1), hex(ptr)

    dispatch = struct.unpack_from("<13I", fw, DISK)
    for entry in dispatch:
        pointer(entry)

    def word(pc):
        return struct.unpack_from("<I", fw, START+pc)[0]

    # The A32 sweep below also encounters pairs of Thumb instructions
    # and two dead branches skipped by the Bode redirections. Check their
    # exact bytes and the installed bypasses rather than exempting ranges.
    assert word(0x17488) == 0x2B008943   # LDRH r3,[r0,#10] / CMP r3,#0
    assert word(0x37C3C) == 0xE51FF004   # whole draw_flags function replaced
    assert word(0x39F84) == 0xEA00000B   # jump to 0x39fb8, bypassing old BL
    skip = {
        0x16CEC: 0x2B00781B, 0x17084: 0x2B00781B,  # LDRB r3,[r3] / CMP r3,#0
        0x17FA0: 0x2A007812,  # LDRB r2,[r2] / CMP r2,#0
        0x18058: 0x3A014662,  # Thumb MOV r2,r12 / SUBS r2,#1
        0x183A4: 0x2A011E5A,  # Thumb SUBS r2,r3,#1 / CMP r2,#1
        0x17488: 0x2B008943, 0x381CC: 0xEA00016D, 0x39FB4: 0xEBFFFF13,
    }
    incoming = trampolines = 0
    for pc in range(0x13000, 0x80000, 4):
        if BASE + pc in occupied:
            continue
        w = word(pc)
        if pc in skip:
            assert w == skip[pc]
            continue
        if w == 0xE51FF004 and linked(word(pc+4) & ~1):
            pointer(word(pc+4))
            trampolines += 1
        if w & 0x0E000000 != 0x0A000000:
            continue
        imm = ((w & 0xFFFFFF) ^ 0x800000) - 0x800000
        thumb = w >> 28 == 15
        dst = BASE + pc + 8 + imm * 4 + ((w >> 23) & 2 if thumb else 0)
        if linked(dst):
            assert installed.get(dst) == thumb, (hex(pc), hex(dst), thumb)
            incoming += 1
    assert incoming >= 200 and trampolines >= 6
    print(f"Checked {len(installed)} installed instructions, {internal} direct internal branches, "
          f"{len(branches)-internal} external branches, {incoming} incoming word patterns, {trampolines} jump stubs and {len(dispatch)} API entries.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--listings", type=Path)
    test(OUT.read_bytes(), parser.parse_args().listings)
