// No driver. Compare the sliding envelope to the intersection of each
// reference line segment with a vertical strip, then check decoded FSE2.
import { test } from "node:test";
import assert from "node:assert/strict";
import { inflateSync,gunzipSync } from "node:zlib";
import { readFileSync,readdirSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { execFileSync } from "node:child_process";
import { deepExample } from "../web/fpga-deep-demo.mjs";
import { decodeArchive } from "../web/fpga-data.mjs";
import { crossings,TICK } from "../web/fpga-depth.mjs";
import { maskPulses,suggestMask,maskDefaults,testMask,maskCsv,envelope } from "../web/fpga-mask.mjs";

const from64=s=>decodeArchive(Uint8Array.from(inflateSync(Buffer.from(s,"base64"))).buffer);
const demo=from64(deepExample);
const near=(x,y,tol=1e-8)=>assert.ok(Math.abs(x-y)<tol,"got "+x+" expected "+y);
let seed=19870428;
function random() {
  seed=(Math.imul(seed,1664525)+1013904223)>>>0;
  return seed/4294967296;
}

function brute(row,a,b) {
  const values=[];
  for(let i=1;i<row.length;i++) {
    if (i-1>b || i<a) continue;
    for(const x of [Math.max(a,i-1),Math.min(b,i)])
      values.push((i-x)*row[i-1]+(x-i+1)*row[i]);
  }
  return [Math.min(...values),Math.max(...values)];
}

test("line/strip intersections vs two monotone queues, half-open sample steps and plateaux",()=>{
  let cases=0;
  for(const n of [4,7,32,63,256,999]) {
    const row=Uint16Array.from({length:n},(_,i)=>i>=n/2 && i<=n*.7?15000:random()*65536);
    for(const dt of [0,.001,.49,.5,.5+1e-11,.875,.999999999,1,1.5,(n-1)/2,...Array.from({length:16},()=>random()*(n-1)/2)]) {
      const curve=envelope(row,dt);
      for(let j=0;j<90;j++) {
        const x=dt+(n-1-2*dt)*(j<2?j:random());
        const answer=brute(row,x-dt,x+dt), result=[];
        curve(x,result);
        for(let k=0;k<2;k++) near(answer[k],result[k]);
        cases++;
      }
    }
  }
  console.log({intersectionCases:cases});
});

function record(rate, pairs, zero=[250,250], scale=[403200,403200]) {
  const enabled=pairs[0].reduce((n,k,i)=>n+(k?1<<i:0),0);
  return {deep:true,synthetic:true,h:{rate,zero,scale,ydiv:63,unit:64,enabled,
    samples:pairs[0].find(Boolean).length,frame:7},traces:pairs.map((pair,index)=>{
      const channels=pair.map(row=>row && Uint16Array.from(row));
      const tracks=channels.map(row=>row && crossings(row));
      return {index,accepted:true,latched:true,full:{channels,tracks},clip:tracks.map(t=>!!t?.clipped)};
    })};
}

test("one forced bank, single CH1 failure, companion CH2 delay preserved, template excluded",()=>{
  const s=maskPulses(demo,0,true), p=suggestMask(s,demo.traces[3]);
  assert.deepEqual([p.t.index,p.ordinal,p.width],[3,4,32*TICK]);
  const options={...maskDefaults(s,p),inputs:3};
  const r=testMask(s,s,p,options);
  const {pass,fail,hits,points,unknown,worst}=r.stats;
  assert.deepEqual([pass,fail,hits,points,unknown],[145,1,19,14016,0]);
  assert.deepEqual([worst.p.t.index,worst.p.ordinal,worst.worst.k,worst.worst.j],[3,5,0,608]);
  assert.equal(worst.p.width,12*TICK);
  assert.equal(worst.p.t.latched,false);
  assert.deepEqual(r.skipped.map(b=>b.t.index),[7,9,14]);
  assert.equal(testMask(s,s,p,{...options,inputs:2}).stats.hits,0);
  const edges=r.detail(worst).map(a=>a.find(x=>x.value>0).j);
  assert.equal(edges[1]-edges[0],4);
  const list=maskCsv(r).trimEnd().split("\r\n").map(line=>line.split(","));
  assert.ok(list.every(row=>row.length===list[0].length));
  assert.equal(list.length,150);
  assert.equal(list.filter(x=>x.includes("fail")).length,1);
  assert.equal(list.filter(x=>x.includes("skipped")).length,3);
  assert.equal(r.rows.some(row=>row.p===p),false);
  assert.throws(()=>r.detail({}),/импульса/);
});

function square(n,a,b,sign=1,zero=16000,gain=8000) {
  return Array.from({length:n},(_,i)=>zero+sign*gain*(i>=a && i<b?1:-1));
}

test("whole-sample inclusive boundary, variable rate, voltage scale, opposite slope and sparse events",()=>{
  for(const sign of [-1,1]) {
    const s=maskPulses(record(100e6,[[square(200,40,80,sign),square(200,46,86,sign)]]),0,sign===1);
    const ref=suggestMask(s);
    // Twice the sample clock, half the scale and a different reference line.
    const pair=(end,lag,noise=0)=>{
      const a=square(400,200,end,sign,15360,12000);
      a[250]+=noise;
      return [a,square(400,200+lag,end+lag,sign,15360,12000)];
    };
    const t=maskPulses(record(200e6,[pair(280,12),pair(280,12,150),pair(280,12,151),
      pair(280,16),pair(203,12),pair(285,12)], [240,240],[268800,268800]),0,sign===1);
    const o={timeNs:10,mv:10,beforeNs:80,tailNs:100,inputs:3};
    const r=testMask(t,s,ref,o);
    assert.deepEqual(r.rows.map(x=>x.status),["pass","pass","fail","fail","unknown","fail"]);
    assert.equal(r.rows[3].worst.k,1);
    assert.equal(r.rows[2].worst.j,250);
    near(r.rows[2].peak,1/15);
    assert.equal(r.rows[4].reason,"sparse");
    assert.equal(r.rows[4].hits>0,true);
    assert.equal(testMask(t,s,ref,{...o,inputs:1}).rows[3].status,"pass");
  }
});

test("fractional alignments, independent line segments on both inputs and dissimilar clocks",()=>{
  let count=0;
  for(let id=0;id<40;id++) {
    const make=(a,b)=>Array.from({length:220},(_,j)=>{
      const y=j<a ? -7400 : j<b ? 7200 : -7900;
      return Math.round(16000+y+random()*700);
    });
    const first=record(237.5e6,[[make(70,107),make(77,114)]],[235,251],[200000,500000]);
    const second=record([475e6,180e6,220.3e6][id%3],[[make(61,103),make(64,101)]],[237,248],[200000,500000]);
    const s=maskPulses(first,0,true), t=maskPulses(second,0,true), ref=suggestMask(s);
    const opts={inputs:3,beforeNs:26,tailNs:85,mv:5+random()*240,timeNs:random()*27};
    const r=testMask(t,s,ref,opts), row=r.rows[0];
    const lines=r.detail(row);
    let fail=0, peak=0;
    for(let k=0;k<2;k++) {
      const voltage=(c,x)=>(x-64*c.h.zero[k])*c.h.scale[k]/4032000;
      const trace=ref.t.full.channels[k].map(Number);
      for(const sample of lines[k]) {
        const t0=(sample.j*TICK-row.p.q)*1e9/(TICK*second.h.rate);
        const x=ref.q/TICK+t0*first.h.rate/1e9, dx=opts.timeNs*first.h.rate/1e9;
        const [min,max]=brute(trace,x-dx,x+dx);
        const lo=voltage(first,min)-opts.mv, hi=voltage(first,max)+opts.mv;
        const value=voltage(second,sample.q);
        near(sample.time,t0); near(sample.value,value); near(sample.lo,lo); near(sample.hi,hi);
        if(value<lo || value>hi) ++fail;
        peak=Math.max(peak,lo-value,value-hi);
        count++;
      }
    }
    assert.equal(fail,r.stats.hits);
    near(peak,row.peak);
  }
  console.log({fractionalSamples:count});
});

test("missing and partial banks, invalid limits, disabled lanes and bounded work",()=>{
  const s=maskPulses(record(100e6,[[square(170,40,80),null],[square(170,3,44),null],
    [square(170,133,158),null],[square(170,40,43),null],[square(170,0,0),null]]),0,true);
  const ref=s.banks[0].pulses[0], o={inputs:1,...maskDefaults(s,ref)};
  const r=testMask(s,s,ref,o);
  assert.equal(r.stats.pass+r.stats.fail,0);
  assert.deepEqual(r.rows.map(row=>row.reason),["window","window","sparse"]);
  assert.equal(r.skipped[0].reason,"quiet");
  for(const edit of [{mv:NaN},{inputs:3},{timeNs:Infinity},{tailNs:-1},{beforeNs:1e6},{timeNs:4000}])
    assert.throws(()=>testMask(s,s,ref,{...o,...edit}));
  assert.throws(()=>maskPulses(s.capture,1,true));
  assert.throws(()=>maskPulses({deep:false},0,true));
  assert.throws(()=>testMask(s,s,s.banks[3].pulses[0],o));
  const dense=maskPulses(record(475e6,[[Array.from({length:47504},(_,j)=>j%8<4?8000:24000),null]]),0,true);
  assert.throws(()=>testMask(dense,dense,suggestMask(dense),{...o,beforeNs:2000,tailNs:2000}),/перекрывающихся/);
});

function savedGroups() {
  const base=new URL("../build/t9/",import.meta.url);
  const files=readdirSync(base).filter(name=>/^t9[abc]-pulse-/.test(name));
  return files.map(name=>{
    const data=gunzipSync(readFileSync(new URL(name+"/sweep-pairs.gz",base))).toString()
      .trim().split(/\r?\n/).map(line=>JSON.parse(line));
    const {rate,zero1,zero2,scale1,scale2}=data[0];
    assert.ok(data.every(p=>p.rate===rate && p.zero1===zero1 && p.zero2===zero2 &&
      p.scale1===scale1 && p.scale2===scale2 && p.ch1.length===p.ch2.length &&
      p.ch1.length===data[0].ch1.length));
    const cap=record(rate,data.map(d=>[d.ch1,d.ch2]),[zero1/64,zero2/64],[scale1*4032e6,scale2*4032e6]);
    return [name,cap];
  });
}
if(process.argv.includes("--archives")) test("archived pairs with independent voltage-band checks",()=>{
  let checked=0;
  const reports=[];
  for(const [name,cap] of savedGroups()) {
    for(const positive of [true,false]) {
      const s=maskPulses(cap,0,positive), ref=suggestMask(s);
      if(!ref) {
        assert.ok(s.banks.every(b=>b.pulses.every(p=>p.width<4*TICK || p.q<TICK ||
          p.q+p.width>(cap.h.samples-2)*TICK)));
        continue;
      }
      const opts={...maskDefaults(s,ref),mv:100,inputs:3};
      const r=testMask(s,s,ref,opts);
      let compared=0, hits=0;
      for(const row of r.rows) {
        if(row.reason==="window") continue;
        const line=r.detail(row);
        for(let k=0;k<2;k++) {
          const values=ref.t.full.channels[k], step=cap.h.scale[k]/4032000;
          for(const d of line[k]) {
            const x=d.j+(ref.q-row.p.q)/TICK, dt=opts.timeNs*cap.h.rate/1e9;
            const start=Math.max(0,Math.floor(x-dt)-1);
            const end=Math.min(values.length,Math.ceil(x+dt)+2);
            const [lo,hi]=brute(values.subarray(start,end),x-start-dt,x-start+dt);
            const sample=row.p.t.full.channels[k][d.j];
            const over=Math.max(0,(lo-sample)*step-opts.mv,(sample-hi)*step-opts.mv);
            near(d.over,over,1e-6);
            hits+=over>1e-7;
            compared++;
          }
        }
      }
      assert.equal(compared,r.stats.points);
      assert.equal(hits,r.stats.hits);
      const {pass,fail,unknown}=r.stats;
      reports.push({name,polarity:positive?"high":"low",samples:cap.h.samples,pairs:cap.traces.length,
        ref_index:ref.t.index+1,ref_pulse:ref.ordinal,tolerance_ns:opts.timeNs,pass,fail,unknown,compared,hits});
      checked+=compared;
    }
  }
  assert.ok(checked>100000);
  console.log(Object.keys(reports[0]).join(","));
  for (const g of reports) console.log(Object.values(g).join(","));
});

if(process.argv.includes("--arm")) test("independent pulse scheduling vs 68 ARM FSE2 captures",()=>{
  const text=execFileSync(process.env.PYTHON || "python",["-X","utf8","-B","-c",[
    "import sys,base64,zlib",
    "sys.path[:0]=['tools','local/plus/pylib']",
    "from plus.deep_test import OUT,sha,PLUS_SHA,matrix",
    "image=OUT.read_bytes()",
    "assert sha(image)==PLUS_SHA",
    "matrix(image,True,lambda f:print('FSE',base64.b64encode(zlib.compress(f)).decode()))"
  ].join("\n")],{cwd:fileURLToPath(new URL("../",import.meta.url)),encoding:"utf8",
    windowsHide:true,maxBuffer:40<<20});
  const raw=text.split(/\r?\n/).filter(s=>s.startsWith("FSE "));
  assert.equal(raw.length,68);
  let checked=0,hits=0,trials=0,skips=0;
  for(const text of raw) {
    const cap=from64(text.slice(4)), sync=cap.h.channel;
    const source=maskPulses(cap,sync,true), ref=suggestMask(source);
    assert.ok(ref);
    const opts={...maskDefaults(source,ref),mv:20,inputs:1<<sync};
    const result=testMask(source,source,ref,opts);
    const failures=result.rows.filter(x=>x.status==="fail");
    for(const row of failures) {
      assert.equal(row.p.t.index,3);
      assert.equal(row.p.width,12*TICK);
      assert.equal(row.worst.k,0);
    }
    const expected=Number(!sync && cap.h.captured>3);
    assert.equal(failures.length,expected);
    assert.equal(result.stats.hits,19*expected);
    checked+=result.stats.points;
    hits+=failures.length;
    trials+=result.stats.pass+result.stats.fail;
    skips+=result.stats.unknown;
  }
  console.log({checked,hits,trials,skips});
});
