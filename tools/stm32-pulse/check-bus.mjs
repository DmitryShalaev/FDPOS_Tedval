// Compare recorded PA0/PA1 FSE2 samples with a physical-time oracle and
// with Studio's actual decoder + CSV exporter. No joined segment edges.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { resolve } from "node:path";
import { decodeArchive } from "../../web/fpga-data.mjs";
import { series } from "../../web/fpga-depth.mjs";
import { decodeLogic, logicCsv } from "../../web/fpga-logic.mjs";

const uart = [0x55, 0xa6, 0, 0xff, 0x39];
const spi = [0x96, 0x3d, 0xa5, 0, 0xff];
const i2c = [
  ["start", null, 0, 0],
  ["addr7", 0xa4, 15, 185, true, "W"],
  ["data", 0x19, 195, 365, true, "W"],
  ["restart", null, 380, 380],
  ["addr7", 0xa5, 395, 565, true, "R"],
  ["data", 0x96, 575, 745, true, "R"],
  ["data", 0x3d, 755, 925, false, "R"],
  ["stop", null, 940, 940],
];
const configs = {
  uart: {period:640, pre:110, post:502, options:{protocol:"uart", data:1, baud:100000,
    bits:8, parity:"none", stop:1}, expected:uart.map((v,i)=>["char",v,100*i,100*i+100])},
  spi: {period:880, pre:40, post:800, options:{protocol:"spi", data:1, mode:0, bits:8,
    lsb:false, gapUs:40}, expected:spi.map((v,i)=>["word",v,160*i,160*i+140])},
  "i2c-pattern": {period:1025, pre:40, post:950,
    options:{protocol:"i2c",data:1}, expected:i2c},
  marker: {period:1000, pre:1, post:910}
};
const ensure = (ok, message) => {if (!ok) throw new Error(message);};

// Build expected edges in microseconds, independently of the C macros,
// GPIO words, timer counts, device metadata and decoded samples.
function pattern(name, ordinal) {
  const edges = [[],[]];
  const state = [+(name==="i2c-pattern"), +(name==="uart" || name==="i2c-pattern")];
  const put = (k,t,v) => {
    if (v !== state[k]) edges[k].push({time:t, value:v});
    state[k]=v;
  };
  const clk = (t,v) => put(0,t,v);
  const data = (t,v) => put(1,t,v);
  const octet = v => Array.from({length:8},(_,i)=>(v >>> (7-i)) & 1);
  function transfer(start, bits) {
    for (const [j, bit] of bits.entries()) {
      const t = start + 20*j;
      data(t-5, bit);
      clk(t,1);
      clk(t+10,0);
    }
  }
  switch(name) {
    case "uart":
      clk(0,1);clk(100,0);
      uart.forEach((v,i)=>[0,...octet(v).reverse(),1].forEach((b,j)=>data(100*i+10*j,b)));
      break;
    case "spi":
      transfer(0, spi.flatMap(octet));
      data(795,0);
      break;
    case "i2c-pattern":
      data(0,0);clk(5,0);
      transfer(15,[...octet(0xa4),0,...octet(0x19),0]);
      data(370,1);clk(375,1);data(380,0);clk(385,0);
      transfer(395,[...octet(0xa5),0,...octet(0x96),0,...octet(0x3d),1]);
      data(930,0);clk(935,1);data(940,1);
      break;
    case "marker":
      clk(0,1);clk(500,0);data(100,1);data(100+50*ordinal,0);
      break;
  }
  return edges;
}

// Physical 1.65 V crossing, 0.2 V hysteresis, independently of Studio's
// automatic histogram. Timestamps are interpolated on the raw ADC grid.
function transitions(h, trace, k) {
  const row=trace.full.channels[k], scale=h.scale[k]/(h.ydiv*h.unit*1e6);
  const zero=h.zero[k]*h.unit, mid=zero+1.65/scale, band=.2/scale;
  const low=(Math.min(...row)-zero)*scale, high=(Math.max(...row)-zero)*scale;
  ensure(!trace.clip[k] && Math.min(...row)>0 && Math.max(...row)<32192, "Q6 rail hit on CH"+(k+1));
  ensure(low<.7 && high>2.3, "Missing logic levels on CH"+(k+1)+"; check probe ratio and coupling");
  const edges=[];
  let sign=0, t;
  for(let i=0;i<row.length;++i) {
    const y=row[i]-mid;
    if(!sign) {if(Math.abs(y)>=band) sign=Math.sign(y);continue;}
    const previous=row[i-1]-mid;
    if(previous*sign>0 && y*sign<=0) t=i-1+previous/(previous-y);
    if(y*sign<=-band) {
      ensure(Number.isFinite(t),"Missing physical crossing");
      sign=-sign;
      edges.push({time:t*1e6/h.rate, value:+(sign>0)});
      t=undefined;
    }
  }
  return {low,high,edges};
}

function anchors(name, clock) {
  const result=[];
  for(const [i,e] of clock.entries()) {
    const idle=e.time-(clock[i-1]?.time ?? 0);
    if(name==="i2c-pattern") {
      if(!e.value && idle>40) result.push(e.time-5);
    } else if(e.value && (name!=="spi" || idle>40)) {
      result.push(e.time);
    }
  }
  return result;
}

function exportRows(decoded) {
  const [head,...lines]=logicCsv(decoded).trimEnd().split(/\r?\n/);
  const names=head.split(",");
  ensure(lines.length===decoded.rows.length, "CSV row count mismatch");
  lines.forEach((line,i)=>{
    const fields=line.split(",");
    ensure(fields.length===names.length, "CSV field count mismatch");
    const cell=k=>fields[names.indexOf(k)];
    const r=decoded.rows[i];
    ensure(cell("bank")===String(r.trace.index+1) && cell("role")===r.role &&
      cell("value")===String(r.code??"") && cell("issues")===r.issues.join("|") &&
      cell("ack")===(r.ack==null?"":String(+r.ack)) &&
      cell("address")===String(r.address??"") && cell("rw")===(r.rw??"") &&
      cell("data_ch")==="2" && cell("clock_ch")===(decoded.p.protocol==="uart"?"":"1") &&
      cell("wire_bits")===r.bits.map(b=>b.v??"?").join("|"),"Studio CSV mismatch at row "+i);
  });
}

// An entire 910 us guard window is sufficient for checking the complete
// pattern but is not necessary for measuring an individual CH2 pulse.
function markerBank(capture, trace, source, time, fail) {
  const edges=source[1].edges;
  const rises=source.map(line=>line.edges.filter(e=>e.value).map(e=>e.time));
  const [a,b]=rises, dt=1e6/capture.h.rate, end=(capture.h.samples-1)*dt;
  const measure=(metric,channel)=>series(capture,{metric,channel,set:"one",selected:trace});
  const high=measure("high",1), period=measure("rise",0), delay=measure("delayRise",0);
  const local=(q)=>q*dt/65536;
  const codes=[];
  for(let i=0;i+1<edges.length;++i) {
    if(!edges[i].value) continue;
    const start=edges[i].time, width=edges[i+1].time-start, code=Math.round(width/50);
    if(code<1 || code>16 || (codes.length && code!==codes.at(-1)%16+1))
      fail("unexpected CH2 marker code "+code);
    time(width,50*code,"CH2 width");
    if(codes.length<high.q.length) {
      time(local(high.first[codes.length]),start,"Studio high start");
      time(local(high.q[codes.length]),width,"Studio high width");
    }
    codes.push(code);
  }
  if(high.q.length!==codes.length) fail("Studio high count differs from complete CH2 pulses");
  if(period.q.length!==Math.max(0,a.length-1)) fail("Studio CH1 period count differs");
  for(let i=1;i<a.length;++i) time(a[i]-a[i-1],1000,"CH1 rise period");
  for(let i=1;i<b.length;++i) time(b[i]-b[i-1],1000,"CH2 rise period");
  const margin=1.5*dt+.6;
  let paired=0;
  for(const start of a) {
    const next=b.find(t=>Math.abs(t-start-100)<250);
    if(next===undefined) {
      if(start+100<end-margin) fail("missing CH2 rise inside bank");
      continue;
    }
    time(next-start,100,"CH2 lag");
    if(paired<delay.q.length) {
      time(local(delay.first[paired]),start,"Studio lag start");
      time(local(delay.q[paired]),next-start,"Studio lag");
    }
    ++paired;
  }
  if(paired!==delay.q.length || delay.unpaired!==a.length-paired)
    fail("Studio paired or unpaired rise count differs");
  return {codes,risesCH2:b.length,firstRiseUs:b[0],periodUs:a.length>1?(a.at(-1)-a[0])/(a.length-1):null,
    partialLeft:edges[0]?.value===0,partialRight:edges.at(-1)?.value===1,
    matched:paired,unpairedCH1:delay.unpaired,unpairedCH2:b.length-paired};
}

// Bank order and non-overlap are assumed. No absolute FPGA timestamps
// exist. The width code is periodic, so only a *minimum* gap is observable.
function markerGaps(result, count) {
  const dt=1e6/result.rate;
  const gaps=[];
  for(let j=1;j<result.banks.length;++j) {
    const left=result.banks[j-1], right=result.banks[j];
    const a=left.marker,b=right.marker;
    if(right.bank!==left.bank+1 || !a?.codes.length || !b?.codes.length ||
       !a.periodUs || !b.periodUs || left.errors.length || right.errors.length ||
       left.insufficient.length || right.insufficient.length) continue;
    const period=(a.periodUs+b.periodUs)/2;
    let n=(b.codes[0]-a.codes[0]+16)%16;
    const gap=()=>n*period+a.firstRiseUs-b.firstRiseUs-count*dt;
    while(n<a.risesCH2 || gap() < -(3*dt+.0005*n*period)) n+=16;
    gaps.push({from:left.bank,to:right.bank,minUnobservedRises:n-a.risesCH2,
      estimatedMinimumUs:Math.max(0,gap()),ambiguityPeriods:16});
  }
  return gaps;
}

function bank(name, cfg, capture, trace, decoded) {
  const h=capture.h, dt=1e6/h.rate, end=(h.samples-1)*dt;
  const stats={bank:trace.index+1, full:0, omittedEdgeFrames:0, boundaryIssues:0,
    checkedEdges:0, maxErrorUs:0, errors:[], insufficient:[]};
  const source=[0,1].map(k=>transitions(h,trace,k));
  stats.rangesV=source.map(x=>[x.low,x.high]);
  const all=anchors(name,source[0].edges);
  const rows=decoded?.rows.filter(r=>r.trace===trace) ?? [];
  const selected=new Set();
  const fail=msg=>{if(stats.errors.length<10) stats.errors.push(msg);};
  const time=(actual,target,label)=>{
    const delta=Math.abs(actual-target);
    stats.maxErrorUs=Math.max(stats.maxErrorUs,delta);
    // Diagnostic allowance for 2 timestamps, transition skew and 500 ppm.
    if(delta > 1.5*dt+.6+.0005*Math.abs(target))
      fail(label+" off by "+delta.toFixed(3)+" us");
  };
  const packets=all.filter(t=>t>=cfg.pre && t+cfg.post<=end);
  if(name==="marker") stats.marker=markerBank(capture,trace,source,time,fail);
  stats.omittedEdgeFrames=all.length-packets.length;
  if(!packets.length && end>cfg.period+cfg.pre+cfg.post)
    fail("no complete frames despite sufficient time span");
  if(packets.length && (packets[0]-cfg.pre>cfg.period+2 ||
      end-cfg.post-packets.at(-1)>cfg.period+2)) fail("missing first or last complete frame");
  if(packets.length<2) stats.insufficient.push("fewer than two complete frames per bank");
  let previous;
  for(const [i,t] of packets.entries()) {
    if(i) time(t-packets[i-1],cfg.period,"repeat period");
    let ordinal;
    if(name==="marker") {
      const d=source[1].edges.filter(e=>e.time>=t && e.time<t+910);
      if(d.length!==2) {fail("missing or extra marker pulse");continue;}
      ordinal=Math.round((d[1].time-d[0].time)/50);
      if(ordinal<1 || ordinal>16 || (previous!==undefined && ordinal!==previous%16+1))
        fail("marker position "+ordinal+" after "+previous);
      (stats.positions??=[]).push(ordinal);
      previous=ordinal;
    }
    const expected=pattern(name,ordinal);
    for(let k=0;k<2;k++) {
      const measured=source[k].edges.filter(e=>e.time>=t-(name==="spi"?8:3) && e.time<t+cfg.post);
      if(measured.length!==expected[k].length) {
        fail("CH"+(k+1)+" expected "+expected[k].length+" edges, got "+measured.length);
        continue;
      }
      for(const [j,x] of measured.entries()) {
        const y=expected[k][j];
        if(x.value!==y.value) fail("CH"+(k+1)+" edge polarity");
        time(x.time-t,y.time,"CH"+(k+1)+" edge "+j);
        ++stats.checkedEdges;
      }
    }
    if(decoded) {
      const group=rows.filter(r=>r.from*dt>=t-3 && r.from*dt<t+cfg.post && r.role!=="gap");
      if(group.length!==cfg.expected.length) {
        fail("incomplete or unexpected Studio packet "+i);
      } else {
        for(const [j,r] of group.entries()) {
          const [role,code,from,to,ack,rw]=cfg.expected[j];
          selected.add(r);
          if(r.role!==role || r.code!==code || r.issues.length ||
             (rw && (r.ack!==ack || r.address!==0x52 || r.rw!==rw)))
            fail("Studio packet "+i+", item "+j+" got "+[r.role,r.code,r.ack,r.rw,...r.issues].join("/"));
          time(r.from*dt-t,from,"decoded start");
          time(r.to*dt-t,to,"decoded end");
        }
      }
    }
    ++stats.full;
  }
  stats.boundaryIssues=rows.filter(r=>r.issues.length && !selected.has(r)).length;
  return stats;
}

export function verify(name, buffer, synthetic=false) {
  const cfg=configs[name];
  ensure(Object.hasOwn(configs,name),"unknown profile");
  const capture=decodeArchive(Uint8Array.from(buffer).buffer);
  ensure(capture.deep,"FSE2 with full Q6 samples is required");
  ensure(capture.synthetic===synthetic,synthetic?"expected labelled test data":"synthetic archive is not hardware evidence");
  const {h}=capture;
  ensure(h.enabled===3,"both PA0/PA1 must be captured");
  const result={profile:name, synthetic, rate:h.rate, sequence:h.sequence, frame:h.frame,
    requested:h.requested, captured:h.captured, accepted:h.accepted,
    excludedHistory:!!capture.saved, banks:[], errors:[], insufficient:[]};
  if(h.requested!==h.captured) result.errors.push("missing requested banks");
  if(h.rate < (name==="marker"?200000:2000000) ||
     (h.samples-1)*1e6/h.rate < cfg.pre+cfg.post) {
    result.insufficient.push("increase capture span or sampling rate");
  } else {
    const decoded=cfg.options?decodeLogic(capture,cfg.options):null;
    if(decoded) {
      exportRows(decoded);
      result.csvRows=decoded.rows.length;
      result.thresholdsV=decoded.levels.map(l=>l?.volts??null);
    }
    for(const trace of capture.traces) {
      try {
        const s=bank(name,cfg,capture,trace,decoded);
        result.banks.push(s);
        for(const k of ["errors","insufficient"]) result[k].push(...s[k].map(msg=>"bank "+s.bank+" "+msg));
      } catch(error) {
        result.errors.push("bank "+(trace.index+1)+" "+error.message);
      }
    }
  }
  result.code=result.errors.length?1:result.insufficient.length?2:0;
  if(name==="marker") result.gaps=markerGaps(result,h.samples);
  result.status=["PASS","FAIL","INCOMPLETE"][result.code];
  return result;
}

function display(r) {
  const count=key=>r.banks.reduce((a,b)=>a+b[key],0);
  console.log([r.status,r.profile,r.synthetic?"synthetic":"recorded",
    r.rate/1e6+" MS/s",r.captured+"/"+r.requested+" banks",
    count("full")+" complete packets",count("checkedEdges")+" edges",
    "max error "+Math.max(0,...r.banks.map(b=>b.maxErrorUs)).toFixed(3)+" us",
    "boundary issues "+count("boundaryIssues"),"CSV rows "+(r.csvRows??"n/a")].join(" | "));
  if(r.profile==="marker") {
    for(const {bank,marker:m} of r.banks)
      console.log("  bank "+bank+"  complete CH2 codes "+m.codes.join(" ")+
        "  partial L/R "+(+m.partialLeft)+"/"+(+m.partialRight)+
        "  paired "+m.matched+"  unpaired CH1/CH2 "+m.unpairedCH1+"/"+m.unpairedCH2);
    for(const g of r.gaps) console.log("  "+g.from+" -> "+g.to+"  unobserved rises >= "+
      g.minUnobservedRises+"  estimated minimum "+g.estimatedMinimumUs.toFixed(1)+
      " us  + 16*k periods (k unknown, ordered nonoverlapping banks assumed)");
  }
  for(const s of [...r.errors,...r.insufficient].slice(0,8)) console.log("  "+s);
}

function test() {
  const read=s=>readFileSync(new URL("../../build/stm32-pulse/fixtures/"+s+".fse",import.meta.url));
  // Two ten-cycle windows. Codes 5 -> 7 imply 2 + 16*k periods.
  // The windows cannot overlap, so the first possible separation is 18.
  const demo=(bank,first)=>({bank,errors:[],insufficient:[],
    marker:{codes:[first],risesCH2:10,periodUs:1000,firstRiseUs:20}});
  const gap = first => markerGaps({rate:2e6,banks:[demo(1,5),demo(2,first)]},20000)[0];
  ensure(gap(7).minUnobservedRises===8 && gap(7).estimatedMinimumUs===8000 &&
    gap(7).ambiguityPeriods===16,"marker gap modulo");
  ensure(gap(15).minUnobservedRises===0 && gap(15).estimatedMinimumUs===0,"adjacent banks");
  for(const name of Object.keys(configs)) {
    const good=read(name),bad=read(name+"-bad");
    const result=verify(name,good,true);
    display(result);
    ensure(!result.code,name+" positive control failed");
    if(name==="marker") {
      const m=result.banks.map(b=>b.marker);
      ensure(m[0].codes.length===10 && m[0].matched===9 && m[0].unpairedCH1===1 &&
        m[0].unpairedCH2===1,"independent width and pair boundaries");
      ensure(m[2].partialLeft && m[2].partialRight && m[2].codes.join()==="12,13,14,15,16,1,2,3,4",
        "marker wrap or partial edges");
    }
    const rejected=verify(name,bad,true);
    ensure(rejected.code===1 && rejected.banks.every(b=>b.errors.length>0),name+" bad payload accepted");
    if(name!=="marker") ensure(rejected.errors.some(x=>x.includes("Studio packet")),
      name+" negative control did not reach Studio");
    let refused=false;
    try {verify(name,good);} catch(e) {refused=e.message.includes("synthetic");}
    ensure(refused,"unlabelled acceptance of synthetic evidence");
    console.log("  rejected altered "+name+" payload and synthetic-as-recorded input");
  }
}

if(process.argv[1] && resolve(process.argv[1])===fileURLToPath(import.meta.url)) {
  const args=process.argv.slice(2);
  try {
    if(args.length===1 && args[0]==="--selftest") test();
    else {
      ensure(args.length>=2 && args.length<=3 && (args.length===2 || args[2]==="--json"),
        "usage: node tools/stm32-pulse/check-bus.mjs uart|spi|i2c-pattern|marker file.fse [--json]");
      const r=verify(args[0],readFileSync(args[1]));
      if(args.includes("--json")) console.log(JSON.stringify(r,null,2)); else display(r);
      process.exitCode=r.code;
    }
  } catch(e) {
    if(args.includes("--json")) console.log(JSON.stringify({status:"FAIL",code:1,errors:[e.message]}));
    else console.error(e.message);
    process.exitCode=1;
  }
}
