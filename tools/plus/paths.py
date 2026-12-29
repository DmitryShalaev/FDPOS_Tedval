"""Repository layout for the Plus build and its ARM tests."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "src/plus"
BUILD = ROOT / "build/plus"
INPUTS = ROOT / "local/plus"
ORIG = INPUTS / "FDPOS_Tedval_v0_2_7.iso"
if not ORIG.is_file():
    # An unmodified local build is also suitable if its hash matches the release.
    math_image = ROOT / "build/math/FDPOS_Tedval_v0.2.7.iso"
    if math_image.is_file():
        ORIG = math_image
DONOR = INPUTS / "R41.iso"
OUT = BUILD / "DPOS350P_Plus_T10.iso"
CANDIDATE = ROOT / "testing/plus-t10" / OUT.name
UI_INDEX = SOURCE / "original-ui.txt"
