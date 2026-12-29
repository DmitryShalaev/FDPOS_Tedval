"""ARM regression for the stale yellow/cyan measurement strip, offline.

python -B tools/firmware-audit-ui.py [--inputs local/plus] [--combined]
Uses the two verified build-plus images, STM32 GCC 13.3.1 and Unicorn.
"""
import argparse
import runpy
import tempfile
from pathlib import Path

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_SP

from plus import paths


def exercise(original, candidate):
    from plus.armtest import BASE, SP, SYS
    from plus.timing_ui_test import AREA, FB, TILE, panel, setup
    from plus.upstream_test import Bench

    math = 0x4001D314
    hidden = 0x40017254
    extended = 0x40052CB8
    rows = 0x1DA59  # Thumb entry immediately after the five-word draw bridge
    stale = (4460000, -1010000, 1630000, 2440000, 4460000, 5470000,
             40000000000, 25000, 12500, 12500, 5000, 5000)
    live = (3300000, -20000, 1640000, 2300000, 3300000, 3320000,
            1000000000, 1000000, 500000, 500000, 5000, 5000)
    reference, new = setup(original), setup(candidate)

    def tile(cpu, pc, size, board):
        ch = cpu.reg_read(UC_ARM_REG_R2)
        quantity = cpu.reg_read(UC_ARM_REG_R3)
        board.order.append((1, -1, 1)[ch] * quantity + 12 * (ch == 2))

    def select(board, ids):
        physical = [x for x in ids if x <= 12]
        board.w(SYS+0x880, '24h', *physical, *([0]*(24-len(physical))))
        board.w(extended, '36b', *ids, *([0]*(36-len(ids))))

    def saved(board):
        return (bytes(board.m.mem_read(SYS+0x880, 48)),
                bytes(board.m.mem_read(extended, 36)))

    def configure(board, mask, math_on, ids, hide, zoom):
        board.w(SYS+0x3E, 'B', mask & 1)
        board.w(SYS+0x102, 'B', (mask >> 1) & 1)
        board.w(SYS+0x2AA, 'B', zoom)
        board.w(math, 'B', math_on)
        board.w(hidden, 'B', hide)
        select(board, ids)
        board.order = []

    for board in (reference, new):
        board.m.hook_add(UC_HOOK_CODE, tile, board, begin=BASE+TILE, end=BASE+TILE)
    first = [7, 6, 3, 4, 5, 2]
    for board in (reference, new):
        configure(board, 2, 0, first, 0, 0)
    old = panel(reference, stale, live)
    blank = panel(new, stale, live)
    assert old != blank and blank == b'\x04\x21' * (AREA//2)
    assert reference.order == first and not new.order
    assert sum(x[0] == 'number' for x in reference.events) == 6 and not new.events
    print('CH1 disabled, stale 40 MHz and five voltage fields reproduced on T10d and suppressed')
    # Re-enable without reselecting any items. All entries must still exist.
    for board in (reference, new):
        board.w(SYS+0x3E, 'B', 1)
    assert panel(reference, live, stale) == panel(new, live, stale)
    assert new.order == first
    print('CH1 re-enabled, same selection and fresh 1 MHz in RGB565')

    def redraw(image):
        # Consecutive native repaints of one framebuffer. Let the firmware
        # clear the old row, skipping the unrelated acquisition and FPGA I/O.
        board = setup(image)
        configure(board, 3, 0, first, 0, 0)
        board.w(SYS+0x9A8, '12q', *stale)
        board.w(SYS+0xA08, '12q', *live)
        board.w(SYS+0x802, 'BB', 0, 0)
        yellow = []
        for enabled in (1, 0, 0, 1):
            board.w(SYS+0x3E, 'B', enabled)
            board.m.reg_write(UC_ARM_REG_SP, SP)
            board.m.emu_start(BASE+0x1C348, BASE+0x346C0, count=20000000)
            assert board.m.reg_read(UC_ARM_REG_PC) == BASE+0x346C0
            for pc in (0x2CC6C, 0x3B7B8, 0x6DE80, 0x41F5C, 0x42520, 0x6DE90, 0x3117C, 0x1DA44):
                board.run(pc)
            pixels = board.m.mem_read(FB + 2*1022*518, 2*1022*24)
            yellow.append(sum(v == 0xFFE0 for v in memoryview(pixels).cast('H')))
        return yellow

    before, after = redraw(original), redraw(candidate)
    assert before[0] and before == [before[0]]*4, before
    assert after == [before[0], 0, 0, before[0]], after
    print('Native redraw, yellow pixels', before, '->', after)

    all_physical = [v for i in range(1, 13) for v in (i, -i)]
    layouts = (first, [-x for x in first], [7, -7, 6, -6, 3, -3, 10, -10],
               all_physical, all_physical + list(range(13, 25)))
    comparisons = hits = 0
    for ids in layouts:
        math_on = int(13 in ids)
        for mask in (1, 2, 3):
            visible = [v for v in ids if v > 12 or mask & (2 if v < 0 else 1)]
            for hide, zoom in ((0, 0), (mask, 0), (0, 1)):
                configure(reference, mask, math_on, visible, hide, zoom)
                configure(new, mask, math_on, ids, hide, zoom)
                snapshot = saved(new)
                expected = panel(reference, stale, live)
                actual = panel(new, stale, live)
                assert snapshot == saved(new), (ids, mask, 'selection changed')
                assert reference.order == new.order == visible, (reference.order, new.order, visible)
                assert expected == actual and reference.events == new.events
                comparisons += 1
                for x in (11, 80, 400, 930):
                    for y in (414, 445, 474, 495, 518, 530, 542):
                        assert Bench.call(new, rows, x, y) == Bench.call(reference, rows, x, y)
                        hits += 1
                assert snapshot == saved(new)
    print(f'{comparisons} matched RGB565 layouts, {hits} matching native touch tests, '
          'including Math, Zoom and hidden-but-enabled inputs')


def main():
    if not __debug__:
        raise SystemExit('Run without -O so that numerical checks are active.')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inputs', type=Path, default=paths.INPUTS)
    parser.add_argument('--combined', action='store_true')
    args = parser.parse_args()
    helper = Path(__file__).with_name('firmware-audit-pair.py')
    build = runpy.run_path(str(helper))['build']
    work = paths.ROOT / 'build/audit-fw'
    work.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        after = build(Path(tmp), args.inputs.resolve(), args.combined, auto=args.combined, active=True)
        from plus import pack
        before = paths.CANDIDATE.read_bytes()
        assert pack.sha(before) == pack.PLUS_SHA
        exercise(before, after)


if __name__ == '__main__':
    main()
