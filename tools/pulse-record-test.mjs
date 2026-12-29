// Independent PWM timing, calibration and source checks. Run with
// --archives for local T9 pairs, or --arm for card files from the guest.
import { test } from "node:test";
import assert from "node:assert/strict";
import { inflateSync, gunzipSync } from "node:zlib";
import { readFileSync, readdirSync } from "node:fs";
import { decodeArchive } from "../web/fpga-data.mjs";
import { decodeWaveform } from "../web/fpga-wave.mjs";
import { deepExample } from "../web/fpga-deep-demo.mjs";
import { stepExample } from "../web/fpga-step-demo.mjs";
import { analyzePulses, analyzePulseRecord } from "../web/pulse-analysis.mjs";
import { preparePulseRecord, pulseRecordIssue, recordPwmCsv, recordWaveCsv } from "../web/pulse-record.mjs";
import { stepWave } from "./fpga-step-fixture.mjs";

const local = file => new URL("../" + file, import.meta.url);
const fixture = src => decodeArchive(Uint8Array.from(inflateSync(Buffer.from(src,"base64"))).buffer);
const near = (x, y, tol = 1e-10) => assert.ok(Number.isFinite(x) && Math.abs(x - y) <= tol,
  "expected " + y + ", got " + x);
const fields = s => {
  assert.doesNotMatch(s, /NaN|undefined|Infinity|null/);
  const [header,line] = s.split("\r\n").map(l => l.split(";"));
  assert.equal(header.length, line.length);
  assert.equal(new Set(header).size, header.length);
  return Object.fromEntries(header.map((k,i) => [k,line[i]]));
};

// Piecewise-linear ramps cross the centre exactly at start and start+high.
// Half a period advance/lag is ambiguous, so avoid that exact boundary.
const period = 80, sampleHz = 19791666.667;
function train(start, high, n) {
  return Uint16Array.from({ length:n }, (_, i) => {
    const s = ((i - start) % period + period) % period;
    const edgeDistance = s < high ? Math.min(s,high-s) : -Math.min(s-high,period-s);
    return 12192 + 2016 * Math.max(-2, Math.min(2,edgeDistance));
  });
}
function capture({enabled = 3, high1 = 20, high2 = 56, delay = 16.25, n = 4098} = {}) {
  const h = {rate:sampleHz, enabled, unit:64, ydiv:63, samples:n, scale:[1e6,5e5], zero:[140,230]};
  const channels = [enabled & 1 ? train(14.25,high1,n) : null,
    enabled & 2 ? train(14.25+delay,high2,n) : null];
  const t = {frame:23, sequence:42, index:0, latched:true, accepted:true, full:{channels}};
  return {deep:true,h,traces:[t]};
}

test("true pulse timing from sub-sample ramps with non-integer rate, no nominal frequency", () => {
  let checked = 0;
  for (const delay of [-39.75,-19.5,0,.625,18.375,39.75]) for (const high1 of [12,25,48,68])
  for (const high2 of [15,29,60]) for (const edge of ["rising","falling","auto"]) {
    const c = capture({high1,high2,delay});
    const {pair,result:r} = preparePulseRecord(c,c.traces[0],edge);
    assert.equal(pair.rate, sampleHz); assert.equal(pair.hz,undefined);
    assert.equal(r.sequence,42);
    const shift = delay + (edge === "falling" ? high2 - high1 : 0);
    const cycles = shift / period - Math.round(shift / period);
    near(r.delay_s, cycles*period/sampleHz,1e-18);
    near(r.phase_deg,-360*cycles);
    assert.ok(r.matched >= 48);
    for (const [k,ch] of [r.ch1,r.ch2].entries()) {
      const high = k ? high2 : high1;
      assert.ok(ch.valid, ch.reason);
      near(ch.duty,100*high/period); near(ch.hz,sampleHz/period);
      near(ch.high_s,high/sampleHz,1e-18); near(ch.low_s,(period-high)/sampleHz,1e-18);
      const v = q => (q/64-(k?230:140)) * (k?.5:1) / 63;
      near(ch.low_v,v(8160)); near(ch.high_v,v(16224));
    }
    checked++;
  }
  assert.equal(checked,216);
});

test("a missing channel stays absent, single-channel phase and CSV never fabricate a partner", () => {
  for (const enabled of [1,2]) for (const edge of ["rising","falling","auto"]) {
    const c = capture({enabled}), item = preparePulseRecord(c,c.traces[0],edge);
    const r = item.result, absent = 3-enabled;
    assert.equal(item.pair["ch"+absent],null);
    assert.deepEqual(r["ch"+absent],{valid:false,reason:"disabled"});
    assert.equal(r.phase_deg,null); assert.equal(r.delay_s,null); assert.equal(r.matched,0);
    near(r["ch"+enabled].duty,enabled === 1 ? 25 : 70);
    assert.throws(() => analyzePulses(item.pair)); // Do not weaken the live interface.
    assert.throws(() => analyzePulseRecord({...item.pair,enabled:3}));
    assert.throws(() => analyzePulseRecord({...item.pair,enabled:0}));
    const v = fields(recordPwmCsv(item));
    assert.equal(v["CH"+absent+"_timing_edge"],"");
    assert.equal(v["CH"+absent+"_reason"],"disabled");
    assert.equal(v["CH"+enabled+"_timing_edge"],edge === "falling" ? "falling" : "rising");
    assert.equal(v.enabled_mask,String(enabled)); assert.equal(v.delay_s,""); assert.equal(v.phase_deg,"");
    const rows = recordWaveCsv(item).trim().split("\r\n").slice(1);
    assert.equal(rows.length,c.h.samples);
    for (const [i,row] of rows.entries()) {
      const cells = row.split(",");
      assert.equal(cells[7+absent],""); assert.equal(cells[9+absent],"");
      assert.equal(+cells[7+enabled],item.pair["ch"+enabled][i]);
    }
  }
});

test("FSE2 selects actual segment, sequence and retained earlier minimum, independent of preview buffers", () => {
  const c = fixture(deepExample);
  const first = preparePulseRecord(c,c.traces[0]), s = first.result;
  near(s.ch1.duty,100*32/120); near(s.ch2.duty,100*32/120);
  near(s.delay_s,4/475e6); near(s.phase_deg,-12);
  near(s.ch1.hz,475e6/120);
  const original = recordWaveCsv(first), csv = recordPwmCsv(first), f = fields(csv);
  assert.equal(f.synthetic,"1"); assert.equal(f.frame,"127"); assert.equal(f.segment,"1");
  assert.equal(f.boxcar,"1"); assert.equal(+f.sample_rate_hz,475e6);
  assert.equal(original.trim().split("\r\n").length,953);
  const fourth = preparePulseRecord(c,c.traces[3]);
  assert.match(fourth.detail,/Без триггера/);
  near(fourth.result.ch1.duty,100*(5*32+12)/(6*120));
  const hist = {...c.saved,frame:98,sequence:123,saved:true};
  const v = fields(recordPwmCsv(preparePulseRecord({...c,saved:hist},hist)));
  assert.equal(v.frame,"98"); assert.equal(v.sequence,"123"); assert.equal(v.saved,"1");
  c.h.rate=1; c.h.scale[0]=1; c.h.zero[1]=0;
  c.traces[0].full.channels[0].fill(0);
  c.traces[0].full.channels[1].fill(32192);
  assert.equal(recordWaveCsv(first),original); assert.equal(recordPwmCsv(first),csv);
  assert.deepEqual(analyzePulseRecord(first.pair),s);
  const second = fixture(stepExample);
  const rc = preparePulseRecord(second,second.traces[0]).result;
  near(rc.ch1.duty,50); near(rc.ch2.duty,50); near(rc.ch1.hz,5e5);
});

test("native waveform, optional CRC, exact Q6 grid, no fabricated trigger or boxcar", () => {
  for (const legacy of [false,true]) for (const channel of [0,1]) {
    const file = stepWave({channel,legacy,sample:i=>i%64<16?16000:8000});
    const c = decodeWaveform(file,"=filename.wav"), item = preparePulseRecord(c,c.traces[0]);
    const ch = item.result["ch"+(channel+1)];
    near(ch.hz,475e6/64); near(ch.duty,25); near(ch.low_v,0); near(ch.high_v,125/63);
    const v = fields(recordPwmCsv(item));
    assert.equal(v.format,legacy?"WAV":"DSW1"); assert.equal(v.partial_roll,legacy?"":"0");
    for (const f of ["synthetic","sequence","frame","saved","latched","accepted","boxcar"]) assert.equal(v[f],"");
    assert.doesNotMatch(recordPwmCsv(item),/filename/);
    const wave = recordWaveCsv(item).trim().split("\r\n");
    assert.equal(wave.length,1025);
    for(let i=0;i<1024;i++) {
      const fields = wave[i+1].split(",");
      near(+fields[3],i*1e9/475e6); assert.equal(+fields[7+channel],i%64<16?16000:8000);
      assert.equal(fields[8-channel],"");
    }
  }
});

test("interpolated grids, incomplete Roll, previews and missing data are refused before changing the view", () => {
  for(const [args,msg] of [[{factor:40},/растяжения/],[{partial:true},/Roll/],
    [{legacy:true,partial:true},/Roll/],[{n:8},/16/]]) {
    const c = decodeWaveform(stepWave(args));
    assert.match(pulseRecordIssue(c,c.traces[0]),msg);
    assert.throws(()=>preparePulseRecord(c,c.traces[0]),msg);
  }
  const c = capture(), t = c.traces[0];
  for(const h of [{samples:0},{samples:201001},{samples:17},{enabled:4},{rate:NaN},{scale:[0,1]},{unit:32}])
    assert.throws(()=>preparePulseRecord({...c,h:{...c.h,...h}},t));
  assert.throws(()=>preparePulseRecord({...c,deep:false},t));
  assert.throws(()=>preparePulseRecord(c,{...t}));
  t.full.channels[0][0] = 0;
  const r = preparePulseRecord(c,t).result;
  assert.equal(r.ch1.reason,"clipping"); assert.ok(r.ch2.valid); assert.equal(r.phase_deg,null);
  t.full.channels[0] = null;
  assert.throws(()=>preparePulseRecord(c,t));
});

test("long CH2-only record, no invented timing for flat, weak or unresolved signals", () => {
  const c = capture({enabled:2,n:201000});
  const t = c.traces[0], raw = t.full.channels[1];
  near(preparePulseRecord(c,t).result.ch2.hz,sampleHz/80);
  raw.fill(16000);
  assert.equal(preparePulseRecord(c,t).result.ch2.reason,"no-levels");
  for(let i=0;i<raw.length;i++) raw[i]=16000+(i%80<20?32:0);
  assert.equal(preparePulseRecord(c,t).result.ch2.reason,"low-signal");
  for(let i=0;i<raw.length;i++) raw[i]=16000+(i%80<1?8000:0);
  assert.equal(preparePulseRecord(c,t).result.ch2.reason,"unresolved-pulse");
});

if(process.argv.includes("--archives")) test("T9 post-decimation samples retain every archived measurement on the stored grid",()=>{
  const base = local("build/t9/");
  let pairs=0;
  for(const dir of readdirSync(base).filter(f=>/^t9[abc]-pulse-/.test(f))) {
    const file = name=>readFileSync(new URL(dir+"/"+name,base));
    const data=gunzipSync(file("sweep-pairs.gz")).toString().trim().split(/\r?\n/);
    const [head,...lines]=file("pulse.csv").toString().trim().split(/\r?\n/);
    assert.equal(data.length,lines.length);
    for(const [i,line] of data.entries()) {
      const t=JSON.parse(line), channels=[Uint16Array.from(t.ch1),Uint16Array.from(t.ch2)];
      // Replay already-decimated arrays as a saved grid. The original
      // boxcar is used only to label the independent ADC rate.
      const h={rate:t.rate,adcRate:t.rate*t.boxcar,unit:64,ydiv:63,enabled:3,samples:t.ch1.length,
        zero:[t.zero1/64,t.zero2/64],scale:[t.scale1,t.scale2].map(v=>v*64*63*1e6)};
      const trace={index:0,full:{channels}};
      const c={deep:true,h,traces:[trace],native:{format:"WAV",legacy:true,name:"fixture"}};
      const current=fields(recordPwmCsv(preparePulseRecord(c,trace,"rising")));
      const old=fields(head+"\r\n"+lines[i]+"\r\n");
      for(const [field,value] of Object.entries(old)) {
        if(field==="sequence" || field==="boxcar") continue;
        if(value && Number.isFinite(+value)) {
          assert.notEqual(current[field],"");
          near(+current[field],+value,1e-15+Math.abs(+value)*1e-12);
        } else assert.equal(current[field],value);
      }
      pairs++;
    }
  }
  assert.ok(pairs>=96); console.log("Matched archived pulse rows",pairs);
});

if(process.argv.includes("--arm")) test("guest legacy and DSW1 card files use the captured scales",()=>{
  for(const name of ["legacy","stop"]) {
    const c=decodeWaveform(readFileSync(local("build/t10/waves/"+name+".wav")));
    for(const trace of c.traces) {
      const item=preparePulseRecord(c,trace);
      assert.equal(item.pair.rate,c.h.rate);
      for(const k of [1,2]) {
        assert.deepEqual(item.pair["ch"+k],trace.full.channels[k-1]);
        near(item.pair["zero"+k],64*c.h.zero[k-1]);
        near(item.pair["scale"+k],c.h.scale[k-1]/(64*63*1e6));
      }
    }
  }
});
