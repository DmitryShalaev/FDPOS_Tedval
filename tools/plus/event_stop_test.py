"""Exercise the local one-shot switch and the Auto stop on a complete bank group."""

from plus.deep_test import Capture, SYS, TOUCH, FRAME, OUT, example, fixture, deep_archive, stream, source_bytes
from plus.events_test import HEAD, INFO, SCALE


def button(b, x=149, y=452, dx=0):
    b.w(TOUCH+24, "B", 16)
    b.w(TOUCH+4, "4HB", x, y, x+dx, y, 2)
    b.poll()
    assert not b.r(TOUCH+12, "B")
    b.w(TOUCH+24, "B", 5)


def capture_stop(image):
    b = Capture(image, example("glitch"))
    b.wave = lambda i,k,n: fixture(i,k,n,2)
    b.capture()
    h = b.header()
    assert h[67] == 5 and h[124] == 3   # a module cannot arm the stop
    old = b.preview(-1)
    button(b,76,452,-2)                # release after sliding in from outside
    assert b.header() == h
    button(b)
    assert b.preview(-1) == old         # already pinned page
    assert b.header()[67] == 9
    b.wave = lambda i,k,n: fixture(i,k,n,19)
    b.capture()
    h = b.header()
    assert h[67] == 13 and h[124] == 255  # exactly 40 ns
    b.wave = fixture
    b.capture(cancel=True)
    assert b.header() == h and not b.r(SYS+0x3c, "B")
    b.capture()
    h = b.header()
    assert h[67] == 23 and h[124] == 3
    assert h[4:12] == h[112:120]
    assert HEAD.unpack_from(h)[31:33] == (2,1)  # current campaign only
    assert INFO.unpack_from(h,128+32*3)[1] == 64  # positive pulse without latch
    assert b.r(SYS+0x3c, "B") and not b.r(SYS+0x27a, "B")
    assert b.request(0x60,2,144)[6] & 4
    data = deep_archive(b)
    assert b.preview(-1) == b.preview(3) != old
    assert stream(b,h,saved=True) == source_bytes([b.source[3]],3)
    frame = b.r(FRAME,"I")
    for _ in range(3):
        b.gate("sample_scope")
        assert b.r(FRAME,"I") == frame and h == b.header()
    assert deep_archive(b) == data
    # Resuming leaves the one-shot disarmed, normal retention continues.
    b.w(SYS+0x3c,"B",0)
    b.capture()
    assert b.header()[67] == 5
    button(b)
    assert b.header()[67] == 9
    button(b)
    assert b.header()[67] == 1
    button(b)
    button(b,352,393)
    assert b.header()[67] == 1 and HEAD.unpack_from(b.header())[5] == 50
    button(b)
    button(b,300)
    assert b.header()[67] == 1
    print("FPGA one-shot: exact boundary, cancellation, retained 2-channel bank, frozen reads, rearm and reset OK")
    return data


def standalone(image):
    b = Capture(image)
    button(b)                          # no input, no threshold
    assert not b.header()[67] & 8
    button(b,264,302)                   # CH2
    button(b)
    assert b.header()[64] == 2 and not b.header()[67] & 8
    for _ in range(6):                  # 1, 2, 5, 10, 20, 50 ns
        button(b,352,393)
    button(b)
    assert b.header()[67] == 9 and HEAD.unpack_from(b.header())[5] == 50
    # CH1 is unrelated. The candidate on CH2 is clipped at the left edge.
    def inverted(i,k,n):
        row = [23700]*n
        x = n//2 + 120 if i == 6 else n//2
        width = 8 if not k or i in (0,6,23) else 45
        row[x:x+width] = [8400]*width
        if k and i in (0,6,23):
            row[0] = 0
        return row

    b.wave = inverted
    b.capture(flags=[1]*24)
    assert b.header()[67] == 13
    assert not b.header()[84] and HEAD.unpack_from(b.header())[29] == 1 | (1<<6) | (1<<23)
    for index in (0,6,23):
        if index:
            button(b)
            assert b.header()[67] == 11  # arm while still paused
            button(b,300)
            assert b.header()[67] == 3   # Clear never resumes the scope
            button(b)
            b.w(SYS+0x3c,"B",0)
        def wave(i,k,n):
            # A deliberately late CH1 latch on a flat CH1 record must
            # not hide the pulse on CH2 from the independent stop.
            if index == 6 and i == 6 and not k:
                return [22900]*n
            row = inverted(i,k,n)
            if i == index and k:
                row[0] = 23700
            return row
        b.wave = wave
        b.w(SYS+0x27c,"B",int(index != 6))
        b.capture(flags=[int(index != 23)]*24)
        h = b.header()
        assert h[67] == 23 and h[124] == index and h[65] == 1
        assert h[125]&3 == {0:3, 6:1, 23:0}[index] and not h[125]&64, (index,h[125])
        assert HEAD.unpack_from(h)[35] == 8*SCALE and h[69] == 24
        assert b.preview(-1) == b.preview(index)
    print("FPGA one-shot without module: CH2 negative pulses, clipping, accepted, rejected and forced last bank OK")


if __name__ == "__main__":
    image = OUT.read_bytes()
    capture_stop(image)
    standalone(image)
