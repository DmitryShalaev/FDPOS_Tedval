"""Exercise the stock trigger loop, the waiting label and USB foreground wake-up."""
from unicorn.arm_const import UC_ARM_REG_R0

from plus.armtest import SYS, TOUCH
from plus.lab import VRAM
from plus.pc_usb_test import Bus, STOP
from plus.plus_test import MODE, block, p, rig, tick

FRONT = 0x41FB8FE8
N = 1022 * 600 * 2
FLUSH = 0x3E6F4


def graphics(m):
    return tuple(m.r(a, "I") for a in (
        0x40095498, 0x42E68C74, 0x42E68BE0, 0x42E68BE4, 0x42E68664
    ))


def display():
    m = rig()
    m.stub(0x3F948, lambda *_: 0)
    m.stub(0x1302C, lambda *_: 0)
    m.mem.mem_write(VRAM, b"\x4a\x45" * (N // 2))
    clean = b"\x12\x34" * (N // 2)
    labels = set()
    for lang, tri, menu, stop, roll in (
        (3, 1, 5, 0, 0), (0, 2, 5, 0, 0), (3, 0, 5, 0, 0),
        (3, 1, 17, 0, 0), (3, 1, 5, 1, 0), (3, 2, 5, 0, 1)
    ):
        m.scene(menu)
        m.w(SYS + 0x7AC, "B", lang)
        m.w(SYS + 0x27A, "B", tri)
        m.w(SYS + 0x3C, "B", stop)
        m.w(SYS + 0x28, "B", roll)
        m.w(TOUCH + 48, "B", 1)
        m.mem.mem_write(FRONT, clean)
        m.w(tick, "I", 0xFFFFFF80)
        m.action("dpo_arm")
        previous = graphics(m)
        visible = tri and menu == 5 and not stop and not roll
        m.events.clear()
        for dt in (1, 299, 300, 300, 301, 1900):
            m.w(tick, "I", (0xFFFFFF80 + dt) & 0xFFFFFFFF)
            m.action("trigger_service")
            assert m.mem.reg_read(UC_ARM_REG_R0) == 0
            assert m.events.count(FLUSH) == int(bool(visible and dt >= 300))
            assert graphics(m) == previous
            if dt < 300 or not visible:
                assert m.mem.mem_read(FRONT, N) == clean
        assert m.mem.mem_read(VRAM, N) == b"\x4a\x45" * (N // 2)
        assert m.r(SYS + 0x27A, "B") == tri
        if visible:
            frame = bytes(m.mem.mem_read(FRONT, N))
            expected = bytearray(clean)
            rect = b""
            for y in range(556, 575):
                a = 2 * (y * 1022 + 445)
                expected[a:a + 170] = frame[a:a + 170]
                rect += frame[a:a + 170]
            assert frame == expected and len(set(rect)) >= 3
            labels.add(rect)
    assert len(labels) == 2


def layouts():
    m = rig()
    m.stub(0x3F948, lambda *_: 0)
    m.stub(0x1302C, lambda *_: 0)
    clean = b"\x12\x34" * (N // 2)
    for lang in (0, 3):
        for current in (0, 1, 2):
            for displayed in (0, 1, 2, 3):
                for hold in ((0, 1) if current == 2 else (0,)):
                    m.scene(5)
                    m.w(SYS + 0x7AC, "B", lang)
                    m.w(SYS + 0x27A, "B", 1 if current == 2 else 2)
                    m.w(MODE, "I", current)
                    m.w(p["lcdMeter"], "I", displayed)
                    m.w(0x430606F0, "I", hold)
                    m.mem.mem_write(FRONT, clean)
                    m.w(tick, "I", 10)
                    m.action("dpo_arm")
                    m.events.clear()
                    old = graphics(m)
                    for elapsed in (1, 299, 300, 385):
                        m.w(tick, "I", 10 + elapsed)
                        m.action("trigger_service")
                        wake = current != displayed
                        assert m.mem.reg_read(UC_ARM_REG_R0) == int(wake)
                        assert graphics(m) == old
                        draw = not wake and not hold and elapsed >= 300
                        assert m.events.count(FLUSH) == int(draw)
                        frame = bytes(m.mem.mem_read(FRONT, N))
                        if not draw:
                            assert frame == clean
                            continue
                        x, y, w, h = ((360, 8, 103, 29) if current == 2
                                      else (445, 556, 85, 19))
                        edited = bytearray(clean)
                        rgb = set()
                        for row in range(y, y + h):
                            a = 2 * (row * 1022 + x)
                            pixels = frame[a:a + 2 * w]
                            rgb.update(pixels[i:i+2] for i in range(0, len(pixels), 2))
                            edited[a:a + 2 * w] = pixels
                        assert edited == frame and len(rgb) >= 2


def loop():
    m = rig()
    m.stub(0x3F948, lambda *_: 0)
    m.w(SYS + 0x27A, "B", 1)

    def poll(*_):
        nonlocal n
        n += 1
        assert n < 3000
        if n == complete:
            m.w(SYS + 0x38, "B", 1)

    def service(*_):
        nonlocal calls
        calls += 1
        if tap and calls == 3:
            m.w(TOUCH + 21, "B", 1)
        m.w(tick, "I", m.r(tick, "I") + 100)

    m.stub(0x3F9D0, poll)
    m.stub(0x1302C, service)
    for complete, tap in ((2499, False), (2505, False), (2505, True)):
        n = calls = 0
        m.w(TOUCH + 21, "B", 0)
        m.action("dpo_arm")
        m.events.clear()
        m.run(0x3FCC0)
        assert m.r(SYS + 0x38, "B") == int(not tap)
        assert n == (2502 if tap else complete)
        assert calls == max(0, n - 2499 - int(not tap))
        assert m.events.count(FLUSH) == int(not tap and complete > 2502)


def usb():
    for cmd in ("meter", "pc", "stop"):
        b = Bus(block)
        b.fake(0x1302C, lambda *_: 0)
        for opcode, size in ((0x5E, 160), (0x60, 32), (0x50, 64)):
            assert b.request(opcode, 0, size)
            b.clock(1)
            assert b.gate("trigger_service") == 0
        if cmd == "meter":
            assert b.request(0x5F, 1, 4)
        else:
            b.start()
            if cmd == "stop":
                b.status(STOP)
        for address, val in ((TOUCH + 23, 1), (SYS + 0x665, 1), (TOUCH + 31, 17)):
            b.w(address, "B", val)
            b.clock(1)
            assert b.gate("trigger_service") == 0
            b.w(address, "B", 0)
        b.clock(1)
        assert b.gate("trigger_service") == 1
        assert b.r(TOUCH + 21, "B") == 0
        assert b.gate("trigger_service") == 0
        b.w(TOUCH + 21, "B", 1)
        assert b.gate("trigger_service") == 1


if __name__ == "__main__":
    display()
    layouts()
    loop()
    usb()
    print("Trigger wait: stock loop, 299/300 ms, timer wrap, two languages, meter layouts, HOLD, LCD bounds, touch and USB OK")
