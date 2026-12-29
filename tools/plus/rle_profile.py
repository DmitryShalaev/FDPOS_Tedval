"""Profile the actual A32 FDSS encoder using archived DPOS350P screen data.

Run python -B -m plus.rle_profile [--all] from tools. Reading PNGs uses
Pillow. The independent small input test in performance_test needs neither
Pillow nor hardware. All frame transfers take place in the ARM emulator.
"""
import argparse
import csv
import random
import statistics
import sys
from pathlib import Path

from plus.paths import ORIG, OUT, ROOT
from plus.performance_test import Bench, FRAME, RLE, count, decode, reference_rle

ARCHIVE = ROOT / "docs/evidence/plus-t9"
SAMPLE = ("t9d-installed-grid.png", "t9d-system.png", "t9a-meter-trend.png",
          "ghost5auto-worst.png", "t9c-stm-stop.png")


def pixels(path):
    from PIL import Image
    with Image.open(path) as image:
        assert image.size == (1022,600) and image.mode in ("RGB","RGBA")
        packed = bytearray(2*FRAME)
        src = image.tobytes()
        stride = len(image.getbands())
        for i,j in enumerate(range(0,len(src),stride)):
            r,g,b = src[j:j+3]
            packed[i*2] = ((g&28)<<3) | (b>>3)
            packed[i*2+1] = (r&248) | (g>>5)
        return bytes(packed)


def frames(all_files):
    yield "solid",b"\x11\x52"*FRAME
    yield "alternating",b"\x00\x00\x01\xff"*(FRAME//2)
    yield "noise",random.Random(328).randbytes(2*FRAME)
    yield "runs of two",b"\x00\x00\x00\x00\x11\x22\x11\x22"*(FRAME//4)
    for path in (sorted(ARCHIVE.glob("*.png")) if all_files else (ARCHIVE/name for name in SAMPLE)):
        yield path.name,pixels(path)


def measure(bench, source, expected):
    src,dst = 0x41fb8fe8,0x43800000
    bench.m.mem_write(src,source)
    instructions,size = count(bench,RLE,dst,src,FRAME)
    assert size==len(expected)
    if size:
        encoded = bytes(bench.m.mem_read(dst,size))
        assert encoded==expected and decode(encoded)==source
    return instructions


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--all",action="store_true",help="every T9 PNG in docs/evidence/plus-t9")
    parser.add_argument("--before",type=Path,default=ORIG,help="comparison ISO, defaults to v0.2.7")
    args = parser.parse_args()
    pair = Bench(args.before.read_bytes()),Bench(OUT.read_bytes())
    rows = csv.writer(sys.stdout,lineterminator="\n")
    rows.writerow(("source","wire_bytes","rle","before_instructions","after_instructions","reduction_pct"))
    reduction = []
    for name,data in frames(args.all):
        expected = reference_rle(data)
        before,after = (measure(b,data,expected) for b in pair)
        pct = 100*(before-after)/before
        rows.writerow((name,len(expected) or len(data),int(bool(expected)),before,after,round(pct,3)))
        sys.stdout.flush()
        if name.endswith(".png"):
            reduction.append(pct)
    print(f"{len(reduction)} LCD frames, reduction in ARM instructions per frame: "
          f"{min(reduction):.2f}% ... {max(reduction):.2f}%, median {statistics.median(reduction):.2f}%",
          file=sys.stderr)


if __name__=="__main__":
    main()
