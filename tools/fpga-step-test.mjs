// Compare with analytic ramps and RC steps, an independent ODE solver,
// the shipped ARM packet and, on request, private local T9 recordings.
import { test } from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { inflateSync,gunzipSync } from "node:zlib";
import { fileURLToPath } from "node:url";
import { existsSync,readFileSync,readdirSync } from "node:fs";
import { stepWave } from "./fpga-step-fixture.mjs";
import { decodeArchive } from "../web/fpga-data.mjs";
import { decodeWaveform } from "../web/fpga-wave.mjs";
import { deepExample } from "../web/fpga-deep-demo.mjs";
import { sineExample } from "../web/fpga-sine-demo.mjs";
import { stepExample } from "../web/fpga-step-demo.mjs";
import { analyzeSteps,analyzeStepPair,stepLevels,stepCsv,issues,stepMetrics } from "../web/fpga-step.mjs";

const local=file=>new URL("../"+file,import.meta.url);
const near=(x,y,tol=1e-8)=>assert.ok(Number.isFinite(x) && Math.abs(x-y)<=tol,"got "+x+" expected "+y+" ±"+tol);
const bytes=s=>inflateSync(Buffer.from(s,"base64"));
const from64=s=>decodeArchive(Uint8Array.from(bytes(s)).buffer);
const demo=from64(stepExample);
const levels=[0,1], dt=4, code=v=>Math.round(8000*(1+v));
const row=(f,n=1024)=>Uint16Array.from({length:n},(_,i)=>code(f(i)));
const ramp=(t=300,n=20)=>x=>Math.max(0,Math.min(1,(x-t)/n));
const invert=a=>Uint16Array.from(a,x=>24000-x);
function capture(...rows) {
  const traces=rows.map((r,index)=>({index,latched:!!(index%3),accepted:index%3===2,
    full:{channels:[r,invert(r)]},clip:[false,false]}));
  return {deep:true,h:{rate:250e6,enabled:3,channel:0,unit:64,ydiv:63,zero:[125,125],scale:[504000,504000],
    samples:rows[0].length},traces};
}
function event(a,options={}) {
  const s=analyzeSteps(capture(a),options);
  assert.equal(s.events.length,1,JSON.stringify(s.counts));
  return s.events[0];
}
function csv(s,other) {
  const [header,...lines]=stepCsv(s,other).trim().split(/\r\n/), fields=header.split(",");
  return lines.map(line=>{
    assert.doesNotMatch(line,/undefined|null|NaN|Infinity/);
    const v=line.split(",");
    assert.equal(v.length,fields.length);
    return Object.fromEntries(fields.map((f,i)=>[f,v[i]]));
  });
}

test("Q6 level estimates match exact sorted ranks across the counting-sort threshold",()=>{
  let seed=123;
  const random=()=>((seed=Math.imul(seed,1664525)+1013904223>>>0)>>>8);
  for(const n of [8191,8192,23752,51000,102000,201000]) {
    const samples=new Uint16Array(n+7).subarray(3,n+3);
    for(const minimum of [5,17]) {
      // An ordinary array keeps the comparison-sort implementation.
      const check=()=>{
        const copy=Array.from(samples);
        assert.deepEqual(stepLevels(samples,minimum),stepLevels(copy,minimum));
        assert.deepEqual(samples,Uint16Array.from(copy));
      };
      for(const count of [minimum-1,minimum]) {
        samples.fill(7000);
        samples.fill(7500,0,count);
        check();
        samples.fill(7512,0,count);
        check();
        samples.fill(6488,0,count);
        check();
      }
      for(let j=0;j<n;j++) samples[j]=8000+(j%49<13?16000:0)+random()%251;
      check();
      for(let j=0;j<n;j++) samples[j]=1+random()%32191;
      check();
      for(const rail of [0,32192,65535]) {
        samples[n-1]=rail;
        check();
      }
    }
  }
});

test("analytic ramp, 100 phases, both thresholds and signs, inner endpoints",()=>{
  for(let i=0;i<100;i++) for(const rising of [true,false]) for(const percent of [10,20]) {
    const t=300+i/100, channel=+!rising;
    const e=event(row(ramp(t)),{rising,channel,percent,tolerance:5});
    assert.deepEqual(issues(e),[]);
    assert.deepEqual([e.record.lowV,e.record.highV],levels);
    near(e.first,t+percent/5); near(e.mid,t+10); near(e.last,t+20-percent/5);
    near(e.duration,dt*(20-2*percent/5)); near(e.slew,(rising?1:-1)*1000/(20*dt));
    near(e.settle,9*dt); near(e.pre,0); near(e.post,0);
  }
  const a=row(ramp());
  a.fill(code(.1),296,303); a.fill(code(.9),318,325);
  const e=event(a);
  near(e.first,302); near(e.last,318); near(e.mid,310);
});

test("exponential RC, analytic log ratios for transition and settling from 50%",()=>{
  for(const tau of [20,40,80]) for(const tolerance of [1,2,5,10])
  for(const percent of [10,20]) for(const rising of [true,false]) {
    const t=1200.32;
    const a=row(i=>1-Math.exp(-Math.max(i-t,0)/tau),4096);
    const e=event(a,{tolerance,percent,window:10,channel:+!rising,rising});
    assert.deepEqual(issues(e),[]);
    const theory=dt*tau*Math.log((100-percent)/percent);
    near(e.mid,t+tau*Math.LN2,.02);
    near(e.duration,theory,dt*.08);
    // Half a code on the exponential tail, plus the interpolation error.
    near(e.settle,dt*tau*Math.log(50/tolerance),dt*(.03+.000065*tau*100/tolerance));
    near(e.pre,0); near(e.post,0);
  }
});

test("limited pre/post windows, tolerance boundary, repeated crossings into tolerance",()=>{
  const a=row(ramp());
  a[254]=code(-.075); a[366]=code(1.25);
  a[253]=code(-.40); a[367]=code(1.30);
  a[370]=code(1.08); a[371]=code(1); a[372]=code(.98);
  a[399]=code(.95);
  for(const rising of [true,false]) {
    const e=event(a,{rising,channel:+!rising});
    assert.deepEqual(issues(e),[]);
    near(e.pre,7.5); near(e.post,25);
    near(e.before.x,254); near(e.after.x,366);
    near(e.stable,370.75); near(e.settle,60.75*dt); near(e.end,398);
    const tight=event(a,{rising,channel:+!rising,window:3});
    assert.equal(tight.settle,null); assert.deepEqual(issues(tight),["unstable"]);
  }
  const b=row(ramp());
  b[280]=code(-.02); b[330]=code(1.02);
  const e=event(b);
  near(e.pre,0); near(e.post,0); near(e.stable,319.6);
  b[382]=code(1.20); // Last entry, but less than one T of quiet data.
  assert.deepEqual(issues(event(b)),["unstable"]);
});

test("partial edge, short window, near pulses, chatter and minimum resolution",()=>{
  for(const t of [-9,-5,1008,1012,1013]) {
    const e=event(row(ramp(t)),{levels});
    assert.deepEqual(issues(e),["partial"]);
    for(const k of stepMetrics) assert.equal(e[k],null);
  }
  const e=event(row(ramp(1)),{levels});
  assert.deepEqual(issues(e),["shortBefore"]); near(e.duration,64);
  const late=event(row(ramp(951)),{levels});
  assert.deepEqual(issues(late),["shortWindow"]);
  near(late.post,0); assert.equal(late.end,null);
  const short=event(row(x=>ramp()(x)-ramp(360)(x)),{levels});
  assert.deepEqual(issues(short),["shortAfter","shortWindow"]);
  const noisy=row(ramp());
  noisy[311]=code(.49);
  assert.deepEqual(issues(event(noisy)),["repeat"]);
  for(const [j,v] of [[307,.55],[313,.45]]) {
    const bounce=row(ramp()); bounce[j]=code(v);
    for(const rising of [true,false]) {
      const e=event(bounce,{rising,channel:+!rising});
      assert.deepEqual(issues(e),["repeat"]);
    }
  }
  const sparse=event(row(ramp(128,1)));
  assert.deepEqual(issues(sparse),["sparse"]); near(sparse.steps,.8);
  assert.equal(sparse.duration,null); assert.equal(sparse.slew,null);
  const exact=event(row(ramp(200,6.25)));
  near(exact.steps,5); near(exact.duration,20);
});

test("stable levels under isolated extreme codes, no mutation or false clipping on a second channel",()=>{
  const a=row(ramp());
  a[6]=100; a[30]=31000;
  const before=a.slice();
  assert.deepEqual(stepLevels(a),{low:8000,high:16000});
  const spikes=analyzeSteps(capture(a));
  assert.equal(spikes.counts.sparse,1);
  near(spikes.stats.duration.mean,64);
  assert.deepEqual(a,before);
  for(const bad of [0,32192]) {
    const r=before.slice(); r[0]=bad;
    assert.equal(stepLevels(r).error,"clip");
    assert.equal(analyzeSteps(capture(r),{levels}).counts.clip,1);
  }
  const c=capture(row(ramp()));
  c.traces[0].clip[1]=true;
  assert.equal(analyzeSteps(c).events.length,1);
  assert.equal(analyzeSteps(c,{channel:1}).counts.clip,1);
  assert.equal(stepLevels(row(()=>.03)).error,"quiet");
  assert.equal(stepLevels(row(i=>i/1024)).error,"levels");
  assert.equal(stepLevels(row(x=>.5+.45*Math.sin(x/16))).error,"levels");
  assert.equal(analyzeSteps(from64(sineExample)).counts.levels,8);
  const pwm=analyzeSteps(from64(deepExample));
  assert.deepEqual(pwm.counts,{clip:1,quiet:2,sparse:147});
  assert.equal(pwm.stats.duration.count,0);
  assert.ok(csv(pwm).filter(x=>x.flags==="sparse").every(x=>
    +x.end_sample- +x.start_sample===1 && !x.t_first_ns && !x.duration_ns && !x.slew_v_per_us));
});

test("Min-Max sine vs arcsine, triangle vs slope, for both signs and threshold pairs",()=>{
  const span=16384;
  for(const period of [32,64,128,256,512,1024,2048]) for(const sine of [false,true]) {
    // Sample the peaks exactly. These powers-of-two triangle periods
    // give integer Q6 values everywhere and a known 2.048 V swing.
    const r=Uint16Array.from({length:period*3},(_,i)=>{
      const phase=i%period/period;
      const u=sine?(1-Math.cos(2*Math.PI*phase))/2:1-Math.abs(2*phase-1);
      return 4096+Math.round(span*u);
    });
    const c=capture(r);
    for(const percent of [10,20]) {
      const fraction=percent===10?0.8:0.6;
      const target=sine?period*Math.asin(fraction)/Math.PI:fraction*period/2;
      // On [-1,1], rounding contributes <=1/span. The linear interpolant
      // adds <=max|sin''|/8 over a unit sample interval. Bound both
      // inverse-sine roots with the smallest slope in this interval.
      const delta=1/span+(2*Math.PI/period)**2/8;
      const error=sine?period/Math.PI*delta/Math.sqrt(1-(fraction+delta)**2):1e-10;
      const pair=analyzeStepPair(c,{levels:"minmax",percent});
      for(const s of [pair.rise,pair.fall]) {
        assert.equal(s.events.length,3); assert.equal(s.problems,0);
        assert.equal(s.stats.duration.count,3); assert.equal(s.stats.post.count,0);
        near(s.banks[0].lowV,-.488); near(s.banks[0].highV,1.56);
        for(const [i,e] of s.events.entries()) {
          near(e.mid,(i+(s.p.rising?0.25:0.75))*period);
          near(e.steps,target,error); near(e.duration,target*dt,error*dt);
          near(e.slew*e.duration,(s.p.rising?1:-1)*2048*fraction);
          assert.equal(e.pre,null); assert.equal(e.post,null); assert.equal(e.settle,null);
          assert.deepEqual(issues(e),[]);
        }
      }
    }
  }
});

test("Min-Max and manual thresholds cannot time the return from an earlier ring",()=>{
  for(const peak of [24,128,512]) for(const overshoot of [.05,.10,.15,.25]) {
    const damping=-Math.log(overshoot)/Math.PI;
    const step=u=>{
      const a=Math.PI*Math.max(u,0);
      return 1-Math.exp(-a*damping)*(Math.cos(a)+damping*Math.sin(a));
    };
    function solve(level) {
      let a=0,b=1;
      for(let j=0;j<48;j++) {
        const c=(a+b)/2;
        if(step(c)<level) a=c; else b=c;
      }
      return (a+b)/2;
    }
    const r=row(i=>{
      const x=(i-.41)/peak;
      return step(x-2)-step(x-15)+step(x-28)-step(x-41);
    },52*peak+30);
    const c=capture(r);
    for(const channel of [0,1]) for(const percent of [10,20])
    for(const selected of ["minmax",levels,[-overshoot,1+overshoot]]) {
      const pair=analyzeStepPair(c,{channel,percent,levels:selected});
      const margin=selected===levels?0:overshoot;
      const a=percent/100*(1+2*margin)-margin;
      if(a<0) {
        for(const s of [pair.rise,pair.fall]) {
          assert.equal(s.stats.duration.count,0);
          assert.equal(s.stats.slew.count,0);
          assert.ok(s.counts.threshold);
          assert.ok(s.events.every(e=>e.reason==="threshold" || e.reason==="partial"));
        }
        assert.ok(csv(pair.rise,pair.fall).every(e=>!e.duration_ns && !e.paired_duration_ns));
      } else {
        const theory=dt*peak*(solve(1-a)-solve(a));
        for(const s of [pair.rise,pair.fall]) {
          assert.equal(s.stats.duration.count,2);
          for(const e of s.events) near(e.duration,theory,dt*(.15+.001*peak));
        }
      }
    }
  }
});

test("Min-Max keeps long RC and piecewise-linear transitions with asymmetric slopes",()=>{
  for(const width of [64,512,2048]) for(const kind of ["rc","straight","shoulder"]) {
    const rise=u=>kind==="rc"?-Math.expm1(-u):
      kind==="straight"?Math.min(u,1):Math.min(3*u,.75+(u-.25)/3,1);
    const r=row(i=>{
      const t=i/width-2;
      return t<0?0:t<13?rise(t):1-rise(t-13);
    },28*width);
    for(const percent of [10,20]) for(const channel of [0,1]) {
      const p=percent/100;
      const ref=kind==="rc"?Math.log((1-p)/p):kind==="straight"?1-2*p:1-3*p-p/3;
      const pair=analyzeStepPair(capture(r),{channel,percent,levels:"minmax"});
      for(const s of [pair.rise,pair.fall]) {
        assert.equal(s.stats.duration.count,1);
        near(s.events[0].duration,dt*width*ref,dt*(.04+width*.0008));
      }
    }
  }
});

test("Min-Max references belong to one bank, selected channel and source, including CSV",()=>{
  const rows=[[1200,5200],[10000,22000],[7000,17000]].map(([low,high],index)=>
    Uint16Array.from({length:1024},(_,i)=>low+(high-low)*
      (ramp(100,20+10*index)(i)-ramp(500,40)(i))));
  const before=rows.map(r=>r.slice()), c=capture(...rows);
  const opts={levels:"minmax"}, all=analyzeStepPair(c,opts);
  const exported=csv(all.rise,all.fall);
  for(const [i,b] of all.rise.banks.entries()) {
    const one=analyzeSteps(c,{...opts,set:"one",selected:c.traces[i]});
    const other=analyzeSteps(c,{...opts,channel:1,set:"one",selected:c.traces[i]});
    near(b.low,rows[i][0]); near(b.high,rows[i][300]);
    near(one.banks[0].low,b.low); near(one.banks[0].high,b.high);
    near(other.banks[0].low,24000-b.high); near(other.banks[0].high,24000-b.low);
    near(one.events[0].duration,(20+10*i)*.8*dt);
    near(other.events[0].duration,40*.8*dt);
    const r=exported[i];
    assert.equal(r.levels,"minmax"); assert.equal(r.flags,"");
    near(+r.low_v,b.lowV); near(+r.high_v,b.highV);
    near(+r.duration_ns,one.events[0].duration);
    near(+r.paired_duration_ns,other.events[0].duration);
    for(const f of ["tolerance_pct","window_t","pre_pct","post_pct","settling_ns"])
      assert.equal(r[f],"");
  }
  assert.deepEqual(rows,before);
});

test("Min-Max retains clipping, resolution, source and physical depth checks",()=>{
  const opts={levels:"minmax"}, rampRow=row(ramp()), edge=capture(rampRow);
  for(const rail of [0,503*64,65535]) {
    const clipped=rampRow.slice(); clipped[clipped.length-1]=rail;
    assert.equal(analyzeSteps(capture(clipped),opts).counts.clip,1);
  }
  edge.traces[0].clip[0]=true;
  assert.equal(analyzeSteps(edge,opts).counts.clip,1);
  near(analyzeSteps(edge,{...opts,channel:1,rising:false}).events[0].duration,64);
  assert.equal(analyzeSteps(capture(row(()=>.03)),opts).counts.quiet,1);
  assert.throws(()=>analyzeSteps({...edge,deep:false},opts));
  assert.throws(()=>analyzeSteps({...edge,h:{...edge.h,samples:512}},opts));
  assert.throws(()=>analyzeSteps(capture(row(ramp(),201001)),opts));
  for(const factor of [1,40]) {
    const c=decodeWaveform(stepWave({factor}),"grid.wav");
    const e=analyzeSteps(c,opts).events[0];
    near(e.steps,16/factor);
    if(factor===1) near(e.duration,16e9/475e6);
    else { assert.equal(e.duration,null); assert.deepEqual(issues(e),["sparse"]); }
  }
  const sine=analyzeStepPair(from64(sineExample),opts);
  assert.equal(sine.rise.stats.duration.count,2975);
  assert.equal(sine.fall.stats.duration.count,2973);
  assert.equal(sine.rise.counts.partial,1); assert.equal(sine.fall.counts.partial,4);
});

test("segment isolation, trigger subsets, explicit saved event, Welford stats and CSV",()=>{
  const c=capture(row(()=>0),row(()=>1),row(ramp(200,10)),row(ramp(200,30)));
  c.saved={...c.traces[2],saved:true,frame:21};
  const s=analyzeSteps(c);
  assert.equal(s.banks.length,4); assert.equal(s.events.length,2);
  assert.deepEqual(s.stats.duration,{count:2,min:0,max:1,mean:64,sigma:32});
  for(const [set,n] of [["accepted",1],["rejected",0],["timeout",1]])
    assert.equal(analyzeSteps(c,{set}).events.length,n);
  const fixed=analyzeSteps(c,{levels,set:"one",selected:c.saved});
  assert.equal(fixed.events.length,1); assert.equal(fixed.stats.duration.sigma,null);
  const saved=csv(fixed)[0];
  assert.equal(saved.saved,"1"); assert.equal(saved.frame,"21"); assert.equal(saved.levels,"manual");
  const values=csv(s);
  assert.deepEqual(values.map(x=>x.flags),["quiet","quiet","",""]);
  near(+values[2].duration_ns,32); near(+values[3].t_50_ns,860);
  near(+values[3].start_sample,203); near(+values[3].end_sample,227);
  assert.equal(values[0].event,"");
  assert.equal(analyzeSteps(c,{levels}).counts.none,2);
});

test("paired display links only the two sides of the same high pulse, even at cut bank ends",()=>{
  const a=row(x=>1-ramp(100)(x)+ramp(300)(x)-ramp(650,30)(x)+ramp(900)(x));
  const b=row(x=>1-ramp(70)(x)+ramp(240,15)(x)-ramp(700)(x));
  const c=capture(a,b);
  for(const percent of [10,20]) {
    const {rise,fall}=analyzeStepPair(c,{percent});
    assert.deepEqual(rise.events.map(e=>e.mate),[1,undefined,3]);
    assert.deepEqual(fall.events.map(e=>e.mate),[undefined,0,undefined,2]);
    assert.deepEqual(rise.stats,analyzeSteps(c,{percent}).stats);
    assert.deepEqual(fall.stats,analyzeSteps(c,{percent,rising:false}).stats);
    const rows=csv(rise,fall);
    assert.equal(rows[0].paired_event,"2"); assert.equal(rows[2].paired_event,"4");
    near(+rows[0].paired_duration_ns,dt*30*(1-percent/50));
    assert.equal(rows[1].paired_duration_ns,"");
    const down=csv(fall,rise);
    assert.equal(down[0].paired_event,""); assert.equal(down[2].paired_event,"");
    assert.equal(down[3].paired_event,"3"); near(+down[3].paired_duration_ns,dt*15*(1-percent/50));
  }
});

test("WAV/DSW1 physical rate and saved grid never interchanged",()=>{
  for(const factor of [1,2,4,40]) {
    const c=decodeWaveform(stepWave({factor,partial:true}),"=untrusted.wav");
    const s=analyzeSteps(c), e=s.events[0];
    near(e.steps,16/factor); near(e.mid,323);
    if(factor<4) near(e.duration,16e9/(475e6*factor));
    else { assert.equal(e.reason,"sparse"); assert.equal(e.duration,null); }
    const v=csv(s)[0];
    assert.equal(v.partial_roll,"1"); assert.equal(v.format,"DSW1");
    assert.equal(v.channel,"2"); near(+v.grid_hz,475e6*factor); near(+v.adc_hz,475e6);
    assert.ok(!v.frame && !v.sequence && !v.saved && !v.latched && !v.accepted && !v.synthetic);
    assert.doesNotMatch(stepCsv(s),/untrusted/);
    assert.throws(()=>analyzeSteps(c,{set:"accepted"}));
    assert.throws(()=>analyzeSteps(c,{channel:0}));
  }
});

test("invalid options, wrong source, bad scales and missing words are rejected",()=>{
  const c=capture(row(ramp()));
  for(const bad of [{set:"other"},{set:"one",selected:{}},{rising:1},{channel:2},
    {tolerance:0},{window:Infinity},{percent:30},{levels:[1,0]},{levels:[0,.001]},
    {levels:[-2,1]},{levels:[0,Infinity]},{levels:[0,1,2]}])
    assert.throws(()=>analyzeSteps(c,bad));
  assert.throws(()=>analyzeSteps({...c,deep:false}));
  for(const bad of [{rate:0},{rate:NaN},{scale:[-1,2]},{samples:512},{enabled:2},{unit:-1},{ydiv:0}])
    assert.throws(()=>analyzeSteps({...c,h:{...c.h,...bad}}));
  assert.throws(()=>analyzeSteps(capture(row(ramp(),201001))));
});

test("offsets above 16 bits and maximum-length switching at every sample",()=>{
  const e=event(row(ramp(149000),201000));
  near(e.mid,149010); near(e.stable,149019.6);
  const c=capture(row(x=>x%2,201000)), start=performance.now();
  const s=analyzeSteps(c);
  console.log("201000 samples, 100500 unresolved rises in",Math.round(performance.now()-start),"ms");
  assert.equal(s.events.length,100500);
  assert.equal(s.counts.sparse,100500);
  near(s.events.at(-1).mid,200998.5);
});

test("identical pulses at different offsets produce zero spread, including fractional instants",()=>{
  const c=capture(row(x=>ramp(180.37,18)(x%720)-ramp(504.9,22)(x%720),201000));
  for(const rising of [true,false]) {
    const s=analyzeSteps(c,{rising,levels:[.0047,.993],tolerance:5});
    for(const k of stepMetrics) {
      assert.ok(s.stats[k].count>=278);
      assert.equal(s.stats[k].sigma,0);
    }
  }
});

// Fourth-order integration in the dimensionless time w0*t. The input
// generator uses a closed-form response. We never invoke its sample().
function advance(y,damping,h) {
  const g=(v,u)=>1-v-2*damping*u;
  const [v,u]=y;
  const p=u, a=g(v,p), q=u+a*h/2, b=g(v+p*h/2,q);
  const r=u+b*h/2, c=g(v+q*h/2,r), s=u+c*h, d=g(v+r*h,s);
  y[0]+=h*(p+2*q+2*r+s)/6;
  y[1]+=h*(a+2*b+2*c+d)/6;
}
test("every physical ARM word vs an independent numerical solution and ADC quantization",()=>{
  assert.equal(demo.synthetic,true);
  assert.equal(demo.h.rate,475e6); assert.equal(demo.h.samples,4752);
  assert.equal(demo.traces.length,8);
  let words=0;
  for(const t of demo.traces) for(const [k,samples] of t.full.channels.entries()) {
    const start=162+t.index/8+22*k, omega=.102+.004*t.index;
    for(let edge=-1;start+475*edge<samples.length;edge++) {
      const first=start+475*edge, y=[0,0];
      const z=t.index===3 && edge===4?.30:.49+.02*(t.index%4);
      let prev=0;
      for(let x=Math.ceil(first);x<Math.min(first+475,samples.length);x++) {
        const elapsed=x-first;
        if(!k) for(let m=0;m<16;m++) advance(y,z,omega*(elapsed-prev)/16);
        prev=elapsed;
        if(x<0) continue;
        const v=k?1-Math.pow(Math.exp(-1/14),elapsed):y[0]+.065*Math.exp(-((elapsed-461)**2)/18);
        const adc=Math.round(edge%2?202-57*v:145+57*v);
        assert.equal(samples[x],128*(adc-20),"segment "+t.index+" channel "+k+" at "+x);
        words++;
      }
    }
  }
  assert.equal(words,76032);
});

test("damped peak vs the analytic maximum, deliberate outlier and RC on channel 2",()=>{
  for(const rising of [true,false]) {
    const s=analyzeSteps(demo,{rising});
    assert.equal(s.events.length,40);
    for(const [i,e] of s.events.entries()) {
      const bank=Math.floor(i/5);
      const z=rising && i===17?.30:.49+.02*(bank%4);
      near(e.post,100*Math.exp(-Math.PI*z/Math.sqrt(1-z*z)),1);
      near(e.pre,6.5,1);
      near(e.record.amplitude,114/63);
    }
    const rc=analyzeSteps(demo,{channel:1,rising});
    for(const e of rc.events) {
      near(e.duration,14*Math.log(9)*1e9/475e6,3);
      near(e.settle,14*Math.log(25)*1e9/475e6,10);
      near(e.pre,0); near(e.post,0);
    }
  }
  const s=analyzeSteps(demo);
  assert.equal(s.stats.post.max,17); near(s.events[17].post,100*21/57);
  assert.equal(s.stats.settle.count,39);
  assert.equal(s.problems,1);
  assert.deepEqual(issues(s.events[17]),["unstable"]);
  const v=csv(s)[17];
  assert.equal(v.flags,"unstable"); assert.equal(v.segment,"4"); assert.equal(v.event,"18");
  assert.equal(v.synthetic,"1"); near(+v.post_extreme_v,156/63);
  const longer=analyzeSteps(demo,{window:10});
  assert.equal(longer.stats.settle.count,40);
  near(longer.events[17].settle,183.495,.002);
});

if(process.argv.includes("--arm")) test("regenerated ARM RAW8 and EP0 bytes match the built-in example",()=>{
  const script="import sys; sys.path[:0]=['tools','local/plus/pylib']; "+
    "from plus.step_demo import capture,OUT; sys.stdout.buffer.write(capture(OUT.read_bytes()))";
  const raw=execFileSync(process.env.PYTHON || "python",["-X","utf8","-B","-c",script],
    {cwd:fileURLToPath(local("")),windowsHide:true});
  assert.ok(raw.equals(bytes(stepExample)),"Rebuild plus.step_demo --demo if the guest format was changed intentionally");
});

// Independent threshold crossings at nominal 0/3.3 V. The historical
// captures include 1 % duty cycles, so quartile thresholds are unsuitable.
function voltageOracle(row,rising,zero,scale) {
  const a=rising?zero:zero+3.3/scale, d=(rising?3.3:-3.3)/scale;
  let x10,x50;
  const events=[];
  for(let i=1;i<row.length;i++) {
    const x=(row[i-1]-a)/d,y=(row[i]-a)/d;
    if(x<.1 && y>=.1) x10=i-(y-.1)/(y-x);
    if(x<.5 && y>=.5) x50=i-(y-.5)/(y-x);
    if(x<.9 && y>=.9 && x10!=null && x50!=null) {
      events.push({mid:x50,steps:i-(y-.9)/(y-x)-x10});
      x10=x50=null;
    }
  }
  return events;
}

if(process.argv.includes("--archives")) test("local T9 archive with independent nominal 3.3 V crossings and legacy WAV",()=>{
  const base=local("build/t9/");
  const files=readdirSync(base).filter(f=>/^t9[abc]-pulse-/.test(f));
  let pairs=0,count=0,min=Infinity,max=0,max50=0;
  for(const dir of files) {
    const data=gunzipSync(readFileSync(new URL(dir+"/sweep-pairs.gz",base))).toString();
    for(const line of data.trim().split(/\r?\n/)) {
      const t=JSON.parse(line), channels=[Uint16Array.from(t.ch1),Uint16Array.from(t.ch2)];
      const h={rate:t.rate,unit:64,ydiv:63,enabled:3,samples:t.ch1.length,zero:[t.zero1/64,t.zero2/64],
        scale:[t.scale1,t.scale2].map(v=>v*64*63*1e6)};
      const c={deep:true,h,traces:[{index:0,full:{channels}}]};
      pairs++;
      for(const channel of [0,1]) for(const rising of [true,false]) {
        const nominal=voltageOracle(channels[channel],rising,channel?t.zero2:t.zero1,channel?t.scale2:t.scale1);
        const s=analyzeSteps(c,{channel,rising});
        assert.equal(s.events.length,nominal.length);
        for(const [i,e] of s.events.entries()) {
          assert.equal(e.reason,"sparse"); assert.equal(e.duration,null);
          near(e.mid,nominal[i].mid,.05); near(e.steps,nominal[i].steps,.4);
          max50=Math.max(max50,Math.abs(e.mid-nominal[i].mid));
          count++; min=Math.min(min,e.steps); max=Math.max(max,e.steps);
        }
      }
    }
  }
  console.log({pairs,count,min,max,max50});
  assert.ok(pairs>=96 && count>=3840);
  const wave=readdirSync(local("local/dpos350p/")).map(
    f=>local("local/dpos350p/"+f+"/files/Waveform/1.wav")).find(existsSync);
  const record=decodeWaveform(readFileSync(wave));
  assert.equal(record.native.legacy,true);
  assert.equal(analyzeSteps(record).counts.levels,1);
  // The legacy grid has several spurious roots near the extrema.
  // Independently enumerate intercepts of each of the three horizontal
  // lines, then associate the closest ones on either side of each 50 %.
  const raw=record.traces[0].full.channels[record.h.channel];
  const lo=raw.reduce((a,b)=>Math.min(a,b)), hi=raw.reduce((a,b)=>Math.max(a,b));
  for(const percent of [10,20]) for(const rising of [true,false]) {
    const s=analyzeSteps(record,{levels:"minmax",percent,rising});
    const roots=p=>{
      const points=[], target=rising?lo+(hi-lo)*p:hi-(hi-lo)*p;
      for(let j=1;j<raw.length;j++) {
        const x=raw[j-1],y=raw[j];
        if(rising?x<target && target<=y:x>target && target>=y) points.push(j-(y-target)/(y-x));
      }
      return points;
    };
    const mids=roots(.5), starts=roots(percent/100), ends=roots(1-percent/100);
    assert.equal(s.events.length,mids.length);
    assert.equal(s.stats.duration.count,rising?9:10);
    for(const [i,t] of mids.entries()) {
      const begin=starts.findLast(x=>x<t), end=ends.find(x=>x>t);
      near(s.events[i].mid,t);
      if(begin==null || end==null) assert.equal(s.events[i].reason,"partial");
      else near(s.events[i].duration,(end-begin)*1e9/record.h.rate,1e-7);
    }
  }
});
