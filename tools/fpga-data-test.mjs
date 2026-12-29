// Client checks against captured guest EP0 packets, including signed ADC data.
import { test } from "node:test";
import assert from "node:assert/strict";
import { inflateSync } from "node:zlib";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { eventExample } from "../web/fpga-demo.mjs";
import { alignBanks, alignedCsv, bankCsv, sampleCsv, crc32, decodeArchive, readCapture, readModule, volts } from "../web/fpga-data.mjs";

const data = Uint8Array.from(inflateSync(Buffer.from(eventExample, "base64")));
const capture = decodeArchive(data.buffer);
const traces = 16+144+896;
function fixCrc(file) {
  new DataView(file.buffer).setUint32(8,crc32(file.subarray(12)),true);
  return file;
}
function fakeLink(callback) {
  const calls = [];
  const device = {
    async controlTransferIn(s, n) {
      const expected = {recipient:"interface",requestType:"vendor",index:0,request:0x60,value:s.value};
      assert.deepEqual(s,expected);
      calls.push(s.value);
      assert.equal(n,s.value===2?144:s.value===3?896:1072);
      const start = s.value===2?16:s.value===3?160:traces+(s.value===4?24:s.value-256)*1072;
      const view = new DataView(data.buffer,start,n);
      return callback?.(s.value, view) ?? {status:"ok",data:view};
    }
  };
  return {device,calls};
}

test("ARM-emitted DME1, DSE1, DTR1 and both physical sample streams", () => {
  const {h,mod,traces,saved} = capture;
  assert.equal(h.frame,127);
  assert.equal(h.captured,24);
  assert.equal(h.accepted,20);
  assert.equal(h.rate,475e6);
  assert.equal(h.division,5e-9);
  assert.equal(h.pulses,294);
  assert.equal(h.hits,1);
  assert.equal(h.best,3);
  assert.equal(h.clipped,1<<7);
  assert.equal(mod.frame,h.frame);
  assert.deepEqual(mod.rows.map(v=>v.value),[21,1,12e9/475e6,1]);
  assert.ok(saved && !saved.latched && !saved.accepted && saved.positive);
  assert.equal(saved.ns,12e9/475e6);
  assert.equal(saved.check,"verified");
  assert.equal(traces[9].check,"none");
  assert.deepEqual(saved.channels,traces[h.best].channels);
  assert.ok(traces[9].latched && !traces[9].accepted && traces[9].quiet);
  assert.ok(!traces[14].latched && traces[14].quiet);
  for (const [k,p] of saved.channels.entries()) for (let j=0; j<256; ++j) {
    const x = saved.start+j-476-4*k;
    const width = !k && x>=120 && x<240 ? 12 : 32;
    const high = ((x%120+120)%120)<width;
    const raw = (k?(high?20600:8000):(high?23984:9824))+3;
    assert.equal(p[j],raw);
    assert.ok(Math.abs(volts(h,k,p[j]) - (raw-16000)/4032)<1e-14);
  }
  assert.equal(bankCsv(capture).trim().split("\n").length,25);
  const csv = sampleCsv(capture,saved).trim().split("\n");
  assert.equal(csv.length,257);
  assert.equal(Number(csv[256].split(",")[7]),255e9/475e6);
});

test("aligned banks preserve every raw code, relative sample time and channel skew", () => {
  const {h,traces,saved} = capture, ref = traces[3];
  for (const t of [saved,null,traces[7],traces[9],traces[14]]) assert.equal(alignBanks(capture,t),null);
  const group = alignBanks(capture,ref);
  assert.equal(group.points.length,21);
  assert.deepEqual(group.range,[{min:9824,max:24007},{min:8000,max:20623}]);
  assert.equal(group.min,12e9/h.rate);
  assert.equal(group.max,32e9/h.rate);
  assert.equal(group.zero,122.5);
  for (const {t,shift} of group.points) {
    for (let k=0; k<2; ++k) {
      const row=t.channels[k];
      // Locate the nearest actual jump from low to high without using the
      // reported midpoint or time. The second input is delayed by 4 ticks.
      const rises=row.flatMap((v,i)=>i && v-row[i-1]>10000 ? [i-.5+shift] : []);
      assert.ok(rises.includes(122.5+4*k));
    }
  }
  const csv = alignedCsv(capture,ref,group).trim().split("\r\n").map(line=>line.split(","));
  const keys = csv.shift();
  assert.equal(csv.length,21*256);
  assert.equal(new Set(keys).size,keys.length);
  for (const [i,row] of csv.entries()) {
    const t=group.points[Math.floor(i/256)].t, j=i%256;
    const field = name=>+row[keys.indexOf(name)];
    assert.equal(row.length,keys.length);
    assert.equal(field("selected"),+(t.index===3));
    assert.equal(field("bank_sample"),t.start+j);
    assert.equal(field("ch1_q6"),t.channels[0][j]);
    assert.equal(field("ch2_q6"),t.channels[1][j]);
    const offset=j-(t.index===3?122.5:112.5);
    assert.equal(field("relative_tick_q16"),65536*offset);
    assert.equal(field("time_from_edge_ns"),offset*1e9/h.rate);
  }
  const pair=[ref,{...traces[0],crossing:traces[0].crossing-385}];
  assert.equal(alignBanks({h,traces:pair},ref),null);
  const fake={h,traces:[pair[1],null,null,ref]};
  assert.equal(alignBanks(fake,ref).points[0].shift,10+385/65536);
  for(const change of [{frame:h.frame-1},{sequence:h.sequence+1},{positive:false},{clip:[false,true]}])
    assert.equal(alignBanks({h,traces:[{...pair[1],...change},null,null,ref]},ref),null);
});

test("one header pins all bank requests and preserves the standalone module serial", async () => {
  const link = fakeLink();
  const live = await readCapture(link);
  assert.deepEqual(live.traces,capture.traces);
  assert.deepEqual(live.saved,capture.saved);
  assert.deepEqual(live.mod,capture.mod);
  assert.equal(live.synthetic,false);
  assert.equal(capture.synthetic,true);
  assert.deepEqual(link.calls,[3,2,...Array.from({length:24},(_,i)=>256+i),4]);
  assert.deepEqual(decodeArchive(live.buffer),live);
  assert.equal(crc32(new TextEncoder().encode("123456789")),0xcbf43926);
});

test("unavailable firmware, cancellation while reading and an older module", async () => {
  const abort = new AbortController();
  const link = fakeLink(value=>{if(value===257) abort.abort();});
  await assert.rejects(readCapture(link,abort.signal), {name:"AbortError"});
  assert.deepEqual(link.calls,[3,2,256,257]);
  await assert.rejects(readCapture(fakeLink(()=>({status:"stall"}))), /T10/);
  const blank = fakeLink((id,v)=>{
    const view = new DataView(new ArrayBuffer(v.byteLength));
    view.setUint32(0,id===2?0x444d4531:0x44534531);
    if(id===3) for (const p of [71,124]) view.setUint8(p,255);
    return {status:"ok",data:view};
  });
  const result = await readCapture(blank);
  assert.equal(result.h.ready,false);
  assert.equal(result.mod.status,0);
  assert.deepEqual(blank.calls,[3,2]);
});

test("truncated files, CRC, invalid mode, ring, masks and inconsistent metadata", () => {
  for (const n of [0,15,160,1055,1056,data.length-1,data.length+1]) {
    const altered = new Uint8Array(n);
    altered.set(data.subarray(0,n));
    assert.throws(()=>decodeArchive(altered.buffer));
  }
  const changed = data.slice();
  changed[1500] ^= 0x40;
  assert.throws(()=>decodeArchive(changed.buffer), /контрольная сумма/);
  for (const [pos,value] of [[16+4,20],[16+5,9],[16+24,0x1b],[16+39,65],[160+64,4],[160+69,25],
    [160+67,29],[160+67,37],[160+70,23],[160+71,0],[160+72,0],[160+128+1,254],[traces+4,200],[traces+8,177],
    [traces+14,0xff],[traces+18,0],[traces+49,255],[data.length-1072+12,15]]) {
    const file = data.slice();
    assert.notEqual(file[pos],value);
    file[pos]=value;
    assert.throws(()=>decodeArchive(fixCrc(file).buffer),undefined,"offset "+pos);
  }
  const bad = new DataView(data.slice(16,160).buffer);
  bad.setFloat64(104,NaN,true);
  assert.throws(()=>readModule(bad));
  // Keep the new ADC code within both extrema. Even with a valid CRC
  // the retained copy must match the source from the same frame.
  const copy = data.slice();
  const level = copy.length-1072+48;
  const sample = new DataView(copy.buffer);
  sample.setUint16(level,sample.getUint16(level,true)+1,true);
  assert.throws(()=>decodeArchive(fixCrc(copy).buffer),/копия события/);
});

test("valid CRC and matching table/trace descriptors do not prove the waveform", () => {
  const first = capture.traces[0];
  assert.ok(first.positive && first.check==="verified");
  const sample = Math.floor(first.crossing/65536)-first.start;
  for (const [offset,delta] of [[24,1],[24,-1],[16,1],[16,65536],[28,1]]) {
    const file = data.slice(), v = new DataView(file.buffer);
    for (const base of [160+128,traces+16])
      v.setUint32(base+offset,v.getUint32(base+offset,true)+delta,true);
    assert.throws(()=>decodeArchive(fixCrc(file).buffer),/DTR1, переходы/);
  }
  for (const [i,value] of [
    [sample,first.lo[0]+1], [sample+1,first.hi[0]-1],
    [sample+9,first.lo[0]], [sample+32,first.hi[0]-1],
    [sample+33,first.lo[0]+1], [sample+50,first.hi[0]]
  ]) {
    const file = data.slice(), v = new DataView(file.buffer);
    v.setUint16(traces+48+2*i,value,true);
    assert.throws(()=>decodeArchive(fixCrc(file).buffer),/DTR1, переходы/);
  }
  // A plateau around M can straddle the right boundary. Verify the
  // brackets, never claim to have seen the missing hysteresis crossing.
  const file = data.slice(), v = new DataView(file.buffer);
  for (let i=sample+32; i<256; ++i)
    v.setUint16(traces+48+2*i,first.mid+(i===sample+32 ? 1 : -1),true);
  assert.equal(decodeArchive(fixCrc(file).buffer).traces[0].check,"brackets");
});

if (process.argv.includes("--arm")) test("Studio parses every acquisition in the ARM bank matrix",()=>{
  const text=execFileSync(process.env.PYTHON || "python",["-X","utf8","-B","-c",[
    "import sys,base64",
    "sys.path[:0]=['tools','local/plus/pylib']",
    "from plus.events_test import OUT,PLUS_SHA,sha,matrix,long_previews",
    "from plus.event_stop_test import capture_stop",
    "image=OUT.read_bytes()",
    "assert sha(image)==PLUS_SHA",
    "print('LONG',base64.b64encode(long_previews(image)).decode())",
    "print('STOP',base64.b64encode(capture_stop(image)).decode())",
    "matrix(image,True,lambda data: print('FSE',base64.b64encode(data).decode()))"
  ].join("\n")],{cwd:fileURLToPath(new URL("../",import.meta.url)),encoding:"utf8",
    windowsHide:true,maxBuffer:8<<20});
  const records = text.split(/\r?\n/).filter(row=>row.startsWith("FSE "));
  const stop = text.split(/\r?\n/).find(row=>row.startsWith("STOP "));
  const frozen = decodeArchive(Uint8Array.from(Buffer.from(stop.slice(5),"base64")).buffer);
  assert.ok(frozen.h.stopped && frozen.mod.stopped && !frozen.h.armed && frozen.h.triggeredStop);
  assert.equal(frozen.h.savedIndex,3);
  assert.equal(frozen.saved.accepted,false);
  assert.equal(records.length,68);
  let banks=0, intervals=0, checks={};
  for (const row of records) {
    const file=Uint8Array.from(Buffer.from(row.slice(4),"base64"));
    const {h,saved,traces,synthetic}=decodeArchive(file.buffer);
    assert.ok(synthetic && h.ready && !h.limit && saved);
    assert.deepEqual(saved.channels,traces[h.best].channels);
    for (const {check} of traces) checks[check] = (checks[check] || 0)+1;
    banks+=h.captured;
    intervals+=h.pulses;
  }
  assert.equal(banks,784);
  assert.equal(intervals,87604);
  assert.ok(checks.verified);
  const record = text.split(/\r?\n/).find(row=>row.startsWith("LONG "));
  const long = decodeArchive(Uint8Array.from(Buffer.from(record.slice(5),"base64")).buffer);
  assert.deepEqual(long.traces.map(t=>t.check),[...Array(8).fill("verified"),...Array(16).fill("leading")]);
  for (const t of long.traces) {
    const {points} = alignBanks(long,t);
    assert.equal(points.length,12);
    assert.ok(points.every(x=>x.t.index%2===t.index%2));
  }
  console.log("Preview consistency",checks,"plus 8 complete and 16 partial pulses");
});
