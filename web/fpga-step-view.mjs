// Read-only full-depth analysis. FSE2 traces and WAV display grids
// share this view, never an acquisition or clock across two segments.
import { volts } from "./fpga-data.mjs";
import { time } from "./fpga-scope.mjs";
import { analyzeStepPair,stepReasons,stepCsv,issues } from "./fpga-step.mjs";
import { drawStep,stepColors,stepMarks } from "./fpga-step-plot.mjs";
import { stepExample } from "./fpga-step-demo.mjs";

const $=id=>document.getElementById("step"+id);
const labels={rise:"Подъём",fall:"Спад",slew:"Скорость ΔU/Δt",post:"Выброс",pre:"Предвыброс",settle:"Установление"};
const metric=key=>key==="rise" || key==="fall"?"duration":key;
const fmt=x=>String(+x.toPrecision(4));
const voltage=x=>Math.abs(x)>=1 || x===0?fmt(x)+" В":fmt(x*1e3)+" мВ";
const reading=(key,v)=>v==null?"—":key==="duration" || key==="settle"?
  v>=1e6?fmt(v/1e6)+" мс":v>=1000?fmt(v/1000)+" мкс":fmt(v)+" нс":
  fmt(v)+(key==="slew"?" В/мкс":" %");
const segment=t=>(t.saved?"Мин. · Кадр "+t.frame+" · № ":"Сегмент ")+(t.index+1);
const field=x=>x==null?"":String(+x.toPrecision(13));
function parse(input) {
  const value=input.value.trim().replace(",",".");
  return /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/.test(value)?Number(value):NaN;
}

function sourceName(c) {
  const {h,native}=c;
  const source=native?native.format+(native.interpolated?" · Интерполяция ×"+fmt(h.rate/h.adcRate):""):
    (c.synthetic?"ДЕМО · ARM · ":"")+"Кадр "+h.frame;
  return source+" · "+h.captured+" × "+h.samples+" · АЦП "+fmt((h.adcRate??h.rate)/1e6)+" Мвыб/с"+
    (native?" · "+native.name:"");
}

function sourceNote(c) {
  const {h,native}=c;
  if(!native) return (c.synthetic?"Модель ARM":"Физические отсчёты FPGA")+", шаг "+time(1e9/h.rate)+".";
  const type=native.partial?"неполного Roll":native.roll?"Roll":"Y–T";
  return "Экранная запись "+type+". "+(native.legacy?"Без CRC. ":"Обе CRC верны. ")+
    (native.available>h.captured?"Сохранено "+h.captured+" из "+native.available+" сегм. ":"")+
    (native.interpolated?"Интерполяция ×"+fmt(h.rate/h.adcRate)+". ":"")+
    "Шаг сетки "+time(1e9/h.rate)+", шаг АЦП "+time(1e9/h.adcRate)+".";
}

export function setupSteps(save,example) {
  const dialog=$("Dialog"),canvas=$("Plot"),cross=$("Cross");
  const source=$("Source"),ch=$("Ch"),direction=$("Direction"),set=$("Set");
  const percent=$("Percent"),tolerance=$("Tolerance"),windowSize=$("Window");
  const mode=$("Levels"),low=$("Low"),high=$("High");
  let original,capture,exampleData,pair,result,bank,index=-1,cursor=0,zoom=true;
  let geometry,animation,generation=0;
  const cells={};
  for(const key of Object.keys(labels)) {
    const row=$("Body").insertRow(),title=document.createElement("th");
    title.scope="row"; row.append(title);
    row.dataset.metric=key;
    cells[key]={title,row};
    if(metric(key)==="duration") {
      const button=document.createElement("button"),levels=document.createElement("span");
      button.textContent=(key==="rise"?"↑ ":"↓ ")+labels[key]+" ";
      button.title="Показать на графике";
      button.onclick=()=>changeDirection(key);
      button.append(levels); title.append(button);
      cells[key].switch=button; cells[key].levels=levels;
    } else title.textContent=labels[key];
    for(const [name,caption] of Object.entries({now:"Сейчас",mean:"Среднее",min:"Мин.",max:"Макс.",sigma:"СКО",count:"Учтено"})) {
      const cell=row.insertCell(),go=name==="min" || name==="max";
      cell.dataset.caption=caption;
      const item=document.createElement(go?"button":"span");
      if(go) {
        item.onclick=()=>jump(key,name);
        item.title=labels[key]+" · "+caption+" Перейти к фронту";
      }
      cell.append(item); cells[key][name]=item;
    }
  }

  function table() {
    const n=result.events.length;
    $("Stats").hidden=$("Details").hidden=!(pair.rise.events.length || pair.fall.events.length);
    for(const key of Object.keys(labels)) {
      const cell=cells[key],s=pair[key]??result,kind=metric(key),stats=s.stats[kind];
      if(cell.switch) {
        const from=s.p.rising?s.p.percent:100-s.p.percent;
        cell.switch.setAttribute("aria-pressed",s===result);
        cell.row.classList.toggle("focus",s===result);
        cell.levels.textContent=from+"→"+(100-from)+" %";
      }
      for(const field of ["min","max"]) {
        const e=s.events[stats[field]];
        cell[field].disabled=!e;
        cell[field].textContent=reading(kind,e?.[kind]);
      }
      cell.mean.textContent=reading(kind,stats.mean);
      cell.sigma.textContent=reading(kind,stats.sigma);
      cell.count.textContent=stats.count+" / "+s.events.length;
    }
    const missing=result.problems;
    $("Problem").disabled=!missing;
    $("Problem").textContent=missing?"Проверить · "+missing:"Проверить";
    $("Peak").disabled=!(result.events[result.stats.post.max]?.post>0);
    const used=result.banks.filter(b=>!b.error).length;
    const notes=["Сегменты "+used+" из "+result.banks.length];
    if(result.counts.clip) notes.push("Перегрузка "+result.counts.clip);
    if(result.counts.quiet || result.counts.levels)
      notes.push("Без уровней "+((result.counts.quiet??0)+(result.counts.levels??0)));
    if(result.counts.sparse) notes.push("Мало отсчётов у "+result.counts.sparse+" из "+n);
    if(result.counts.threshold) notes.push("Проверьте пороги у "+result.counts.threshold+" из "+n);
    $("Info").textContent=notes.join(" · ");
  }

  function move(i) {
    if(!geometry) return;
    cursor=Math.max(geometry.start,Math.min(geometry.end,Math.round(i)));
    const e=result.events[index], {p}=result;
    cross.style.left=geometry.x(cursor)+"px";
    cross.style.top=geometry.top+"px";
    cross.style.bottom=geometry.bottom+"px";
    cross.style.setProperty("--y",geometry.y(bank.row[cursor])-geometry.top+"px");
    cross.hidden=false;
    const v=volts(capture.h,p.channel,bank.row[cursor]);
    $("Cursor").textContent="№ "+cursor+" · "+voltage(v)+" · "+time(cursor*p.dt)+" от начала"+
      (e?" · "+time((cursor-e.mid)*p.dt)+" от 50 %":"");
  }

  function redraw() {
    if(!dialog.open || !bank) return;
    cancelAnimationFrame(animation);
    geometry=null; cross.hidden=true;
    animation=requestAnimationFrame(()=>{
      if(!dialog.open || !bank) return;
      geometry=drawStep(canvas,result,bank,result.events[index],zoom);
      move(cursor);
    });
  }

  function pick(i,selected,position) {
    index=i;
    const {events,p}=result, e=events[i];
    bank=e?.record??selected;
    cursor=position??e?.mid??Math.floor(capture.h.samples/2);
    if(bank?.amplitude) {
      const offset=bank.amplitude*p.percent/100;
      $("Auto").textContent=(p.levelMode==="manual"?"":voltage(bank.lowV)+" / "+voltage(bank.highV)+" · ")+
        "Пороги "+voltage(bank.lowV+offset)+" / "+voltage(bank.highV-offset);
    } else $("Auto").textContent="";
    $("Label").textContent=bank?(e?"№ "+(i+1)+" из "+events.length+" · ":"")+segment(bank.trace):"Пустая выборка";
    $("Prev").disabled=i<=0;
    $("Next").disabled=i+1>=events.length;
    $("Zoom").disabled=!e;
    $("Zoom").textContent=e && zoom?"Весь сегмент":"К фронту";
    const flags=!bank?[]:e?issues(e):[bank.error];
    const samples=capture.native?"точками сетки":"отсчётами";
    $("Warning").textContent=!bank?"Подходящих сегментов нет. Измените отбор.":flags.map(k=>stepReasons[k]).join(" ")+
      (e?.reason==="sparse"?" Пороги между "+samples+" № "+Math.floor(e.first)+" и "+Math.ceil(e.last)+".":"");
    for(const k of Object.keys(labels)) {
      const shown=pair[k] && pair[k]!==result?pair[k].events[e?.mate]:e;
      const kind=metric(k);
      cells[k].now.textContent=reading(kind,shown?.[kind]);
      if(kind==="duration") cells[k].now.title=shown?.reason?stepReasons[shown.reason]:
        !shown?"Нет парного перехода в этом сегменте":"Время между порогами";
    }
    const keys=[];
    if(e) keys.push(["level",e.reason?"50 %":"Пороги и 50 %"]);
    if(e?.reason==="sparse") keys.push(["peak",capture.native?"Точки сетки":"Отсчёты"]);
    if(e?.pre || e?.post) keys.push(["peak","Выбросы"]);
    if(e?.end!=null) keys.push(["stable",e.settle==null?"Допуск":"Установление"]);
    $("Key").replaceChildren(...keys.map(([color,text])=>{
      const mark=document.createElement("span");
      mark.style.setProperty("--dot",stepMarks[color]); mark.textContent=text; return mark;
    }));
    $("Graph").hidden=!bank;
    $("Cursor").textContent="";
    redraw();
  }

  function jump(key,name) {
    if(pair[key] && pair[key]!==result) {
      result=pair[key]; direction.value=key;
      table();
    }
    const i=result.stats[metric(key)][name], e=result.events[i];
    if(!e) return;
    zoom=true;
    pick(i,null,key==="post"?e.after.x:key==="pre"?e.before.x:key==="settle"?e.stable:e.mid);
  }

  function clear(message) {
    pair=result=bank=geometry=null; index=-1;
    cancelAnimationFrame(animation);
    for(const id of ["Prev","Next","Zoom","Peak","Problem","Csv"]) $(id).disabled=true;
    for(const id of ["Label","Auto","Warning","Info","Cursor","Key"]) $(id).textContent="";
    $("Problem").textContent="Проверить"; $("Zoom").textContent="К фронту";
    $("Warning").textContent=message;
    $("Graph").hidden=$("Stats").hidden=$("Details").hidden=cross.hidden=true;
  }

  function focus(target,mid,mate) {
    const {events,banks}=result;
    const b=banks.find(r=>r.trace===target);
    let i=mate??(b?.count?b.offset:-1);
    if(i>=0 && mid!=null && mate==null) {
      for(let j=i+1;j<b.offset+b.count;j++)
        if(Math.abs(events[j].mid-mid)<Math.abs(events[i].mid-mid)) i=j;
    } else if(!b && events.length) i=Math.max(0,events.findIndex(e=>!e.reason));
    pick(i,b??banks[0]);
  }
  function changeDirection(key) {
    if(!pair || pair[key]===result) return;
    const previous=result.events[index];
    result=pair[key]; direction.value=key;
    table();
    focus(bank?.trace,previous?.mid,previous?.mate);
  }

  function settings() {
    const range=mode.value==="minmax";
    $("Title").textContent=range?"Фронты":"Фронты и выбросы";
    $("Fields").hidden=mode.value!=="manual";
    $("Peak").hidden=tolerance.closest("label").hidden=windowSize.closest("label").hidden=range;
    for(const k of ["pre","post","settle"]) cells[k].row.hidden=range;
    $("Note").textContent=!capture?"":sourceNote(capture)+(range?
      " Min-Max берёт крайние отсчёты каждого сегмента. Проверьте, что виден весь размах и нет помех. "+
      "Выбросы и установление требуют полок.":
      " Подъём и спад относятся к одному высокому импульсу. T — время выбранного перехода. "+
      "Окна выбросов по 3T. Установление отсчитывается от 50 %, "+
      "в конце окна нужен непрерывный участок в допуске длиной не менее T.");
  }

  function update(target=bank?.trace,mid=result?.events[index]?.mid) {
    if(!capture) return;
    const {traces,saved}=capture;
    const selected=set.value==="saved"?saved:set.value.startsWith("bank")?traces[+set.value.slice(4)]:null;
    const filter=selected?"one":set.value;
    for(const input of [low,high]) input.removeAttribute("aria-invalid");
    try {
      const levels=mode.value==="manual"?[parse(low),parse(high)]:mode.value==="minmax"?"minmax":null;
      pair=analyzeStepPair(capture,{channel:+ch.value,set:filter,selected,
        percent:+percent.value,tolerance:+tolerance.value,window:+windowSize.value,levels});
      result=pair[direction.value];
      dialog.style.setProperty("--step-color",stepColors[result.p.channel]);
      $("Csv").disabled=!result.banks.length;
      table();
      focus(selected??target,mid);
    } catch(error) {
      if(mode.value==="manual") for(const input of [low,high]) input.setAttribute("aria-invalid","true");
      clear(error.message);
    }
  }
  async function load() {
    const ticket=++generation, demo=source.value==="demo";
    capture=null;
    clear("");
    mode.value="auto"; settings();
    $("Origin").textContent="Чтение…";
    try {
      if(demo && !exampleData) {
        const data=await example(stepExample);
        if(ticket!==generation || !dialog.open) return;
        exampleData=data;
      }
      capture=demo?exampleData:original.capture;
      const {h,traces,native,saved}=capture;
      const opts=demo?{}:original;
      const t=opts.trace??traces[0];
      $("Origin").textContent=$("Origin").title=sourceName(capture);
      $("Origin").classList.toggle("demo",!!capture.synthetic);
      settings();
      for(const o of ch.options) o.disabled=!(h.enabled&1<<o.value);
      const k=opts.channel??h.channel;
      ch.value=String(h.enabled&1<<k?k:h.enabled===2?1:0);
      direction.value=opts.rising===false?"fall":"rise";
      set.replaceChildren(new Option("Все сегменты","all"));
      if(!native) {
        set.add(new Option("Принятые","accepted"));
        set.add(new Option("Отклонённые","rejected"));
        set.add(new Option("Без триггера","timeout"));
      }
      for(const tr of traces) set.add(new Option(segment(tr),"bank"+tr.index));
      if(saved) set.add(new Option(segment(saved),"saved"));
      set.value=t.saved?"saved":opts.set==="one"?"bank"+t.index:opts.set??"all";
      zoom=true;
      update(t,opts.mid);
    } catch(error) { clear(error.message); }
  }
  source.onchange=load;
  direction.onchange=()=>changeDirection(direction.value);
  for(const control of [ch,set,percent,tolerance,windowSize]) control.onchange=()=>{
    if(control===ch && mode.value==="manual") {
      mode.value="auto"; settings();
    }
    update();
  };
  mode.onchange=()=>{
    if(mode.value==="manual") {
      low.value=field(bank?.lowV); high.value=field(bank?.highV);
    }
    settings();
    update();
  };
  low.oninput=high.oninput=()=>update();
  $("Prev").onclick=()=>pick(index-1);
  $("Next").onclick=()=>pick(index+1);
  $("Peak").onclick=()=>jump("post","max");
  $("Problem").onclick=()=>{
    const n=result.events.length;
    for(let i=1;i<=n;i++) {
      const j=(index+i)%n;
      if(issues(result.events[j]).length) {zoom=true; pick(j); break;}
    }
  };
  $("Zoom").onclick=()=>{ zoom=!zoom; pick(index,null,cursor); };
  $("Details").onclick=()=>{
    const expanded=$("Stats").classList.toggle("expanded");
    $("Details").setAttribute("aria-expanded",expanded);
    $("Details").textContent=expanded?"Скрыть статистику":"Показать статистику";
  };
  $("Csv").onclick=()=>{
    const stem=capture.native?"scope_"+capture.native.format.toLowerCase():
      (capture.synthetic?"demo_":"")+"fpga_"+capture.h.frame;
    save(stepCsv(result,result.p.rising?pair.fall:pair.rise),
      stem+"_ch"+(+ch.value+1)+"_"+direction.value+"_steps.csv","text/csv");
  };
  canvas.onpointermove=canvas.onpointerdown=e=>{ if(geometry) move(geometry.index(e.offsetX)); };
  canvas.onkeydown=e=>{
    if(!geometry || !["Home","End","ArrowLeft","ArrowRight","ArrowUp","ArrowDown"].includes(e.key)) return;
    e.preventDefault();
    if(e.key==="ArrowUp" || e.key==="ArrowDown") $(e.key==="ArrowUp"?"Prev":"Next").click();
    else move(e.key==="Home"?geometry.start:e.key==="End"?geometry.end:cursor+(e.key==="ArrowLeft"?-1:1));
  };
  new ResizeObserver(redraw).observe(canvas);
  $("Close").onclick=()=>dialog.close();
  dialog.addEventListener("close",()=>{
    if(dialog.open) return;
    generation++;
    original=capture=null;
    clear("");
  });
  return (data,trace,options={})=>{
    original={capture:data,trace,...options};
    source.options[0].textContent=data.native?"Запись WAV":"Текущий кадр";
    source.value=options.demo?"demo":"data";
    percent.value="10"; tolerance.value="2"; windowSize.value="5";
    dialog.showModal();
    dialog.scrollTop=0;
    load();
  };
}
