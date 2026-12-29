// Full-segment drill-down. Raw measurements are never derived from pixels.
import { waveformCsv } from "./fpga-wave.mjs";
import { sampleCsv, volts } from "./fpga-data.mjs";
import { metrics, series, seriesCsv, TICK } from "./fpga-depth.mjs";
import { pulseRecordIssue } from "./pulse-record.mjs";

const $=id=>document.getElementById(id);
const colors=["#ffdd00","#00ddff"];
const clamp=(i,min,max)=>Math.max(min,Math.min(max,i));
export const time=x=>!Number.isFinite(x)?"—":Math.abs(x)>=1e6?+(x/1e6).toFixed(6)+" мс":
  Math.abs(x)>=1e3?+(x/1e3).toFixed(5)+" мкс":+x.toFixed(3)+" нс";
const voltage=x=>Math.abs(x)>=1?+x.toFixed(4)+" В":+(x*1e3).toFixed(3)+" мВ";
const unit=(h,k,q)=>"CH"+(k+1)+"  "+voltage(volts(h,k,q));

// For dense data keep the first and last points and both extrema in
// chronological order per pixel column. This includes isolated spikes.
export function pathSamples(row,start,end,columns,emit) {
  if (end-start+1<=2*columns) {
    for(let i=start;i<=end;++i) emit(i);
    return;
  }
  for(let col=0;col<columns;++col) {
    const n=end+1-start;
    const a=start+Math.floor(n*col/columns), b=start+Math.floor(n*(col+1)/columns)-1;
    let lo=a,hi=a;
    for(let j=a+1;j<=b;++j) {
      if(row[j]<row[lo]) lo=j;
      if(row[j]>row[hi]) hi=j;
    }
    emit(a);
    if(hi<lo) [lo,hi]=[hi,lo];
    if(lo>a && lo<b) emit(lo);
    if(hi>lo && hi<b) emit(hi);
    if(b>a) emit(b);
  }
}

export function plotRecord(canvas,h,t,marks,zoom,cursor,logic=null) {
  const box=canvas.getBoundingClientRect();
  const w=Math.round(box.width), height=Math.round(box.height);
  if(w<80 || height<80) return;
  const scale=Math.min(3,window.devicePixelRatio || 1);
  if(canvas.width!==Math.round(w*scale)) canvas.width=Math.round(w*scale);
  if(canvas.height!==Math.round(height*scale)) canvas.height=Math.round(height*scale);
  const c=canvas.getContext("2d");
  c.setTransform(scale,0,0,scale,0,0);
  c.fillStyle="#050707";
  c.fillRect(0,0,w,height);
  const small=w<520, left=small?68:90, right=w-12, top=logic?24:13, bottom=height-26;
  const span=(bottom-top)/(h.enabled===3?2:1);
  c.font=(small?"11":"13")+'px "Segoe UI",sans-serif';
  c.textBaseline="middle";
  const line=(x,y,a,b,color,width=1)=>{
    c.strokeStyle=color; c.lineWidth=width; c.beginPath(); c.moveTo(x,y); c.lineTo(a,b); c.stroke();
  };
  const label=(s,x,y,color="#b5bbc0",align="right")=>{
    c.fillStyle=color; c.textAlign=align; c.fillText(s,x,y,align==="right"?left-5:w);
  };
  let start=0,end=h.samples-1;
  if (zoom && marks.length) {
    const a=Math.min(...marks),b=Math.max(...marks);
    const margin=Math.max(8,(b-a)*.3);
    start=Math.max(0,Math.floor(a-margin));
    end=Math.min(end,Math.ceil(b+margin));
  }
  const stride=(right-left)/Math.max(1,end-start), at=i=>left+stride*(i-start), ns=1e9/h.rate;
  const exact=i=>clamp(Math.round(i),start,end);
  cursor=exact(cursor);
  const ticks=clamp(Math.floor((right-left)/(small?92:125)),1,10);
  if(marks.length) {
    const a=at(Math.min(...marks)),b=at(Math.max(...marks));
    c.fillStyle="#132a3c";
    c.fillRect(a,top,Math.max(1,b-a),bottom-top);
  }
  for(let j=0;j<=(start===end?0:ticks);j++) {
    const i=exact(start+(end-start)*j/ticks);
    line(at(i),top,at(i),bottom,"#34393c");
    const text=time(i*ns),half=c.measureText(text).width/2;
    label(text,clamp(at(i),half+4,w-half-4),height-12,undefined,"center");
  }
  let lane=0;
  t.full.channels.forEach((row,k)=>{
    if(!row) return;
    const y0=top+lane++*span, mid=(t.hi[k]+t.lo[k])/2;
    const gain=(span/2-Math.min(21,span*.2))/Math.max(256,(t.hi[k]-t.lo[k])/2);
    const y=q=>y0+span/2-(q-mid)*gain;
    const ink=colors[k];
    for(let i=0;i<5;++i) line(left,y0+i*span/4,right,y0+i*span/4,"#282e33");
    label("CH"+(k+1),left-10,y(mid),ink);
    if (t.hi[k]-t.lo[k]>192) {
      label(voltage(volts(h,k,t.hi[k])),left-6,y(t.hi[k]),ink);
      label(voltage(volts(h,k,t.lo[k])),left-6,y(t.lo[k]),ink);
    }
    const threshold=logic?logic.levels[k]?.mid:t.full.tracks[k].mid;
    if(threshold && y(threshold)>=y0 && y(threshold)<=y0+span) {
      c.setLineDash([4,4]);
      line(left,y(threshold),right,y(threshold),ink+"88");
      c.setLineDash([]);
    }
    c.beginPath();
    pathSamples(row,start,end,Math.max(1,Math.floor((right-left)*scale)),i=>c.lineTo(at(i),y(row[i])));
    c.strokeStyle=ink; c.lineWidth=stride<1?1.1:1.75; c.lineJoin="round"; c.stroke();
    if(stride>=4) {
      c.fillStyle=ink;
      for(let j=start;j<=end;++j) c.fillRect(at(j)-1.4,y(row[j])-1.4,2.8,2.8);
    }
    c.fillStyle="#050707";
    c.beginPath(); c.arc(at(cursor),y(row[cursor]),4.1,0,2*Math.PI); c.fill(); c.stroke();
  });
  for (const x of marks) {
    const pos=at(x);
    c.setLineDash([5,4]);
    line(pos,top,pos,bottom,"#e8a94b",1.3);
    c.setLineDash([]);
    c.fillStyle="#ffae49";
    c.beginPath(); c.moveTo(pos-5,3); c.lineTo(pos+5,3); c.lineTo(pos,12); c.fill();
  }
  if(logic) {
    // At narrow widths omitting a digit in the middle of a word could
    // imply a different value. Keep all sampling lines and show the full
    // bit sequence in the selection label below the plot.
    const showDigits=logic.bits.every((b,i)=>!i || at(b.x)-at(logic.bits[i-1].x)>=11);
    for(const bit of logic.bits) {
      const pos=at(bit.x),ink=bit.issue?"#ff9177":"#9de9ba";
      if(pos<left || pos>right) continue;
      line(pos,top,pos,bottom,ink+"6f");
      if(showDigits) label(bit.v===null?"?":String(bit.v),pos,16,ink,"center");
    }
  }
  line(at(cursor),top,at(cursor),bottom,"#eef1f3a0");
  const prefix=logic?"logic":"depth";
  $(prefix+"Time").textContent=time(cursor*ns);
  $(prefix+"Point").textContent="Отсчёт "+(cursor+1)+" из "+h.samples;
  for(let k=0;k<2;++k) {
    const row=t.full.channels[k];
    $(prefix+"V"+(k+1)).textContent=row?unit(h,k,row[cursor]):"";
  }
  return {cursor,start,end,index:x=>exact(start+(x-left)/stride)};
}

export function setupDepth(save,logic,steps,openPwm) {
  const dialog=$("depthDialog"), canvas=$("depthPlot"), selector=$("depthSegment");
  const metric=$("depthMetric"), ch=$("depthCh"), set=$("depthSet"), bars=$("depthBars");
  let capture,t,s,index=-1,zoom=false,marks=[],cursor=0,geometry,animation,sourceLabel;
  for(const [key,name] of Object.entries(metrics)) metric.add(new Option(name,key));
  const redraw=()=>{
    if(!dialog.open) return;
    cancelAnimationFrame(animation);
    animation=requestAnimationFrame(()=>{
      if(!dialog.open) return;
      geometry=plotRecord(canvas,capture.h,t,marks,zoom,cursor);
      if(geometry) cursor=geometry.cursor;
    });
  };
  function pick(i,autoZoom=false) {
    index=i;
    const valid=i>=0;
    marks=[];
    if(valid) {
      t=s.bank[i];
      marks=[s.first[i],s.second[i],s.third[i]].filter(x=>x!=null).map(x=>x/TICK);
      cursor=Math.round((Math.min(...marks)+Math.max(...marks))/2);
    } else cursor=Math.floor(capture.h.samples/2);
    zoom=valid && (autoZoom || zoom);
    selector.value=t.saved?"saved":String(t.index);
    $("depthZoom").disabled=!valid;
    $("depthZoom").setAttribute("aria-pressed",zoom);
    $("depthZoom").textContent=zoom?"Весь сегмент":"Увеличить";
    $("depthPrev").disabled=i<=0;
    $("depthNext").disabled=!s.q.length || i===s.q.length-1;
    const ns=1e9/(TICK*capture.h.rate);
    $("depthLabel").textContent=valid?"Интервал "+(i+1)+" из "+s.q.length+"  ·  "+time(s.q[i]*ns)+
      "  ·  "+marks.map(x=>time(x*TICK*ns)).join(" → ")+(s.rough[i]?"  ·  Узкий импульс":""):
      "В этом сегменте нет выбранных интервалов";
    $("depthLabel").classList.toggle("bad",valid && s.rough[i]);
    const bin=valid?s.stats.bin(i):-1;
    for (const button of bars.children)
      button.setAttribute("aria-pressed",Number(button.dataset.bin)===bin);
    $("depthBin").textContent=valid?bars.children[bin].title:
      s.q.length?"Выберите столбец распределения.":"Недостаточно подтверждённых переходов.";
    const delay=s.metric.startsWith("delay");
    const message=delay?"CH"+(s.channel+1)+" → CH"+(2-s.channel)+
      ". Сдвиг до ближайшего одноимённого фронта. Разность задержек пробников включена.":
      s.metric.startsWith("step")?"Второй период минус первый. Пары не пересекают границу сегмента.":
      "Время отсчитывается отдельно от начала каждого сегмента. Пунктир по горизонтали показывает уровень 50 %.";
    const {native,h}=capture;
    const origin=!native?"":"Экранная запись "+(native.partial?"неполного Roll. ":native.roll?"Roll. ":"Y–T. ")+
      (native.legacy?"Без CRC. ":"Обе CRC верны. ")+
      (native.available>h.captured?"Сохранено "+h.captured+" из "+native.available+" сегм. ":"")+
      (native.interpolated?"Интерполяция ×"+ +(h.rate/h.adcRate).toFixed(3)+". ":"")+
      "Шаг сетки "+time(1e9/h.rate)+". ";
    const pwmError=pulseRecordIssue(capture,t);
    $("depthPwm").disabled=!openPwm || !!pwmError;
    $("depthPwm").title=pwmError || "Открыть выбранный сегмент в анализаторе ШИМ";
    $("depthNote").textContent=origin+message+" Шаг АЦП "+time(1e9/(h.adcRate??h.rate))+
      ". Наблюдаемый разброс включает ошибки тракта и дискретизации."+
      (t.clip.some(Boolean)?" Перегрузка "+t.clip.flatMap((v,k)=>v?["CH"+(k+1)]:[]).join(", ")+".":"")+
      (pwmError?" "+pwmError:"");
    redraw();
  }
  function changeBin(b) {
    for(let j=1;j<=s.q.length;++j) {
      const i=(index+j)%s.q.length;
      if(s.stats.bin(i)===b) { pick(i,true); break; }
    }
  }
  function update() {
    s=series(capture,{channel:+ch.value,metric:metric.value,set:set.value,selected:t});
    $("depthSteps").textContent="Фронты CH"+(s.channel+1);
    const {count,lo,hi,mean,span,sigma,bins}=s.stats;
    const values=[["Значений",count],["Среднее",time(mean)],["СКО (σ)",time(sigma)],
      ["Минимум",time(lo)],["Максимум",time(hi)],["Размах",time(span)]];
    $("depthStats").replaceChildren(...values.map(([key,x])=>{
      const a=document.createElement("dt"), b=document.createElement("dd"), pair=document.createElement("div");
      a.textContent=key; b.textContent=x; pair.append(a,b);
      return pair;
    }));
    const notes=["Сегменты "+s.usable+" из "+s.records];
    if(s.rejected) notes.push("Пропущено по уровню "+s.rejected);
    if(s.unpaired) notes.push("Без пары "+s.unpaired);
    if(s.sparseCount) notes.push("С интервалом < 4 шага АЦП "+s.sparseCount);
    $("depthInfo").textContent=notes.join(" · ");
    const peak=count?Math.max(...bins):0;
    bars.replaceChildren(...Array.from(bins??[],(n,b)=>{
      const button=document.createElement("button");
      button.dataset.bin=b;
      const start=time(lo+b*span/bins.length), end=time(lo+(b+1)*span/bins.length);
      button.title=(start===end?start:start+" … "+end)+" · Число значений "+n;
      button.setAttribute("aria-label",button.title);
      button.disabled=!n;
      button.style.setProperty("--fraction",100*n/peak+"%");
      button.onclick=()=>changeBin(b);
      return button;
    }));
    $("depthLabels").replaceChildren(...(count?span?[lo,hi]:[mean]:[]).map(x=>{
      const v=document.createElement("span"); v.textContent=time(x); return v;
    }));
    for (const id of ["depthCsv","depthMin","depthMax"]) $(id).disabled=!count;
    // On entry take the same interval as the preview, even if an earlier
    // pulse of the same polarity is longer than the event of interest.
    let target=-1;
    if (t.width && s.channel===capture.h.channel && s.metric===(t.positive?"high":"low"))
      target=s.bank.findIndex((b,i)=>b===t && s.first[i]===t.crossing);
    if (target<0) target=s.bank.indexOf(t);
    pick(target>=0?target:count?0:-1);
  }
  selector.onchange=()=>{
    t=selector.value==="saved"?capture.saved:capture.traces[+selector.value];
    set.value="one";
    update();
  };
  for (const el of [metric,ch,set]) el.onchange=update;
  $("depthMin").onclick=()=>pick(s.stats.min,true);
  $("depthMax").onclick=()=>pick(s.stats.max,true);
  $("depthNext").onclick=()=>pick(index+1);
  $("depthPrev").onclick=()=>pick(index-1);
  $("depthZoom").onclick=()=>{ zoom=!zoom; pick(index); };
  $("depthClose").onclick=()=>dialog.close();
  $("depthLogic").onclick=()=>logic(capture,t,false,set.value==="one");
  $("depthSteps").onclick=()=>steps(capture,t,{channel:s.channel,set:set.value,mid:marks[0],
    rising:["rise","high","stepRise","delayRise"].includes(s.metric)});
  $("depthPwm").onclick=async()=>{
    try { await openPwm(capture,t,sourceLabel); }
    catch(error) { $("depthNote").textContent=error.message; }
  };
  const stem=()=>capture.native?"scope_"+capture.native.format.toLowerCase():
    (capture.synthetic?"demo_":"")+"fpga_"+capture.h.frame;
  $("depthCsv").onclick=()=>save(seriesCsv(capture,s),stem()+"_ch"+(s.channel+1)+"_"+s.metric+".csv","text/csv");
  $("depthWave").onclick=()=>capture.native?
    save(waveformCsv(capture,t),stem()+"_bank_"+(t.index+1)+".csv","text/csv"):
    save(sampleCsv(capture,t,true),stem()+"_full_"+t.frame+"_"+(t.index+1)+".csv","text/csv");
  canvas.onpointermove=e=>{ if(geometry) {cursor=geometry.index(e.offsetX); redraw();} };
  canvas.onkeydown=e=>{
    if(!geometry || !["Home","End","ArrowLeft","ArrowRight"].includes(e.key)) return;
    e.preventDefault();
    cursor=e.key==="Home"?geometry.start:e.key==="End"?geometry.end:cursor+(e.key==="ArrowLeft"?-1:1);
    redraw();
  };
  new ResizeObserver(redraw).observe(canvas);
  dialog.addEventListener("close",()=>{ capture=t=s=geometry=null; });
  return (data,selected,from="")=>{
    capture=data; t=selected; zoom=false; sourceLabel=from;
    const {h,native}=capture;
    $("depthTitle").textContent=native?"Запись с карты":"Интервалы FPGA";
    const source=native?native.format+" · "+native.name:(capture.synthetic?"ДЕМО · ":"")+"Кадр "+h.frame;
    $("depthSource").textContent=source+" · "+h.captured+" × "+h.samples+
      (native?" · Сетка ":" · ")+h.rate/1e6+" Мвыб/с";
    for (const o of set.options) o.disabled=!!native && !["all","one"].includes(o.value);
    $("depthSource").classList.toggle("demo",capture.synthetic);
    selector.replaceChildren(...capture.traces.map(item=>new Option("Сегмент "+(item.index+1),item.index)));
    if(capture.saved) selector.add(new Option("Мин. · Кадр "+capture.saved.frame+" · № "+(capture.saved.index+1),"saved"));
    ch.value=String(h.enabled&1<<h.channel?h.channel:h.enabled===2?1:0);
    for(const o of ch.options) o.disabled=!(h.enabled&1<<o.value);
    for(const o of metric.options) o.disabled=o.value.startsWith("delay") && h.enabled!==3;
    metric.value=t.width?t.positive?"high":"low":"rise";
    set.value=t.saved?"one":"all";
    dialog.showModal();
    update();
  };
}
