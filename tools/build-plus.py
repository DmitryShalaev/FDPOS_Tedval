"""Build the DPOS350P Plus T10 candidate from Tedval v0.2.7 and R41."""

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
        raise SystemExit(f"Missing {path}. See docs/plus-t10-ru.md for required inputs.")
    data = path.read_bytes()
    if sha(data) != digest:
        raise SystemExit(f"Incorrect SHA-256 for {path}. Expected {digest}.")
    return data


def compile_modules(*, build_dir=BUILD, t10e=False):
    gcc = shutil.which("arm-none-eabi-gcc")
    ld = shutil.which("arm-none-eabi-ld")
    if not gcc or not ld:
        raise SystemExit("Add the Arm GNU tools to PATH. See docs/plus-t10-ru.md.")

    def run(*args):
        if t10e and "-c" in args:
            args = (args[0], "-DPLUS_ACTIVE_ROWS=1", "-DPLUS_FAST_PAIR=1", *args[1:])
        subprocess.run(args, cwd=build_dir, check=True)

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
    run(gcc, *flags, "-mthumb", "-c", SOURCE / "math_zoom.c", "-o", "math_zoom.o")
    run(gcc, *cpu, "-marm", "-c", SOURCE / "hooks.S", "-o", "hooks.o")
    run(gcc, *cpu, "-marm", "-c", SOURCE / "fast.S", "-o", "fast.o")
    run(gcc, *cpu, "-marm", "-c", SOURCE / "measure.S", "-o", "measure.o")
    run(gcc, *cpu, "-marm", "-c", SOURCE / "energy.S", "-o", "energy.o")
    run(gcc, *flags, *extra, "-marm", "-c", SOURCE / "factory.c", "-o", "factory.o")
    run(gcc, *flags, *extra, "-mthumb", "-c", SOURCE / "card.c", "-o", "card.o")
    run(gcc, *flags, *extra, "-mthumb", "-c", SOURCE / "touch.c", "-o", "touch.o")
    run(gcc, *flags, *extra, "-mthumb", "-c", SOURCE / "clock.c", "-o", "clock.o")
    run(gcc, *flags, *extra, "-mthumb", "-c", SOURCE / "jobs.c", "-o", "jobs.o")
    run(gcc, *flags, *extra, "-mthumb", "-c", SOURCE / "settings.c", "-o", "settings.o")
    run(gcc, *flags, *extra, "-mthumb", "-c", SOURCE / "nor.c", "-o", "nor.o")
    run(gcc, *flags, *extra, "-mthumb", "-c", SOURCE / "numeric.c", "-o", "numeric.o")
    run(gcc, *flags, *extra, "-mthumb", "-c", SOURCE / "mass.c", "-o", "mass.o")
    run(gcc, *flags, *extra, "-mthumb", "-mno-unaligned-access", "-c", SOURCE / "gallery.c", "-o", "gallery.o")
    run(gcc, *cpu, "-marm", "-c", SOURCE / "card_io.S", "-o", "card_io.o")
    run(gcc, *cpu, "-marm", "-c", SOURCE / "acquisition.S", "-o", "acquisition.o")
    run(gcc, *cpu, "-marm", "-c", SOURCE / "fft.S", "-o", "fft.o")
    run(gcc, *flags, *extra, "-mthumb", "-c", SOURCE / "fft_levels.c", "-o", "fft_levels.o")
    run(gcc, *flags, *extra, "-mthumb", "-c", SOURCE / "wavetable.c", "-o", "wavetable.o")
    run(gcc, *cpu, "-marm", "-c", SOURCE / "resample.S", "-o", "resample.o")
    run(gcc, *flags, *extra, "-mthumb", "-c", SOURCE / "interpolation.c", "-o", "interpolation.o")
    run(gcc, *cpu, "-marm", "-c", SOURCE / "plot.S", "-o", "plot.o")
    run(gcc, *flags, *extra, "-mthumb", "-c", SOURCE / "raster.c", "-o", "raster.o")
    run(gcc, *flags, *extra, "-mthumb", "-c", SOURCE / "gestures.c", "-o", "gestures.o")
    run(gcc, *flags, *extra, "-mthumb", "-c", SOURCE / "trigger_mid.c", "-o", "trigger_mid.o")
    run(gcc, *flags, *extra, "-mthumb", "-c", SOURCE / "cursor.c", "-o", "cursor.o")
    run(gcc, *cpu, "-marm", "-c", SOURCE / "labels.S", "-o", "labels.o")
    run(gcc, *cpu, "-marm", "-c", SOURCE / "spectrum.S", "-o", "spectrum.o")
    run(gcc, *cpu, "-marm", "-c", SOURCE.parent / "base_fixes.S", "-o", "base_fixes.o")
    run(gcc, *flags, *extra, "-mthumb", "-c", SOURCE / "panel.c", "-o", "panel.o")
    for part in ("pc_usb", "pc_capture", "gen_capture"):
        run(gcc, *flags, *extra, "-mthumb", "-c", SOURCE / (part + ".c"), "-o", part + ".o")
    run(ld, "-T", SOURCE / "gate.ld", "-o", "gate.elf", "gate.o", "hooks.o")
    run(ld, "--just-symbols=gate.elf", "-T", SOURCE / "pc.ld", "-o", "pc.elf",
        "pc_usb.o", "pc_capture.o")
    run(ld, "-T", SOURCE / "slots.ld", "-o", "bode.elf", "bode.o")
    # Resolve shared ARM helpers without copying their code into the Thumb panel.
    run(ld, "--just-symbols=gate.elf", "-T", SOURCE / "panel.ld", "-o", "panel.elf", "panel.o")
    run(ld, "--just-symbols=gate.elf", "-T", SOURCE.parent / "base_fixes.ld", "-o", "base_fixes.elf",
        "resample.o", "interpolation.o",
        "base_fixes.o", "fast.o", "measure.o", "energy.o", "labels.o", "spectrum.o", "acquisition.o", "factory.o",
        "card.o", "touch.o", "clock.o", "jobs.o", "settings.o", "nor.o", "numeric.o", "mass.o", "gallery.o", "card_io.o", "fft.o", "fft_levels.o", "math_zoom.o", "wavetable.o", "gen_capture.o", "plot.o", "raster.o", "gestures.o", "trigger_mid.o", "cursor.o")


def run_checks():
    if CANDIDATE.read_bytes() != OUT.read_bytes():
        raise SystemExit(f"Rebuilt ISO differs from {CANDIDATE}")
    print("Candidate matches the rebuilt ISO byte for byte.", flush=True)
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join(
        filter(None, (str(INPUTS / "pylib"), env.get("PYTHONPATH")))
    )
    env["PYTHONIOENCODING"] = "utf-8"
    for name in ("verify", "link_test", "lowfreq", "pages_test", "bode_state_test", "bode_format_test", "bode_precision_test", "bode_reference_test", "plus_test", "ui_test",
                 "transitions_test", "spectrum_test", "fft_numeric_test", "independent_fft", "channels_test",
                 "math_test", "math_numeric_test", "independent_math", "generator_test", "gen_signal_test", "gen_wave_test", "auto_footer_test", "autoset_test", "autoset_source_test",
                 "autoset_priority_test", "upstream_test", "settings_test", "nor_test", "numeric_test", "sd_test", "gallery_test", "card_driver_test", "mass_test", "update_card_test", "rate_test",
                 "performance_test", "measure_test", "periodicity_test", "energy_test", "timing_test", "timing_ui_test", "rise_time_test", "compare_test",
                 "dpo_test", "dpo_window_test", "dpo_matrix_test", "normal_history_test", "acq_filter_test", "acq_bank_test",
                 "adc_test", "csi_test", "irq_test", "touch_driver_test", "gesture_test", "tag_pair_test", "center_test", "cursor_cards_test", "cursor_touch_test", "dock_xy_test", "measure_cards_test", "intensity_test", "clock_test", "job_test", "power_test", "wait_fault_test", "trigger_search_test", "factory_test", "trim_test",
                 "monitor_test", "pwm_test", "measurement_menu_test", "module_test", "module_files_test", "raw_module_test", "module_replay_test", "mod_hold_test", "events_test", "event_browser_test", "event_stop_test", "deep_test",
                 "wait_test", "meter_touch_test", "meter_trigger_test", "meter_precision_test", "meter_numeric_test", "meter_sampling_test", "fdss_grid_test", "pc_capture_test", "pc_usb_test", "screen", "lab"):
        args = [sys.executable, "-B", "-m", "plus." + name]
        if name == "module_replay_test":
            args.append("--arm")
        result = subprocess.run(
            args,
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
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--check", action="store_true", help="Compare the candidate and run ARM tests and previews"
    )
    mode.add_argument("--t10e", action="store_true", help="Build and validate the separate T10e bench image")
    parser.add_argument("--inputs", type=Path, help="Local directory with both original, hash-checked inputs")
    args = parser.parse_args()
    base = read_input(args.inputs / "FDPOS_Tedval_v0_2_7.iso" if args.inputs else ORIG, SHA)
    donor = read_input(args.inputs / "R41.iso" if args.inputs else DONOR, R41_SHA)
    folder, output, digest = BUILD, OUT, PLUS_SHA
    if args.t10e:
        from plus.extend import image_symbols
        from plus.update import RELEASES, validate_image
        release = RELEASES["t10e"]
        folder, output, digest = release.folder, release.folder / release.filename, release.digest
    folder.mkdir(parents=True, exist_ok=True)
    compile_modules(build_dir=folder, t10e=args.t10e)
    image = build(base, (folder / "bode.elf").read_bytes(), verbose=False, donor=donor,
                  build_dir=folder, t10e=args.t10e)
    if sha(image) != digest:
        raise SystemExit(
            f"Unexpected T10 digest {sha(image)}. Check the compiler version in docs/plus-t10-ru.md."
        )
    if args.t10e:
        image_symbols(image, build_dir=folder)
        validate_image(image, output, release)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        staged = Path(tmp) / output.name
        staged.write_bytes(image)
        if staged.read_bytes() != image:
            raise SystemExit("Failed to verify temporary ISO")
        staged.replace(output)
    print(f"{output}\nSHA-256 {digest}", flush=True)
    if args.check:
        run_checks()


if __name__ == "__main__":
    main()
