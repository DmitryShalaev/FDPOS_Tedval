// R21 with a boot module, real guest acquisition loop and control messages.
"use strict";
const fs = require("node:fs");
const path = require("node:path");
const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const { model, inputs, withSimulator, frame, loadPlus } = require("./check-plus-ui.cjs");
const { installDpoBoard, configure, taps } = require("./check-plus-dpo.cjs");
const dir = path.join(__dirname, "../build/t10/module-js");

function readTelemetry({id, size}) {
  const p = panel, c = p.cpu;
  const setup = 0x43f00100, send = 0x40013128, previous = p.hooks.get(send);
  const saved = [c.read(setup),c.read(setup+4)];
  let data;
  c.write(setup, id << 16 | 0x60c1);
  c.write(setup+4, size << 16);
  p.hooks.set(send, cpu => {
    const base = cpu.r[0];
    if (cpu.r[1] !== size || cpu.r[2] !== size) throw Error("Unexpected telemetry length");
    data = Array.from(cpu.u8.subarray(base - RAM, base - RAM + size));
  });
  try { c.run(review.gate.pc_setup,[setup,8]); }
  finally {
    if (previous) p.hooks.set(send,previous);
    else p.hooks.delete(send);
    c.write(setup,saved[0]);
    c.write(setup+4,saved[1]);
  }
  if (!data) throw Error("No telemetry packet");
  return data;
}

function example(name) {
  fs.mkdirSync(dir, {recursive:true});
  const file = path.join(dir,name + ".mod");
  execFileSync(process.env.PYTHON || "python", ["-B",path.join(__dirname,"scope-module.py"),
    "compile",path.join(__dirname,"../modules",name+".json"),"-o",file], {windowsHide:true});
  return Array.from(fs.readFileSync(file));
}

const setup = "60,575 220,204 90,508 889,198 204,573 354,204 889,198 " +
      "987,333 987,258 987,258 987,258 987,333 204,573 535,84 889,198 327,568 752,507 889,198 " +
      "987,258 987,258 987,258 155,18 503,200 888,89 204,573 535,84 889,198";

async function power() {
  const profile={...inputs(), motion:false, moduleBytes:example("power")};
  await withSimulator(false, async page=>{
    await page.goto(model);
    const {worker}=await loadPlus(page,profile);
    await worker.evaluate(installDpoBoard);
    await worker.evaluate(configure);
    await taps(worker,setup);
    for(const sign of [1,-1,0]) {
      await worker.evaluate(sign=>{
        const c=panel.cpu, r=o=>c.read(SYS+o);
        const virtual=(index,raw,rate,n)=>{
          const length=r(0x2b0), pad=(n-length)/2;
          for(let k=0;k<2;k++) {
            const out=raw(k), zero=64*r(0x60+k*192);
            // 952 and every valid central record are even. Only the first
            // bank carries this load. Stronger later banks must not leak in.
            const amp=(k ? (index ? 1400 : sign*252) : 1260);
            for(let j=0;j<n;j++)
              out[j]=zero+((j-pad)%2 ? amp : -amp);
          }
        };
        dpo.start({name:"power",virtual,drop:[],flags:"all"});
      },sign);
      const screen=await worker.evaluate(frame, {capture:true});
      const data=await worker.evaluate(()=>dpo.finish());
      assert.deepEqual(data.pre.on,[1,1]);
      const buf=Buffer.from(await worker.evaluate(readTelemetry,{id:2,size:144}));
      assert.equal(buf[7],sign ? 15 : 7);
      const [u,i]=data.pre.scale.map((s,k)=>s*(k ? Math.abs(sign)*2520 : 1260)/4032e6);
      const expected=[u,i,u*i*sign,sign];
      for(let j=0;j<(sign?4:3);j++)
        assert.ok(Math.abs(buf.readDoubleLE(104+8*j)-expected[j])<1e-10);
      fs.writeFileSync(path.join(dir,"power-"+sign+".png"),Buffer.from(screen.png,"base64"));
    }
    console.log("PASS SCOPE.MOD, paired powers, signs, zero current, first of multiple banks");
  });
}

async function main() {
  const profile = {...inputs(), motion:false, moduleBytes:example("gain")};
  await withSimulator(false, async page => {
    await page.goto(model);
    const { worker } = await loadPlus(page, profile);
    const report = async () => {
      const buf = Buffer.from(await worker.evaluate(readTelemetry,{id:2,size:144}));
      assert.equal(buf.toString("ascii",0,4),"DME1");
      assert.equal(buf[4],1);
      assert.equal(buf[5],4);
      assert.equal(buf.readUInt32LE(8), Buffer.from(profile.moduleBytes).readUInt32LE(608));
      return { flags:buf[6], valid:buf[7], count:buf.readUInt32LE(12), frame:buf.readUInt32LE(16),
        values:[0,1,2,3].map(i=>buf.readDoubleLE(104+8*i)), epoch:buf.readUInt32LE(136) };
    };
    const screen = async name => {
      const result = await worker.evaluate(frame, {capture:true});
      fs.writeFileSync(path.join(dir,name+".png"), Buffer.from(result.png,"base64"));
      return result;
    };
    await worker.evaluate(installDpoBoard);
    await worker.evaluate(configure);
    await taps(worker,setup);
    assert.equal((await report()).count,0);
    for (let i=0; i<2; ++i) {
      await worker.evaluate(() => dpo.start({name:"gain",drop:[3,5],flags:"match",ns:5}));
      const result = await screen("gain"+i);
      const s = await worker.evaluate(() => dpo.finish());
      assert.deepEqual(s.pre.on,[1,1]);
      const row = await report();
      assert.equal(row.frame,result.frames);
      assert.equal(row.valid,15);
      assert.equal(row.count,i+1);
      const [a,b,gain,mean] = row.values;
      assert.ok(a>.8 && b>.8 && Math.abs(20*Math.log10(b/a)-gain)<1e-10);
      assert.ok(Math.abs(gain-mean)<1e-10);
      assert.deepEqual(await report(),row);
      console.log("Module",row);
    }
    await worker.evaluate(()=>panel.setLanguage("en"));
    await taps(worker,"46,26");
    assert.equal((await screen("system-en")).root,6);
    await taps(worker,"874,332 254,22");
    assert.equal((await screen("measure-en")).root,11);
    await taps(worker,"60,457");
    assert.equal((await report()).flags & 1,0);
    await taps(worker,"60,457");
    const previous = await report();
    assert.equal(previous.flags & 1,1);
    await taps(worker,"153,457");
    const cleared = await report();
    assert.equal(cleared.valid,0);
    assert.equal(cleared.count,0);
    assert.equal(cleared.epoch,previous.epoch+1);
    await worker.evaluate(()=>panel.setLanguage("ru"));
    await screen("measure-ru");
    await taps(worker,"807,310 46,26");
    assert.equal((await screen("system-ru")).root,6);
    console.log("PASS SCOPE.MOD, DME1, overlay controls, reset");
  });
  await power();
}

module.exports = {readTelemetry,example};
if (require.main === module) main().catch(error=>{console.error(error);process.exitCode=1;});
