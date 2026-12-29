// Run after tools/build-studio.py, optionally passing a different local HTML.
// The simulated WebUSB peripheral has a PWM source, a DPB7 command state
// machine and a blank FDSS display. No native USB API or scope is used.
import assert from "node:assert/strict";
import { mkdir, readFile } from "node:fs/promises";
import { fileURLToPath, pathToFileURL } from "node:url";
import { chromium } from "../local/tools/simulator/playwright-core/index.mjs";

const local = name => new URL("../" + name, import.meta.url);
const html = process.argv[2] ? pathToFileURL(process.argv[2]) : local("build/plus/DPOS350P_Studio.html");
const count = 6179; // Three full blocks and a partial block per channel.
const raw = (k, i, sequence) => {
  const phase = (i + 256 - (k ? 64 : 0)) % 256;
  // A non-periodic tag relative to the 2048-sample block detects a missing,
  // reordered or repeated packet, and distinguishes successive records.
  return (k ? 12000 : 10000) + (phase < (k ? 192 : 64) ? 8192 : 0) +
    ((7 * i + 5 * sequence + 3 * k) % 29) - 14;
};

function install({ count, samples }) {
  const usb = new EventTarget();
  const f = window.fixture = {
    requests: [], errors: [], records: [], frames: 0, begins: 0, ends: 0, stops: 0, opens: 0,
    hold: 0, held: false, disconnectIn: 0, starts: 0, next: 0, active: false
  };
  const alt = { alternateSetting: 0, interfaceClass: 255, interfaceSubclass: 70, interfaceProtocol: 1,
    endpoints: [{ type: "bulk", direction: "in", endpointNumber: 1 }] };
  const configuration = { configurationValue: 1,
    interfaces: [{ interfaceNumber: 0, alternate: alt, alternates: [alt] }] };
  function check(ok, message) {
    if (ok) return;
    f.errors.push(message);
    throw new Error(message);
  }
  let lcd = false, token = 0, state = 0, high, wait, frequency, number, staged;
  let sequence = 0xfffffffd, sent, verified;
  const device = {
    vendorId: 0x1209, productId: 1, configurations: [configuration], configuration,
    async open() { this.opened = true; ++f.opens; },
    async claimInterface(n) { check(n === 0, "interface"); },
    async close() {
      check(!this.opened || (!lcd && !state), "close without END or STOP");
      this.opened = false;
    },
    async controlTransferIn({ request: r, value: v, index, requestType, recipient }, length) {
      check(this.opened && index === 0 && requestType === "vendor" && recipient === "interface", "invalid setup");
      const data = new DataView(new ArrayBuffer(length));
      const ok = { status: "ok", data };
      if (r === 0x40) {
        data.setUint32(0, 0x46445353);
        data.setUint8(4, 4);
        data.setUint8(5, 1);
        data.setUint16(6, 1022, true);
        data.setUint16(8, 600, true);
        data.setUint16(10, 4096, true);
        data.setUint32(12, 1022 * 600 * 2, true);
        return ok;
      }
      if (r < 0x50) {
        check(!state, "LCD during PWM capture");
        if (r === 0x46) {
          check(!lcd, "LCD already active");
          lcd = true;
          f.begins++;
        } else check(lcd && v === 1 && [0x44, 0x45, 0x47].includes(r), "invalid LCD command");
        data.setUint8(0, 1);
        data.setUint8(1, r === 0x47 ? 0 : 2);
        if (r === 0x47) data.setUint32(4, 1022 * 600 * 2, true);
        if (r === 0x44) {
          lcd = false;
          f.ends++;
        }
        return ok;
      }
      f.requests.push([r, v]);
      check(!lcd, "PWM during LCD transfer");
      if (r === 0x5c) {
        data.setUint32(0, 0x44504338);
        data.setUint16(4, 2500, true);
        data.setUint16(6, 5000, true);
        return ok;
      }
      if (r === 0x58 || r === 0x59) {
        const k = r - 0x58, offset = (v & 255) * 4096;
        check(state === 3 && v >>> 8 === token && sent[k] === offset &&
          length === Math.min(4096, count * 2 - offset), "discontinuous raw read");
        if (k && f.disconnectIn === number) {
          f.disconnectIn = 0;
          state = 0;
          device.opened = f.active = false;
          usb.dispatchEvent(Object.assign(new Event("disconnect"), { device }));
          throw new DOMException("Virtual cable removed", "NetworkError");
        }
        const src = samples[sequence & 3][k];
        for (let i = 0; i < length; i += 2) {
          const value = src[(offset + i) / 2];
          // At 1 kHz add enough edge noise for the measured frequencies
          // to straddle the Hz / kHz boundary by more than half a mHz.
          const base = (k ? 12000 : 10000) + (value > 15000 ? 8192 : 0);
          data.setUint16(i, frequency === 1000 ? base + 8 * (value - base) : value, true);
        }
        if (f.clip && !k && !offset) data.setUint16(0, 0, true);
        sent[k] += length;
        return ok;
      }
      check(length === 64, "invalid DPB7 header length");
      if (r === 0x51) {
        check(v === 0 && !state, "attempt to drive GEN");
        staged = true;
        wait = high = undefined;
      } else if (r === 0x52) {
        check(staged && !state, "unexpected settling time");
        wait = v;
      } else if (r === 0x53) {
        check(staged && !(v & 0x8000), "averaged samples requested");
        high = v;
      } else if (r === 0x54 || r === 0x56) {
        if (r === 0x54) {
          check(!state && staged && high != null && wait != null, "incomplete external setup");
          frequency = 65536 * high + v;
          staged = false;
          number = 1;
          f.starts++;
        } else {
          check(state === 3 && token === v && verified, "NEXT before a verified pair");
          ++number;
          f.next++;
        }
        token = token % 127 + 1;
        sequence = (sequence + 1) >>> 0;
        f.active = true;
        verified = false;
        sent = [0, 0];
        state = 2;
      } else if (r === 0x55) {
        check(state && token === v, "wrong status token");
        if (state === 2) {
          if (number === f.hold) f.held = true;
          else state = 3;
        } else if (!verified) {
          check(sent.every(n => n === 2 * count), "incomplete pair");
          f.records.push({ frequency, sequence });
          verified = true;
        }
      } else if (r === 0x57) {
        state = f.hold = 0;
        f.held = f.active = false;
        f.stops++;
      } else check(r === 0x50, "unexpected USB request " + r);
      data.setUint32(0, 0x37425044, true);
      data.setUint8(4, state);
      data.setUint8(6, token);
      data.setUint8(7, 1); // external
      data.setUint32(8, frequency, true);
      data.setUint16(14, wait, true);
      if (state === 3) {
        data.setUint32(16, sequence + (f.stale && verified ? 1 : 0), true);
        data.setUint32(20, 37, true);
        data.setUint32(24, count, true);
        data.setUint32(28, 12, true); // LCD stride only, not a decimation factor
        data.setBigUint64(32, BigInt(256000 * frequency), true);
        data.setUint32(40, 1000000, true);
        data.setUint32(44, 500000, true);
        data.setInt32(48, 251, true);
        data.setInt32(52, 200, true);
        data.setUint32(56, 63, true);
        data.setUint32(60, 64, true);
      }
      return ok;
    },
    async transferIn(ep, length) {
      check(lcd && ep === 1 && length === 1022 * 600 * 2, "invalid LCD transfer");
      f.frames++;
      return { status: "ok", data: new DataView(new ArrayBuffer(length)) };
    }
  };
  usb.requestDevice = async () => device;
  Object.defineProperty(navigator, "usb", { value: usb });
}

const output = local("build/t10/pulse-ui/");
await mkdir(output, { recursive: true });
const browser = await chromium.launch({
  downloadsPath: fileURLToPath(output),
  executablePath: fileURLToPath(local("local/tools/simulator/edge/msedge.exe")),
  headless: true, args: ["--disable-background-networking", "--no-first-run"]
});
try {
  const page = await browser.newPage({ viewport: { width: 1366, height: 768 } });
  page.setDefaultTimeout(5000);
  const errors = [];
  page.on("pageerror", e => errors.push(e.message.slice(0, 200)));
  await page.route(/^https?:/, route => { errors.push(route.request().url()); return route.abort(); });
  const samples = Array.from({ length: 4 }, (_, s) =>
    [0, 1].map(k => Array.from({ length: count }, (_, i) => raw(k, i, s))));
  await page.addInitScript(install, { count, samples });
  await page.goto(html.href);

  const click = id => page.locator("#" + id).click();
  const text = id => page.locator("#" + id).textContent();
  const stats = () => page.evaluate(() => fixture);
  const select = (id, value) => page.selectOption("#" + id, String(value));
  const idle = async () => {
    await page.waitForSelector("#pulseRun:enabled:not([hidden])");
    assert.deepEqual((await stats()).errors, []);
  };
  async function download(id, name) {
    const [item] = await Promise.all([page.waitForEvent("download"), click(id)]);
    assert.equal(item.suggestedFilename(), "DPOS350P_" + name);
    assert.equal(await item.failure(), null);
    try { return (await readFile(await item.path(), "utf8")).trim().split(/\r?\n/); }
    finally { await item.delete(); }
  }
  const near = (v, expected, tolerance) => assert.ok(v !== "" && Math.abs(+v - expected) < tolerance,
    `${v} differs from ${expected}`);

  await click("pulseTab");
  await click("connect");
  await page.waitForSelector("#connect.connected:enabled");
  const original = await text("progress");
  assert.deepEqual((await stats()).requests, [[0x50, 0], [0x5c, 0]]);
  for (const bad of ["0", "30000,001", "0,0102"]) {
    await page.fill("#pulseHz", bad);
    await click("pulseRun");
    await page.waitForSelector("#notice.bad");
    assert.equal((await stats()).requests.length, 2);
  }
  await page.fill("#pulseHz", "100");
  await select("pulseCount", 4);
  await click("pulseRun");
  await idle();
  const first = await stats();
  assert.deepEqual([first.starts, first.next, first.stops, first.active], [1, 3, 1, false]);
  assert.deepEqual(first.records.map(p => p.frequency), Array(4).fill(100000));
  assert.deepEqual(first.records.map(p => p.sequence), [0xfffffffe, 0xffffffff, 0, 1]);
  assert.match(await text("pulseOrigin"), /USB/);
  assert.match(await text("pulseCh1"), /25\.00 %/);
  assert.match(await text("pulseCh2"), /75\.00 %/);
  assert.match(await text("pulsePhase"), /-90\.00°/);
  assert.match(await text("pulseQuality"), /23 \/ 23/);
  await page.waitForFunction(() => document.getElementById("pulseIndex").textContent.includes("/"));
  await page.screenshot({ path: fileURLToPath(new URL("pulse-usb.png", output)) });
  const lines = await download("pulseExport", "PWM_100000Hz.csv");
  const fields = lines.shift().split(";");
  assert.equal(lines.length, 4);
  for (const [k, line] of lines.entries()) {
    const row = line.split(";");
    const get = field => row[fields.indexOf(field)];
    assert.equal(+get("sequence"), first.records[k].sequence);
    assert.equal(+get("boxcar"), 1);
    assert.equal(+get("sample_rate_hz"), 25600000);
    near(get("CH1_hz"), 100000, .1);
    near(get("CH2_hz"), 100000, .1);
    near(get("CH1_duty"), 25, .001);
    near(get("CH2_duty"), 75, .001);
    near(get("delay_s"), 2.5e-6, 1e-10);
    near(get("phase_deg"), -90, .005);
  }
  await select("pulseRecord", 1);
  assert.equal(await page.inputValue("#pulseEdge"), "auto");
  await select("pulseEdge", "falling");
  assert.match(await text("pulseBasis"), /по спадам/);
  assert.equal(await text("pulsePhase"), "90.00°");
  assert.equal(await page.inputValue("#pulseRecord"), "1");
  const falling = await download("pulseExport", "PWM_100000Hz.csv");
  assert.equal(falling.length, 5);
  assert.match(falling.shift(), /CH1_timing_edge;CH2_timing_edge/);
  for (const row of falling) {
    assert.match(row, /;falling;falling$/);
    near(row.split(";")[5], 90, .005);
  }
  await select("pulseEdge", "rising");
  assert.equal(await text("pulsePhase"), "-90.00°");
  assert.deepEqual((await stats()).requests, first.requests);
  const wave = await download("pulseWave", "PWM_100000Hz_wave_2.csv");
  assert.equal(wave[0], "# Source=external");
  assert.match(wave[1], /Frequency_Hz=100000; Sample_rate_Hz=25600000; .*Boxcar_samples=1$/);
  assert.equal(wave[2], "Time_s;CH1_V;CH2_V;CH1_Q6;CH2_Q6");
  assert.equal(wave.length, count + 3);
  for (let i = 0; i < count; ++i) {
    const [time, ch1, ch2, a, b] = wave[i + 3].split(";");
    assert.equal(+time, i / 25600000);
    assert.equal(+a, raw(0, i, 3));
    assert.equal(+b, raw(1, i, 3));
    near(ch1, (a - 251 * 64) / 4032, 1e-12);
    near(ch2, (b - 200 * 64) / 8064, 1e-12);
  }
  await select("pulseSpan", 0);
  await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  const box = await page.locator("#pulsePlot").boundingBox();
  await page.mouse.click(box.x + 2, box.y + 20);
  await page.waitForFunction(n => document.getElementById("pulseIndex").textContent === "1 / " + n, count);
  await page.mouse.click(box.x + box.width - 3, box.y + 20);
  await page.waitForFunction(n => document.getElementById("pulseIndex").textContent === n + " / " + n, count);

  // Release a paused display before returning to PWM; neither tab starts a measurement.
  await click("scopeTab");
  await page.waitForFunction(() => fixture.frames > 0);
  await click("pause");
  await page.waitForSelector("#frame:enabled:not([hidden])");
  await click("pulseTab");
  await idle();
  const returned = await stats();
  assert.equal(returned.begins, returned.ends);
  assert.equal(returned.starts, 1);
  assert.equal(await page.inputValue("#pulseRecord"), "1");

  // Stop a pending repeated acquisition. The completed first pair remains exportable.
  for (const escape of [false, true]) {
    const before = await stats();
    await page.evaluate(() => { fixture.hold = 2; });
    await click("pulseRun");
    await page.waitForFunction(() => fixture.held);
    for (const id of ["connect", "scopeTab", "pulseExport", "pulseWave", "pulseCount", "pulseEdge"]) {
      assert.ok(await page.isDisabled("#" + id), id);
    }
    if (escape) await page.keyboard.press("Escape");
    else await click("pulseStop");
    await idle();
    assert.equal((await stats()).stops, before.stops + 1);
    assert.equal(await page.locator("#pulseRecord option").count(), 1);
    assert.equal((await download("pulseExport", "PWM_100000Hz.csv")).length, 2);
    await click("bodeTab");
    assert.equal(await text("progress"), original);
    await click("pulseTab");
  }

  // Remove USB midway through CH2 of the second record. The partly received
  // pair must not appear. A new USB connection and capture must still work.
  await page.evaluate(() => { fixture.disconnectIn = 2; });
  await click("pulseRun");
  await idle();
  assert.match(await text("link"), /отключён/);
  assert.equal(await page.locator("#pulseRecord option").count(), 1);
  assert.equal((await download("pulseExport", "PWM_100000Hz.csv")).length, 2);
  await click("connect");
  await page.waitForSelector("#connect.connected:enabled");
  await select("pulseCount", 1);
  await page.fill("#pulseHz", "1");
  await click("pulseRun");
  await idle();
  const last = await stats();
  assert.deepEqual([last.starts, last.next, last.stops, last.opens, last.active], [5, 6, 4, 2, false]);
  assert.match(await text("pulsePhase"), /-90\.00°/);
  assert.match(await text("pulseCh1"), /кГц/);
  assert.match(await text("pulseCh2"), /кГц/);
  const boundary = (await download("pulseExport", "PWM_1000Hz.csv"))[1].split(";");
  assert.ok(+boundary[fields.indexOf("CH1_hz")] < 999.9995);
  assert.ok(+boundary[fields.indexOf("CH2_hz")] > 1000.0005);
  await page.fill("#pulseHz", "100");
  // Cancelling before the first receipt must not leave the old series active.
  await page.evaluate(() => { fixture.hold = 1; });
  await click("pulseRun");
  await page.waitForFunction(() => fixture.held);
  await click("pulseStop");
  await idle();
  assert.ok(await page.isVisible("#pulseEmpty"));
  assert.equal(await page.locator("#pulseRecord option").count(), 0);
  assert.ok(await page.isDisabled("#pulseExport"));
  assert.ok(await page.isDisabled("#pulseWave"));
  // Clipping on one input leaves the other channel usable but invalidates phase.
  await page.evaluate(() => { fixture.clip = true; });
  await click("pulseRun");
  await idle();
  assert.match(await text("pulseQuality"), /CH1.*перегрузка/);
  assert.equal(await text("pulsePhase"), "—");
  assert.equal(await text("pulseDelay"), "—");
  assert.match(await text("pulseCh2"), /75\.00 %/);
  const clipped = await download("pulseExport", "PWM_100000Hz.csv");
  assert.equal(clipped[1].split(";")[fields.indexOf("CH1_reason")], "clipping");
  assert.equal(clipped[1].split(";")[fields.indexOf("phase_deg")], "");
  // When sequence changes during a read even a complete pair is unsafe.
  await page.evaluate(() => { fixture.clip = false; fixture.stale = true; });
  await click("pulseRun");
  await idle();
  assert.match(await text("notice"), /при чтении каналов/);
  assert.equal(await page.locator("#pulseRecord option").count(), 0);
  assert.ok(await page.isDisabled("#pulseWave"));
  await click("scopeTab");
  await page.waitForFunction(old => fixture.frames > old, returned.frames);
  await click("pulseTab");
  await click("connect");
  await page.waitForSelector("#connect:enabled:not(.connected)");
  const end = await stats();
  assert.equal(end.begins, end.ends);
  assert.deepEqual(end.errors, []);
  assert.deepEqual(errors, []);
  console.log("Studio PWM passed in Edge: external only, raw Q6, CSV, cursor, LCD pause, stop, USB loss and restart.");
} finally {
  await browser.close();
}
