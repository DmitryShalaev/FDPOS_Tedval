// Exercise the packaged app in Edge with archived LCDs and the T8 ARM Bode
// command handler on a single virtual WebUSB interface. No physical device.
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { chromium } from "../local/tools/simulator/playwright-core/index.mjs";
import { bridge } from "./bode-virtual.mjs";

const { PNG } = createRequire(import.meta.url)("../local/tools/simulator/playwright-core/lib/utilsBundle.js");
const local = path => new URL("../" + path, import.meta.url);
function rgb565(png) {
  const { width, height, data } = PNG.sync.read(png);
  assert.deepEqual([width, height], [1022, 600]);
  const raw = Buffer.alloc(width * height * 2);
  for (let i = 0; i < data.length; i += 4) {
    raw.writeUInt16LE((data[i] >> 3) << 11 | (data[i + 1] >> 2) << 5 | data[i + 2] >> 3, i / 2);
  }
  return raw;
}

// FDSS repeated-colour runs, one to 128 pixels each.
function pack(raw) {
  const bytes = [];
  for (let i = 0; i < raw.length;) {
    let n = 1;
    while (n < 128 && raw[i] === raw[i + 2*n] && raw[i+1] === raw[i + 2*n + 1]) n++;
    bytes.push(127 + n, raw[i], raw[i+1]);
    i += n * 2;
  }
  assert.ok(bytes.length < raw.length);
  return Buffer.from(bytes).toString("base64");
}

function install({ main, menu }) {
  const usb = new EventTarget();
  const state = window.fixture = {
    begins: 0, ends: 0, frames: 0, opens: 0, closes: 0, picks: 0, contacts: [], errors: []
  };
  const unpack = text => Uint8Array.from(atob(text), c => c.charCodeAt(0));
  const screens = [unpack(main), unpack(menu)];
  const alt = { alternateSetting: 0, interfaceClass: 255, interfaceSubclass: 70, interfaceProtocol: 1,
    endpoints: [{ type: "bulk", direction: "in", endpointNumber: 1 }] };
  const config = { configurationValue: 1, interfaces: [{ interfaceNumber: 0, alternate: alt, alternates: [alt] }] };
  let token = 0, active = false, armed = false, pixels;
  function check(condition, message) {
    if (condition) return;
    state.errors.push(message);
    throw new Error(message);
  }
  const device = {
    vendorId: 0x1209, productId: 1, configurations: [config], configuration: config,
    async open() { this.opened = true; state.opens++; },
    async close() {
      check(!active, "Device closed without END");
      this.opened = false;
      state.closes++;
    },
    async claimInterface(n) { check(n === 0, "Wrong USB interface"); },
    async controlTransferIn({ request, value, index, requestType, recipient }, length) {
      check(this.opened && index === 0 && requestType === "vendor" && recipient === "interface", "Invalid setup");
      const data = new DataView(new ArrayBuffer(length));
      if (request === 0x40) {
        data.setUint32(0, 0x46445353);
        data.setUint8(4, 4);
        data.setUint8(5, 1);
        data.setUint16(6, 1022, true);
        data.setUint16(8, 600, true);
        data.setUint16(10, 4096, true);
        data.setUint32(12, 1022 * 600 * 2, true);
      } else if (request >= 0x80) {
        const phase = (request >>> 4) - 8, x = value & 1023, y = ((request & 15) << 6) | (value >>> 10);
        check(phase <= 3 && x < 1022 && y < 600 && length === 4, "Invalid touch");
        state.contacts.push([phase, x, y]);
        if (phase === 2) state.menu = x >= 106 && x < 208 && y < 44;
        data.setUint8(0, 1);
      } else if (request >= 0x50) {
        check(!active, "Bode command during LCD transfer");
        if (state.legacy && request === 0x50) return { status: "stall" };
        const reply = await window.armBode([request, value, length]);
        if (!reply) return { status: "stall" };
        new Uint8Array(data.buffer).set(unpack(reply));
      } else if (request === 0x46) {
        check(!active && length === 4, "Concurrent LCD captures");
        active = true;
        token = token % 127 + 1;
        pixels = screens[Number(!!state.menu)];
        state.begins++;
        new Uint8Array(data.buffer).set([token, state.waitForTrigger ? 1 : 2, 3, 2]);
      } else {
        check(active && token === value, "Invalid frame token");
        data.setUint8(0, token);
        if (request === 0x42) {
          state.pollTime = performance.now();
          data.setUint8(1, state.waitForTrigger ? 1 : 2);
        } else if (request === 0x47) {
          data.setUint8(1, 1);
          data.setUint32(4, pixels.length, true);
        } else if (request === 0x45) {
          armed = true;
          data.setUint8(1, 2);
        } else if (request === 0x44) {
          armed = active = false;
          state.ends++;
        } else check(false, "Unexpected FDSS request " + request);
      }
      return { status: "ok", data };
    },
    async transferIn(ep, length) {
      check(armed && ep === 1 && length === pixels.length, "Unexpected Bulk IN");
      armed = false;
      state.frames++;
      state.menuFrame = pixels === screens[1];
      return { status: "ok", data: new DataView(pixels.buffer) };
    }
  };
  usb.requestDevice = async () => { state.picks++; return device; };
  Object.defineProperty(navigator, "usb", { value: usb });
  state.unplug = () => {
    device.opened = active = armed = false;
    usb.dispatchEvent(Object.assign(new Event("disconnect"), { device }));
  };
}

const main = rgb565(await readFile(local("docs/evidence/hardware/22.png")));
const menu = rgb565(await readFile(local("docs/evidence/hardware/29.png")));
const browser = await chromium.launch({
  executablePath: fileURLToPath(local("local/tools/simulator/edge/msedge.exe")),
  headless: true, args: ["--disable-background-networking", "--no-first-run"]
});
let shutdown;
try {
  const exchange = bridge({ after: callback => { shutdown = callback; } });
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  page.setDefaultTimeout(7500);
  const errors = [];
  page.on("pageerror", e => errors.push(e.message.slice(0, 250)));
  await page.route(/^https?:/, route => { errors.push(route.request().url()); return route.abort(); });
  await page.exposeFunction("armBode", async request => {
    const view = await exchange(request);
    return view && Buffer.from(view.buffer, view.byteOffset, view.byteLength).toString("base64");
  });
  await page.addInitScript(install, { main: pack(main), menu: pack(menu) });
  await page.goto(local("build/plus/DPOS350P_Studio.html").href);
  const click = id => page.locator("#" + id).click();
  const contacts = () => page.evaluate(() => fixture.contacts.splice(0));
  const frameCount = () => page.evaluate(() => fixture.frames);
  const screenshot = mode => page.screenshot({ path: fileURLToPath(local("build/plus/studio-" + mode + ".png")) });
  const screen = page.locator("#screen");
  // Wait for a fresh LCD transfer after each gesture. A menu still accepts
  // pointer input, but keyboard commands must only work on the main grid.
  async function liveFrame(menu = false) {
    await page.waitForFunction(({ previous, menu }) =>
      fixture.frames > previous && fixture.menuFrame === menu &&
      !!document.querySelector('#screen[data-touch="active"]') && !!document.querySelector("#pause:enabled"),
    { previous: await frameCount(), menu });
  }
  async function tap(x, y) {
    const box = await screen.boundingBox();
    await page.mouse.click(box.x + (x + .5) * box.width / 1022, box.y + (y + .5) * box.height / 600);
  }
  async function downloadFile(id) {
    const [download] = await Promise.all([page.waitForEvent("download"), click(id)]).catch(async e => {
      throw new Error(id + " — " + await page.locator("#notice").textContent(), { cause: e });
    });
    assert.equal(await download.failure(), null);
    return readFile(await download.path());
  }
  await page.waitForSelector("#preview");
  await page.waitForFunction(() => document.getElementById("timebase").options.length > 0);
  assert.ok(await page.isVisible("#connectionMode #transport"));
  await screenshot("demo");
  await click("pulseTab");
  for (const [unit, value] of [["Hz", "1000"], ["MHz", "0.001"], ["kHz", "1"]]) {
    await page.locator("#pulseUnit").selectOption(unit);
    assert.equal(await page.inputValue("#pulseHz"), value);
  }
  await click("pulseRun");
  await page.waitForFunction(() => document.getElementById("pulseRecord").length === 4);
  assert.match(await page.locator("#pulseOrigin").innerText(), /ДЕМО/);
  assert.match(await page.locator("#pulseCh1").innerText(), /25.00 %/);
  assert.match(await page.locator("#pulseCh2").innerText(), /75.00 %/);
  for (const id of ["#pulseCh1", "#pulseCh2"]) assert.match(await page.locator(id).innerText(), /1\.00000 кГц/);
  assert.match(await page.locator("#pulsePhase").innerText(), /-90.0/);
  await page.locator("#pulseRecord").selectOption("0");
  assert.match((await downloadFile("pulseExport")).toString(), /SIMULATED[\s\S]*CH1_duty/);
  assert.match((await downloadFile("pulseWave")).toString(), /# Source=demo; SIMULATED/);
  await click("help");
  await page.waitForSelector("#helpPulse[open]");
  await page.keyboard.press("Escape");
  for (const [width, height] of [[320, 680], [390, 844], [881, 680], [1024, 600], [1280, 720], [1440, 900]]) {
    await page.setViewportSize({ width, height });
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    await screenshot("pulse-" + width);
    assert.ok(await page.evaluate(() => document.body.scrollWidth <= innerWidth), "Pulse overflow at " + width);
  }
  await click("scopeTab");
  await click("help");
  await page.waitForSelector("#helpScope[open]");
  assert.ok(await page.locator("#helpBode[open]").count() === 0);
  await page.keyboard.press("Escape");
  for (const [width, height] of [[320, 680], [390, 844], [881, 680], [1024, 600], [1280, 720], [1440, 900]]) {
    await page.setViewportSize({ width, height });
    await screenshot("demo-" + width);
    assert.ok(await page.evaluate(() => document.body.scrollWidth <= innerWidth), "Demo overflow at " + width);
  }
  await click("tryBode");
  await page.waitForFunction(() => document.getElementById("progress").textContent === "Завершено");
  assert.match(await page.locator("#source").innerText(), /ДЕМО/);
  await click("help");
  await page.waitForSelector("#helpBode[open]");
  assert.match(await page.textContent("#helpBode"), /Начиная с T8c прошивка программно задаёт 0 В\. Выход остаётся электрически подключённым/);
  await click("close");
  await click("scopeTab");
  await page.locator('[data-wave="square"]').click();
  await page.fill("#frequency", "10000");
  await page.locator("#frequency").blur();
  assert.equal(Number(await page.inputValue("#timebase")), .00002);
  await click("defaults");
  assert.equal(await page.inputValue("#frequency"), "1000");
  await page.selectOption("#frequencyUnit", "1000");
  assert.equal(await page.inputValue("#frequency"), "1");
  async function edit(id, value) {
    await page.fill("#" + id, value);
    await page.press("#" + id, "Enter");
  }
  await edit("frequency", "2,5");
  assert.equal(await page.inputValue("#timebase"), "0.0001");
  await edit("angle", "-90");
  assert.equal(await page.inputValue("#phaseShift"), "-90");
  await edit("angle", "181");
  assert.match(await page.textContent("#notice"), /180/);
  assert.equal(await page.inputValue("#angle"), "-90");
  await edit("amplitude1", "3,2");
  await edit("bias1", "-0,5");
  assert.match(await page.textContent("#streamStats"), /границей/);
  await click("fitDemo");
  assert.equal(await page.inputValue("#scale1"), "2");
  assert.equal(await page.inputValue("#amplitude1"), "3.2");
  assert.equal(await page.inputValue("#bias1"), "-0.5");
  await click("visible2");
  assert.doesNotMatch(await page.textContent("#streamStats"), /CH2/);
  await click("visible1");
  assert.equal(await page.isDisabled("#fitDemo"), true);
  await click("defaults");
  assert.equal(await page.inputValue("#frequencyUnit"), "1");
  assert.equal(await page.inputValue("#bias1"), "0");
  await click("pause");
  await page.waitForSelector("#pause:enabled");
  await page.locator("#preview").evaluate(el => {
    const box = el.getBoundingClientRect();
    el.dispatchEvent(new WheelEvent("wheel", { ctrlKey: true, deltaY: 100, clientX: box.left + 5, clientY: box.top + .3 * box.height }));
  });
  assert.equal(await page.inputValue("#scale1"), "1");
  assert.equal(await page.inputValue("#scale2"), "0.2");
  await click("defaults");
  await click("pause");
  await page.waitForSelector("#pause:enabled");
  assert.equal(await page.evaluate(() => fixture.picks), 0);
  await click("connect");
  await liveFrame();
  assert.equal(await page.locator("#remote, #keysHint, #shortcuts, [data-action]").count(), 0);
  assert.ok(await page.isVisible("#screenInfo #transport"));
  assert.ok(await page.isHidden("#demoPanel"));
  await page.waitForFunction(() => fixture.frames >= 40);
  await page.mouse.move(1, 1);
  await screenshot("usb");
  for (const [width, height] of [[1024, 600], [1280, 720], [390, 844], [320, 680], [881, 680], [1440, 900]]) {
    await page.setViewportSize({ width, height });
    await screenshot("usb-" + width);
    const box = await screen.boundingBox();
    assert.ok(Math.abs(box.width / box.height - 1022 / 600) < .003);
    const monitor = await page.locator("#monitor").boundingBox();
    const panel = await page.locator("#scopePanel").boundingBox();
    assert.equal(monitor.width, panel.width, "USB monitor should use the entire panel at " + width);
    const viewport = await page.locator("#viewport").boundingBox();
    assert.ok(Math.abs(box.width - Math.min(viewport.width, viewport.height * 1022 / 600)) < 1,
      "LCD should fit the available viewport at " + width);
    const clipped = await page.evaluate(() => [...document.querySelectorAll("button:not([hidden])")]
      .filter(b => b.scrollWidth > b.clientWidth + 1).map(b => b.textContent));
    assert.deepEqual(clipped, [], "Button clipping at " + width);
    assert.ok(await page.evaluate(() => document.body.scrollWidth <= innerWidth));
    if (width === 320) {
      await page.waitForSelector("#halfSize");
      const { data, width: w, height: h } = PNG.sync.read(await screen.screenshot());
      const rows = new Set();
      for (let y = Math.floor(.63*h); y < .83*h; y++) {
        let yellow = 0;
        for (let x = 5; x < w*.9; x++) {
          const i = (w*y + x) * 4;
          if (data[i] > 45 && data[i+1] > 45 && data[i+2] < 25) ++yellow;
        }
        if (yellow > 50) rows.add(y);
      }
      assert.ok(rows.size >= 2 && Math.max(...rows) - Math.min(...rows) >= 15, "Lost CH1 plateau");
    }
  }
  await page.locator("#halfSize").waitFor({ state: "hidden" });
  await page.keyboard.press("Space");
  await page.waitForFunction(() => fixture.contacts.length >= 2);
  assert.deepEqual(await contacts(), [[0, 987, 34], [2, 987, 34]]);
  await liveFrame();
  // The LCD magnifier must keep pixel coordinates and never turn a pan
  // gesture or a keypress during pan into a hardware touch.
  await page.selectOption("#lcdZoom", "2");
  await page.waitForSelector("#moveView:enabled");
  const glass = await page.locator("#glass").boundingBox();
  const scroll = () => page.locator("#glass").evaluate(e => [e.scrollLeft, e.scrollTop]);
  const before = await scroll();
  assert.ok(before.every(n => n > 0));
  await click("moveView");
  await page.waitForSelector("#screen:not([data-touch])");
  await page.mouse.move(glass.x + 450, glass.y + 400);
  await page.mouse.down();
  await page.mouse.move(glass.x + 350, glass.y + 330, { steps: 3 });
  await page.mouse.up();
  await page.keyboard.press("a");
  assert.deepEqual(await contacts(), []);
  const after = await scroll();
  assert.ok(Math.abs(after[0] - before[0] - 100) < 2 && Math.abs(after[1] - before[1] - 70) < 2);
  await click("moveView");
  await liveFrame();
  await tap(552, 337);
  const movedTap = await contacts();
  assert.deepEqual(movedTap.map(t => t[0]), [0, 2]);
  assert.ok(movedTap.every(([, x, y]) => Math.abs(x - 552) <= 1 && Math.abs(y - 337) <= 1));
  assert.ok(rgb565(await downloadFile("shot")).equals(main), "Snapshot differs from RGB565 source");
  await page.selectOption("#lcdZoom", "native");
  assert.equal((await screen.boundingBox()).width, 1022);
  await page.selectOption("#lcdZoom", "fit");
  assert.ok(await page.isDisabled("#moveView"));
  assert.deepEqual(await scroll(), [0, 0]);
  await click("full");
  await page.waitForFunction(() => !!document.fullscreenElement);
  await page.waitForSelector('#full[aria-label^="Выйти"]');
  await click("full");
  await page.waitForFunction(() => !document.fullscreenElement);
  await page.waitForSelector('#full[aria-label="На весь экран"]');
  if (await page.locator("#record").isVisible()) {
    // A real scope can wait indefinitely in Normal. The recording must still
    // contain the last LCD image when stopped before the first one-second tick.
    await page.evaluate(() => { fixture.waitForTrigger = true; });
    await page.waitForFunction(() => fixture.pollTime);
    const frozen = await frameCount();
    await click("record");
    const start = await page.evaluate(() => performance.now());
    await page.waitForFunction(t => fixture.pollTime >= t + 500, start);
    await page.waitForFunction(() => document.getElementById("streamStats").textContent.includes("Последний кадр"));
    const webm = await downloadFile("record");
    assert.equal(await frameCount(), frozen);
    assert.equal(webm.readUInt32BE(), 0x1a45dfa3);
    assert.ok(webm.includes(Buffer.from([0x1f, 0x43, 0xb6, 0x75])), "Video has no WebM cluster");
    await page.evaluate(() => { fixture.waitForTrigger = false; });
    await page.waitForFunction(n => fixture.frames > n, frozen);
  }
  await tap(987, 34);
  await page.waitForFunction(() => fixture.contacts.length >= 2);
  assert.deepEqual(await contacts(), [[0, 987, 34], [2, 987, 34]]);
  await liveFrame();
  await page.keyboard.press("f");
  await liveFrame(true);
  assert.deepEqual(await contacts(), [[0, 157, 24], [2, 157, 24]]);
  await page.keyboard.press("a");
  assert.deepEqual(await contacts(), [], "Menu allowed a shortcut");
  assert.ok(rgb565(await downloadFile("shot")).equals(menu), "Menu was not mirrored");
  await tap(875, 92);
  await liveFrame();
  const gesture = await contacts();
  assert.deepEqual(gesture.map(p => p[0]), [0, 2]);
  assert.ok(gesture.every(([, x, y]) => Math.abs(x - 875) <= 1 && Math.abs(y - 92) <= 1));
  await click("lock");
  await page.waitForSelector("#screen:not([data-touch])");
  await page.selectOption("#lcdZoom", "2");
  await click("moveView");
  await page.selectOption("#lcdZoom", "fit");
  assert.equal(await page.getAttribute("#lock", "aria-pressed"), "true");
  await tap(157, 24);
  await page.keyboard.press("f");
  assert.deepEqual(await contacts(), [], "View-only mode sent input");
  await click("lock");
  await liveFrame();
  await click("pause");
  await page.waitForSelector("#frame:enabled");
  const paused = await frameCount();
  await page.keyboard.press("Space");
  assert.ok(await page.isVisible("#frame"), "Space resumed the paused screen");
  await tap(157, 24);
  await page.keyboard.press("a");
  assert.deepEqual(await contacts(), [], "Paused image sent input");
  await click("frame");
  await page.waitForFunction(n => fixture.frames > n && fixture.ends === fixture.begins, paused);
  assert.equal(await frameCount(), paused + 1);
  await click("pause");
  await liveFrame();
  await click("bodeTab");
  await page.waitForSelector("#fetch:enabled");
  const stopped = await frameCount();
  await click("fetch");
  await page.waitForFunction(() => document.getElementById("count").textContent === "3 / 3");
  assert.match(await page.locator("#notice").textContent(), /Пропусков 0 · Только усиление 1/);
  await click("data");
  const cells = await page.locator("#table tbody tr").nth(1).locator("td").allTextContents();
  assert.deepEqual(cells.slice(3, 6), ["18.062", "—", "—"]);
  assert.equal(cells[13], "Только усиление");
  await page.keyboard.press("Escape");
  await page.fill("#from", "1000");
  await page.fill("#points", "4");
  await page.fill("#wait", "0");
  await click("run");
  assert.ok(await page.locator("#scopeTab").isDisabled());
  await page.waitForFunction(() => document.getElementById("progress").textContent === "Завершено");
  assert.match(await page.locator("#notice").textContent(), /Проверьте выход GEN/);
  assert.match(await page.locator("#c1").textContent(), /18\.06 дБ-45\.00°/);
  assert.equal(await frameCount(), stopped);
  await click("scopeTab");
  await liveFrame();
  assert.ok(await frameCount() > stopped);
  assert.deepEqual(await page.evaluate(() => [fixture.picks, fixture.opens, fixture.closes]), [1, 1, 0]);
  // Cancel a waiting single frame by switching tabs. END must still occur.
  await click("pause");
  await page.waitForSelector("#frame:enabled");
  await page.evaluate(() => { fixture.waitForTrigger = true; fixture.pollTime = 0; });
  await click("frame");
  await page.waitForFunction(() => fixture.pollTime);
  await click("bodeTab");
  await page.waitForSelector("#fetch:enabled");
  assert.equal(await page.locator("#count").textContent(), "4 / 4");
  assert.ok(await page.evaluate(() => fixture.ends === fixture.begins));
  await page.evaluate(() => { fixture.waitForTrigger = false; });
  await click("connect");
  await click("scopeTab");
  await page.waitForSelector("#preview");
  assert.ok(await page.isVisible("#connectionMode #transport"));
  assert.ok(await page.evaluate(() => fixture.closes === 1 && fixture.ends === fixture.begins));

  await page.evaluate(() => { fixture.legacy = true; });
  await click("connect");
  await liveFrame();
  await click("bodeTab");
  await page.waitForSelector("#bodePanel");
  assert.match(await page.locator("#link").innerText(), /только экран/);
  for (const id of ["run", "fetch", "external", "single"]) assert.ok(await page.locator("#" + id).isDisabled());
  await click("scopeTab");
  await liveFrame();
  await page.evaluate(() => fixture.unplug());
  await page.waitForSelector("#preview");
  await page.waitForSelector("#connect:enabled");
  assert.equal(await page.locator("#link").innerText(), "USB отключён");
  await page.evaluate(() => {
    navigator.usb.requestDevice = async () => { throw new DOMException("Permission denied", "SecurityError"); };
  });
  await click("connect");
  await page.waitForSelector("#connect:enabled");
  assert.match(await page.textContent("#notice"), /Разрешите USB/);
  assert.equal(await page.getAttribute("#link", "aria-busy"), null);
  assert.deepEqual(await page.evaluate(() => fixture.errors), []);
  assert.deepEqual(errors, []);
  console.log("Studio Edge: demo controls, full-width USB at 320–1440 px, trace visibility, zoom/pan, fullscreen, RLE, keyboard, menus, mouse, view-only, pause, frame, PNG, ARM table, reconnect, legacy and unplug OK");
} finally {
  await browser.close();
  if (shutdown) await shutdown();
}
