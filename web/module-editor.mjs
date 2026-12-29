// SCM1 compiler for the portable Studio application. No source expression
// is executed as JavaScript. Independent Python/ARM checks exercise the ABI.
import { crc32 } from "./fpga-data.mjs";

const names = ("out num in row neg abs sqrt log10 valid add sub mul div min max " +
  "lt le gt ge eq ne choose mean lowest highest count delta ema sigma").split(" ");
const inputs = [1,2].flatMap(k=>"max min dc rms peak vpp hz period high low duty negduty".split(" ")
  .map(s=>s+k)).concat(("sample_hz div_s samples segments requested captured accepted window_us " +
    "latched forced rejected pulses min_high_ns min_low_ns violations clipped " +
    "raw_dc1 raw_rms1 raw_ac1 raw_min1 raw_max1 raw_dc2 raw_rms2 raw_ac2 raw_min2 raw_max2 " +
    "raw_product raw_cov raw_corr raw_samples raw_latched").split(" "));
export const moduleInputs = Object.freeze(inputs);
const arities = new Map(Object.entries({
  abs:1,sqrt:1,log10:1,valid:1,min:2,max:2,choose:3,mean:1,lowest:1,highest:1,count:1,delta:1,ema:2,sigma:1
}));
const math = new Map([["+", "add"], ["-", "sub"], ["*", "mul"], ["/", "div"]]);
const comparisons = new Map([["<","lt"],["<=","le"],[">","gt"],[">=","ge"],["==","eq"],["!=","ne"]]);
const watches = ["off","ch1","ch2","trigger"];
const check = (v,reason)=>{if (!v) throw new Error(reason);};

function parse(text) {
  check(new TextEncoder().encode(text).length <= 16384, "Исходник превышает 16 КиБ.");
  text = text.replace(/^\uFEFF/, "");
  const source = JSON.parse(text);
  // Reject duplicate object properties, including equivalent escaped keys.
  const seen = [];
  for (const match of text.matchAll(/"(?:\\.|[^"\\])*"|[{}]/g)) {
    const raw = match[0];
    if (raw==="{") seen.push(new Set());
    else if (raw==="}") seen.pop();
    else if (/^\s*:/.test(text.slice(match.index+raw.length))) {
      const field = JSON.parse(raw);
      check(!seen.at(-1).has(field),"Повтор поля "+field);
      seen.at(-1).add(field);
    }
  }
  return source;
}

function formula(text, row, emit, constant) {
  check(typeof text==="string" && text.length<=512 && /^[\x09-\x0d\x20-\x7e]+$/.test(text),
    "Нужна формула длиной до 512 символов ASCII.");
  const tokens = text.match(/(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?|[A-Za-z_]\w*|[!<>=]=|[^\s]/g) || [];
  let groups=0, terms=0;
  for (const word of tokens) {
    if (word==="(") check(++groups<=48,"Слишком много вложенных скобок.");
    else if (word===")") --groups;
    else if (word!==",") check(++terms<=128,"Слишком длинное выражение.");
  }
  let pos = 0;
  const consume = s=>{
    if (tokens[pos]!==s) return false;
    ++pos;
    return true;
  };
  function atom(depth) {
    check(depth<=128,"Слишком глубокое выражение.");
    const word = tokens[pos++];
    check(word,"Незавершённое выражение.");
    if (word==="-" || word==="+") {
      atom(depth+1);
      if (word==="-") emit("neg",0,1);
    } else if (word==="(") {
      expression(depth+1);
      check(consume(")"),"Нужна закрывающая скобка.");
    } else if (/^(?:\d|\.\d)/.test(word)) {
      check(!/^0\d+$/.test(word),"Уберите ведущие нули.");
      emit("num",constant(Number(word)),0);
    } else if (consume("(")) {
      const n = arities.get(word);
      check(n,"Неизвестная функция "+word);
      for (let i=0; i<n; ++i) {
        if (i) check(consume(","),"Пропущен аргумент "+word);
        expression(depth+1);
      }
      check(consume(")"),"Проверьте аргументы "+word);
      emit(word,0,n);
    } else if (inputs.includes(word)) {
      emit("in",inputs.indexOf(word),0);
    } else {
      check(/^out[1-3]$/.test(word) && +word[3]<=row,"Неизвестный вход или ссылка вперёд "+word);
      emit("row",+word[3]-1,0);
    }
  }
  function product(depth) {
    atom(depth);
    while (tokens[pos]==="*" || tokens[pos]==="/") {
      const op = tokens[pos++];
      atom(depth);
      emit(math.get(op),0,2);
    }
  }
  function sum(depth) {
    product(depth);
    while (tokens[pos]==="+" || tokens[pos]==="-") {
      const op = tokens[pos++];
      product(depth);
      emit(math.get(op),0,2);
    }
  }
  function expression(depth) {
    sum(depth);
    if (comparisons.has(tokens[pos])) {
      const op = tokens[pos++];
      sum(depth);
      emit(comparisons.get(op),0,2);
    }
  }
  expression(0);
  check(pos===tokens.length,"Лишний символ или операция "+tokens[pos]);
  emit("out",0,1);
}

export function compileModule(text) {
  const src = parse(text);
  const bytes = new Uint8Array(612), v = new DataView(bytes.buffer);
  const nums = [], instructions = [];
  function object(item, keys) {
    check(item && typeof item==="object" && !Array.isArray(item) &&
      Object.keys(item).every(k=>keys.includes(k)),"Неизвестное поле или неверный тип данных.");
  }
  function label(p,width,name,optional=false) {
    check(typeof name==="string" && (optional || name.trim()) && name.length<width && /^[ -~]*$/.test(name),
      "Нужна подпись из печатных ASCII до "+(width-1)+" знаков.");
    bytes.set(new TextEncoder().encode(name),p);
  }
  function constant(x) {
    check(Math.abs(x)<=1e30,"Слишком большая константа.");
    if (!nums.includes(x)) nums.push(x);
    check(nums.length<=32,"Больше 32 разных констант.");
    return nums.indexOf(x);
  }
  let regs=0, peak=0, sp=0;
  function emit(name,arg,n) {
    const op=names.indexOf(name);
    check(op>=0 && sp>=n && (op || sp===1),"Ошибка стека.");
    if(op>=22) arg=regs++;
    sp+= (op===0 ? 0:1)-n;
    peak=Math.max(peak,sp);
    check(peak<=16 && regs<=16,"Превышен размер стека или число функций с памятью.");
    check(instructions.length<128,"Больше 128 команд.");
    bytes.set([op,arg],352+2*instructions.length);
    instructions.push({name,arg,n});
  }
  object(src,["name","outputs","display","watch","threshold_ns"]);
  const {name,outputs,display=true,watch="off",threshold_ns:limit=0}=src;
  check(typeof display==="boolean" && watches.includes(watch),"Проверьте display и watch.");
  check(Number.isInteger(limit) && limit >=0 && limit<=1e9 && (!limit || watch!=="off"),"Проверьте threshold_ns и watch.");
  check(Array.isArray(outputs) && outputs.length>=1 && outputs.length<=4,"Укажите от 1 до 4 показателей.");
  bytes.set([83,67,77,49,1,outputs.length,+display,watches.indexOf(watch)]);
  v.setUint32(12,limit,true);
  label(16,16,name);
  outputs.forEach((row,i)=>{
    try {
      object(row,["label","expr","unit","digits"]);
      const {digits=3,unit=""}=row, p=32+16*i;
      check(Number.isInteger(digits) && digits>=0 && digits<=6,"Задайте от 0 до 6 знаков после запятой.");
      label(p,10,row.label);
      label(p+10,5,unit,true);
      bytes[p+15]=digits;
      formula(row.expr,i,emit,constant);
    } catch (e) { throw new Error("Строка "+(i+1)+". "+e.message); }
  });
  v.setUint16(8,instructions.length,true);
  v.setUint16(10,nums.length,true);
  nums.forEach((x,i)=>v.setFloat64(96+8*i,x,true));
  const crc=crc32(bytes.subarray(0,608));
  v.setUint32(608,crc,true);
  return {bytes,src,regs,peak,nums,crc,instructions};
}

// Desktop preview. Evaluate arguments eagerly so state advances once per
// completed frame even if a branch of choose() is not displayed.
export function simulateModule(program, frames) {
  const registers = [];
  const valid = x=>Number.isFinite(x) && Math.abs(x)<=1e30;
  function calculate({name,arg}, [x,y,z]) {
    if(name==="valid") return +valid(x);
    if(!valid(x)) return null;
    if(name==="choose") return x?y:z;
    if(y!==undefined && !valid(y)) return null;
    switch(name) {
      case "neg": return -x;
      case "abs": return Math.abs(x);
      case "sqrt": return Math.sqrt(x);
      case "log10": return Math.log10(x);
      case "add": return x+y;
      case "sub": return x-y;
      case "mul": return x*y;
      case "div": return x/y;
      case "min": return Math.min(x,y);
      case "max": return Math.max(x,y);
      case "lt": return +(x<y);
      case "le": return +(x<=y);
      case "gt": return +(x>y);
      case "ge": return +(x>=y);
      case "eq": return +(x===y);
      case "ne": return +(x!==y);
    }
    const r=registers[arg] ??= {n:0, v:0, m2:0};
    if(name==="count") return r.n=Math.min(0xffffffff,r.n+!!x);
    if(name==="ema" && !(y>0 && y<=1)) return null;
    const prev=r.v;
    const first = !r.n, growing = r.n < 0xffffffff;
    if (growing) ++r.n;
    if(first || name==="delta") r.v=x;
    else if(name==="lowest") r.v=Math.min(x,prev);
    else if(name==="highest") r.v=Math.max(x,prev);
    else if(name==="ema") r.v+=y*(x-prev);
    else if (growing) { r.v+=(x-prev)/r.n; r.m2+=(x-prev)*(x-r.v); }
    return name==="sigma"?Math.sqrt(r.m2/r.n):name==="delta"?(r.n>1?x-prev:null):r.v;
  }
  return frames.map(frame=>{
    const stack=[], rows=[];
    for(const inst of program.instructions) {
      const {name,arg,n}=inst;
      if(name==="out") { rows.push(stack.pop()); continue; }
      const result=name==="num"?program.nums[arg]:name==="in"?frame[inputs[arg]]:
        name==="row"?rows[arg]:calculate(inst,stack.splice(stack.length-n,n));
      stack.push(valid(result)?result:null);
    }
    return rows;
  });
}

export const templates = {
  "gain": {
    "name": "GAIN MONITOR",
    "outputs": [
      {
        "label": "Ref Vpp",
        "expr": "vpp1",
        "unit": "V",
        "digits": 4
      },
      {
        "label": "Out Vpp",
        "expr": "vpp2",
        "unit": "V",
        "digits": 4
      },
      {
        "label": "Gain",
        "expr": "20 * log10(out2 / out1)",
        "unit": "dB"
      },
      {
        "label": "Mean gain",
        "expr": "mean(out3)",
        "unit": "dB"
      }
    ]
  },
  "pwm": {
    "name": "PWM CH1",
    "outputs": [
      {
        "label": "Rate",
        "expr": "hz1 / 1000",
        "unit": "kHz"
      },
      {
        "label": "Duty",
        "expr": "duty1",
        "unit": "%",
        "digits": 2
      },
      {
        "label": "Drift",
        "expr": "delta(duty1)",
        "unit": "pp",
        "digits": 2
      },
      {
        "label": "Out 45-55",
        "expr": "count(abs(duty1 - 50) > 5)",
        "digits": 0
      }
    ]
  },
  "stability": {
    "name": "DC STABILITY",
    "outputs": [
      {
        "label": "DC CH1",
        "expr": "dc1",
        "unit": "V",
        "digits": 5
      },
      {
        "label": "RMS AC",
        "expr": "1000 * sqrt(max(0, rms1 * rms1 - dc1 * dc1))",
        "unit": "mV"
      },
      {
        "label": "DC sigma",
        "expr": "1000 * sigma(dc1)",
        "unit": "mV"
      },
      {
        "label": "DC span",
        "expr": "1000 * (highest(dc1) - lowest(dc1))",
        "unit": "mV"
      }
    ]
  },
  "ripple": {
    "name": "RIPPLE CH1",
    "outputs": [
      {
        "label": "DC",
        "expr": "raw_dc1",
        "unit": "V",
        "digits": 5
      },
      {
        "label": "AC RMS",
        "expr": "1000 * raw_ac1",
        "unit": "mV",
        "digits": 4
      },
      {
        "label": "AC pp",
        "expr": "1000 * (raw_max1 - raw_min1)",
        "unit": "mV",
        "digits": 4
      },
      {
        "label": "AC / DC",
        "expr": "100 * raw_ac1 / abs(raw_dc1)",
        "unit": "%",
        "digits": 3
      }
    ]
  },
  "power": {
    "name": "POWER 0.1V/A",
    "outputs": [
      {
        "label": "U rms",
        "expr": "raw_rms1",
        "unit": "V",
        "digits": 4
      },
      {
        "label": "I rms",
        "expr": "raw_rms2 / 0.1",
        "unit": "A",
        "digits": 4
      },
      {
        "label": "P avg",
        "expr": "raw_product / 0.1",
        "unit": "W",
        "digits": 4
      },
      {
        "label": "P / UI",
        "expr": "out3 / (out1 * out2)",
        "digits": 4
      }
    ]
  },
  "pair": {
    "name": "LINEAR FIT",
    "outputs": [
      {
        "label": "Corr",
        "expr": "raw_corr",
        "digits": 5
      },
      {
        "label": "Slope",
        "expr": "raw_cov / (raw_ac1 * raw_ac1)",
        "digits": 5
      },
      {
        "label": "Offset",
        "expr": "raw_dc2 - out2 * raw_dc1",
        "unit": "V",
        "digits": 5
      },
      {
        "label": "Residual",
        "expr": "1000 * sqrt(max(0, raw_ac2 * raw_ac2 - out2 * raw_cov))",
        "unit": "mV",
        "digits": 3
      }
    ]
  },
  "glitch": {
    "name": "GLITCH WATCH",
    "watch": "ch1",
    "threshold_ns": 40,
    "outputs": [
      {
        "label": "Latched",
        "expr": "latched",
        "digits": 0
      },
      {
        "label": "Rejected",
        "expr": "rejected",
        "digits": 0
      },
      {
        "label": "Min high",
        "expr": "min_high_ns",
        "unit": "ns",
        "digits": 2
      },
      {
        "label": "Under lim",
        "expr": "violations",
        "digits": 0
      }
    ]
  }
};
const demoFrames = [{"vpp1":1,"vpp2":1,"dc1":2.501,"rms1":2.50102,"hz1":1000,"duty1":50},{"vpp1":1,"vpp2":0.5,"dc1":2.499,"rms1":2.49901,"hz1":999.5,"duty1":44},{"vpp1":0,"vpp2":0,"dc1":2.5,"rms1":2.5},{"vpp1":1,"vpp2":2,"dc1":2.5,"rms1":2.50008,"hz1":1001,"duty1":51}].map((v,i)=>({...v, sample_hz:475e6, div_s:5e-9, samples:952,
  segments:20, requested:24, captured:24, accepted:20, window_us:1250}));

// Four illustrative sets of paired moments. Keep these
// examples separate from the rounded, post-filter meter readings.
function rawExample(i) {
  const offset=2.5, ripple=[.01,.005,0,.02][i];
  const gain=[.04,.04,.04,-.04][i], bias=.01;
  const dc=gain*offset+bias, ac=Math.abs(gain*ripple);
  const a=ripple*Math.SQRT2, b=ac*Math.SQRT2, cov=gain*ripple*ripple;
  return {raw_dc1:offset,raw_rms1:Math.hypot(offset,ripple),raw_ac1:ripple,raw_min1:offset-a,raw_max1:offset+a,
    raw_dc2:dc,raw_rms2:Math.hypot(dc,ac),raw_ac2:ac,raw_min2:dc-b,raw_max2:dc+b,
    raw_product:offset*dc+cov,raw_cov:cov,raw_corr:ripple ? Math.sign(gain) : null,
    raw_samples:952,raw_latched:+!!ripple};
}

export function exampleFrames({src:{watch="off",threshold_ns:limit=0}}) {
  return demoFrames.map((row,i)=>{
    row={...row,...rawExample(i)};
    if (watch==="off") return row;
    // 21 usable banks of seven cycles. A single high interval in CH1
    // gets shorter while its low partner lengthens by the same amount.
    const width=watch==="ch2"?32:[32,12,25,2][i];
    const short = n=>Number(n*1e9 < limit*row.sample_hz);
    return {...row, latched:21, forced:3, rejected:1, pulses:294,
      min_high_ns:width*1e9/row.sample_hz, min_low_ns:88e9/row.sample_hz, clipped:1,
      violations:limit ? 146*(short(32)+short(88))+short(width)+short(120-width) : null};
  });
}

export function setupModuleEditor(save, replay) {
  const $ = id=>document.getElementById(id);
  const code=$("modCode"), status=$("modCheck"), modal=$("modDialog");
  const file=$("modFile"), choice=$("modTemplate");
  function validate() {
    try {
      const p=compileModule(code.value);
      status.className="ok";
      status.textContent=p.instructions.length+"/128 команд · Стек "+p.peak+"/16 · Память "+p.regs+
        "/16 · CRC32 "+p.crc.toString(16).padStart(8,"0");
      $("modBuild").disabled=false;
      const rows=simulateModule(p,exampleFrames(p));
      const info=p.src.outputs.map((r,j)=>r.label+"   "+rows.map(row=>row[j]==null?"—":
        +row[j].toPrecision(6)).join("   ·   ")+(r.unit?" "+r.unit:""));
      $("modPreview").textContent=info.join("\n");
      replay.update(p);
      return p;
    } catch(e) {
      $("modBuild").disabled=true;
      $("modPreview").textContent="";
      replay.update(null);
      status.className="bad";
      status.textContent=e.message;
    }
  }
  function select(key) {
    const t=templates[key];
    code.value=JSON.stringify(t,null,2).replace(/\{\s+"label": (.*?)\s+\}/gs,(_,s)=>
      '{"label": '+s.replace(/,\s+\n?\s*"/g,', "')+'}');
    choice.value="";
    validate();
  }
  $("modEdit").onclick=()=>{
    const crc=replay.open();
    if (!code.value) {
      const match=Object.keys(templates).find(k=>compileModule(JSON.stringify(templates[k])).crc===crc);
      select(match || "glitch");
    } else validate();
    modal.showModal();
  };
  $("modClose").onclick=()=>modal.close();
  choice.onchange=()=>{ if(choice.value) select(choice.value); };
  code.oninput=validate;
  $("modOpen").onclick=()=>file.click();
  file.onchange=async()=>{
    const f=file.files[0]; file.value="";
    if(!f) return;
    try {
      check(f.size<=16384,"Файл больше 16 КиБ.");
      code.value=await f.text();
      validate();
    } catch(e) {
      status.className="bad"; status.textContent=e.message;
      $("modBuild").disabled=true;
      $("modPreview").textContent="";
      replay.update(null);
    }
  };
  $("modSave").onclick=()=>save(code.value,"scope-module.json","application/json");
  $("modBuild").onclick=()=>{
    const p=validate();
    if(p) save(p.bytes,"SCOPE.MOD","application/octet-stream");
  };
}
