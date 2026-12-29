// No USB API or native driver. The --arm path generates every EP0 packet
// from the image and compares the transferred samples with the injected Q6.
import { test } from "node:test";
import assert from "node:assert/strict";
import { inflateSync, gunzipSync } from "node:zlib";
import { readFileSync, readdirSync } from "node:fs";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { deepExample } from "../web/fpga-deep-demo.mjs";
import { eventExample } from "../web/fpga-demo.mjs";
import { crc32, decodeArchive, readCapture } from "../web/fpga-data.mjs";
import { crossings, depthSize, describe, metrics, series, seriesCsv, TICK } from "../web/fpga-depth.mjs";
import { pathSamples } from "../web/fpga-scope.mjs";

const from64=s=>Uint8Array.from(inflateSync(Buffer.from(s,"base64")));
const data=from64(deepExample), short=from64(eventExample);
const capture=decodeArchive(data.buffer);
function fixed(a) {
  const view=new DataView(a.buffer);
  view.setUint32(4,a.length,true);
  view.setUint32(8,crc32(a.subarray(12)),true);
  return a.buffer;
}
const close=(a,b,tol=1e-10)=>assert.ok(Math.abs(a-b)<tol,"got "+a+" expected "+b);

function mock(input,mutate) {
  const {h,saved}=decodeArchive(input.buffer);
  const calls=[];
  const base=1056+1072*(h.captured+Number(!!saved));
  const size=h.samples*(h.enabled===3?4:2);
  const device={async controlTransferIn(s,n) {
    const id=s.value;
    calls.push(id);
    assert.deepEqual(s,{recipient:"interface",requestType:"vendor",index:0,request:0x60,value:id});
    assert.equal(n,id===2?144:id===3?896:id<512?1072:4096);
    if(id<512) return {status:"ok",data:new DataView(input.buffer,
      id===2?16:id===3?160:1056+(id===4?h.captured:id-256)*1072,n)};
    const earlier=id>=768, offset=(id%256)*4080;
    const pos=base+(earlier?size*h.captured:0)+offset;
    const bytes=Math.min(4080,(earlier?1:h.captured)*size-offset);
    const v=new DataView(new ArrayBuffer(n+8),4,n);
    v.setUint32(0,0x44424331);
    v.setUint32(4,earlier?saved.sequence:h.sequence,true);
    v.setUint32(8,earlier?saved.frame:h.frame,true);
    v.setUint16(12,id,true);
    v.setUint16(14,bytes/2,true);
    new Uint8Array(v.buffer,4+16,bytes).set(input.subarray(pos,pos+bytes));
    mutate?.(id,v);
    return {status:"ok",data:v};
  }};
  return {device,calls};
}

test("the complete page must fit before a partial sweep can start",()=>{
  const h={ready:true,enabled:3,samples:23752,captured:4,requested:4};
  assert.deepEqual(depthSize(h),[190016,0]);
  assert.throws(()=>depthSize({...h,requested:24}),/FSE2/);
  assert.deepEqual(depthSize({...h,enabled:1,requested:8}),[95008,0]);
  assert.throws(()=>depthSize({...h,enabled:1,requested:9}),/FSE2/);
  assert.deepEqual(depthSize({...h,samples:25125}),[201000,0]);
  assert.throws(()=>depthSize({...h,samples:25126}),/FSE2/);
});

test("complete record, same-frame sticky alias and backward-compatible preview",async()=>{
  assert.equal(capture.deep,true);
  assert.equal(capture.saved.full,capture.traces[3].full);
  assert.equal(data.length-short.length,24*952*4);
  assert.deepEqual(data.subarray(12,short.length),short.subarray(12));
  assert.equal(decodeArchive(short.buffer).deep,false);
  assert.throws(()=>series(decodeArchive(short.buffer)));
  for (const t of capture.traces)
    for (let k=0;k<2;k++)
      assert.deepEqual(Array.from(t.full.channels[k].subarray(t.start,t.start+256)),t.channels[k]);
  const progress=[], link=mock(data);
  const result=await readCapture(link,null,{deep:true,progress:(done,total)=>progress.push([done,total])});
  assert.equal(result.synthetic,false);
  assert.deepEqual(new Uint8Array(result.buffer).subarray(16),data.subarray(16));
  assert.deepEqual(link.calls.slice(27),Array.from({length:23},(_,i)=>512+i));
  assert.deepEqual(progress.at(-1),[45696,45696]);
  assert.ok(progress.every(([n],i)=>n===Math.min((i+1)*2040,45696)));
});

test("reject frame switch, swapped chunk, stale tail and aborted transfer",async()=>{
  for(const p of [0,4,8,12,14,4095]) {
    const link=mock(data,(id,v)=>{
      if(id===512+(p===4095?22:0)) v.setUint8(p,1^v.getUint8(p));
    });
    await assert.rejects(readCapture(link,null,{deep:true}),/DBC1/);
  }
  const abort=new AbortController();
  const link=mock(data,(id)=>{ if(id===515) abort.abort(); });
  await assert.rejects(readCapture(link,abort.signal,{deep:true}),{name:"AbortError"});
  assert.equal(link.calls.at(-1),515);
});

test("independent frame checks even after recomputing CRC",()=>{
  for (const len of [short.length,data.length-2,data.length+2]) {
    const a=new Uint8Array(len);
    a.set(data.subarray(0,len));
    assert.throws(()=>decodeArchive(fixed(a)),/FSE2/);
  }
  const first=capture.traces[0];
  const changed=(i,x)=>{
    const a=data.slice();
    new DataView(a.buffer).setUint16(short.length+i*2,x,true);
    return fixed(a);
  };
  assert.throws(()=>decodeArchive(changed(0,0)),/диапазон/);
  assert.throws(()=>decodeArchive(changed(first.start,first.channels[0][0]+1)),/фрагмент/);
  // A new pulse completely outside the preview, with unchanged low and high.
  const row=first.full.channels[0];
  const k=row.findIndex((v,i)=>i>=first.start+256 && v===first.lo[0] && row[i-1]===v && row[i+1]===v);
  assert.ok(k>=first.start+256);
  assert.throws(()=>decodeArchive(changed(k,first.hi[0])),/переходы/);
});

test("all pulse widths, signed cycle differences, two propagation directions and bank filters",()=>{
  const scale=1e9/475e6;
  const rise=series(capture), fall=series(capture,{metric:"fall"});
  assert.equal(rise.stats.count,126);
  assert.equal(rise.usable,21);
  assert.equal(rise.rejected,3);
  assert.equal(rise.stats.sigma,0);
  assert.ok(rise.q.every(x=>x===120*TICK));
  assert.equal(fall.stats.count,147);
  close(fall.stats.mean,120*scale);
  close(fall.stats.sigma,20*Math.sqrt(2/147)*scale);
  const delta=series(capture,{metric:"stepFall"});
  assert.equal(delta.stats.count,126);
  assert.deepEqual(delta.q.filter(Boolean),[-20*TICK,40*TICK,-20*TICK]);
  close(delta.stats.sigma,20*Math.sqrt(6/126)*scale);
  assert.equal(delta.stats.bins.reduce((a,b)=>a+b),126);
  for(const channel of [0,1]) {
    const delay=series(capture,{metric:"delayRise",channel});
    assert.equal(delay.unpaired,0);
    assert.equal(delay.stats.count,147);
    assert.ok(delay.q.every(x=>x===(channel?-4:4)*TICK));
  }
  const high=series(capture,{metric:"high"});
  assert.equal(high.bank[high.stats.min].index,3);
  close(high.stats.lo,12*scale);
  close(high.stats.hi,32*scale);
  const csv=seriesCsv(capture,delta).trim().split("\r\n");
  assert.equal(csv.length,127);
  assert.ok(csv.every(line=>line.split(",").length===15));
  assert.equal(Number(csv[delta.stats.min+1].split(",")[11]),-20*TICK);
  for(const metric of Object.keys(metrics)) {
    const total=series(capture,{metric}).stats.count;
    const n=set=>series(capture,{metric,set}).stats.count;
    assert.equal(n("accepted")+n("timeout")+n("rejected"),total);
  }
  assert.equal(series(capture,{metric:"high",set:"one",selected:capture.saved}).stats.count,7);
  assert.throws(()=>series(capture,{set:"one",selected:{}}));
});

function signal(pos,n=512,up=true) {
  // Analytic linear ramps cross 50% at positions given in 1/16 of a
  // sample. Saturation at the two plateaus is symmetric about 16000.
  const row=new Uint16Array(n);
  let edge=0;
  for(let i=0;i<n;++i) {
    if(edge+1<pos.length && 32*i>pos[edge]+pos[edge+1]) ++edge;
    const sign=(edge%2===0)===up?1:-1;
    row[i]=16000+sign*Math.max(-8000,Math.min(8000,(16*i-pos[edge])*500));
  }
  return crossings(row);
}
const virtual=(...tracks)=>({h:{rate:1e9,channel:0},traces:[{full:{tracks}}],deep:true});
test("fractional ramps in both polarities, 32-bit boundary, no phantom crossing across gaps",()=>{
  for(let j=0;j<320;j++) {
    const pos=[8*16+j%16];
    for(let i=1;i<12;++i) pos.push(pos.at(-1)+97+((j*2029+i*353)%301));
    const a=signal(pos,512,!!(j&1));
    assert.deepEqual(Array.from(a.edges),pos.map(x=>4096*x));
    assert.equal(a.rising,!!(j&1));
    const step=series(virtual(a),{metric:a.rising?"stepRise":"stepFall"});
    const expected=[0,2,4,6].map(i=>4096*(pos[i+4]-2*pos[i+2]+pos[i]));
    assert.deepEqual(step.q,expected);
  }
  const pos=[32,75,16*50993+3,16*50997+5];
  const a=signal(pos,51000);
  assert.deepEqual(Array.from(a.edges),pos.map(x=>4096*x));
  assert.equal(series(virtual(a)).stats.hi,(pos[2]-pos[0])/16);
  assert.equal(series(virtual(a),{metric:"high"}).sparseCount,1);
  const c=virtual(signal([127]));
  c.traces.push(virtual(signal([53])).traces[0]);
  assert.equal(series(c).stats.count,0);
  assert.equal(series(c,{metric:"high"}).stats.count,0);
  const transient=crossings([8000,16400,15900,16000,16000,24000,16000,16500,8000]);
  assert.equal(transient.edges[0],3*TICK);
  assert.equal(transient.edges.length,2);
  assert.equal(crossings([0,24000,8000]).clipped,true);
  assert.equal(crossings([10000,10511,10000]).quiet,true);
});

test("strict half-cycle rejects ambiguous pairings and unmatched boundary edges",()=>{
  const pulse=(shift,n=9)=>signal(Array.from({length:n},(_,i)=>(i*32+40)*16+shift));
  const metric="delayRise";
  for(const shift of [0,-201,135,511,-511]) {
    const d=series(virtual(pulse(0),pulse(shift)),{metric});
    assert.deepEqual(d.q,Array(5).fill(shift*4096));
  }
  const tie=series(virtual(pulse(0),pulse(512)),{metric});
  assert.equal(tie.stats.count,0);
  assert.equal(tie.unpaired,5);
  const short=series(virtual(pulse(0),pulse(16,6)),{metric});
  assert.equal(short.stats.count,3);
  assert.equal(short.unpaired,2);
  assert.equal(series(virtual(pulse(0)),{metric}).stats.count,0);
});

test("population spread of a long record with one-tick fluctuations",()=>{
  const n=100500;
  const q=Array.from({length:n},(_,i)=>3200000000+(i%3)-1);
  const s=describe(q,1e9);
  assert.equal(s.mean,3200000000/TICK);
  assert.equal(s.span,2/TICK);
  close(s.sigma,Math.sqrt(2/3)/TICK,1e-18);
  assert.deepEqual(Array.from(s.bins),[n/3,n/3,n/3]);
  assert.equal(describe([1],1e9).sigma,null);
  assert.equal(describe([],1e9).count,0);
});

test("the render path preserves every pixel bucket's extrema, endpoints and their order",()=>{
  const row=Uint16Array.from({length:47504},(_,j)=>12000+Math.round(250*Math.sin(j/9)));
  row[45102]=0;
  row[45103]=32192;
  for (const columns of [1,41,97,320,853,1024,1801,29801]) {
    const points=[];
    pathSamples(row,3,row.length-5,columns,i=>points.push(i));
    const indices=new Set(points);
    assert.ok(points.length<=4*columns && points.every((j,k)=>!k || j>points[k-1]));
    assert.equal(points[0],3);
    assert.equal(points.at(-1),row.length-5);
    assert.ok(indices.has(45102) && indices.has(45103));
    for(let i=0;i<columns;i++) {
      const start=3+Math.floor(i*(row.length-7)/columns);
      const end=3+Math.floor((i+1)*(row.length-7)/columns);
      const part=row.subarray(start,end);
      assert.ok(indices.has(start) && indices.has(end-1));
      for (const y of [Math.min(...part),Math.max(...part)]) assert.ok(indices.has(start+part.indexOf(y)));
    }
  }
});

if(process.argv.includes("--arm")) test("card, USB and Studio agree on 68 full captures and an older retained minimum",async()=>{
  const log=execFileSync(process.env.PYTHON || "python",["-X","utf8","-B","-c",[
    "import sys,base64,zlib",
    "sys.path[:0]=['tools','local/plus/pylib']",
    "from plus.deep_test import OUT,sha,PLUS_SHA,matrix,lifecycle",
    "image=OUT.read_bytes()",
    "assert sha(image)==PLUS_SHA",
    "emit=lambda f:print('FSE',base64.b64encode(zlib.compress(f)).decode())",
    "emit(lifecycle(image))",
    "matrix(image,True,emit)"
  ].join("\n")],{cwd:fileURLToPath(new URL("../",import.meta.url)),encoding:"utf8",
    windowsHide:true,maxBuffer:40<<20});
  const rows=log.split(/\r?\n/).filter(s=>s.startsWith("FSE ")).map(s=>from64(s.slice(4)));
  assert.equal(rows.length,69);
  const old=rows.shift(), link=mock(old);
  const retained=await readCapture(link,null,{deep:true});
  assert.equal(link.calls.at(-1),768);
  assert.deepEqual(new Uint8Array(retained.buffer).subarray(16),old.subarray(16));
  const high=series(retained,{metric:"high",set:"one",selected:retained.saved});
  assert.notEqual(retained.saved.frame,retained.h.frame);
  close(high.stats.lo,12*1e9/475e6);
  close(series(retained,{metric:"high"}).stats.lo,25*1e9/475e6);
  let banks=0,words=0,widths=0;
  for(const row of rows) {
    const c=decodeArchive(row.buffer);
    const count=metric=>series(c,{metric}).stats.count;
    assert.equal(count("high")+count("low"),c.h.pulses);
    banks+=c.h.captured;
    words+=c.h.samples*c.h.captured*(c.h.enabled===3?2:1);
    widths+=c.h.pulses;
    for(const t of c.traces) for(let k=0;k<2;k++)
      assert.equal(t.full.channels[k]?.length ?? 0,c.h.enabled&1<<k?c.h.samples:0);
  }
  console.log({banks,words,widths});
  assert.deepEqual([banks,words,widths],[784,7382464,87604]);
});

if(process.argv.includes("--archives")) test("measure the saved T9 stimuli at their exported sample rates",()=>{
  const base=new URL("../build/t9/",import.meta.url);
  const files=readdirSync(base).filter(name=>/^t9[abc]-pulse-/.test(name));
  assert.ok(files.length,"Expected build/t9/t9?-pulse-* archives");
  const groups=[];
  for(const name of files) {
    const rows=gunzipSync(readFileSync(new URL(name+"/sweep-pairs.gz",base))).toString()
      .trim().split(/\r?\n/).map(line=>JSON.parse(line));
    const {rate,hz,boxcar}=rows[0];
    const c={h:{rate,channel:0},deep:true,traces:rows.map(p=>{
      assert.ok(p.rate===rate && p.hz===hz && p.boxcar===boxcar && p.ch1.length<=51000);
      return {full:{tracks:[crossings(p.ch1),crossings(p.ch2)]}};
    })};
    const measure=(metric,channel=0)=>series(c,{metric,channel}).stats;
    const ch1=measure("rise"),ch2=measure("rise",1);
    const delay=measure("delayRise");
    const phase=-360*delay.mean/ch1.mean;
    const expected=name.endsWith("lead")?90:name.endsWith("lag")?-90:0;
    const duty1=100*measure("high").mean/ch1.mean,duty2=100*measure("high",1).mean/ch2.mean;
    const duty=name.endsWith("narrow")?[1,99]:name.endsWith("1m-asym")?[50,25]:
      name.endsWith("asym")?[25,75]:[50,50];
    close(phase,expected,.5);
    close(duty1,duty[0],.35);
    close(duty2,duty[1],.35);
    for(const result of [ch1,ch2]) {
      assert.equal(result.count,rows.length*9);
      close(1e9/result.mean/hz,1,.0002);
    }
    groups.push({name,rate,hz,boxcar,pairs:rows.length,periods:ch1.count,matched:delay.count,
      period1_ns:ch1.mean,period2_ns:ch2.mean,sigma1_ns:ch1.sigma,sigma2_ns:ch2.sigma,
      duty1,duty2,delay_ns:delay.mean,phase_deg:phase});
  }
  console.log(Object.keys(groups[0]).join(","));
  for (const g of groups) console.log(Object.values(g).join(","));
});
