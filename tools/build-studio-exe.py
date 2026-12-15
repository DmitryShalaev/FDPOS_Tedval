"""Wrap the offline Studio page in a portable Windows launcher."""

import hashlib
import os
import re
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "desktop"
HTML = ROOT / "build" / "plus" / "DPOS350P_Studio.html"


def compiler(framework):
    # SDK Roslyn supports deterministic binaries. With no SDK, the
    # .NET Framework compiler bundled with Windows can still build Studio.
    dotnet = shutil.which("dotnet")
    if dotnet:
        sdks = subprocess.check_output([dotnet, "--list-sdks"], text=True)
        for line in reversed(sdks.splitlines()):
            match = re.fullmatch(r"(\S+) \[(.+)\]", line)
            if match:
                csc = Path(match[2]) / match[1] / "Roslyn" / "bincore" / "csc.dll"
                if csc.exists():
                    return [dotnet, str(csc), "/noconfig", "/deterministic+"]
    return [str(framework / "csc.exe"), "/noconfig"]


def build(html):
    if os.name != "nt":
        raise SystemExit("Studio EXE requires Windows and .NET Framework 4.x")
    if not html.is_file():
        raise SystemExit(f"Build the offline page first: {html}")
    exe = html.with_suffix(".exe")
    framework = Path(os.environ["WINDIR"]) / "Microsoft.NET" / "Framework" / "v4.0.30319"
    refs = ("mscorlib", "System", "System.Core", "System.Windows.Forms")
    command = compiler(framework) + [
        "/nologo", "/nostdlib+", "/target:winexe", "/platform:anycpu",
        "/codepage:65001", "/optimize+", "/warnaserror+",
        *(f"/reference:{framework / name}.dll" for name in refs),
        f"/win32icon:{SOURCE / 'studio.ico'}", f"/resource:{html.name},{HTML.name}",
        f"/out:{exe.name}", str(SOURCE / "Studio.cs"),
    ]
    subprocess.run(command, cwd=html.parent, check=True)
    binary = exe.read_bytes()
    if html.read_bytes() not in binary:
        raise SystemExit("Embedded page differs from the offline build")
    print(exe, hashlib.sha256(binary).hexdigest())


if __name__ == "__main__":
    build(HTML)
