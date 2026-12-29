// Isolated Edge, offline HTML and a fake WebUSB interface. The fake
// accepts only probes and a deliberately enabled read of the ARM packet.
import assert from "node:assert/strict";
import { mkdir, readFile } from "node:fs/promises";
import { inflateSync } from "node:zlib";
import { fileURLToPath } from "node:url";
import { chromium } from "../local/tools/simulator/playwright-core/index.mjs";
import { decodeArchive } from "../web/fpga-data.mjs";
import { deepExample } from "../web/fpga-deep-demo.mjs";
import { eventExample } from "../web/fpga-demo.mjs";
import { stepExample } from "../web/fpga-step-demo.mjs";
import { preparePulseRecord, recordPwmCsv, recordWaveCsv } from "../web/pulse-record.mjs";
import { stepWave } from "./fpga-step-fixture.mjs";

const local = file => new URL("../" + file, import.meta.url);
const img = file => fileURLToPath(local("build/t10/studio/" + file));
const html = local(process.argv.includes("--audit") ? "build/audit/step-studio.html" : "build/plus/DPOS350P_Studio.html");
const raw = encoded => inflateSync(Buffer.from(encoded, "base64"));
const frame = decodeArchive(Uint8Array.from(raw(deepExample)).buffer);
const first = preparePulseRecord(frame, frame.traces[0]);
await mkdir(img(""), { recursive: true });

function fakeUsb(base64) {
  const usb = new EventTarget();
  const packet = Uint8Array.from(atob(base64), x=>x.charCodeAt(0));
  window.readFrame = false;
  window.testLog = [];
  const alt = { alternateSetting:0, interfaceClass:255, interfaceSubclass:70, interfaceProtocol:1,
    endpoints:[{ type:"bulk", direction:"in", endpointNumber:1 }] };
  const config = { configurationValue:1, interfaces:[{ interfaceNumber:0, alternate:alt, alternates:[alt] }] };
  const device = {
    vendorId:0x1209, productId:1, configurations:[config], configuration:config,
    async open() { this.opened = true; },
    async close() { this.opened = false; testLog.push("close"); },
    async claimInterface(n) { if (n !== 0) throw Error("wrong interface"); },
    async controlTransferIn({request,value}, length) {
      testLog.push(request);
      const data = new DataView(new ArrayBuffer(length));
      if (request === 0x40) {
        data.setUint32(0,0x46445353); data.setUint8(4,4); data.setUint8(5,1);
        data.setUint16(6,1022,true); data.setUint16(8,600,true); data.setUint16(10,4096,true);
        data.setUint32(12,1022*600*2,true);
      } else if (request === 0x50) data.setUint32(0,0x37425044,true);
      else if (request === 0x5c) {
        data.setUint32(0,0x44504338); data.setUint16(4,2500,true); data.setUint16(6,5000,true);
      } else if (request === 0x60 && window.readFrame) {
        testLog.push(value);
        const out = new Uint8Array(data.buffer);
        if (value >= 512) {
          const begin = 1056 + 8*1072 + (value-512)*4080;
          const payload = packet.subarray(begin, begin + 4080);
          data.setUint32(0,0x44424331);
          out.set(packet.subarray(164,172),4);
          data.setUint16(12,value,true);
          data.setUint16(14,payload.length/2,true);
          out.set(payload,16);
        } else {
          const begin = value===3?160:value===2?16:1056+(value-256)*1072;
          out.set(packet.subarray(begin,begin+length));
        }
      } else throw Error("Unexpected request " + request);
      return { status:"ok", data };
    },
    async controlTransferOut() { testLog.push("write"); throw Error("No writes allowed"); },
    async transferIn() { testLog.push("bulk"); throw Error("No screen transfer allowed"); }
  };
  usb.requestDevice = async () => { testLog.push("request"); return device; };
  Object.defineProperty(navigator, "usb", { value:usb });
}

const browser = await chromium.launch({
  executablePath:fileURLToPath(local("local/tools/simulator/edge/msedge.exe")),
  headless:true, args:["--disable-background-networking","--no-first-run"]
});
try {
  const page = await browser.newPage({ viewport:{ width:1280, height:820 } });
  page.setDefaultTimeout(7500);
  const errors = [];
  page.on("pageerror", e => { errors.push(e.message.slice(0,200)); console.error(e.message.slice(0,200)); });
  await page.route(/^https?:/, r => { errors.push(r.request().url()); return r.abort(); });
  await page.addInitScript(fakeUsb,raw(stepExample).toString("base64"));
  await page.goto(html.href);
  const click = id => page.locator("#"+id).click();
  const text = id => page.locator("#"+id).textContent();
  const select = (id,v) => page.selectOption("#"+id,String(v));
  const val = id => page.inputValue("#"+id);
  const log = () => page.evaluate(() => window.testLog);
  const upload = (name,buffer) => page.setInputFiles("#eventFile",{name,mimeType:"application/octet-stream",buffer});
  const ready = async () => {
    await page.waitForSelector("#pulsePanel:visible #pulseExport:enabled");
    await page.waitForFunction(()=>document.getElementById("pulseIndex").textContent.includes("/"));
  };
  const download = async id => {
    const [file] = await Promise.all([page.waitForEvent("download"),click(id)]);
    const name = file.suggestedFilename(), body = await readFile(await file.path(),"utf8");
    await file.delete(); return {name,body};
  };
  const layout = async (label, widths) => {
    for(const width of widths) {
      await page.setViewportSize({width,height:width<881?860:760});
      await page.evaluate(() => new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r()))));
      const [over,clipped] = await page.locator("#pulsePanel").evaluate(p=>[
        Math.max(document.body.scrollWidth-innerWidth,p.scrollWidth-p.clientWidth),
        [...p.querySelectorAll("button,select,.row,#pulseDelta,#pulseCursor,#pulseBank")].filter(
          b=>b.offsetWidth && b.scrollWidth>b.clientWidth+1).map(b=>b.id || b.textContent)
      ]);
      if([320,390,1280].includes(width))
        await page.screenshot({path:img("step-pwm-"+label+"-"+width+".png"),fullPage:true});
      assert.ok(over<=1,"overflow at "+width+" by "+over);
      assert.deepEqual(clipped,[],label+" clipped at "+width+" "+JSON.stringify(clipped));
    }
  };

  // Keep the series, its current entry, timing basis, span and cursor.
  await click("pulseTab"); await select("pulseCount",4);
  await page.fill("#pulseHz","123"); await click("pulseRun"); await ready();
  await select("pulseRecord",2); await select("pulseEdge","falling"); await select("pulseSpan",2);
  await page.locator("#pulsePlot").press("End");
  await page.waitForFunction(()=>document.querySelector("#pulseIndex").textContent==="2560 / 4096");
  const series = await download("pulseExport"), wave = await download("pulseWave");
  await click("eventTab"); await page.waitForSelector("#eventPwm:enabled");
  await page.locator("#bankBar button").nth(0).click();
  await click("eventPwm"); await ready();
  assert.match(await text("pulseOrigin"),/ДЕМО.*FSE2/);
  assert.match(await text("pulseSegment"),/Кадр 127.*Сегмент 1/);
  assert.match(await text("pulseDetail"),/Принят.*ARM/);
  assert.match(await text("pulseCh1"),/26\.67 %/);
  assert.match(await text("pulsePhase"),/-12\.00°/);
  assert.match(await text("pulseDelay"),/8\.42 нс/);
  assert.equal(await val("pulseEdge"),"auto"); assert.equal(await val("pulseSpan"),"0");
  assert.ok(await page.isHidden("#pulseInput")); assert.ok(await page.isHidden("#pulseRun"));
  assert.equal(await text("pulseSwitch"),"К серии");
  const measures = await download("pulseExport"), saved = await download("pulseWave");
  assert.ok(measures.body===recordPwmCsv(first)); assert.ok(saved.body===recordWaveCsv(first));
  assert.match(saved.name,/DEMO_PWM_FSE2_frame_127_segment_1_wave\.csv$/);
  const sweep = page.locator("#pulseThresholds summary");
  assert.equal(await text("pulseThresholdRows"), "");
  await sweep.click();
  await page.waitForFunction(()=>document.querySelectorAll("#pulseThresholdRows table").length===2);
  assert.match(await text("pulseThresholdRows"), /CH1 ↑.*40%.*50%.*26\.667 %.*60%.*CH2 ↑/);
  assert.ok(measures.body===(await download("pulseExport")).body);
  assert.deepEqual(await log(), []);
  await select("pulseEdge","falling");
  assert.match(await text("pulseThresholdRows"), /CH1 ↓.*CH2 ↓/);
  await select("pulseEdge","auto");
  await layout("pair",[320,360,390,480,640,680,720,880,881,960,1024,1280,1440]);
  await select("pulseEdge","rising"); await select("pulseSpan","1");
  await click("pulseSwitch"); await ready();
  assert.equal(await val("pulseRecord"),"2"); assert.equal(await val("pulseHz"),"123");
  assert.equal(await val("pulseEdge"),"falling"); assert.equal(await val("pulseSpan"),"2");
  await page.waitForFunction(()=>document.querySelector("#pulseIndex").textContent==="2560 / 4096");
  assert.ok(series.body===(await download("pulseExport")).body);
  assert.ok(wave.body===(await download("pulseWave")).body);
  assert.equal(await text("pulseSwitch"),"К сегменту");
  await click("pulseSwitch"); await ready();
  assert.equal(await val("pulseEdge"),"rising"); assert.equal(await val("pulseSpan"),"1");
  assert.deepEqual(await log(),[]);

  // The fake link is connected on purpose while a stored record is
  // showing. Even a synthetic click on the hidden button must not arm it.
  await click("connect"); await page.waitForSelector("#connect.connected:enabled");
  const probes = await log();
  assert.deepEqual(probes,["request",0x40,0x50,0x5c]); // FDSS, DPB7 and capabilities
  await page.dispatchEvent("#pulseRun","click");
  await click("pulseSwitch"); await ready();
  assert.ok(series.body===(await download("pulseExport")).body);
  await click("eventTab"); await click("eventSaved"); await click("eventPwm"); await ready();
  assert.match(await text("pulseDetail"),/минимум/);
  assert.match((await download("pulseExport")).name,/_saved\.csv/);
  await click("eventTab"); await click("eventDepth"); await select("depthSegment",3);
  await click("depthPwm"); await ready();
  assert.ok(await page.isHidden("#depthDialog"));
  assert.match(await text("pulseSegment"),/Сегмент 4/);
  assert.match(await text("pulseDetail"),/Без триггера/);
  assert.match(await text("pulseCh1"),/23\.89 %/);
  await click("eventTab"); await page.locator("#bankBar button").nth(7).click(); await click("eventPwm"); await ready();
  assert.match(await text("pulseQuality"),/перегрузка/);
  assert.ok(await page.isHidden("#pulseThresholds"));
  assert.equal(await text("pulseThresholdRows"), "");
  assert.ok(await page.isDisabled("#pulseSpan"));
  assert.equal(await text("pulsePhase"),"—");
  assert.deepEqual(await log(),probes);
  await click("connect"); await page.waitForSelector("#connect:enabled:not(.connected)");

  await click("eventTab");
  await upload("record-a.fse",raw(deepExample));
  await page.waitForFunction(()=>document.querySelector("#eventOrigin").textContent.includes("record-a.fse"));
  await click("eventPwm"); await ready();
  assert.match(await text("pulseDetail"),/record-a\.fse/);
  await click("eventTab"); await click("eventDepth"); await click("depthPwm"); await ready();
  assert.match(await text("pulseDetail"),/record-a\.fse/);
  await click("eventTab");
  await upload("preview.fse",raw(eventExample));
  await page.waitForFunction(()=>document.querySelector("#eventOrigin").textContent.includes("preview.fse"));
  assert.ok(await page.isDisabled("#eventPwm"));
  for (const [options,reason] of [[{factor:40},/без растяжения/],[{partial:true},/полная запись Roll/]]) {
    await upload("bad-grid.wav",stepWave(options));
    await page.waitForSelector("#depthDialog:visible");
    assert.ok(await page.isDisabled("#depthPwm")); assert.match(await text("depthNote"),reason);
    await click("depthClose");
  }
  for(const channel of [0,1]) {
    const name = "signal-"+"x".repeat(90)+".wav";
    await upload(name,stepWave({channel,legacy:!channel,sample:i=>i%64<16?16000:8000}));
    await page.waitForSelector("#depthPwm:enabled:visible"); await click("depthPwm"); await ready();
    assert.match(await text("pulseOrigin"),channel?/DSW1/:/WAV/);
    assert.match(await text("pulseDetail"),channel?/Обе CRC верны/:/Без CRC/);
    assert.ok(await page.isHidden("#pulseReadings .ch"+(2-channel)));
    assert.ok(await page.isHidden("#pulsePhase"));
    assert.match(await text("pulseCh"+(channel+1)),/25\.00 %/);
    assert.equal(await page.locator("#pulseThresholdRows table").count(), 1);
    assert.match(await text("pulseThresholdRows"), new RegExp("CH"+(channel+1)+" ↑.*25\\.000 %"));
    assert.match(await text("pulseHint"),/два активных входа/);
    assert.doesNotMatch(await text("pulseQuality"),/undefined|NaN|отличается/);
    const raw = await download("pulseWave");
    assert.equal(raw.body.trim().split("\r\n").length,1025);
    await layout("ch"+(channel+1),[320,390,720,881,1280]);
    if(!channel) await click("eventTab");
  }
  await click("pulseSwitch"); await ready();
  assert.ok(series.body===(await download("pulseExport")).body);
  await click("pulseSwitch"); await ready();
  assert.match(await text("pulseOrigin"),/DSW1/);
  assert.deepEqual(await log(),[...probes,"close"]);

  // The second run connects while a demo has already been measured.
  // Read an actual synthetic EP0 frame once, then forbid any more reads.
  await page.reload(); await click("pulseTab"); await click("pulseRun"); await ready();
  const prior = await download("pulseExport");
  await click("eventTab"); await click("connect");
  await page.waitForSelector("#connect.connected:enabled");
  await page.evaluate(()=>{window.readFrame=true;});
  await click("eventFull");
  await page.waitForFunction(()=>document.querySelector("#eventOrigin").textContent==="USB");
  await page.evaluate(()=>{window.readFrame=false;});
  const frameLog = await log();
  const blocks = [3,2,...Array.from({length:8},(_,i)=>256+i),...Array.from({length:38},(_,i)=>512+i)];
  assert.deepEqual(frameLog,[...probes,...blocks.flatMap(v=>[0x60,v])]);
  await select("depthSegment",0);
  await click("depthPwm"); await ready();
  assert.match(await text("pulseDetail"),/USB/);
  assert.match(await text("pulseSegment"),/Кадр 535.*Сегмент 1/);
  const current = await download("pulseWave");
  await click("eventTab");
  await page.locator("#bankBar button").nth(0).click();
  await click("eventPwm"); await ready();
  assert.equal(await text("pulseOrigin"),"FSE2");
  assert.match(await text("pulseDetail"),/USB/);
  assert.match(await text("pulseSegment"),/Кадр 535.*Сегмент 1/);
  assert.match(await text("pulseCh1"),/50\.00 %/);
  assert.ok(current.body===(await download("pulseWave")).body);
  await layout("usb",[320,1280]);
  await click("pulseSwitch"); await ready();
  assert.ok(prior.body===(await download("pulseExport")).body);
  assert.deepEqual(await log(),frameLog);
  await click("connect"); await page.waitForSelector("#connect:enabled:not(.connected)");
  assert.deepEqual(errors,[]);
  console.log("Saved PWM UI passed, preserved prior series, 13 widths and no extra acquisition commands");
} finally { await browser.close(); }
