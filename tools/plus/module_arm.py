"""Run a compiled expression in the actual T10 loader and VM on a virtual SD card."""

import math
import struct

from plus import scope_module as mod
from plus.armtest import BASE
from plus.pack import PLUS_SHA, sha
from plus.paths import OUT
from plus.sd_test import BootCard, CardBench

STATE = 0x43BE1000
RESULT = 0x43300000
VECTOR = 0x43310000


def create_card(image, data):
    blocks = {}
    t = CardBench(image, blocks)
    if t.call(0x49BB4) or t.call(0x49B80):
        raise ValueError("Не удалось создать виртуальную карту")
    if data is not None:
        t.write_file(b"/SCOPE.MOD", data)
    return blocks


class VirtualModule:
    def __init__(self, data):
        self.rows = len(mod.decode(data)["outputs"])
        image = OUT.read_bytes()
        if sha(image) != PLUS_SHA:
            raise ValueError("Соберите проверенный образ Plus T10")
        self.device = t = BootCard(image, create_card(image, data))
        if not t.boot() or t.r(STATE + 8, "I") != 1 or t.writes:
            raise ValueError("Ошибка запуска SCOPE.MOD в ARM")

    def frame(self, inputs):
        t = self.device
        values = [inputs[key] if inputs.get(key) is not None else math.nan for key in mod.INPUTS]
        t.m.mem_write(VECTOR, struct.pack(f"<{len(values)}d", *values))
        t.call(t.panel["runModule"] - BASE, RESULT, VECTOR)
        active = t.r(RESULT + 7, "B")
        return [t.r(RESULT + 104 + 8*j, "d") if active & (1 << j) else None for j in range(self.rows)]
