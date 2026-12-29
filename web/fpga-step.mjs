// Q6 transients and timed crossings. See docs/steps-t10-ru.md.
// Quantities on the horizontal axis are fractional grid indices until
// the last conversion to ns. A WAV grid can be finer than the ADC.
import { volts } from "./fpga-data.mjs";
import { MAX_WORDS } from "./fpga-depth.mjs";

const RAIL=503*64, MIN_SPAN=512, EPS=1e-8;
export const minStepSamples=5;
export const stepReasons={
  clip:"Перегрузка входа. Увеличьте В/дел.",
  quiet:"Малый размах. Уменьшите В/дел.",
  levels:"Нет двух устойчивых полок. Для синуса или треугольника выберите Min-Max. Известные уровни можно задать вручную.",
  none:"Нет подтверждённых переходов этого направления. Проверьте уровни и границы сегмента.",
  partial:"Не видно обоих порогов одного фронта.",
  repeat:"Между порогами несколько пересечений 50 %.",
  threshold:"Порог попал в область полки. Выберите полки или проверьте ручные уровни.",
  sparse:"Меньше пяти шагов дискретизации между порогами. Нужна более высокая частота выборки.",
  shortBefore:"Недостаточно данных до фронта для окна 3T.",
  shortAfter:"Недостаточно данных после фронта для окна 3T.",
  shortWindow:"Окно установления выходит за границы полки.",
  unstable:"Нет устойчивого входа в допуск до конца окна."
};
export const stepMetrics=["duration","slew","post","pre","settle"];

function split(values,level) {
  let a=0,b=values.length;
  while(a<b) {
    const m=(a+b)>>>1;
    if(values[m]<=level) a=m+1;
    else b=m;
  }
  return a;
}

// Hale & Wang (2009), section III. Integer order statistics avoid a
// histogram bin width. On equal-width intervals prefer the central one.
function shorth(sorted,a,b) {
  const count=Math.floor((b-a)/2)+1;
  let start=a,width=Infinity;
  for(let i=a;i+count<=b;i++) {
    const span=sorted[i+count-1]-sorted[i];
    if(span<width || (span===width && Math.abs(2*i+count-a-b)<Math.abs(2*start+count-a-b))) {
      start=i; width=span;
    }
  }
  let sum=0;
  for(let i=start;i<start+count;i++) sum+=sorted[i];
  return {value:sum/count,width};
}

export function stepLevels(row,minimum=minStepSamples) {
  if(row.length<2*minimum) return {error:"levels"};
  // Never sort a live capture or a Buffer view in place.
  const n=row.length;
  let sorted,total=0;
  if(n>=8192 && row instanceof Uint16Array) {
    // Q6 has only 32191 usable codes. Count exact codes, not rounded
    // histogram bins. The shorth and its tie-break use the same ranks.
    const counts=new Uint32Array(RAIL);
    let low=RAIL,high=0;
    for(let i=0;i<n;++i) {
      const x=row[i];
      if(!x || x>=RAIL) return {error:"clip"};
      ++counts[x];
      total+=x;
      if(x<low) low=x;
      if(x>high) high=x;
    }
    if(high-low<MIN_SPAN) return {error:"quiet"};
    if(counts[low]+counts[high]===n)
      return Math.min(counts[low],counts[high])<minimum?{error:"levels"}:{low,high};
    sorted=new Uint16Array(n);
    let j=0;
    for(let x=low;x<=high;++x) if(counts[x]) {
      const end=j+counts[x];
      while(j<end) sorted[j++]=x;
    }
  } else {
    sorted=new Uint16Array(row).sort();
    if(!sorted[0] || sorted[n-1]>=RAIL) return {error:"clip"};
    if(sorted[n-1]-sorted[0]<MIN_SPAN) return {error:"quiet"};
    for(let j=0;j<n;j++) total+=sorted[j];
  }
  // Seed the two means near the ends, ignoring isolated extreme codes.
  // The cut moves in the sorted list, so its prefix sum is incremental.
  let left=0,cut=0;
  let threshold=(sorted[minimum-1]+sorted[n-minimum])/2;
  for(let pass=0;pass<32;pass++) {
    const next=split(sorted,threshold);
    if(next<minimum || n-next<minimum) return {error:"levels"};
    if(next===cut) break;
    if(pass===31) return {error:"levels"};
    while(cut<next) left+=sorted[cut++];
    while(cut>next) left-=sorted[--cut];
    threshold=(left/cut+(total-left)/(n-cut))/2;
  }
  const a=shorth(sorted,0,cut), b=shorth(sorted,cut,n);
  const low=a.value,high=b.value,span=high-low;
  if(span<MIN_SPAN) return {error:"quiet"};
  // A sine or triangle has extrema but no well-defined two-state levels.
  if(Math.max(a.width,b.width)>.1*span) return {error:"levels"};
  return {low,high};
}

// Exact sampled range in this bank. No interpolation of the extrema,
// smoothing, fit to an assumed waveform or sharing with adjacent banks.
function rangeLevels(row) {
  let low=RAIL,high=0;
  for(let i=0;i<row.length;i++) {
    const y=row[i];
    if(!y || y>=RAIL) return {error:"clip"};
    if(y<low) low=y;
    if(y>high) high=y;
  }
  return high-low<MIN_SPAN?{error:"quiet"}:{low,high};
}

function snap(q) {
  const i=Math.round(q);
  return Math.abs(q-i)<EPS?i:q;
}

function instant(row,i,q,origin=0) {
  return (i-origin) + (q-row[i])/(row[i+1]-row[i]);
}

// Count full crossings after traversing the 40..60 % band. A visible
// midpoint at a cut end is retained for diagnosis as a partial transition.
// No implicit transition arrives from a preceding or a following bank.
function transitions(row,low,high,percent) {
  const span=high-low, center=snap((low+high)/2);
  const a=snap(low+.4*span), b=snap(high-.4*span);
  const n=row.length,mids=new Float64Array(n);
  let count=0,state=0,up=false,pending=false;
  for(let i=0;i<n;i++) {
    const y=row[i];
    if(!state) {
      if(y!==center) {
        up=y<center;
        state=up?-1:1;
      }
      continue;
    }
    const x=row[i-1];
    if(state<0 ? x<center && y>=center : x>center && y<=center) {
      if(!pending) mids[count]=instant(row,i-1,center);
      pending=true;
    }
    if(state<0 ? y<=a : y>=b) pending=false;
    if(state<0 ? y>=b : y<=a) {
      if(pending) ++count;
      state=-state;
      pending=false;
    }
  }
  if(pending && (state<0?row[n-1]>=center:row[n-1]<=center)) ++count;
  const first=new Float64Array(count),last=new Float64Array(count),repeated=new Uint8Array(count);
  const near=snap(low+span*percent/100),far=snap(high-span*percent/100);
  // Find the level instants nearest the midpoint. For a sample exactly
  // on a threshold plateau this uses the inner endpoint of the plateau.
  for(let i=0;i<count;i++) {
    const rising=up!==!!(i%2);
    const from=rising?near:far, to=rising?far:near;
    const min=i?Math.ceil(mids[i-1]):0,max=i+1<count?Math.floor(mids[i+1]):n-1;
    // Keep offsets local to this edge. Subtracting two large absolute
    // sample positions made identical pulses exhibit a spurious sigma.
    const origin=Math.floor(mids[i]);
    let j=origin;
    // Chatter can also happen before reaching the Schmitt band or just
    // after leaving it. Inspect the whole interval between references.
    while(j>=min && (rising?row[j]>from:row[j]<from)) {
      if(rising?row[j]>center:row[j]<center) repeated[i]=1;
      --j;
    }
    first[i]=j<min?NaN:instant(row,j,from,origin);
    j=Math.ceil(mids[i]);
    while(j<=max && (rising?row[j]<to:row[j]>to)) {
      if(rising?row[j]<center:row[j]>center) repeated[i]=1;
      ++j;
    }
    last[i]=j>max?NaN:instant(row,j-1,to,origin);
  }
  return {count,up,mids,repeated,first,last,center};
}

// Only a measured sample can be a peak. Keep the actual deviation for
// the cursor/CSV. Excursions inside the chosen state band count as zero.
function peak(row,start,end,level,sign,span,tolerance) {
  let x=Math.ceil(start-EPS);
  for(let j=x+1;j<=end+EPS;j++)
    if(sign*(row[j]-row[x])>0) x=j;
  const excess=Math.max(0,sign*(row[x]-level));
  return {x,percent:excess>span*tolerance/100+EPS?100*excess/span:0};
}

// A spike can put the 10/90 thresholds beyond the steady states. The
// next ripple, far from the 50% crossing, would then define the duration.
// A well-supported crossing needs no extra work. Otherwise check the
// chosen levels against the bank's state estimates once per pair. Keep
// manual and Min-Max thresholds as entered, even when timing is withheld.
function unsupported(record,edges,p,first,last) {
  const {row,low,high}=record, span=high-low;
  const near=low+span*p.percent/100, far=high-span*p.percent/100;
  const need=Math.ceil(minStepSamples/p.physical);
  const a=Math.floor(first), b=Math.floor(last)+1;
  const support=Math.max(3*need,b-a);
  if(a+1>=support && row.length>=b+support) {
    let j=0;
    for(;j<support;++j) {
      const x=row[a-j],y=row[b+j];
      if(p.rising?x>near+EPS || y<far-EPS:x<far-EPS || y>near+EPS) break;
    }
    if(j===support) return false;
  }
  const state=edges.states??=stepLevels(row,need);
  // A sine or triangle may only have extrema. No state was established
  // in that case, so leave a user's explicit reference levels intact.
  if(state.error) return false;
  const guard=span/512;
  return near<=state.low+guard || far>=state.high-guard;
}

function inspect(record,edges,i,p) {
  const {first,last,mids,count}=edges;
  const mid=mids[i],origin=Math.floor(mid);
  const a=origin+first[i],b=origin+last[i],length=last[i]-first[i];
  const {low,high,row}=record;
  const ev={record,mid,first:Number.isFinite(a)?a:null,last:Number.isFinite(b)?b:null,
    steps:null,duration:null,slew:null,post:null,pre:null,settle:null,
    before:null,after:null,stable:null,end:null,reason:null};
  if(ev.first==null || ev.last==null) ev.reason="partial";
  else {
    ev.steps=length*p.physical;
    if(edges.repeated[i]) ev.reason="repeat";
    else if(ev.steps+EPS<minStepSamples) ev.reason="sparse";
    else if(p.levelMode!=="auto" && unsupported(record,edges,p,a,b)) ev.reason="threshold";
  }
  if(ev.reason) return ev;
  const {rising,dt,tolerance,percent,window}=p;
  const sign=rising?1:-1,start=rising?low:high,finish=rising?high:low;
  const span=high-low;
  ev.duration=length*dt;
  ev.slew=sign*record.amplitude*(100-2*percent)*10/ev.duration; // V/µs
  // Extrema cannot define steady states. Measuring excursions beyond
  // them would misleadingly report zero for every waveform.
  if(record.rangeOnly) return ev;
  // Divide each plateau between neighbouring edges. An incomplete
  // neighbour is bounded conservatively by its midpoint.
  const left=i?(a+(Number.isFinite(last[i-1])?Math.floor(mids[i-1])+last[i-1]:mids[i-1]))/2:0;
  const right=i+1<count?(b+(Number.isFinite(first[i+1])?Math.floor(mids[i+1])+first[i+1]:mids[i+1]))/2:row.length-1;
  if(a-3*length>=left-EPS) {
    ev.before=peak(row,a-3*length,a,start,-sign,span,tolerance);
    ev.pre=ev.before.percent;
  }
  if(b+3*length<=right+EPS) {
    ev.after=peak(row,b,b+3*length,finish,sign,span,tolerance);
    ev.post=ev.after.percent;
  }
  // Work backwards from the last sample of the observation interval.
  // The first entrance alone is not settling. Require at least one
  // transition duration in-band after the final boundary crossing.
  if(b+window*length<=right+EPS) {
    ev.end=Math.floor(b+window*length+EPS);
    let j=ev.end;
    const band=span*tolerance/100;
    while(j>=Math.floor(mid) && Math.abs(row[j]-finish)<=band+EPS) --j;
    if(j>=0 && j<ev.end) {
      const bound=snap(finish+Math.sign(row[j]-finish)*band);
      const local=instant(row,j,bound,origin), x=origin+local;
      if(ev.end-x+EPS>=length && x>=mid) {
        ev.stable=x;
        ev.settle=(local-(mid===origin?0:instant(row,origin,edges.center,origin)))*dt;
      }
    }
  }
  return ev;
}

export function issues(ev) {
  if(ev.reason) return [ev.reason];
  if(ev.record.rangeOnly) return [];
  const errors=[];
  if(!ev.before) errors.push("shortBefore");
  if(!ev.after) errors.push("shortAfter");
  if(ev.settle==null) errors.push(ev.end==null?"shortWindow":"unstable");
  return errors;
}

function describe(events,key) {
  let count=0,min=-1,max=-1,mean=0,m2=0;
  for(let i=0;i<events.length;i++) {
    const v=events[i][key];
    if(v==null) continue;
    if(!count || v<events[min][key]) min=i;
    if(!count || v>events[max][key]) max=i;
    const diff=v-mean;
    mean+=diff/++count;
    m2+=diff*(v-mean);
  }
  return {count,min,max,mean:count?mean:null,sigma:count>1?Math.sqrt(Math.max(0,m2/count)):null};
}

function records(capture,set,selected) {
  if(set==="one") {
    if(selected && (capture.traces.includes(selected) || selected===capture.saved)) return [selected];
    throw new Error("Выберите сегмент текущей записи.");
  }
  if(set==="all") return capture.traces;
  if(capture.native || !["accepted","rejected","timeout"].includes(set))
    throw new Error("Для записи недоступен выбранный фильтр.");
  return capture.traces.filter(t=>set==="accepted"?t.accepted:set==="rejected"?t.latched&&!t.accepted:!t.latched);
}

export function analyzeSteps(capture,options) {
  return analyze(capture,options,false);
}

// Analyse both directions with one level estimate and one pass over
// the crossings. Only the two edges of the same high pulse are linked.
export function analyzeStepPair(capture,options) {
  return analyze(capture,options,true);
}

function analyze(capture,{channel=capture.h.channel,rising=true,percent=10,
  tolerance=2,window=5,set="all",selected,levels=null}={},both) {
  const {h,native}=capture;
  if(!capture.deep || ![0,1].includes(channel) || !(h.enabled&1<<channel))
    throw new Error("Нужен включённый вход полной записи FSE2 или WAV.");
  if(typeof rising!=="boolean" || ![10,20].includes(percent) || ![1,2,5,10].includes(tolerance) ||
     ![3,5,10].includes(window))
    throw new Error("Проверьте параметры измерения фронта.");
  const dt=1e9/h.rate,adc=native?h.adcRate:h.rate,physical=Math.min(1,adc/h.rate);
  if(!Number.isFinite(dt) || dt<=0 || !Number.isFinite(adc) || adc<=0 || h.unit!==64 || !(h.ydiv>0) ||
     !Number.isFinite(volts(h,channel,1)) || !(h.scale[channel]>0))
    throw new Error("Проверьте частоту и масштаб записи.");
  const q=v=>snap((h.zero[channel]+v*h.ydiv*1e6/h.scale[channel])*h.unit);
  const rangeOnly=levels==="minmax";
  let fixed=null;
  if(levels!=null && !rangeOnly) {
    if(!Array.isArray(levels) || levels.length!==2 || !levels.every(Number.isFinite))
      throw new Error("Задайте два числовых уровня в вольтах.");
    const low=q(levels[0]), high=q(levels[1]);
    if(!(low>0 && high<RAIL && high-low>=MIN_SPAN))
      throw new Error("Уровни должны помещаться в диапазон входа и давать заметный размах.");
    fixed={low,high};
  }
  const groups=(both?[true,false]:[rising]).map(up=>({
    capture,p:{channel,rising:up,percent,tolerance,window,set,levelMode:fixed?"manual":rangeOnly?"minmax":"auto",dt,adc,physical},
    banks:[],events:[]
  }));
  let words=0;
  for(const trace of records(capture,set,selected)) {
    const row=trace?.full?.channels?.[channel];
    if(!(row instanceof Uint16Array) || row.length!==h.samples || (words+=row.length)>MAX_WORDS)
      throw new Error("Не удалось прочитать все отсчёты выбранного входа.");
    const levels=trace.clip?.[channel] || fixed && row.some(y=>!y || y>=RAIL)?
      {error:"clip"}:rangeOnly?rangeLevels(row):fixed??stepLevels(row,Math.ceil((minStepSamples-1)/physical)+1);
    const banks=groups.map(g=>{
      const bank={trace,row,...levels,rangeOnly,offset:g.events.length,count:0};
      g.banks.push(bank);
      return bank;
    });
    if(levels.error) continue;
    const {low,high}=levels;
    const edges=transitions(row,low,high,percent);
    for(let k=0;k<groups.length;k++) {
      const {p,events}=groups[k],record=banks[k];
      record.lowV=volts(h,channel,low);
      record.highV=volts(h,channel,high);
      record.amplitude=(high-low)*h.scale[channel]/(h.unit*h.ydiv*1e6);
      for(let i=edges.up===p.rising?0:1;i<edges.count;i+=2) {
        const e=inspect(record,edges,i,p);
        const other=p.rising?i+1:i-1;
        if(both && other>=0 && other<edges.count)
          e.mate=banks[1-k].offset+Math.floor(other/2);
        events.push(e);
      }
      record.count=events.length-record.offset;
      if(!record.count) record.error="none";
    }
  }
  return both?{rise:summary(groups[0]),fall:summary(groups[1])}:summary(groups[0]);
}

function summary({capture,p,banks,events}) {
  const stats=Object.fromEntries(stepMetrics.map(k=>[k,describe(events,k)]));
  const counts={};
  for(const b of banks) if(b.error) counts[b.error]=(counts[b.error]??0)+1;
  let problems=0;
  for(const ev of events) {
    if(ev.reason) counts[ev.reason]=(counts[ev.reason]??0)+1;
    else if(ev.record.rangeOnly || ev.before && ev.after && ev.settle!=null) continue;
    else for(const key of issues(ev)) counts[key]=(counts[key]??0)+1;
    problems++;
  }
  return {capture,p,banks,events,stats,counts,problems};
}

// Columns contain only defined tokens and numbers. No file names or
// inferred trigger status for WAV. A rejected bank gets a diagnostic
// line. Sparse transitions retain bracketing indices but no invented T.
export function stepCsv({capture,p,banks,events},other) {
  const {h,native,synthetic}=capture;
  const rows=["format,synthetic,sequence,frame,segment,saved,latched,accepted,partial_roll,grid_hz,adc_hz,"+
    "channel,direction,first_pct,last_pct,tolerance_pct,window_t,levels,low_v,high_v,event,"+
    "start_sample,end_sample,t_first_ns,t_50_ns,t_last_ns,sample_intervals,duration_ns,slew_v_per_us,"+
    "pre_pct,post_pct,pre_extreme_v,post_extreme_v,t_pre_ns,t_post_ns,t_end_ns,settling_ns,"+
    "paired_event,paired_duration_ns,flags"];
  const a=p.rising?p.percent:100-p.percent;
  const ns=x=>x==null?null:x*p.dt;
  const flagIndex=rows[0].split(",").length-1;
  for(const bank of banks) {
    const {trace:t,offset,count,row}=bank;
    const prefix=[native?.format??"FSE2",native?null:+!!synthetic,t.sequence,t.frame,t.index+1,
      native?null:+!!t.saved,native?null:+!!t.latched,native?null:+!!t.accepted,
      native && !native.legacy?+native.partial:null,h.rate,p.adc,p.channel+1,p.rising?"rise":"fall",
      a,100-a,bank.rangeOnly?null:p.tolerance,bank.rangeOnly?null:p.window,p.levelMode,bank.lowV,bank.highV];
    if(bank.error) {
      rows.push([...prefix,...Array(flagIndex-prefix.length),bank.error].join(","));
      continue;
    }
    const v=peak=>peak?volts(h,p.channel,row[peak.x]):null;
    for(let i=offset;i<offset+count;i++) {
      const e=events[i],mate=other?.events[e.mate];
      rows.push([...prefix,i+1,e.first==null?null:Math.floor(e.first),e.last==null?null:Math.ceil(e.last),
        e.reason?null:ns(e.first),ns(e.mid),e.reason?null:ns(e.last),e.steps,e.duration,e.slew,
        e.pre,e.post,v(e.before),v(e.after),ns(e.before?.x),ns(e.after?.x),ns(e.end),e.settle,
        mate?e.mate+1:null,mate?.duration,issues(e).join("|")].join(","));
    }
  }
  return rows.join("\r\n")+"\r\n";
}
