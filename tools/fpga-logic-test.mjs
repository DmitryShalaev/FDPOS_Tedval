// Ground truth comes from protocol transmitters, never decoded samples.
// No USB objects or connected devices. --arm invokes the RAW8 simulation.
import { test } from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { inflateSync } from "node:zlib";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { logicExamples } from "../web/fpga-logic-demo.mjs";
import { decodeLogic, logicCsv, logicHex } from "../web/fpga-logic.mjs";
import { decodeArchive } from "../web/fpga-data.mjs";
const local=file=>new URL("../"+file,import.meta.url);
const example=x=>inflateSync(Buffer.from(logicExamples[x],"base64"));
const parse=buffer=>decodeArchive(Uint8Array.from(buffer).buffer);
const decoded=(protocol,opt={})=>decodeLogic(parse(example(protocol)),{protocol,...opt});
const charCodes=(result,bank=0)=>result.rows.filter(r=>r.role==="char" && r.trace.index===bank).map(r=>r.code);
const chars=(result,bank)=>String.fromCharCode(...charCodes(result,bank));

// Different ground codes and divisions on the two inputs. These synthetic
// values have physical levels 0…3.2 and 0…3.3 volts, respectively.
function file(pairs,rate=24e6,adc=rate) {
  const traces=pairs.map((pair,index)=>{
    const channels=pair.map((row,k)=>row && Uint16Array.from(row,(v,j)=>k?
      7200+v*6600+(j%3-1)*15:9600+v*12800+((j*7)%5-2)*13));
    return {index,full:{channels},clip:[false,false]};
  });
  const a=traces[0].full.channels;
  return {deep:true,synthetic:true,traces,h:{captured:traces.length,enabled:+!!a[0]+2*!!a[1],
    samples:(a[0]??a[1]).length,rate,adcRate:adc,unit:64,ydiv:62.5,zero:[150,112.5],scale:[1e6,2e6]}};
}

function txUart(words,{baud=1.5e6,bits=8,inverted=false,parity="none",stop=1,skew=0,offset=.17}={}) {
  const list=[];
  for(const word of words) {
    const binary=word.toString(2).padStart(bits,"0");
    const par={none:"",space:"0",mark:"1",
      even:String(binary.split("1").length%2===0?1:0),odd:String(binary.split("1").length%2)};
    list.push("0"+binary.split("").reverse().join("")+par[parity]+"1".repeat(stop));
  }
  const digits="111"+list.join("")+"11", bitWidth=24e6/baud*(1+skew);
  return Array.from({length:Math.floor(digits.length*bitWidth)},(_,j)=>
    Number(digits[Math.floor((j+offset)/bitWidth)]??"1")^+inverted);
}

test("UART 5–9 data bits, polarities, stop counts, all parity settings, independent RX and TX clocks",()=>{
  let checked=0;
  for(let bits=5;bits<=9;bits++) for(const stop of [1,2]) for(const parity of ["none","even","odd","mark","space"])
    for(const inverted of [false,true]) for(const baud of [115200,1562500,3000000])
      for(const skew of [0,.01,-.01]) {
        const words=[0,(1<<bits)-1,23,1<<(bits-1),0x55%(1<<bits)];
        const p={bits,stop,parity,inverted,baud,skew};
        const f=file([[txUart(words,p),null]]);
        const r=decodeLogic(f,p);
        assert.deepEqual(charCodes(r),words,JSON.stringify(p));
        assert.deepEqual(r.rows.flatMap(x=>x.issues),[],JSON.stringify(p));
        ++checked;
      }
  assert.equal(checked,900);
});

test("UART vote, malformed start, framing error followed by incorrect lock, break, parity and bank cuts",()=>{
  const p={baud:750000};
  const cw=word=>txUart([word],p);
  const a=cw(66);
  for(const n of [15,16]) a[3*32+4*32+n]^=1; // corrupt center vote for either sampling phase
  const b=cw(123); b[10]=0;
  const c=cw(0).slice(0,6*32);
  const d=cw(255).slice(6*32);
  const r=decodeLogic(file([a,b,c,d].map(row=>[row,null])),p);
  assert.deepEqual(charCodes(r),[66]);
  assert.deepEqual(r.rows[0].issues,["split"]);
  assert.deepEqual(r.rows[1].issues,["start"]);
  assert.deepEqual(charCodes(r,1),[123]);
  assert.deepEqual(r.rows.at(-1).issues,["partial"]);
  assert.equal(r.rows.at(-1).trace.index,2);
  assert.equal(r.rows.at(-1).code,null);
  const broken=decoded("uart");
  assert.equal(chars(broken,0),"DPOS350P");
  assert.equal(chars(broken,1),"Plus T10");
  assert.equal(broken.rows.find(t=>t.issues.includes("stop")).code,33);
  assert.ok(broken.rows.filter(t=>t.trace.index===2 && t.from>11000).every(t=>t.issues.includes("sync")));
  assert.deepEqual(charCodes(broken,3),[0,85,170,255,66]);
  assert.equal(broken.rows.at(-1).role,"break");
  const inverse=decoded("uart",{data:1,inverted:true,parity:"even",stop:2});
  for(let i=0;i<4;i++) assert.deepEqual(charCodes(inverse,i),[1,51,119,136,255]);
  assert.deepEqual(inverse.rows.flatMap(t=>t.issues),["parity"]);
  assert.equal(inverse.rows.find(t=>t.issues.length).trace.index,3);
  const initial=Array(80).fill(0).concat(Array(10).fill(1),cw(0x33),Array(384).fill(1),cw(0xff));
  const result=decodeLogic(file([[initial,null]]),p);
  assert.ok(result.rows[0].issues.includes("sync"));
  assert.deepEqual(result.rows.at(-1).issues,[]);
});

function i2cTx(symbols) {
  // Plain wire-level symbols. S is a falling SDA with SCL high, P a
  // rising SDA with SCL high, A and N are independent ninth bits.
  const a=[],b=[];
  const set=(scl,sda,n)=>{for(let i=0;i<n;++i) {a.push(scl);b.push(sda);}};
  set(1,1,16);
  let index=0;
  for(const s of symbols) {
    if(s==="S" || s==="P") {
      const idle=+(s==="S");
      if(a.at(-1)===0) set(0,idle,6);
      set(1,idle,9); set(1,1-idle,7);
      if(idle) set(0,0,9);
    } else {
      const bit=+(s==="N" || s==="1");
      set(0,bit,index===10?900:4+index%5);
      set(1,bit,6+index%4);
      set(0,bit,4);
      index++;
    }
  }
  return [a,b];
}
const i2cBytes=bytes=>bytes.map(([n,ack])=>n.toString(2).padStart(8,"0")+(ack?"A":"N")).join("");
const i2c=(symbols,opt={})=>decodeLogic(file([i2cTx(symbols)]),{protocol:"i2c",...opt}).rows;
test("I²C complete clocks only, repeated START, 7-bit addresses, ACK, NACK and stretching",()=>{
  const demo=decoded("i2c");
  const select=n=>demo.rows.filter(t=>t.trace.index===n);
  assert.deepEqual(select(0).map(x=>x.role),["start","addr7","data","restart","addr7","data","stop"]);
  assert.deepEqual(select(0).map(x=>x.code),[null,208,117,null,209,104,null]);
  assert.ok(select(1)[2].to-select(1)[2].from>select(0)[2].to-select(0)[2].from+850);
  assert.deepEqual(select(2).filter(x=>x.role==="addr10").map(x=>[x.address,x.rw]),[[647,"W"],[647,"R"]]);
  assert.equal(select(3)[1].ack,false);
  assert.deepEqual(demo.rows.flatMap(t=>t.issues),[]);
  for(let address=8;address<120;++address) {
    const s="S"+i2cBytes([[2*address,true],[0xff,true]])+
      "S"+i2cBytes([[2*address+1,true],[0,true],[address,false]])+"P";
    const [a,b]=i2cTx(s);
    for(const data of [0,1]) {
      const r=decodeLogic(file([data?[a,b]:[b,a]]),{protocol:"i2c",data}).rows;
      assert.deepEqual(r.map(x=>x.role),["start","addr7","data","restart","addr7","data","data","stop"]);
      const bytes=r.filter(x=>x.code!==null);
      assert.ok(bytes.every(x=>x.address===address));
      assert.deepEqual(bytes.map(x=>x.rw),["W","W","R","R","R"]);
      assert.deepEqual(bytes.map(x=>x.ack),[true,true,true,true,false]);
      assert.deepEqual(bytes.map(x=>x.code),[2*address,255,2*address+1,0,address]);
      assert.deepEqual(r.flatMap(x=>x.issues),[]);
    }
  }
});

test("all 10-bit I²C addresses, unmatched read prefixes, truncation, STOP and bank fences",()=>{
  for(let address=0;address<1024;address++) {
    const prefix=240+2*Math.floor(address/256);
    const set="S"+i2cBytes([[prefix,true],[address%256,true]]);
    const get="S"+i2cBytes([[prefix+1,true],[0x5a,false]])+"P";
    const r=i2c(set+get);
    assert.deepEqual(r.map(x=>x.role),["start","prefix","addr10","restart","addr10","data","stop"]);
    assert.deepEqual(r.map(x=>x.address??null),[null,null,address,null,address,address,null]);
    assert.deepEqual(r.flatMap(x=>x.issues),[]);
  }
  const set="S"+i2cBytes([[0xf0,true],[27,true]]);
  const get="S"+i2cBytes([[0xf1,true],[0xff,false]])+"P";
  for(const s of [get,set+"P"+get,"S"+i2cBytes([[240,false],[27,true]])+get,
                   "S"+i2cBytes([[242,true],[27,true]])+get]) {
    const read=i2c(s).filter(x=>x.role==="addr10").at(-1);
    assert.equal(read.address,null);
    assert.ok(read.issues.includes("address"));
  }
  const cut=decodeLogic(file([i2cTx(set),i2cTx(get)]),{protocol:"i2c"});
  assert.ok(cut.rows.find(t=>t.trace.index===1 && t.role==="addr10").issues.includes("address"));
  assert.equal(cut.rows.find(t=>t.role==="end").trace.index,0);
  assert.deepEqual(i2c("S010011P").map(t=>t.role),["start","partial","stop"]);
  assert.deepEqual(i2c("S01001100A010").map(t=>t.role),["start","addr7","partial","end"]);
  assert.deepEqual(i2c("S01001100A01001010P").map(t=>t.role),["start","addr7","partial","stop"]);
  assert.deepEqual(i2c("S00000001NP").flatMap(t=>t.issues),["reserved"]);
  const [a,b]=i2cTx("S01001100A01001100AP");
  const flip=b.findIndex((v,j)=>j>35 && v===1 && !b[j-1]);
  // The actual ADC level changes at the same instant as SCL, so the
  // next byte must not silently acquire a definite value.
  const edge=a.findIndex((v,j)=>j>flip && v===1 && !a[j-1]);
  b.fill(0,flip,edge);
  const bytes=decodeLogic(file([[a,b]]),{protocol:"i2c"}).rows;
  assert.ok(bytes.some(x=>x.issues.includes("edge")));
});

// Transmit on leading/trailing clock half-cycles. Specify a table of
// sample positions independently of the mode-to-edge rule in the decoder.
function spiTx(words,mode,bits,lsb,extra="") {
  const [idle,readFirst]=[[0,true],[0,false],[1,true],[1,false]][mode];
  const clock=[],data=[];
  function drive(level,v,n){ for(let j=0;j<n;++j) {clock.push(level);data.push(v);} }
  drive(idle,0,9);
  let prev=0;
  let digits=extra;
  for(const word of words) {
    const s=word.toString(2).padStart(bits,"0");
    digits+=lsb?s.split("").reverse().join(""):s;
  }
  for(const d of digits) {
    if(readFirst) {
      drive(idle,+d,4);
      drive(1-idle,+d,7);
      drive(idle,+d,2);
    } else {
      drive(1-idle,prev,1);
      drive(1-idle,+d,6);
      drive(idle,+d,7);
    }
    prev=+d;
  }
  drive(idle,prev,8);
  return [clock,data];
}

test("SPI 4–32 bits, four clocking modes, MSB and LSB first, initial partial word and idle gaps",()=>{
  let checked=0;
  for(let bits=4;bits<=32;bits++) for(let mode=0;mode<4;mode++) for(const lsb of [false,true]) {
    const words=[3,0,2**bits-1,2**(bits-1),0x9a5aa5b7%2**bits];
    for(const skip of [0,1,bits-1]) {
      const pair=spiTx(words,mode,bits,lsb,"1".repeat(skip));
      const data=checked%2;
      const r=decodeLogic(file([data?pair:pair.reverse()]),{protocol:"spi",data,mode,lsb,bits,skip});
      assert.deepEqual(r.rows.filter(t=>t.role==="word").map(x=>x.code),words);
      assert.deepEqual(r.rows.flatMap(x=>x.issues),skip?["skip"]:[]);
      ++checked;
    }
  }
  assert.equal(checked,696);
  const demo=decoded("spi",{gapUs:5});
  for(let i=0;i<4;i++) {
    const selected=demo.rows.filter(t=>t.trace.index===i);
    assert.deepEqual(selected.map(t=>t.code),[77,79,83,73,null,159,18,52,188+i]);
    assert.equal(selected[4].role,"gap");
    assert.equal(selected[5].transaction,2);
  }
  assert.deepEqual(demo.rows.flatMap(t=>t.issues),[]);
  const start=spiTx([10],0,4,false),end=spiTx([0xa3],0,8,false);
  const mixed=file([[start[0].concat(Array(60).fill(0),end[0]),start[1].concat(Array(60).fill(0),end[1])]]);
  const split=decodeLogic(mixed,{protocol:"spi",gapUs:2});
  assert.deepEqual(split.rows.map(t=>t.role),["partial","gap","word"]);
  assert.equal(split.rows[2].code,0xa3);
  assert.deepEqual(decodeLogic(file([start,start]),{protocol:"spi"}).rows.map(t=>t.role),["partial","partial"]);
  assert.equal(logicHex(0xffffffff,32),"0xFFFFFFFF");
});

test("flat data, clipping, unusable clocks, sparse interpolation, edge ambiguity and calibrated levels",()=>{
  const opts={protocol:"spi"};
  const flat=file([spiTx([0,0],0,8,false)]);
  assert.throws(()=>decodeLogic(flat,opts),/CH2/);
  const manual={...opts,thresholds:[null,1],bandMv:150};
  const constant=decodeLogic(flat,manual);
  assert.deepEqual(constant.rows.map(x=>x.code),[0,0]);
  assert.ok(Math.abs(constant.levels[1].volts-1)<1e-8);
  const pair=spiTx([0x49,0x33],0,8,false);
  const f=file([pair]);
  const codes=f.traces[0].full.channels;
  codes[0][2]=0; codes[1][3]=32192;
  f.traces[0].clip=[true,true];
  const clipped=decodeLogic(f,opts);
  assert.deepEqual(clipped.rows.map(t=>t.code),[73,51]);
  assert.ok(clipped.rows.every(t=>t.issues.includes("clip")));
  assert.ok(Math.abs(clipped.levels[0].volts-1.6)<.002 && Math.abs(clipped.levels[1].volts-1.65)<.002);
  const sparse=decodeLogic(file([pair],24e6,4e6),opts);
  assert.ok(sparse.rows.every(t=>t.issues.length));
  const coincident=decodeLogic(file([[pair[0],pair[0]]]),opts);
  assert.ok(coincident.rows.every(t=>t.code===null && t.issues.includes("edge")));
  const expanded=file([pair],19e9,475e6);
  assert.throws(()=>decodeLogic(expanded,{baud:60e6}),/8 отсчётов/);
  const missing=file([[pair[0],null]]);
  assert.throws(()=>decodeLogic(missing,opts),/оба входа/);
  assert.throws(()=>decodeLogic({deep:false},opts),/полный кадр/);
  for(const p of [{mode:4},{bits:0},{bits:33},{skip:8},{gapUs:-1},{thresholds:[NaN,0]},{thresholds:[,]},
    {thresholds:[null,10000]},{bandMv:0},{bandMv:.1,trace:flat.traces[0]}])
    assert.throws(()=>decodeLogic(f,{...opts,...p}));
  for(const p of [{protocol:"constructor"},{bits:4},{baud:0},{stop:3},{parity:"toString"},{data:-1}])
    assert.throws(()=>decodeLogic(f,p));
});

test("CSV has reversible bank-local positions, settings, flags and wire order, including filtered output",()=>{
  for(const protocol of ["i2c","uart","spi"]) {
    const d=decoded(protocol);
    const filtered=d.rows.filter(r=>r.trace.index===2);
    const [head,...lines]=logicCsv(d,filtered).trim().split("\r\n").map(line=>line.split(","));
    assert.equal(lines.length,filtered.length);
    for(let i=0;i<lines.length;i++) {
      const r=filtered[i],line=lines[i],cell=s=>line[head.indexOf(s)];
      assert.equal(head.length,line.length);
      assert.equal(cell("bank"),"3");
      assert.equal(cell("synthetic"),"1");
      assert.equal(cell("protocol"),protocol);
      assert.ok(Math.abs(Number(cell("from_ns"))*23.75e-3-r.from)<1e-9);
      assert.equal(cell("value"),String(r.code??""));
      assert.equal(cell("issues"),r.issues.join("|"));
      assert.equal(cell("wire_bits"),r.bits.map(b=>b.v??"?").join("|"));
      assert.equal(cell("bit_samples"),r.bits.map(b=>b.x).join("|"));
      assert.ok(!line.some(s=>/^[=+@]/.test(s)));
    }
  }
});

if(process.argv.includes("--arm")) test("ARM RAW8 via CSI, FPGA windows, calibration, widths, USB, archives and Studio",()=>{
  execFileSync(process.env.PYTHON || "python",["-X","utf8","-B","-c",
    'import sys; sys.path[:0]=["tools","local/plus/pylib"]; from plus.logic_demo import main; main()'],
    {cwd:fileURLToPath(local("")),windowsHide:true});
  for(const protocol of ["i2c","spi","uart"]) {
    const src=readFileSync(local("build/t10/logic/arm-"+protocol+".fse"));
    assert.deepEqual(src,example(protocol));
    const f=parse(src);
    assert.ok(f.synthetic && f.deep);
    assert.equal(f.h.rate,23750000);
    assert.equal(f.h.samples,23752);
    assert.equal(f.traces.length,4);
  }
});
