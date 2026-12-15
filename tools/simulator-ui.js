// Add controls beside the upstream instrument. No overlays on the LCD.
Object.assign(strings, {
  edited: ["Changes pending", "Есть изменения", "Alterações pendentes"],
  applying: ["Applying…", "Применение…", "Aplicando…"],
  applied: ["Settings applied", "Настройки применены", "Configurações aplicadas"],
  rejected: ["Could not apply settings", "Не удалось применить настройки", "Falha ao aplicar configurações"],
  exitFull: ["Exit full screen", "Выйти из полноэкранного режима", "Sair da tela cheia"]
});

const wiring = byId("wiring");
const applyButton = wiring.querySelector("button");
const wiringState = document.createElement("output");
wiringState.id = "wiringState";
const applyRow = document.createElement("div");
applyRow.className = "signal-actions";
applyRow.append(wiringState, applyButton);
wiring.append(applyRow);

function signalStatus(key) {
  wiringState.dataset.text = key;
  wiringState.textContent = tr(key);
}
function updateSignalControls() {
  applyButton.disabled = !ready || !!operation || held !== null || busy || queue.length > 0;
  if (!ready && notice.error && wiringState.dataset.text === "applying") signalStatus("rejected");
}
function finishSignals(msg) {
  // Keep the new edit pending if settings changed while the worker painted.
  if (wiringState.dataset.text === "applying") signalStatus(msg.type === "frame" ? "applied" : "rejected");
}
wiring.addEventListener("input", () => signalStatus("edited"));

// Native fullscreen has no exit control on some touch devices. Keep it
// reachable by keyboard too, without covering an instrument hit target.
const screenBox = byId("screen");
const exitFull = document.createElement("button");
exitFull.id = "exitFull";
exitFull.dataset.text = "exitFull";
exitFull.hidden = true;
screenBox.prepend(exitFull);
exitFull.onclick = () => byId("full").click();
document.addEventListener("fullscreenchange", () => {
  const active = document.fullscreenElement === screenBox;
  exitFull.hidden = !active;
  (active ? exitFull : byId("full")).focus({preventScroll: true});
});

// Below half size a bilinear sample can miss a whole row of the LCD.
// Average each group of four first. The original canvas still receives
// all pointer events and supplies unscaled pixels to Save PNG.
const preview = document.createElement("canvas");
preview.width = 511;
preview.height = 300;
preview.id = "preview";
preview.hidden = true;
preview.setAttribute("aria-hidden", "true");
const previewContext = preview.getContext("2d", {alpha: false});
screenBox.append(preview);
function paintPreview() {
  if (!preview.hidden) previewContext.drawImage(lcd, 0, 0, preview.width, preview.height);
}
function sizePreview() {
  preview.hidden = lcd.clientWidth * window.devicePixelRatio >= preview.width;
  paintPreview();
}
new ResizeObserver(sizePreview).observe(lcd);
window.addEventListener("resize", sizePreview);

// Losing the tab or window during a drag may never deliver pointerup.
// Cancel through the same guest queue, clearing any pending hold timer.
function cancelContact() {
  if (held === null) return;
  const pointerId = held;
  cancel({pointerId});
  if (lcd.hasPointerCapture(pointerId)) lcd.releasePointerCapture(pointerId);
}
window.addEventListener("blur", cancelContact);
window.addEventListener("pagehide", cancelContact);
document.addEventListener("visibilitychange", () => { if (document.hidden) cancelContact(); });
document.addEventListener("keydown", e => { if (e.key === "Escape") cancelContact(); });
