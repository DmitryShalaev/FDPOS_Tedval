// Verify the local R21 shell around the instrument, without physical devices.
"use strict";
const assert = require("node:assert/strict");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const root = path.resolve(__dirname, "..");
const runtime = path.join(root, "local/tools/simulator");
const { chromium } = require(path.join(runtime, "playwright-core"));
const { PNG } = require(path.join(runtime, "playwright-core/lib/utilsBundle.js"));

async function main() {
  const browser = await chromium.launch({ executablePath: path.join(runtime, "edge/msedge.exe"), headless: true,
    args: ["--disable-background-networking", "--disable-sync", "--no-first-run"] });
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 720 } });
    const errors = [];
    page.on("pageerror", e => errors.push(e.message));
    await page.route(/^https?:\/\//i, route => route.abort());
    await page.goto(pathToFileURL(path.join(root, "local/simulator/FDPOS_Tedval.html")).href);
    async function idle() {
      await page.waitForFunction(() => notice.error || (ready && !operation && !busy && !queue.length && lastFrame));
      assert.equal(await page.evaluate(() => notice.error), false, await page.locator("#status").textContent());
    }
    await idle();
    const lcd = page.locator("#lcd");
    const capture = name => page.screenshot({path: path.join(root, "build/checks", name + ".png"), fullPage: true});
    await page.selectOption("#language", "ru");
    await page.click("#connections summary");
    await page.click("details:not(#connections) summary");
    await page.selectOption("#route-0", "ext");
    await page.selectOption("#wave-1", "1");
    const state = page.locator("#wiringState");
    assert.equal(await state.innerText(), "Есть изменения");
    assert.equal(await page.locator("#duty-0").isDisabled(), true);
    assert.equal(await page.locator("#duty-1").isDisabled(), false);
    for (const [width, height] of [[1280, 720], [1024, 600], [768, 1024], [390, 844], [320, 568]]) {
      await page.setViewportSize({width, height});
      const bounds = await lcd.boundingBox();
      const measures = await page.evaluate(() => ({
        width: document.body.scrollWidth,
        rendering: getComputedStyle(document.getElementById("lcd")).imageRendering,
        clipped: [...document.querySelectorAll("input:not([hidden]),button,select")].filter(el =>
          el.clientWidth && el.scrollWidth > el.clientWidth + 1).map(el => el.id),
      }));
      assert.equal(measures.width, width);
      assert.deepEqual(measures.clipped, []);
      assert.ok(Math.abs(bounds.width / bounds.height - 1022 / 600) < .001);
      assert.equal(measures.rendering, "auto");
      await page.waitForFunction(() => preview.hidden === (lcd.clientWidth * devicePixelRatio >= 511));
      if (process.argv.includes("--preview")) await capture("simulator-" + width);
    }
    // At 320 px nearest-neighbour scaling used to discard both horizontal
    // levels of the generator's square wave. Check what actually reached
    // the screen, independent of the full-size PNG exported by the guest.
    const image = PNG.sync.read(await lcd.screenshot());
    const lines = [];
    for (let y = image.height * .1 | 0; y < image.height * .8; y++) {
      let yellow = 0;
      for (let x = 0; x < image.width * .93; x++) {
        const i = 4 * (y * image.width + x);
        const rg = Math.min(image.data[i], image.data[i + 1]);
        if (rg > 22 && image.data[i + 2] < rg / 2) yellow++;
      }
      if (yellow > image.width / 3) lines.push(y);
    }
    assert.ok(lines.at(-1) - lines[0] > image.height * .4, "Both levels of the square wave must remain visible");
    const [download] = await Promise.all([page.waitForEvent("download"), page.click("#png")]);
    const png = await require("node:fs/promises").readFile(await download.path());
    assert.equal(png.readUInt32BE(16), 1022);
    assert.equal(png.readUInt32BE(20), 600);
    await page.click("#full");
    await page.locator("#exitFull").waitFor();
    const full = await lcd.boundingBox();
    const exit = await page.locator("#exitFull").boundingBox();
    assert.ok(full.y >= exit.y + exit.height && full.y + full.height <= 569);
    await page.keyboard.press("Enter");
    await page.locator("#exitFull").waitFor({state: "hidden"});
    assert.equal(await page.evaluate(() => document.activeElement.id), "full");
    await page.setViewportSize({width: 1280, height: 720});
    await page.fill("#offset-0", "101");
    await page.press("#offset-0", "Enter");
    assert.equal(await state.innerText(), "Есть изменения");
    assert.equal(await page.locator("#offset-0").evaluate(el => el.validity.rangeOverflow), true);
    await page.fill("#offset-0", "-0.3");
    await page.press("#offset-0", "Enter");
    await idle();
    assert.equal(await state.innerText(), "Настройки применены");
    assert.equal(await page.workers()[0].evaluate(() => panel.inputs.ext[0].offset), -.3);
    await page.selectOption("#language", "pt");
    assert.equal(await state.innerText(), "Configurações aplicadas");
    await page.selectOption("#language", "en");
    assert.equal(await state.innerText(), "Settings applied");
    await lcd.scrollIntoViewIfNeeded();
    const b = await lcd.boundingBox();
    await page.mouse.move(b.x + b.width / 2, b.y + b.height / 2);
    for (const reason of ["blur", "Escape"]) {
      await page.mouse.down();
      assert.equal(await page.evaluate(() => held !== null), true);
      if (reason === "blur") await page.evaluate(() => window.dispatchEvent(new Event("blur")));
      else await page.keyboard.press("Escape");
      assert.equal(await page.evaluate(() => held), null);
      await page.mouse.up();
      await idle();
      assert.equal(await page.workers()[0].evaluate(() => checkpoint), null);
    }
    const crc = await page.evaluate(() => lastFrame.isoCRC);
    await page.setInputFiles("#iso", {name: "bad.iso", mimeType: "application/octet-stream", buffer: Buffer.from([1, 2])});
    await page.waitForFunction(() => !operation && notice.error);
    assert.equal(await page.evaluate(() => lastFrame.isoCRC), crc);
    assert.equal(await page.locator("#loadIso").isEnabled(), true);
    assert.ok(await page.locator("#status.error").isVisible());
    await page.click("#reset");
    await idle();
    assert.equal(await page.evaluate(() => lastFrame.isoCRC), crc);
    assert.deepEqual(errors, []);
    console.log("PASS simulator layouts, full-size PNG, fullscreen exit, keyboard apply, languages, drag cancellation and rejected ISO recovery");
  } finally { await browser.close(); }
}
main().catch(error => { console.error(error); process.exitCode = 1; });
