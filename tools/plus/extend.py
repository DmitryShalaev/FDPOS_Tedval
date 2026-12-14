"""T4 panel linking. No donor bootstrap, runtime code installer or PC loader.
Only the validated DSP routines/constants used by T4 are copied in place.
"""

import struct
import zlib

from plus.paths import BUILD

EXT = 0x43054D30
END = 0x43063000
DISK = 0x23000
A = 0x51020
GATE = 0x40046680


def check(ok, why):
    if not ok:
        raise ValueError(why)


def u32(b, x):
    return struct.unpack_from("<I", b, x)[0]


def write(b, x, w):
    struct.pack_into("<I", b, x, w)


def loadpart(name, addr):
    b = (BUILD / (name + ".elf")).read_bytes()
    check(b[:6] == b"\x7fELF\1\1" and b[16:20] == b"\x02\0\x28\0", "Not ARM ELF")
    size, n, ix = struct.unpack_from("<HHH", b, 46)
    table = [struct.unpack_from("<10I", b, u32(b, 32) + size * i) for i in range(n)]

    def string(pool, n):
        return pool[n : pool.index(b"\0", n)].decode()

    def data(s):
        return b[s[4] : s[4] + s[5]]

    out = None
    sy = {}
    for s in table:
        if s[2] & 2 and s[5]:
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
    check(out and all(addr <= v < addr + len(out) for v in sy.values()), "orphan symbol " + name)
    return out, sy


def augment(buf, donor, verbose=False):
    gate, g = loadpart("gate", GATE)
    panel, p = loadpart("panel", EXT)
    check(len(panel) <= 0x4305AE74 - EXT and len(gate) <= 0x40047800 - GATE, "overflow")
    check(p["api"] == EXT and p["indicator"] & 1, "extension API")
    check(
        all(EXT + 24 <= a < EXT + len(panel) and a & 1 for a in struct.unpack_from("<6I", panel)),
        "bad dispatch table",
    )
    check(not any(buf[DISK : DISK + END - EXT]), "Unexpected data in reserved ISO area")
    body = bytearray(END - EXT)
    body[: len(panel)] = panel

    def bank(a, b, base, offset):
        x, y = a + 0x43000000, b + 0x43000000
        check(EXT + len(panel) <= x < y <= END and not any(body[x - EXT : y - EXT]), "overlap")
        body[x - EXT : y - EXT] = donor[offset + x - base : offset + y - base]

    # Centering, trigger search, switchable time thresholds, range selection,
    # Roll measurements, calculation of DC/RMS/peak/frequency and data.
    for a, b in [
        (0x5AE74, 0x5B620),
        (0x5C0CC, 0x5C390),
        (0x5D17C, 0x5D200),
        (0x5D240, 0x5DC40),
        (0x5DC80, 0x5DCE0),
        (0x5EE48, 0x5EE80),
        (0x5F870, 0x5FD60),
        (0x6018C, 0x601A6),
        (0x606D0, 0x60820),
    ]:
        bank(a, b, EXT, DISK)
    # No removable PC executable is loaded. Zero the 36-byte per-channel
    # state that occupies the same RAM as R41's one-shot startup code.
    for a, b in [
        (0x61258, 0x61432),
        (0x61C96, 0x62534),
        (0x62588, 0x6258D),
        (0x6266C, 0x62770),
        (0x628A2, 0x62E30),
    ]:
        bank(a, b, 0x43061000, 0x20020)
    # Thumb-2 literal tail call from R41 battery and rise/fall numeric cores
    # to the instrument's text renderer in the new panel.
    i = 0x43061964 - EXT
    struct.pack_into("<HHI", body, i, 0xF8DF, 0xF000, p["indicator"])
    check(0x43063000 - EXT < 65536, "payload length")
    check(u32(gate, g["required_crc"] - GATE) == 0xAB2156EF, "CRC slot")
    write(gate, g["required_crc"] - GATE, zlib.crc32(body))
    buf[DISK : DISK + len(body)] = body
    buf[A + GATE - 0x40000000 : A + GATE - 0x40000000 + len(gate)] = gate
    check(u32(buf, A + 0x8CB80) == 0x43068D28 and u32(donor, A + 0x8CB80) == EXT - 8, "IRQ layout")
    write(buf, A + 0x8CB80, EXT - 8)

    def jump(a, name, link=True):
        target = g[name]
        d = target - 0x40000000 - a - 8
        check(GATE <= target < GATE + len(gate) and d % 4 == 0 and abs(d) < 2**25, name)
        write(buf, A + a, (0xEB000000 if link else 0xEA000000) | ((d >> 2) & 0xFFFFFF))

    for a, name in (
        (0x3476C, "boot"),
        (0x3477C, "poll"),
        (0x3CF5C, "repaint"),
        (0x3CF78, "present"),
        (0x346D0, "sample_scope"),
        (0x4D19C, "gen_calc"),
        (0x53A78, "channel0"),
        (0x53AA8, "channel1"),
    ):
        jump(a, name)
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
    check(buf[A + 0x80AA0 : A + 0x80AB3] == b"FDPOS_0.2.7_Bode_T3", "T3 tag")
    buf[A + 0x80AA0 : A + 0x80AB3] = b"FDPOS_0.2.7_Plus_T4"
    if verbose:
        print(
            "T4 gate",
            len(gate),
            "native UI",
            len(panel),
            "payload",
            len(body),
            "CRC32 %08x" % zlib.crc32(body),
        )
