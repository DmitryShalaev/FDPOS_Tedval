// An independent writer, physical archive reader and optional ARM fixtures.
import { test } from "node:test";
import assert from "node:assert/strict";
import { crc32 } from "node:zlib";
import { createHash } from "node:crypto";
import { execFileSync } from "node:child_process";
import { readFileSync, readdirSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { decodeWaveform, waveformCsv } from "../web/fpga-wave.mjs";
import { series, seriesCsv, TICK } from "../web/fpga-depth.mjs";
import { volts } from "../web/fpga-data.mjs";
import { crc32 as clientCrc } from "../web/checksum.mjs";
const local=file=>new URL("../"+file,import.meta.url);

function record({mask=3, banks=2, length=1000, partial=false, old=false, interp=1}={}) {
  const tile=891, samples=tile+56032;
  const n=length*(mask===3?4:2)*banks;
  const a=Buffer.alloc(samples+n);
  const u=(i,x)=>a.writeUInt32BE(x,i), s=(i,x)=>a.writeUInt16BE(x,i);
  [50,841,tile,56032,samples,n,a.length].forEach((value,i)=>u(4*i,value));
  s(tile,203); s(tile+2,138); s(420,1);
  u(288,length); s(78,63); u(228,64); u(236,64);
  a[101]=mask&1; a[166]=mask>>1;
  for(let k=0;k<2;k++) {
    a.writeBigUInt64BE(2000000n,109+k*65);
    a.writeBigUInt64BE(k?1000000n:500000n,117+k*65);
    a.writeInt32BE(k?240:251,129+k*65);
  }
  a.writeBigUInt64BE(475000000000n*BigInt(interp),316);
  a.writeBigUInt64BE(475000000000n,324);
  let p=samples;
  for(let i=0;i<banks;i++) for(let k=0;k<2;k++) if(mask & 1<<k)
    for(let j=0;j<length;j++,p+=2) s(p, (j+18-2*k)%20 < 4 ? 19500+i : 8000+i);
  if(!old) {
    u(28,0x44535731);s(32,251);a[34]=24;a[35]=banks;
    a[86]=a[45]=+partial;a[44]=banks;
    u(40,0xbbaca8ce);u(36,crc32(a.subarray(samples)));
    u(46,crc32(a.subarray(0,samples)));
  }
  return a;
}

test("independent two-part checksums, endian conversion and captured calibration",()=>{
  assert.equal(clientCrc(new TextEncoder().encode("123456789")),0xcbf43926);
  for(const mask of [1,2,3]) for(const banks of [1,2,24,50]) {
    const source=record({mask,banks});
    assert.equal(clientCrc(source),crc32(source));
    const copy=Buffer.concat([Buffer.alloc(7),source]).subarray(7);
    const c=decodeWaveform(copy);
    assert.deepEqual(copy,source);
    assert.equal(c.h.captured,banks);
    assert.equal(c.h.enabled,mask);
    assert.equal(c.h.adcRate,475e6);
    assert.equal(c.native.legacy,false);
    for(let k=0;k<2;k++) {
      const row=c.traces.at(-1).full.channels[k];
      if(!(mask & 1<<k)) { assert.equal(row,null); continue; }
      assert.equal(row[5],19500+banks-1);
      const q=64*((k?240:251)+63);
      assert.equal(volts(c.h,k,q),k?1:.5);
      const s=series(c,{metric:"high",channel:k});
      assert.equal(s.stats.count,50*banks);
      assert.equal(s.q[0],4*TICK);
      assert.equal(s.sparseCount,0);
      assert.throws(()=>series(c,{set:"accepted"}),/статуса/);
    }
    const csv=waveformCsv(c,c.traces[0]);
    assert.match(csv,/grid_hz,adc_hz/);
    assert.equal(csv.trim().split("\n").length,1001);
    assert.match(seriesCsv(c,series(c)),/^format,bank,adc_hz/);
  }
});

test("incomplete Roll and sparse interpolation use the physical ADC interval",()=>{
  const early=decodeWaveform(record({partial:true,banks:1,length:25}));
  assert.equal(early.native.partial,true);
  assert.equal(early.h.samples,25);
  const old=decodeWaveform(record({old:true,banks:1}));
  assert.equal(old.native.legacy,true);
  const expanded=decodeWaveform(record({interp:40}));
  assert.equal(expanded.h.rate,19e9);
  assert.ok(expanded.native.interpolated);
  const s=series(expanded,{metric:"high"});
  assert.equal(s.sparseCount,100);
  assert.equal(s.stats.mean,4/19);
  const wide=decodeWaveform(record({mask:2,length:201000,banks:1}));
  const q=series(wide,{metric:"rise"});
  assert.ok(q.first.at(-1)>0xffffffff);
  assert.ok(q.q.every(width=>width===20*TICK));
});

test("truncated WAV, mismatched sizes, corrupted fields, descriptors, tile or payload",()=>{
  const fresh=record();
  for(const n of [0,27,42,841,1024,56922,fresh.length-1,500001])
    assert.throws(()=>decodeWaveform(n>fresh.length?new Uint8Array(n):fresh.subarray(0,n)),/WAV/);
  for(const i of [0,4,8,12,16,20,24,28,32,34,35,36,39,40,44,45,46,49,78,101,117,129,166,
    182,228,288,316,324,420,618,891,4176,56922,56923,fresh.length-1]) {
    const bad=Buffer.from(fresh);bad[i]^=1;
    assert.throws(()=>decodeWaveform(bad),/WAV/);
  }
  assert.throws(()=>decodeWaveform(record({banks:2,old:true})),/каналов/);
});

if(process.argv.includes("--arm")) test("ARM 0.2.7 and T10 metadata agree on frozen values for both inputs",()=>{
  execFileSync(process.env.PYTHON || "python",["-X","utf8","-B","-c",
    'import sys; sys.path[:0]=["tools","local/plus/pylib"]; from plus.gallery_test import main; main()',
    "--fixture","build/t10/waves"],{cwd:fileURLToPath(local(""))});
  const read=id=>decodeWaveform(readFileSync(local("build/t10/waves/"+id+".wav")));
  const fresh=read("stop"),old=read("legacy");
  assert.deepEqual(fresh.h.scale,[1e6,1e6]);
  assert.deepEqual(fresh.h.zero,[250,250]);
  assert.equal(fresh.h.samples,4752);
  assert.equal(fresh.h.captured,6);
  assert.equal(old.h.captured,1);
  assert.equal(old.native.available,6);
  assert.deepEqual(old.traces[0],fresh.traces[0]);
  const s=series(fresh,{metric:"delayRise"});
  const source=readFileSync(local("build/t10/waves/stop.wav"));
  // Read the displayed Q6 record directly. The leading sample from the
  // guard and the asymmetric filter responses differ from raw FSE2.
  const n=4752, reference=[];
  function rising(offset) {
    const row=Array.from({length:n},(_,i)=>source.readUInt16BE(offset+i*2));
    const level=Math.ceil((Math.min(...row)+Math.max(...row))/2);
    const found=[],swing=Math.max(...row)-Math.min(...row);
    for(let i=1;i<n;i++) if(row[i-1]<level && row[i]>=level &&
      row[i-1]<=level-.10*swing)
      found.push(Math.round(65536*(i-1+(level-row[i-1])/(row[i]-row[i-1]))));
    return found;
  }
  for(let bank=0;bank<6;bank++) {
    const at=source.readUInt32BE(16)+bank*n*4;
    const a=rising(at),b=rising(at+n*2);
    for(const x of a) for(const y of b)
      if(Math.abs(y-x)<10*TICK) reference.push(y-x);
  }
  assert.equal(reference.length,239);
  assert.deepEqual(s.q,reference);
  // 39 full periods in each of the five clean banks.
  assert.equal(s.q.filter(x=>Math.abs(x-4*TICK)<.002*TICK).length,195);
});

if(process.argv.includes("--archives")) test("locally recorded legacy archive, all codes and rate",()=>{
  const file=local("local/dpos350p/");
  const path=readdirSync(file,{withFileTypes:true}).filter(x=>x.isDirectory())
    .map(x=>new URL(x.name+"/files/Waveform/1.wav",file)).find(f=>{
      try{return createHash("sha256").update(readFileSync(f)).digest("hex")===
        "eed3ded6861b72794417ea0e4c9750ba40f7e1d218aca72f51159c5f20c76f15";}
      catch{return false;}
    });
  assert.ok(path,"Local legacy WAV fixture unavailable");
  const source=readFileSync(path);
  const c=decodeWaveform(source);
  const signals=c.traces[0].full.channels;
  assert.equal(signals[1],null);
  assert.ok(signals[0].every((x,i)=>x===source.readUInt16BE(56935+i*2)));
  assert.equal(c.h.samples,47504);
  assert.equal(c.h.rate,4750000);
  assert.equal(c.h.scale[0],200000);
  assert.equal(c.h.zero[0],251);
  assert.equal(c.native.available,2);
  assert.equal(c.h.captured,1);
});
