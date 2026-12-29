// Plus T10 telemetry. Files preserve the original USB packets, including
// the independent module frame number. No hardware writes or implicit rearm.
import { crc32 } from "./checksum.mjs";
import { control } from "./usb-display.mjs";
import { attachDepth, depthSize, MAX_WORDS, MAX_BANK } from "./fpga-depth.mjs";

const HEADER = 896, MODULE = 144, TRACE = 1072, POINTS = 256;
const BASE = 16 + MODULE + HEADER;
export const MAX_ARCHIVE = BASE + 25 * TRACE + 2*(MAX_WORDS + MAX_BANK);
const assert = (ok, field) => { if (!ok) throw new Error("Повреждены данные " + field + "."); };
const bytes = v => new Uint8Array(v.buffer, v.byteOffset, v.byteLength);
const u32 = (v, p) => v.getUint32(p, true);
const u16 = (v, p) => v.getUint16(p, true);
const pair = (fn, v, p, step) => [fn(v,p),fn(v,p+step)];
const same = (a,b) => a.length === b.length && a.every((v,i)=>v===b[i]);
const shortest = (a,b) => !a || b && b < a ? b : a;
const limitTicks = h => Math.min(0xffffffff, Math.round(h.limit * (h.rate/1e9) * 65536));
export const durationNs = (q, rate) => q && rate ? q * 1e9 / (65536 * rate) : null;

export { crc32 };

function text(v, offset, length, optional = false) {
  const field = bytes(v).subarray(offset, offset+length);
  const end = field.indexOf(0);
  assert(end !== -1 && field.subarray(end).every(c=>!c) &&
    field.subarray(0,end).every(c=>c>=32 && c<=126), "DME1");
  const s = String.fromCharCode(...field.subarray(0,end));
  assert(optional || s.trim(), "DME1");
  return s;
}

export function readModule(v) {
  assert(v.byteLength === MODULE && v.getUint32(0) === 0x444d4531, "DME1");
  const b = bytes(v), status = b[4], n = b[5], flags = b[6], valid = b[7];
  const messages = ["Модуль не установлен", "Готов", "Ошибка карты", "Неверная длина файла",
    "Версия не поддерживается", "Не совпала CRC32", "Ошибка подписи поля", "Ошибка программы"];
  assert(status < messages.length && flags <= 7 && (status===1 ? n>=1 && n<=4 : n===0) &&
    valid < 1<<n && u32(v,140) <= 63, "DME1");
  const rows = [];
  for (let i=0; i<n; ++i) {
    const p = 40+16*i, value = v.getFloat64(104+8*i,true);
    assert(b[p+15] <= 6 && Math.abs(value) <= 1e30, "DME1");
    rows.push({label:text(v,p,10), unit:text(v,p+10,5,true), digits:b[p+15],
      value:valid & 1<<i ? value : null});
  }
  return {status, message:messages[status], name:text(v,24,16,status!==1), crc:u32(v,8),
    updates:u32(v,12), frame:u32(v,16), tick:u32(v,20), epoch:u32(v,136), inputs:u32(v,140),
    visible:!!(flags & 1), active:!!(flags & 2), stopped:!!(flags & 4), rows};
}

function bank(v,p,h,index) {
  const flags = u16(v,p+2);
  const info = {
    index, ring:u16(v,p), flags, latched:!!(flags&1), accepted:!!(flags&2),
    clip:[!!(flags&4),!!(flags&8)], quiet:!!(flags&16), short:!!(flags&32),
    positive:!!(flags&64), invalid:!!(flags&128), disabled:!!(flags&256),
    lo:pair(u16,v,p+4,2), hi:pair(u16,v,p+8,2),
    pulses:u16(v,p+12), hits:u16(v,p+14), high:u32(v,p+16), low:u32(v,p+20),
    crossing:u32(v,p+24), start:u16(v,p+28), mid:u16(v,p+30)
  };
  info.width = shortest(info.high, info.low);
  info.ns = durationNs(info.width,h.rate);
  const limitQ = limitTicks(h);
  assert(flags < 512 && (!info.accepted || info.latched) && info.hits <= info.pulses &&
    info.pulses < h.samples && (!!info.pulses === !!info.width) &&
    (!!info.hits === !!(info.width && info.width < limitQ)) &&
    ((info.pulses >= 2) === !!(info.high && info.low)) &&
    (!info.width || info.width === (info.positive ? info.high : info.low)) &&
    Math.max(info.high,info.low) <= 65536*h.samples && info.short === !!(info.width && info.width < 262144) &&
    info.start+POINTS <= h.samples && info.crossing+info.width <= 65536*(h.samples-1) &&
    (info.width ? info.crossing>=65536*info.start && info.crossing<=65536*(info.start+POINTS-1) :
      !info.crossing && !info.positive) &&
    (!info.invalid || !info.pulses), "DSE1, сегмент " + (index+1));
  if (!info.invalid) {
    assert(info.ring < h.ringSize && info.disabled === !(h.enabled & 1<<h.channel), "DSE1, адрес");
    for (let k=0; k<2; ++k) {
      assert(h.enabled & 1<<k ? info.lo[k]<=info.hi[k] &&
        info.clip[k] === (!info.lo[k] || info.hi[k] >= 32192) :
          !info.lo[k] && !info.hi[k] && !info.clip[k], "DSE1, диапазон");
    }
    const lo=info.lo[h.channel], hi=info.hi[h.channel];
    const measured=!info.disabled && !info.clip[h.channel];
    assert(info.quiet === (measured && hi-lo < 512) &&
      (measured && !info.quiet ? info.mid === Math.ceil((hi+lo)/2) :
        !info.mid && !info.pulses), "DSE1, вход");
  }
  return info;
}

export function readEvents(v) {
  assert(v.byteLength === HEADER && v.getUint32(0) === 0x44534531, "DSE1");
  const b = bytes(v), state = b[67];
  const h = {
    sequence:u32(v,4), frame:u32(v,8), tick:u32(v,12), epoch:u32(v,16), limit:u32(v,20),
    rate:Number(v.getBigUint64(24,true))/1000, division:Number(v.getBigUint64(32,true))*1e-12,
    samples:u32(v,40), scale:pair(u32,v,44,4), zero:[v.getInt32(52,true),v.getInt32(56,true)],
    ydiv:u16(v,60), unit:u16(v,62), mode:b[64], channel:b[65], enabled:b[66],
    active:!!(state & 1), stopped:!!(state & 2), ready:!!(state & 4),
    armed:!!(state & 8), triggeredStop:!!(state & 16),
    requested:b[68], captured:b[69], accepted:b[70], best:b[71], latched:u32(v,72), kept:u32(v,76),
    pulses:u32(v,80), hits:u32(v,84), high:u32(v,88), low:u32(v,92), clipped:u32(v,96), invalid:u32(v,100),
    frames:u32(v,104), total:u32(v,108), savedSequence:u32(v,112), savedFrame:u32(v,116),
    savedWidth:u32(v,120), savedIndex:b[124], savedFlags:b[125], ringSize:u16(v,126), banks:[]
  };
  assert(state < 32 && h.mode <= 3 && h.limit <= 1e9 && h.ready === !!h.sequence &&
    (!(state & 24) || (h.mode && h.limit)) && !(h.armed && h.triggeredStop) &&
    (!h.triggeredStop || (h.ready && h.hits && h.requested === h.captured && !h.invalid &&
      h.savedSequence === h.sequence && h.savedFrame === h.frame && h.savedIndex === h.best &&
      h.savedWidth === shortest(h.high,h.low))), "DSE1, режим");
  if (!h.ready) {
    assert(!h.captured && !h.requested && !h.savedSequence && !h.enabled && h.best===255 && h.savedIndex===255,
      "DSE1, пустой кадр");
    return h;
  }
  assert(h.mode && h.rate > 0 && h.rate <= 1e9 && h.division > 0 && h.division <= .001 &&
    h.samples >= POINTS && h.samples <= 51000 && h.ydiv && h.unit===64 && h.ringSize && h.ringSize<=8192 &&
    h.channel<=1 && (h.mode===3 || h.channel===h.mode-1) &&
    h.enabled<=3 && h.requested>=2 && h.requested<=24 && h.captured>0 &&
    h.captured<=h.requested && h.accepted<=h.captured && h.total>=h.hits && h.frames &&
    Math.max(h.kept,h.latched,h.invalid,h.clipped)<2**h.captured &&
    h.scale.every((x,k)=>x || !(h.enabled & 1<<k)), "DSE1, параметры развёртки");
  let accepted = 0, pulses = 0, hits = 0, high = 0, low = 0, best = 255;
  for (let i=0; i<h.captured; ++i) {
    const item = bank(v,128+i*32,h,i);
    assert(item.latched===!!(h.latched & 1<<i) && item.accepted===!!(h.kept & 1<<i) &&
      item.invalid===!!(h.invalid & 1<<i) && (item.invalid || item.clip[h.channel]===!!(h.clipped & 1<<i)),
      "DSE1, маска сегментов");
    accepted += Number(item.accepted);
    pulses += item.pulses;
    hits += item.hits;
    low = shortest(low,item.low);
    high = shortest(high,item.high);
    if (item.width && (best===255 || item.width < h.banks[best].width)) best = i;
    h.banks.push(item);
  }
  assert(accepted===h.accepted && pulses===h.pulses && hits===h.hits && low===h.low && high===h.high &&
    best===h.best && (!!h.savedWidth===!!h.savedSequence) &&
    (h.savedSequence ? h.savedIndex<h.requested && h.savedWidth<=65536*h.samples :
      h.savedIndex===255 && !h.savedFlags && !h.savedFrame) &&
    (h.limit ? !!h.total === !!h.savedSequence : !h.total && (!pulses || !!h.savedSequence)) &&
    (!h.savedSequence || !(hits || (!h.limit && pulses)) || h.savedWidth <= shortest(high,low)),
    "DSE1, сводка");
  return h;
}

// Cross-check the report against the actual Q6 samples. Work forward from
// the first visible stable state, independently of the ARM backward search.
// The 256-point window need not contain the whole pulse or its confirmation.
function checkWindow(h, t, row) {
  if (!t.mid) return "none";
  const field = "DTR1, переходы сегмента " + (t.index+1);
  const band = Math.max(128, Math.ceil((t.hi[h.channel]-t.lo[h.channel])/10));
  const tick = 65536, begin = t.crossing-t.start*tick, end = begin+t.width;
  const limit = limitTicks(h);
  const dir = t.positive ? 1 : -1;
  const visible = end <= (row.length-1)*tick;
  const center = t.width ? Math.floor(t.crossing/tick) +
    (t.width >= (POINTS-8)*tick ? POINTS/4 : Math.floor(t.width/(2*tick))) : Math.floor(h.samples/2);
  assert(t.start === Math.max(0, Math.min(h.samples-POINTS, center-POINTS/2)), field);
  function bracket(q, sign) {
    const j = Math.ceil(q/tick);
    const a = (row[j-1]-t.mid)*sign, b = (row[j]-t.mid)*sign;
    // At a rounded crossing, the signed distance from the level is in
    // (-0.5,+0.5] ticks times the slope. All products are exact integers.
    const twice = 2*(a*tick + (q-(j-1)*tick)*(b-a));
    assert(a < 0 && b >= 0 && twice > a-b && twice <= b-a, field);
    // A return past the midpoint before confirmation would move the edge.
    for (let i=j; i<row.length; ++i) {
      const r = (row[i]-t.mid)*sign;
      assert(r >= 0, field);
      if (r >= band) return;
    }
  }
  if (t.width) {
    bracket(begin,dir);
    if (visible) bracket(end,-dir);
  }
  let state = 0, candidate, last, intervals = 0, hits = 0, verified = false;
  for (let i=0; i<row.length; ++i) {
    const y = row[i]-t.mid;
    if (!state) {
      if (Math.abs(y) >= band) state = Math.sign(y);
      continue;
    }
    const x = row[i-1]-t.mid;
    if (t.width && i === Math.ceil(begin/tick)) assert(state === -dir, field);
    if (t.width && i === Math.ceil(end/tick)) assert(state === dir, field);
    if (state*x > 0 && state*y <= 0)
      candidate = (i-1)*tick + Math.round(tick*x/(x-y));
    if (state*y > -band) continue;
    assert(candidate !== undefined && !(candidate > begin && candidate < end), field);
    if (last !== undefined) {
      const width = candidate-last, minimum = state > 0 ? t.high : t.low;
      assert(minimum && width >= minimum && (width !== t.width || last >= begin), field);
      if (last === begin) {
        assert(state === dir && candidate === end, field);
        verified = true;
      }
      ++intervals;
      if (width < limit) ++hits;
    }
    state = -state;
    last = candidate;
    candidate = undefined;
  }
  assert(hits <= t.hits && intervals-hits <= t.pulses-t.hits, field);
  return !t.width ? "none" : verified ? "verified" : visible ? "brackets" : "leading";
}

function readTrace(v, h, index, desc) {
  assert(v.byteLength===TRACE && v.getUint32(0)===0x44545231, "DTR1");
  const saved = index===-1;
  const i = saved ? h.savedIndex : index;
  const info = bank(v,16,h,i);
  assert(u16(v,12)===i && u16(v,14)===POINTS && u32(v,4)===(saved?h.savedSequence:h.sequence) &&
    u32(v,8)===(saved?h.savedFrame:h.frame) && !info.invalid &&
    (saved ? info.flags===h.savedFlags && info.width===h.savedWidth :
      same(bytes(v).subarray(16,48),bytes(desc).subarray(128+32*i,160+32*i))), "DTR1, кадр");
  const channels = [];
  for (let k=0; k<2; ++k) {
    const data = Array.from({length:POINTS},(_,j)=>u16(v,48+512*k+2*j));
    assert(data.every(q => q >= info.lo[k] && q <= info.hi[k]), "DTR1, отсчёты");
    channels.push(h.enabled & 1<<k ? data : null);
  }
  const check = checkWindow(h, info, channels[h.channel]);
  return {...info, channels, saved, check, sequence:u32(v,4), frame:u32(v,8)};
}

export function decodeArchive(buffer) {
  assert(buffer.byteLength >= BASE && buffer.byteLength <= MAX_ARCHIVE, "FSE1, длина");
  const v = new DataView(buffer);
  const deep=v.getUint32(0)===0x46534532;
  assert((deep || v.getUint32(0)===0x46534531) && u32(v,4)===v.byteLength && u32(v,12)<=1 &&
    crc32(bytes(v).subarray(12))===u32(v,8), "FSE, контрольная сумма");
  const mod = readModule(new DataView(buffer,16,MODULE));
  const desc = new DataView(buffer,16+MODULE,HEADER), h = readEvents(desc);
  let p = BASE;
  function trace(index) {
    assert(p+TRACE<=v.byteLength, "FSE1, обрыв записи");
    const result = readTrace(new DataView(buffer,p,TRACE), h,index,desc);
    p += TRACE;
    return result;
  }
  const traces = h.banks.map(b=>b.invalid ? null : trace(b.index));
  const saved = h.savedSequence ? trace(-1) : null;
  if (saved && saved.sequence===h.sequence && saved.frame===h.frame)
    assert(saved.index===h.best && same(bytes(desc).subarray(128+32*h.best,160+32*h.best),
      new Uint8Array(buffer,p-TRACE+16,32)) && saved.channels.every((row,k)=>
        !row || same(row,traces[h.best].channels[k])), "DTR1, копия события");
  if (deep) {
    const [frame,earlier]=depthSize(h);
    assert(p+2*(frame+earlier)===v.byteLength,"FSE2, объём данных");
    const limit=limitTicks(h);
    for (const t of traces) p=attachDepth(v,p,h,t,limit);
    if (earlier) p=attachDepth(v,p,h,saved,limit);
    else if (saved) saved.full=traces[saved.index].full;
  }
  assert(p===v.byteLength, "FSE, лишние отсчёты");
  return {h,mod,traces,saved,buffer,deep,synthetic:!!u32(v,12)};
}

export async function readCapture(link, signal, {deep=false,progress}={}) {
  async function get(id,n) {
    signal?.throwIfAborted();
    const result = await control(link,0x60,id,n);
    signal?.throwIfAborted();
    return result;
  }
  // Request DSE1 once. Its immutable page remains pinned for every
  // preview, even while the instrument acquires subsequent frames.
  const packets = [];
  try {
    const header = await get(3,HEADER);
    const h = readEvents(header);
    if (deep==="available") deep=h.ready && h.active && !!h.enabled && !h.invalid;
    const module = await get(2,MODULE);
    readModule(module);
    packets.push(module,header);
    for (const item of h.banks) if (!item.invalid) packets.push(await get(0x100+item.index,TRACE));
    if (h.savedSequence) packets.push(await get(4,TRACE));
    if (deep) {
      const sizes=depthSize(h);
      let done=0;
      for (let k=0;k<sizes.length;k++) {
        const words=sizes[k];
        const sequence=k?h.savedSequence:h.sequence, frame=k?h.savedFrame:h.frame;
        for(let i=0,offset=0;offset<words;++i,offset+=2040) {
          const value=0x200+k*256+i;
          const v=await get(value,4096);
          const n=Math.min(2040,words-offset);
          assert(v.byteLength===4096 && v.getUint32(0)===0x44424331 &&
            u32(v,4)===sequence && u32(v,8)===frame && u16(v,12)===value &&
            u16(v,14)===n && !bytes(v).subarray(16+2*n).some(Boolean), "DBC1, блок "+(i+1));
          packets.push(bytes(v).subarray(16,16+2*n));
          done+=n;
          progress?.(done,sizes[0]+sizes[1]);
        }
      }
    }
  } catch (e) {
    if (e.usbStatus==="stall") throw new Error("Для чтения сегментов и SCOPE.MOD требуется Plus T10.");
    throw e;
  }
  const file = new Uint8Array(16 + packets.reduce((length,p)=>length+p.byteLength,0));
  const v = new DataView(file.buffer);
  v.setUint32(0,deep ? 0x46534532 : 0x46534531);
  v.setUint32(4,file.length,true);
  let p = 16;
  for (const packet of packets) {
    file.set(bytes(packet),p);
    p += packet.byteLength;
  }
  v.setUint32(8,crc32(file.subarray(12)),true);
  return decodeArchive(file.buffer);
}

export function volts(h,k,q) {
  return (q / h.unit - h.zero[k]) * h.scale[k] / (h.ydiv * 1e6);
}

// Align at a measured crossing in each bank, not at an FPGA time tag.
// Both inputs move together. No resampling, no earlier sticky record.
export function alignBanks({h,traces}, ref) {
  if (!ref?.width || ref.saved || ref.clip.some(Boolean) || traces[ref.index] !== ref) return null;
  const rows = traces.filter(t=>t?.width && !t.saved && t.positive === ref.positive &&
    !t.clip.some(Boolean) && t.sequence === h.sequence && t.frame === h.frame);
  if (rows.length<2 || !rows.includes(ref)) return null;
  const origin = t=>t.crossing/65536-t.start;
  const zero = origin(ref);
  const points = rows.map(t=>({t,shift:zero-origin(t)}));
  const range = ref.channels.map((row,k)=>{
    if (!row) return null;
    let min=Infinity, max=-Infinity;
    for (const t of rows) for (const q of t.channels[k]) {
      if (q<min) min=q;
      if (q>max) max=q;
    }
    return {min,max};
  });
  const widths = rows.map(t=>t.width);
  return {zero,points,range,min:durationNs(Math.min(...widths),h.rate),
    max:durationNs(Math.max(...widths),h.rate)};
}

export function alignedCsv({h,synthetic}, ref, group) {
  const out = ["synthetic,sequence,frame,segment,selected,latched,accepted,adc_hz,channel,polarity,mid_q6,width_ns,check,bank_sample,relative_tick_q16,time_from_edge_ns,ch1_q6,ch2_q6,ch1_v,ch2_v"];
  for (const {t} of group.points) {
    const meta = [+synthetic,t.sequence,t.frame,t.index+1,+(t===ref),+t.latched,+t.accepted,h.rate,h.channel+1,
      t.positive?"high":"low",t.mid,t.ns,t.check];
    for (let j=0; j<POINTS; ++j) {
      const offset = (t.start+j)*65536-t.crossing;
      out.push([...meta,t.start+j,offset,offset*1e9/(65536*h.rate),...t.channels.map(row=>row?.[j]),
        ...t.channels.map((row,k)=>row?volts(h,k,row[j]):null)].join(","));
    }
  }
  return out.join("\r\n")+"\r\n";
}

export function bankCsv({h,synthetic}) {
  const out = ["synthetic,sequence,frame,segment,adc_hz,physical_samples,channel,limit_ns,ring_position,latched,accepted,clipped1,clipped2,quiet,disabled,invalid,intervals,below_limit,min_high_ns,min_low_ns,under_4_samples,first_q6_sample"];
  for (const v of h.banks) out.push([+synthetic,h.sequence,h.frame,v.index+1,h.rate,h.samples,h.channel+1,h.limit || "",
    v.ring,+v.latched,+v.accepted,+v.clip[0],+v.clip[1],+v.quiet,+v.disabled,+v.invalid,v.pulses,
    h.limit?v.hits:"",durationNs(v.high,h.rate),durationNs(v.low,h.rate),+v.short,v.invalid?"":v.start].join(","));
  return out.join("\r\n")+"\r\n";
}

export function sampleCsv({h,synthetic}, t, full=false) {
  const channels=full?t.full.channels:t.channels;
  const from=full?"bank":"preview";
  const out = ["synthetic,sequence,frame,segment,saved,adc_hz,bank_sample,time_from_"+from+"_start_ns,ch1_q6,ch2_q6,ch1_v,ch2_v"];
  for (let j=0; j<(full?h.samples:POINTS); ++j) out.push([+synthetic,t.sequence,t.frame,t.index+1,+t.saved,h.rate,full?j:t.start+j,
    j*1e9/h.rate, ...channels.map(row=>row?.[j]), ...channels.map((row,k)=>row?volts(h,k,row[j]):null)].join(","));
  return out.join("\r\n")+"\r\n";
}
