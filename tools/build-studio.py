"""Build DPOS350P Studio as a standalone offline application."""

import argparse
import base64
import hashlib
import json
import re
import runpy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
OUT = ROOT / "build" / "plus" / "DPOS350P_Studio.html"
CANDIDATE = ROOT / "testing" / "plus-t10" / OUT.name


def build():
    module_url = runpy.run_path(str(ROOT / "tools" / "build-usb-viewer.py"))["module_url"]
    html = (WEB / "studio.html").read_text(encoding="utf-8")
    css = (WEB / "studio.css").read_text(encoding="utf-8")
    if re.search(r"@import\b|\burl\s*\(|</style", css, re.I):
        raise ValueError("External dependency in studio.css")
    html = html.replace('<link rel="stylesheet" href="studio.css">', '<style>\n' + css + '</style>')
    # Data URLs have no relative base. One import map avoids encoding
    # entire subtrees again for every parent importing a shared module.
    imports = {}
    entry = module_url("studio.mjs", imports=imports)
    mapping = json.dumps({"imports": imports}, separators=(",", ":"), sort_keys=True)
    html = html.replace('<script type="module" src="studio.mjs"></script>',
                        f'<script type="importmap">{mapping}</script>\n'
                        f'  <script type="module">import "{entry}";</script>')
    if re.search(r"<link\b|\bsrc\s*=", html) or html.count("<style>") != 1 or "data:text/javascript" not in html:
        raise ValueError("Check the offline page dependencies")
    icon = (ROOT / "desktop" / "studio.svg").read_text(encoding="utf-8")
    data = base64.b64encode(icon.encode("utf-8")).decode("ascii")
    html = html.replace("</head>", f'  <link rel="icon" href="data:image/svg+xml;base64,{data}">\n</head>')
    return html.encode("utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Compare against testing/plus-t10")
    args = parser.parse_args()
    output = build()
    OUT.parent.mkdir(exist_ok=True, parents=True)
    OUT.write_bytes(output)
    print(OUT, hashlib.sha256(output).hexdigest())
    if args.check and output != CANDIDATE.read_bytes():
        raise SystemExit("Packaged Studio HTML differs from the rebuilt client")
