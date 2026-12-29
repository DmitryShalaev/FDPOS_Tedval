"""Compiler, format checker and offline reference for Plus T10 SCOPE.MOD.

Input is JSON with arithmetic expressions, never executable Python. The
instrument independently verifies the bytecode before using a single value.
"""
import ast
import io
import json
import math
import operator
import re
import struct
import tokenize
import zlib
from pathlib import Path

SIZE = 612
MAX_SOURCE = 16384
MAX_CODE = 128
MAX_STACK = 16
MAX_REGS = 16
MAX_ROWS = 4
MAX_NUM = 32
LIMIT = 1e30
HEADER = struct.Struct("<4s4BHHI16s")
ROW = struct.Struct("<10s5sB")
OP = struct.Struct("BB")
NAMES = ("out num in row neg abs sqrt log10 valid add sub mul div min max "
         "lt le gt ge eq ne choose mean lowest highest count delta ema sigma").split()
INPUTS = tuple(f"{name}{k}" for k in (1, 2) for name in
               "max min dc rms peak vpp hz period high low duty negduty".split()) + (
    "sample_hz", "div_s", "samples", "segments", "requested", "captured", "accepted", "window_us",
    "latched", "forced", "rejected", "pulses", "min_high_ns", "min_low_ns", "violations", "clipped",
    "raw_dc1", "raw_rms1", "raw_ac1", "raw_min1", "raw_max1",
    "raw_dc2", "raw_rms2", "raw_ac2", "raw_min2", "raw_max2",
    "raw_product", "raw_cov", "raw_corr", "raw_samples", "raw_latched",
)
WATCH = ("off", "ch1", "ch2", "trigger")
STATUS = ("файл отсутствует", "готов", "ошибка карты", "неверная длина", "неподдерживаемая версия",
          "ошибка CRC32", "неверная подпись поля", "неверная программа")
BINARY = {ast.Add: "add", ast.Sub: "sub", ast.Mult: "mul", ast.Div: "div"}
COMPARE = {ast.Lt: "lt", ast.LtE: "le", ast.Gt: "gt", ast.GtE: "ge", ast.Eq: "eq", ast.NotEq: "ne"}
FUNCTIONS = {name: 1 for name in ("abs", "sqrt", "log10", "valid", "mean", "lowest", "highest",
                                  "count", "delta", "sigma")}
FUNCTIONS.update(min=2, max=2, ema=2, choose=3)


def check(ok, text):
    if not ok:
        raise ValueError(text)


def unique(items):
    result = {}
    for key, value in items:
        check(key not in result, f"Повтор поля {key!r}")
        result[key] = value
    return result


def read_source(path):
    with Path(path).open("rb") as f:
        raw = f.read(MAX_SOURCE + 1)
    check(len(raw) <= MAX_SOURCE, "Исходник превышает 16 КиБ")
    try:
        return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique)
    except RecursionError as exc:
        raise ValueError("Слишком глубокая вложенность JSON") from exc


def text(s, width, optional=False):
    check(isinstance(s, str) and len(s) < width and (s.strip() or optional) and
          all(32 <= ord(ch) <= 126 for ch in s),
          f"Нужна подпись из печатных ASCII, максимум {width - 1} знакомест, получено {s!r}")
    return s.encode("ascii")


def label(raw, optional=False):
    head, sep, tail = raw.partition(b"\0")
    check(sep and not any(tail), "Неверная граница подписи")
    value = head.decode("ascii")
    text(value, len(raw), optional)
    return value


def scalar(x):
    return type(x) in (float, int) and -LIMIT <= x <= LIMIT


def integer(x):
    return scalar(x) and int(x) == x


def parse_formula(text):
    """Keep the editor and CLI on the same small decimal expression language."""
    check(isinstance(text, str) and 0 < len(text) <= 512 and
          re.fullmatch(r"[\t-\r -~]+", text), "Нужна формула длиной до 512 символов ASCII")
    text = " ".join(text.split())
    depth = terms = 0
    last = ""
    try:
        for token in tokenize.generate_tokens(io.StringIO(text).readline):
            s = token.string
            if token.type == tokenize.NUMBER:
                check(re.fullmatch(r"(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?", s)
                      and not re.fullmatch(r"0\d+", s), "Используйте десятичную запись числа")
            elif token.type == tokenize.COMMENT:
                raise ValueError("Комментарии в формулах не поддерживаются")
            elif s == "(":
                depth += 1
                check(depth <= 48, "Слишком много вложенных скобок")
            elif s == ")":
                depth -= 1
                check(last != ",", "Лишняя запятая")
            if s and s not in ("(", ")", ","):
                terms += 1
                check(terms <= MAX_CODE, "Слишком длинное выражение")
            last = s
    except tokenize.TokenError as exc:
        raise ValueError("Проверьте скобки и числа") from exc
    return ast.parse(text, mode="eval").body


def arity(op):
    if op == "choose":
        return 3
    if op in ("num", "in", "row"):
        return 0
    return 2 if op in ("add", "sub", "mul", "div", "min", "max", "lt", "le", "gt", "ge", "eq", "ne", "ema") else 1


class Compiler:
    def __init__(self):
        self.constants = []
        self.program = []
        self.regs = 0

    def emit(self, op, arg=0):
        if NAMES.index(op) >= NAMES.index("mean"):
            arg = self.regs
            self.regs += 1
            check(self.regs <= MAX_REGS, "Больше 16 функций с памятью")
        check(len(self.program) < MAX_CODE, "Больше 128 команд")
        self.program.append((NAMES.index(op), arg))

    def expression(self, node, row, depth=0):
        check(depth <= MAX_CODE, "Слишком глубокое выражение")
        def visit(child):
            self.expression(child, row, depth + 1)

        if isinstance(node, ast.Constant):
            check(scalar(node.value), "Нужна числовая константа от −1e30 до 1e30")
            number = float(node.value)
            if number not in self.constants:
                check(len(self.constants) < MAX_NUM, "Больше 32 разных констант")
                self.constants.append(number)
            self.emit("num", self.constants.index(number))
        elif isinstance(node, ast.Name):
            if node.id in INPUTS:
                self.emit("in", INPUTS.index(node.id))
            else:
                check(node.id in [f"out{j+1}" for j in range(row)],
                      f"Неизвестный вход или ссылка вперёд {node.id!r}")
                self.emit("row", int(node.id[3:]) - 1)
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            visit(node.operand)
            if isinstance(node.op, ast.USub):
                self.emit("neg")
        elif isinstance(node, ast.BinOp) and type(node.op) in BINARY:
            visit(node.left)
            visit(node.right)
            self.emit(BINARY[type(node.op)])
        elif isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in COMPARE:
            visit(node.left)
            visit(node.comparators[0])
            self.emit(COMPARE[type(node.ops[0])])
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            name = node.func.id
            check(name in FUNCTIONS and not node.keywords and len(node.args) == FUNCTIONS[name],
                  f"Неизвестная функция или число аргументов {name!r}")
            for child in node.args:
                visit(child)
            self.emit(name)
        else:
            raise ValueError(f"Недопустимая операция {type(node).__name__}")


def compile_module(source):
    check(isinstance(source, dict) and set(source) <= {"name", "display", "outputs", "watch", "threshold_ns"},
          "Проверьте поля описания модуля")
    name = text(source.get("name"), 16)
    display = source.get("display", True)
    watch = source.get("watch", "off")
    limit = source.get("threshold_ns", 0)
    check(type(display) is bool, "display принимает true или false")
    check(watch in WATCH, "watch принимает off, ch1, ch2 или trigger")
    check(integer(limit) and 0 <= limit <= 1_000_000_000 and (watch != "off" or not limit),
          "Для ненулевого порога в нс выберите вход watch")
    rows = source.get("outputs")
    check(isinstance(rows, list) and 1 <= len(rows) <= MAX_ROWS, "Укажите от 1 до 4 показателей")
    compiler = Compiler()
    buf = bytearray(SIZE)
    for i, row in enumerate(rows):
        check(isinstance(row, dict) and set(row) <= {"label", "unit", "digits", "expr"},
              f"Неизвестное поле показателя {i + 1}")
        digits, expr = row.get("digits", 3), row.get("expr")
        check(integer(digits) and 0 <= digits <= 6, "Число знаков должно быть от 0 до 6")
        ROW.pack_into(buf, 32 + 16 * i, text(row.get("label"), 10), text(row.get("unit", ""), 5, True), int(digits))
        try:
            compiler.expression(parse_formula(expr), i)
        except (SyntaxError, ValueError, RecursionError) as exc:
            raise ValueError(f"Показатель {i + 1}, ошибка в формуле {expr!r}. {exc}") from exc
        compiler.emit("out")
    HEADER.pack_into(buf, 0, b"SCM1", 1, len(rows), int(display), WATCH.index(watch),
                     len(compiler.program), len(compiler.constants), int(limit), name)
    for i, n in enumerate(compiler.constants):
        struct.pack_into("<d", buf, 96 + 8*i, n)
    for i, op in enumerate(compiler.program):
        OP.pack_into(buf, 352 + 2*i, *op)
    struct.pack_into("<I", buf, SIZE - 4, zlib.crc32(buf[:-4]))
    decode(buf)
    return bytes(buf)


def decode(buf):
    check(len(buf) == SIZE, "Файл SCOPE.MOD должен занимать ровно 612 байт")
    magic, version, rows, visible, watch, ops, constants, limit, title = HEADER.unpack_from(buf)
    check(magic == b"SCM1" and version == 1, STATUS[4])
    crc = zlib.crc32(buf[:-4])
    check(struct.unpack_from("<I", buf, SIZE - 4)[0] == crc, STATUS[5])
    check(1 <= rows <= MAX_ROWS and ops <= MAX_CODE and constants <= MAX_NUM and
          visible <= 1 and watch < len(WATCH) and limit <= 1_000_000_000 and (watch or not limit), STATUS[7])
    items = []
    for i in range(rows):
        name, unit, dp = ROW.unpack_from(buf, 32 + 16*i)
        check(dp <= 6, STATUS[6])
        items.append(dict(label=label(name), unit=label(unit, True), digits=dp))
    numbers = list(struct.unpack_from(f"<{constants}d", buf, 96))
    check(all(scalar(n) for n in numbers), STATUS[7])
    depth = peak = regs = done = 0
    code = []
    for i in range(ops):
        op, arg = OP.unpack_from(buf, 352 + 2*i)
        check(op < len(NAMES) and done < rows, STATUS[7])
        name = NAMES[op]
        need = arity(name)
        check(depth >= need, f"Недостаточно аргументов в команде {i}")
        if name == "out":
            check(arg == 0 and depth == 1, STATUS[7])
            done += 1
            depth = 0
        else:
            depth += 1 - need
            peak = max(peak, depth)
            check(depth <= MAX_STACK, "Глубина стека больше 16")
            if not need:
                check(arg < {"num": constants, "in": len(INPUTS), "row": done}[name], STATUS[7])
            elif op >= NAMES.index("mean"):
                check(arg == regs and regs < MAX_REGS, STATUS[7])
                regs += 1
            else:
                check(not arg, STATUS[7])
        code.append((name, arg))
    check(done == rows and not depth, STATUS[7])
    return dict(name=label(title), display=bool(visible), watch=WATCH[watch], threshold_ns=limit,
                outputs=items, constants=numbers, code=code, registers=regs, stack=peak, crc=crc)

ARITHMETIC = dict(neg=operator.neg, abs=abs, sqrt=math.sqrt, log10=math.log10,
                  add=operator.add, sub=operator.sub, mul=operator.mul, div=operator.truediv,
                  min=min, max=max, lt=operator.lt, le=operator.le, gt=operator.gt, ge=operator.ge,
                  eq=operator.eq, ne=operator.ne)


class Simulation:
    """Offline evaluator for checking a compiled module against test vectors."""
    def __init__(self, data):
        self.module = decode(data)
        self.reset()

    def reset(self):
        self.state = [None] * self.module["registers"]

    def calculate(self, op, slot, args):
        if op == "valid":
            return float(args[0] is not None)
        if op == "choose":
            return None if args[0] is None else args[1] if args[0] else args[2]
        if None in args:
            return None
        if op in ARITHMETIC:
            try:
                return float(ARITHMETIC[op](*args))
            except (ArithmeticError, ValueError):
                return None
        x = args[0]
        prev = self.state[slot]
        if op == "delta":
            self.state[slot] = x
            return None if prev is None else x - prev
        if op in ("mean", "sigma"):
            n, mean, m2 = prev or (0, 0.0, 0.0)
            if n < 0xffffffff:
                new = mean + (x - mean) / (n + 1)
                n, mean, m2 = n + 1, new, m2 + (x - new) * (x - mean)
                self.state[slot] = (n, mean, m2)
            return mean if op == "mean" else math.sqrt(m2 / n)
        if op == "ema":
            if not 0 < args[1] <= 1:
                return None
            value = x if prev is None else prev + args[1] * (x - prev)
        elif op == "lowest":
            value = x if prev is None else min(prev, x)
        elif op == "highest":
            value = x if prev is None else max(prev, x)
        elif op == "count":
            value = float(min((prev or 0) + (x != 0), 0xffffffff))
        else:
            raise ValueError(f"Недоступная операция {op}")
        self.state[slot] = value
        return value

    def frame(self, inputs):
        check(isinstance(inputs, dict) and all(k in INPUTS and (v is None or scalar(v))
                                             for k, v in inputs.items()), "Неверные входные данные")
        stack, results = [], []
        for op, arg in self.module["code"]:
            if op == "out":
                results.append(stack.pop())
            elif op == "num":
                stack.append(self.module["constants"][arg])
            elif op == "in":
                value = inputs.get(INPUTS[arg])
                stack.append(None if value is None else float(value))
            elif op == "row":
                stack.append(results[arg])
            else:
                start = len(stack) - arity(op)
                value = self.calculate(op, arg, stack[start:])
                stack[start:] = [value if scalar(value) else None]
        return results


def read_module(path):
    with Path(path).open("rb") as f:
        data = f.read(SIZE + 1)
    decode(data)
    return data


def decode_report(packet):
    check(len(packet) == 144 and packet[:4] == b"DME1", "Нет ответа DME1 от T10")
    status, n, flags, valid = packet[4:8]
    checksum, updates, frame, tick = struct.unpack_from("<4I", packet, 8)
    epoch, inputs = struct.unpack_from("<II", packet, 136)
    check(status < len(STATUS) and flags <= 7 and inputs <= 63 and valid < (1 << n) and
          (1 <= n <= MAX_ROWS if status == 1 else n == 0), "Неверный заголовок DME1")
    out = []
    for i in range(n):
        name, unit, dp = ROW.unpack_from(packet, 40 + 16*i)
        value, = struct.unpack_from("<d", packet, 104 + 8*i)
        check(dp <= 6 and scalar(value), "Неверное число DME1")
        out.append(dict(label=label(name), unit=label(unit, True), digits=dp,
                        value=value if valid & (1 << i) else None))
    return dict(status=status, message=STATUS[status], name=label(packet[24:40], status != 1),
                crc=checksum, updates=updates, frame=frame, tick=tick, epoch=epoch, inputs=inputs,
                display=bool(flags & 1), active=bool(flags & 2), stopped=bool(flags & 4), outputs=out)
