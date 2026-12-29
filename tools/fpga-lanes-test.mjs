// No USB driver. --arm uses the CSI model on the compiled image.
// --reference compares it with a separate NumPy/SciPy implementation.
import test from "node:test";
import { delimiter } from "node:path";
import assert from "node:assert/strict";
import { inflateSync } from "node:zlib";
import { readFileSync } from "node:fs";
import { execFileSync } from "node:child_process";
import { inspectLanes, laneOrder, lanesCsv, readHealth } from "../web/fpga-lanes.mjs";
import { decodeArchive } from "../web/fpga-data.mjs";
import { sineExample } from "../web/fpga-sine-demo.mjs";
import { deepExample } from "../web/fpga-deep-demo.mjs";

const from64=s=>Uint8Array.from(inflateSync(Buffer.from(s,"base64")));
const sample=from64(sineExample);
const close=(a,b,tol)=>assert.ok(Math.abs(a-b)<tol,"got "+a+" expected "+b+" ± "+tol);
const gen=(n=9504,rate=950e6,hz=37192000,enabled=1,k=0,{pol=1}={})=>{
 const h={samples:n,unit:64,ydiv:63,zero:[250,250],scale:[1000000,1000000],rate,enabled};
 const M=enabled===3?4:8;
 const times=Array.from({length:M},(_,i)=>(i-(M-1)/2)*5);
 const offset=Array.from({length:M},(_,i)=>((i+2)%M-(M-1)/2)*18);
 const gain=Array.from({length:M},(_,i)=>1+((i+3)%M-(M-1)/2)*.002);
 const chans=[null,null];
 chans[k]=Uint16Array.from({length:n},(_,i)=>Math.round(16000+offset[i%M]+8150*gain[i%M]*Math.sin(3.13+pol*2*Math.PI*hz*(i/rate+times[i%M]*1e-12))));
 return {h,t:{frame:14,index:3,full:{channels:chans}},times,gain,offset};
};

test("interleave selectors, phase sign, voltage units, near-Nyquist and non-coherent fits",()=>{
  const sets=[[950e6,1,0,[5,1,4,0,7,3,6,2]],[475e6,2,1,[1,5,4,0,7,3,6,2]],
    [237.5e6,1,0,[1,5,4,0,3,7,6,2]],[475e6,3,0,[1,0,3,2]],[380e6,3,1,[5,4,7,6]]];
  for(const [rate,enabled,k,order] of sets) for(const pol of [1,-1])
    for(const ratio of [.00513,.03915,.09761,.26011,.41137,.48131,.49876]) {
      const hz=rate*ratio;
      const {h,t,times,gain,offset}=gen(9504,rate,hz,enabled,k,{pol});
      h.scale[k]=100000; h.zero[k]=200;
      assert.deepEqual(laneOrder(h,k),order);
      for(const automatic of [true,false]) {
        const r=inspectLanes(h,t,k,automatic?{}:{hz});
        close(r.hz,hz,.13);
        assert.equal(r.automatic,automatic);
        assert.equal(r.lanes.length,order.length);
        close(r.dc,5/63,.000001);
        close(r.amplitude,815/4032,.000001);
        r.lanes.forEach((v,i)=>{
          assert.equal(v.lane,order[i]);
          close(v.gainPct,100*(gain[i]-1),.001);
          close(v.timePs,times[i],1.6);
          close(v.offsetMv,offset[i]*100/4032,.002);
          assert.ok(v.noisePs>0 && v.residualMv<.01);
        });
      }
    }
});

test("DFT at every predicted image, including the unpaired Nyquist offset",()=>{
  const rate=950e6, N=8192;
  for(const enabled of [1,3]) for(const bin of [317,3037]) {
    const hz=rate*bin/N;
    const {h,t}=gen(N,rate,hz,enabled);
    const x=t.full.channels[0];
    const amp=f=>{
      let re=0,im=0;
      for(let j=0;j<N;j++) {
        const a=2*Math.PI*f*j/rate;
        re+=x[j]*Math.cos(a);
        im+=x[j]*Math.sin(a);
      }
      return Math.hypot(re,im)*(f===rate/2?1:2)/N;
    };
    const result=inspectLanes(h,t,0,{hz}),base=amp(hz);
    assert.equal(result.images.length,enabled===3?5:11);
    assert.equal(new Set(result.images.map(x=>x.hz)).size,result.images.length);
    for(const image of result.images) close(image.dbc,20*Math.log10(amp(image.hz)/base),1e-7);
  }
});

test("reject singular phase sets, weak input, clipped input, pulses and an incorrect frequency",()=>{
  const {h,t}=gen();
  for(const hz of [0,950e6/2,-1,Infinity,NaN,"37",12e6,37202000])
    assert.throws(()=>inspectLanes(h,t,0,{hz}));
  assert.throws(()=>inspectLanes(h,null,0),/FSE2/);
  assert.throws(()=>inspectLanes(h,t,1),/выключен/);
  assert.throws(()=>laneOrder({...h,rate:887e6},0),/Неизвестный/);
  const pwm=decodeArchive(from64(deepExample).buffer);
  assert.throws(()=>inspectLanes(pwm.h,pwm.traces[0],0));
  for (const hz of [950e6/8,950e6/16,3*950e6/16,950e6/8+100]) {
    const {h,t}=gen(9504,950e6,hz);
    assert.throws(()=>inspectLanes(h,t,0,{hz}),/фаз/);
    assert.throws(()=>inspectLanes(h,t,0));
  }
  for(const [n,hz] of [[120,37e6],[9517,37e6],[9504,201000]]) {
    const {h,t}=gen(n,950e6,hz);
    assert.throws(()=>inspectLanes(h,t,0));
  }
  const row=t.full.channels[0];
  row[0]=0;
  assert.throws(()=>inspectLanes(h,t,0),/Перегрузка/);
  row.fill(16000);
  assert.throws(()=>inspectLanes(h,t,0),/размах/);
  for(let i=0;i<row.length;i++)
    row[i]=Math.round(16000+8000*Math.sin(.66+2*Math.PI*37e6*(i+(i%8?.0:.9))/h.rate));
  assert.throws(()=>inspectLanes(h,t,0,{hz:37e6}),/половину шага/);
});

test("built-in sine is marked synthetic, CSV carries units and provenance",()=>{
  const frame=decodeArchive(sample.buffer);
  assert.ok(frame.deep && frame.synthetic);
  const t=frame.traces[0], r=inspectLanes(frame.h,t,0);
  assert.equal(r.lanes.length,8);
  close(r.hz,37191000,3);
  const csv=lanesCsv(r,t,frame.synthetic).trim().split("\r\n").map(line=>line.split(","));
  assert.equal(csv.length,9);
  assert.equal(csv[0][15],"equiv_ps");
  for(let k=1;k<=8;k++) {
    assert.equal(csv[k].length,18);
    assert.deepEqual(csv[k].slice(0,5).map(Number),[1,t.frame,1,1,950e6]);
    assert.equal(+csv[k][15],r.lanes[k-1].timePs);
  }
});

test("DHC3 is one explicit read, never a write, unsigned counts and strict framing",async()=>{
  const data=new DataView(new ArrayBuffer(80));
  data.setUint32(0,0x44484333);
  data.setUint32(4,21,true);
  data.setUint32(32,0xffffffff,true);
  data.setUint32(36,77,true);
  data.setUint32(40,13,true);
  data.setUint32(44,72,true);
  data.setUint32(48,17,true);
  data.setUint32(56,94973751,true);
  data.setUint32(60,125000000,true);
  data.setUint32(64,9,true);
  data.setUint32(68,3,true);
  data.setUint32(72,1,true);
  let length=80;
  const calls=[],link={device:{controlTransferIn(s,n) {
    calls.push([s,n]);
    return {status:"ok",data:new DataView(data.buffer,0,length)};
  }}};
  assert.deepEqual(await readHealth(link),{lost:4294967316,lanes:[21,0,0,0,0,0,0,4294967295],recovered:77,auto:13,roll:72,
    clocks:[{errors:17,hz:94973751},{errors:0,hz:125000000}],jobs:{failures:9,start:3,ready:1,invalid:0}});
  assert.deepEqual(calls,[[{requestType:"vendor",recipient:"interface",index:0,request:0x60,value:5},80]]);
  data.setUint32(76,0x8000,true);
  await assert.rejects(readHealth(link),/маска DHC3/);
  data.setUint32(76,0,true);
  data.setUint32(60,200000001,true);
  await assert.rejects(readHealth(link),/частота DHC3/);
  data.setUint32(0,0x44484331);
  await assert.rejects(readHealth(link),/DHC3/);
  length=79;
  await assert.rejects(readHealth(link),/Incomplete/);
});

const reference=process.argv.includes("--reference");
const matrix=process.argv.includes("--matrix");
if (reference || matrix || process.argv.includes("--arm")) test("ARM RAW8 -> CSI -> EP0 -> FSE2 with known selector errors",()=>{
  const python=(...args)=>execFileSync(process.env.PYTHON || "python",["-X","utf8","-B",...args],
    {env:{...process.env,PYTHONPATH:"tools"+delimiter+"local/plus/pylib"},encoding:"utf8"});
  python("-m","plus.lane_demo",...(matrix?["--matrix"]:[]));
  const refs=reference?JSON.parse(python("tools/plus/lane_reference.py")):null;
  const time=[-28,12,8,24,4,-18,30,-32], dc=[-.8,.2,.5,-.2,.65,-.55,.4,-.2];
  const gain=[.990,1.005,1.008,.997,1.012,.994,.998,.996];
  const max={}, diff=(key,x,y,tol)=>{
    max[key]=Math.max(max[key]||0,Math.abs(x-y));
    close(x,y,tol);
  };
  let n=0;
  for(let mask=1;mask<=3;mask++) {
    const bytes=Uint8Array.from(readFileSync("build/t10/lanes/arm-sine-"+mask+".fse"));
    if(mask===1) assert.deepEqual(bytes,sample);
    const {h,traces}=decodeArchive(bytes.buffer);
    for(let k=0;k<2;k++) if(mask & 1<<k) for(const t of traces) {
      n++;
      const x=inspectLanes(h,t,k), ref=refs?.[mask-1][mask===3?k:0][t.index];
      const avg=a=>x.lanes.reduce((v,t)=>v+a[t.lane],0)/x.lanes.length;
      diff("Hz",x.hz,37191000,21);
      if(ref) diff("SVD_Hz",x.hz,ref.hz,.002);
      for(const v of x.lanes) {
        diff("ps",v.timePs,time[v.lane]-avg(time),6.3);
        diff("percent",v.gainPct,100*(gain[v.lane]/avg(gain)-1),.14);
        diff("mV",v.offsetMv,(dc[v.lane]-avg(dc))*128000/(h.unit*h.ydiv),2.3);
        if(ref) for(const key of ["offsetMv","timePs","gainPct","noisePs","residualMv"])
          diff("SVD_"+key,v[key],ref[key][v.i],1e-5);
      }
    }
  }
  assert.equal(n,32);
  console.log("max absolute difference over 32 records",max);
  if (!matrix) return;
  n=0;
  for(let tb=12;tb<=28;tb++) for(let mask=1;mask<=3;mask++) {
    const bytes=Uint8Array.from(readFileSync("build/t10/lanes/normalized-"+tb+"-"+mask+".fse"));
    const {h,traces}=decodeArchive(bytes.buffer);
    for(let k=0;k<2;k++) if(mask & 1<<k) for(const t of traces) {
      ++n;
      const x=inspectLanes(h,t,k);
      const avg=a=>x.lanes.reduce((v,t)=>v+a[t.lane],0)/x.lanes.length;
      diff("relative_Hz",x.hz/h.rate,37191000/950e6,2.8e-7);
      for(const v of x.lanes) {
        diff("delta_samples",v.timePs*h.rate/1e12,(time[v.lane]-avg(time))*950e-6,.0098);
        diff("delta_percent",v.gainPct,100*(gain[v.lane]/avg(gain)-1),.16);
        diff("delta_mV",v.offsetMv,(dc[v.lane]-avg(dc))*128000/(h.unit*h.ydiv),2.9);
      }
    }
  }
  assert.equal(n,784);
  console.log("17 sweeps, 51 captures, 784 single-input records",max);
});
