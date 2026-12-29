// Time and voltage mask on physical paired ADC records. Only the reference
// is interpolated. The samples being tested stay on their original grid.
import { TICK } from "./fpga-depth.mjs";

const ns = capture=>1e9/capture.h.rate;
const SPARSE=4*TICK, MAX_CHECKS=4_000_000;
const clamp=(x,lo,hi)=>Math.max(lo,Math.min(x,hi));
const step=(h,k)=>h.scale[k]/(1000*h.ydiv*h.unit);   // mV per Q6 count
const zero=(h,k)=>h.zero[k]*h.unit;
const available=(h,k)=>(h.enabled & 1<<k)!==0;

export function maskPulses(capture, sync, positive) {
  if (!capture?.deep) throw new Error("Для проверки нужен полный кадр FSE2.");
  if (![0,1].includes(sync) || !available(capture.h,sync))
    throw new Error("Выберите включённый канал синхронизации.");
  const banks=capture.traces.map(t=>{
    const track=t.full.tracks[sync], pulses=[];
    for (let i=track.rising===positive?0:1; i+1<track.edges.length; i+=2) {
      const q=track.edges[i], width=track.edges[i+1]-q;
      pulses.push({t,q,width,ordinal:pulses.length+1});
    }
    const reason=track.clipped?"clip"+(sync+1):track.quiet?"quiet":!pulses.length?"edges":"";
    return {t,pulses,reason};
  });
  return {capture,sync,positive,banks};
}

// Prefer a common duration and a pulse near the selected bank's center.
// The user still has to decide whether it is a good reference.
export function suggestMask(source, preferred, inputs=1<<source.sync) {
  const {capture,banks}=source;
  const usable=banks.flatMap(b=>b.t.clip.some((clip,k)=>clip && inputs & 1<<k)?[]:
    b.pulses.filter(p=>p.width>=SPARSE && p.q>=TICK && p.q+p.width<=(capture.h.samples-2)*TICK));
  if (!usable.length) return null;
  const sorted=usable.map(p=>p.width).sort((a,b)=>a-b);
  const median=sorted[Math.floor(sorted.length/2)];
  const center=(capture.h.samples-1)*TICK/2;
  const score=p=>Math.abs(p.width-median)*4+(preferred && p.t.index!==preferred.index?2:0)+
    Math.abs(p.q+p.width/2-center)/center;
  return usable.reduce((a,b)=>score(b)<score(a)?b:a);
}

export function maskDefaults(source, ref) {
  const {capture}=source, clock=ns(capture);
  const spare=Math.min(ref.q/TICK, capture.h.samples-1-(ref.q+ref.width)/TICK);
  const dt=spare>=2?1:0;
  const pad=clamp(Math.floor(spare-dt),1,8);
  const trim=x=>Number(x.toPrecision(12));
  return {mv:10,timeNs:trim(dt*clock),beforeNs:trim(pad*clock),tailNs:trim(pad*clock)};
}

// Fixed integer interior of a sliding interval. Two monotone queues give
// the minimum and maximum for every possible start in linear time.
function windows(row,w) {
  if (w===1) return [row,row];
  const low=new Uint16Array(row.length-w+1), high=new Uint16Array(low.length);
  const up=new Uint32Array(row.length), down=new Uint32Array(row.length);
  let a=0,b=0,c=0,d=0;
  for(let i=0;i<row.length;i++) {
    while(a<b && up[a]<=i-w) ++a;
    while(c<d && down[c]<=i-w) ++c;
    while(a<b && row[up[b-1]]>=row[i]) --b;
    while(c<d && row[down[d-1]]<=row[i]) --d;
    up[b++]=down[d++]=i;
    if(i+1>=w) {
      low[i+1-w]=row[up[a]];
      high[i+1-w]=row[down[c]];
    }
  }
  return [low,high];
}

function lerp(row,x) {
  const i=Math.floor(x);
  return x===i?row[i]:row[i]+(x-i)*(row[i+1]-row[i]);
}

// A linear interpolant reaches extrema at its vertices or the two ends of
// the requested interval. Evaluate both ends even for sub-sample margins.
export function envelope(row,radius) {
  if(!Number.isFinite(radius) || radius<0 || 2*radius>row.length-1)
    throw new RangeError("Временной допуск не помещается в эталон.");
  const w=Math.max(1,Math.floor(2*radius));
  const [low,high]=windows(row,w);
  return (x,out)=>{
    const a=clamp(x-radius,0,row.length-1), b=clamp(x+radius,0,row.length-1);
    const left=lerp(row,a), right=lerp(row,b);
    let lo=Math.min(left,right), hi=Math.max(left,right);
    let i=Math.ceil(a);
    const last=Math.floor(b);
    if(i+w-1<=last) {
      lo=Math.min(lo,low[i]);
      hi=Math.max(hi,high[i]);
      i+=w;
    }
    for(;i<=last;i++) {
      lo=Math.min(lo,row[i]);
      hi=Math.max(hi,row[i]);
    }
    out[0]=lo; out[1]=hi;
  };
}

const reasonFor=(t,channels)=>{
  for (const k of channels) if (t.clip[k]) return "clip"+(k+1);
  return "";
};

function checkOptions(source,template,ref,options) {
  const {mv,timeNs,beforeNs,tailNs,inputs}=options;
  const h=source.capture.h, r=template.capture.h;
  if (source.sync!==template.sync || source.positive!==template.positive)
    throw new Error("Эталон и запись должны иметь одинаковый источник и полярность.");
  if (!ref || template.banks[ref.t.index]?.pulses[ref.ordinal-1]!==ref || ref.width<SPARSE)
    throw new Error("Выберите эталонный импульс длиной от четырёх шагов АЦП.");
  if (![1,2,3].includes(inputs) || (inputs & h.enabled & r.enabled)!==inputs)
    throw new Error("Проверяемые входы должны быть включены в обеих записях.");
  const channels=[0,1].filter(k=>inputs & 1<<k);
  if (reasonFor(ref.t,channels)) throw new Error("В эталонном сегменте есть перегрузка выбранного входа.");
  if (![mv,timeNs,beforeNs,tailNs].every(x=>Number.isFinite(x) && x>=0 && x<=1e9))
    throw new RangeError("Введите неотрицательные допуски и размеры окна.");
  const clock=ns(template.capture), period=ns(source.capture);
  if (Math.min(beforeNs,tailNs)<Math.max(period,clock)*(1-1e-10))
    throw new RangeError("С каждой стороны нужен запас минимум в один шаг обеих записей.");
  const margin=clock*1e-9;
  if (beforeNs+timeNs>clock*ref.q/TICK+margin ||
      tailNs+timeNs>clock*(r.samples-1-(ref.q+ref.width)/TICK)+margin)
    throw new RangeError("Окно с допуском выходит за эталон. Выберите другой импульс или сузьте окно.");
  return channels;
}

export function testMask(source,template,ref,options) {
  const channels=checkOptions(source,template,ref,options);
  const {mv,timeNs,beforeNs,tailNs}=options;
  const h=source.capture.h, r=template.capture.h;
  const referenceStep=ns(template.capture), targetStep=ns(source.capture);
  const widthNs=ref.width/TICK*referenceStep, endNs=widthNs+tailNs;
  const rows=[], skipped=[];
  const maxSamples=Math.floor((beforeNs+endNs)/targetStep)+2;
  let checks=0;
  for(const bank of source.banks) {
    const reason=bank.reason || reasonFor(bank.t,channels);
    if(reason) {
      skipped.push({t:bank.t,reason});
      continue;
    }
    for(const p of bank.pulses) {
      // A template from the test set is not a successful comparison.
      if(p.t===ref.t && p.q===ref.q) continue;
      const origin=p.q/TICK;
      const left=origin-beforeNs/targetStep, right=origin+endNs/targetStep;
      const first=Math.max(0,Math.ceil(left-1e-9)), last=Math.min(h.samples-1,Math.floor(right+1e-9));
      const outside=left < -1e-9 || right > h.samples-1+1e-9;
      const sparse=p.width<SPARSE || widthNs/targetStep<4-1e-10;
      const reason=outside?"window":sparse?"sparse":"";
      rows.push({p,first,last,reason,points:0,hits:0,peak:0,worst:null});
      if(!outside) checks+=maxSamples*channels.length;
    }
  }
  if (checks>MAX_CHECKS)
    throw new RangeError("Слишком много перекрывающихся окон. Уменьшите отступы или выберите один вход.");
  const bounds=[0,0];
  const lanes=channels.map(k=>{
    const trace=ref.t.full.channels[k], limit=envelope(trace,timeNs/referenceStep);
    const scale=step(h,k), refScale=step(r,k), y0=zero(h,k), refY=zero(r,k);
    // Bound round-off when a threshold passes exactly through a sample.
    const eps=Number.EPSILON*32*((r.samples+1)*65536*refScale+Math.abs(refY)*refScale+
      (Math.abs(y0)+65536)*scale+mv);
    return {k,trace,limit,scale,refScale,y0,refY,eps};
  });
  function compare(row,detail) {
    const {p,first,last}=row;
    if(row.reason==="window") return;
    const origin=p.q/TICK;
    for(const {k,trace,limit,scale,refScale,y0,refY,eps} of lanes) {
      const data=p.t.full.channels[k];
      for(let j=first;j<=last;j++) {
        const time=(j-origin)*targetStep;
        const x=ref.q/TICK+time/referenceStep;
        limit(x,bounds);
        const lo=(bounds[0]-refY)*refScale-mv, hi=(bounds[1]-refY)*refScale+mv;
        const value=(data[j]-y0)*scale;
        let over=Math.max(lo-value,value-hi);
        if(over<=eps) over=0;
        if(detail) {
          const center=(lerp(trace,clamp(x,0,trace.length-1))-refY)*refScale;
          detail[k].push({j,q:data[j],time,value,lo,hi,center,over});
          continue;
        }
        row.points++;
        if(!over) continue;
        row.hits++;
        if(over>row.peak) {
          row.peak=over;
          row.worst={k,j,time,value,lo,hi};
        }
      }
    }
  }
  let pass=0,fail=0,unknown=0,points=0,hits=0,worst=null;
  for(const row of rows) {
    compare(row);
    points+=row.points;
    hits+=row.hits;
    if(row.peak && (!worst || row.peak>worst.peak)) worst=row;
    row.status=row.reason?"unknown":row.hits?"fail":"pass";
    if(row.status==="fail") ++fail;
    else if(row.status==="pass") ++pass;
    else ++unknown;
  }
  function detail(row) {
    if (!rows.includes(row)) throw new Error("Нет выбранного импульса.");
    const lines=[[],[]];
    compare(row,lines);
    return lines;
  }
  return {source,template,ref,options:{...options},widthNs,endNs,channels,rows,skipped,detail,
    stats:{pass,fail,unknown,points,hits,worst}};
}

export function maskCsv(result) {
  const {source,template,ref,options:o,skipped,rows}=result;
  const start=[+!!source.capture.synthetic,source.capture.h.frame,source.capture.h.rate,
    +!!template.capture.synthetic,template.capture.h.frame,template.capture.h.rate,
    ref.t.index+1,ref.ordinal,ref.q,ref.width,source.sync+1,source.positive?"high":"low",
    o.inputs,o.mv,o.timeNs,o.beforeNs,o.tailNs];
  const out=["synthetic,frame,adc_hz,ref_synthetic,ref_frame,ref_adc_hz,ref_segment,ref_pulse,ref_edge_q16,ref_width_q16,trigger_ch,polarity,test_inputs,tol_mv,tol_ns,before_ns,tail_ns,segment,latched,accepted,pulse,edge_q16,width_q16,status,reason,test_points,outside_points,excess_mv,worst_ch,sample_index,time_ns,value_mv,lower_mv,upper_mv"];
  for(const row of rows) {
    const {p,reason,status,worst:w}=row;
    out.push([...start,p.t.index+1,+p.t.latched,+p.t.accepted,p.ordinal,p.q,p.width,status,reason,
      row.points,row.hits,row.points?row.peak:null,w?w.k+1:null,w?.j,w?.time,w?.value,w?.lo,w?.hi].join(","));
  }
  for(const {t,reason} of skipped)
    out.push([...start,t.index+1,+t.latched,+t.accepted,"","","","skipped",reason,...Array(9)].join(","));
  return out.join("\r\n")+"\r\n";
}
