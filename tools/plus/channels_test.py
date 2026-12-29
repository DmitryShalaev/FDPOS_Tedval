"""Exercise the CH1/CH2 card handlers and the actual ARM hooks in the Plus ISO."""

from itertools import product

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0

from plus.armtest import BASE, SP, SYS, Machine
from plus.pack import PLUS_SHA, SHA, sha
from plus.paths import ORIG, OUT
from plus.upstream import SLOTS

GROUP = 0x42E61FF8
HANDLERS = (0x52FC4, 0x531B0)
BUTTONS = (GROUP + 0x35E, GROUP + 0x3C2)
INPUTS = (SYS + 0x3E, SYS + 0x102)
SELECTED, XY, TRIGGER = SYS + 0x664, SYS + 0x652, SYS + 0x27C
HIDDEN, MATH, M_SELECTED = 0x40017254, 0x4001D314, 0x4006E178


def check(image, patched):
    assert sha(image) == (PLUS_SHA if patched else SHA)
    m = Machine(image)
    calls, writes, results = [], [], []

    def stub(cpu, pc, size, data):
        calls.append(pc)
        cpu.reg_write(UC_ARM_REG_PC, cpu.reg_read(UC_ARM_REG_LR))

    # Provide an already decoded button release and stop before downstream
    # rendering / frontend setup. Keep the real ARM entry, toggle and exit.
    groups = (0x4002F614, 0x4002F684)
    redraw = (0x4003E708, 0x4003D6E4)
    for pc in groups + redraw:
        m.m.hook_add(UC_HOOK_CODE, stub, begin=pc, end=pc)

    def resume(cpu, pc, size, data):
        results.append(tuple(cpu.reg_read(UC_ARM_REG_R0 + k) for k in range(3)))

    for ch, offset in enumerate((0x53004, 0x531F0)):
        site = BASE + offset
        word = m.r(site, "I")
        if patched:
            assert SLOTS[f".toggle_ch{ch+1}"] == (offset, 4)
            assert word >> 24 == 0xEB, hex(word)  # ARM BL, signed imm24
            delta = ((word & 0xFFFFFF) ^ 0x800000) - 0x800000
            assert site + 8 + 4 * delta == BASE + SLOTS[".channel_target"][0]
        else:
            assert word == 0xE5D12652  # LDRB r2,[r1,#0x652]
        m.m.hook_add(UC_HOOK_CODE, resume, begin=site + 4, end=site + 4)

    def record(cpu, access, addr, size, value, data):
        if not SP - 256 <= addr < SP:
            writes.append((addr, size, value))

    m.m.hook_add(UC_HOOK_MEM_WRITE, record)
    changed = [0, 0]
    count = 0
    # Include invalid selections, both visibility bits, both trigger sources,
    # Math off / on / selected and the forced-enable behavior of XY mode.
    cases = product(range(2), range(4), (0, 1, 2, 255), range(2), range(4), range(2),
                    ((0, 0), (1, 0), (1, 1)))
    for case in cases:
        ch, state, selected, xy, hidden, trigger, (math, active) = case
        old = (state >> ch) & 1
        expected = {
            INPUTS[0]: state & 1, INPUTS[1]: state >> 1, SELECTED: selected, XY: xy,
            HIDDEN: hidden, TRIGGER: trigger, MATH: math, M_SELECTED: active,
            GROUP: 1, BUTTONS[ch]: 2,
        }
        for addr, value in expected.items():
            m.w(addr, "B", value)
        calls.clear()
        writes.clear()
        results.clear()
        m.run(HANDLERS[ch])

        # A transfer is allowed on two edges only: 11 -> one enabled input,
        # or 00 -> first enabled input. Never target a hidden trace.
        move = patched and not xy and (
            (state == 3 and selected == ch and not hidden & (1 << (1 - ch)))
            or (state == 0 and selected == 1 - ch and not hidden & (1 << ch))
        )
        expected[BUTTONS[ch]] = expected[GROUP] = 0
        expected[INPUTS[ch]] = 1 if xy else 1 - old
        wanted = [(BUTTONS[ch], 1, 0), (INPUTS[ch], 1, 1 - old)]
        if xy:
            wanted.append((INPUTS[ch], 1, 1))
        if move:
            changed[ch] += 1
            expected[SELECTED] = 1 - selected
            wanted.append((SELECTED, 1, 1 - selected))
        wanted.append((GROUP, 1, 0))
        assert calls == [groups[ch], *redraw], (case, calls)
        assert results == [(GROUP, SYS, xy)], (case, results)
        assert writes == wanted, (case, writes, wanted)
        assert all(m.r(addr, "B") == value for addr, value in expected.items()), case
        count += 1
    assert count == 1536 and changed == ([24, 24] if patched else [0, 0])
    print("Plus" if patched else "Original", count, "channel toggles, transfers by card", changed)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O")
    check(ORIG.read_bytes(), False)
    check(OUT.read_bytes(), True)
