import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import test from "node:test";
import { scopeActions, isScopeScreen } from "../web/scope-actions.mjs";

test("keyboard shortcuts hit the intended touch rectangles drawn by the T10 ARM build", () => {
  const command = `
import json, struct, sys
sys.path.insert(0, "../local/plus/pylib")
from plus.lab import Rig
from plus.pack import PLUS_SHA, sha
# Rig loads boot symbols from build/plus. Use the matching image.
m = Rig()
assert sha(m.img) == PLUS_SHA
assert m.start()
for address in (0x19DB8, 0x1A708, 0x1AD50):
    m.run(address)
print(json.dumps([struct.unpack("<4H", m.mem.mem_read(0x42E61FFC + 10*i, 8)) for i in range(24)]))
`;
  const rectangles = JSON.parse(execFileSync(process.env.PYTHON || "python", ["-B", "-c", command],
    { cwd: new URL(".", import.meta.url), windowsHide: true, encoding: "utf8" }));
  const ids = [
    "system", "function", "measure", null, "cursorX", "cursorY", null, null, "zoom",
    "run", "auto", "center", "plus", "channel", "minus", null, null,
    "ch1", "ch2", "hor", "acq", "tri", "gen", null
  ];
  assert.deepEqual(scopeActions.map(a => a.id).sort(), ids.filter(Boolean).sort());
  const keys = scopeActions.map(a => a.key);
  assert.ok(keys.every(Boolean));
  assert.equal(new Set(keys).size, keys.length);
  for (const { id, x, y } of scopeActions) {
    const [l, t, r, b] = rectangles[ids.indexOf(id)];
    assert.ok(Number.isInteger(x) && Number.isInteger(y) && x > l && x < r && y > t && y < b, id);
  }
});

test("detect open toolbars across 51 hardware frames, T8/T9 panels and full-screen modes", () => {
  const { PNG } = createRequire(import.meta.url)("../local/tools/simulator/playwright-core/lib/utilsBundle.js");
  function check(name, expected) {
    const file = new URL("../docs/evidence/" + name + ".png", import.meta.url);
    const { width, height, data } = PNG.sync.read(readFileSync(file));
    const pixels = Buffer.alloc(width * height * 2);
    for (let i = 0; i < data.length; i += 4) {
      pixels.writeUInt16LE((data[i] >> 3) << 11 | (data[i + 1] >> 2) << 5 | data[i + 2] >> 3, i / 2);
    }
    assert.equal(isScopeScreen(pixels), expected, name);
    assert.equal(isScopeScreen(pixels, false), false, "Saved image of " + name);
    if (expected) assert.equal(isScopeScreen(pixels, true), true, "T10 grid " + name);
  }
  const menus = new Set([21, 29, 30, 31, 32, 33, 34, 35, 37, 38, 54, 55, 56, 57, 58, 59, 60, 61,
    62, 63, 64, 67]);
  for (let i = 21; i <= 71; i++) check("hardware/" + i, !menus.has(i));
  for (const name of ["frame2", "meter", "meter-rel", "pc", "system", "trigger", "wizard"]) {
    check("plus-t8/" + name, false);
  }
  for (const name of ["capture-output-m", "capture-browser-return", "active", "selector"]) {
    check("guide/" + name, false);
  }
  for (const name of ["normal-solid-high", "normal-heat-high", "math-cursors-zoom", "measure-grid"]) {
    check("guide/" + name, true);
  }
  for (const name of ["t9a-meter-trend", "t9b-meter-normal-late", "t9c-anim-measure", "t9c-system"]) {
    check("plus-t9/" + name, false);
  }
  for (const name of ["t9c-center-grid", "t9c-top-before", "t9c-stm-stop"]) {
    check("plus-t9/" + name, true);
  }
  assert.equal(isScopeScreen(undefined), false);
  assert.equal(isScopeScreen(new Uint8Array(1022 * 600 * 2)), false);
});
