// Exercise replay independently of USB and the virtual machine's register map.
import assert from "node:assert/strict";
import { test } from "node:test";
import { inflateSync } from "node:zlib";
import { deepExample } from "../web/fpga-deep-demo.mjs";
import { decodeArchive } from "../web/fpga-data.mjs";
import { compileModule, templates } from "../web/module-editor.mjs";
import { prepareReplay, replayModule } from "../web/module-replay.mjs";

const source=(...expressions)=>({name:"TEST S1",outputs:expressions.map((expr,i)=>({label:"R"+i,expr}))});
const compile=object=>compileModule(JSON.stringify(object));
const demo=()=>decodeArchive(Uint8Array.from(inflateSync(Buffer.from(deepExample,"base64"))).buffer);
const close=(actual,expected)=>assert.ok(Number.isFinite(actual) &&
  Math.abs(actual-expected)<=Math.max(1e-14,1e-12*Math.abs(expected)), actual+" vs "+expected);

test("S1 replay matches the ARM event module and keeps the selected minimum separate",()=>{
  const capture=demo(), s=prepareReplay(capture);
  assert.notEqual(capture.h.best,0);
  assert.equal(s.synthetic,true);
  assert.deepEqual([s.frame,s.data.raw_samples,s.data.raw_latched],[127,952,1]);
  assert.deepEqual([s.data.requested,s.data.captured,s.data.accepted,s.data.segments],[24,24,20,20]);
  assert.deepEqual([s.event.latched,s.event.rejected,s.event.forced,s.event.clipped],[21,1,3,1]);
  const p=compile(templates.glitch);
  const r=replayModule(p,s);
  assert.ok(r.same && r.eventMatch && r.rows.every(row=>row.match===true));
  assert.deepEqual(r.rows.map(row=>row.actual),[21,1,12*1e9/475e6,1]);
  assert.equal(replayModule(p,{...s,frame:128}).same,false);
  assert.equal(replayModule(p,{...s,mod:{...s.mod,active:false}}).same,false);
  const stale=replayModule(p,{...s,active:false});
  assert.ok(!stale.eventMatch && !stale.same && stale.rows.every(row=>row.unsupported));
  for (const change of [{watch:"ch2"},{threshold_ns:20}]) {
    const edited=replayModule(compile({...templates.glitch,...change}),s);
    assert.ok(!edited.eventMatch && !edited.same && edited.rows.every(row=>row.unsupported));
  }
  for(const value of [null,2]) {
    const rows=s.mod.rows.map((r,j)=>j===1 ? {...r,value} : r);
    const changed=replayModule(p,{...s,mod:{...s.mod,rows}});
    assert.deepEqual(changed.rows.map(row=>row.match),[true,false,true,true]);
  }
});

test("inconsistent DME1 descriptions cannot silently disable comparison",()=>{
  const s=prepareReplay(demo()), p=compile(templates.glitch);
  const [first,...rest]=s.mod.rows;
  for (const change of [{name:"OTHER"},{rows:rest},
    ...[{label:"ALT"},{unit:"xyz"},{digits:first.digits+1}].map(m=>({rows:[{...first,...m},...rest]}))]) {
    const mod={...s.mod,...change};
    assert.throws(()=>replayModule(p,{...s,mod}),/Расхождение DME1/);
    assert.equal(replayModule(p,{...s,mod:{...mod,updates:0}}).same,false);
    assert.equal(replayModule(p,{...s,mod:{...mod,crc:mod.crc^1}}).same,false);
  }
});

test("unknown stock readings cannot become false zeroes through valid or out1",()=>{
  const s=prepareReplay(demo());
  const p=compile(source("valid(dc1)","choose(out1,dc1,0)","mean(raw_dc1)","out3+1"));
  const r=replayModule(p,s);
  assert.deepEqual(r.missing,["dc1"]);
  assert.deepEqual(r.rows.map(row=>row.unsupported),[true,true,false,false]);
  assert.deepEqual(r.rows.map(row=>row.stateful),[false,false,true,true]);
  assert.equal(r.rows[0].actual,null);
  close(r.rows[2].actual,s.data.raw_dc1);
  close(r.rows[3].actual,s.data.raw_dc1+1);
  assert.deepEqual(replayModule(p,s),r);
  const full=compile(source("samples","raw_samples","window_us","segments"));
  const meta=replayModule(full,s);
  assert.deepEqual(meta.missing,["samples","window_us"]);
  assert.deepEqual(meta.rows.map(row=>row.actual),[null,952,null,20]);
});

test("raw moments use simultaneous samples including a forced or constant first bank",()=>{
  const c=demo(), first=c.traces[0];
  const n=c.h.samples;
  c.h.scale=[1000000,500000];
  c.h.zero=[100,180];
  c.h.accepted=0;
  first.latched=false;
  first.full.channels=[0,1].map(k=>Uint16Array.from({length:n},(_,i)=>
    (k ? 180+63*(i%2 ? -2 : 2) : 100+63*(i%2 ? 3 : 1))*64));
  first.lo=first.full.channels.map(row=>Math.min(...row));
  first.hi=first.full.channels.map(row=>Math.max(...row));
  const {data:v}=prepareReplay(c);
  assert.deepEqual([v.raw_latched,v.segments],[0,c.h.captured]);
  for (const [key,x] of Object.entries({dc1:2,ac1:1,rms1:Math.sqrt(5),min1:1,max1:3,
    dc2:0,ac2:1,rms2:1,product:-1,cov:-1,corr:-1})) close(v["raw_"+key],x);
  first.full.channels[1].fill(180*64);
  first.lo[1]=first.hi[1]=180*64;
  const dc=prepareReplay(c).data;
  assert.equal(dc.raw_corr,null);
  assert.equal(dc.raw_product,0);
  for (const disabled of [false,true]) {
    first.clip[1]=!disabled;
    if (disabled) first.full.channels[1]=null;
    const s=prepareReplay(c);
    const check=compile(source("valid(raw_dc2)","raw_corr","valid(raw_product)","raw_dc1"));
    assert.deepEqual(replayModule(check,s).rows.map(r=>r.actual),[0,null,0,2]);
  }
});

test("a one-code residual survives 51000 codes of common mode at either signed origin",()=>{
  const c=demo(), h=c.h, s=c.traces[0];
  const n=h.samples=51000, scale=1/4032;
  h.zero=[-32768,32767];
  h.scale=[1000000,1000000];
  const a=new Uint16Array(n).fill(32190), b=new Uint16Array(n).fill(32190);
  ++a[n-1]; --b[n-1];
  s.full.channels=[a,b]; s.lo=[32190,32189]; s.hi=[32191,32190];
  const v=prepareReplay(c).data;
  close(v.raw_dc1,(32190+1/n+32768*64)*scale);
  close(v.raw_dc2,(32190-1/n-32767*64)*scale);
  close(v.raw_ac1,Math.sqrt(n-1)/n*scale);
  close(v.raw_corr,-1);
  close(v.raw_cov,-(n-1)*scale*scale/(n*n));
});

test("preview, wrong bank, sequence, width, missing records and unsupported units are rejected",()=>{
  for (const change of [c=>c.deep=false,c=>c.traces[0]=c.saved,c=>c.traces[0].frame++,
    c=>c.traces[0].sequence++, c=>c.traces[0].full=null,c=>c.traces[0].full.channels[0]=new Uint16Array(256),
    c=>c.h.ydiv=62,c=>c.h.invalid=1,c=>c.h.unit=32]) {
    const c=demo();
    change(c);
    assert.throws(()=>prepareReplay(c));
  }
});
