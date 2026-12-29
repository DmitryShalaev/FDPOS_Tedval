"""Normal must retain only completed records, even through repeated cancelled waits."""

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_R2

from plus.dpo_test import SegmentBus, CH, SYS, BASE, OUT


class Normal(SegmentBus):
    def __init__(self, image, tb, mask):
        super().__init__(image)
        self.w(SYS + 0x3E, "B", mask & 1)
        self.w(SYS + 0x102, "B", mask >> 1)
        self.w(SYS + 0x27C, "B", int(mask == 2))
        self.w(SYS + 0x27A, "B", 2)
        self.arm(tb)
        self.n = n = self.r(SYS + 0x2B0, "I")
        self.channels = [c for k, c in enumerate(CH) if mask & (1 << k)]
        a = 0x42C62AF4 + (51000 - n)
        self.w(SYS + 0x7B4, "III", a, a + 102000, n)
        self.w(SYS + 0x644, "H", 0)
        self.w(SYS + 0x86E, "HHBB", 1, 1, 0, 0)
        self.i = self.words = 0
        self.abort = False
        for c in CH:
            self.m.mem_write(c, b"\xad\xde" * 201000)

        def ready(*_):
            if self.abort:
                self.w(SYS + 0x38, "B", 0)

        def copied(cpu, *_):
            if BASE + 0x413F8 <= cpu.reg_read(UC_ARM_REG_LR) < BASE + 0x414EC:
                self.words += cpu.reg_read(UC_ARM_REG_R2)

        self.m.hook_add(UC_HOOK_CODE, ready, begin=BASE + 0x41530, end=BASE + 0x41530)
        self.m.hook_add(UC_HOOK_CODE, copied, begin=BASE + 0x35728, end=BASE + 0x35728)

    def adc(self, *_):
        self.i += 1
        self.w(SYS + 0x279, "B", 1)
        for k in range(2):
            # Distinct start, body and end in every record, including the disabled input.
            sample = 15000 + 500 * k + 30 * self.i
            raw = b"".join((sample + d).to_bytes(2, "little") * n
                           for d, n in ((-10, 1), (0, self.n - 2), (10, 1)))
            self.m.mem_write(self.r(SYS + 0x7B4 + 4 * k, "I"), raw)

    def before_filter(self, *_):
        assert not self.abort
        self.filtered = True
        n = self.n
        for j in range(self.count):
            for offset, v in ((0x2C4, j * n), (0x38C, j * n + n // 2), (0x454, n)):
                assert self.r(SYS + offset + 4 * j, "I") == v
        for k, c in enumerate(CH):
            if c in self.channels:
                head = self.m.mem_read(self.r(SYS + 0x7B4 + 4 * k, "I"), n * 2)
                tail = self.old[k][:(self.count - 1) * n * 2]
                assert self.m.mem_read(c, self.count * n * 2) == head + tail

    def sequence(self):
        depth = self.r(SYS + 0x582, "H")
        assert depth in (1, 2, 4, 6)
        self.count = 0
        for self.abort in (True, False, False, False, True, True, False, False,
                           True, False, False, False, True, False, True):
            self.old = [self.m.mem_read(c, 402000) for c in CH]
            self.words = 0
            self.filtered = False
            if not self.abort:
                self.count = min(depth, self.count + 1)
            self.call(0x413C8)
            assert self.filtered != self.abort
            for addr in (0x586, 0x550, 0x5D0):
                assert self.r(SYS + addr, "H") == self.count
            for k, c in enumerate(CH):
                skip = self.count * 2 * self.n if not self.abort and c in self.channels else 0
                assert self.m.mem_read(c + skip, 402000 - skip) == self.old[k][skip:]
            expected = 0 if self.abort else (self.count - 1) * self.n * len(self.channels)
            assert self.words == expected, (self.words, expected)
        return depth


def main():
    image = OUT.read_bytes()
    depths = {Normal(image, tb, mask).sequence()
              for tb, mask in ((13, 3), (13, 1), (13, 2), (18, 3), (19, 3), (27, 3))}
    assert depths == {1, 2, 4, 6}
    print("Normal: 90 waits, depth 1/2/4/6, CH1, CH2, dual, bit-exact history and copy budget OK")


if __name__ == "__main__":
    main()
