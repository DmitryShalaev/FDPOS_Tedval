// Big-endian scope images from /Waveform/. The time axis follows the
// stored Q6 grid. These are display samples, including any resampling.
import { crc32 } from "./checksum.mjs";
import { volts } from "./fpga-data.mjs";
import { crossings, MAX_WORDS } from "./fpga-depth.mjs";

const TAG=0x44535731; // DSW1
const TILE=4+203*138*2;
const check=(condition,part)=>{
  if (!condition) throw new Error("Не удалось открыть WAV прибора. "+part);
};

export function decodeWaveform(buffer,name="") {
  const b=buffer instanceof Uint8Array?buffer:new Uint8Array(buffer);
  check(b.byteLength>=50+781+TILE && b.byteLength<=500000,"Проверьте размер записи.");
  const v=new DataView(b.buffer,b.byteOffset,b.byteLength);
  const u32=i=>v.getUint32(i),u16=i=>v.getUint16(i),u64=i=>Number(v.getBigUint64(i));
  const size=u32(4),tile=u32(8),start=u32(16),span=u32(20),groups=u16(420);
  const extension=u32(28)===TAG || u32(40)===(~TAG>>>0);
  const slots=(size-781-12*groups)/2;
  check(u32(0)===50 && groups>=1 && groups<=50 && slots>=0 && slots<=48 && Number.isInteger(slots) &&
    size+50===tile && u32(12)===TILE && start===tile+TILE && start+span===b.length &&
    u32(24)===b.length && u16(tile)===203 && u16(tile+2)===138,"Неверная разметка блоков FNIRSI.");
  const banks=extension?b[35]:1;
  const samples=u32(288),enabled=b[101]+2*b[166];
  check(b[101]<=1 && b[166]<=1 && enabled && banks>=1 && banks<=50 && samples>0 &&
    samples*banks<=MAX_WORDS && samples*banks*2*(b[101]+b[166])===span,"Неверная длина каналов.");
  if(extension) {
    check(u32(28)===TAG && u32(40)===(~TAG>>>0) && b[34]===slots &&
      b[44]>=banks && b[44]<=50 && groups===1 && b[45]<=1 &&
      (!b[45] || b[86] && banks===1) && u16(32)<600, "Ошибка расширения DSW1.");
    // Never change the caller's bytes, including aliased Node buffers.
    const copy=new Uint8Array(b.subarray(0,start));
    copy.fill(0,46,50);
    check(crc32(copy)===u32(46),"CRC заголовка или миниатюры не совпадает.");
    check(crc32(b.subarray(start))===u32(36),"CRC массива отсчётов не совпадает.");
  }
  // +0x58/+0x64 belong to the capture. +0x50/+0x60 may already
  // reflect a zoom or a vertical adjustment made after STOP.
  const scale=[u64(117),u64(182)],zero=[v.getInt32(129),v.getInt32(194)];
  const rate=u64(316)/1000,adcRate=u64(324)/1000,ydiv=u16(78),unit=u32(228);
  check(rate>0 && rate<=19e9 && adcRate>0 && adcRate<=950e6 && ydiv>0 && ydiv<=600 &&
    unit===64 && u32(236)===64,"Неизвестный шаг сетки, код АЦП или масштаб.");
  for(let k=0;k<2;k++) if(enabled & 1<<k)
    check(scale[k]>0 && scale[k]<=2e9 && Math.abs(zero[k])<=65535,"Неверная калибровка CH"+(k+1)+".");
  const h={samples,enabled,rate,adcRate,ydiv,unit,scale,zero,captured:banks,channel:enabled===2?1:0};
  const traces=[];
  let p=start;
  for(let i=0;i<banks;++i) {
    const channels=[null,null];
    for(let k=0;k<2;++k) if(enabled & 1<<k) {
      const row=channels[k]=new Uint16Array(samples);
      for(let j=0;j<samples;++j,p+=2) row[j]=u16(p);
    }
    const tracks=channels.map(row=>row && crossings(row));
    traces.push({index:i,full:{channels,tracks},lo:tracks.map(t=>t?.lo),hi:tracks.map(t=>t?.hi),
      clip:tracks.map(t=>!!t?.clipped)});
  }
  const native={name,format:extension?"DSW1":"WAV",partial:extension && !!b[45],
    available:extension?b[44]:groups,legacy:!extension,roll:!!b[86],interpolated:rate>adcRate};
  return {h,traces,native,deep:true};
}

// No invented hardware timestamps, trigger acceptance or sequence numbers.
export function waveformCsv({h,native,traces},t) {
  check(native && traces.includes(t),"Неизвестный сегмент.");
  const rows=["format,bank,display_sample,time_from_bank_start_ns,grid_hz,adc_hz,partial_roll,ch1_q6,ch2_q6,ch1_v,ch2_v"];
  for(let i=0;i<h.samples;++i) {
    const [a,b]=t.full.channels;
    rows.push([native.format,t.index+1,i,i*1e9/h.rate,h.rate,h.adcRate,native.legacy?"":+native.partial,
      a?.[i],b?.[i],a?volts(h,0,a[i]):null,b?volts(h,1,b[i]):null].join(","));
  }
  return rows.join("\r\n")+"\r\n";
}
