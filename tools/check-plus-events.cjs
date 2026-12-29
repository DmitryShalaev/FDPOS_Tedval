// Diagnostic pulse beyond the LCD window, physical clocks and pinned DSE1 pages.
"use strict";
const path = require("node:path");
const fs = require("node:fs");
const assert = require("node:assert/strict");
const { model, inputs, withSimulator, frame, loadPlus } = require("./check-plus-ui.cjs");
const { installDpoBoard, configure, taps } = require("./check-plus-dpo.cjs");
const { example, readTelemetry } = require("./check-plus-module.cjs");

async function main() {
  const profile = {...inputs(), motion:false, moduleBytes:example("glitch")};
  const dir = path.join(__dirname, "../build/t10/module-js");
  await withSimulator(false, async page => {
    await page.goto(model);
    const { worker } = await loadPlus(page, profile);
    const read = async (id,size) => Buffer.from(await worker.evaluate(readTelemetry, {id,size}));
    const take = async name => {
      const result = await worker.evaluate(frame, {capture:true});
      fs.writeFileSync(path.join(dir,name+".png"), Buffer.from(result.png,"base64"));
      return result;
    };
    const boxes = async () => worker.evaluate(() => {
      const c=panel.cpu, base=review.symbols.cards+16;
      const rect = i => [0,2,4,6].map(k=>c.read(base+i+k,2));
      return {main:rect(0), detail:rect(8), visible:!!(c.read(review.symbols.cardMask,2)&32)};
    });
    const touch = async (side) => {
      const {main,detail,visible} = await boxes();
      const [x,y,w,h] = side==="main"?main:detail;
      if (side!=="main") assert.ok(visible);
      const u = side==="prev"?12:side==="next"?w-13:w/2;
      await taps(worker,(x+u)+","+(y+Math.floor(h/2)));
    };
    const checkView = async (name, index, current=true) => {
      await take(name);
      const {main:[x0,y0],detail:[x,y,w,h],visible}=await boxes();
      assert.ok(visible && w===276 && [90,110].includes(h),name);
      const trace=await read(index<0?4:0x100+index,1072);
      const mark=trace.readUInt16LE(12);
      const lane=h===110?37:27, points=[];
      for(let k=0;k<2;k++) for(let j=0;j<256;j++) {
        const q=trace.readUInt16LE(48+512*k+2*j);
        const lo=trace.readUInt16LE(20+2*k), hi=trace.readUInt16LE(24+2*k);
        const ordinate=Math.round((lane-5)*(q-lo)/(hi-lo));
        points.push([x+10+j,y+22+lane+(lane+3)*k-ordinate,k?0x06ff:0xfee0]);
      }
      const result=await worker.evaluate(({x0,y0,x,y,points})=>{
        const color=(x,y)=>panel.frame[y*W+x];
        const selected=Array.from({length:24},(_,i)=>color(x0+11+9*i,y0+36)===0xfee0);
        const arrows=[9,266].map(dx=>color(x+dx,y+12));
        const mismatches=points.reduce((n,[x,y,q])=>n+Number(color(x,y)!==q),0);
        return {selected,arrows,mismatches};
      },{x0,y0,x,y,points});
      assert.equal(result.mismatches,0,name+": all 512 Q6 codes");
      assert.deepEqual(result.arrows,[0x06ff,0x06ff],name+": both arrows");
      assert.deepEqual(result.selected,Array.from({length:24},(_,i)=>current&&i===mark),name);
    };
    await worker.evaluate(installDpoBoard);
    await worker.evaluate(configure);
    await taps(worker, "60,575 220,204 90,508 889,198 204,573 354,204 889,198 " +
      "987,333 987,258 987,258 987,258 987,333 204,573 535,84 889,198 327,568 752,507 889,198 " +
      "987,258 987,258 987,258 155,18 503,200 888,89 204,573 535,84 889,198");
    let prior;
    for (let i=0; i<3; ++i) {
      const bank = 3, width = [12,25,2][i];
      await worker.evaluate(pulse => dpo.start({name:"event",drop:[3,5],flags:"match",ns:5,pulse}),{bank,width});
      const screen = await take("pulse"+i);
      const data = await worker.evaluate(() => dpo.finish());
      assert.equal(data.pre.physical,475e6);
      if (prior) assert.deepEqual(await read(0x103,1072), prior, "Published page overwritten during USB read");
      const d = await read(3,896);
      assert.equal(d.toString("ascii",0,4),"DSE1");
      assert.equal(d.readUInt32LE(8),screen.frames);
      assert.equal(d.readUInt32LE(20),40);
      assert.equal(Number(d.readBigUInt64LE(24)),475e9);
      assert.equal(d[67],5);
      assert.deepEqual([...d.subarray(68,72)],[24,24,22,bank]);
      assert.equal(d.readUInt32LE(72),0xffffff ^ (1<<3) ^ (1<<5));
      assert.equal(d.readUInt32LE(76),d.readUInt32LE(72));
      assert.equal(d.readUInt32LE(84),+(width<19));
      assert.equal(d.readUInt32LE(88),width*65536);
      assert.equal(d.readUInt32LE(108),i===2?2:1);
      const m = await read(2,144);
      assert.equal(m[7],15);
      assert.equal(m.readDoubleLE(104),22);
      assert.equal(m.readDoubleLE(112),0);
      assert.ok(Math.abs(m.readDoubleLE(120)-width*1e9/475e6)<1e-8);
      assert.equal(m.readDoubleLE(128),+(width<19));
      const saved = await read(4,1072);
      assert.equal(saved.toString("ascii",0,4),"DTR1");
      assert.equal(saved.readUInt32LE(4),d.readUInt32LE(112));
      assert.equal(saved.readUInt32LE(32),(i===2?2:12)*65536);
      assert.equal(saved.readUInt16LE(18),64 | (i===2?32:0));
      prior = await read(0x103,1072);
      assert.equal(prior.readUInt32LE(32),width*65536);
      for (let ch=0; ch<2; ++ch) for (let j=0; j<256; ++j) {
        const x = prior.readUInt16LE(44) + j - 476 - 3*ch;
        const n = ch || x < 120 || x >= 240 ? 32 : width;
        const expected = ((x%120+120)%120<n?24000:8000) + bank + ch*120;
        assert.equal(prior.readUInt16LE(48 + ch*512 + j*2),expected);
      }
      console.log("DSE1 R21", {width, frame:screen.frames, shortestNs:m.readDoubleLE(120)});
      if (i===1) {
        await taps(worker,"987,30");
        await touch("main");
        await checkView("pulse-prior",-1,false);
        await touch("next");
        await checkView("pulse-current-first",0);
        await touch("prev");
        await checkView("pulse-prior-return",-1,false);
        await touch("main");
        assert.ok(!(await boxes()).visible);
        await taps(worker,"987,30");
      }
    }
    await taps(worker,"452,568");
    assert.equal((await take("pulse-acq")).root,16);
    await taps(worker,"149,452");
    assert.equal((await read(3,896))[67],8);
    await take("pulse-armed");
    await taps(worker,"889,198");
    for (const width of [19,12]) {
      await worker.evaluate(pulse => dpo.start({name:"event",drop:[3,5],flags:"match",ns:5,pulse}),
                            {bank:3,width});
      const screen = await take(width===19?"pulse-wait":"pulse-stop");
      await worker.evaluate(() => dpo.finish());
      const h = await read(3,896);
      assert.equal(h[67],width===19 ? 13 : 23);
      assert.equal(h.readUInt32LE(8),screen.frames);
      if(width===19) {
        // The first complete frame has no retained minimum.
        await taps(worker,"987,30");
        await touch("main");
        await checkView("pulse-without-min",0);
        await touch("prev");
        await checkView("pulse-wrap",23);
        await touch("close");
        assert.ok(!(await boxes()).visible);
        await taps(worker,"987,30");
        continue;
      }
      assert.equal(h[124],3);
      assert.equal(h.readUInt32LE(120),12*65536);
      assert.equal(h.readUInt32LE(76) & (1<<3),0);
      assert.deepEqual(await read(4,1072),await read(0x103,1072));
      const next = await take("pulse-frozen");
      assert.equal(screen.frames,next.frames);
      assert.deepEqual(await read(3,896),h);
      const ink = await worker.evaluate(() => {
        function red(x0,y0,w,h) {
          let n=0;
          for(let y=y0; y<y0+h; y++) for(let x=x0; x<x0+w; x++)
            if (panel.frame[y*W+x]===0xf800) n++;
          return n;
        }
        return [red(974,18,30,32),red(488,556,44,18)];
      });
      assert.ok(ink.every(n=>n>20), "stale pause icon or Run status: "+ink);
      const trace = await read(4,1072);
      const [x,y,height,mainX,mainY] = await worker.evaluate(()=>{
        const c=panel.cpu, card=review.symbols.cards+3*8;
        return [0,2,6,-8,-6].map(k=>c.read(card+k,2));
      });
      assert.ok(height===110 || height===90);
      const lane=height===110?37:27;
      const points = [];
      for (let k=0;k<2;k++) for(let j=0;j<256;j++) {
        const code = trace.readUInt16LE(48+512*k+2*j);
        const lo = trace.readUInt16LE(20+2*k), hi = trace.readUInt16LE(24+2*k);
        points.push([x+10+j,y+22+lane+(lane+3)*k-Math.round((lane-5)*(code-lo)/(hi-lo)),k?0x06ff:0xfee0]);
      }
      const errors = () => worker.evaluate(ps => ps.reduce((n,[x,y,color]) =>
        n+Number(panel.frame[y*W+x]!==color),0),points);
      assert.equal(await errors(),0,"preview vs all 512 Q6 codes");
      await taps(worker,(x+115)+","+(y+42));
      assert.ok(await errors()>500,"hide preview");
      await taps(worker,(mainX+86)+","+(mainY+23));
      assert.equal(await errors(),0,"restore preview");
      await touch("prev");
      await checkView("pulse-last",23);
      await touch("next");
      await checkView("pulse-min",-1);
      await touch("next");
      await checkView("pulse-first",0);
      assert.deepEqual(await read(3,896),h);
    }
    await taps(worker,"452,568 352,393");
    const reset = await read(3,896);
    assert.equal(reset.readUInt32LE(20),50);
    assert.equal(reset.readUInt32LE(4),0);
    assert.equal(reset[67],2);
    await taps(worker,"225,393 112,302");
    assert.equal((await read(3,896))[64],0);
    await taps(worker,"264,302");
    assert.equal((await read(3,896))[64],2);
    console.log("PASS FPGA event monitor, paired ADC, DTR1, retention, reset, manual controls");
  });
}

main().catch(error=>{console.error(error);process.exitCode=1;});
