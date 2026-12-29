// Real CH2/CH1 touch events, paired FPGA captures and RGB565 on offline R21.
"use strict";
const path = require("node:path");
const fs = require("node:fs");
const assert = require("node:assert/strict");
const { model, inputs, withSimulator, frame, loadPlus } = require("./check-plus-ui.cjs");
const { installDpoBoard, configure, taps } = require("./check-plus-dpo.cjs");
const { example, readTelemetry } = require("./check-plus-module.cjs");
const key = "104,296";

function stimulus(name) {
  // 100 kHz at the stock dual-input clock. The forced case deliberately
  // presents different phases on S1 (unlatched) and subsequent segments.
  const english = ["lead", "quiet", "forced"].includes(name);
  panel.cpu.write(SYS+0x7ac, english ? 1 : 3, 1);
  dpo.start({name, drop:name === "forced" ? [0,3] : [], flags:"match",
    virtual(i, raw, rate, count) {
      for (let k=0;k<2;k++) {
        const row = raw(k);
        const period = name === "short" ? 13800 : name === "sparse" ? 8 :
          name === "drift" && k ? 5150 : 4750;
        const lag = name === "lead" || (i && name === "forced") ? -.125 : 1/6;
        for (let j=0;j<count;j++) {
          const angle = 2*Math.PI*((j-count/2)/period - k*lag);
          let code = Math.round((k ? 11000 : 16000) + (k ? 4000 : 8000)*Math.sin(angle));
          if (k && name === "clip" && j === count/2) code = 0;
          if (k && name === "quiet") code = 12004;
          row[j] = code;
        }
      }
    }
  });
}

function collect() {
  const event = dpo.finish(), c=panel.cpu, base=review.symbols.compare;
  let warning=0, title=0;
  const values = [0,0,0];
  const card=review.symbols.cards+5*8;
  const left=c.read(card,2), top=c.read(card+2,2);
  for (let y=top;y<top+50;y++) for (let x=left;x<left+354;x++) {
    const ink = panel.frame[y*W+x];
    if (ink === 0x06ff) title++;
    if (ink === 0xfaa6) warning++;
    if (ink === 0xdefb) values[Math.floor((x-left)/118)]++;
  }
  return {left, top, warning, title, values, rate:event.pre.physical, scale:event.pre.scale,
    active:c.read(0x43be1000), frame:c.read(base+80), status:c.read(base+84),
    readings:[88,96,104].map(o=>c.m.getFloat64(base+o-RAM,true))};
}

async function main() {
  const profile = {...inputs(), motion:false, moduleBytes:example("glitch")};
  const dir = path.join(__dirname, "../build/t10/compare-js");
  fs.mkdirSync(dir,{recursive:true});
  await withSimulator(false, async page => {
    await page.goto(model);
    const { worker } = await loadPlus(page, profile);
    const take = async name => {
      const screen = await worker.evaluate(frame, {capture:true});
      fs.writeFileSync(path.join(dir,name+".png"), Buffer.from(screen.png,"base64"));
      return screen;
    };
    const mask = () => worker.evaluate(() => panel.cpu.read(0x43be1000));
    const read = async (id,size) => Buffer.from(await worker.evaluate(readTelemetry, {id,size}));
    await worker.evaluate(installDpoBoard);
    await worker.evaluate(configure);
    const initial = await mask();
    assert.equal(initial & 7,3);
    await taps(worker,"254,22");
    assert.equal((await take("menu")).root,11);
    await taps(worker,key);
    assert.equal(await mask(),initial | 4);

    const cases = {sine:8,lead:8,drift:5,clip:1,quiet:2,short:3,sparse:4,forced:8};
    for (const [name,status] of Object.entries(cases)) {
      await worker.evaluate(stimulus,name);
      const screen = await take(name);
      const data = await worker.evaluate(collect);
      assert.equal(screen.root,5);
      assert.equal(data.active,initial | 4);
      assert.equal(data.frame,screen.frames);
      assert.equal(data.status,status,name);
      assert.equal(data.left+177,475,name+" graticule centre");
      assert.equal(data.rate,475e6);
      assert.equal(data.scale[0],data.scale[1]);
      assert.ok(data.title >= 160);
      if (status === 8) {
        const [db, ns, phase] = data.readings;
        const lag = name === "lead" ? -.125 : 1/6;
        assert.ok(Math.abs(db+20*Math.log10(2)) < .001);
        // The -1/8-cycle edge falls between integer Q6 values -1 and +4
        // at offsets -594 and -593. The positive edge straddles -4 and +2.
        const samples = lag < 0 ? -594+1/5 : 791+2/3;
        assert.ok(Math.abs(ns-samples*1e9/data.rate) < .0001, name+" delay");
        assert.ok(Math.abs(phase+360*lag) < .01);
        assert.ok(data.values.every(n=>n>80) && !data.warning, name+" LCD values");
      } else {
        assert.ok(data.warning>100 && !data.values.some(Boolean), name+" LCD warning");
      }
      const d = await read(3,896), m = await read(2,144);
      assert.equal(d.readUInt32LE(8),screen.frames);
      assert.equal(m.readUInt32LE(16),screen.frames);
      if (name === "forced") assert.equal(d.readUInt32LE(72)&1,0);
      console.log("CH2/CH1 R21",name,screen.frames,status===8 ? data.readings : "warning");
    }
    // The compact meter must leave the signal panels alive and unobscured.
    await taps(worker,"254,22 104,81");
    await worker.evaluate(stimulus,"sine");
    const overlay = await take("together");
    const pair = await worker.evaluate(collect);
    assert.equal(overlay.mode,1);
    assert.equal(pair.frame,overlay.frames);
    assert.equal(pair.left+177,475,"graticule centre with compact meter");
    assert.equal(pair.status,8);
    assert.ok(pair.values.every(n=>n>80));
    assert.equal((await read(3,896)).readUInt32LE(8),overlay.frames);
    assert.equal((await read(2,144)).readUInt32LE(16),overlay.frames);
    const [x,y,w,areas] = await worker.evaluate(()=>{
      const c=panel.cpu,s=review.symbols, areas=[];
      for (let id=2;id<=7;id++) if(c.read(s.cardMask,1)&1<<id)
        areas.push([0,2,4,6].map(k=>c.read(s.cards+(id-2)*8+k,2)));
      return [c.read(s.xwin),c.read(s.ywin),288-c.read(s.winTrim),areas];
    });
    const h=w===288?163:154;
    assert.ok(x>=1 && x+w<=950 && y>=49 && y+h<=550);
    for (const [l,t,width,height] of areas)
      assert.ok(x+w<=l||x>=l+width||y+h<=t||y>=t+height,"meter overlaps another readout");
    await taps(worker,"254,22 104,81");
    assert.equal((await take("grid")).mode,0);
    await taps(worker,"254,22");
    assert.equal((await take("enabled")).root,11);
    await taps(worker,key);
    assert.equal(await mask(),initial);
  });
}
main().catch(e=>{ console.error(e); process.exitCode = 1; });
