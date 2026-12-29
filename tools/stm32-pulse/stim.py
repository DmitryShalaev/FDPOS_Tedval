"""Build, load or operate the RAM-only F103C8 two-channel test source."""
import argparse
import hashlib
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
BUILD = HERE.parents[1] / "build/stm32-pulse"
BIN = BUILD / "pulse.bin"
BASE = 0x20000000
BOX = 0x20004800
TAG = 0x51000000
MAGIC = 0x35534C50
PLS4 = 0x34534C50
LEGACY_PROFILES = {0x31534C50: 18, 0x32534C50: 28, 0x33534C50: 29, PLS4: 33}
PROFILES = (
    "idle", "50", "100-asym", "1k", "1k-asym", "10k-narrow",
    "100k-asym", "1m-asym", "1k-lag", "10k-lag", "100k-lead",
    "single", "dc1", "dc2", "953", "10k", "100k", "1m",
    "1k-low", "low-1k", "1k-high", "high-1k", "1m-low", "low-1m",
    "1m-50", "50-1m", "1k-50", "50-1k",
    "1k-sweep", "uart", "spi", "i2c-pattern", "marker",
    "1m-toggle", "1m-inv1", "1m-inv2", "10-1m", "1m-10", "10", "500k",
    "1m-3-5", "1m-5-3",
)


def build():
    BUILD.mkdir(parents=True, exist_ok=True)
    subprocess.run(["arm-none-eabi-gcc", "-mcpu=cortex-m3", "-mthumb", "-Os",
                    "-ffreestanding", "-fno-builtin", "-nostdlib", "-Wall", "-Wextra",
                    "-Werror", "-T", HERE / "ram.ld", "-o", "pulse.elf", HERE / "pulse.c"],
                   cwd=BUILD, check=True)
    subprocess.run(["arm-none-eabi-objcopy", "-O", "binary", "pulse.elf", BIN],
                   cwd=BUILD, check=True)
    image = BIN.read_bytes()
    check_vectors(image)
    print(f"RAM image {len(image)} bytes, SHA-256 {hashlib.sha256(image).hexdigest()}")
    return image


def check_vectors(image):
    if not 64 < len(image) <= 0x4000:
        raise ValueError("invalid SRAM image size")
    sp, *entries = struct.unpack_from("<16I", image)
    if sp != 0x20005000 or any((a & 1) == 0 or not BASE+64 <= (a & ~1) < BASE+len(image)
                              for a in entries):
        raise ValueError("invalid RAM-only vectors")


def cli(*args):
    out = subprocess.run(["STM32_Programmer_CLI", *args], stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, timeout=30)
    text = out.stdout.decode("utf8", "replace")
    text = re.sub(r"\x1b\[[\d;]*m", "", text)
    if out.returncode or re.search(r"(?im)^\s*Error\s*:", text):
        raise RuntimeError(re.sub(r"(?im)(ST-LINK SN\s*:\s*).*", r"\1***", text).strip())
    return text


def probe_id(text):
    serials = re.findall(r"(?im)^\s*ST-LINK SN\s*:\s*([0-9a-f]{12,32})\s*$", text)
    if len(serials) != 1 or len(re.findall(r"(?im)^\s*ST-LINK SN\s*:", text)) != 1:
        raise ValueError("connect exactly one ST-Link")
    return serials[0]


def rows(text, bits=32):
    data = {}
    for line in text.splitlines():
        m = re.match(r"(?i)^\s*(?:0x)?([0-9a-f]{8})\s*:\s*(.*)", line)
        if not m:
            continue
        a = int(m[1], 16)
        for word in m[2].split():
            if not re.fullmatch(rf"(?i)(?:0x)?[0-9a-f]{{{bits//4}}}", word):
                break
            if a in data:
                raise ValueError(f"duplicate data for {a:#x}")
            data[a] = int(word, 16)
            a += bits // 8
    return data


def validate_device(text):
    values = rows(text)
    ident = values.get(0xE0042000, 0)
    cpuid = values.get(0xE000ED00, 0)
    flash = rows(text, 16).get(0x1FFFF7E0, 0)
    if (ident & 0xFFF) != 0x410 or (cpuid & 0xFF0FFFF0) != 0x410FC230 or flash != 64:
        raise ValueError(f"expected STM32F103C8, got ID {ident:#x} CPUID {cpuid:#x} size {flash}")
    return ident, cpuid, flash


class Source:
    def __init__(self):
        self.sn = probe_id(cli("-l", "st-link-only"))
        text = self.link("-r32", "0xE0042000", "4", "-r16", "0x1FFFF7E0", "2",
                         "-r32", "0xE000ED00", "4")
        self.device = validate_device(text)
        print("F103 ID %#x, CPUID %#x, %d KiB" % self.device)

    def link(self, *args, mode="HOTPLUG"):
        text = cli("-c", "port=SWD", "sn=" + self.sn, "mode=" + mode, "freq=1000", *args)
        if probe_id(text).lower() != self.sn.lower():
            raise RuntimeError("different probe")
        return text

    def load(self, image):
        check_vectors(image)
        if BIN.read_bytes() != image:
            raise RuntimeError("RAM image changed")
        # No user-selectable path, address, device override or flash operation.
        # Do not disconnect between download and GO. Some ST-Link versions
        # resume the old application on disconnect, overwriting SRAM.
        self.link("-halt", "-d", BIN, hex(BASE), "-v", "-g", hex(BASE), mode="NORMAL")
        with tempfile.TemporaryDirectory(dir=BUILD) as folder:
            check = Path(folder) / "readback.bin"
            self.link("-u", hex(BASE), str(len(image)), check)
            if check.read_bytes() != image:
                raise RuntimeError("RAM readback failed")
        time.sleep(0.1)
        self.status(0)

    def read(self, allow_idle=False):
        text = self.link("-r32", hex(BOX), "32", "-r32", "0xE000ED08", "4")
        words = rows(text)
        v = tuple(words.get(BOX + i * 4) for i in range(8))
        if (v[0] != MAGIC and v[0] not in LEGACY_PROFILES) or None in v or words.get(0xE000ED08) != BASE:
            raise RuntimeError("pulse source is not active in SRAM")
        recovering = allow_idle and v[0] in (PLS4, MAGIC) and v[4] in (7, 8)
        if (v[4] and not recovering) or v[3] != 8000000:
            raise RuntimeError(f"clock or profile error {v[4]}, clock {v[3]}")
        count = LEGACY_PROFILES.get(v[0], len(PROFILES))
        # A rejected command (error 7) can itself contain a bad tag or ID.
        # Only allow the host to leave that state by requesting idle.
        invalid = (v[1] & 255) >= count or (v[1] and v[1] >> 24 != TAG >> 24)
        if v[1] != v[2] or (invalid and not (recovering and v[4] == 7)):
            raise RuntimeError("profile not acknowledged")
        return v

    def status(self, expected=None):
        magic, cmd, _, clk, _, div, ticks, cc = self.read()
        if expected is not None and cmd != expected:
            raise RuntimeError("missing acknowledgement")
        if expected == 0 and magic != MAGIC:
            raise RuntimeError("different SRAM version after load")
        profile = PROFILES[cmd & 255]
        version = magic.to_bytes(4, "little").decode("ascii")
        if 29 <= (cmd & 255) <= 32:
            print(f"{profile}  HSE {clk} Hz  TIM2 {ticks} clocks/step  {cc} steps  "
                  f"repeat {cc*ticks/8:g} us  PA0/PA1 probes only  {version}")
            return profile
        print(f"{profile}  HSE {clk} Hz  divider {div}  ticks {ticks}  "
              f"CCR1 {cc & 65535}  CCR2 {cc >> 16}  {version}")
        if profile == "1k-sweep":
            print(f"PWM 1 kHz  CH1 {(cc & 65535) / 80:.3f}%  CH2 {(cc >> 16) / 80:.3f}%")
        if profile in ("10-1m", "1m-10"):
            print(f"TIM3 10 Hz on {'PA0' if profile == '10-1m' else 'PA1'} (polled GPIO)")
        return profile

    def select(self, name):
        magic, old, *_ = self.read(allow_idle=name == "idle")
        index = PROFILES.index(name)
        if index >= LEGACY_PROFILES.get(magic, len(PROFILES)):
            raise RuntimeError("load the updated SRAM source for this profile")
        request = TAG | ((old + 256) & 0xffff00) | index
        self.link("-w32", hex(BOX + 4), hex(request))
        return self.status(request)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["build", "probe", "load", "status", *PROFILES])
    action = parser.parse_args().action
    if action == "build":
        build()
        return
    if action == "load":
        image = build()
        Source().load(image)
        return
    board = Source()
    if action == "status":
        board.status()
    elif action != "probe":
        board.select(action)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as e:
        sys.exit(str(e))
