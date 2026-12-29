// Optional, explicitly requested ARM capture in the local R21 viewer.
// The fast UI model otherwise substitutes its own ADC, meter and renderer.
"use strict";
const fs = require("node:fs");
const path = require("node:path");
const assert = require("node:assert/strict");
const { installDpoBoard } = require("./check-plus-dpo.cjs");
const { example, readTelemetry } = require("./check-plus-module.cjs");

function acquire() {
  const p = panel, c = panel.cpu;
  const r = (o,n=4) => c.read(SYS+o,n);
  const bit = o => r(o,1);
  if (p.menu().at(-1)!==5 || r(0x27a,1) || bit(0x28) || bit(0x54f) || bit(0x652) ||
      c.read(0x430606dc) || bit(0x3c) || bit(0x588)<12 || bit(0x588)>32)
    return {error:"Закройте меню и выберите Y–T, Auto, RUN, от 5 нс/дел до 20 мс/дел."};
  if (!c.read(0x43be1000))
    return {error:"Загрузите SCOPE.MOD или включите «ACQ → Сегменты FPGA»."};
  const source = +!!bit(0x27c), falling = bit(0x27b);
  const inputs = [0,1].map(k=>{
    const s = p.inputs.src(k), scale = r(0x50+192*k);
    return { ...s, enabled:!!bit(0x3e+196*k), zero:r(0x60+192*k)|0,
      offset:bit(0x3f+196*k)===1?0:s.offset, gain:r(0x20,2)*1e6/scale };
  });
  const a = inputs[source];
  const level = ((r(0x27e,2)<<16>>16)-a.zero)*32/(a.gain*(r(0xe0+192*source)||32));
  const volts = (s,phase) => s.offset + .5*s.vpp*signalShape(s.wave,phase,s.duty/100,s.capture);
  // Locate the first edge requested on the source, independently of the
  // stock R21 meter. A fixture has ideal steps and no comparator delay.
  let edge;
  if (a.enabled && a.vpp && a.hz) {
    const after = x => falling ? volts(a,x)<=level : volts(a,x)>=level;
    let prev = after(-1/4096);
    for (let i=0; i<4096; ++i) {
      const current = after(i/4096);
      if (current && !prev) {
        let low=(i-1)/4096, high=i/4096;
        for (let j=0; j<32; ++j) {
          const mid=(high+low)*.5;
          if (after(mid)) high=mid; else low=mid;
        }
        edge = (high - a.phase/360) / a.hz;
        break;
      }
      prev = current;
    }
  }
  const lock = edge !== undefined;
  let length = 0;
  // Only the dual-channel lane unpacker and register responses are
  // synthesized. SYS+2a0 includes the pretrigger adjustment for pan.
  function virtual(k, raw, rate, n) {
    const origin = r(0x2a0);
    if (!rate || origin>=n) throw Error("Ошибочная геометрия входа R21");
    const spacing = lock ? Math.ceil(a.hz*n/rate)/a.hz : n/rate;
    const start = (lock ? edge : p.inputs.clock*.037) + k*spacing;
    for (let ch=0; ch<2; ++ch) if (inputs[ch].enabled) {
      const s = inputs[ch], data=raw(ch);
      for (let i=0; i<n; ++i) {
        const phase = ((i-origin)/rate+start)*s.hz + s.phase/360;
        const pixel = s.zero+s.gain*volts(s,phase);
        data[i] = Math.round(Math.max(0,Math.min(503,pixel))*64);
      }
    }
    length = n;
  }
  const started=performance.now();
  dpo.start({virtual, drop:[], flags:lock?"all":"none"});
  let report;
  try { p.paint(); }
  finally { report=dpo.finish(); }
  if (!report.post.completed || !length || !report.arm.decide)
    return {error:"Нет завершённого захвата ARM. Проверьте режим прибора."};
  publish(started,false);
  return {count:report.arm.decide, rate:report.pre.physical, lock, frame:c.read(0x430606d0)};
}

function addControls({status, title, present}) {
  const box = document.createElement("section");
  box.id = "plusBoard";
  box.innerHTML = '<div class="controls"><input type="file" id="modSelect" accept=".mod" hidden>' +
    '<button id="modPick">Загрузить SCOPE.MOD</button><button id="modEject">Без модуля</button>' +
    '<button id="guestRead">Кадр ARM</button><button id="guestSave" disabled>Сохранить FSE</button></div>' +
    '<output id="guestStatus" aria-live="polite"></output>';
  document.querySelector("#screen").before(box);
  const pick=byId("modPick"), file=byId("modSelect"), eject=byId("modEject"),
    run=byId("guestRead"), save=byId("guestSave"), out=byId("guestStatus");
  const name = status===1 ? title : status ? "SCOPE.MOD · E"+status : "Без модуля";
  out.textContent=name+" · «Кадр ARM» измеряет текущие виртуальные входы на основной сетке.";
  eject.disabled=!present;
  pick.onclick=()=>file.click();
  async function boot(data) {
    eject.disabled=pick.disabled=run.disabled=true;
    await applyVirtualCard(data);
    location.reload();
  }
  file.onchange=async()=>{
    const f=file.files[0];
    if (f) await boot(Array.from(new Uint8Array(await f.slice(0,613).arrayBuffer())));
  };
  eject.onclick=()=>boot(null);
  let archive;
  run.onclick=async()=>{
    if (busy || !ready || operation || queue.length) return;
    run.disabled=save.disabled=pick.disabled=eject.disabled=true;
    box.dataset.state="reading";
    out.textContent="ARM обрабатывает кадр…";
    try {
      const data=await measureVirtualBoard();
      if (data.error) throw Error(data.error);
      archive=new Uint8Array(data.archive);
      save.disabled=false;
      out.textContent=name+" · "+data.summary;
      box.dataset.state="done";
    } catch (e) {
      out.textContent=e.message;
      box.dataset.state="error";
    } finally { run.disabled=pick.disabled=false; eject.disabled=!present; }
  };
  save.onclick=()=>download(new Blob([archive],{type:"application/octet-stream"}),"R21.fse");
}

async function bind(page) {
  let moduleBytes, current;
  const { readCapture, crc32 } = await import("../web/fpga-data.mjs");
  await page.exposeFunction("applyVirtualCard", data=>{
    if (data!==null && (!Array.isArray(data) || data.length>613 ||
        data.some(n=>!Number.isInteger(n) || n<0 || n>255))) throw Error("SCOPE.MOD");
    moduleBytes=data;
  });
  await page.exposeFunction("measureVirtualBoard", async()=>{
    const worker=current;
    const result = await worker.evaluate(acquire);
    if (result.error) return result;
    const device = {async controlTransferIn(setup,size) {
      assert.equal(setup.request,0x60);
      const data=await worker.evaluate(readTelemetry,{id:setup.value,size});
      return {status:"ok",data:new DataView(Uint8Array.from(data).buffer)};
    }};
    const {buffer,h,mod,deep}=await readCapture({device},null,{deep:"available"});
    const v=new DataView(buffer);
    v.setUint32(12,1,true);
    v.setUint32(8,crc32(new Uint8Array(buffer,12)),true);
    const fields=["кадр "+result.frame, (result.rate/1e6)+" Мвыб/с",
      result.lock?"фронт":"свободный запуск", "сегментов "+result.count];
    if (h.ready) fields.push("интервалов "+h.pulses);
    if (deep) fields.push("полных сегментов "+h.captured);
    if (mod.status===1) fields.push(...mod.rows.map(row=>row.label+" "+
      (row.value===null?"—":row.value.toFixed(row.digits)+row.unit)));
    return {summary:fields.join(" · "),archive:Array.from(new Uint8Array(buffer))};
  });
  return {get moduleBytes(){return moduleBytes;}, async install(worker) {
    current=worker;
    await worker.evaluate(installDpoBoard);
    // Virtual FDSS status for the simulated ARM control endpoint only.
    const status = await worker.evaluate(()=>{
      panel.cpu.write(0x42e68d1f,5,1);
      panel.cpu.write(0x400141dc,1,1);
      return panel.cpu.read(0x43be1008);
    });
    const title = status===1 ? Buffer.from(moduleBytes).toString("ascii",16,32).split("\0")[0] : "";
    await page.addStyleTag({content:
      "#plusBoard{display:flex;align-items:center;gap:8px 18px;flex-wrap:wrap;margin:8px 0 12px}" +
      "#guestStatus{font-size:14px;color:#c5d84b} #plusBoard[data-state=error] output{color:#ffc07c}"});
    await page.evaluate(addControls,{status,title,present:!!moduleBytes});
  }};
}

async function check(page,loaded,out) {
  const {decodeArchive}=await import("../web/fpga-data.mjs");
  const setFile=async(data,n)=>{
    await page.locator("#modSelect").setInputFiles({name:"SCOPE.MOD",mimeType:"application/octet-stream",
      buffer:Buffer.from(data)});
    await loaded(n);
  };
  const measure=async()=>{
    await page.locator("#guestRead").click();
    await page.waitForFunction(()=>["done","error"].includes(document.querySelector("#plusBoard").dataset.state));
    const message = await page.locator("#guestStatus").textContent();
    assert.equal(await page.locator("#plusBoard").getAttribute("data-state"),"done",message);
    console.log("Virtual board",message);
    const [download]=await Promise.all([page.waitForEvent("download"),page.locator("#guestSave").click()]);
    const bytes=fs.readFileSync(await download.path());
    const report=decodeArchive(Uint8Array.from(bytes).buffer);
    assert.ok(report.synthetic);
    return report;
  };
  const buf=example("glitch");
  await setFile(buf,3);
  assert.match(await page.locator("#guestStatus").textContent(),/GLITCH WATCH/);
  const worker=page.workers().at(-1);
  await worker.evaluate(()=>{
    applySettings(panel,{channels:[
      {route:"ext",wave:1,hz:100000,vpp:.5,offset:0,duty:40,phase:0},
      {route:"ext",wave:0,hz:100000,vpp:.25,offset:0,duty:50,phase:90}
    ],cutoff:100000,filterType:"rc",q:1});
    panel.paint();
  });
  const {mod,h,deep,traces}=await measure();
  assert.ok(deep && traces.every(t=>t.full.channels[0].length===h.samples));
  assert.equal(mod.status,1);
  assert.equal(mod.updates,1);
  assert.equal(mod.frame,h.frame);
  assert.ok(h.ready && h.pulses>0 && h.accepted);
  assert.ok(Math.abs(mod.rows[2].value-4000)<1e9/h.rate);
  await page.locator("#screen").screenshot({path:path.join(out,"viewer-module.png")});
  assert.equal((await measure()).mod.updates,2);
  await page.locator("#reset").click();
  await loaded(4);
  assert.match(await page.locator("#guestStatus").textContent(),/GLITCH WATCH/);
  buf[99]^=1;
  await setFile(buf,5);
  assert.match(await page.locator("#guestStatus").textContent(),/E5/);
  await page.locator("#modEject").click();
  await loaded(6);
  assert.match(await page.locator("#guestStatus").textContent(),/Без модуля/);
  console.log("PASS virtual card insert, two ARM frames, synthetic FSE, reboot, CRC and removal");
}

module.exports={bind,check};
