"""Verify the offline T10 bundle. Use --write to stage freshly built files."""
import argparse
import runpy
import tempfile
import zipfile
from pathlib import Path

from plus.pack import sha
from plus.paths import BUILD, CANDIDATE, OUT, ROOT
from plus.scope_module import compile_module, decode, read_source
from plus.update import EXAMPLES, MODULE_FILES, RELEASES, validate_image

DEST = CANDIDATE.parent
SOURCES = EXAMPLES
HTML = "DPOS350P_Studio.html"
EXE = "DPOS350P_Studio.exe"
MANIFEST = "SHA256SUMS.txt"
KIT = DEST.parent / "DPOS350P_Plus_T10d.zip"


def bundle(write):
    # The ISO and HTML are reproducible. Roslyn and the .NET Framework
    # fallback compiler can emit different valid launchers for one page.
    image = (OUT if write else CANDIDATE).read_bytes()
    validate_image(image, OUT if write else CANDIDATE, RELEASES["t10"])
    html = runpy.run_path(str(ROOT / "tools/build-studio.py"))["build"]()
    folder = BUILD if write else DEST
    exe = (folder / EXE).read_bytes()
    if (folder / HTML).read_bytes() != html or exe.count(html) != 1:
        raise SystemExit("Studio sources, HTML and embedded EXE page differ")
    files = {OUT.name: image, HTML: html, EXE: exe}
    for name in SOURCES:
        data = compile_module(read_source(ROOT / "modules" / (name + ".json")))
        decode(data)
        if data in image:
            raise SystemExit("Unexpected measurement module embedded in the firmware: " + name)
        files["modules/" + MODULE_FILES[name]] = data
    lines = [f"{sha(files[name])}  {name}\n" for name in sorted(files)]
    files[MANIFEST] = "".join(lines).encode("ascii")
    return files


def publish(files):
    # Publish only known outputs, manifest last. Never erase local extras.
    DEST.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=BUILD) as temp:
        for name, data in files.items():
            dest = DEST / name
            if dest.is_file() and dest.read_bytes() == data:
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            staged = Path(temp) / dest.name
            staged.write_bytes(data)
            staged.replace(dest)


def portable(files, write):
    """Only allow named release files. Never pick up a backup or a capture."""
    contents = {name: data for name, data in files.items() if name != MANIFEST}
    contents["README.txt"] = (ROOT / "docs/kit-t10-ru.txt").read_text(
        encoding="utf-8-sig").replace("\n", "\r\n").encode("utf-8-sig")
    for name in SOURCES:
        contents[f"sources/{name}.json"] = (
            ROOT / "modules" / (name + ".json")).read_text(encoding="utf-8-sig").encode("utf-8")
    contents[MANIFEST] = "".join(
        f"{sha(contents[name])}  {name}\n" for name in sorted(contents)).encode("ascii")

    def verify(path):
        with zipfile.ZipFile(path, "r") as z:
            if z.namelist() != sorted(contents):
                raise SystemExit("Unexpected file, duplicate or wrong order in " + str(path))
            for name, data in contents.items():
                if z.read(name) != data:
                    raise SystemExit("Different archive member " + name)

    if write:
        with tempfile.TemporaryDirectory(dir=DEST.parent) as temp:
            target = Path(temp) / KIT.name
            with zipfile.ZipFile(target, "x") as z:
                for name in sorted(contents):
                    item = zipfile.ZipInfo(name)
                    item.create_system = 3
                    item.external_attr = 0o100644 << 16
                    z.writestr(item, contents[name], compress_type=zipfile.ZIP_DEFLATED,
                               compresslevel=9)
            verify(target)
            target.replace(KIT)
    verify(KIT)
    print(f"{KIT}: {len(contents)} entries, one ISO, SHA-256 {sha(KIT.read_bytes())}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="Update the files in testing/plus-t10")
    parser.add_argument("--zip", action="store_true", help="Also verify the portable ZIP, or rebuild it with --write")
    args = parser.parse_args()
    outputs = bundle(args.write)
    if args.write:
        publish(outputs)
    for name, data in outputs.items():
        path = DEST / name
        if not path.is_file() or path.read_bytes() != data:
            raise SystemExit(f"Missing or different file: {path}")
    print(f"{DEST}: ISO, HTML, EXE, {len(SOURCES)} compiled modules and SHA-256 manifest OK")
    if args.zip:
        portable(outputs, args.write)
