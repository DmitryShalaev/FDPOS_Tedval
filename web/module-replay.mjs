// Re-evaluate the SCM1 inputs recoverable from a complete, validated FSE2.
// Read the same first physical bank as the firmware, never the displayed
// minimum, a 256-point preview, or samples joined across segment boundaries.
import { decodeArchive, durationNs, MAX_ARCHIVE } from "./fpga-data.mjs";
import { moduleInputs, simulateModule } from "./module-editor.mjs";

const check = (v, message)=>{ if (!v) throw new Error(message); };
const bitCount = mask=>{
  let count=0;
  while (mask) { mask &= mask-1; ++count; }
  return count;
};

function physical(h,t) {
  check(h.ydiv===63 && h.unit===64, "Неизвестный масштаб отсчётов FSE2.");
  const n=h.samples;
  const input={raw_samples:n, raw_latched:+t.latched,
    raw_product:null, raw_cov:null, raw_corr:null};
  // Each partial sum is an exact integer below 2^53. Products of sums
  // may exceed it, so do the final cancellation in integer arithmetic.
  const channels=t.full.channels.map((q,k)=>{
    const no=k+1;
    const keys=["dc","rms","ac","min","max"].map(name=>"raw_"+name+no);
    for(const key of keys) input[key]=null;
    if (!q) return null;
    check(q.length===n,"Неполная запись S1.");
    if (t.clip[k] || h.zero[k] < -32768 || h.zero[k] > 32767) return null;
    let sum=0,squares=0,lo=65535,hi=0;
    for(const x of q) {
      sum+=x;
      squares+=x*x;
      if (x<lo) lo=x;
      if (x>hi) hi=x;
    }
    check(lo>0 && hi<32192 && lo===t.lo[k] && hi===t.hi[k],
      "Не совпадают границы отсчётов S1.");
    const unit=h.scale[k]/(h.ydiv*h.unit*1e6), zero=h.zero[k]*h.unit;
    const dc=(sum-n*zero)/n*unit;
    const residual=BigInt(n)*BigInt(squares)-BigInt(sum)**2n;
    const ac=Math.sqrt(Number(residual))/n*unit;
    const values=[dc,Math.hypot(dc,ac),ac,(lo-zero)*unit,(hi-zero)*unit];
    keys.forEach((name,j)=>input[name]=values[j]);
    return {sum,unit,zero,q,ac};
  });
  const [a,b]=channels;
  if (a && b) {
    let cross=0;
    for (let i=0;i<n;++i) cross+=a.q[i]*b.q[i];
    const cov=BigInt(n)*BigInt(cross)-BigInt(a.sum)*BigInt(b.sum);
    const dot=BigInt(cross)-BigInt(a.zero)*BigInt(b.sum)-BigInt(b.zero)*BigInt(a.sum)+
      BigInt(n)*BigInt(a.zero)*BigInt(b.zero);
    input.raw_product=Number(dot)/n*a.unit*b.unit;
    input.raw_cov=Number(cov)/(n*n)*a.unit*b.unit;
    if (a.ac && b.ac) input.raw_corr=Math.max(-1,Math.min(1,input.raw_cov/(a.ac*b.ac)));
  }
  return input;
}

// Save only the summary and the small vector of moments. Editing a
// formula never touches the instrument or traverses the sample bank again.
export function prepareReplay(capture) {
  const {h,mod,traces,deep,synthetic}=capture;
  const t=traces?.[0];
  check(deep && h.ready && !h.invalid && t?.full && !t.saved && t.index===0 &&
    t.frame===h.frame && t.sequence===h.sequence, "Нужен полный кадр FSE2 с первым сегментом.");
  const data={...physical(h,t), sample_hz:h.rate, div_s:h.division,
    segments:h.accepted || h.captured, requested:h.requested, captured:h.captured, accepted:h.accepted};
  const latched=bitCount(h.latched), clipped=bitCount(h.clipped);
  const event={latched, forced:h.captured-latched, rejected:latched-h.accepted,
    clipped:null, pulses:null, min_high_ns:null, min_low_ns:null, violations:null};
  if (h.enabled & (1<<h.channel)) {
    event.clipped=clipped;
    if (clipped<h.captured) Object.assign(event,{
      pulses:h.pulses, min_high_ns:durationNs(h.high,h.rate), min_low_ns:durationNs(h.low,h.rate),
      violations:h.limit ? h.hits : null
    });
  }
  return {data,event,mod,synthetic,frame:h.frame,active:h.active,limit:h.limit,
    watch:["off","ch1","ch2","trigger"][h.mode]};
}

// Unknown inputs differ from known invalid measurements. For example,
// valid(raw_dc2) is false on a CH1-only capture, but valid(dc2) cannot
// be inferred without the stock measurement engine's separate record.
const memory=new Set(["mean","lowest","highest","count","delta","ema","sigma"]);
export function replayModule(p,s) {
  const {mod,data}=s, {watch="off", threshold_ns=0}=p.src;
  const eventMatch=s.active && watch===s.watch && watch!=="off" && threshold_ns===s.limit;
  const frame=eventMatch ? {...data,...s.event} : data;
  const [values]=simulateModule(p,[frame]);
  const same=!!(s.active && mod?.status===1 && mod.active && mod.updates &&
    mod.frame===s.frame && mod.crc===p.crc);
  if (same) {
    check(mod.name===p.src.name && mod.rows.length===p.src.outputs.length,
      "Расхождение DME1. При одинаковой CRC32 различаются имя или число строк.");
    for (const [i,row] of mod.rows.entries()) {
      const source=p.src.outputs[i];
      check(row.label===source.label && row.unit===(source.unit??"") && row.digits===(source.digits??3),
        "Расхождение DME1. Неверное описание строки "+(i+1)+".");
    }
  }
  const rows=[], missing=new Set();
  let unsupported=false, stateful=false;
  for (const {name,arg} of p.instructions) {
    if (name==="in" && !Object.hasOwn(frame,moduleInputs[arg])) {
      missing.add(moduleInputs[arg]);
      unsupported=true;
    }
    if (memory.has(name)) stateful=true;
    if (name==="row") {
      unsupported ||= rows[arg].unsupported;
      stateful ||= rows[arg].stateful;
    }
    if (name!=="out") continue;
    const i=rows.length;
    const actual=unsupported ? null : values[i];
    const saved=same ? mod.rows[i].value : null;
    let match=null;
    if (same && !unsupported && !stateful && (actual!==null || saved!==null))
      match=actual!==null && saved!==null && Math.abs(actual-saved)<=
        Math.max(1e-12,1e-10*Math.max(Math.abs(actual),Math.abs(saved)));
    rows.push({actual,saved,match,unsupported,stateful});
    unsupported=stateful=false;
  }
  return {rows, missing:[...missing], same, eventMatch};
}

const format = (number, unit)=>{
  if (number===null) return "—";
  return (+number.toPrecision(7)).toString()+(unit ? " "+unit : "");
};

export function setupReplay(getCapture) {
  const $=id=>document.getElementById(id);
  const title=$("replayTitle"), grid=$("replayRows"), note=$("replayNote"), file=$("replayFile");
  let version=0, snapshot=null, current=null, program=null;
  function show() {
    grid.replaceChildren();
    note.className="";
    if (!snapshot) return;
    if (!program) {
      note.textContent="Исправьте формулу для пересчёта.";
      return;
    }
    let result;
    try { result=replayModule(program,snapshot); }
    catch (e) {
      // Bad archive metadata must not disable building a valid formula.
      note.className="bad";
      note.textContent=e.message;
      return;
    }
    const cell=(value,kind="")=>{
      const span=document.createElement("span");
      span.className=kind;
      span.textContent=value;
      grid.append(span);
    };
    grid.classList.toggle("compared",result.same);
    cell("Показатель","head");
    cell("Расчёт","head");
    if (result.same) cell("В записи","head");
    let checked=0, mismatch=0;
    for (const [i,row] of result.rows.entries()) {
      const field=program.src.outputs[i];
      cell(field.label);
      const kind=row.match===false ? "bad" : row.match===true ? "ok" : "";
      cell(format(row.actual,field.unit),kind);
      if (result.same) cell(format(row.saved,field.unit),kind);
      if (row.match!==null) ++checked;
      if (row.match===false) ++mismatch;
    }
    const notes=[];
    if (mismatch) {
      note.className="bad";
      notes.push("Расхождений "+mismatch+" из "+checked+".");
    } else if (checked) {
      notes.push("Совпало "+checked+" из "+checked+" проверенных строк.");
    }
    if (result.missing.length) notes.push("Нет данных для "+result.missing.join(", ")+".");
    if (result.rows.some(r=>r.stateful)) notes.push("Накопления начинаются с этого кадра.");
    if (!result.eventMatch && result.missing.some(key=>Object.hasOwn(snapshot.event,key)))
      notes.push("События требуют активного захвата с тем же watch и порогом.");
    if (!snapshot.active) notes.push("Архивная запись. Сверка отключена.");
    if (!notes.length) notes.push("Один кадр. Для сверки нужны тот же модуль и номер захвата.");
    note.textContent=notes.join(" ");
  }
  function load(data,label="") {
    snapshot=null;
    title.title=label;
    const ready=!!data?.deep;
    if (!ready) {
      title.textContent="Проверка по записи";
      note.textContent="Откройте полный кадр FSE2. Расчёт использует первый сегмент до сглаживания.";
    } else {
      snapshot=prepareReplay(data);
      title.textContent=(snapshot.synthetic?"Демо · ":"")+"Кадр "+snapshot.frame+
        " · S1 · "+snapshot.data.raw_samples+" отсч.";
    }
    $("replayCurrent").hidden=!current?.deep || data===current;
    show();
  }
  function clear(error) {
    load(null);
    note.className="bad";
    note.textContent=error.message;
  }
  $("replayOpen").onclick=()=>file.click();
  $("replayCurrent").onclick=()=>{
    ++version;
    try { load(current); } catch (e) { clear(e); }
  };
  file.onchange=async()=>{
    const f=file.files[0];
    file.value="";
    if (!f) return;
    const token=++version;
    try {
      check(f.size<=MAX_ARCHIVE,"Файл превышает размер кадра FSE2.");
      const buffer=await f.arrayBuffer();
      if (token!==version) return;
      const decoded=decodeArchive(buffer);
      check(decoded.deep,"В FSE1 есть только фрагменты. Сохраните «Полный кадр» в FSE2.");
      load(decoded,f.name);
    } catch (e) { if (token===version) clear(e); }
  };
  return {
    open(){
      ++version;
      current=getCapture();
      try { load(current); } catch(e) { clear(e); }
      return snapshot?.mod?.crc;
    },
    update(p){ program=p; show(); }
  };
}
