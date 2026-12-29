"""Verify both native AutoSet branches against unmodified framebuffer delivery."""
import struct
from unicorn import UC_HOOK_CODE
from plus.armtest import BASE, GEN, SYS, TOUCH
from plus.lab import Rig, VRAM, args, g
from plus.paths import OUT

FRONT = 0x41FB8FE8
SIZE = 1022 * 600 * 2
CALLS = {0x4C9D8: 0xEBFF9E93, 0x4CE1C: 0xEBFF9D82}


class AutoScreen(Rig):
    def stub(self, pc, fn):
        if pc != 0x3F0E0:  # execute the actual stock settings restore here
            return super().stub(pc, fn)


def slot(buf):
    return b"".join(buf[2*(1022*y+670):2*(1022*y+800)] for y in range(575, 600))


def run(image, enabled, language, *, busy=False, fallback=False, export=False):
    t = AutoScreen(image)
    assert t.start()
    t.waves()
    for pc in (0x419CC, 0x6382C, 0x63BC0, 0x4927C, 0x49B08, 0x42CF0):
        t.stub(pc, t.service)
    # One voltage step followed by one timebase step. Only ADC and GPIO
    # are synthetic. Stock panel 3, 5, message box and fb_present all run.
    for k, v in ((0x1BA, 1), (0x2A8, 19), (0x2A9, 20), (0x1B0, 2),
                 (0x54F, 0), (0x7AC, language)):
        t.w(SYS + k, "B", v)
    for a in (0xB28, 0xB44):
        t.w(SYS + a, "5I", 350, 150, 200, 250, 10)
    t.w(g["gen_enabled"], "I", enabled)
    t.w(g["ready"], "I", int(not fallback))
    t.w(TOUCH + 23, "B", int(busy))
    if enabled:
        t.w(GEN + 0x2EFC, "iiii", 2570, 1600, 100, 250)
    initial = bytes(t.mem.mem_read(GEN, 0x2F70))
    packets = []
    labels = []
    def paint_state():
        return tuple(t.r(a, "I") for a in (0x40095498, 0x42E68C74, 0x42E68BE0, 0x42E68BE4, 0x42E68664))
    def capture(cpu, pc, *_):
        nonlocal before
        if pc-BASE in CALLS:
            before = paint_state()
            return
        if pc == BASE + 0x2D0D4:
            x, y, buf, _ = args(cpu)
            if x == 677 and y == 580:
                labels.append(bytes(cpu.mem_read(buf, 16)).split(b"\0", 1)[0].decode("utf-8"))
            return
        assert before == paint_state(), (before, paint_state())
        assert t.r(g["gen_enabled"], "I") == enabled
        assert initial == bytes(t.mem.mem_read(GEN, 0x2F70))
        frame = bytes(cpu.mem_read(FRONT, SIZE))
        assert frame == bytes(cpu.mem_read(VRAM, SIZE))
        packets.append((pc - BASE - 4, frame))
        if export:
            t.screen(f"auto-{pc-BASE-4:x}-{language}-{enabled}")
    before = None
    for pc in (*CALLS, *(a + 4 for a in CALLS), 0x2D0D4):
        t.mem.hook_add(UC_HOOK_CODE, capture, begin=BASE + pc, end=BASE + pc)
    t.events.clear()
    t.run(0x4C7C8, SYS)
    assert [pc for pc, _ in packets] == list(CALLS)
    assert not t.writes and not t.opened
    assert t.r(g["gen_enabled"], "I") == enabled
    assert initial == bytes(t.mem.mem_read(GEN, 0x2F70))
    assert not set(t.events).intersection((0x4D18C, 0x4EEEC, 0x4ED18, 0x59B8C))
    events = tuple(t.events)
    notice = tuple(labels)
    if not (busy or fallback or enabled):
        # Return through the real main-loop branch and require identical
        # footer pixels on the next ordinary frame.
        t.stub(0x3CA88, t.service)
        t.run(0x3CF58)
        assert slot(bytes(t.mem.mem_read(FRONT, SIZE))) == slot(bytes(t.mem.mem_read(VRAM, SIZE)))
    return [v for _, v in packets], events, notice, slot(bytes(t.mem.mem_read(VRAM, SIZE)))


def main():
    image = OUT.read_bytes()
    reference = bytearray(image)
    for pc, word in CALLS.items():
        assert struct.unpack_from("<I", image, 0x51020 + pc)[0] != word
        struct.pack_into("<I", reference, 0x51020 + pc, word)
    for lang in (1, 3):
        for enabled, busy, fallback in ((0, False, False), (1, False, False),
                                        (0, True, False), (0, False, True)):
            args = dict(busy=busy, fallback=fallback)
            old, e0, _, _ = run(bytes(reference), enabled, lang, **args)
            new, e1, text, expected = run(image, enabled, lang, **args)
            assert e0 == e1
            if enabled or busy or fallback:
                assert old == new
            else:
                label = "0 В" if lang == 3 else "0 V"
                assert text[-2:] == (label,) * 2, text
                for a, b in zip(old, new):
                    assert slot(a) != slot(b) == expected
                    modified = bytearray(a)
                    for y in range(575, 600):
                        off = (1022*y + 670) * 2
                        modified[off:off+260] = b[off:off+260]
                    assert modified == b
            print(lang, enabled, busy, fallback, "AutoSet frames", len(new), "events", len(e1), text)
    print("AUTOMATIC GEN FOOTER PASS")


if __name__ == "__main__":
    main()
