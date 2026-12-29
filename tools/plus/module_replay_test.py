"""Offline SCOPE.MOD replay, no hardware or network.

python -B tools/plus/module_replay_test.py [--arm] [--captures build/device/bench-t10a-20261228]
"""
import argparse
import base64
import json
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import zlib

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from plus import module_replay as replay, scope_module as mod
from plus.paths import ROOT


def program(*expr, watch="ch1", threshold=20000):
    return mod.compile_module(dict(name="Replay", watch=watch, threshold_ns=threshold,
        outputs=[dict(label=f"r{i}", expr=s) for i, s in enumerate(expr, 1)]))


def archive(buf, result, *, clipped=False, previous=False):
    """Manually timed 1 MS/s rectangular pulses, symmetric levels in S1.
    S1 is forced, S2 kept. The optional saved minimum belongs to frame 40.
    """
    header = bytearray(1056)
    struct.pack_into("<4sI", header, 0, b"FSE2", 0)
    struct.pack_into("<I", header, 12, 1)
    n = len(result)
    struct.pack_into("<4s4B4I", header, 16, b"DME1", 1, n, 3, (1 << n)-1,
                     struct.unpack_from("<I", buf, 608)[0], 5, 42, 1104)
    header[40:120] = buf[16:96]
    struct.pack_into(f"<{n}d", header, 120, *result)
    struct.pack_into("<II", header, 152, 1, 39)
    saved = (9, 40, 8 << 16, 1, 67) if previous else (11, 42, 16 << 16, 1, 67)
    struct.pack_into("<4s5IQQIIIiiHH8B13IBBH", header, 160, b"DSE1", 11, 42, 1100, 1, 20000,
                     10**9, 100000000, 256, 1000000, 1000000, 250, 250, 63, 64, 1, 0, 3, 5,
                     2, 2, 1, 1, 2, 2, 2-int(clipped), 1, 16 << 16, 0, int(clipped), 0,
                     5, 2, *saved, 6140)
    traces, depth = [], []
    for i, width in enumerate((128, 16, 8 if previous else 16)):
        lo, hi = (0, 32192) if not i and clipped else (187*64, 313*64)
        start = 128 - width//2
        a = [hi if start <= x < start+width else lo for x in range(256)]
        b = [124*64 if start <= x < start+width else 376*64 for x in range(256)]
        words = struct.pack("<512H", *a, *b)
        details = (4, 0, 0, 0, 0, 0) if not i and clipped else (
            (67 if i else 64), 1, int(width < 20), width << 16, (2*start-1) << 15, 16000)
        flags, pulses, hits, high, crossing, mid = details
        info = struct.pack("<8HIIIHH", 12, flags, lo, min(b), hi, max(b), pulses, hits, high, 0,
                           crossing, 0, mid)
        if i < 2:
            header[288+32*i:320+32*i] = info
        if i < 2 or previous:
            depth.append(words)
        seq, frame = saved[:2] if i == 2 else (11, 42)
        traces.append(struct.pack("<4sIIHH", b"DTR1", seq, frame, min(i, 1), 256) + info + words)
    return fixed(header + b"".join(traces + depth))


def fixed(data):
    data = bytearray(data)
    struct.pack_into("<II", data, 4, len(data), zlib.crc32(data[12:]))
    return bytes(data)


def changed(data, offset, fmt, value):
    data = bytearray(data)
    struct.pack_into("<"+fmt, data, offset, value)
    return fixed(data)


def reject(call, match=""):
    try:
        call()
    except ValueError as exc:
        assert match in str(exc), exc
        return
    raise AssertionError("Invalid input accepted")


def command(buf, path, arm, good=True):
    module = path.with_suffix(".MOD")
    module.write_bytes(buf)
    args = [sys.executable, "-X", "utf8", "-B", str(ROOT / "tools/scope-module.py"),
            "replay", str(module), str(path)]
    result = subprocess.run(args + (["--arm"] if arm else []),
                            capture_output=True, encoding="utf-8")
    if good:
        assert not result.returncode, result.stderr
        return json.loads(result.stdout)
    assert result.returncode == 2 and "Расхождение DME1" in result.stderr and "Traceback" not in result.stderr


def synthetic(path, arm):
    raw = program("raw_product", "raw_cov", "raw_corr", "raw_latched")
    data = archive(raw, [-2, -2, -1, 0], previous=True)
    path.write_bytes(data)
    report = replay.replay(raw, path, arm)
    assert command(raw, path, arm) == report
    source = report["source"]
    assert (source["frame"], source["segment"], source["best_segment"],
            source["saved_frame"], source["saved_segment"]) == (42, 1, 2, 40, 2)
    assert report["dme1"]["checked_rows"] == [1, 2, 3, 4]
    inputs = report["inputs"]
    for k, v in zip(replay.RAW, (0, 1, 1, -1, 1, 0, 2, 2, -2, 2, -2, -2, -1, 256, 0)):
        replay.agree(k, v, inputs[k])
    assert [inputs[k] for k in replay.EVENTS] == [1, 1, 0, 2, 16000, None, 1, 0]
    for k, v in zip(mod.INPUTS[24:32], (10**6, .0001, None, 1, 2, 2, 1, None)):
        replay.agree(k, v, inputs[k])
    for watch, threshold in (("ch1", 1), ("ch2", 20000), ("trigger", 20000), ("off", 0)):
        other = program("valid(pulses)", "out1+1", "valid(samples)", "mean(out2)",
                        watch=watch, threshold=threshold)
        r = replay.replay(other, path, arm)
        assert r["event_skip_reason"] and all(v["value"] is None for v in r["outputs"])
        assert r["dme1"]["status"] == "skipped"
    historical = changed(data, 227, "B", 6)
    path.write_bytes(historical)
    r = replay.replay(program("valid(pulses)", "out1+1", "raw_dc1"), path, arm)
    assert [v["value"] for v in r["outputs"]] == [None, None, 0] and not r["source"]["active"]

    memory = program("mean(raw_dc1)", "out1+1", "raw_corr", "valid(hz1)")
    path.write_bytes(archive(memory, [3, 4, -1, 1]))
    report = replay.replay(memory, path, arm)
    assert report["dme1"]["checked_rows"] == [3] and report["dme1"]["status"] == "partial"
    assert [r["stateful"] for r in report["outputs"]] == [True, True, False, False]
    assert [r["value"] for r in report["outputs"]] == [0, 1, -1, None]

    clip = program("valid(raw_dc1)", "raw_rms2", "valid(raw_corr)", "clipped")
    path.write_bytes(archive(clip, [0, 2, 0, 1], clipped=True))
    report = replay.replay(clip, path, arm)
    assert report["dme1"]["status"] == "matched" and report["inputs"]["raw_dc1"] is None
    h = replay.decode_capture(data).h._replace(samples=51000, zero1=-32768, zero2=32767)
    a = [32190]*50999 + [32191]
    inputs = replay.raw_inputs(h, [a, list(reversed(a))])
    replay.agree("near DC", math.sqrt(50999)/(51000*4032), inputs["raw_ac1"])
    replay.agree("near DC", -1/50999, inputs["raw_corr"])
    constant = replay.raw_inputs(h, [[32190]*51000, a])
    assert constant["raw_corr"] is None and not constant["raw_cov"]
    assert replay.raw_inputs(h, [None, a])["raw_samples"] == h.samples

    wrong = changed(data, 120, "d", 3)
    path.write_bytes(wrong)
    reject(lambda: replay.replay(raw, path, arm), "Расхождение DME1")
    command(raw, path, arm, False)
    for offset, fmt, value in ((32, "I", 43), (22, "B", 1), (24, "I", 0), (28, "I", 0), (227, "B", 6)):
        path.write_bytes(changed(wrong, offset, fmt, value))
        assert replay.replay(raw, path, arm)["dme1"]["status"] == "skipped"
    path.write_bytes(changed(data, 23, "B", 14))
    reject(lambda: replay.replay(raw, path, arm), "Расхождение DME1")
    for offset, value in ((40, 88), (56, 88), (66, 87), (71, 4)):
        path.write_bytes(changed(data, offset, "B", value))
        reject(lambda: replay.replay(raw, path), "Расхождение DME1")
    missing = program("raw_corr", "raw_rms2")
    bad = archive(missing, [0, 2], clipped=True)
    path.write_bytes(bad)
    reject(lambda: replay.replay(missing, path, arm), "Расхождение DME1")
    path.write_bytes(changed(bad, 23, "B", 2))
    assert replay.replay(missing, path, arm)["dme1"]["checked_rows"] == [2]
    print("S1 forced, S2 accepted, older minimum, clipping, zero variance, stale inputs, CLI and DME1 OK")


def malformed(path):
    raw = program("raw_ac1")
    data = archive(raw, [1])
    path.write_bytes(data)
    reject(lambda: replay.replay(raw[:-1]+bytes([raw[-1] ^ 1]), path), "CRC32")
    for block in (data[:101], b"FSE1"+data[4:], data+b"x", fixed(data[:-1]), fixed(data+b"xx"),
                  data[:-1] + bytes([data[-1] ^ 1])):
        reject(lambda: replay.decode_capture(block))
    edits = [(12, "I", 2), (16, "I", 0), (160, "I", 0), (164, "I", 0), (184, "Q", 0),
             (192, "Q", 10**9+1), (200, "I", 255), (200, "I", 51001), (204, "I", 0),
             (220, "H", 62), (222, "H", 32), (224, "B", 0), (225, "B", 1), (226, "B", 0),
             (227, "B", 0), (228, "B", 25), (229, "B", 3), (230, "B", 2), (231, "B", 0),
             (232, "I", 0), (236, "I", 1), (240, "I", 0), (256, "I", 1), (260, "I", 1),
             (272, "I", 12), (276, "I", 88), (280, "I", 0), (284, "B", 2), (286, "H", 0),
             (288, "H", 6141), (1056, "I", 0), (1060, "I", 0), (1064, "I", 39), (1068, "H", 1),
             (1070, "H", 1), (1072, "H", 3), (1104, "H", 0), (1056+2*1072+48, "H", 2),
             (1056+3*1072, "H", 0)]
    for offset, fmt, value in edits:
        reject(lambda: replay.decode_capture(changed(data, offset, fmt, value)))
    print(f"SCM1 CRC and {len(edits)+6} damaged FSE2 archives rejected")


def recorded(path, arm):
    ripple = mod.compile_module(mod.read_source(ROOT / "modules/ripple.json"))
    paths = sorted(path.glob("*/capture.fse"))
    assert paths, path
    compared = skipped = earlier = not_first = checked = 0
    worst = [0.0]*4
    for name in paths:
        capture = replay.decode_capture(name.read_bytes())
        h = capture.h
        host = replay.replay(ripple, name)
        if arm:
            assert (host | dict(arm=True)) == replay.replay(ripple, name, True)
        earlier += bool(h.saved_seq and (h.saved_seq, h.saved_frame) != (h.sequence, h.frame))
        not_first += h.best not in (0, 255)
        compared += len(host["dme1"]["checked_rows"])
        skipped += host["dme1"]["status"] == "skipped"
        for k in host["dme1"]["checked_rows"]:
            i = k - 1
            worst[i] = max(worst[i], abs(host["outputs"][i]["value"] - capture.module["outputs"][i]["value"]))
        event = program("latched+forced-rejected", "min_high_ns", "min_low_ns",
                        "pulses+valid(violations)+clipped", watch=mod.WATCH[h.mode], threshold=h.limit)
        status = replay.replay(event, name, arm)["event_skip_reason"]
        assert bool(status) == (not h.state & 1)
        checked += status is None
    print(f"{len(paths)} recorded FSE2, {compared} matching rows, {skipped} skipped reports, "
          f"{checked} event vectors, {earlier} separate minima, {not_first} best outside S1, max errors {worst}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arm", action="store_true")
    parser.add_argument("--captures", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "capture.fse"
        synthetic(path, args.arm)
        malformed(path)
        fixture = (ROOT / "web/fpga-deep-demo.mjs").read_text(encoding="utf-8")
        path.write_bytes(zlib.decompress(base64.b64decode(fixture.split('"')[1], validate=True)))
        glitch = mod.compile_module(mod.read_source(ROOT / "modules/glitch.json"))
        demo = replay.replay(glitch, path, args.arm)
        assert demo["dme1"]["checked_rows"] == [1, 2, 3, 4]
        assert demo["source"]["best_segment"] == 4 and demo["inputs"]["rejected"] == 1
        print("Studio demo with real ARM DME1, DSE1, 24 banks and trigger rejection OK")
    if args.captures:
        recorded(args.captures, args.arm)


if __name__ == "__main__":
    main()
