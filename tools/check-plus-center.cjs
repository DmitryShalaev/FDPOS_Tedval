// The white dot, 10x probes, X/Y cursor LCD and overlapping cards in R21.
"use strict";
const path = require("node:path");
const fs = require("node:fs");
const assert = require("node:assert/strict");
const { model, inputs, withSimulator, frame, loadPlus } = require("./check-plus-ui.cjs");
const { installDpoBoard, configure, taps } = require("./check-plus-dpo.cjs");
const dir = path.join(__dirname, "../build/t10/center");

async function boot(page) {
  await page.goto(model);
  const { worker } = await loadPlus(page, { ...inputs(), motion:false });
  return worker;
}

async function shot(worker, name) {
  const view = await worker.evaluate(frame, {capture:true});
  assert.equal(view.root, 5);
  fs.writeFileSync(path.join(dir,name+".png"), Buffer.from(view.png,"base64"));
  return view;
}

async function center(worker) {
  await worker.evaluate(installDpoBoard);
  await worker.evaluate(configure);
  await worker.evaluate(() => {
    dpo.start({name:"center", drop:[], flags:"match",
      virtual(i, raw, rate, count) {
        for (let k=0;k<2;k++) {
          const row = raw(k), zero = panel.cpu.read(SYS+0x60+192*k);
          for (let j=0;j<count;j++) {
            // Different DC offsets, 25% / 75% duty and the same Vpp.
            const high = ((j+12000-count/2)%3000) < (k ? 2250 : 750);
            row[j] = (zero + (k ? (high?20:-140) : (high?150:-10)))*64;
          }
        }
      }
    });
  });
  const position = () => worker.evaluate(() => {
    const read = (o,n=4)=>panel.cpu.read(SYS+o,n);
    return [read(0x60)|0,read(0x120)|0,read(0x27e,2),read(0x3c,1)];
  });
  async function dot() {
    // A real short contact lasts 60 ms even if the host takes several
    // seconds to paint the intervening RF frame at full detail.
    await worker.evaluate(() => {
      const c=panel.cpu, clock=0x42e68cd8, start=c.read(clock);
      panel.event(987,184,1);
      c.write(clock, (start+60)>>>0);
      panel.event(987,184,2);
    });
  }
  assert.equal((await shot(worker,"initial")).edges, 15);
  assert.deepEqual(await position(),[251,251,251,0]);
  await dot();
  await shot(worker,"run");
  assert.deepEqual(await position(),[181,311,181,0]);
  await taps(worker,"987,34");
  await shot(worker,"stop");
  await worker.evaluate(()=>{dpo.finish();});
  assert.deepEqual(await position(),[181,311,181,1]);
  await worker.evaluate(frame,{x:59,y:369,dest:[80,465],hold:38});
  await shot(worker,"offset");
  assert.deepEqual(await position(),[85,311,85,1]);
  for (const name of ["reset","repeat"]) {
    await dot();
    await shot(worker,name);
    assert.deepEqual(await position(),[181,311,181,1]);
  }
  console.log("R21: unequal duty, 50% signal centres in RUN and STOP, trigger and repeat OK");
}

async function cursors(worker) {
  // LCD settings from the T10 hardware capture that hid CH1 and V1.
  await worker.evaluate(()=>applySettings(panel,{
    channels:[{route:"ext",wave:0,hz:130000000,vpp:.05,offset:.006,duty:50,phase:0},
              {route:"ext",wave:0,hz:130000000,vpp:.022,offset:0,duty:50,phase:45}],
    cutoff:100000,filterType:"rc",q:1
  }));
  await taps(worker,"561,16 335,578 754,505 63,578 224,203 63,578 199,578 362,203 199,578");
  for (const k of [1,0]) {
    const [current,ix] = await worker.evaluate(k=>[panel.cpu.read(SYS+0x664,1),
      panel.cpu.read(SYS+0x41+196*k,1)],k);
    const d = 8-k-ix;
    assert.ok(Math.abs(d)<=6);
    if (current!==k) await taps(worker,"987,334");
    if (d) await taps(worker,Array(Math.abs(d)).fill(d>0?"987,259":"987,407").join(" "));
  }
  await taps(worker,"465,578 188,302 465,578");
  const config = () => worker.evaluate(()=>{
    const r=(o,n=4)=>panel.cpu.read(SYS+o,n);
    return [r(0x802,1),r(0x803,1),r(0x50),r(0x110),r(0x590),r(0x3c,1)];
  });
  assert.deepEqual(await config(),[0,1,500000,1000000,5000,0]);
  await shot(worker,"live-y");
  await taps(worker,"987,34");
  function column(copy) {
    const pixels = new Uint16Array(145*429);
    for(let i=0;i<429;i++) {
      const row=(49+i)*W+1;
      pixels.set(panel.frame.subarray(row,row+145),i*145);
    }
    if (copy) {
      review.column = pixels;
      return pixels.reduce((n,v)=>n+(v===0xffff),0);
    }
    return pixels.reduce((n,v,i)=>n+(v!==review.column[i]),0);
  }
  for(const [name,x,y,key] of [["y",0,1],["xy",1,1,"474,23"],["x",1,0,"562,19"]]) {
    if (key) await taps(worker,key);
    assert.deepEqual(await config(),[x,y,500000,1000000,5000,1]);
    const toggle = "254,22 612,80 697,80 612,310 697,310 830,281";
    const view=await shot(worker,name);
    assert.equal(view.edges&15,15);
    const white=await worker.evaluate(column,true);
    assert.ok(white>45,[name,white]);
    await taps(worker,toggle);
    const plain=await shot(worker,name+"-plain");
    assert.equal(plain.edges&15,0);
    assert.equal(await worker.evaluate(column,false),0,name+" cursor column");
    await taps(worker,toggle);
    assert.equal((await worker.evaluate(frame,{})).edges&15,15);
    assert.equal(await worker.evaluate(column,false),0,name+" after restore");
    console.log("R21",name,white,"white pixels, 62205/62205 cursor pixels identical");
  }
}

fs.mkdirSync(dir,{recursive:true});
withSimulator(false, async page=>{
  await center(await boot(page));
  await cursors(await boot(page));
}).catch(error=>{console.error(error);process.exitCode=1;});
