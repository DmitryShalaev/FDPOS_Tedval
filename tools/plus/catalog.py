"""Reproduce the v0.2.7 UI index. This optional step needs Unicorn.
Only locations and alignment bytes from the original are recorded."""

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_R0

from plus.armtest import BASE, Machine
from plus.pack import SHA, sha
from plus.paths import BUILD, ORIG


def index(image):
    if sha(image) != SHA:
        raise ValueError("Wrong base ISO")
    m = Machine(image)
    rows = {}

    def watch(cpu, addr, size, user):
        i, p, x, y = [cpu.reg_read(UC_ARM_REG_R0 + k) for k in range(4)]
        k = (addr - BASE - 0x4589C) // 0x30
        assert (i, k) not in rows and i < 141 and BASE < p < BASE + 0x954A4
        rows[i, k] = (p - BASE, x & 255, y & 255)

    for a in range(0x4589C, 0x4595C, 0x30):
        m.m.hook_add(UC_HOOK_CODE, watch, begin=BASE + a, end=BASE + a)
    m.run(0x45974)
    assert len(rows) == 564
    return "".join(
        " ".join("%05x %02x %02x" % rows[i, k] for k in [0, 1, 3]) + "\n" for i in range(141)
    )


if __name__ == "__main__":
    data = index(ORIG.read_bytes())
    (BUILD / "original-ui.txt").write_text(data, encoding="ascii", newline="\n")
    print("141 UI rows, 3 original languages, index SHA256", sha(data.encode()))
