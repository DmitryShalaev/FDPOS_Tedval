"""An FDSS image and the grid permission must always refer to the same frozen frame."""
from plus.armtest import SYS, TOUCH
from plus.bench_fixture import Fixture, FRONT
from plus.paths import OUT
from plus.pack import PLUS_SHA, sha


def run():
    assert sha(OUT.read_bytes()) == PLUS_SHA
    b = Fixture("passive")
    first = bytes(b.m.mem_read(FRONT, 4096))
    # Keep LCD memory identical even while looking at a saved copy of it.
    # This cannot be inferred by sampling more of the picture.
    cases = ((TOUCH+24, 6), (TOUCH+24, 11), (TOUCH+24, 16),
             (TOUCH+26, 0), (TOUCH+31, 1), (TOUCH+23, 1), (SYS+0x665, 1),
             (0x430606dc, 1), (0x430606dc, 2), (b.gate_symbols['ready'], 0))
    total = 0
    for i, (addr, new) in enumerate(cases):
        old = b.r(addr,'B')
        for modal in (True, False):
            before, after = (new,old) if modal else (old,new)
            b.w(addr,'B',before)
            begin = b.request(0x46 if i%2 else 0x41,0,4)
            assert begin[1:] == bytes([1,3,3]), begin
            token = begin[0]
            assert begin == b.request(0x42,token,4)
            b.refresh()
            b.w(addr,'B',after)
            status = b.request(0x42,token,4)
            # If CRC validation failed, clients get the legacy flags.
            expect = 3 if modal and addr == b.gate_symbols['ready'] else 7 if modal else 15
            assert status == bytes([token,2,3,expect]), (hex(addr),modal,status)
            if i%2:
                assert b.request(0x47,token,8)[:4] == bytes([token,1,0,0])
            else:
                assert b.request(0x43,token<<9,4096) == first
            b.refresh()
            assert b.request(0x42,token,4) == status
            assert b.request(0x44,token,4) == bytes([token,0,3,0])
            b.w(addr,'B',old)
            total += 1
    print(f"FDSS: {total} same-image transitions, grid, overlays, menus and CRC fallback frozen with raw/RLE")


if __name__ == "__main__":
    run()
