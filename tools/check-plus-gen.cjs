// Run the actual T10 generator limits and DAC table in DPOS350P-JS R21.
"use strict";
const assert = require("node:assert/strict");
const { inputs, model, withSimulator, loadPlus } = require("./check-plus-ui.cjs");

async function main() {
  await withSimulator(false, async page => {
    await page.goto(model);
    const { worker } = await loadPlus(page, inputs());
    const rows = await worker.evaluate(() => {
      const cpu = panel.cpu, g = 0x42e42880, p = 0x42e4093a;
      const data = [];
      for (let k = 0; k < 15; k++) {
        for (const [hz, amp] of [[1000, 1000], [50000000, 1000], [1000, 0]]) {
          cpu.write(g - 2, k, 1);
          cpu.write(g, hz);
          cpu.write(g + 4, amp);
          cpu.write(g + 8, 0);
          cpu.write(g + 12, 500);
          cpu.write(g - 4, 10, 2);
          for (let i = 0; i < 10; i++) cpu.write(0x42e418da + 2*i, i, 2);
          for (const pc of [0x4004cf34, 0x4004d1b4, 0x4004d880]) cpu.run(pc);
          const n = cpu.read(g - 6, 2);
          const v = Array.from({ length: Math.min(2000, n) }, (_, i) => cpu.read(p + i*2, 2));
          const sine = k ? 0 : Math.max(...v.map((x, i) =>
            Math.abs(x - (8192 + (amp ? 8000 : 0) * Math.sin(2*Math.PI*i/n + (n === 2 ? Math.PI/2 : 0))))));
          data.push({ k, hz, amp, f: cpu.read(g), n, low: Math.min(...v), high: Math.max(...v), sine });
        }
      }
      return data;
    });
    for (const r of rows) {
      const { k, hz, amp, f, n, low, high, sine } = r;
      const limit = [50, 10, 5, 5, 5, 5, 10, 10, 3, 5, 3, 5, 5, 5, 3][k];
      assert.equal(f, Math.min(hz, limit * 1e6));
      assert.ok(n >= 2 && n <= 2000 && n*f <= 125e6);
      if (amp && k !== 13) {
        assert.equal(low, 192, JSON.stringify(r));
        assert.ok(high <= 16192 && high >= 16184, JSON.stringify(r));
        assert.ok(sine < 0.501, JSON.stringify(r));
      } else {
        assert.equal(low, 8192);
        assert.equal(high, low);
      }
    }
    console.log("PASS GEN R21", rows.length, "DAC tables, all waveforms, limits and neutral outputs.");
    const clocks = await worker.evaluate(() => {
      const cpu=panel.cpu, regs=cpu.ms5351, plans=[];
      const ratio=a=>{
        const x=(regs[a+2]&3)*65536+regs[a+3]*256+regs[a+4];
        const y=(regs[a+5]&15)*65536+regs[a+6]*256+regs[a+7];
        const z=(regs[a+5]>>4)*65536+regs[a]*256+regs[a+1];
        return 4+(x+y/z)/128;
      };
      for (const ch of [0,1]) for (const hz of [2605,4000,16000,94973751,95000000,
        112500000,120000000,125000000,150000000,150000001,199991143,200000000]) {
        cpu.run(ch?0x4005f38c:0x4005f1f0,[hz]);
        const post=2**(regs[44+ch*8]>>4);
        const actual=25e6*ratio(26+ch*8)/ratio(42+ch*8)/post;
        plans.push([hz,actual,cpu.read(0x4005f538+4*ch)]);
      }
      return plans;
    });
    for (const [hz,actual,requested] of clocks) {
      assert.equal(hz,requested);
      assert.ok(Math.abs(actual/hz-1)<3.4e-8,JSON.stringify({hz,actual}));
    }
    console.log("PASS GEN R21",clocks.length,"clock requests from the guest register bytes.");
  });
}
main().catch(e => { console.error(e); process.exitCode = 1; });
