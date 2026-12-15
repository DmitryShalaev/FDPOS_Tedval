"""Patch only the verified public DPOS350P v0.2.7 ISO. Does not access USB."""

import hashlib
import struct

from plus.paths import DONOR, UI_INDEX

PLUS_SHA = "f21ecb09231d5dcab545aed9b212d7248a8ee7cd1d73138b70fae59cc54a7de9"
SHA = "3a72a6f4633c13ab66fdba9527701fa61d072678b50d4a5cb2552483dee43839"
BODE_SHA = "3629a2f766c9d8503839fd3e1d3334bd16e037532e9e743aa0e56f4b2009680d"

R41_SHA = "5da10006faff256e5aca087fe26a70b0b5beb23d31b15aa82c9f86e7d272fe8f"
INDEX_SHA = "2d089923f57e3b4b06d651c7fc05d520939f6466410ff4c77e2e032cc1eb2b58"
TABLE = 0x47800
END = 0x48E84
START = 0x51020
SLOTS = {
    ".pages": (0x4597C, 0x46680),
    ".rows": (0x37ED4, 0x381CC),
    ".cursor": (0x381E8, 0x3836C),
    ".scale": (0x38788, 0x38958),
    ".point": (0x3963C, 0x398DC),
    ".dft": (0x39918, 0x39C00),
    ".lookup": (0x3A130, 0x3A1A8),
}


def require(check, msg):
    if not check:
        raise ValueError(msg)


def sha(b):
    return hashlib.sha256(b).hexdigest()


def footer(b):
    body = b[0x1000:-36]
    pos = [0] * 256
    for i, c in enumerate(body):
        pos[c] += i
    parts = [sum(body)] + [
        sum(pos[v] for v in range(256) if v & (1 << k)) for k in range(7, -1, -1)
    ]
    return struct.pack(">9I", *(p & 0xFFFFFFFF for p in parts))


def elfparts(elf):
    require(
        elf[:6] == b"\x7fELF\x01\x01" and elf[16:20] == b"\x02\0\x28\0", "Expected ARM ELF32 LE"
    )
    off = struct.unpack_from("<I", elf, 32)[0]
    size, n, si = struct.unpack_from("<HHH", elf, 46)
    table = [struct.unpack_from("<10I", elf, off + i * size) for i in range(n)]

    def data(s):
        return elf[s[4] : s[4] + s[5]]

    def string(s, k):
        return s[k : s.index(b"\0", k)].decode("ascii")

    strings = data(table[si])
    sections = {}
    syms = {}
    for s in table:
        name = string(strings, s[0])
        if s[2] & 2 and s[5]:
            require(name in SLOTS and s[1] == 1 and s[2] & 4, "Unexpected ELF section " + name)
            a, z = SLOTS[name]
            require(
                s[3] == 0x40000000 + a and 0 < s[5] <= z - a and len(data(s)) == s[5],
                name + " out of bounds",
            )
            sections[name] = data(s)
        if s[1] == 2:
            names = data(table[s[6]])
            for p, v, sz, kind, vis, ix in struct.iter_unpack("<IIIBBH", data(s)):
                if kind & 15 == 2:
                    require(ix and v & 1, "Expected Thumb symbol")
                    syms[string(names, p)] = (v & ~1) - 0x40000000
    require(set(sections) == set(SLOTS), "Missing sections")
    return sections, syms


def strings(src, donor):
    """Import only language #3 from R41. Data and sign bytes, never its instructions.
    The original unrolled initializer contains 564 calls. Each row becomes
    4 (encoded pointer,dx,dy) records. Bit 15 selects our packed pool.
    Other languages use the exact v0.2.7 pointers or literal bytes relocated
    from the few pools embedded in the old initializer itself.
    """
    require(sha(donor) == R41_SHA and len(donor) == 948310, "Expected DPOS350P R41")
    require(donor[-36:] == footer(donor), "Invalid R41 footer")
    index = UI_INDEX.read_text(encoding="ascii")
    require(sha(index.encode()) == INDEX_SHA, "Wrong original UI index")
    rows = [[int(x, 16) for x in line.split()] for line in index.splitlines()]
    require(len(rows) == 141, "Wrong UI count")

    def word(b, o):
        return struct.unpack_from("<I", b, o)[0]

    def string(b, p):
        n = b.index(b"\0", p, p + 100)
        return b[p : n + 1]

    pool = bytearray()
    out = bytearray()
    seen = {}

    def add(data):
        if data not in seen:
            seen[data] = len(pool)
            pool.extend(data)
        return 0x8000 + seen[data]

    p = word(donor, START + 0x47F50)
    for row in rows:
        rec = START + p - 0x40000000
        require(START + 0x45F7C <= rec <= START + 0x48E84 - 28, "Bad R41 record")
        for k in range(4):
            if k == 2:
                where = START + word(donor, rec + 8) - 0x40000000
                require(START + 0x45F7C <= where < START + 0x48E84, "Bad RU pointer")
                data = string(donor, where)
                data.decode("utf-8")
                code = add(data)
                x, y = donor[rec + 20 : rec + 22]
            else:
                j = 3 * (k if k < 2 else 2)
                adr, x, y = row[j : j + 3]
                if 0x89000 <= adr < 0x91000:
                    code = adr - 0x89000
                else:
                    code = add(string(src, START + adr))
            out.extend(struct.pack("<HBB", code, x, y))
        p = word(donor, rec + 24)
    require(p == 0 and len(out) == 141 * 16, "R41 list size")
    # Import the eight cursor button captions and four bandwidth offsets.
    # These are data only. The shared UI always has ASCII unit abbreviations.
    runtime = 0x23000 - 0x43054D30
    pages = b""
    for k in range(8):
        caption = string(donor, runtime + word(donor, runtime + 0x4305E59C + 4 * k))
        require(len(caption) <= 16 and caption[:-1].isascii(), "Page title")
        pages += caption.ljust(16, b"\0")
    levels = struct.unpack_from("<4I", donor, runtime + 0x4305E5BC)
    require(levels == (3000, 6000, 10000, 20000), "Unexpected R41 levels")
    pages += bytes(v // 1000 for v in levels)
    packed = bytes(out + pool)
    require(len(packed) <= END - TABLE - len(pages), "Text overflow")
    return packed.ljust(END - TABLE - len(pages), b"\0") + pages


def build_bode(src, elf, donor, verbose=False):
    require(sha(src) == SHA and len(src) == 948310, "This is not the supported v0.2.7 ISO")
    require(src[-36:] == footer(src), "Invalid input footer")
    buf = bytearray(src)
    sections, symbols = elfparts(elf)
    edits = []

    def write(a, data):
        z = a + len(data)
        require(
            0 < a < z <= 0x957E0 and all(z <= left or a >= right for left, right in edits),
            "Collision",
        )
        edits.append((a, z))
        buf[START + a : START + z] = data

    for key, body in sections.items():
        write(SLOTS[key][0], body)

    def word(a, v):
        write(a, struct.pack("<I", v))

    def call(a, sym):
        t = symbols[sym]
        require(any(left <= t < right for left, right in edits) and not t & 1, "Bad call " + sym)
        d = t - a - 8
        require(-(1 << 25) <= d < 1 << 25, "Bad BLX range")
        word(a, 0xFA000000 | ((d & 2) << 23) | ((d >> 2) & 0xFFFFFF))

    # Retain the public ARM entry point. Jump to the table initializer.
    def jump(a, sym):
        word(a, 0xE51FF004)
        word(a + 4, 0x40000001 + symbols[sym])

    def branch(a, t, cond=0xE):
        word(a, cond << 28 | 0x0A000000 | (((t - a - 8) >> 2) & 0xFFFFFF))

    write(TABLE, strings(src, donor))
    jump(0x45974, "init_text")
    # Isolated Bode hooks. Keep existing press/release and drag handling.
    call(0x55FE0, "advance_page")
    branch(0x55FE4, 0x55FFC)
    word(0x2A54C, 0xE1A00008)  # MOV r0,r8  (left of button)
    word(0x2A550, 0xE1A01004)  # MOV r1,r4  (top of button)
    call(0x2A554, "caption")
    branch(0x2A558, 0x2A59C)
    jump(0x37C28, "overlay")
    call(0x37AD8, "plot")
    # The new plot function does both resampling and scale before the grid.
    for a in (0x37AF4, 0x37AF8):
        word(a, 0xE320F000)
    call(0x37B3C, "cursors")
    # Both original ADRs refer to the embedded literal "C" at 37ff8.
    # It was inside the T1/T2 readout slot. Move it and retarget both ADRs.
    write(0x381CC, b"C\0\0\0")
    for a in (0x37DEC, 0x37E9C):
        d = 0x381CC - a - 8
        require(d % 4 == 0 and 0 < d // 4 < 256, "ADR immediate")
        word(a, 0xE28F2F00 | (d // 4))
    call(0x37ECC, "readouts")
    word(0x37ED0, 0xEA000000 | ((0x381D0 - 0x37ED0 - 8) >> 2))  # existing epilogue
    call(0x38690, "angle")
    call(0x392E0, "line")
    call(0x39354, "line")

    # Factory Bode calibration. Bypass correction during training instead of
    # resetting the live coefficient table. On a lost input, exit before
    # the copy and save. Both loops used <= count (an extra 0 Hz capture).
    branch(0x39F1C, 0x39F40)
    word(0x39F70, 0xE1A00009)  # MOV r0,r9 (sample index)
    call(0x39F74, "cal_point")
    word(0x39F78, 0xE3500000)  # CMP r0,#0
    branch(0x39F7C, 0x3A024, 0x0)  # BEQ: restore UI, no save
    word(0x39F80, 0xE2899001)  # ADD r9,r9,#1
    branch(0x39F84, 0x39FB8)
    branch(0x39FC0, 0x39F64, 0x8)  # BHI: count > index
    branch(0x3A004, 0x39FD4, 0x8)
    # r0 already points at the stock calibration table.
    word(0x3A124, 0xE59D1008)  # LDR r1,[sp,#8] (requested Hz)
    call(0x3A128, "lookup")
    branch(0x3A12C, 0x3A1A8)
    jump(0x3A300, "sweep")

    # The 100% branch used to draw the preceding text. Format the last
    # step in the same eight-byte stack buffer as steps 0..99.
    branch(0x3A42C, 0x3A4D0, 0xA)  # BGE
    word(0x3A4D0, 0xE59F0008)  # LDR r0,[pc,#8]
    word(0x3A4D4, 0xE58D0000)  # STR r0,[sp]
    word(0x3A4D8, 0xE5CD7004)  # STRB r7,[sp,#4] (NUL)
    branch(0x3A4DC, 0x3A460)
    write(0x3A4E0, b"100%")
    # VCVTR.U32.F64 s0,d0 instead of truncation. Firmware FPSCR is round-to-nearest.
    # This preserves integer endpoints even when pow(10,log10(50)) is just below 50.
    require(
        src[START + 0x3A4C0 : START + 0x3A4C4] == bytes.fromhex("c00bbcee"), "Unexpected conversion"
    )
    word(0x3A4C0, 0xEEBC0B40)
    call(0x3A4C8, "take")
    # measure() checks both levels on all three captures. A failed sweep
    # draws no curve; don't write 0 dB/0 degrees via repeated log10(1).
    branch(0x3A4CC, 0x3A518)
    call(0x3A51C, "measure")
    branch(0x3A538, 0x3A598)
    tag = b"FDPOS_Tedval_v0.2.7"
    require(buf.count(tag) == 1, "Unknown version string")
    write(buf.index(tag) - START, b"FDPOS_0.2.7_Bode_T6")
    buf[-36:] = footer(buf)
    require(
        buf[START + 0x39C00 : START + 0x39F1C] == src[START + 0x39C00 : START + 0x39F1C]
        and buf[START + 0x3A008 : START + 0x3A124] == src[START + 0x3A008 : START + 0x3A124]
        and buf[START + 0x3A1A8 : START + 0x3A300] == src[START + 0x3A1A8 : START + 0x3A300],
        "Unexpected calibration, save or acquisition change",
    )
    require(sha(buf) == BODE_SHA, f"Unexpected intermediate Bode digest {sha(buf)}")
    if verbose:
        for a, z in sorted(edits):
            print(f"0x{a + 0x40000000:08x}  {z - a:4} bytes")
    return buf


def build(src, elf, verbose=True, donor=None):
    from plus.extend import augment

    if donor is None:
        donor = DONOR.read_bytes()
    buf = build_bode(src, elf, donor, verbose)
    augment(buf, donor, verbose)
    require(len(buf) == len(src) and buf[:0x23000] == src[:0x23000], "Container bounds")
    buf[-36:] = footer(buf)
    if verbose:
        print("SHA256", sha(buf))
    return bytes(buf)
