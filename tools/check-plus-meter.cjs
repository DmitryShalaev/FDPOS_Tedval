// R21 runs the fast meter from the T10 image on calibrated Q6 inputs.
// All clocks and sample arrays are virtual. No physical USB or ADC.
"use strict";
const assert = require("node:assert/strict");
const { inputs, model, withSimulator, loadPlus } = require("./check-plus-ui.cjs");

async function main() {
  await withSimulator(false, async page => {
    await page.goto(model);
    const { worker } = await loadPlus(page, inputs());
    const rows = await worker.evaluate(() => {
      const c = panel.cpu, sys = 0x40544e68, v = new DataView(c.u8.buffer);
      const f64 = a => v.getFloat64(a - 0x40000000, true);
      c.write(0x430606dc,2);
      c.write(0x430606f8,0);
      c.write(sys+0x20,63,2);
      c.write(sys+0x28,0,1);
      c.write(sys+0x3c,0,1);
      c.write(sys+0x550,3,2);
      const fs = 475000000, rows = [];
      c.write(sys+0x530,fs*1000>>>0);
      c.write(sys+0x534,Math.floor(fs*1000/2**32));
      for (const k of [0,1]) {
        c.write(sys+0x3e+196*k,1,1);
        c.write(sys+0xe0+192*k,32);
        c.write(sys+0x50+192*k,1000000);
        c.write(sys+0x54+192*k,0);
        c.write(sys+0x60+192*k,251);
        c.write(sys+0x1bc+168*k,6);
        c.write(sys+0x1c0+168*k,64);
        const record = 0x43060700 + 128*k;
        function run(n, offset, sample, type) {
          c.write(sys+0x454,n);
          c.write(sys+0x2c4,offset);
          const data = 0x42ac7cf4+402000*k+2*offset;
          for (let i=0; i<n; i++) c.write(data+2*i,sample(i),2);
          c.run(0x4305f871,[k]);
          const state = c.read(record+121,1), hz = f64(0x43060808+8*k);
          const [dc,rms,ac,vpp] = [32,40,48,56].map(i=>f64(record+i));
          rows.push({k,n,offset,type,state,hz,dc,rms,ac,vpp});
        }
        for(const offset of [0,1]) {
          for(const n of [2,3,8,9,10,15,16,17,47504])
            run(n,offset,()=>31000,"constant");
          for(const inverted of [0,1])
            run(4190,offset,i=>16064+4032*(((i+7)%100 < (Math.floor((i+7)/100)%2 ? 20 : 80))^inverted),"pwm");
          for(const phase of [0,.3,.6])
            run(320,offset,i=>16064+Math.round(4032*Math.sin(2*Math.PI*(i/37.39+phase))),"sine");
          run(17,offset,i=>i===16 ? 31936 : 12345,"clipped");
        }
      }
      return rows;
    });
    function near(value, expected, tolerance, row) {
      assert.ok(Math.abs(value-expected)<=tolerance, JSON.stringify(row));
    }
    for (const r of rows) {
      assert.equal(r.state, r.type==="clipped" ? 4 : 1, JSON.stringify(r));
      if(r.type==="clipped") continue;
      if(r.type==="constant") {
        near(r.dc,(31000-16064)/4032,1e-14,r);
        assert.equal(r.dc,r.rms);
        assert.deepEqual([r.hz,r.ac,r.vpp],[0,0,0]);
      } else if(r.type==="pwm") {
        near(r.hz,4750000,1e-7,r);
        near(r.dc,.5,1e-14,r);
        near(r.rms,Math.SQRT1_2,1e-14,r);
        near(r.ac,.5,1e-14,r);
        near(r.vpp,1,1e-14,r);
      } else {
        near(r.hz*37.39/475e6,1,2e-5,r);
        near(r.dc,0,.0001,r);
        near(r.rms,Math.SQRT1_2,.00005,r);
        near(r.ac,Math.SQRT1_2,.00005,r);
      }
    }
    console.log("PASS R21",rows.length,"Q6 meter cases, unaligned tails, full length, stable edges and fractional cycles");
  });
}
main().catch(e=>{ console.error(e); process.exitCode = 1; });
