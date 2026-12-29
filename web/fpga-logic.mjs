// Time is a fractional sample index, reset for every ADC bank. A WAV
// grid can be finer than the ADC. It never buys additional resolution.
import { volts } from "./fpga-data.mjs";

const check=(condition,message)=>{ if(!condition) throw new Error(message); };
const integer=(n,min,max)=>Number.isInteger(n) && n>=min && n<=max;
export const busNames={uart:"UART",i2c:"I²C",spi:"SPI"};
export const busIssues={
  partial:"Оборвано", start:"Ложный старт", parity:"Чётность", stop:"Стоп-бит",
  break:"Длинный ноль", split:"Разногласие выборок", edge:"Близкие фронты", sync:"Проверить синхронизацию",
  sparse:"Мало отсчётов", data:"Уровень не определён", address:"Адрес не подтверждён",
  reserved:"Служебный адрес", end:"Нет STOP", idle:"Нет начального покоя",
  clip:"Перегрузка", levels:"Проверьте порог", skip:"Пропуск по настройке"
};
export const busRoles={
  char:"Символ", word:"Слово", start:"START", restart:"Повтор START", stop:"STOP",
  addr7:"Адрес 7", prefix:"Префикс 10", addr10:"Адрес 10", data:"Данные",
  break:"BREAK", partial:"Часть", gap:"Пауза", end:"Граница", glitch:"Выброс", skip:"Пропуск"
};

function settings(h,opt) {
  const {protocol="uart",data=protocol==="uart"?(h.enabled===2?1:0):1,
    bits=8,baud=115200,parity="none",stop=1,inverted=false,
    mode=0,lsb=false,skip=0,gapUs=0,thresholds=[null,null],bandMv=null}=opt;
  const uart=protocol==="uart", step=Math.max(1,h.rate/(h.adcRate??h.rate));
  check(Object.hasOwn(busNames,protocol) && integer(data,0,1),"Выберите протокол и вход.");
  check((h.enabled & 1<<data) && (uart || h.enabled===3),
    uart?"Вход данных выключен.":"Для тактов и данных нужно включить оба входа.");
  check(Array.isArray(thresholds) && thresholds.length===2 &&
    [0,1].every(k=>thresholds[k]===null || Number.isFinite(thresholds[k])) &&
    (bandMv===null || Number.isFinite(bandMv) && bandMv>0),
    "Укажите пороги в вольтах и положительный полудиапазон в мВ.");
  if(uart) {
    check(Number.isFinite(baud) && baud>=1 && integer(bits,5,9) && integer(stop,1,2) &&
      ["none","even","odd","mark","space"].includes(parity) && typeof inverted==="boolean",
      "UART требует скорость от 1 Бод, 5–9 бит данных и 1 или 2 стоп-бита.");
    check(h.rate/(baud*step)>=8,"UART требует не менее 8 отсчётов на бит по сетке и АЦП.");
  }
  if(protocol==="spi") check(integer(bits,4,32) && integer(mode,0,3) && integer(skip,0,bits-1) &&
    Number.isFinite(gapUs) && gapUs>=0 && typeof lsb==="boolean",
    "SPI требует 4–32 бита, режим 0–3, сдвиг меньше слова и неотрицательную паузу.");
  return {protocol,data,clock:uart?null:1-data,bits:protocol==="i2c"?8:bits,
    baud,parity,stop,inverted,mode,lsb,skip,gapUs,thresholds,bandMv,step,rate:h.rate};
}

// Two separated modes of a smoothed histogram, not min/max levels.
// Require a genuine valley and support for the rarer plateau. Using
// all banks keeps the thresholds stable across idle and constant data.
function modes(traces,k) {
  const count=new Uint32Array(1024),sum=new Float64Array(1024);
  let length=0;
  for(const t of traces) {
    const row=t.full.channels[k];
    length+=row.length;
    for(let i=0;i<row.length;i++) {
      const q=row[i],j=q>>6;
      ++count[j];sum[j]+=q;
    }
  }
  const weights=new Float64Array(count.length);
  let peak=0;
  for(let i=0;i<count.length;++i) {
    for(let j=Math.max(i-3,0);j<=Math.min(count.length-1,i+3);++j)
      weights[i]+=count[j]*(4-Math.abs(i-j));
    if(weights[i]>weights[peak]) peak=i;
  }
  let second=-1;
  for(let dir of [-1,1]) {
    let valley=Infinity;
    for(let j=peak+dir;j>=0 && j<count.length;j+=dir) {
      valley=Math.min(valley,weights[j]);
      if(Math.abs(j-peak)>=8 && weights[j]>2*valley && (second<0 || weights[j]>weights[second]))
        second=j;
    }
  }
  if(second===-1) return null;
  let population=0;
  const mean=i=>{
    let n=0,s=0;
    for(let j=Math.max(i-3,0);j<=Math.min(count.length-1,i+3);j++) { n+=count[j];s+=sum[j]; }
    population+=n;
    return n>=3?s/n:NaN;
  };
  const low=mean(Math.min(peak,second)),high=mean(Math.max(peak,second));
  return high-low>=512?{low,high,weak:population<length*.5}:null;
}

function threshold(h,traces,k,p) {
  if(k!==p.data && k!==p.clock) return null;
  const pair=modes(traces,k),auto=p.thresholds[k]===null;
  check(!auto || pair,"CH"+(k+1)+". Нет двух устойчивых уровней. Задайте порог в В вручную.");
  const perV=h.unit*h.ydiv*1e6/h.scale[k];
  const mid=auto?(pair.low+pair.high)/2:h.zero[k]*h.unit+p.thresholds[k]*perV;
  const band=p.bandMv===null?(pair?Math.max(64,(pair.high-pair.low)*.1):128):p.bandMv*.001*perV;
  check(Number.isFinite(mid) && band>0 && mid-band>=0 && mid+band<=65535 && mid+band>mid,
    "CH"+(k+1)+". Проверьте порог и гистерезис относительно диапазона входа.");
  return {mid,band,auto,weak:auto && pair.weak,volts:volts(h,k,mid),bandMv:band*1000/perV};
}

// Confirm both rails. Timestamp the last crossing of the central
// threshold before reaching the opposite rail, preserving analog slope.
function line(row,level) {
  const {mid,band}=level;
  const edge=new Float64Array(row.length);
  let first=0,n=0,candidate=0;
  while(first<row.length && Math.abs(row[first]-mid)<band) ++first;
  const initial=first<row.length?+(row[first]>mid):-1;
  let sign=initial?1:-1;
  for(let j=first+1;j<row.length;++j) {
    const a=sign*(row[j-1]-mid),b=sign*(row[j]-mid);
    if(a>0 && b<=0) candidate=j-1+a/(a-b);
    if(b<=-band) { edge[n++]=candidate;sign=-sign; }
  }
  return {row,level,initial,first,edges:edge.subarray(0,n),end:row.length-1};
}

function sample(l,x,step) {
  if(x<l.first || x>l.end) return {x,v:null,issue:"data"};
  let lo=0,hi=l.edges.length;
  while(lo<hi) {
    const j=(lo+hi)>>1;
    if(l.edges[j]<=x) lo=j+1; else hi=j;
  }
  const v=l.initial^(lo&1);
  const distance=Math.min(lo?x-l.edges[lo-1]:Infinity,lo<l.edges.length?l.edges[lo]-x:Infinity);
  const uncertain=Math.abs(l.row[Math.round(x)]-l.level.mid)<l.level.band;
  if(distance<step || uncertain) return {x,v:null,issue:"edge"};
  return {x,v};
}

function value(bits,lsb=false) {
  let n=0;
  for(let i=0;i<bits.length;i++) {
    const {v}=bits[lsb?bits.length-1-i:i];
    if(v===null) return null;
    n=2*n+v;
  }
  return n;
}
function item(role,from,to,bits=[],code=null,issues=[]) {
  for(const b of bits) if(b.issue && !issues.includes(b.issue)) issues.push(b.issue);
  return {role,from,to,bits,code,issues};
}

function uart(d,p,emit) {
  const width=p.rate/p.baud,inv=+p.inverted;
  const oversample=width/p.step>=16?16:8,side=width/oversample;
  const parity=+(p.parity!=="none"),length=1+p.bits+parity+p.stop;
  // Vote on three independent grid samples. Signal an inconclusive
  // vote separately from a framing or parity mismatch.
  const vote=x=>{
    const a=sample(d,Math.round(x-side),0).v;
    const b=sample(d,Math.round(x),0).v;
    const c=sample(d,Math.round(x+side),0).v;
    const majority=a!==null && (a===b || a===c)?a:b===c?b:null;
    return {x,v:majority===null?null:majority^inv,issue:majority===null?"data":
      (a===b && b===c?null:"split")};
  };
  // After a framing error an in-band data transition can imitate the
  // next start. Keep a warning until at least one full frame of idle.
  let resume=-1,unsynced=(d.initial^inv)!==1;
  for(let i=(d.initial^inv)===1?0:1;i<d.edges.length;i+=2) {
    const from=d.edges[i];
    if(from<=resume) continue;
    if(from-(d.edges[i-1]??d.first)>=length*width) unsynced=false;
    const bits=[];
    for(let j=0;j<length;j++) {
      const x=from+(j+.5)*width;
      if(Math.round(x+side)>d.end) break;
      bits.push(vote(x));
      if(!j && bits[0].v!==0) break;
    }
    if(bits.length && bits[0].v!==0) {
      emit(item("glitch",from,bits[0].x,bits,null,["start"]));
      continue;
    }
    if(bits.length<length) {
      emit(item("partial",from,d.end,bits,null,["partial"]));
      break;
    }
    const to=from+width*length;
    const rise=d.edges[i+1]??d.end;
    if(rise>=to) {
      emit(item("break",from,rise,bits,null,["break"]));
      resume=rise;
      unsynced=true;
      continue;
    }
    const data=bits.slice(1,1+p.bits),code=value(data,true),issues=[];
    if(parity && code!==null && bits[p.bits+1].v!==null) {
      const even=data.reduce((a,b)=>a^b.v,0);
      if(bits[p.bits+1].v!==({even,odd:1-even,space:0,mark:1})[p.parity]) issues.push("parity");
    }
    const stops=bits.slice(1+p.bits+parity);
    if(unsynced) issues.push("sync");
    if(stops.some(b=>b.v===0)) issues.push("stop");
    if(stops.some(b=>b.v!==1)) unsynced=true;
    emit(item("char",from,Math.min(to,d.end),bits,code,issues));
    resume=bits.at(-1).x+side;
  }
}

function i2c(d,c,p,emit) {
  let bits=[],first=true,active=false,address=null,rw=null;
  let prefix=null,stored=null,from,transaction=0,j=0;
  let uncertain=false;
  const report=r=>{
    r.transaction=transaction;
    if(uncertain && !r.issues.includes("edge")) r.issues.push("edge");
    emit(r);
  };
  const terminate=x=>{
    if(bits.length || active && (first || prefix!==null))
      report(item("partial",bits.length?from:x,x,bits,null,["partial"]));
    bits=[];
    prefix=null;
  };
  const boundary=(x,high,near)=>{
    terminate(x);
    if(!high) {
      if(!active) { stored=null; ++transaction; }
      uncertain=near;
      report(item(active?"restart":"start",x,x));
      first=active=true;
      address=rw=null;
    } else if(active) {
      uncertain ||= near;
      report(item("stop",x,x));
      active=uncertain=false;
      stored=null;
    }
  };
  const byte=end=>{
    const code=value(bits.slice(0,8)),ack=bits[8].v;
    const r=item("data",from,end,bits,code);
    r.ack=ack===null?null:!ack;
    if(first) {
      first=false;
      rw=code===null?null:code&1?"R":"W";
      if(code!==null && (code & 0xf8)===0xf0) {
        const top=(code & 6)<<7;
        if(rw==="W") {
          r.role="prefix";
          prefix={top,ok:r.ack && !r.issues.length && !uncertain};
          stored=null;
        } else {
          r.role="addr10";
          if(stored!==null && (stored & 0x300)===top) address=stored;
          else {stored=null; r.issues.push("address");}
        }
      } else {
        r.role="addr7";
        stored=null;
        if(code!==null) {
          address=code>>1;
          if(address<8 || address>=0x78) r.issues.push("reserved");
        } else r.issues.push("address");
      }
    } else if(prefix!==null) {
      r.role="addr10";
      if(code!==null) address=prefix.top+code;
      if(address!==null && prefix.ok && r.ack && !r.issues.length && !uncertain) stored=address;
      else r.issues.push("address");
      prefix=null;
    }
    r.address=address;
    r.rw=rw;
    report(r);
    bits=[];
  };
  // Only a *complete* SCL high interval with stable SDA clocks a bit.
  // The rising edge that precedes P or Sr is not an extra data bit.
  const e=c.edges;
  if(c.initial<0) return;
  for(let i=c.initial?-1:0;i<e.length;i+=2) {
    const a=i<0?c.first:e[i],b=e[i+1]??c.end;
    while(j<d.edges.length && d.edges[j]<a) ++j;
    let control=false;
    for(;j<d.edges.length && d.edges[j]<b;++j) {
      const x=d.edges[j];
      if(x===a && i>=0) continue; // sampled as indeterminate at SCL rise
      control=true;
      boundary(x,d.initial^((j+1)&1),Math.min(x-a,b-x)<p.step);
    }
    if(control || !active || i<0 || i+1>=e.length) continue;
    if(!bits.length) from=a;
    const bit=sample(d,(a+b)*.5,p.step);
    if(j && a-d.edges[j-1]<p.step) { bit.v=null;bit.issue="edge"; }
    else if(!bit.issue && (b-a<2*p.step || i>0 && a-e[i-1]<2*p.step)) bit.issue="sparse";
    bits.push(bit);
    if(bits.length===9) byte(b);
  }
  if(active) {
    terminate(c.end);
    report(item("end",c.end,c.end,[],null,["end"]));
  }
}

function spi(d,c,p,emit) {
  const idle=p.mode>>1,phase=p.mode&1,wait=p.gapUs*p.rate/1e6;
  let bits=[],group=1,left=p.skip,skipped=[],badIdle=c.initial!==idle;
  const report=r=>{
    r.transaction=group;
    if(badIdle) r.issues.push("idle");
    emit(r);
  };
  const flush=()=>{
    if(skipped.length) {
      report(item("skip",skipped[0].x,skipped.at(-1).x,skipped,null,["skip"]));
      skipped=[];
    }
    if(bits.length) report(item("partial",bits[0].x,bits.at(-1).x,bits,null,["partial"]));
    bits=[];left=0;
  };
  const e=c.edges;
  for(let i=0;i<e.length;i++) {
    const x=e[i],leading=(c.initial^(i&1))===idle;
    if(leading && i && wait>0 && x-e[i-1]>=wait) {
      flush();
      badIdle=false;
      report(item("gap",e[i-1],x));
      ++group;
    }
    if(leading===!!phase) continue;
    const bit=sample(d,x,p.step);
    if(!bit.issue && (i && x-e[i-1]<2*p.step || i+1<e.length && e[i+1]-x<2*p.step))
      bit.issue="sparse";
    if(left) {
      skipped.push(bit);
      if(!--left) flush();
      continue;
    }
    bits.push(bit);
    if(bits.length===p.bits) {
      report(item("word",bits[0].x,x,bits,value(bits,p.lsb)));
      bits=[];
    }
  }
  flush();
}

export function decodeLogic(capture,opt={}) {
  check(capture?.deep,"Для декодирования откройте полный кадр FSE2 или запись с карты.");
  const {h}=capture,p=settings(h,opt);
  const traces=opt.trace?[opt.trace]:capture.traces;
  check(traces.length && traces.every(t=>capture.traces.includes(t) || capture.saved===t),
    "Нужен сегмент этой записи.");
  const levels=[0,1].map(k=>threshold(h,traces,k,p));
  const rows=[],warnings=levels.some(l=>l?.weak);
  let clipped=0,empty=0;
  for(const trace of traces) {
    const lines=levels.map((level,k)=>level && line(trace.full.channels[k],level));
    const clip=levels.some((level,k)=>level && trace.clip[k]);
    if(clip) ++clipped;
    const n=rows.length;
    const emit=r=>{
      check(rows.length<32768,"Более 32 768 событий. Выберите один сегмент или уточните пороги.");
      if(clip) r.issues.push("clip");
      if(warnings) r.issues.push("levels");
      r.trace=trace;
      rows.push(r);
    };
    if(p.protocol==="uart") uart(lines[p.data],p,emit);
    else (p.protocol==="spi"?spi:i2c)(lines[p.data],lines[p.clock],p,emit);
    if(n===rows.length) ++empty;
  }
  return {capture,traces,p,levels,rows,empty,clipped};
}

export const logicHex=(v,bits=8)=>v==null?"—":"0x"+v.toString(16).toUpperCase().padStart(Math.ceil(bits/4),"0");

export function logicCsv({capture:{h,native,synthetic},p,levels,rows},filtered=rows) {
  const result=["format,synthetic,frame,sequence,bank,grid_hz,adc_hz,protocol,data_ch,clock_ch,"+
    "threshold1_v,band1_mv,threshold2_v,band2_mv,bits,baud,parity,stop,inverted,mode,lsb_first,skip,gap_us,"+
    "group,role,from_sample,to_sample,from_ns,to_ns,value,hex,address,rw,ack,issues,wire_bits,bit_samples,bit_issues"];
  const uart=p.protocol==="uart",spi=p.protocol==="spi",ns=1e9/h.rate;
  const meta=[h.rate,h.adcRate??h.rate,p.protocol,p.data+1,uart?null:p.clock+1,
    ...levels.flatMap(l=>[l?.volts,l?.bandMv]),p.bits,
    ...uart?[p.baud,p.parity,p.stop,+p.inverted]:Array(4),
    ...spi?[p.mode,+p.lsb,p.skip,p.gapUs]:Array(4)];
  for(const r of filtered) {
    const t=r.trace;
    result.push([native?.format??"FSE2",native?null:+!!synthetic,t.frame,t.sequence,t.index+1,
      ...meta,r.transaction,r.role,r.from,r.to,r.from*ns,r.to*ns,r.code,r.code===null?null:logicHex(r.code,p.bits),
      r.address,r.rw,r.ack==null?null:+r.ack,r.issues.join("|"),
      r.bits.map(b=>b.v??"?").join("|"),r.bits.map(b=>b.x).join("|"),
      r.bits.map(b=>b.issue??"").join("|")].join(","));
  }
  return result.join("\r\n")+"\r\n";
}
