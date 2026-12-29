import { decodeArchive,MAX_ARCHIVE } from "./fpga-data.mjs";
import { maskPulses,suggestMask,maskDefaults,testMask,maskCsv } from "./fpga-mask.mjs";
import { TICK } from "./fpga-depth.mjs";
import { pathSamples } from "./fpga-scope.mjs";

const $=id=>document.getElementById(id);
const fmt=(x,n=3)=>(Number(x.toFixed(n)) || 0).toLocaleString("ru-RU",{maximumFractionDigits:n});
const time=x=>Math.abs(x)>=1e6?fmt(x/1e6,6)+" мс":Math.abs(x)>=1e3?fmt(x/1e3,5)+" мкс":fmt(x)+" нс";
const voltage=x=>Math.abs(x)>=1e3?fmt(x/1e3,4)+" В":fmt(x)+" мВ";
const colors=["#ffdd00","#00ddff"];
const clamp=(x,a,b)=>Math.max(a,Math.min(x,b));
const inputs={mv:"maskVoltage",timeNs:"maskTime",beforeNs:"maskBefore",tailNs:"maskTail"};
const reasons={clip1:"перегрузка CH1",clip2:"перегрузка CH2",quiet:"малый размах",
  edges:"нет полных импульсов",window:"окно выходит за запись",sparse:"менее четырёх шагов АЦП"};

function draw(canvas,result,lines,position) {
  const box=canvas.getBoundingClientRect();
  const w=Math.round(box.width), h=Math.round(box.height);
  if(w<80 || h<80) return;
  const scale=Math.min(3,window.devicePixelRatio || 1);
  if(canvas.width!==Math.round(w*scale)) canvas.width=Math.round(w*scale);
  if(canvas.height!==Math.round(h*scale)) canvas.height=Math.round(h*scale);
  const c=canvas.getContext("2d");
  c.setTransform(scale,0,0,scale,0,0);
  c.fillStyle="#080a0b";
  c.fillRect(0,0,w,h);
  c.font='12px "Segoe UI", sans-serif';
  c.textBaseline="middle";
  const first=lines[result.channels[0]];
  if(!first?.length) return;
  const left=w<500?61:84, right=w-11, bottom=h-29;
  const minTime=-result.options.beforeNs, span=result.endNs-minTime;
  const x=t=>left+(t-minTime)*(right-left)/span;
  const text=(s,a,b,color,width,align="right")=>{
    c.fillStyle=color; c.textAlign=align; c.fillText(s,a,b,width);
  };
  const path=(xy,color,dash=[])=>{
    c.beginPath(); c.setLineDash(dash); c.strokeStyle=color;
    for(const [a,b] of xy) c.lineTo(a,b);
    c.stroke(); c.setLineDash([]);
  };
  const ticks=w>750?6:w>420?4:2;
  for(let i=0;i<=ticks;i++) {
    const t=minTime+span*i/ticks;
    path([[x(t),7],[x(t),bottom]],"#242829");
    text(time(t),x(t),h-13,"#afbbbf",(right-left)/ticks-2,i===ticks?"right":"center");
  }
  path([[x(0),7],[x(0),bottom]],"#577182",[4,4]);
  const laneHeight=(bottom-6)/result.channels.length;
  for(const [idx,k] of result.channels.entries()) {
    const data=lines[k], top=idx*laneHeight+18;
    let lo=Infinity,hi=-Infinity;
    for(const v of data) {
      lo=Math.min(lo,v.value,v.lo);
      hi=Math.max(hi,v.value,v.hi);
    }
    const mid=(hi+lo)/2, spread=Math.max(.001,hi-lo);
    const y=v=>top+(0.5+(mid-v)/spread)*(laneHeight-24);
    for(const v of [hi,lo]) {
      path([[left,y(v)],[right,y(v)]],"#303738");
      text(voltage(v),left-7,y(v),"#a6b0b4",left-8);
    }
    text("CH"+(k+1),left-7,y(mid),colors[k],left-8);
    const coords=field=>{
      const points=[];
      pathSamples(data.map(d=>d[field]),0,data.length-1,right-left,i=>{
        points.push([x(data[i].time),y(data[i][field])]);
      });
      return points;
    };
    const lower=coords("lo"),upper=coords("hi");
    c.beginPath();
    for(const [a,b] of upper) c.lineTo(a,b);
    for(let i=lower.length-1;i>=0;i--) c.lineTo(...lower[i]);
    c.closePath();
    c.fillStyle="#14462f"; c.fill();
    path(lower,"#65c398"); path(upper,"#65c398");
    c.lineWidth=1.6;
    path(coords("value"),colors[k]);
    c.lineWidth=1;
    path(coords("center"),"#d1edff",[4,4]);
    const dots=data.length<(right-left)/5;
    for (const p of data) if (dots || p.over) {
      c.beginPath();
      c.arc(x(p.time),y(p.value),p.over?3:1.75,0,2*Math.PI);
      c.fillStyle=p.over?"#ff674e":colors[k]; c.fill();
    }
    const selected=data[position];
    c.beginPath();
    c.arc(x(selected.time),y(selected.value),4.3,0,2*Math.PI);
    c.strokeStyle="#fff"; c.stroke();
  }
  const at=x(first[position].time);
  path([[at,6],[at,bottom]],"#c6d4df",[2,3]);
  const start=x(first[0].time), end=x(first.at(-1).time);
  return x0=>clamp(Math.round((x0-start)*(first.length-1)/Math.max(1e-12,end-start)),0,first.length-1);
}

function stats(result) {
  const {pass,fail,unknown,hits,points}=result.stats;
  const values=[["В допуске",pass,"pass"],["Вне допуска",fail,fail?"bad":""],
    ["Без оценки",unknown],["Пропуск сегментов",result.skipped.length],["Точек вне маски",fmt(hits)+" / "+fmt(points)]];
  $("maskStats").replaceChildren(...values.map(([key,value,style])=>{
    const a=document.createElement("dt"), b=document.createElement("dd"), pair=document.createElement("div");
    a.textContent=key; b.textContent=value; b.className=style || "";
    pair.append(a,b);
    return pair;
  }));
}

export function setupMask(save) {
  const dialog=$("maskDialog"), canvas=$("maskPlot"), file=$("maskFile"), filter=$("maskFilter");
  const sync=$("maskSync"), channels=$("maskChannels"), sign=$("maskSign");
  const segment=$("maskSegment"), pulse=$("maskPulse"), message=$("maskError");
  let capture,preferred,external,name,source,template,result,rows,index,lines,cursor,byX,animation,version=0;

  function redraw() {
    if(!dialog.open || canvas.hidden || !result) return;
    cancelAnimationFrame(animation);
    animation=requestAnimationFrame(()=>{
      if(!dialog.open || canvas.hidden || !result) return;
      byX=draw(canvas,result,lines,cursor);
      const d=lines[result.channels[0]][cursor];
      const values=result.channels.map(k=>{
        const p=lines[k][cursor];
        return "CH"+(k+1)+"  "+voltage(p.value)+" ["+voltage(p.lo)+" … "+voltage(p.hi)+"]"+
          (p.over?" · выход "+voltage(p.over):"");
      });
      $("maskCursor").textContent=["№ "+(d.j+1),time(d.time),...values].join("   ·   ");
    });
  }
  function pick(n) {
    index=n;
    byX=null;
    const row=rows[index];
    const label=$("maskPick");
    label.classList.toggle("bad",!!row?.hits);
    $("maskPrev").disabled=index<=0;
    $("maskNext").disabled=index>=rows.length-1;
    $("maskPeak").disabled=!result.stats.worst;
    $("maskCursor").textContent="";
    canvas.hidden=!row?.points;
    if(!row) {
      label.textContent="Нет импульсов для этой выборки";
      return;
    }
    const {p,worst}=row;
    const words=[(index+1)+" из "+rows.length,"Сегмент "+(p.t.index+1),"Импульс "+p.ordinal,
      time(p.width*1e9/(TICK*capture.h.rate))];
    if(!p.t.accepted) words.push(p.t.latched?"Вне DPO":"Без запуска");
    if (row.reason) words.push(reasons[row.reason]);
    if (worst) words.push("CH"+(worst.k+1)+" · выход "+voltage(row.peak));
    label.textContent=words.join(" · ");
    if(!row.points) return;
    lines=result.detail(row);
    cursor=(worst?.j ?? Math.round(p.q/TICK))-row.first;
    redraw();
  }
  function select(target) {
    rows=filter.value==="all"?result.rows:result.rows.filter(r=>r.status===filter.value);
    pick(Math.max(0,rows.indexOf(target)));
  }
  function error(text) {
    result=byX=lines=rows=null;
    $("maskResult").hidden=true;
    $("maskCsv").disabled=true;
    message.hidden=false;
    message.textContent=text;
  }
  function evaluate() {
    const n=pulse.valueAsNumber, m=template?.banks[+segment.value];
    $("maskCount").textContent=m?"из "+m.pulses.length:"";
    const ref=m?.pulses[n-1];
    $("maskReference").textContent=(external?name:"Текущий кадр")+
      (ref?" · "+time(ref.width*1e9/(TICK*template.capture.h.rate)):"")+
      (external?" · "+fmt(external.h.rate/1e6)+" Мвыб/с"+(external.synthetic?" · ДЕМО":""):"");
    if(!source || !template) return;
    if(!m?.pulses.length) return error("Нет полных импульсов этой полярности. Измените опору или выберите другой эталон.");
    pulse.max=m.pulses.length;
    if(!ref) return error("Укажите номер импульса от 1 до "+m.pulses.length+".");
    const options={inputs:+channels.value};
    for(const [key,id] of Object.entries(inputs)) {
      const field=$(id), value=field.value.trim().replace(",",".");
      const valid=/^(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?$/i.test(value) && Number.isFinite(+value);
      field.setAttribute("aria-invalid",!valid);
      if(!valid) return error("Введите числовые значения допусков и отступов.");
      options[key]=Number(value);
    }
    try { result=testMask(source,template,ref,options); }
    catch(e) { return error(e.message); }
    $("maskResult").hidden=false;
    $("maskCsv").disabled=false;
    message.hidden=true;
    stats(result);
    const {pass,fail,worst}=result.stats;
    filter.value=fail?"fail":worst?"unknown":pass?"pass":"all";
    const reasonsList=new Map();
    for(const r of [...result.skipped,...result.rows]) if (r.reason)
      reasonsList.set(r.reason,(reasonsList.get(r.reason) || 0)+1);
    $("maskInfo").textContent=["Сетка АЦП "+time(1e9/capture.h.rate),
      "Окно "+time(-options.beforeNs)+" … "+time(result.endNs),
      ...Array.from(reasonsList,([key,count])=>reasons[key]+" × "+count)].join(" · ");
    select(worst);
  }
  function choose(ref) {
    if (ref) {
      segment.value=ref.t.index;
      pulse.max=template.banks[ref.t.index].pulses.length;
      pulse.value=ref.ordinal;
      const defaults=maskDefaults(template,ref);
      for(const [key,id] of Object.entries(inputs)) {
        const x=defaults[key], compact=Math.floor(x*1000)/1000;
        const boundary=(key==="beforeNs" || key==="tailNs") && compact<1e9/template.capture.h.rate;
        $(id).value=String(boundary?x:compact).replace(".",",");
      }
    }
    evaluate();
  }
  function suggest() {
    if(!template) return;
    const p=suggestMask(template,preferred,+channels.value);
    if(!p) {
      $("maskReference").textContent=external?name:"Текущий кадр";
      error("Нет подходящего эталона. Нужны четыре шага АЦП в импульсе и запас с обеих сторон.");
    } else choose(p);
  }
  function prepare() {
    template=source=null;
    segment.replaceChildren();
    $("maskCount").textContent="";
    $("maskLocal").disabled=!external;
    $("maskReference").textContent=external?name:"Текущий кадр";
    const enabled=capture.h.enabled & (external?.h.enabled ?? 3);
    for(const option of sync.options) option.disabled=!(enabled & 1<<option.value);
    for(const option of channels.options) option.disabled=(enabled & +option.value)!==+option.value;
    if(!enabled) return error("Для опоры нужен общий включённый вход. Выберите другой эталон.");
    if(sync.selectedOptions[0].disabled) sync.value=enabled&1?"0":"1";
    if(channels.selectedOptions[0].disabled) channels.value=String(enabled);
    source=maskPulses(capture,+sync.value,sign.value==="1");
    template=external?maskPulses(external,+sync.value,sign.value==="1"):source;
    for(const b of template.banks) {
      const count=b.pulses.length;
      const opt=new Option("S"+(b.t.index+1),b.t.index);
      opt.disabled=!count;
      segment.add(opt);
    }
    pulse.value="1";
    suggest();
  }
  $("maskLocal").onclick=()=>{ ++version; external=null; prepare(); };
  $("maskOpen").onclick=()=>file.click();
  file.onchange=async()=>{
    const f=file.files[0], v=++version;
    file.value="";
    if(!f) return;
    try {
      if(f.size>MAX_ARCHIVE) throw new Error("Слишком большой файл FSE.");
      const next=decodeArchive(await f.arrayBuffer());
      if(v!==version || !dialog.open) return;
      if(!next.deep) throw new Error("Для эталона нужен FSE2 с полным кадром.");
      const current=new Uint8Array(capture.buffer);
      const identical=next.buffer.byteLength===current.length &&
        new Uint8Array(next.buffer).every((x,i)=>x===current[i]);
      name=f.name;
      external=identical?null:next;
      prepare();
    } catch(e) {
      if (v===version) {
        message.textContent=e.message+" Эталон сохранён без изменений.";
        message.hidden=false;
      }
    }
  };
  $("maskAuto").onclick=suggest;
  sync.onchange=sign.onchange=prepare;
  channels.onchange=evaluate;
  segment.onchange=()=>{ pulse.value="1"; evaluate(); };
  pulse.oninput=evaluate;
  for(const id of Object.values(inputs)) $(id).oninput=evaluate;
  filter.onchange=()=>select();
  $("maskPrev").onclick=()=>pick(index-1);
  $("maskNext").onclick=()=>pick(index+1);
  $("maskPeak").onclick=()=>{
    filter.value=result.stats.worst.status;
    select(result.stats.worst);
  };
  $("maskCsv").onclick=()=>save(maskCsv(result),(capture.synthetic?"demo_":"")+"fpga_"+
    capture.h.frame+"_mask.csv","text/csv");
  canvas.onpointermove=e=>{if(byX) {cursor=byX(e.offsetX); redraw();}};
  canvas.onkeydown=e=>{
    if(!byX || !["Home","End","ArrowLeft","ArrowRight"].includes(e.key)) return;
    e.preventDefault();
    const last=lines[result.channels[0]].length-1;
    cursor=e.key==="Home"?0:e.key==="End"?last:clamp(cursor+(e.key==="ArrowLeft"?-1:1),0,last);
    redraw();
  };
  new ResizeObserver(redraw).observe(canvas);
  $("maskClose").onclick=()=>dialog.close();
  dialog.addEventListener("close",()=>{
    ++version;
    cancelAnimationFrame(animation);
    capture=template=source=preferred=external=result=rows=lines=byX=null;
  });
  return (data,t)=>{
    capture=data;
    preferred=t?.saved && t.frame!==data.h.frame?null:t;
    external=null;
    ++version;
    const {h}=capture;
    $("maskOrigin").textContent=(data.synthetic?"ДЕМО · ":"")+"Кадр "+h.frame+" · "+h.captured+" × "+h.samples;
    $("maskOrigin").classList.toggle("demo",data.synthetic);
    sync.value=h.channel;
    channels.value=h.enabled;
    sign.value=t?.width && !t.positive?"0":"1";
    dialog.showModal();
    prepare();
  };
}
