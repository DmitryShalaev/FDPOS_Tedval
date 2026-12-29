// Native T7 LCD coordinates. The three toolbars register their touch rectangles
// at 0x42e61ff8. A shortcut is one ordinary tap, never a sequence through menus.
// Only keyboard bindings belong here. All other actions use the LCD directly.
export const scopeActions = [
  { id: "run", x: 987, y: 34, key: "Space" },
  { id: "auto", x: 987, y: 109, key: "KeyA" },
  { id: "center", x: 987, y: 184, key: "KeyC" },
  { id: "plus", x: 987, y: 259, key: "Equal" },
  { id: "minus", x: 987, y: 407, key: "Minus" },
  { id: "channel", x: 987, y: 334, key: "KeyV" },

  { id: "ch1", x: 65, y: 578, key: "Digit1" },
  { id: "ch2", x: 199, y: 578, key: "Digit2" },
  { id: "hor", x: 333, y: 578, key: "KeyH" },
  { id: "acq", x: 467, y: 578, key: "KeyQ" },
  { id: "tri", x: 601, y: 578, key: "KeyT" },
  { id: "gen", x: 735, y: 578, key: "KeyG" },

  { id: "system", x: 51, y: 24, key: "KeyS" },
  { id: "function", x: 157, y: 24, key: "KeyF" },
  { id: "measure", x: 263, y: 24, key: "KeyM" },
  { id: "cursorX", x: 475, y: 24, key: "KeyX" },
  { id: "cursorY", x: 581, y: 24, key: "KeyY" },
  { id: "zoom", x: 900, y: 24, key: "KeyZ" }
];

// Keyboard commands require a live grid with all three toolbars. Check that the
// native controls are visible. Pointer control remains available in all menus.
export function isScopeScreen(pixels, grid) {
  if (grid === false || pixels?.length !== 1022 * 600 * 2) return false;
  const at = (x, y) => {
    const offset = 2 * (y * 1022 + x);
    return pixels[offset] | pixels[offset + 1] << 8;
  };
  // Language-independent artwork on the top, right and bottom bars:
  // System gear, white centre button, GEN and MOV labels.
  if (at(44, 13) !== 0xf79e || at(986, 185) !== 0xffff ||
      at(675, 560) !== 0xf991 || at(806, 567) !== 0x37f1) return false;

  // A positive T10 reply excludes modal windows even if readouts occupy
  // the same area. A missing reply requires the legacy colour check.
  if (grid === true) return true;

  // Some modal panels keep all three bars intact. Sample the plot past
  // the cursor readout column. Even the small PC sweep banner covers
  // about 40 samples in menu background colour. Ignore isolated pixels.
  let panel = 0;
  for (let y = 59; y < 521; y += 16) {
    for (let x = 160; x < 928; x += 24) {
      if (at(x, y) === 0x2104 && ++panel >= 12) return false;
    }
  }
  return true;
}
