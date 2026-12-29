// Compare independent Studio views of the same synthetic integer-timed
// records. No instrument, external files, or assumptions about GEN timing.
import test from "node:test";
import assert from "node:assert/strict";
import { crossings, series, seriesCsv } from "../web/fpga-depth.mjs";
import { analyzeStepPair } from "../web/fpga-step.mjs";
import { maskPulses, suggestMask, testMask } from "../web/fpga-mask.mjs";
import { preparePulseRecord, recordPwmCsv } from "../web/pulse-record.mjs";
import { pulseThresholds } from "../web/pulse-analysis.mjs";
import { prepareReplay } from "../web/module-replay.mjs";

const near = (x,y,tol=1e-10) => assert.ok(Number.isFinite(x) && Math.abs(x-y)<=tol,
  "expected "+y+" ±"+tol+", got "+x);
const mod = (x,n) => ((x%n)+n)%n;

// Different offsets and scales map the two codes to the same 0…3.3 V.
function record(rate, a, b) {
  const h={samples:a.length,enabled:3,channel:0,unit:64,ydiv:63,rate,
    scale:[1008000,2016000],zero:[125,150],ready:true,frame:7,sequence:11,
    mode:1,requested:2,captured:1,accepted:1,latched:1,clipped:0};
  const channels=[a,b].map((xs,k)=>Uint16Array.from(xs,x=>h.zero[k]*64+(k?6600:13200)*x));
  const tracks=channels.map(crossings);
  const trace={index:0,frame:h.frame,sequence:h.sequence,latched:true,accepted:true,
    clip:[false,false],lo:tracks.map(t=>t.lo),hi:tracks.map(t=>t.hi),full:{channels,tracks}};
  return {h,traces:[trace],deep:true,synthetic:true};
}

test("PWM, timing, raw moments and CSV agree on two independent scales from 1 Hz to 40 MHz",()=>{
  let cases=0;
  for(const hz of [1,10,50,100,1000,1e4,1e5,1e6,2e6,5e6,10e6,20e6,40e6]) {
    const n=[400,200,80,40,20,8].find(n=>hz*n<=475e6);
    const rate=hz*n;
    for(const duty of [1,10,25,50,75,90,99]) for(const turn of [-.25,0,.25]) {
      const high=n*duty/100,low=n-high;
      if(!Number.isInteger(high)||Math.min(high,low)<2) continue;
      const x=Array.from({length:Math.max(n*10,320)},(_,i)=>+(i%n<high));
      const y=x.map((_,i)=>+(mod(i-n*turn,n)<low));
      const c=record(rate,x,y);
      const pwm=preparePulseRecord(c,c.traces[0]);
      const {ch1,ch2,phase_deg,delay_s}=pwm.result;
      assert.ok(ch1.valid && ch2.valid);
      near(phase_deg,-360*turn,1e-8);
      near(delay_s*hz,turn);
      for(const [ch,width] of [[ch1,high],[ch2,low]]) {
        near(ch.high_s*rate,width);
        near(ch.hz/hz,1);
        near(ch.duty,100*width/n);
        near(ch.low_v,0);
        near(ch.high_v,3.3);
      }
      for(const [metric,ticks] of Object.entries({high,low,rise:n,fall:n,stepRise:0,stepFall:0,delayRise:n*turn})) {
        const s=series(c,{metric});
        assert.ok(s.stats.count>=6);
        near(s.stats.mean*rate/1e9,ticks);
        assert.equal(s.stats.sigma,0);
        if(metric==="delayRise") {
          const [head,row]=seriesCsv(c,s).split("\r\n").map(r=>r.split(","));
          assert.equal(row[head.indexOf("synthetic")],"1");
          near(+row[head.indexOf("value_ns")]*hz/1e9,turn);
        }
      }
      const [head,row]=recordPwmCsv(pwm).split("\r\n").map(r=>r.split(";"));
      assert.equal(row[head.indexOf("synthetic")],"1");
      near(+row[head.indexOf("CH1_duty")],duty);
      near(+row[head.indexOf("CH2_duty")],100-duty);
      const {data}=prepareReplay(c);
      // The exact overlap follows from the lengths of intersections of
      // two periodic rectangles. This is independent of the sampled dot product.
      let overlap=0;
      for(const offset of [turn-1,turn,turn+1])
        overlap+=Math.max(0,Math.min(high,offset*n+low)-Math.max(0,offset*n));
      const d=duty/100;
      near(data.raw_dc1,3.3*d);
      near(data.raw_rms2,3.3*Math.sqrt(1-d));
      near(data.raw_ac1,3.3*Math.sqrt(d*(1-d)));
      near(data.raw_product,3.3**2*overlap/n);
      near(data.raw_cov,3.3**2*(overlap/n-d*(1-d)));
      near(data.raw_corr,(overlap/n-d*(1-d))/(d*(1-d)));
      ++cases;
    }
  }
  assert.equal(cases,243);
  console.log("Synthetic PWM pairs:",cases);
});

test("linear edge duration, slew and PWM threshold sensitivity agree across timebases",()=>{
  const n=400;
  for(const rate of [4e3,2e6,80e6,475e6]) for(const slope of [10,20,40]) {
    // Exact linear slopes. The two ramps cross the midpoint n/2 ticks apart.
    const a=Array.from({length:8*n},(_,i)=>Math.min(1,Math.max(0,Math.min(i%n-50,250+slope-i%n)/slope)));
    const c=record(rate,a,a);
    for(const channel of [0,1]) for(const percent of [10,20]) {
      const {rise,fall}=analyzeStepPair(c,{channel,percent});
      for(const [group,sign] of [[rise,1],[fall,-1]]) {
        assert.equal(group.stats.duration.count,8);
        near(group.stats.duration.mean*rate/1e9,slope*(1-percent/50));
        near(group.stats.slew.mean*1e6/rate,sign*3.3/slope);
      }
    }
    const {pair}=preparePulseRecord(c,c.traces[0]);
    const d=pulseThresholds(pair);
    for(const ch of [d.ch1,d.ch2]) near(ch.spread_s*rate,.4*slope);
    const input=maskPulses(c,0,true), ref=suggestMask(input);
    const opts={inputs:3,timeNs:0,mv:1,beforeNs:2e9/rate,tailNs:2e9/rate};
    const clean=testMask(input,input,ref,opts);
    assert.equal(clean.stats.pass,7);
    // One defect on CH2 alone. A two-code deviation lands exactly on
    // the 1 mV limit, while three codes must fail by 0.5 mV.
    const samples=c.traces[0].full.channels[1];
    samples[120]+=2;
    assert.equal(testMask(input,input,ref,opts).stats.fail,0);
    samples[120]++;
    const bad=testMask(input,input,ref,opts);
    assert.equal(bad.stats.fail,1);
    assert.equal(bad.stats.worst.worst.k,1);
    near(bad.stats.worst.peak,.5);
  }
});
