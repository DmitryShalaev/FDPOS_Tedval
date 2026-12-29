// The sine fixture is a separate capture. Selecting it never displaces a
// USB frame or changes the waveform selected in the main FPGA window.
import { inspectLanes, lanesCsv } from "./fpga-lanes.mjs";
import { sineExample } from "./fpga-sine-demo.mjs";

const $=id=>document.getElementById(id);
const fmt=(x,n=2)=>Number(x.toFixed(n)).toLocaleString("ru-RU",{maximumFractionDigits:n});
const signed=(x,n)=>Number(x.toFixed(n))>0?"+"+fmt(x,n):fmt(x,n);
const frequency=hz=>hz>=1e6?fmt(hz/1e6,6)+" МГц":fmt(hz,2)+" Гц";
const volts=v=>Math.abs(v)<1?fmt(1000*v,3)+" мВ":fmt(v,5)+" В";
function node(tag,text) {
  const x=document.createElement(tag);
  x.textContent=text;
  return x;
}

function table(result) {
  const {hz,automatic,lanes,rate,samples,images,amplitude,dc}=result;
  const stats=[
    [automatic?"Частота · авто":"Частота · задана",frequency(hz)],
    ["Амплитуда",volts(amplitude)],["Среднее",volts(dc)],
    ["Частота АЦП",fmt(rate/1e6,6)+" Мвыб/с"],
    ["Точек на линию",fmt(samples/lanes.length)]
  ];
  $("laneStats").replaceChildren(...stats.map(([label,value])=>{
    const row=document.createElement("div");
    row.append(node("dt",label),node("dd",value));
    return row;
  }));
  const columns=[["offsetMv",2],["gainPct",3],["timePs",2]];
  const maxima=columns.map(([key])=>Math.max(1e-10,...lanes.map(l=>Math.abs(l[key]))));
  $("laneRows").replaceChildren(...lanes.map(v=>{
    const row=document.createElement("tr"), name=node("th",String(v.lane));
    name.scope="row";
    name.title="Позиция в группе отсчётов · "+(v.i+1);
    row.append(name);
    columns.forEach(([key,digits],k)=>{
      const x=v[key], cell=node("td",signed(x,digits)), bar=document.createElement("i");
      bar.setAttribute("aria-hidden","true");
      bar.style.setProperty("--size",48*Math.abs(x)/maxima[k]+"%");
      bar.className=x<0?"negative":"positive";
      cell.append(bar);
      row.append(cell);
    });
    row.append(node("td",signed(v.phaseDeg,3)),node("td",fmt(v.residualMv,2)),node("td",fmt(v.noisePs,2)));
    return row;
  }));
  $("laneImages").replaceChildren(...images.slice(0,4).map(r=>{
    const item=document.createElement("li");
    item.append(node("span",r.kind==="dc"?"Смещение":"Синус"),
      node("strong",frequency(r.hz)),node("span",fmt(r.dbc,1)+" дБн"));
    return item;
  }));
  $("laneForecast").hidden=!images.length;
}

export function setupLaneView({save,health,example}) {
  const dialog=$("laneDialog"), mode=$("laneSource"), segment=$("laneSegment");
  const input=$("laneInput"), freq=$("laneFreq"), read=$("laneHealth");
  let current,selected,demo,frame,records,trace,result,version=0;

  function message(text) {
    $("laneError").hidden=!text;
    $("laneError").textContent=text;
    $("laneResult").hidden=!!text;
    $("laneCsv").disabled=!!text;
  }
  function evaluate() {
    result=null;
    trace=records[+segment.value];
    if (!trace) {
      message("Выберите «Полный кадр» на вкладке FPGA или откройте пример с синусом.");
      return;
    }
    const value=freq.value.trim().replace(",",".");
    const hz=value ? (/^(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?$/i.test(value)?Number(value):NaN) : null;
    try {
      result=inspectLanes(frame.h,trace,+input.value,{hz});
      table(result);
      message("");
    } catch (e) { message(e.message); }
  }
  async function select() {
    const id=++version;
    const simulated=mode.value==="sine";
    $("laneSave").hidden=!simulated;
    $("laneSave").disabled=true;
    segment.disabled=input.disabled=freq.disabled=true;
    segment.replaceChildren();
    input.replaceChildren();
    freq.value="";
    $("laneOrigin").textContent="";
    records=[];
    frame=null;
    message("Чтение…");
    if (simulated && !demo) {
      try { demo=await example(sineExample); }
      catch (e) { if (id===version) message(e.message); return; }
      if (id!==version) return;
    }
    frame=simulated?demo:current;
    $("laneOrigin").textContent=(frame?.synthetic?"ДЕМО · ":"")+
      (frame?.h.ready?"Кадр "+frame.h.frame:"Нет кадра");
    $("laneOrigin").classList.toggle("demo",!!frame?.synthetic);
    if (!frame?.deep) { evaluate(); return; }
    $("laneSave").disabled=false;
    records=frame.traces.filter(t=>t?.full);
    if (frame.saved?.full) records.push(frame.saved);
    segment.replaceChildren(...records.map((t,i)=>new Option(
      t.saved?"Минимум · "+t.frame:"Сегмент "+(t.index+1),i)));
    if (!simulated) segment.selectedIndex=Math.max(0,records.indexOf(selected));
    for(let k=0;k<2;k++) if (frame.h.enabled & 1<<k)
      input.add(new Option("CH"+(k+1),k));
    if (frame.h.enabled & 1<<frame.h.channel) input.value=frame.h.channel;
    segment.disabled=input.disabled=freq.disabled=false;
    evaluate();
  }
  segment.onchange=input.onchange=freq.oninput=evaluate;
  mode.onchange=select;
  $("laneAuto").onclick=()=>{ freq.value=""; evaluate(); };
  $("laneCsv").onclick=()=>{
    if (!result) return;
    save(lanesCsv(result,trace,frame.synthetic),(frame.synthetic?"demo_":"")+
      "adc_"+trace.frame+"_"+(trace.index+1)+"_ch"+(result.ch+1)+".csv","text/csv");
  };
  $("laneSave").onclick=()=>save(demo.buffer,"demo_arm_sine.fse","application/octet-stream");

  const status=$("laneStatus");
  read.onclick=async()=>{
    read.disabled=true;
    status.textContent="Ожидание DHC3…";
    try {
      const report=await health();
      if (!dialog.open || !report) return;
      status.textContent="С включения · Срывов "+report.lost+" · Поздних IRQ "+report.recovered+
        " · Срывы по линиям 0–7  "+report.lanes.join(" / ")+
        " · Нет готовности FPGA в Auto "+report.auto+" · В Roll "+report.roll+
        " · Задания MS5351M"+report.clocks.map(({hz,errors},k)=>
          " · CLK"+k+(k?" GEN ":" АЦП ")+(hz?hz+" Гц":"нет подтверждения")+
          ", ошибок записи "+errors).join("")+
        " · Ошибок команд FPGA "+report.jobs.failures+" · Нет приёма "+report.jobs.start+
        " · Нет результата "+report.jobs.ready+" · Не подтверждены группы "+
        (report.jobs.invalid?Array.from({length:15},(_,j)=>report.jobs.invalid&(1<<j)?
          (0xb5+j).toString(16).toUpperCase():"").filter(Boolean).join(", "):"—");
    } catch (e) {
      status.textContent=e.usbStatus==="stall"?"Для чтения счётчиков требуется Plus T10.":e.message;
    } finally { read.disabled=false; }
  };
  $("laneClose").onclick=()=>dialog.close();
  dialog.addEventListener("close",()=>{
    if (dialog.open) return;
    ++version;
    frame=current=selected=trace=result=records=null;
  });
  return (capture,initial,connected)=>{
    current=capture;
    selected=initial;
    $("laneDetails").checked=false;
    mode.value="current";
    status.textContent=connected?"Счётчики подключённого прибора читаются отдельно от кадра.":
      "Счётчики доступны при подключении Plus T10 по USB.";
    read.disabled=!connected;
    select();
    dialog.showModal();
    dialog.scrollTop=0;
  };
}
