// The decoder owns an immutable snapshot. Selecting a built-in example
// neither changes the current capture nor touches the instrument.
import { decodeLogic, logicCsv, logicHex, busIssues, busRoles } from "./fpga-logic.mjs";
import { logicExamples } from "./fpga-logic-demo.mjs";
import { time, plotRecord } from "./fpga-scope.mjs";

const el=id=>document.getElementById("logic"+id);
const text=(id,s)=>{ el(id).textContent=s; };
const PAGE=5;
const bits=r=>r.bits.map(b=>b.v??"?").join("");
const signed=(id,optional=false)=>{
  const raw=el(id).value.trim().replace(",",".");
  if(!raw && optional) return null;
  return /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/.test(raw)?Number(raw):NaN;
};
const role=r=>[busRoles[r.role],r.address!=null && r.role.startsWith("addr")?
  logicHex(r.address,r.role==="addr7"?7:10):null,r.rw].filter(Boolean).join(" ");
const status=r=>[r.ack==null?"":r.ack?"ACK":"NACK",...r.issues.map(i=>busIssues[i])].filter(Boolean).join(" · ") || "—";
const code=(r,n)=>{
  if(r.code==null) return "—";
  const ascii=r.code>=32 && r.code<127?"  "+String.fromCharCode(r.code):"";
  return logicHex(r.code,n)+ascii;
};
const fmt=v=>String(+v.toPrecision(5));

export function setupLogic(save,example) {
  const dialog=el("Dialog"),canvas=el("Plot"),source=el("Source"),protocol=el("Protocol");
  const data=el("Data"),segment=el("Segment"),filter=el("Filter"),find=el("Find");
  let current,active,preferred,s,rows,index,zoom,cursor,geometry,animation,ticket=0;
  let rendered=-1;
  function redraw() {
    cancelAnimationFrame(animation);
    animation=requestAnimationFrame(()=>{
      if(!s || !dialog.open) return;
      const r=rows[index],t=r?.trace??s.traces[0];
      const marks=r?r.to===r.from?[r.from]:[r.from,r.to]:[];
      geometry=plotRecord(canvas,active.h,t,marks,zoom,cursor,{levels:s.levels,bits:r?.bits??[]});
      if(geometry) cursor=geometry.cursor;
    });
  }
  function select(n) {
    index=rows.length?Math.max(0,Math.min(rows.length-1,n)):-1;
    const r=rows[index],first=index<0?0:Math.floor(index/PAGE)*PAGE;
    el("Back").disabled=first===0;
    el("Prev").disabled=index<=0;
    el("Next").disabled=index+1>=rows.length;
    el("Forward").disabled=first+PAGE>=rows.length;
    el("Zoom").disabled=!r;
    el("Zoom").setAttribute("aria-pressed",!!r && zoom);
    el("Csv").disabled=!r;
    text("Count",r?(index+1)+" из "+rows.length:"Нет событий");
    text("Label",r?"Сегмент "+(r.trace.index+1)+(r.transaction?" · Группа "+r.transaction:"")+
      " · "+role(r)+" · "+(r.code!==null?code(r,s.p.bits)+" · ":"")+
      (r.bits.length?bits(r)+" · ":"")+status(r):
      s.rows.length?"По фильтру событий нет.":"Проверьте сигнал, каналы, скорость и порог.");
    el("Label").classList.toggle("warn",!!r?.issues.length);
    cursor=r?Math.round(r.bits[0]?.x??r.from):0;
    const list=el("Rows");
    if(rendered!==first) {
      rendered=first;
      list.replaceChildren(...rows.slice(first,first+PAGE).map((b,i)=>{
        const btn=document.createElement("button");
        btn.className="logicRow";
        btn.classList.toggle("warn",b.issues.length>0);
        const cells=[b.trace.index+1,time(b.from*1e9/active.h.rate),role(b),code(b,s.p.bits),
          bits(b)||"—",status(b)];
        btn.title=cells.join(" · ");
        btn.setAttribute("aria-label",btn.title);
        for(const v of cells) {
          const span=document.createElement("span");
          span.textContent=v;
          btn.append(span);
        }
        btn.onclick=()=>select(first+i);
        return btn;
      }));
    }
    for(let i=0;i<list.children.length;++i)
      list.children[i].setAttribute("aria-pressed",first+i===index);
    redraw();
  }
  function subset(trace) {
    if(!s) return;
    const raw=find.value.trim();
    const valid=!raw || /^(?:0x)?[0-9a-f]{1,8}$/i.test(raw);
    find.setAttribute("aria-invalid",!valid);
    const hex=raw?Number.parseInt(raw,16):null;
    rows=s.rows.filter(r=>{
      if(!valid || hex!==null && r.code!==hex && r.address!==hex) return false;
      switch(filter.value) {
        case "codes": return r.code!==null;
        case "issues": return r.issues.length>0;
        case "address": return r.role.startsWith("addr") || r.role==="prefix";
        case "nack": return r.ack===false;
        default: return true;
      }
    });
    rendered=-1;
    select(trace?Math.max(0,rows.findIndex(r=>r.trace===trace)):0);
    if(!valid) text("Label","В поле HEX введите от 1 до 8 шестнадцатеричных цифр.");
  }
  function fail(error) {
    s=geometry=null;
    rows=[];
    el("Error").hidden=false;
    text("Error",error.message);
    el("Output").hidden=true;
    el("Csv").disabled=true;
  }
  function controls() {
    const spi=protocol.value==="spi",uart=protocol.value==="uart",k=+data.value;
    const timing=spi?"SCLK на CH":"SCL на CH";
    text("Hint",uart?"Приём на CH"+(k+1)+". Три выборки около центра. Проверьте скорость и полярность.":
      timing+(2-k)+(spi?". Режим CPOL/CPHA. Без CS границы слов зависят от сдвига и паузы на линии SCLK.":
      ". Данные от старшего бита. Девятый такт — ACK или NACK. Время в каждом сегменте отсчитывается заново."));
    el("Uart").hidden=!uart;
    el("Spi").hidden=!spi;
    for(const o of filter.options) o.disabled=(o.value==="address" || o.value==="nack") && protocol.value!=="i2c";
    for(let i=0;i<2;++i) el("Level"+(1+i)).disabled=uart && k!==i;
  }
  function update(trace=null) {
    controls();
    if(!active) return;
    const ch=+data.value,uart=protocol.value==="uart",spi=protocol.value==="spi";
    const selected=segment.value==="saved"?active.saved:segment.value==="all"?null:active.traces[+segment.value];
    try {
      s=decodeLogic(active,{
        protocol:protocol.value,data:ch,trace:selected,baud:signed("Baud"),
        bits:signed(spi?"SpiBits":"UartBits"),parity:el("Parity").value,stop:signed("Stop"),
        inverted:el("Invert").checked,mode:signed("Mode"),lsb:el("Order").value==="LSB",
        skip:signed("Skip"),gapUs:signed("Gap"),
        thresholds:[0,1].map(k=>uart && k!==ch?null:signed("Level"+(1+k),true)),bandMv:signed("Band",true)
      });
    } catch(e) {fail(e);return;}
    el("Error").hidden=true;
    el("Output").hidden=false;
    const warned=s.rows.filter(r=>r.issues.length).length,known=s.rows.filter(r=>r.code!==null).length;
    const values=["Кодов "+known,"С замечаниями "+warned];
    if(s.empty) values.push("Без событий "+s.empty);
    for(let k=0;k<2;k++) if(s.levels[k]) {
      const l=s.levels[k];
      values.push("CH"+(k+1)+(l.auto?" авто ":" ")+fmt(l.volts)+" В ±"+fmt(l.bandMv)+" мВ");
    }
    if(uart) values.push(fmt(s.p.rate/s.p.baud/s.p.step)+" выб/бит");
    text("Stats",values.join("  ·  "));
    subset(trace);
  }
  function reset() {
    for(const id of ["Level1","Level2","Band"]) el(id).value="";
  }
  function preset() {
    const uart=protocol.value==="uart";
    if(source.value==="demo") {
      reset();
      for(const [id,v] of Object.entries({Baud:115200,UartBits:8,Parity:"none",Stop:1,Mode:0,SpiBits:8,
        Order:"MSB",Skip:0,Gap:5})) el(id).value=v;
      el("Invert").checked=false;
    }
    data.value=uart?(active?.h.enabled===2?"1":"0"):"1";
    filter.value="all";find.value="";
    zoom=true;
  }
  async function load(single=false) {
    const serial=++ticket;
    active=s=geometry=null;
    el("File").hidden=source.value!=="demo";
    el("Output").hidden=el("Error").hidden=true;
    el("Csv").disabled=el("File").disabled=true;
    text("Origin","Загрузка…");
    const demo=source.value==="demo";
    try {
      const capture=demo?await example(logicExamples[protocol.value]):current;
      if(ticket!==serial || !dialog.open) return;
      active=capture;
      const {native,h}=capture;
      const label=native?native.format+" · "+native.name+" · После обработки":
        (capture.synthetic?"ДЕМО · ":"")+"Кадр "+h.frame;
      el("Origin").classList.toggle("demo",!!capture.synthetic);
      text("Origin",label+" · "+h.captured+" × "+h.samples+
        " · АЦП "+fmt((h.adcRate??h.rate)/1e6)+" Мвыб/с"+(native?" · Сетка "+fmt(h.rate/1e6)+" Мвыб/с":""));
      segment.replaceChildren(new Option("Все сегменты","all"),
        ...active.traces.map(t=>new Option("Сегмент "+(t.index+1),t.index)));
      if(active.saved) segment.add(new Option("Мин. · Кадр "+active.saved.frame+" · № "+(active.saved.index+1),"saved"));
      if(!demo && preferred && (single || preferred.saved))
        segment.value=preferred.saved?"saved":String(preferred.index);
      preset();
      el("File").disabled=!demo;
      for(const o of data.options) o.disabled=!(h.enabled&1<<o.value);
      update(demo?null:preferred);
    } catch(e) {
      if(ticket===serial) {text("Origin","Ошибка чтения");fail(e);}
    }
  }
  source.onchange=()=>{reset();load();};
  protocol.onchange=()=>{
    if(source.value==="demo") load();
    else { preset(); update(); }
  };
  data.onchange=segment.onchange=()=>update();
  for(const node of dialog.querySelectorAll(".settingsLine input, .settingsLine select"))
    node.oninput=()=>update();
  el("Levels").onclick=()=>{
    el("Inputs").hidden=!el("Inputs").hidden;
    el("Levels").setAttribute("aria-expanded",!el("Inputs").hidden);
  };
  el("Reset").onclick=()=>{reset();update();};
  filter.onchange=find.oninput=()=>subset();
  el("Prev").onclick=()=>select(index-1);
  el("Next").onclick=()=>select(index+1);
  el("Back").onclick=()=>select(index-PAGE);
  el("Forward").onclick=()=>select(index+PAGE);
  el("Zoom").onclick=()=>{zoom=!zoom;select(index);};
  el("Csv").onclick=()=>save(logicCsv(s,rows),(active.synthetic?"demo_":"")+protocol.value+"_"+
    (active.native?.format??active.h.frame)+".csv","text/csv");
  el("File").onclick=()=>save(active.buffer,"demo_"+protocol.value+".fse","application/octet-stream");
  canvas.onpointermove=e=>{if(geometry) {cursor=geometry.index(e.offsetX);redraw();}};
  canvas.onkeydown=e=>{
    if(!geometry || !s) return;
    switch(e.key) {
      case "Home": cursor=geometry.start;break;
      case "End": cursor=geometry.end;break;
      case "ArrowLeft": --cursor;break;
      case "ArrowRight": ++cursor;break;
      case "ArrowDown": select(index+1);break;
      case "ArrowUp": select(index-1);break;
      default: return;
    }
    e.preventDefault();redraw();
  };
  new ResizeObserver(redraw).observe(canvas);
  el("Close").onclick=()=>dialog.close();
  dialog.addEventListener("close",()=>{
    if(dialog.open) return;
    ++ticket;
    active=current=preferred=s=rows=geometry=null;
  });
  return (capture,trace,demo=false,single=false)=>{
    current=capture;preferred=trace;
    source.options[0].disabled=!capture?.deep;
    source.options[0].textContent=capture?.native?"С карты":capture?.deep?"Текущий кадр":"Нужен полный кадр";
    source.value=demo || !capture?.deep?"demo":"data";
    dialog.showModal();
    load(single);
  };
}
