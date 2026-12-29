"""Execute the built M3 program with local RCC/TIM2/TIM3 register models only."""
import random
import struct
import unittest
from unittest.mock import patch

from unicorn import Uc, UC_ARCH_ARM, UC_MODE_MCLASS, UC_MODE_THUMB, UC_HOOK_MEM_WRITE, UC_HOOK_MEM_READ
from unicorn.arm_const import UC_CPU_ARM_CORTEX_M3, UC_ARM_REG_PC, UC_ARM_REG_SP

import stim


RCC = 0x40021000
TIM2 = 0x40000000
TIM3 = TIM2 + 0x400
CRL = 0x40010800
DMA = 0x40020000
BUFFER = 0x20004000
BASE = stim.BASE
BOX = stim.BOX
EXPECTED = [
    (0, 0, 0, 0), (4, 40000, 20000, 20000), (2, 40000, 4000, 36000),
    (1, 8000, 4000, 4000), (1, 8000, 2000, 6000), (1, 800, 8, 792),
    (1, 80, 20, 60), (1, 8, 4, 2), (1, 4000, 1, 2001), (1, 400, 1, 201),
    (1, 40, 21, 1), (1, 8000, 7200, 7840), (0, 0, 0, 0), (0, 0, 0, 0),
    (1, 8394, 4197, 4197), (1, 800, 400, 400), (1, 80, 40, 40), (1, 8, 4, 4),
    (1, 8000, 4000, 0), (1, 8000, 0, 4000), (1, 8000, 4000, 8000),
    (1, 8000, 8000, 4000), (1, 8, 4, 0), (1, 8, 0, 4),
    (1, 8, 4, 0), (1, 8, 0, 4), (1, 8000, 4000, 0), (1, 8000, 0, 4000),
    (1, 8000, 800, 7200),
    None, None, None, None,  # DMA profiles 29..32, exercised in model.py
    (1, 4, 1, 1), (1, 8, 4, 4), (1, 8, 4, 4), (1, 8, 0, 4), (1, 8, 4, 0),
    (20, 40000, 20000, 20000), (1, 16, 8, 8), (1, 8, 3, 5), (1, 8, 5, 3),
]
SLOW_PINS = {24: 0x29, 25: 0x92, 26: 0x29, 27: 0x92, 36: 0x92, 37: 0x29}
SERIAL = "0123456789ABCDEF"
PROBE = "ST-LINK SN  : " + SERIAL + "\n"
DEVICE = PROBE + """
  0xE0042000 : 20036410
  0x1FFFF7E0 : 0040
  0xE000ED00 : 411FC231
"""


class Arm:
    def __init__(self, hse=True):
        self.cpu = m = Uc(UC_ARCH_ARM, UC_MODE_MCLASS | UC_MODE_THUMB)
        m.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_M3)
        m.mem_map(BASE, 0x5000)
        m.mem_map(TIM2, 0x1000)
        m.mem_map(0x40010000, 0x1000)
        m.mem_map(0x40012000, 0x2000)
        m.mem_map(0x40004000, 0x1000)
        m.mem_map(DMA, 0x1000)
        m.mem_map(RCC, 0x1000)
        m.mem_map(0xe000e000, 0x1000)
        self.hse = hse
        self.pins = 0
        self.started = []
        self.writes = []
        self.w(CRL, 0x44444444)
        self.w(RCC, 0x303)
        image = stim.BIN.read_bytes()
        stim.check_vectors(image)
        m.mem_write(BASE, image)
        sp, pc = struct.unpack_from("<2I", image)
        m.reg_write(UC_ARM_REG_SP, sp)
        m.hook_add(UC_HOOK_MEM_READ, self.sync, begin=RCC, end=RCC+4)
        m.hook_add(UC_HOOK_MEM_WRITE, self.store)
        m.emu_start(pc, 0, count=2000 if hse else 8000000)

    def w(self, a, v):
        self.cpu.mem_write(a, struct.pack("<I", v))

    def r(self, a):
        return struct.unpack("<I", self.cpu.mem_read(a, 4))[0]

    def sync(self, m, access, a, size, value, user):
        v = self.r(a)
        if a == RCC:
            active = (1 << 24) | (int(self.hse) << 16) | 1
            self.w(a, (v & ~0x2020002) | ((v & active) << 1))
        if a == RCC + 4:
            self.w(a, (v & ~12) | ((v & 3) << 2))

    def store(self, m, access, a, size, value, user):
        if BASE + 0x4900 <= a < BASE + 0x5000 or BOX <= a < BOX + 32:
            return
        if BUFFER <= a < BUFFER+1280:
            assert size == 4 and not (self.r(DMA+28) & 1)
            assert value in {3, 0x10002, 0x20001, 0x30000}
            return
        assert size == 4 and a in {
            0xe000e010, 0xe000ed08, 0x40010004, CRL, CRL + 16, CRL + 20,
            RCC, RCC + 4, RCC + 16, RCC + 20, RCC + 24, RCC + 28,
            *(DMA + o for o in (4, 28, 32, 36, 40)),
            *(TIM2 + o for o in (0, 12, 16, 20, 24, 32, 36, 40, 44, 52, 56)),
            *(TIM3 + o for o in (0, 20, 40, 44))
        }, hex(a)
        if TIM2 <= a < TIM3 + 64 or a == CRL:
            self.writes.append((a, value))
        if a == DMA+4:
            assert value == 0xf0
            self.w(DMA, self.r(DMA) & ~value)
        if a == TIM2+20:
            assert self.r(TIM2+12) == 0
        if a == TIM2 and value and self.r(TIM2+12):
            assert self.r(DMA+28) == 0x2ab1 and self.r(TIM2+12) == 256
            self.started.append(self.r(DMA+32))
        if a == RCC + 16 and (value & 1):
            m.mem_write(TIM2, bytes(64))
        if a == RCC + 16 and (value & 2):
            m.mem_write(TIM3, bytes(64))
        if a == CRL + 16:
            assert value in (1, 2, 1 << 16, 2 << 16, 3, 0x10002, 0x20001, 0x30000)
            self.pins = (self.pins | (value & 3)) & ~(value >> 16)
        if a == CRL + 20:
            assert value in (1, 2, 3)
            self.pins &= ~value

    def send(self, value):
        self.writes.clear()
        self.w(BOX + 4, value)
        self.cpu.emu_start(self.cpu.reg_read(UC_ARM_REG_PC) | 1, 0,
                           count=18000 if 29 <= (value & 255) <= 32 else 1000)
        return struct.unpack("<8I", self.cpu.mem_read(BOX, 32))


class Program(unittest.TestCase):
    def test_all_profiles(self):
        arm = Arm()
        self.assertEqual(len(stim.PROFILES), len(EXPECTED))
        self.assertEqual(stim.MAGIC, 0x35534C50)
        self.assertEqual(arm.r(BOX), stim.MAGIC)
        self.assertEqual(arm.r(BOX+12), 8000000)
        self.assertEqual(arm.r(RCC + 4) & 15, 5)
        self.assertEqual(arm.r(0xe000ed08), BASE)
        indices = [i for i, recipe in enumerate(EXPECTED) if recipe]
        for seq, i in enumerate([*indices, 11, 11, 0, 5, 0]):
            req = stim.TAG | ((1 + seq) << 8) | i
            div, ticks, a, b = EXPECTED[i]
            self.assertEqual(arm.send(req),
                             (stim.MAGIC, req, req, 8000000, 0, div, ticks, a | b << 16))
            crl = 0x44444400 | SLOW_PINS.get(i, 0x99 if div else 0x22)
            self.assertEqual(arm.r(CRL), crl)
            self.assertEqual(arm.r(TIM3), int(i in SLOW_PINS))
            writes = arm.writes.copy()
            if i in SLOW_PINS:
                psc = 19 if i in (36, 37) else 3
                self.assertEqual([arm.r(TIM3+o) for o in (28, 32, 40, 44)], [0, 0, psc, 39999])
                self.assertEqual([(a-TIM3, v) for a, v in writes if TIM3 <= a < TIM3+64],
                                 [(40, psc), (44, 39999), (20, 1), (0, 1)])
                for counter in (0, 19999, 20000, 39999, 0, 31000):
                    arm.w(TIM3 + 0x24, counter)
                    self.assertEqual(arm.send(req)[2], req)
                    expected = 1 if i in (25, 27, 36) else 2
                    self.assertEqual(arm.pins, expected if counter >= 20000 else 0)
            if div:
                cen = 9 if i == 11 else 1
                ccer = {34: 0x13, 35: 0x31}.get(i, 0x11)
                mode = 0x3030 if i in (8, 9, 10, 33) else 0x7070 if i == 11 else 0x6868
                self.assertEqual(arm.r(TIM2), cen)
                self.assertEqual(arm.r(TIM2+0x20), ccer)
                self.assertEqual(arm.r(TIM2+0x18), mode)
                self.assertEqual(arm.r(TIM2+0x24), ticks - 1 if mode == 0x6868 else 0)
                self.assertEqual([arm.r(TIM2+o) for o in (40, 44, 52, 56)],
                                 [div - 1, ticks - 1, a, b])
                # Check the instruction trace. Identical final values after a
                # premature UG would conceal uninitialised shadow registers.
                sequence = [(TIM2+0x18, mode), (TIM2+0x34, a), (TIM2+0x38, b),
                            (TIM2+0x14, 1), (TIM2+0x20, ccer), (CRL, crl), (TIM2, cen)]
                regs = {reg for reg, _ in sequence}
                self.assertEqual([(r, v) for r, v in writes if r in regs and
                                  (r != TIM2 or v) and (r != CRL or v == crl)], sequence, i)
            else:
                self.assertEqual(arm.r(TIM2), 0)
                self.assertEqual(arm.pins, {12: 1, 13: 2}.get(i, 0))
        for bad in (0xffffffff, stim.TAG | len(stim.PROFILES), 7):
            self.assertEqual(arm.send(bad)[4], 7)
            self.assertEqual(arm.r(TIM2), 0)
            self.assertEqual(arm.pins, 0)
        self.assertEqual(arm.send(stim.TAG)[4], 0)

    def test_duty_sweep(self):
        arm = Arm()
        req = stim.TAG | stim.PROFILES.index("1k-sweep")
        arm.send(req)
        for i in range(1, 6402):
            arm.w(TIM2 + 16, 1)
            arm.cpu.emu_start(arm.cpu.reg_read(UC_ARM_REG_PC) | 1, 0, count=130)
            a, b = arm.r(TIM2 + 52), arm.r(TIM2 + 56)
            self.assertEqual((arm.r(TIM2 + 16), a+b, arm.r(BOX+28)), (0, 8000, a | b << 16))
            self.assertEqual(a, 7200 - 2*abs(i % 6400 - 3200))
        arm.send(stim.TAG | 256)
        self.assertEqual((arm.r(TIM2), arm.pins), (0, 0))
        self.assertEqual(arm.send(req)[7], 800 | 7200 << 16)

    def test_mixed_switches(self):
        arm, rng = Arm(), random.Random(38403)
        for i in range(160):
            profile = rng.choice((0, 3, 7, 18, 19, 22, 23, *SLOW_PINS, 33, 34, 35, 38, 39, 40, 41))
            request = stim.TAG | ((i + 1) << 8) | profile
            self.assertEqual(arm.send(request)[1:3], (request, request))
            if profile not in SLOW_PINS:
                self.assertEqual((arm.r(TIM3), arm.pins), (0, 0))
                continue
            for _ in range(12):
                count = rng.randrange(40000)
                arm.w(TIM3 + 36, count)
                arm.cpu.emu_start(arm.cpu.reg_read(UC_ARM_REG_PC) | 1, 0, count=rng.randrange(130, 1311))
                self.assertEqual(arm.r(TIM3 + 36), count)
                pin = 2 if profile in (24, 26, 37) else 1
                self.assertEqual(arm.pins, pin if count >= 20000 else 0)

    def test_legacy_refuses_new_modes_before_writing(self):
        old = PROBE + ("0x20004800 : 31534C50 00000000 00000000 007A1200 "
                        "00000000 00000000 00000000 00000000\n0xE000ED08 : 20000000\n")
        with patch.object(stim, "cli", side_effect=[PROBE, DEVICE, old, old]) as command:
            source = stim.Source()
            self.assertEqual(source.status(), "idle")
            with self.assertRaisesRegex(RuntimeError, "updated SRAM"):
                source.select("1m-50")
            self.assertEqual(command.call_count, 4)
            self.assertFalse(any("-w32" in c.args for c in command.call_args_list))
        old = old.replace("31534C50", "32534C50")
        with patch.object(stim, "cli", side_effect=[PROBE, DEVICE, old]) as command:
            with self.assertRaisesRegex(RuntimeError, "updated SRAM"):
                stim.Source().select("1k-sweep")
            self.assertFalse(any("-w32" in c.args for c in command.call_args_list))

    def test_pls4_compatible_and_new_host_status(self):
        names = ("idle 50 100-asym 1k 1k-asym 10k-narrow 100k-asym 1m-asym 1k-lag "
                 "10k-lag 100k-lead single dc1 dc2 953 10k 100k 1m 1k-low low-1k "
                 "1k-high high-1k 1m-low low-1m 1m-50 50-1m 1k-50 50-1k 1k-sweep "
                 "uart spi i2c-pattern marker").split()
        self.assertEqual(list(stim.PROFILES[:33]), names)
        source = object.__new__(stim.Source)

        def dump(magic, cmd, error=0):
            return (f"0x20004800 : {magic:08x} {cmd:08x} {cmd:08x} 007A1200 "
                    f"{error:08x} 00000001 00000008 00040004\n0xE000ED08 : 20000000\n")

        for i, name in enumerate(stim.PROFILES):
            cmd = stim.TAG | 256 | i
            magic = 0x34534c50 if i < 33 else 0x35534c50
            with patch.object(source, "link", side_effect=[dump(magic, 0), "", dump(magic, cmd)]) as link, \
                    patch("builtins.print") as output:
                self.assertEqual(source.select(name), name)
                self.assertEqual(link.call_args_list[1].args, ("-w32", hex(BOX+4), hex(cmd)))
                self.assertEqual("clocks/step" in output.call_args_list[0].args[0], 29 <= i <= 32)
                self.assertIn("PLS4" if i < 33 else "PLS5", output.call_args_list[0].args[0])
            if i >= 33:
                with patch.object(source, "link", return_value=dump(0x34534c50, 0)) as link:
                    with self.assertRaisesRegex(RuntimeError, "updated SRAM"):
                        source.select(name)
                    self.assertEqual(link.call_count, 1)

        with patch.object(source, "link", return_value=dump(0x34534c50, 0)):
            with self.assertRaisesRegex(RuntimeError, "different SRAM version"):
                source.status(0)
        for magic in (0x34534c50, 0x35534c50):
            for cmd, error in ((stim.TAG | 255, 7), (stim.TAG | 32, 8)):
                fail = dump(magic, cmd, error)
                with patch.object(source, "link", return_value=fail) as link:
                    with self.assertRaisesRegex(RuntimeError, "profile error"):
                        source.select("1k")
                    self.assertEqual(link.call_count, 1)
                with patch.object(source, "link", side_effect=[fail, "", dump(magic, stim.TAG | 256)]), \
                        patch("builtins.print"):
                    self.assertEqual(source.select("idle"), "idle")

    def test_no_crystal(self):
        arm = Arm(hse=False)
        self.assertEqual(arm.send(stim.TAG + 4)[2:5], (0, 0, 5))
        self.assertEqual(arm.r(TIM2), 0)
        self.assertEqual(arm.pins, 0)

    def test_host(self):
        self.assertEqual(stim.probe_id(PROBE), SERIAL)
        self.assertEqual(stim.validate_device(DEVICE), (0x20036410, 0x411fc231, 64))
        for bad in ("", PROBE*2, "ST-LINK SN : ?\n" + PROBE):
            self.assertRaises(ValueError, stim.probe_id, bad)
        for wrong in ("0040", "20036410", "411FC231"):
            self.assertRaises(ValueError, stim.validate_device, DEVICE.replace(wrong, "0000"))
        for bad in (b"", bytes(256), bytes(0x4801), b"\0\0\0\x08"*16 + bytes(8)):
            self.assertRaises(ValueError, stim.check_vectors, bad)
        with patch.object(stim, "cli", side_effect=[PROBE, DEVICE, PROBE + "0x20004800 : 31534C50"]):
            s = stim.Source()
            self.assertRaises(RuntimeError, s.select, "1k")


if __name__ == "__main__":
    unittest.main()
