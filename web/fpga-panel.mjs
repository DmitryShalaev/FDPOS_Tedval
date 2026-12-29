import { alignBanks, alignedCsv, bankCsv, sampleCsv, volts, durationNs, decodeArchive, readCapture, MAX_ARCHIVE } from "./fpga-data.mjs";
import { deepExample } from "./fpga-deep-demo.mjs";
import { decodeWaveform } from "./fpga-wave.mjs";
import { setupDepth } from "./fpga-scope.mjs";
import { setupLogic } from "./fpga-logic-view.mjs";
import { setupSteps } from "./fpga-step-view.mjs";
import { setupMask } from "./fpga-mask-view.mjs";
import { setupLaneView } from "./fpga-lane-view.mjs";
import { readHealth } from "./fpga-lanes.mjs";
import { setupModuleEditor } from "./module-editor.mjs";
import { setupReplay } from "./module-replay.mjs";

const $ = id=>document.getElementById(id);
const colors = ["#ffdd00","#00ddff"];
const time = ns => !Number.isFinite(ns) ? "—" : Math.abs(ns) >= 1e6 ? (ns/1e6).toFixed(3)+" мс" :
  Math.abs(ns) >= 1e3 ? (ns/1e3).toFixed(3)+" мкс" : +ns.toFixed(3)+" нс";
const voltage = v => Math.abs(v) >= 1 ? +v.toFixed(4)+" В" : +(v*1000).toFixed(2)+" мВ";
const sample = n => Math.max(0, Math.min(255, Math.round(n)));
const cause = b => b.accepted ? "Принят" : b.latched ? "Отклонён" : "Без триггера";
const classify = b => b.invalid || b.clip.some(Boolean) ? "clip" : b.hits ? "hit" :
  b.accepted ? "kept" : b.latched ? "rejected" : "missed";
const signal = (h,k,q) => voltage(volts(h,k,q));

function pairs(id, items) {
  $(id).replaceChildren(...items.flatMap(([label,value]) => {
    const dt = document.createElement("dt"), dd = document.createElement("dd");
    dt.textContent = label;
    dd.textContent = value;
    return [dt,dd];
  }));
}

function draw(plot, h, trace, cursor, group) {
  const box = plot.getBoundingClientRect();
  const w = Math.round(box.width), height = Math.round(box.height);
  if (!w || !height) return;
  const scale = Math.min(3, window.devicePixelRatio || 1);
  if (plot.width !== Math.round(w*scale)) plot.width = Math.round(w*scale);
  if (plot.height !== Math.round(height*scale)) plot.height = Math.round(height*scale);
  const c = plot.getContext("2d");
  c.setTransform(scale,0,0,scale,0,0);
  c.fillStyle = "#050707";
  c.fillRect(0,0,w,height);
  if (!trace) return;
  const small = w < 520;
  const left = small?61:84, right = w - (small?12:22);
  const top = 36, bottom = height-30;
  const xs = (right-left)/255, x = i=>left+xs*i;
  const at = i=>time((i-(group?.zero ?? 0))*1e9/h.rate);
  const span = (bottom-top)/(h.enabled===3 ? 2 : 1);
  const from = trace.crossing/65536 - trace.start;
  const to = from+trace.width/65536;
  const accent = trace.short || trace.hits ? "#ff947d" : "#71caff";
  const label = (s,x,y,color="#aab4ba",align="left") => {
    c.fillStyle = color;
    c.textAlign = align;
    c.fillText(s,x,y);
  };
  const line = (x1,y1,x2,y2,color,width=1) => {
    c.beginPath(); c.moveTo(x1,y1); c.lineTo(x2,y2);
    c.strokeStyle = color; c.lineWidth = width; c.stroke();
  };
  c.font = (small?"11":"13") + 'px "Segoe UI",sans-serif';
  c.textBaseline = "middle";
  if (trace.width) {
    const a = x(from), b = x(Math.min(to,255));
    c.fillStyle = trace.short || trace.hits ? "#301c17" : "#122733";
    c.fillRect(a,top,Math.max(b-a,.5),bottom-top);
    const duration = (trace.positive?"T+  ":"T−  ") + time(trace.ns) + (trace.short?"   < 4 Δt":"");
    const half = c.measureText(duration).width/2+2;
    label(duration,Math.max(left+half,Math.min(right-half,(a+b)/2)),13,accent,"center");
    line(a,26,b,26,accent,1.3);
    for(const point of to > 255 ? [a] : [a,b]) {
      line(point,22,point,top,accent,1.3);
      c.setLineDash([5,4]);
      line(point,top,point,bottom,accent+"90");
      c.setLineDash([]);
    }
    if(to>255) label("→",right,25,accent,"right");
  }
  // Keep the crossing at a labelled zero. The nice step is in time
  // units, not an integer multiple of samples. Cursor data stay raw.
  const origin = group?.zero ?? 0;
  const dt = 1e9/h.rate, width = right-left;
  const spacing = Math.max(50,...[0,255].map(i=>c.measureText(at(i)).width+16));
  const target = 255*dt/Math.max(1,Math.floor(width/spacing));
  const decade = 10**Math.floor(Math.log10(target));
  const step = decade*[1,2,5,10].find(v=>decade*v>=target*(1-1e-12));
  for (let j=Math.ceil(-origin*dt/step); j*step<=(255-origin)*dt; ++j) {
    const pos = x(origin+j*step/dt), value = time(j*step);
    const half = c.measureText(value).width/2;
    if (j && pos+half>w-1) continue;
    line(pos,top,pos,bottom,j===0?"#859398":"#303638");
    label(value,Math.min(w-half-1,pos),height-14,j===0?"#f5f8fa":"#aab4ba","center");
  }
  const xCursor = x(cursor);
  line(xCursor,top-5,xCursor,bottom,"#e2e8eb88");
  let lane = 0;
  trace.channels.forEach((row,k)=>{
    if (!row) return;
    const y0 = top+span*lane++, y1 = y0+span, pad = Math.min(29,span*.22);
    const {min,max} = group?.range[k] ?? {min:Math.min(...row),max:Math.max(...row)};
    const half = Math.max(256,(max-min)/2), mid = (min+max)/2;
    const y = q=>y0+span/2 - (q-mid)/half*(span/2-pad);
    const ink = colors[k];
    for(let i=0; i<=4; ++i) line(left,y0+i*span/4,right,y0+i*span/4,i===2?"#494f52":"#282d30");
    label("CH"+(k+1),left-10,y0+span/2,ink,"right");
    if (max!==min) {
      label(signal(h,k,max),left-7,y(max),ink,"right");
      label(signal(h,k,min),left-7,y(min),ink,"right");
    }
    if (k===h.channel && trace.mid && y(trace.mid)>y0 && y(trace.mid)<y1) {
      c.setLineDash([3,5]);
      line(left,y(trace.mid),right,y(trace.mid),ink+"88");
      c.setLineDash([]);
    }
    if (group) {
      c.save();
      c.beginPath();
      c.rect(left,y0,right-left,span);
      c.clip();
      c.lineJoin = "round";
      c.strokeStyle = (k===0?"#ae9a47":"#3f91a6")+"82";
      c.lineWidth = 1.2;
      for (const {t,shift} of group.points) {
        if (t===trace) continue;
        const samples = t.channels[k];
        c.beginPath();
        for(let i=0; i<samples.length; ++i) c.lineTo(x(i+shift),y(samples[i]));
        c.stroke();
      }
      c.restore();
    }
    c.beginPath();
    for(let i=0; i<row.length; ++i) c.lineTo(x(i),y(row[i]));
    c.lineWidth = group ? 2.4 : 1.8;
    c.lineJoin = "round";
    c.strokeStyle = ink;
    c.stroke();
    if (xs>=2.6) {
      c.fillStyle=ink;
      for(let i=0; i<row.length; ++i) c.fillRect(x(i)-1.2,y(row[i])-1.2,2.4,2.4);
    }
    c.fillStyle="#050707";
    c.beginPath(); c.arc(xCursor,y(row[cursor]),4.1,0,2*Math.PI); c.fill(); c.stroke();
  });
  return {left,xs,at};
}

async function example(data) {
  const compressed = Uint8Array.from(atob(data), c=>c.charCodeAt(0));
  const stream = new Blob([compressed]).stream().pipeThrough(new DecompressionStream("deflate"));
  return decodeArchive(await new Response(stream).arrayBuffer());
}

export function createEventPanel({save,reportError,onIdentify,onChange,openPwm}) {
  const plot = $("eventPlot"), open = $("eventFile");
  let link, capture, trace, active = false, auto = false, timer, operation, controller;
  let source = "", sourceLink, cursor = 128, geometry, animation, group, aligned = false;
  const logic=setupLogic(save,example);
  const steps=setupSteps(save,example);
  const depth=setupDepth(save,logic,steps,openPwm);
  const mask=setupMask(save);
  const lanes=setupLaneView({save,health,example});
  let readingFull=false;
  setupModuleEditor(save,setupReplay(()=>capture));
  function controls() {
    $("eventRead").disabled = !link || !!operation || auto;
    $("eventLanes").disabled=!!operation;
    $("eventLogic").disabled=!!operation;
    $("eventFull").disabled = !link || !!operation && !readingFull || auto;
    $("eventFull").classList.toggle("reading",readingFull);
    $("eventFull").textContent=readingFull?"Отмена":"Полный кадр";
    $("eventDepth").disabled = !capture?.deep || !trace || !!operation;
    $("eventSteps").disabled = !capture?.deep || !trace || !!operation;
    $("eventPwm").disabled = !openPwm || !capture?.deep || !trace?.full || !!operation;
    $("eventMask").disabled = !capture?.deep || !!operation;
    $("eventDepth").title = capture?.deep?"Все периоды, длительности и сдвиг каналов":
      "Нажмите «Полный кадр» для разбора всех отсчётов";
    $("eventStream").disabled = !link || !!operation && !auto;
    $("eventStream").setAttribute("aria-pressed",auto);
    $("eventStream").textContent = auto ? "Пауза чтения" : "Авточтение";
    $("eventDemo").disabled = $("eventOpen").disabled = auto || !!operation;
    $("eventSave").disabled = !capture;
    $("traceCsv").disabled = !trace;
    $("traceCsv").textContent = aligned ? "Группа CSV" : "Сигнал CSV";
    $("eventAlign").disabled = !group;
    $("eventAlign").textContent = (aligned?"Совмещено":"Совместить")+(group?" · "+group.points.length:"");
    $("eventAlign").setAttribute("aria-pressed",aligned);
    $("bankCsv").disabled = !capture?.h.ready;
    $("eventSaved").disabled = !capture?.saved;
    $("eventSaved").setAttribute("aria-pressed",!!trace?.saved);
  }
  function redraw() {
    if (!active) return;
    cancelAnimationFrame(animation);
    animation = requestAnimationFrame(()=>{
      if (!active) return;
      geometry = draw(plot,capture?.h,trace,cursor,aligned?group:null);
      const h = capture?.h;
      $("eventTime").textContent = geometry ? (aligned?"От фронта  ":"Δt  ")+geometry.at(cursor) : "";
      for(let k=0;k<2;k++) {
        const q = trace?.channels[k]?.[cursor];
        $("eventV"+(k+1)).textContent = q == null ? "" : "CH"+(k+1)+"  "+signal(h,k,q);
      }
      $("eventPosition").textContent = trace ? "Отсчёт "+(trace.start+cursor+1)+" из "+h.samples : "";
    });
  }
  function pause() {
    auto = false;
    clearTimeout(timer);
    controller?.abort();
    controls();
  }
  function choose(t, keepCursor = false) {
    trace = t;
    group = t && alignBanks(capture,t);
    if (!group) aligned = false;
    if (!keepCursor) cursor = t?.width ? sample((t.crossing+t.width>(t.start+255)*65536 ?
      t.crossing : t.crossing+t.width/2)/65536-t.start) : 128;
    const h = capture?.h;
    for (const button of $("bankBar").children)
      button.setAttribute("aria-pressed",!!t && !t.saved && +button.dataset.index===t.index);
    $("eventSelection").textContent = !t?"Фрагмент":(t.saved?"Минимум · ":"Сегмент ")+(t.index+1);
    $("eventDirection").textContent = t?"Кадр "+t.frame:"";
    pairs("bankDetails",!t?[]:[
      ["Триггер",cause(t)],["Позиция в кольце",t.ring],
      ["Мин. T+",time(durationNs(t.high,h.rate))],["Мин. T−",time(durationNs(t.low,h.rate))],
      ["Интервалы",t.pulses],["Ниже порога",h.limit?t.hits:"—"]
    ]);
    const notes = [];
    if (t) {
      if (t.short) notes.push("Меньше 4 интервалов АЦП. Длительность приближённая.");
      if (t.clip.some(Boolean)) notes.push("Перегрузка "+t.clip.flatMap((v,k)=>v?["CH"+(k+1)]:[]).join(", ")+".");
      if (t.quiet) notes.push("Малый размах. Поиск пропущен.");
      if (t.disabled) notes.push("Выбранный вход выключен.");
      if (t.check==="leading") notes.push("Второй фронт за пределами фрагмента.");
      if (t.check==="brackets") notes.push("Оба пересечения видны. Подтверждение вне фрагмента.");
    }
    const details = [];
    if (aligned) details.push("Отсчёт времени от 50 % "+(t.positive?"нарастания":"спада")+" CH"+(h.channel+1)+
      ". Диапазон минимумов "+time(group.min)+" … "+time(group.max)+". Курсор на сегменте "+(t.index+1)+".");
    else if (t) details.push("256 отсчётов до интерполяции. Время от начала фрагмента.");
    if (t?.full) details.push("В «Интервалы» доступны все "+h.samples+" отсчётов.");
    if (t?.check==="verified") details.push("Оба перехода проверены по Q6.");
    $("eventQuality").textContent = [...notes,...details].join(" ");
    $("eventQuality").classList.toggle("bad",!!notes.length);
    $("eventEmpty").hidden = !!t;
    $("eventEmpty").textContent = t ? "" : !capture ?
      "Нажмите «Считать кадр». Включите на приборе «ACQ → Сегменты FPGA»." :
      !h.mode?"Сегменты выключены. Выберите CH1, CH2 или TRI в меню ACQ на приборе.":
      h.ready?"Нет доступных фрагментов. Проверьте конфигурацию захвата.":
      "Ожидание данных. Выберите Auto и развёртку от 5 нс/дел до 1 мс/дел.";
    redraw();
    controls();
  }
  function show(data, origin) {
    capture = data;
    sourceLink = origin==="USB" ? link : null;
    source = data.synthetic && origin.startsWith("Файл") ? "Файл · ДЕМО · "+origin.slice(7) : origin;
    const {h,mod,saved,traces} = data;
    $("eventOrigin").textContent = source;
    $("eventOrigin").className = data.synthetic?"demo":"";
    $("eventId").textContent = [
      h.ready && "Кадр "+h.frame,
      h.triggeredStop ? "STOP по порогу" : h.armed ? "STOP взведён" : "",
      h.stopped ? (!h.triggeredStop && "STOP") : h.ready && !h.active && "Последний",
    ].filter(Boolean).join(" · ");
    $("eventRate").textContent = h.ready ? +(h.rate/1e6).toFixed(6)+" Мвыб/с" : "";
    $("eventWindow").textContent = h.ready ? h.samples+" отсч. · "+time(h.division*1e9)+"/дел" : "";
    $("eventChannel").textContent = h.ready?"Канал CH"+(h.channel+1):"Сегменты FPGA";
    $("eventCount").textContent = h.ready?h.captured+" из "+h.requested:"";
    const latched = h.banks.filter(b=>b.latched).length;
    pairs("bankStats", !h.ready ? [] : [
      ["Срабатывания FPGA",latched],["Принято на экран",h.accepted],
      ["Без триггера",h.captured-latched],["Порог",h.limit?time(h.limit):"Выключен"],
      ["Ниже порога за кадр",h.limit?h.hits:"—"],["С начала серии",h.limit?h.total:"—"]
    ]);
    const strip = $("bankBar");
    strip.style.setProperty("--columns",Math.min(h.requested,12));
    strip.replaceChildren(...h.banks.map(b=>{
      const button = document.createElement("button");
      button.textContent = b.index+1;
      button.dataset.index = b.index;
      button.dataset.state = classify(b);
      button.disabled = b.invalid;
      const desc = b.invalid?"Ошибка данных":b.clip.some(Boolean)?"Перегрузка":
        cause(b)+(b.width?" · "+time(b.ns):"")+(b.hits?" · Ниже порога":"");
      button.title = "Сегмент "+(b.index+1)+" · "+desc;
      button.setAttribute("aria-label",button.title);
      button.onclick = ()=>{ pause(); choose(traces[b.index]); };
      return button;
    }));
    $("eventSaved").textContent = saved ? "Минимум  " + time(saved.ns) + " · Кадр " + saved.frame : "Нет сохранённого минимума";
    $("modName").textContent = mod.name || "SCOPE.MOD";
    pairs("modResults",mod.rows.map(r=>[r.label,r.value==null?"—":
      (Math.abs(r.value)>1e8 || r.value && Math.abs(r.value)*10**r.digits < .5 ?
        r.value.toExponential(3):r.value.toFixed(r.digits))+(r.unit?" "+r.unit:"")]));
    $("modInfo").textContent = mod.status!==1 ? mod.message :
      "Кадр "+mod.frame+" · Обновлений "+mod.updates+" · CRC "+mod.crc.toString(16).padStart(8,"0")+
      (mod.stopped?" · STOP":!mod.active?" · Пауза":"")+(mod.inputs&24?" · Перегрузка":"");
    $("modInfo").classList.toggle("bad",mod.status>1 || !!(mod.inputs&24));
    choose(traces[h.best] || traces.find(Boolean) || null);
    onChange?.();
  }
  async function load(reader, origin, full=false) {
    if (operation || !active) return;
    const c = controller = new AbortController();
    readingFull=full;
    operation = Promise.resolve().then(()=>reader(c.signal));
    controls();
    try {
      const data = await operation;
      if (!active || c.signal.aborted) return;
      if (data.native) {
        depth(data,data.traces[0]);
        return; // Closing the card record preserves the current USB frame.
      }
      if (origin==="USB") onIdentify();
      show(data,origin);
      if (full && data.deep && trace) depth(data,trace,source);
    } catch (e) {
      auto = false;
      if (!c.signal.aborted) reportError(e);
    } finally {
      operation = null;
      readingFull=false;
      controller = null;
      controls();
      if (auto && active) timer = setTimeout(read,700);
    }
  }
  const read = ()=>link && load(signal=>readCapture(link,signal),"USB");
  const demo = ()=>load(()=>example(deepExample),"ДЕМО · ARM");
  async function health() {
    if (!active || !link || operation) return;
    const c=controller=new AbortController();
    operation=readHealth(link);
    controls();
    try {
      const report=await operation;
      if (!c.signal.aborted) {
        onIdentify();
        onChange?.();
        return report;
      }
    } finally { controller=operation=null; controls(); }
  }
  $("eventLanes").onclick=()=>{ pause(); lanes(capture,trace,!!link); };
  $("eventLogic").onclick=()=>{ pause(); logic(capture,trace,!capture?.deep || source==="ДЕМО · ARM"); };
  $("eventDemo").onclick = demo;
  $("eventRead").onclick = read;
  $("eventFull").onclick = ()=>{
    if (readingFull) { controller?.abort(); return; }
    if (!link || auto || operation) return;
    const progress=(done,total)=>{ $("eventFull").textContent="Отмена · "+Math.floor(100*done/total)+"%"; };
    load(signal=>readCapture(link,signal,{deep:true,progress}),"USB",true);
  };
  $("eventDepth").onclick = ()=>{ pause(); depth(capture,trace,source); };
  $("eventSteps").onclick = ()=>{ pause(); steps(capture,trace,{demo:source==="ДЕМО · ARM"}); };
  $("eventPwm").onclick = async ()=>{
    if (!openPwm || !capture?.deep || !trace?.full || operation) return;
    pause();
    try { await openPwm(capture,trace,source); } catch(error) { reportError(error); }
  };
  $("eventMask").onclick = ()=>{ pause(); mask(capture,trace); };
  $("eventStream").onclick = ()=>{
    if (auto) pause();
    else if (!operation && link) { auto=true; read(); }
  };
  $("eventSaved").onclick = ()=>{ pause(); choose(capture.saved); };
  $("eventOpen").onclick = ()=>open.click();
  open.onchange = async ()=>{
    const file = open.files[0];
    open.value="";
    if (!file) return;
    pause();
    await load(async ()=>{
      if (file.size>MAX_ARCHIVE) throw new Error("Слишком большой файл FSE или WAV.");
      const buffer=await file.arrayBuffer();
      return /\.wav$/i.test(file.name) || buffer.byteLength>=4 && new DataView(buffer).getUint32(0)===50
        ? decodeWaveform(buffer,file.name) : decodeArchive(buffer);
    }, "Файл · "+file.name);
  };
  const name = ()=> (capture.synthetic?"demo_":"")+"fpga_"+capture.h.frame;
  $("eventAlign").onclick = ()=>{
    if (!group) return;
    pause();
    aligned = !aligned;
    choose(trace,true);
  };
  $("eventSave").onclick = ()=>save(capture.buffer,name()+".fse","application/octet-stream");
  $("bankCsv").onclick = ()=>save(bankCsv(capture),name()+"_segments.csv","text/csv");
  $("traceCsv").onclick = ()=>aligned ?
    save(alignedCsv(capture,trace,group),name()+"_aligned_"+(trace.index+1)+".csv","text/csv") :
    save(sampleCsv(capture,trace),name()+"_"+trace.frame+"_"+(trace.index+1)+".csv","text/csv");
  plot.addEventListener("pointermove",e=>{
    if (geometry && trace) { cursor=sample((e.offsetX-geometry.left)/geometry.xs); redraw(); }
  });
  plot.addEventListener("keydown",e=>{
    if (trace && ["ArrowRight","ArrowLeft","Home","End"].includes(e.key)) {
      e.preventDefault();
      cursor = e.key==="Home"?0:e.key==="End"?255:sample(cursor+(e.key==="ArrowRight"?1:-1));
      redraw();
    }
  });
  new ResizeObserver(redraw).observe(plot);
  return {
    get demo() { return !!capture?.synthetic; },
    async enter(display) {
      active=true;
      link=display;
      if (!capture && !link) await demo();
      else if (!capture) choose(null);
      else {
        if (source==="USB" && sourceLink!==link) {
          source="Сохранённый кадр USB";
          sourceLink=null;
          $("eventOrigin").textContent=source;
        }
        controls();
        redraw();
      }
    },
    async leave() {
      active=false;
      pause();
      $("laneDialog").close();
      $("stepDialog").close();
      $("logicDialog").close();
      $("maskDialog").close();
      $("depthDialog").close();
      await operation?.catch(()=>{});
      link=null;
    }
  };
}
