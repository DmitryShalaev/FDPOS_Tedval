"""Build the experimental DPOS350P Plus T5 candidate from Tedval v0.2.7 and R41."""

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from plus.pack import R41_SHA, SHA, PLUS_SHA, build, sha
from plus.paths import BUILD, CANDIDATE, DONOR, INPUTS, ORIG, OUT, ROOT, SOURCE


def read_input(path, digest):
    if not path.is_file():
        raise SystemExit(f"Missing {path}. See docs/plus-t5.md for required inputs.")
    data = path.read_bytes()
    if sha(data) != digest:
        raise SystemExit(f"Incorrect SHA-256 for {path}. Expected {digest}.")
    return data


def compile_modules():
    gcc = shutil.which("arm-none-eabi-gcc")
    ld = shutil.which("arm-none-eabi-ld")
    if not gcc or not ld:
        raise SystemExit("Add the Arm GNU tools to PATH. See docs/plus-t5.md.")

    def run(*args):
        subprocess.run(args, cwd=BUILD, check=True)

    cpu = ["-mcpu=cortex-a7", "-mfpu=vfpv3-d16", "-mfloat-abi=hard"]
    flags = [
        "-std=c11",
        "-Oz",
        *cpu,
        "-ffreestanding",
        "-fno-math-errno",
        "-fno-unwind-tables",
        "-fno-asynchronous-unwind-tables",
        "-ffp-contract=off",
        "-Wall",
        "-Wextra",
        "-Werror",
    ]
    extra = ["-fno-builtin", "-fno-common"]
    run(gcc, *flags, "-mthumb", "-c", SOURCE / "bode.c", "-o", "bode.o")
    run(gcc, *flags, *extra, "-marm", "-c", SOURCE / "gate.c", "-o", "gate.o")
    run(gcc, *cpu, "-marm", "-c", SOURCE / "hooks.S", "-o", "hooks.o")
    run(gcc, *flags, *extra, "-mthumb", "-c", SOURCE / "panel.c", "-o", "panel.o")
    run(ld, "-T", SOURCE / "slots.ld", "-o", "bode.elf", "bode.o")
    run(ld, "-T", SOURCE / "gate.ld", "-o", "gate.elf", "gate.o", "hooks.o")
    run(ld, "-T", SOURCE / "panel.ld", "-o", "panel.elf", "panel.o")


def run_checks():
    if CANDIDATE.read_bytes() != OUT.read_bytes():
        raise SystemExit(f"Rebuilt ISO differs from {CANDIDATE}")
    print("Candidate matches the rebuilt ISO byte for byte.", flush=True)
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join(
        filter(None, (str(INPUTS / "pylib"), env.get("PYTHONPATH")))
    )
    env["PYTHONIOENCODING"] = "utf-8"
    for name in ("verify", "lowfreq", "pages_test", "plus_test", "screen", "lab"):
        result = subprocess.run(
            [sys.executable, "-B", "-m", "plus." + name],
            cwd=ROOT / "tools",
            env=env,
            stdout=subprocess.PIPE,
            encoding="utf-8",
        )
        (BUILD / (name + "-report.txt")).write_text(result.stdout, encoding="utf-8", newline="\n")
        print(result.stdout.rstrip(), flush=True)
        result.check_returncode()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="Compare the candidate and run ARM tests and previews"
    )
    args = parser.parse_args()
    base = read_input(ORIG, SHA)
    donor = read_input(DONOR, R41_SHA)
    BUILD.mkdir(parents=True, exist_ok=True)
    compile_modules()
    image = build(base, (BUILD / "bode.elf").read_bytes(), verbose=False, donor=donor)
    if sha(image) != PLUS_SHA:
        raise SystemExit(
            f"Unexpected T5 digest {sha(image)}. Check the compiler version in docs/plus-t5.md."
        )
    with tempfile.TemporaryDirectory(dir=BUILD) as tmp:
        staged = Path(tmp) / OUT.name
        staged.write_bytes(image)
        staged.replace(OUT)
    print(f"{OUT}\nSHA-256 {PLUS_SHA}", flush=True)
    if args.check:
        run_checks()


if __name__ == "__main__":
    main()
