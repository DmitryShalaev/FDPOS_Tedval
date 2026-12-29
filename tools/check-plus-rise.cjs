// End-to-end T10 comparison of threshold crossings, GT911 and the R21 LCD.
"use strict";
const path = require("node:path");
const fs = require("node:fs");
const assert = require("node:assert/strict");
const { model, inputs, withSimulator, frame, loadPlus } = require("./check-plus-ui.cjs");
const { installDpoBoard, configure, taps } = require("./check-plus-dpo.cjs");

function stimulus(name) {
  dpo.start({name, drop:[], flags:"match",
    virtual(i, raw, rate, count) {
      for (let k=0;k<2;k++) {
        const row = raw(k), rise = k ? 80 : 160, fall = k ? 400 : 320;
        for (let j=0;j<count;j++) {
          const t = (j-count/2+rise/2+47500)%4750;
          let v = Math.max(0, Math.min(1, t/rise, (2250+fall-t)/fall));
          if (name==="sparse") v = +(v>=.5);
          const code = k ? 6000 + Math.round(12000*v) : 8000 + Math.round(16000*v);
          row[j] = name==="overshoot" && t===810 ? code+5800 : code;
        }
      }
    }
  });
}

function results() {
  const c = panel.cpu, s = review.symbols;
  const left=c.read(s.cards+8,2), n=c.read(s.cards+10,2), f=c.read(s.rfFocus);
  const channels = [0,1].map(k=>{
    const a=s.rfCache+96*k;
    const data = 0x42ac7cf4+402000*k+2*c.read(SYS+0x2c4);
    const rise=k?80:160, fall=k?400:320, low=k?6000:8000, span=k?12000:16000;
    // Independent local projection on the committed Q6 samples. The
    // stock smooth filter can move the 10% point of a short ramp.
    const crossings=(c.read(s.rfOptions)&16?[2,8,2,8]:[1,9,1,9]).map((part,i)=>{
      const down=i>1, w=down?fall:rise;
      const expected=2376-rise/2+(down?2250:0)+part*w/10;
      const level=low+(down?10-part:part)*span/10;
      for (let t=expected-2;t<=expected+1;t++) {
        const x=c.read(data+2*t,2), y=c.read(data+2*t+2,2);
        if ((down?x>y:x<y) && (x-level)*(y-level)<=0)
          return t+(level-x)/(y-x);
      }
      return null;
    });
    return {
      crossings,
      status:[16,20].map(o=>c.read(a+o)),
      refs:[24,28].map(o=>c.read(a+o)),
      ns:[0,8].map(o=>c.m.getFloat64(a+o-RAM,true)),
      interval:[32,40,48,56].map(o=>c.m.getFloat64(a+o-RAM,true)),
      n:c.read(a+72), frame:c.read(a+64)
    };
  });
  const points = [];
  if (f) {
    for (let y=n+28;y<n+105;y++) for (let x=left+15;x<=left+235;x++)
      if (panel.frame[y*W+x]===65535) points.push([x-left,y-n-28]);
  }
  const grid=crc32(new Uint8Array(panel.frame.buffer,panel.frame.byteOffset+W*270*2,W*244*2));
  return {channels,points,grid,stop:c.read(SYS+0x3c,1),bottom:n,focus:f,boxes:c.read(s.rfBoxes)};
}

async function main() {
  const dir=path.join(__dirname,"../build/t10/rise-js");
  fs.mkdirSync(dir,{recursive:true});
  await withSimulator(false, async page=>{
    await page.goto(model);
    const {worker}=await loadPlus(page,{...inputs(),motion:false});
    const take=async (name,root=5)=>{
      const screen=await worker.evaluate(frame,{capture:true});
      fs.writeFileSync(path.join(dir,name+".png"),Buffer.from(screen.png,"base64"));
      assert.equal(screen.root,root);
      return {...await worker.evaluate(results),edges:screen.edges,frame:screen.frames};
    };
    const tapsHere=keys=>taps(worker,keys);
    const run=async name=>{
      await worker.evaluate(stimulus,name);
      const data=await take(name);
      if (name!=="overshoot") await worker.evaluate(()=>{ dpo.finish(); });
      console.log(name, data.channels);
      return data;
    };
    let frozenGrid;
    const check=(data,part,focus=0)=>{
      if (data.stop) {
        frozenGrid ??= data.grid;
        assert.equal(data.grid,frozenGrid,"lower 244 rows changed during STOP");
      }
      assert.equal(data.focus,focus);
      assert.equal(data.boxes,15);
      for (const [k,ch] of data.channels.entries()) {
        assert.equal(ch.frame,data.frame);
        assert.deepEqual(ch.status,[1,1]);
        assert.deepEqual(ch.refs,k?[6000,18000]:[8000,24000]);
        const widths=k?[80,400]:[160,320];
        for (let d=0;d<2;d++) {
          const target=widths[d]*part;
          const begin=ch.crossings[2*d], end=ch.crossings[2*d+1];
          assert.ok(begin!==null && end!==null,JSON.stringify(ch));
          assert.ok(Math.abs(end-begin-target)<.02);
          assert.ok(Math.abs(ch.ns[d]*.475-(end-begin))<1e-8);
          assert.ok(Math.abs(ch.interval[2*d]-begin)<1e-8 && Math.abs(ch.interval[2*d+1]-end)<1e-8);
        }
      }
      if (!focus) return;
      assert.equal(data.points.length,50);
      for (let j=0;j<2;j++) {
        const off=part===.8?5:11;
        const h=j===(focus-1)%2?65-off:11+off;
        assert.ok(data.points.some(([x,y])=>x===70+110*j&&y===h));
      }
    };
    await worker.evaluate(installDpoBoard);
    await worker.evaluate(configure);
    await tapsHere("254,22");
    assert.equal((await take("menu",11)).edges,15);
    // Neither former PWM key may change a measurement or close the menu.
    const menuState=()=>worker.evaluate(()=>{
      const read=(base,n)=>Array.from({length:n},(_,i)=>panel.cpu.read(base+i,1));
      return [read(SYS+0x880,48),read(0x40052cb8,36),read(SYS+0x800,2)];
    });
    const before=await menuState();
    for (const point of ["527,80","527,310"]) {
      await tapsHere(point);
      assert.deepEqual(await menuState(),before);
    }
    assert.equal((await take("header",11)).edges,15);
    await tapsHere("612,80 697,310");
    assert.equal((await take("selection",11)).edges,6);
    await tapsHere("612,80 697,310 830,281");
    const fast = await run("sparse");
    for (const ch of fast.channels) assert.deepEqual(ch.status,[2,2]);
    const a = await run("overshoot");
    check(a,.8);
    await tapsHere("988,33");
    const b = await take("stopped");
    // The press before STOP still acquires a final frame. Keep the
    // modelled ADC connected throughout the native run/stop action.
    await worker.evaluate(()=>{ dpo.finish(); });
    assert.equal(b.stop,1);
    check(b,.8);
    await tapsHere("109,84");
    check(await take("rise"),.8,1);
    await tapsHere("203,107");
    check(await take("fall"),.8,4);
    await tapsHere("211,154");
    check(await take("dismissed"),.8);
    await tapsHere("254,22 150,167");
    assert.equal((await take("menu-20",11)).edges,31);
    await tapsHere("830,281 203,84");
    const other=await take("20-80");
    assert.equal(other.frame,b.frame);
    check(other,.6,2);
    await tapsHere("988,33");
    const live=await take("run");
    assert.equal(live.stop,0);
    assert.equal(live.focus,0);
    console.log("PASS T10 rise and fall, independent taps, both threshold ranges, STOP detail, RGB565");
  });
}
main().catch(e=>{console.error(e);process.exitCode=1;});
