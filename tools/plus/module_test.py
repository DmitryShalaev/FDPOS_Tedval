"""T10 card → verifier → VM → acquisition → interrupt, on the exact ARM image."""

import math
import random
import statistics
import struct
import zlib

from plus import scope_module as mod
from plus.armtest import BASE, SYS, TOUCH
from plus.dpo_test import SegmentBus
from plus.module_arm import STATE, VECTOR, VirtualModule, create_card
from plus.pack import PLUS_SHA, sha
from plus.paths import OUT, ROOT
from plus.sd_test import BootCard


def check_error(fn, *args):
    try:
        fn(*args)
    except ValueError:
        return
    raise AssertionError(f"Unexpected success in {fn.__name__}")


def source(*expressions):
    return {"name": "EVAL", "outputs": [dict(label=f"row{k}", expr=e) for k, e in enumerate(expressions)]}


def compile_errors():
    for formula in ("", "out1", "out2", "()", "x[0]", "y.z()", "abs(1,2)", "0j", "NaN", "1e90",
                    "abs(x=2)", "1%3", "100**2", "vpp1 and vpp2", "1<2<3", "vpp1 if dc1 else dc2",
                    "True", "0x" + "0" * 511, "1+(" * 17 + "1" + ")" * 17,
                    "mean(" * 17 + "1" + ")" * 17, "+".join(str(k) for k in range(34)),
                    "+".join("vpp1" for _ in range(70))):
        check_error(mod.compile_module, source(formula))
    for changes in (dict(missing=True), dict(watch="auto"), dict(threshold_ns=1), dict(display="true"),
                    dict(display=0), dict(name="A"*16), dict(name="™"), dict(name="\n"), dict(name=" "),
                    dict(outputs=[]), dict(outputs=source("dc1")["outputs"]*5)):
        check_error(mod.compile_module, source("vpp1") | changes)
    check_error(mod.unique, [("x", 1), ("x", 1)])
    check_error(mod.Simulation(mod.compile_module(source("dc1"))).frame, {"dc1": math.nan})


def example(name):
    return mod.compile_module(mod.read_source(ROOT / "modules" / f"{name}.json"))


def alter(data, start, patch, update=True):
    buf = bytearray(data)
    buf[start:start+len(patch)] = patch
    if update:
        struct.pack_into("<I", buf, 608, zlib.crc32(buf[:608]))
    return bytes(buf)


def mount(image):
    data = example("gain")
    assert len(data) == 612 and data[:4] == b"SCM1"
    for payload, expected in (
        (None, 0), (b"", 3), (data + b"X", 3), (data[:-1], 3), (data*2, 3),
        (alter(data, 4, b"\x02"), 4), (alter(data, 352, b"\x07", False), 5),
        (alter(data, 16, b"A"*16), 6), (alter(data, 42, b"\x1b"), 6), (alter(data, 47, b"\x07"), 6),
        (alter(data, 5, b"\x05"), 7), (alter(data, 8, b"\x81"), 7), (alter(data, 10, b"\x21"), 7),
        (alter(data, 96, struct.pack("<d", math.nan)), 7), (alter(data, 96, struct.pack("<d", math.inf)), 7),
        (alter(data, 352, b"\xff"), 7), (alter(data, 352, b"\x00"), 7), (alter(data, 353, bytes([len(mod.INPUTS)])), 7),
        (alter(data, 352, b"\x03\0"), 7), (alter(data, 352, b"\x02\0"*17), 7), (data, 1)
    ):
        blocks = create_card(image, payload)
        t = BootCard(image, blocks)
        t.m.mem_write(STATE, bytes([0xA5])*4096)
        assert t.boot() and not t.writes
        status = t.r(STATE+8, "I")
        assert status == expected, (status, expected)
        assert bool(t.r(STATE, "I")) == (status == 1)
        if payload and status != 1:
            check_error(mod.decode, payload)
    # Force I/O failures in both the first and the final module sector.
    for prefix in (data[:512], data[512:]):
        r = BootCard(image, blocks)
        r.fail_read = next(k for k, chunk in blocks.items() if chunk.startswith(prefix))
        assert r.boot() and r.fail_read is None and not r.writes
        assert r.r(STATE+8, "I") == 2 and r.r(STATE, "I") == 0
    for part in (1, 2):
        r = BootCard(image, blocks)
        r.fail_flash = part
        r.fail_read = next(k for k, chunk in blocks.items() if chunk.startswith(data[:512]))
        assert not r.boot() and r.fail_read is not None and not r.writes and not r.r(STATE, "I")
    return t


def mutation_test(t):
    # Directly call the guest validator, using the RAM occupied by the
    # already mounted file even if GCC propagated its address statically.
    rng = random.Random(135001)
    base = STATE + t.m.mem_read(STATE, 4096).index(b"SCM1")
    func = next(name for name in t.panel if name.split(".")[0] == "checkModule")
    patterns = [example("gain"), example("pwm"), mod.compile_module(source(
        "choose(valid(dc1),sigma(dc1),ema(dc2,.4))", "count(out1<2)", "abs(delta(highest(out2)))")),
        mod.compile_module(source(*(["+".join("1" for _ in range(16))]*4)))]
    assert len(mod.decode(patterns[-1])["code"]) == 128
    valid = invalid = 0
    for repeat in range(768):
        data = rng.choice(patterns)
        region = rng.choice([(0,96), (96,120), (352,352+2*mod.HEADER.unpack_from(data)[5]), (0,608)])
        i = rng.randrange(*region)
        data = alter(data, i, bytes([data[i] ^ (1 << rng.randrange(8))]))
        t.m.mem_write(base, data)
        accepted = t.extension(func, base) == 1
        try:
            mod.decode(data)
            valid += 1
            assert accepted, (repeat, i)
        except ValueError:
            invalid += 1
            assert not accepted, (repeat, i)
    assert valid > 50 and invalid > 50
    print(f"SCM1: actual FAT, two sector faults, invalid files, {valid} valid and {invalid} invalid mutations agree")


def agree(expected, found, **tolerance):
    assert len(expected) == len(found)
    for x, y in zip(expected, found):
        if x is None:
            assert y is None, (expected, found)
        else:
            assert y is not None and math.isclose(x, y, **tolerance), (expected, found)


def math_test():
    rng = random.Random(181)
    formulas = [
        ("sigma(dc1)", "mean(dc1)", "lowest(dc1)", "highest(dc1)"),
        ("delta(dc1)", "ema(dc1,0.125)", "count(dc1>=0)", "choose(valid(dc1),dc1,0)"),
        ("20*log10(vpp2/vpp1)", "abs(-out1)", "sqrt(max(0,rms1*rms1-dc1*dc1))", "min(dc1,dc2)"),
        ("1/(dc1-dc1)", "valid(out1)", "choose(out2,1,-1)", "ema(3,dc2)"),
        ("(dc1 != dc2) + (dc1 == dc2)", "(dc1 < dc2) + (dc1 >= dc2)",
         "(dc1 > dc2) + (dc1 <= dc2)", "sqrt(dc1)"),
        ("1e30 * 10", "log10(-1)", "sqrt(out1)", "1e-25/1e20"),
    ]
    tested = set()
    for group, expr in enumerate(formulas):
        data = mod.compile_module(source(*expr))
        model = mod.Simulation(data)
        device = VirtualModule(data)
        tested.update(op for op, _ in model.module["code"])
        values, avg = [], None
        for i in range(100):
            x = rng.randrange(-5000,5001) / 100
            y = rng.choice([.25, 1, 2, 0, -.01, x])
            f = dict(dc1=x, dc2=y, vpp1=abs(x), vpp2=abs(y), rms1=math.hypot(x, .123))
            if i % 11 == 0:
                f.pop("dc1")
            expected = model.frame(f)
            arm = device.frame(f)
            agree(expected, arm, rel_tol=1e-11, abs_tol=1e-12)
            if group > 1:
                continue
            if "dc1" not in f:
                ref = [None, None, None, None if not group else 0]
            else:
                prev = values[-1] if values else None
                values.append(x)
                avg = x if avg is None else .875*avg + .125*x
                if group == 0:
                    ref = [statistics.pstdev(values), statistics.fmean(values), min(values), max(values)]
                else:
                    ref = [None if prev is None else x-prev, avg, sum(v >= 0 for v in values), x]
            agree(ref, arm, rel_tol=1e-11, abs_tol=1e-12)
    assert tested == set(mod.NAMES), set(mod.NAMES) - tested
    print(f"SCM1: {len(tested)} opcodes, 600 frames, direct population statistics, missing inputs and arithmetic domains")

def acquisition(image, runtime):
    b = SegmentBus(image)
    b.m.mem_write(STATE, runtime)

    def report():
        return mod.decode_report(b.request(0x60, 2, 144))

    # No read side effects, no incorrect control length responses.
    assert report()["updates"] == 0
    for length in (0, 32, 143, 145, 248):
        assert b.request(0x60, 2, length) is None
    for j in range(3):
        flags = [1,0,1,1,0,0]*4
        if j == 2:
            b.w(SYS+0x40, "B", 2)  # probe change
        b.capture(flags, via_gate=True)
        r = report()
        assert r == report() and r["updates"] == (1, 2, 1)[j] and r["epoch"] == (1, 1, 2)[j], r
        assert r["inputs"] == 7 and r["frame"] == (j-1) % (1 << 32)
        v = [out["value"] for out in r["outputs"]]
        expected = 20*math.log10(.793651/.984127)
        agree([.984127, .793651, expected, expected], v, rel_tol=1e-12)
    b.w(SYS+0x3c, "B", 1)
    b.gate("sample_scope")
    stopped = report()
    assert stopped == r | {"stopped": True}
    b.w(SYS+0x3c, "B", 0)
    b.w(TOUCH+23, "B", 1)
    b.gate("sample_scope")
    assert report()["updates"] == r["updates"] and not report()["active"]
    b.w(TOUCH+23, "B", 0)
    assert report() == r and not b.r(STATE + 4, "I")
    b.capture(flags, via_gate=True)

    # End pixels and malformed ranges, alias above Nyquist and disabled channels.
    from plus.lab import p as panel
    hz = b.r(SYS+0x538, "Q")
    b.w(SYS+0x8e8+48, "q", hz//2 + 1)
    for hi, lo, expected in ((502,1,7),(503,1,14),(65535,1,14),(400,0,14),(20,21,14)):
        b.w(SYS+0xb28, "II", hi,lo)
        assert b.call(panel["moduleInputs"]-BASE, VECTOR) == expected
        vector = struct.unpack(f"<{len(mod.INPUTS)}d", b.m.mem_read(VECTOR, 8*len(mod.INPUTS)))
        assert all(math.isnan(x) for x in vector[40:])
        assert not any(math.isfinite(x) for x in vector[6:12])
        assert all(math.isfinite(x) for x in vector[:6]) == bool(expected & 1)
        assert vector[24:31] == (475e6, 1e-8, 952, 12, 24, 24, 12), vector[24:31]
    b.w(SYS+0x3e, "B", 0)
    b.w(SYS+0x102, "B", 0)
    assert b.call(panel["moduleInputs"]-BASE, VECTOR) == 4
    assert all(math.isnan(x) for x in struct.unpack("<24d", b.m.mem_read(VECTOR, 192)))
    # Malformed reports must also be rejected by tools before displaying text.
    pkt = b.request(0x60,2,144)
    for raw in (pkt[:143], b"X"+pkt[1:], pkt[:5]+bytes([8])+pkt[6:], pkt[:24]+b"\n"+pkt[25:],
                pkt[:104]+struct.pack("<d", math.inf)+pkt[112:]):
        check_error(mod.decode_report, raw)
    print("SCM1: actual sample_scope, paired 24-bank input, frame wrap, epoch, STOP, abort, DME1 EP0 and clipping")


def main():
    image = OUT.read_bytes()
    assert sha(image) == PLUS_SHA
    compile_errors()
    t = mount(image)
    runtime = bytes(t.m.mem_read(STATE, 4096))
    mutation_test(t)
    math_test()
    acquisition(image, runtime)


if __name__ == "__main__":
    main()
