// Full physical Q6 runs. No joining across bank boundaries. Use a forward
// threshold machine so the verification is independent of the ARM backscan.
export const TICK = 65536;
const SPARSE = 4*TICK;
export const MAX_WORDS = 201000;
export const MAX_BANK = 2*51000;

export function crossings(row) {
  let lo=65535, hi=0;
  for (let j=0; j<row.length; ++j) {
    if (row[j]<lo) lo=row[j];
    if (row[j]>hi) hi=row[j];
  }
  const clipped = !lo || hi>=32192;
  const quiet = !clipped && hi-lo < 512;
  const mid = quiet || clipped ? 0 : Math.ceil((hi+lo)/2);
  const band = Math.max(128,Math.ceil((hi-lo)/10));
  if (!mid) return {lo,hi,mid,quiet,clipped,edges:new Uint32Array(),rising:false};
  const stamps = row.length>65536 ? new Float64Array(row.length) : new Uint32Array(row.length);
  let state=0, rising=false, candidate=0, n=0;
  for (let i=0; i<row.length; ++i) {
    const y = row[i]-mid;
    if (!state) {
      if (Math.abs(y)>=band) {
        state = Math.sign(y);
        rising = state<0;
      }
      continue;
    }
    const x = row[i-1]-mid;
    if (state*x>0 && state*y<=0) candidate=(i-1)*TICK+Math.round(TICK*x/(x-y));
    if (state*y<=-band) {
      stamps[n++]=candidate;
      state=-state;
    }
  }
  return {lo,hi,mid,quiet,clipped,edges:stamps.subarray(0,n),rising};
}

function isRising(track,i) {
  return track.rising !== !!(i%2);
}

function checkWidths(t,track,limit) {
  const edges=track?.edges ?? [];
  let high=0, low=0, hits=0, best=0, start=0, positive=false;
  for (let i=1; i<edges.length; ++i) {
    const width=edges[i]-edges[i-1];
    if (width<limit) ++hits;
    const up=isRising(track,i-1);
    if (up && (!high || width<high)) high=width;
    if (!up && (!low || width<low)) low=width;
    if (!best || width<best) {
      best=width;
      start=edges[i-1];
      positive=up;
    }
  }
  return t.mid===(track?.mid ?? 0) && t.pulses===Math.max(0,edges.length-1) && t.hits===hits &&
    t.high===high && t.low===low && t.crossing===start && t.positive===positive;
}

// Disabled inputs have no words on the wire. Bounds are checked by the
// caller before any allocation. DataView also handles a non-native endian.
export function attachDepth(v,p,h,t,limit) {
  const channels=[null,null], tracks=[null,null];
  for (let k=0;k<2;++k) if (t.channels[k]) {
    const row=new Uint16Array(h.samples);
    for(let i=0;i<row.length;++i,p+=2) row[i]=v.getUint16(p,true);
    const track=crossings(row);
    if (track.lo!==t.lo[k] || track.hi!==t.hi[k] ||
        !t.channels[k].every((x,j)=>x===row[t.start+j]))
      throw new Error("FSE2. Не совпадают диапазон или фрагмент CH"+(k+1)+" сегмента "+(t.index+1)+".");
    channels[k]=row;
    tracks[k]=track;
  }
  if (!checkWidths(t,tracks[h.channel],limit))
    throw new Error("FSE2. Не совпали переходы или длительности сегмента "+(t.index+1)+".");
  t.full={channels,tracks};
  return p;
}

export const hasEarlierBank = h=>!!h.savedSequence &&
  (h.savedSequence!==h.sequence || h.savedFrame!==h.frame);

export function depthSize(h) {
  const bank=h.samples*(h.enabled===3?2:1);
  const frame=h.captured*bank;
  // beginEvents reserves the entire requested sweep before the first
  // segment, even when STOP leaves only a prefix in the archive.
  if (!h.ready || !h.enabled || h.invalid || bank>MAX_BANK || frame>MAX_WORDS ||
      h.requested*bank>MAX_WORDS)
    throw new Error("FSE2. Нет полного кадра для этой развёртки или конфигурации входов.");
  return [frame, hasEarlierBank(h)?bank:0];
}

export const metrics={
  rise:"Период ↑", fall:"Период ↓", high:"Длительность T+", low:"Длительность T−",
  stepRise:"Смена периода ↑", stepFall:"Смена периода ↓",
  delayRise:"Сдвиг фронтов ↑", delayFall:"Сдвиг фронтов ↓"
};

export function describe(q,rate) {
  const count=q.length;
  if (!count) return {count};
  let min=0, max=0, sum=0;
  for (let i=0;i<count;++i) {
    sum+=q[i];
    if (q[i]<q[min]) min=i;
    if (q[i]>q[max]) max=i;
  }
  // With <=201000 ADC words the sum is exact in binary64 even for the
  // maximum Q16.16 interval. Sum squared residuals in a second pass.
  const mean=sum/count, ns=1e9/(TICK*rate);
  let squares=0;
  for (let i=0;i<count;++i) squares+=(q[i]-mean)**2;
  const span=q[max]-q[min];
  const bins=new Uint32Array(Math.min(span+1,41,Math.ceil(Math.sqrt(count))));
  const bin=i=>span?Math.min(bins.length-1,Math.floor((q[i]-q[min])*bins.length/span)):0;
  for(let i=0;i<count;++i) ++bins[bin(i)];
  return {count,min,max,lo:q[min]*ns,hi:q[max]*ns,mean:mean*ns,span:span*ns,
    sigma:count>1?Math.sqrt(squares/count)*ns:null,bins,bin};
}

const sparse=(e,i,threshold)=>(i>0 && e[i]-e[i-1]<threshold) || (i+1<e.length && e[i+1]-e[i]<threshold);
const spacing=(e,i)=>Math.min(i>1?e[i]-e[i-2]:Infinity,i+2<e.length?e[i+2]-e[i]:Infinity);

// A delay is local to one pair of traces, with sign output minus input.
// Reject an ambiguous half-cycle and an unpaired edge at either end.
// This describes the nearest relative phase, not integer-cycle latency.
function pairEdges(a,b,up,add,threshold) {
  const x=a.edges, y=b.edges;
  let j=b.rising===up?0:1, unpaired=0;
  for(let i=a.rising===up?0:1;i<x.length;i+=2) {
    while(j+2<y.length && Math.abs(y[j+2]-x[i])<Math.abs(y[j]-x[i])) j+=2;
    if(j>=y.length || 2*Math.abs(y[j]-x[i])>=Math.min(spacing(x,i),spacing(y,j))) {
      ++unpaired;
      continue;
    }
    add(x[i],y[j],null,y[j]-x[i],sparse(x,i,threshold)||sparse(y,j,threshold));
  }
  return unpaired;
}

export function series(capture, {metric="rise", channel=capture.h.channel, set="all", selected}={}) {
  if (!capture.deep || !Object.hasOwn(metrics,metric) || ![0,1].includes(channel) ||
      !["all","one","accepted","timeout","rejected"].includes(set))
    throw new Error("Проверьте параметры расчёта по полным сегментам.");
  if(capture.native && !["one","all"].includes(set))
    throw new Error("В WAV нет статуса запуска отдельных банков.");
  const threshold=SPARSE*(capture.native?Math.max(1,capture.h.rate/capture.h.adcRate):1);
  const delay=metric.startsWith("delay"), step=metric.startsWith("step");
  const width=metric==="high" || metric==="low";
  const up=["rise","high","stepRise","delayRise"].includes(metric);
  const dataset=set==="one"?[selected]:capture.traces.filter(t=>set==="all" ||
    (set==="accepted"?t.accepted:set==="rejected"?t.latched&&!t.accepted:!t.latched));
  const bank=[],q=[],first=[],second=[],third=[],rough=[];
  let unpaired=0, rejected=0, usable=0, sparseCount=0;
  for (const t of dataset) {
    if (!t || !(capture.traces.includes(t) || capture.saved===t)) throw new Error("Выберите сегмент кадра.");
    const a=t.full.tracks[channel], b=t.full.tracks[1-channel];
    if (!a?.mid || delay && !b?.mid) { ++rejected; continue; }
    const before=q.length;
    const add=(start,stop,next,delta,coarse)=>{
      bank.push(t);
      first.push(start);
      second.push(stop);
      third.push(next);
      q.push(delta);
      rough.push(!!coarse);
      if (coarse) ++sparseCount;
    };
    if (delay) unpaired+=pairEdges(a,b,up,add,threshold);
    else {
      const e=a.edges, hop=width?1:step?4:2;
      for(let i=a.rising===up?0:1;i+hop<e.length;i+=2) {
        const d=e[i+hop]-e[i];
        let coarse=false;
        for(let j=i+1;j<=i+hop;++j) if (e[j]-e[j-1]<threshold) coarse=true;
        if (step) add(e[i],e[i+2],e[i+4],d-2*(e[i+2]-e[i]),coarse);
        else add(e[i],e[i+hop],null,d,coarse);
      }
    }
    if (q.length>before) ++usable;
  }
  const stats=describe(q,capture.h.rate);
  return {stats,channel,metric,bank,q,first,second,third,rough,sparseCount,unpaired,rejected,
    usable,records:dataset.length};
}

export function seriesCsv({h,synthetic,native},s) {
  const head=native?"format,bank,adc_hz,partial_roll":"synthetic,frame,sequence,bank,latched,accepted";
  const result=[head+",source,metric,first_q16,second_q16,third_q16,value_q16,value_ns,sparse,"+
    (native?"grid_hz":"rate_hz")];
  const ns=1e9/(TICK*h.rate);
  for(let i=0;i<s.q.length;++i) {
    const t=s.bank[i];
    const meta=native?[native.format,t.index+1,h.adcRate,native.legacy?"":+native.partial]:
      [+synthetic,t.frame,t.sequence,t.index+1,+t.latched,+t.accepted];
    result.push([...meta,s.channel+1,
      s.metric,s.first[i],s.second[i],s.third[i],s.q[i],s.q[i]*ns,+s.rough[i],h.rate].join(","));
  }
  return result.join("\r\n")+"\r\n";
}
