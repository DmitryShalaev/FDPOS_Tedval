"""T10 panel linking. No donor bootstrap, runtime code installer or PC loader.
Only the validated DSP routines/constants used by T9 are copied in place.
"""

import struct
import zlib

from plus.paths import BUILD
from plus.upstream import apply_fixes

# Keep R41's table addresses independent of the current application.
# T10d grows down into the unused upper end of the IRQ stack. Keep the
# 8-byte gap, the SVC stack and all fixed DSP entry points unchanged.
R41_EXT = 0x43054D30
EXT = 0x4304ED30
PC = 0x4305DCE0
END = 0x43068C30
FIRST_READ = 0xF000
DISK = 0x23000
A = 0x51020
GATE = 0x40046680

# Sections replace or occupy gaps between the selected R41 modules.
PANEL_SLOTS = {
    ".aux": (0x43063000, END),
    ".trigger": (0x4305B018, 0x4305B620),
    ".trigger_step": (0x4305C0CC, 0x4305C2DC),
    ".meter": (0x4305B620, 0x4305C0CC),
    ".monitor": (0x4305C390, 0x4305D17C),
    ".sync": (0x4305F360, 0x4305F600),
    ".meter_timing": (0x4305F600, 0x4305F870),
    ".meter_fast": (0x4305F870, 0x4305FD60),
    ".dock_edges": (0x4305FD60, 0x4306018C),
    ".dock_fit": (0x430601A8, 0x430606D0),
    ".center": (0x4305AE74, 0x4305B018),
    ".rf": (0x430613C8, 0x43062770),
    ".vertical": (0x43062790, 0x430629A8),
    ".readings": (0x43062E30, 0x43063000),
    ".options": (0x43060820, 0x43061234),
}

# Address, original word and replacement. The GT911 time comparison must
# remain unsigned across wrap. Both input axes use zero-based LCD pixels.
UI_FIXES = {
    0x902E0: (0x732F534B, 0x732F536B),  # ACQ: SI kilo prefix, kS/s
    0x4D340: (0xE1500822, 0xE1500001),  # compare full divisor before narrowing to 16 bits
    0x498F4: (0xE282300F, 0xE04C3002),  # sub r3, ip, r2
    0x498F8: (0xE153000C, 0xE353000F),  # cmp r3, #15
    0x498FC: (0x3A000000, 0x8A000000),  # bhi read_contact
    0x31C5C: (0xE3A00000, 0xE5980004),  # System version: same ink as stock headings
}


def check(ok, why):
    if not ok:
        raise ValueError(why)


def u32(b, x):
    return struct.unpack_from("<I", b, x)[0]


def write(b, x, w):
    struct.pack_into("<I", b, x, w)


def loadpart(name, addr, extras=None, *, build_dir=BUILD):
    b = (build_dir / (name + ".elf")).read_bytes()
    check(b[:6] == b"\x7fELF\1\1" and b[16:20] == b"\x02\0\x28\0", "Not ARM ELF")
    size, n, ix = struct.unpack_from("<HHH", b, 46)
    table = [struct.unpack_from("<10I", b, u32(b, 32) + size * i) for i in range(n)]

    def string(pool, n):
        return pool[n : pool.index(b"\0", n)].decode()

    def data(s):
        return b[s[4] : s[4] + s[5]]

    out = None
    sy = {}
    scattered = {}
    for s in table:
        if s[2] & 2 and s[5]:
            section = string(data(table[ix]), s[0])
            if name == "panel" and section in PANEL_SLOTS:
                lo, hi = PANEL_SLOTS[section]
                check(s[3] == lo and s[1] == 1 and s[2] & 4 and lo not in scattered
                      and s[5] <= hi - lo and len(data(s)) == s[5], section + " bounds")
                scattered[lo] = data(s)
                continue
            check(
                out is None
                and s[3] == addr
                and s[1] == 1
                and s[2] & 4
                and string(data(table[ix]), s[0]) == "." + name,
                name + " bounds",
            )
            out = bytearray(data(s))
        if s[1] == 2:
            for p, v, z, k, _, index in struct.iter_unpack("<IIIBBH", data(s)):
                if index and k & 15 in (0, 1, 2) and v >= addr:
                    sy[string(data(table[s[6]]), p)] = v
    if name == "panel":
        check(set(scattered) == {a for a, _ in PANEL_SLOTS.values()}, "Missing panel section")
    check(out and all(addr <= v < addr + len(out) or
                      any(a <= v < a + len(body) for a, body in scattered.items())
                      for v in sy.values()), "orphan symbol " + name)
    if extras is not None:
        extras.update(scattered)
    return out, sy


def image_symbols(image, *, build_dir=BUILD):
    """Only expose R21 symbols read from the same bytes as the guest.

    An in-progress rebuild can have replaced panel.elf while the previous
    valid ISO is still present. A digest check on that ISO alone cannot
    protect a test reading a relocated status word through a new symbol.
    """
    extras = {}
    panel, p = loadpart("panel", EXT, extras, build_dir=build_dir)
    gate, g = loadpart("gate", GATE, build_dir=build_dir)
    pc, _ = loadpart("pc", PC, build_dir=build_dir)
    body = memoryview(image)[DISK:DISK + END - EXT]
    for address, code in ((EXT, panel), (PC, pc), *extras.items()):
        offset = address - EXT
        check(body[offset:offset+len(code)] == code, f"ELF/ISO mismatch at {address:#x}, finish rebuilding Plus")
    write(gate, g["required_crc"] - GATE, zlib.crc32(body))
    start = A + GATE - 0x40000000
    check(image[start:start+len(gate)] == gate, "Gate ELF/ISO mismatch, finish rebuilding Plus")
    return dict(gate=g, panel=p)


def augment(buf, donor, verbose=False, *, build_dir=BUILD, t10e=False):
    apply_fixes(buf, (build_dir / "base_fixes.elf").read_bytes())
    gate, g = loadpart("gate", GATE, build_dir=build_dir)
    extras = {}
    panel, p = loadpart("panel", EXT, extras, build_dir=build_dir)
    pc, dispatch = loadpart("pc", PC, build_dir=build_dir)
    check(len(pc) <= PANEL_SLOTS[".sync"][0] - PC and dispatch["pc_api"] == PC, "PC bounds")
    check(all(a == 0x4004E201 if i == 6 else PC + 32 <= a < PC + len(pc) and a & 1
              for i, a in enumerate(struct.unpack_from("<8I", pc))),
          "PC dispatch table")
    check(len(panel) <= 0x4305AE74 - EXT and len(gate) <= 0x40047800 - GATE, "overflow")
    check(p["api"] == EXT and p["rfMeasure"] & 1, "extension API")
    check(
        all(a & 1 and (EXT + 52 <= a < EXT + len(panel) or
            any(base <= a < base + len(data) for base, data in extras.items()))
            for a in struct.unpack_from("<13I", panel)),
        "bad dispatch table",
    )
    check(not any(buf[DISK : DISK + END - EXT]), "Unexpected data in reserved ISO area")
    body = bytearray(END - EXT)
    body[: len(panel)] = panel
    body[PC - EXT : PC - EXT + len(pc)] = pc
    for base, data in extras.items():
        body[base - EXT : base - EXT + len(data)] = data

    def bank(a, b, base, offset):
        x, y = a + 0x43000000, b + 0x43000000
        check(EXT + len(panel) <= x < y <= END and not any(body[x - EXT : y - EXT]), "overlap")
        body[x - EXT : y - EXT] = donor[offset + x - base : offset + y - base]

    # Step tables, division helper, range selection, Roll
    # conversion and range data. Timing and trigger search use T10 source.
    for a, b in [
        (0x5C2DC, 0x5C390),
        (0x5D17C, 0x5D200),
        (0x5D240, 0x5DC40),
        (0x5DC80, 0x5DCE0),
        (0x6018C, 0x601A6),
        (0x606D0, 0x60820),
    ]:
        bank(a, b, R41_EXT, DISK)
    # No removable PC executable is loaded. Zero the 36-byte per-channel
    # state that occupies the same RAM as R41's one-shot startup code.
    for a, b in [
        # Include the 64-bit shift used when a timing divisor exceeds 32 bits.
        (0x61234, 0x613C2),
        (0x629A8, 0x62E30),  # X anchoring and per-source trigger level only
    ]:
        bank(a, b, 0x43061000, 0x20020)
    check(p["meterFast"] == 0x4305F871, "T10 meter ABI")
    check(p["triSingle"] == 0x4305B019, "T10 trigger ABI")
    check(p["centerButton"] == 0x4305AE75 and p["triggerCenter"] & 1, "T10d center key")
    # Keep both the former key scratch and the persistent level pair
    # outside every linked section, including zero-filled objects.
    check(all(hi <= 0x43062770 or lo >= 0x43062790 for lo, hi in PANEL_SLOTS.values()) and
          not any(body[0x43062770-EXT:0x43062790-EXT]), "R41 trigger state overlap")
    # The electrical zero is a signed pixel position. Restoring a
    # trigger after centering a positive DC component can use a negative
    # zero. Match the signed subtraction on the save side of R41.
    i = 0x43062DC8 - EXT
    check(u32(body, i) == 0x1B40EEF8, "R41 trigger restore")
    write(body, i, 0x1BC0EEF8)  # vcvt.f64.s32 d17,s0
    # R41's range routine had an unconditional tail call to 0x4305b5e0.
    # Return to beforeFrame instead, so the grid is restored before the
    # new trigger check and the full meter never shifts its time origin.
    i = 0x4305D368 - EXT
    check(struct.unpack_from("<4I", body, i) == (
        0xE30B05E0, 0xE3440305, 0xE8BD4BF0, 0xE12FFF10), "R41 trigger tail")
    struct.pack_into("<4I", body, i, 0xE8BD8BF0, 0xE320F000, 0xE320F000, 0xE320F000)
    check(0 < FIRST_READ < 65536 and 0 < END - EXT - FIRST_READ < 65536 and
          END <= 0x43068D28 and DISK + END - EXT <= 0x50FF8, "payload length")
    check(u32(panel, 44) == p["extensionStartup"] and u32(panel, 48) == p["extensionFrame"],
          "T10 startup and record dispatch")
    check(u32(gate, g["required_crc"] - GATE) == 0xAB2156EF, "CRC slot")
    write(gate, g["required_crc"] - GATE, zlib.crc32(body))
    buf[DISK : DISK + len(body)] = body
    buf[A + GATE - 0x40000000 : A + GATE - 0x40000000 + len(gate)] = gate
    check(u32(buf, A + 0x8CB80) == 0x43068D28 and u32(donor, A + 0x8CB80) == R41_EXT - 8, "IRQ layout")
    check(EXT % 8 == 0 and EXT - 8 - 0x42FE8D28 >= 408 * 1024, "IRQ stack span")
    write(buf, A + 0x8CB80, EXT - 8)

    def jump(a, name, link=True):
        target = g[name]
        d = (target & ~1) - 0x40000000 - a - 8
        if target & 1:
            check(link and GATE <= target < GATE + len(gate) and abs(d) < 2**25, name)
            write(buf, A + a, 0xFA000000 | ((d & 2) << 23) | (d >> 2 & 0xFFFFFF))
            return
        check(GATE <= target < GATE + len(gate) and d % 4 == 0 and abs(d) < 2**25, name)
        write(buf, A + a, (0xEB000000 if link else 0xEA000000) | ((d >> 2) & 0xFFFFFF))

    for a, (before, after) in UI_FIXES.items():
        check(u32(buf, A + a) == before, f"Unexpected UI instruction at {a:x}")
        write(buf, A + a, after)
    # AutoSet cached the original source at [sp,#4]. If exactly one
    # channel has a signal, select its block for both the midpoint and
    # the subsequent timebase search. For two signals let the slow
    # capture keep the selected input unless only its much stronger
    # counterpart has a confirmed period.
    check(struct.unpack_from("<14I", buf, A + 0x4CD4C) == (
        0xE59D3030, 0xE59DC018, 0xE2230001, 0xE59D3018,
        0xE6EFE070, 0xE59D1004, 0xE11E000C, 0xE1800003,
        0x13A02000, 0xE6EF0070, 0x15C4227C, 0xE3500000,
        0x05C4627C, 0xE300327E)
        and struct.unpack_from("<2I", buf, A + 0x4CF18) == (0x405459AC, 0x40545990)
        and u32(buf, A + 0x4CE20) == 0xE59D1004, "AutoSet trigger source")
    check(struct.unpack_from("<3I", buf, A + 0x4CB38) == (
        0xE59D3030, 0xE59DC018, 0xE153000C), "AutoSet signal check")
    write(buf, A + 0x4CD4C, 0xEAFFFF79)  # b 0x4004cb38
    write(buf, A + 0x4CD58, 0xE3A02000)  # mov r2,#0 instead of reloading ip into r3
    struct.pack_into("<5I", buf, A + 0x4CD68,
                     0x159F11AC,  # ldrne r1,[pc,#0x1ac]   CH1, SYS+0xb28
                     0x15C4227C,  # strbne r2,[r4,#0x27c]
                     0xE19E0C0C,  # orrs r0,lr,ip,lsl #24  test both low bytes for zero
                     0x059F119C,  # ldreq r1,[pc,#0x19c]   CH2, SYS+0xb44
                     0xE58D1004)  # str r1,[sp,#4]         preserve Z for strbeq
    # Tail calls with the original 14-byte descriptor in r0. The fallback
    # entry points themselves stay intact if the extension CRC fails.
    for a in (0x3D7C4, 0x3D7FC, 0x3D84C, 0x3D89C, 0x3D8D4, 0x3D90C,
              0x3D944, 0x3D980, 0x3D9BC, 0x3D9F8):
        destination = 0x3D594 if a <= 0x3D89C else 0x3D46C
        check(u32(buf, A + a) == 0xEA000000 | ((destination - a - 8) >> 2 & 0xFFFFFF),
              f"Unexpected menu transition at {a:x}")
        jump(a, "menu_open", False)
    check(buf[A + 0x90310 : A + 0x90318] == b"1 hou\0\0\0", "Auto-off unit")
    buf[A + 0x90315] = ord("r")
    check(u32(buf, A + 0x4197C) == 0xEBFFEAE7, "Roll entry")
    check(u32(buf, A + 0x417F8) == 0xE59F723C and
          struct.unpack_from("<4I", buf, A + 0x4180C) == (
              0xEB0020BD, 0xE5D70015, 0xE3500000, 0x0AFFFFF7), "Roll wait loop")
    jump(0x417F8, "wait_begin")
    jump(0x4180C, "trigger_service")
    write(buf, A + 0x41810, 0xE3500000)  # cmp r0,#0
    write(buf, A + 0x41814, 0x0AFFFFF8)  # beq 0x417fc
    jump(0x41818, "roll_cancel", False)
    check(u32(buf, A + 0x3FCD8) == 0xE59F6F00, "Y-T wait entry")
    jump(0x3FCD8, "wait_begin")
    check(struct.unpack_from("<4I", buf, A + 0x3FCF8) == (
        0xEBFF4CCB, 0xE5D60015, 0xE3500000, 0x0AFFFFF4), "Trigger wait service")
    jump(0x3FCF8, "trigger_service")
    # Once the service threshold is reached, saturate the signed counter.
    # On a long Single wait it otherwise wraps and starves touch for 2^31 polls.
    write(buf, A + 0x3FCFC, 0xE1A04007)  # mov r4,r7, preserve the wake flag in r0
    check(struct.unpack_from("<7I", buf, A + 0x416F4) == (
        0xEBFFCA57, 0xE6FF1078, 0xE3A00000, 0xEBFFFE63,
        0xE6FF1078, 0xE3A00001, 0xEBFFFE60), "Acquisition pair")
    check(u32(buf, A + 0x52488) == 0xEA0044E7, "50% tail")
    jump(0x52488, "trigger_mid", False)
    for a, word, name in ((0x3A670, 0xEB0014B4, "dpo_arm"),
                          (0x416A8, 0xEBFFFA99, "dpo_bank"),
                          (0x416BC, 0xEBFFFA6A, "acq_prepare"),
                          (0x416CC, 0xEBFFFE11, "acq_mean"),
                          (0x416DC, 0xEBFFFE38, "acq_smooth"),
                          (0x416F0, 0xEBFFFA51, "acq_finish"),
                          (0x416F4, 0xEBFFCA57, "dpo_input"),
                          (0x417A8, 0xEBFFFEDD, "dpo_done")):
        check(u32(buf, A + a) == word, f"Unexpected acquisition hook at {a:x}")
        jump(a, name)
    for a, word, name in (
        (0x13240, 0xEAFFFFB8, "screen_reply"),
        (0x137E0, 0xEBFFFE3D, "freeze_screen"),
        (0x52960, 0xEBFFB1B3, "bode_enter"),
        (0x6AF08, 0xEBFEA28F, "pc_setup"),
        (0x6B2C4, 0xEBFEA047, "pc_misc"),
        (0x3A598, 0xE28DD008, "pc_sweep_end"),
    ):
        check(u32(buf, A + a) == word, f"Unexpected PC hook at {a:x}")
        jump(a, name, name not in ("pc_sweep_end", "screen_reply"))
    for a, word in ((0x4C9D8, 0xEBFF9E93), (0x4CE1C, 0xEBFF9D82)):
        check(u32(buf, A + a) == word, f"Unexpected AutoSet present at {a:x}")
        jump(a, "present")
    for a, name in (
        (0x3476C, "boot"),
        (0x3477C, "poll"),
        (0x3CF5C, "repaint"),
        (0x3CF78, "present"),
        (0x346D0, "sample_scope"),
        (0x4197C, "roll_start"),
        (0x53A78, "channel0"),
        (0x53AA8, "channel1"),
    ):
        jump(a, name)
    check(struct.unpack_from("<9I", buf, A + 0x4D18C) == (
        0xE92D4000, 0xE24DD004, 0xEB000754, 0xEBFFFF65, 0xEB000004,
        0xEB0001B6, 0xEB0006DB, 0xE28DD004, 0xE8BD4000,
    ) and u32(buf, A + 0x3A084) == 0xEB004C40, "GEN dispatch and Bode entry")
    jump(0x4D19C, "gen_dispatch", False)
    write(buf, A + 0x53AB0, 0xE320F000)
    for a, name in (
        (0x55F64, "bode_exit"),
        (0x52314, "center"),
        (0x417C8, "qualify_single"),
        (0x4F0A4, "guard"),
        (0x4A270, "shutdown"),
        (0x4A43C, "shutdown"),
    ):
        jump(a, name, False)
    # T9 adds telemetry without changing any T7 or T8 command.
    check(buf[A + 0x80AA0 : A + 0x80AB6] == b"FDPOS_0.2.7_Bode_T6\0\0\0", "Bode tag")
    buf[A + 0x80AA0 : A + 0x80AB6] = b"FDPOS_0.2.7_Plus_T10e\0" if t10e else b"FDPOS_0.2.7_Plus_T10d\0"
    if verbose:
        print(
            "T10 gate",
            len(gate),
            "native UI",
            len(panel),
            "payload",
            len(body),
            "CRC32 %08x" % zlib.crc32(body),
        )
