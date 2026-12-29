// R21 runs the target instructions against its own UI and deterministic samples.
// No hardware connection. Numeric references also run in plus.fft_numeric_test.
const assert = require("node:assert/strict");
const { inputs, model, withSimulator, frame, loadPlus } = require("./check-plus-ui.cjs");

async function main() {
  await withSimulator(false, async page => {
    await page.goto(model);
    const { worker } = await loadPlus(page, inputs());
    await worker.evaluate(frame, { x: 155, y: 18 });
    const lcd = await worker.evaluate(frame, { x: 504, y: 555 });
    assert.equal(lcd.root, 40);
    const peaks = await worker.evaluate(() => {
      const c = panel.cpu, f = 0x42e68668, sys = 0x40544e68;
      const bytes = new DataView(c.u8.buffer);
      const n = 4096;
      c.write(f + 0xf4, 0);
      c.write(f + 5, 1, 1);
      c.write(f + 0x190, 1, 1);
      c.write(sys + 0x50, 200000);
      c.write(sys + 0x54, 0);
      c.write(sys + 0x20, 63, 2);
      c.write(sys + 0x454, n);
      c.write(sys + 0x538, 1e12 >>> 0);
      c.write(sys + 0x53c, Math.floor(1e12 / 2**32));
      return [7, 119.25, 511.5, 0].map(k => {
        for (let i = 0; i < n; ++i) {
          const sample = Math.round(64 * (250 + 100 * Math.sin(2 * Math.PI * k * i / n)));
          c.write(0x42ac7cf4 + 2 * i, sample, 2);
        }
        for (const entry of [0x612fc, 0x61580, 0x60dc8, 0x61f10]) c.run(0x40000000 + entry);
        const value = off => bytes.getFloat64(f - 0x40000000 + off, true);
        return { k, hz: c.read(f + 8), db: value(16), mv: value(24) };
      });
    });
    for (const { k, hz, db, mv } of peaks) {
      const rms = k === 0 ? 0 : 100 * 200 / 63 / Math.SQRT2;
      assert.ok(Math.abs(hz - k * 1e9 / 4096) < 125, JSON.stringify({ k, hz }));
      assert.ok(Math.abs(mv - rms) < 0.1);
      assert.ok(Math.abs(db - (k ? 20 * Math.log10(rms) : -140)) < 0.005);
    }
    console.table(peaks);
    console.log("PASS FFT R21: coherent and fractional bins, DC and dBmV");
  });
}

main().catch(e => { console.error(e); process.exitCode = 1; });
