"""Verify the shipped launcher resource and cache without starting a browser or touching USB."""

import base64
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "build/plus/DPOS350P_Studio.html"


def offline(html):
    """Independently walk the emitted import map and check every module against the sources."""
    text = html.decode("utf-8")
    uri = "data:text/javascript;charset=utf-8;base64,"
    mapping, = re.findall(r'<script type="importmap">(.*?)</script>', text)
    modules = json.loads(mapping)["imports"]
    entry, = re.findall(r'<script type="module">import "([^"]+)";</script>', text)
    assert entry == "@dpos350p/studio.mjs"
    needed, checked = {entry}, set()
    while needed:
        key = needed.pop()
        assert re.fullmatch(r"@dpos350p/[\w-]+\.mjs", key)
        checked.add(key)
        url = modules[key]
        assert url.startswith(uri)
        source = base64.b64decode(url[len(uri):], validate=True).decode("utf-8")
        children = re.findall(r'\bfrom\s+"(@dpos350p/[\w-]+\.mjs)"', source)
        needed.update(set(children)-checked)
        path = ROOT / "web" / key.partition("/")[2]
        original = path.read_text(encoding="utf-8")
        expected = re.sub(r"""(\bfrom\s*)['"]\./([\w-]+\.mjs)(?:\?v=[\da-f]+)?['"]""",
                          r'\1"@dpos350p/\2"', original)
        assert expected == source, path
    assert checked == modules.keys()
    print("Studio: verified", len(checked), "reachable modules with their original sources")


def launcher(html):
    import msvcrt
    import time

    # Windows PowerShell runs the same .NET Framework as the portable EXE.
    # Load the assembly as data. Never invoke its GUI or browser entry point.
    exe = OUT.with_suffix(".exe")
    binary = exe.read_bytes()
    assert binary.count(html) == 1
    shell = Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"
    code = r"""
    $ErrorActionPreference = 'Stop'
    $assembly = [Reflection.Assembly]::Load([IO.File]::ReadAllBytes($env:STUDIO_EXE))
    $extract = $assembly.GetType("Studio").GetMethod('Extract',[Reflection.BindingFlags]'Static,NonPublic')
    if ($env:STUDIO_TEST_LOCKED) { [Console]::WriteLine("ready") }
    $page = $extract.Invoke($null,@($env:STUDIO_DIR.ToString()))
    if ($page.Scheme -cne "file" -or $page.Fragment -or $page.Query) {throw "Invalid page URL"}
    [Console]::WriteLine($page.AbsoluteUri)
    """
    with tempfile.TemporaryDirectory(dir=ROOT/"build") as directory:
        folder = Path(directory) / "Прибор #1 %20+Ж"
        folder.mkdir()
        legacy = folder / OUT.name
        legacy.write_bytes(b"old-version")
        env = dict(os.environ, STUDIO_EXE=str(exe), STUDIO_DIR=str(folder))
        digest = hashlib.sha256(html).hexdigest()[:20].upper()
        page = folder / digest / OUT.name
        cmd = [shell,"-NoLogo","-NoProfile","-NonInteractive","-Command",code]
        env.pop("STUDIO_TEST_LOCKED", None)

        def parallel():
            jobs = [subprocess.Popen(cmd,env=env,stdout=subprocess.PIPE) for _ in range(4)]
            outputs = [p.communicate(timeout=30)[0].decode("ascii").strip() for p in jobs]
            assert not any(p.returncode for p in jobs) and len(set(outputs)) == 1
            assert "%2520" in outputs[0] and "%23" in outputs[0] and page.is_file(), outputs
            assert page.read_bytes() == html and legacy.read_bytes() == b"old-version"
            assert list(page.parent.iterdir()) == [page]
            return outputs[0]

        url = parallel()
        for damaged in (html[:-1]+bytes([html[-1]^1]), html[:127]):
            page.write_bytes(damaged)
            assert parallel() == url
        # A sharing error may occur in the initial comparison itself.
        # Hold a single byte while the launcher starts to read the page.
        with page.open("r+b") as handle:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            job = subprocess.Popen(cmd,env=dict(env, STUDIO_TEST_LOCKED="1"),stdout=subprocess.PIPE)
            assert job.stdout.readline().strip() == b"ready"
            time.sleep(.15)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        assert job.communicate(timeout=30)[0].decode("ascii").strip() == url and not job.returncode
        assert page.read_bytes() == html and list(page.parent.iterdir()) == [page]
        assert legacy.read_bytes() == b"old-version"
    print("Studio: embedded HTML, parallel launches and repairs, transient lock and path escaping OK")


if __name__ == "__main__":
    page = OUT.read_bytes()
    assert runpy.run_path(str(ROOT/"tools/build-studio.py"))["build"]() == page
    offline(page)
    if os.name == "nt":
        launcher(page)
