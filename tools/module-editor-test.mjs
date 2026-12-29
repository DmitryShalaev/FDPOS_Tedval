// Compare native browser compiler and offline evaluator with a distinct
// AST compiler and arithmetic implementation. ARM uses the same wire format.
import assert from "node:assert/strict";
import { test } from "node:test";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { readFileSync } from "node:fs";
import { compileModule, simulateModule, templates, exampleFrames } from "../web/module-editor.mjs";

const source = (...expr)=>({name:"BENCH",outputs:expr.map((expr,i)=>({label:"R"+i,expr}))});
const compile = s=>compileModule(JSON.stringify(s));
function python(data) {
  return JSON.parse(execFileSync(process.env.PYTHON || "python", ["-X","utf8","-B","-c",[
    "from plus.scope_module import compile_module,Simulation",
    "import json,sys,base64",
    "d=json.load(sys.stdin)",
    "out=[]",
    "for s in d['sources']:",
    " b=compile_module(s)",
    " m=Simulation(b)",
    " out.append([base64.b64encode(b).decode(), [m.frame(f) for f in d['frames']]])",
    "print(json.dumps(out,allow_nan=False))"
  ].join("\n")],{cwd:fileURLToPath(new URL(".",import.meta.url)),input:JSON.stringify(data),encoding:"utf8",
    windowsHide:true,maxBuffer:8<<20}));
}

test("all shipped templates match the source, including header, labels and expression order",()=>{
  for (const [k,v] of Object.entries(templates)) {
    const file=readFileSync(new URL("../modules/"+k+".json",import.meta.url),"utf8");
    assert.deepEqual(v,JSON.parse(file));
    assert.deepEqual(compile(v),compileModule(file));
  }
});

test("FPGA example suppresses unavailable values and counts every qualifying interval",()=>{
  const frames=(watch,threshold_ns)=>exampleFrames(compile({...templates.glitch,watch,threshold_ns}));
  assert.ok(frames("off",0).every(f=>!("latched" in f) && !("pulses" in f)));
  assert.ok(frames("ch1",0).every(f=>f.violations===null));
  assert.deepEqual(frames("ch1",40).map(f=>f.violations),[0,1,0,1]);
  assert.deepEqual(frames("ch2",40).map(f=>f.violations),[0,0,0,0]);
  assert.deepEqual(frames("trigger",100).map(f=>f.violations),[147,147,147,147]);
  assert.deepEqual(frames("ch1",200).map(f=>f.violations),[294,293,293,293]);
  assert.ok(frames("ch1",1000).every(f=>f.violations===f.pulses));
});

test("simultaneous input formulas, signed power, fitted slope and zero ripple",()=>{
  const keys=["ripple","power","pair"];
  const frames=exampleFrames(compile(templates.ripple));
  const sources=keys.map(k=>templates[k]);
  const result=python({frames,sources});
  sources.forEach((s,j)=>{
    const device=compile(s);
    assert.deepEqual(Buffer.from(device.bytes),Buffer.from(result[j][0],"base64"));
    assert.deepEqual(simulateModule(device,frames),result[j][1]);
  });
  assert.deepEqual(result[0][1].map(r=>r[1]),[10,5,0,20]);
  assert.deepEqual(result[2][1].map(r=>r[0]),[1,1,null,-1]);
  assert.deepEqual(result[2][1][2],[null,null,null,null]);
  assert.ok(result[1][1][3][2]<0 && result[1][1][0][2]>0);
});

test("Studio and Python agree on decimal notation, nesting and expression limits",()=>{
  const cases=["0x20","0o12","0b110","1_000","1 #test","min(1,2,)","00","1\\\n+2","vpp1\n /\t 0.1",
    "1.e-3", ".1e20", "00.01", "3e+8", "0e+4", "1.5E-21", "min((1),2)", "1<2<3",
    ...[47,48,49].map(n=>"(".repeat(n)+"1"+")".repeat(n)),
    ...[48,49,63,64,65].map(n=>Array(n).fill("dc1").join("+")),
    ...[127,128,129].map(n=>"+".repeat(n)+"1")].map(e=>source(e));
  const result=JSON.parse(execFileSync(process.env.PYTHON || "python",["-X","utf8","-B","-c",[
    "from plus.scope_module import compile_module",
    "import json,sys,base64",
    "results=[]",
    "for s in json.load(sys.stdin):",
    " try: results.append(base64.b64encode(compile_module(s)).decode())",
    " except ValueError: results.append(None)",
    "print(json.dumps(results))"
  ].join("\n")],{cwd:fileURLToPath(new URL(".",import.meta.url)),input:JSON.stringify(cases),
    encoding:"utf8",windowsHide:true}));
  cases.forEach((s,i)=>{
    let bytes=null;
    try { bytes=Buffer.from(compile(s).bytes).toString("base64"); } catch {}
    assert.equal(bytes,result[i],s.outputs[0].expr);
  });
  assert.deepEqual(compileModule("\ufeff"+JSON.stringify(templates.gain)),compile(templates.gain));
});

test("reject malformed text, unbounded expressions and unsupported constructs",()=>{
  for (const expr of ["","foo(x)","/","sqrt()","log10(1,2)","out1","out4","1e100","min(1)","1e2+3.4.5","2**3","a.b",
    "constructor()","__proto__","(1<<2)","x=>x","1<2<3","vpp1[0]","1;2","x=5","[0]","Math.PI","0x20",
    "abs(".repeat(51)+"0"+")".repeat(51),"mean(".repeat(17)+"12"+")".repeat(17),
    "1+(".repeat(18)+"1"+")".repeat(18),Array.from({length:34},(_,i)=>i).join("+")])
    assert.throws(()=>compile(source(expr)),undefined,expr);
  for(const other of [{name:""},{name:" \n "},{name:"Лаборатория"},{name:"a".repeat(16)},{display:2},
    {watch:"CH3"},{threshold_ns:1},{outputs:[]},{outputs:[{digits:7,label:"abc",expr:"0"}]},{unused:"x"}])
    assert.throws(()=>compile({...source("vpp1"),...other}));
  const json=JSON.stringify(source("vpp1"));
  assert.throws(()=>compileModule('{"na\\u006de":"TEST",'+json.slice(1)),/Повтор/);
  assert.throws(()=>compileModule(json+" ".repeat(16384)));
});

test("29 operations, exact compiled bytes, known answers and randomized frames",()=>{
  const sources=[
    ...Object.values(templates),
    source("sqrt(abs(dc1 - mean(dc2)))","choose(valid(out1),out1,-1)","delta(out2)","sigma(out3)"),
    source("ema((dc1+dc2)*0.5,.1)","count(dc1>=0)","min(dc1,dc2)","max(lowest(dc2),highest(dc1))"),
    source("vpp2/vpp1","count(out1!=0)","out1<1","out2==2"),
    source("valid(log10(rms1))","hz1<=1000.0002","20*log10(rms1/1e-2)","ema(rms1,0)"),
    source("1/0","valid(out1)","1e30*1e20","sqrt(-1)"),
    source(...Array(4).fill(Array(16).fill("1").join("+")))
  ];
  let seed=21317;
  const rng=n=> (seed=(16807*seed)%2147483647)%n;
  const pick=a=>a[rng(a.length)];
  function expression(d) {
    if(!d) return pick(["+dc1","dc2","-vpp1","3.4","(.53)","hz1","1e-5","0"]);
    const op=pick(["+","-","/","*","<",">","abs","mean","delta","count","sqrt","max"]);
    const a=expression(d-1),b=expression(d-1);
    if(op==="max") return "max("+a+","+b+")";
    return op.length>1 ? op+"("+a+")":"("+a+" "+op+" "+b+")";
  }
  for(let i=0;i<160;i++) sources.push(source(expression(3),expression(3),expression(2),"valid(out1)"));
  const frames=Array.from({length:36},(_,i)=>({dc1: i%7?(rng(100)-50)/2:null,dc2:rng(100)-50,
    rms1:rng(100)/100,vpp1:i%5?rng(200)*.1:0,vpp2:rng(8),hz1:1000+rng(7)-3,duty1:40+rng(21)}));
  const reference=python({frames,sources});
  const operations=new Set();
  sources.forEach((s,i)=>{
    const program=compile(s);
    for(const inst of program.instructions) operations.add(inst.name);
    assert.deepEqual(Buffer.from(program.bytes),Buffer.from(reference[i][0],"base64"));
    const results=simulateModule(program,frames);
    results.forEach((row,j)=>row.forEach((x,k)=>{
      const y=reference[i][1][j][k];
      assert.ok(x===y || x!==null && y!==null && Math.abs(x-y)<=1e-11*Math.max(1, Math.abs(y)),[i,j,k,x,y].join(","));
    }));
  });
  assert.equal(operations.size,29);
});
