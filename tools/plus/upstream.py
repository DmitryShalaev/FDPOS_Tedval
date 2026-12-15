"""Install bounded fixes on the verified Tedval 0.2.7 application for Plus."""

import hashlib
import struct

BASE = 0x40000000
START = 0x51020
# Section name, application offset, maximum bytes excluding adjacent literal pools.
SLOTS = {
    ".cap_save": (0x175B0, 4),
    ".long_time": (0x3091C, 4),
    ".measure_kv": (0x30E4C, 4),
    ".cursor_kv": (0x32908, 4),
    ".frame_copy": (0x34430, 24),
    ".frame_clear": (0x34458, 20),
    ".screen_index": (0x3488C, 104),
    ".screen_guard": (0x34924, 4),
    ".screen_open_error": (0x34940, 4),
    ".screen_drop": (0x34A0C, 168),
    ".screen_slot": (0x34AB4, 196),
    ".bmp_preview": (0x34E94, 472),
    ".screen_read": (0x35188, 192),
    ".screen_tile": (0x35604, 4),
    ".wave_write": (0x357A4, 60),
    ".wave_index": (0x358D8, 104),
    ".wave_guard": (0x35970, 4),
    ".wave_open_error": (0x3598C, 4),
    ".wave_drop": (0x35A58, 4),
    ".wave_slot": (0x35B00, 196),
    ".wave_tile": (0x36680, 4),
    ".cap_init": (0x36AC0, 4),
    ".cap_index_start": (0x36B00, 4),
    ".cap_index": (0x36B20, 144),
    ".cap_index_count": (0x36BC0, 4),
    ".cap_data_error": (0x36BFC, 4),
    ".cap_data_read": (0x36C40, 4),
    ".cap_index_write": (0x36C58, 4),
    ".cap_put_index": (0x36C74, 148),
    ".cap_data_write": (0x36D14, 4),
    ".cap_put_data": (0x36D30, 80),
    ".cap_read": (0x36EA4, 208),
    ".cap_drop": (0x36F74, 168),
    ".cap_erase": (0x37020, 116),
    ".cap_guard": (0x3709C, 196),
    ".auto_off": (0x4A230, 4),
    ".ramp_down": (0x4DEB0, 4),
    ".ramp_preview": (0x4DF14, 4),
    ".staircase": (0x4DFF0, 220),
    ".read_entry": (0x59F7C, 4),
    ".write_entry": (0x5A1D4, 4),
    ".bmp_header": (0x5C3F0, 364),
    ".bmp_write": (0x5C5A8, 52),
}
ORIGINAL = "ca9e926e9b46802bc7cc746d3b415f669b2110eb12bc2cd4c362fef4c9ca50ae"


def allowed(pc):
    return any(a <= pc < a + size for a, size in SLOTS.values())


def apply_fixes(buf, elf):
    original = b"".join(buf[START + a : START + a + n] for a, n in SLOTS.values())
    if hashlib.sha256(original).hexdigest() != ORIGINAL:
        raise ValueError("Unexpected upstream code at a base fix site")
    if elf[:6] != b"\x7fELF\1\1" or elf[16:20] != b"\2\0\x28\0":
        raise ValueError("Expected ARM ELF32 LE for base fixes")
    off = struct.unpack_from("<I", elf, 32)[0]
    stride, count, names = struct.unpack_from("<HHH", elf, 46)
    sections = [struct.unpack_from("<10I", elf, off + i * stride) for i in range(count)]
    start, size = sections[names][4:6]
    strings = elf[start : start + size]
    patches = {}
    for pos, kind, flags, address, offset, length, *_ in sections:
        if not (flags & 2 and length):
            continue
        name = strings[pos : strings.index(b"\0", pos)].decode("ascii")
        if name not in SLOTS or name in patches or kind != 1 or not flags & 4:
            raise ValueError("Unexpected base fix section " + name)
        a, limit = SLOTS[name]
        if address != BASE + a or length > limit or length % 4 or offset + length > len(elf):
            raise ValueError("Base fix outside its slot " + name)
        patches[name] = elf[offset : offset + length]
    if patches.keys() != SLOTS.keys():
        raise ValueError("Missing base fixes")
    for name, data in patches.items():
        a = START + SLOTS[name][0]
        buf[a : a + len(data)] = data
