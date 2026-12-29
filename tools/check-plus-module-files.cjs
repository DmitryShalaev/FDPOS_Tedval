// Modal module selector on the guest touch/render path in R21.
// Only FatFs is virtual here. module_files_test.py runs real FatFs on ARM.
"use strict";
const fs = require("node:fs");
const path = require("node:path");
const assert = require("node:assert/strict");
const { model, inputs, withSimulator, frame, loadPlus } = require("./check-plus-ui.cjs");
const { example, readTelemetry } = require("./check-plus-module.cjs");
const { taps } = require("./check-plus-dpo.cjs");
const dir = path.join(__dirname, "../build/t10/module-js");

function installCard(entries) {
  const p = panel, h = p.hooks;
  const state = review.sd = { entries, reads: [], scans: 0 };
  const pathAt = (c, a) => {
    let name = "";
    for (let i=0; i<128; ++i) {
      const code=c.read(a+i,1);
      if (!code) return name;
      name += String.fromCharCode(code);
    }
    throw Error("unterminated SD path");
  };
  let at, dir, file, bytes;
  h.set(0x4005aa2c, c => {
    if (dir || file || pathAt(c,c.r[1])!=="0:/") throw Error("bad opendir");
    ++state.scans;
    at=0;
    dir=c.r[0];
    c.r[0]=0;
  });
  h.set(0x4005ab48, c => {
    if (c.r[0]!==dir) throw Error("bad readdir");
    const a=c.r[1], item=entries[at++];
    if (state.fault) { c.r[0]=1; return; }
    c.write(a+12, item?.attr || 0,1);
    const name=item?.name || "";
    for (let i=0; i<=name.length; ++i) c.write(a+26+i,name.charCodeAt(i)||0,1);
    c.r[0]=0;
  });
  h.set(0x4005ab20, c => {
    if (c.r[0]!==dir) throw Error("bad closedir");
    dir=undefined;
    c.r[0]=0;
  });
  h.set(0x40059b8c, c => {
    if (dir || file || c.r[2]!==1) throw Error("bad mode or concurrent file access");
    const path=pathAt(c,c.r[1]);
    state.reads.push(path);
    bytes=entries.find(item => "/"+item.name===path)?.data;
    if (!bytes) { c.r[0]=4; return; }
    file=c.r[0];
    c.r[0]=0;
  });
  h.set(0x40059f7c, c => {
    if (c.r[0]!==file || c.r[2]!==613) throw Error("bad file read");
    const n=Math.min(bytes.length,613);
    c.u8.set(bytes.slice(0,n),c.offset(c.r[1],n));
    c.write(c.r[3],n);
    c.r[0]=0;
  });
  h.set(0x4005a694, c => {
    if (c.r[0]!==file) throw Error("bad file close");
    file=undefined;
    c.r[0]=0;
  });
}

async function main() {
  const ripple=example("ripple"), pwm=example("pwm"), watch=example("glitch");
  const bad=[...watch];
  bad[608]^=1;
  const crc=data=>Buffer.from(data).readUInt32LE(608);
  const items = [
    {name:"SCOPE.MOD",data:ripple}, {name:"Captures",attr:16}, {name:"Example.txt"},
    {name:"PWM.MOD",data:pwm}, {name:"GLITCH.MOD",data:watch},
    {name:"Broken.mod",data:bad}, {name:"W".repeat(27)+".MOD",data:pwm},
    {name:"W".repeat(28)+".MOD",data:pwm}, {name:"Hidden.MOD",attr:2},
    {name:"test AC voltmeter.Mod",data:ripple}, {name:"PAIR.MOD",data:example("pair")}
  ];
  const profile={...inputs(),motion:false,moduleBytes:ripple};
  await withSimulator(false, async page=>{
    await page.goto(model);
    const {worker}=await loadPlus(page,profile);
    await worker.evaluate(installCard,items);
    // Keep PC mode disabled during all user interactions. Briefly enable
    // the simulated control endpoint only to query the guest report.
    const mirror=on=>worker.evaluate(on=>{
      panel.cpu.write(0x42e68d1f,on ? 5 : 0,1);
      panel.cpu.write(0x400141dc,+on,1);
    },on);
    const report=async()=>{
      await mirror(true);
      try { return Buffer.from(await worker.evaluate(readTelemetry,{id:2,size:144})); }
      finally { await mirror(false); }
    };
    const readNames=()=>worker.evaluate(()=>review.sd.reads);
    const screen=async(name,expected=11)=>{
      const result=await worker.evaluate(frame,{capture:true});
      fs.writeFileSync(path.join(dir,"files-"+name+".png"),Buffer.from(result.png,"base64"));
      assert.equal(result.root,expected,name);
    };
    const tap=words=>taps(worker,words);
    const setLang=lang=>worker.evaluate(lang=>panel.setLanguage(lang),lang);
    const opened=await report();
    assert.equal(opened.readUInt32LE(8),crc(ripple));
    await setLang("ru");
    await tap("254,22");
    await screen("measure");
    await tap("91,411");
    await screen("ru");
    // Measure FONT14 ink, excluding the green active stripe. SCOPE, PWM,
    // GLITCH and both halves of a 31-byte name use the same cap height.
    const ink=await worker.evaluate(()=>[119,172,225,331,354].map(y=>{
      let first=46,last=-1,count=0;
      const height=y<331 ? 46 : 23;
      for (let j=0;j<height;j++) for(let x=25;x<326;x++) {
        if (panel.frame[(j+y)*W+x]!==0xdefb) continue;
        first=Math.min(first,j);
        last=j;
        ++count;
      }
      return [first,last,count];
    }));
    assert.deepEqual(ink.map(row=>row.slice(0,2)),[[18,27],[18,27],[18,27],[6,15],[6,15]]);
    assert.ok(ink.every(([, ,n])=>n>80),"Each line must be readable: "+ink);
    assert.deepEqual(await readNames(),[]);
    await tap("104,193");
    await screen("preview");
    assert.equal((await report()).readUInt32LE(8),crc(ripple));
    await tap("112,298 606,475");
    await screen("crc");
    assert.equal((await report()).readUInt32LE(8),crc(ripple));
    await tap("120,245");
    await screen("acq");
    await worker.evaluate(()=>{
      panel.event(650,472,1);
      panel.event(715,388,3);
      panel.event(650,472,3);
      panel.event(650,472,2);
    });
    await screen("acq-cancelled");
    assert.equal((await report()).readUInt32LE(8),crc(ripple));
    await tap("279,469");
    await screen("next");
    await tap("56,472");
    await setLang("en");
    await screen("en");
    await tap("112,244");
    await screen("acq-en");
    await tap("659,82");
    await screen("cancel");
    assert.equal((await report()).readUInt32LE(8),crc(ripple));
    await setLang("ru");
    await tap("90,412 101,194 638,472");
    await screen("active",5);
    assert.equal((await report()).readUInt32LE(8),crc(pwm));
    await tap("254,22 91,413 416,468");
    await screen("off",5);
    assert.equal((await report())[4],0);
    await worker.evaluate(()=>{review.sd.fault=true;});
    await tap("254,22 91,413");
    await screen("error");
    assert.deepEqual(await readNames(),["/PWM.MOD","/Broken.mod","/GLITCH.MOD","/GLITCH.MOD","/PWM.MOD"]);
    assert.equal(await worker.evaluate(()=>review.sd.scans),6);
    await tap("662,78 877,275 46,26");
    await screen("system",6);
    await worker.evaluate(()=>{
      review.sd.fault=false;
      review.sd.entries.length=4;
    });
    await tap("875,302 254,22 91,413");
    await screen("empty-selection");
    await tap("685,80 820,244");
    await worker.evaluate(()=>{review.sd.entries.length=0;});
    await tap("254,22 85,415");
    await screen("empty");
    await tap("686,78 819,302");
    await worker.evaluate(entries=>{ review.sd.entries.push(...entries); },items.slice(0,5));
    await tap("254,22 90,418 120,144 620,470");
    await screen("again",5);
    await tap("254,22 90,418 125,192");
    await screen("choice");
    await tap("668,77");
    for (const symbols of ["#$&@^~","0O1Iil", "';[]{}"]) {
      await worker.evaluate(entries=>{ review.sd.entries.splice(0,20,...entries); },
        [...symbols].map(c=>({name:"A"+c+"B.MOD",data:pwm})));
      await tap("90,420");
      await screen("glyphs-"+symbols.codePointAt(0));
      const rows=await worker.evaluate(()=>Array.from({length:6},(_,k)=>{
        const start=(119+k*53)*W;
        const pix=panel.frame.slice(start,start+46*W);
        return crc32(new Uint8Array(pix.buffer));
      }));
      assert.equal(new Set(rows).size,6,"different names must be distinguishable");
      await tap("668,78");
    }
    console.log("PASS .MOD file picker, RU/EN, paging, CRC, preview, confirm, off, I/O error, DME1");
  });
}
main().catch(e=>{console.error(e);process.exitCode=1;});
