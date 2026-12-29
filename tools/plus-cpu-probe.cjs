// Compare the two R21 CPU variants with a Cortex-A7 trace. No UI or device.
"use strict";
const vm = require("node:vm");
const fs = require("node:fs");
const path = require("node:path");
const { installPlusCpu } = require("./plus-cpu.cjs");
const { samples, cases, memory } = JSON.parse(fs.readFileSync(0,"utf8"));
const initial = Buffer.from(memory,"hex");
const address = 0x40000000;
function decoder(model, table) {
  const page = fs.readFileSync(path.resolve(__dirname,"../local/simulator",model+".html"),"utf8");
  const context = vm.createContext({});
  function load(head,tail) {
    const start = page.indexOf(head), end = page.indexOf(tail,start);
    if (start < 0 || end < 0) throw new Error("Missing CPU in "+model);
    vm.runInContext(page.slice(start,end+tail.length),context);
  }
  for(const name of ["ArmCore","DisplayCPU"]) load("class "+name+" ","globalThis."+name+"="+name+";");
  if (table) load("DisplayCPU.prototype.vector=function(w)","default:return false;}};");
  vm.runInContext("("+installPlusCpu.toString()+")()",context);
  return new context.DisplayCPU(new DataView(new ArrayBuffer(initial.length)),new Map());
}
function nzcv(n) {
  return {n:!!(n&8),z:!!(n&4),c:!!(n&2),v:!!(n&1)};
}
function flags(c) {
  return (c.n<<3)|(c.z<<2)|(c.c<<1)|+c.v;
}
function geMask(ge) {
  return ((ge&1)?255:0)|((ge&2)?65280:0)|((ge&4)?0xff0000:0)|((ge&8)?0xff000000:0);
}
function run(c, ins, seed) {
  const {reg,lanes,ge,psr,fpscr} = samples[seed];
  c.r.set(reg);
  if(ins.index!=null) c.r[ins.index]=24;
  c.vi.set(lanes);
  c.byteMask = geMask(ge);
  c.at = c.pc = address + ins.offset;
  c.it = 0;
  c.q = false;
  Object.assign(c,nzcv(psr));
  c.vflags = nzcv(fpscr);
  c.fpControl = 0x02000000;
  c.thumb = ins.thumb;
  c.u8.set(initial);
  c.u8.set(Buffer.from(ins.code,"hex"),ins.offset);
  for(let i=0;i<(ins.steps || 1);i++) {
    c.at = c.pc;
    if (c.thumb) c.thumbStep();
    else c.armStep();
  }
  const diff = {};
  if (c.pc !== address+ins.offset+ins.code.length/2) diff.pc = c.pc;
  if (flags(c)!==psr) diff.nzcv = flags(c);
  if (flags(c.vflags)!==fpscr) diff.fpscr = flags(c.vflags);
  if (c.q) diff.q=1;
  if (c.byteMask !== geMask(ge)) diff.geMask = c.byteMask;
  for(let i=0;i<15;i++) if (c.r[i]!==reg[i]) diff["r"+i]=c.r[i];
  for(let i=0;i<64;i++) if (c.vi[i]!==lanes[i]) diff["s"+i]=c.vi[i];
  for(let i=0x1000;i<0x2000;i+=4) if(c.u32[i/4]!==initial.readUInt32LE(i)) diff["m"+i]=c.u32[i/4];
  return diff;
}
const results = {};
for(const [model,table] of [["FDPOS_Tedval",true],["DPOS350P-JS-0.7.23-R21",false]]) {
  const c=decoder(model,table), failures=[];
  for(const [index,ins] of cases.entries()) {
    for(const [seed,expected] of ins.results.entries()) {
      try {
        const d=run(c,ins,seed+ins.first);
        if (Object.keys(d).length!==Object.keys(expected).length ||
            Object.keys(d).some(k=>d[k]!==expected[k])) failures.push([index,seed,d]);
      } catch(e) { failures.push([index,seed,e.message]); }
    }
  }
  results[model] = failures;
}
process.stdout.write(JSON.stringify(results));
