// Packaged Studio, file protocol, isolated Edge and real guest packets.
// The entire page has a simulated USB object. Never open a host device.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdir, readFile } from "node:fs/promises";
import { inflateSync } from "node:zlib";
import { fileURLToPath } from "node:url";
import { chromium } from "../local/tools/simulator/playwright-core/index.mjs";
import { sineExample } from "../web/fpga-sine-demo.mjs";
import { deepExample } from "../web/fpga-deep-demo.mjs";
import { logicExamples } from "../web/fpga-logic-demo.mjs";
import { crc32, decodeArchive } from "../web/fpga-data.mjs";

const demo = inflateSync(Buffer.from(deepExample,"base64"));
const local = file=>new URL("../"+file,import.meta.url);
const path = file=>fileURLToPath(local("build/t10/studio/"+file));
await mkdir(path(""),{recursive:true});
function fixture(encoded) {
  const view = Uint8Array.from(atob(encoded), c=>c.charCodeAt(0));
  const usb = new EventTarget();
  const status = window.state = {reads:[],busy:0,overlap:0,old:false,blocked:false,closed:0,traffic:[]};
  const alt = {alternateSetting:0, interfaceClass:255,interfaceSubclass:70,interfaceProtocol:1,
    endpoints:[{type:"bulk", direction:"in", endpointNumber:1}]};
  const config={configurationValue:1,interfaces:[{interfaceNumber:0,alternate:alt,alternates:[alt]}]};
  const device={
    vendorId:0x1209,productId:1,configurations:[config],configuration:config,
    async open(){this.opened=true;},
    async close(){this.opened=false; status.closed++; if(status.busy) status.overlap++;},
    async claimInterface(n){if(n!==0) throw Error("wrong interface");},
    async controlTransferIn({request,value,index,requestType,recipient},length) {
      if(!this.opened || index || requestType!=="vendor" || recipient!=="interface") throw Error("wrong setup");
      status.traffic.push(request);
      const data=new DataView(new ArrayBuffer(length));
      if(request===0x40) {
        data.setUint32(0,0x46445353); data.setUint8(4,4); data.setUint8(5,1);
        data.setUint16(6,1022,true); data.setUint16(8,600,true); data.setUint16(10,4096,true);
        data.setUint32(12,1022*600*2,true);
      } else if(request===0x50) data.setUint32(0,0x37425044,true);
      else if(request===0x5c) {
        data.setUint32(0,0x44504338); data.setUint16(4,2500,true); data.setUint16(6,5000,true);
      } else if(request===0x60) {
        if(status.old) return {status:"stall"};
        if(status.busy++) status.overlap++;
        status.reads.push(value);
        if(status.blocked) await new Promise(resolve=>setTimeout(resolve,200));
        status.busy--;
        if(value===5 && length===80) {
          data.setUint32(0,0x44484333);
          data.setUint32(12,5,true);
          data.setUint32(32,7,true);
          data.setUint32(36,9,true);
          data.setUint32(40,23,true);
          data.setUint32(44,7,true);
          data.setUint32(52,2,true);
          data.setUint32(56,94973751,true);
          data.setUint32(64,7,true);
          data.setUint32(68,4,true);
          data.setUint32(72,3,true);
          data.setUint32(76,0x4004,true);
          return {status:"ok",data};
        }
        if(value>=512) {
          if(length!==4096 || value>534) throw Error("wrong block");
          const h=new DataView(view.buffer,160,896);
          const start=1056+25*1072+(value-512)*4080;
          const end=Math.min(start+4080,view.length);
          data.setUint32(0,0x44424331);
          data.setUint32(4,h.getUint32(4));
          data.setUint32(8,h.getUint32(8));
          data.setUint16(12,value,true);
          data.setUint16(14,(end-start)/2,true);
          new Uint8Array(data.buffer,16).set(view.subarray(start,end));
          return {status:"ok",data};
        }
        const start=value===2?16:value===3?160:1056+(value===4?24:value-256)*1072;
        return {status:"ok",data:new DataView(view.buffer,start,length)};
      } else throw Error("Unexpected request "+request);
      return {status:"ok",data};
    }
  };
  usb.requestDevice=async()=>device;
  Object.defineProperty(navigator,"usb",{value:usb});
}

const browser=await chromium.launch({
  executablePath:fileURLToPath(local("local/tools/simulator/edge/msedge.exe")),
  headless:true,args:["--disable-background-networking","--no-first-run"]
});
try {
  const page=await browser.newPage({viewport:{width:1280,height:820}});
  const errors=[];
  page.setDefaultTimeout(7500);
  page.on("pageerror", e=>errors.push(e.message.slice(0,250)));
  await page.route(/^https?:/, route=>{errors.push(route.request().url());return route.abort();});
  await page.addInitScript(fixture,demo.toString("base64"));
  await page.goto(local("build/plus/DPOS350P_Studio.html").href);
  const click=id=>page.locator("#"+id).click();
  const text=id=>page.locator("#"+id).textContent();
  const saving=async id=>{
    const [download]=await Promise.all([page.waitForEvent("download"),click(id)]);
    const name=download.suggestedFilename();
    await download.saveAs(path(name));
    return name;
  };
  const sync=()=>page.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
  await click("eventTab");
  await page.waitForSelector("#bankBar button[data-state='hit']");
  assert.equal(await page.locator("#bankBar button").count(),24);
  assert.match(await text("eventSelection"),/4$/);
  assert.match(await text("bankDetails"),/25\.263/);
  assert.match(await text("eventOrigin"),/ARM/);
  assert.match(await text("eventQuality"),/проверены по Q6/);
  assert.match(await text("eventAlign"),/21/);
  assert.equal(await text("modName"),"GLITCH WATCH");
  await click("modEdit");
  assert.match(await text("replayTitle"),/Демо.*127.*S1.*952/);
  assert.match(await text("replayNote"),/Совпало 4 из 4/);
  assert.match(await text("replayRows"),/25\.26316/);
  for(const [width,height] of [[1280,820],[320,760]]) {
    await page.setViewportSize({width,height});
    await page.locator("#modReplay").scrollIntoViewIfNeeded();
    await sync();
    assert.ok(await page.locator("#modDialog").evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    await page.screenshot({path:path("module-replay-"+width+".png")});
  }
  await page.setViewportSize({width:1280,height:820});
  await page.selectOption("#modTemplate","ripple");
  assert.match(await text("replayRows"),/1549\.37/);
  assert.doesNotMatch(await text("replayRows"),/В записи/);
  await page.selectOption("#modTemplate","gain");
  assert.match(await text("replayNote"),/vpp1.*vpp2/);
  await page.selectOption("#modTemplate","glitch");
  const openReplay=buffer=>page.setInputFiles("#replayFile",
    {name:"test.fse",mimeType:"application/octet-stream",buffer});
  const badLabel=Buffer.from(demo);
  badLabel[56]=badLabel[56]===88?89:88;
  badLabel.writeUInt32LE(crc32(badLabel.subarray(12)),8);
  await openReplay(badLabel);
  await page.waitForFunction(()=>document.querySelector("#replayNote").textContent.includes("Расхождение DME1"));
  assert.equal(await text("replayRows"),"");
  assert.ok(!await page.isDisabled("#modBuild"));
  await click("replayCurrent");
  assert.match(await text("replayNote"),/Совпало 4 из 4/);
  const bad=Buffer.from(demo);
  bad[bad.length-1]^=1;
  await openReplay(bad);
  await page.waitForFunction(()=>document.querySelector("#replayNote").classList.contains("bad"));
  assert.equal(await text("replayRows"),"");
  assert.ok(!await page.isDisabled("#modBuild"));
  await click("replayCurrent");
  assert.match(await text("replayNote"),/Совпало 4 из 4/);
  await openReplay(demo);
  await page.waitForFunction(()=>!document.querySelector("#replayCurrent").hidden);
  assert.match(await text("replayNote"),/Совпало 4 из 4/);
  assert.equal((await page.evaluate(()=>state.traffic)).length,0);
  await click("modClose");
  assert.match(await text("eventSelection"),/4$/);
  for (const [width,height] of [[1280,820],[1024,600],[881,680],[390,844],[320,680],[1440,900]]) {
    await page.setViewportSize({width,height});
    await sync();
    const [overflow,clipped] = await page.evaluate(()=>[document.body.scrollWidth-innerWidth,
      [...document.querySelectorAll("button")].filter(b=>b.offsetWidth && b.scrollWidth>b.clientWidth+1)
        .map(b=>b.textContent)]);
    assert.ok(overflow<=0,"Overflow at "+width+" by "+overflow);
    assert.deepEqual(clipped,[],"Clipping at "+width);
    await page.screenshot({path:path("fpga-"+width+".png"),fullPage:true});
  }
  await click("eventLogic");
  await page.waitForSelector("#logicRows button");
  assert.equal(await page.inputValue("#logicSource"),"demo");
  assert.match(await text("logicOrigin"),/ДЕМО.*481/);
  assert.match(await text("logicLabel"),/0x44.*D/);
  assert.equal(await text("logicCount"),"1 из 29");
  await click("logicForward");
  assert.equal(await text("logicCount"),"6 из 29");
  await click("logicBack");
  await click("logicNext");
  assert.match(await text("logicLabel"),/0x50.*P/);
  await page.focus("#logicPlot");
  await page.keyboard.press("ArrowUp");
  await page.keyboard.press("Home");
  await sync();
  assert.equal(await text("logicCount"),"1 из 29");
  await click("logicZoom");
  await sync();
  await page.keyboard.press("Tab");
  await page.focus("#logicPlot");
  await page.keyboard.press("End");
  await sync();
  assert.match(await text("logicPoint"),/23752 из 23752/);
  await click("logicZoom");
  await page.selectOption("#logicData","1");
  await page.selectOption("#logicParity","even");
  await page.selectOption("#logicStop","2");
  await click("logicInvert");
  await page.selectOption("#logicFilter","issues");
  assert.equal(await text("logicCount"),"1 из 1");
  assert.match(await text("logicLabel"),/Сегмент 4.*0x33.*Чётность/);
  await page.fill("#logicBaud","3000000");
  assert.match(await text("logicError"),/8 отсчётов/);
  assert.ok(await page.isDisabled("#logicCsv"));
  await page.fill("#logicBaud","115200");
  await page.selectOption("#logicProtocol","i2c");
  await page.waitForFunction(()=>document.querySelector("#logicOrigin").textContent.includes("491"));
  await click("logicLevels");
  await page.fill("#logicLevel1","1,5");
  await page.fill("#logicBand","100");
  assert.match(await text("logicStats"),/1.5 В ±100 мВ/);
  await page.fill("#logicLevel2","999");
  assert.ok(await page.isVisible("#logicError"));
  await click("logicReset");
  await click("logicLevels");
  await page.fill("#logicFind","0x287");
  assert.equal(await text("logicCount"),"1 из 4");
  await page.selectOption("#logicFilter","address");
  await click("logicNext");
  assert.match(await text("logicLabel"),/Адрес 10 0x287 R/);
  const frames=(await readFile(path(await saving("logicCsv")),"utf8")).trim().split(/\r?\n/);
  assert.equal(frames.length,3);
  assert.match(frames.at(-1),/0xF5,647,R,1/);
  assert.deepEqual(await readFile(path(await saving("logicFile"))),inflateSync(Buffer.from(logicExamples.i2c,"base64")));
  await page.fill("#logicFind","z");
  assert.equal(await page.getAttribute("#logicFind","aria-invalid"),"true");
  assert.ok(await page.isDisabled("#logicCsv"));
  await page.fill("#logicFind","");
  await page.selectOption("#logicFilter","all");
  await page.locator("#logicRows button").nth(1).click();
  assert.match(await text("logicLabel"),/Адрес 7 0x68 W/);
  for(const bus of ["i2c","spi","uart"]) {
    if(bus!=="i2c") {
      await page.selectOption("#logicProtocol",bus);
      await page.waitForFunction(frame=>document.querySelector("#logicOrigin").textContent.includes(frame),bus==="spi"?"501":"481");
    }
    if(bus==="spi") {
      assert.match(await text("logicHint"),/Без CS/);
      assert.match(await text("logicLabel"),/0x4D/);
      await page.selectOption("#logicOrder","LSB");
      assert.match(await text("logicLabel"),/0xB2/);
      await page.selectOption("#logicOrder","MSB");
      await page.fill("#logicSpiBits","32");
      assert.match(await text("logicLabel"),/0x4D4F5349/);
    }
    for (const width of [1280,1024,810,620,581,390,320,1440]) {
      await page.setViewportSize({width,height:820});
      await sync();
      const [overflow,clipped]=await page.locator("#logicDialog").evaluate(d=>[d.scrollWidth-d.clientWidth,
        [...d.querySelectorAll("button,select,.logicRow span")].filter(b=>b.offsetWidth && b.scrollWidth>b.clientWidth+1)
           .map(b=>b.textContent)]);
      assert.ok(overflow<=1,bus+" overflow at "+width+" by "+overflow);
      assert.deepEqual(clipped,[],bus+" clipped at "+width);
      if(width===1280 || width===320) await page.screenshot({path:path("logic-"+bus+"-"+width+".png")});
    }
  }
  await page.keyboard.press("Escape");
  assert.ok(!await page.isVisible("#logicDialog"));
  await click("eventLanes");
  assert.match(await text("laneError"),/синус/);
  assert.ok(await page.isDisabled("#laneCsv"));
  assert.ok(await page.isDisabled("#laneHealth"));
  await page.selectOption("#laneSource","sine");
  await page.waitForSelector("#laneRows tr");
  assert.match(await text("laneOrigin"),/ДЕМО/);
  assert.equal(await page.locator("#laneRows tr").count(),8);
  assert.equal(await page.locator("#laneImages li").count(),4);
  assert.match(await text("laneStats"),/37,191002 МГц/);
  for (const [width,height] of [[1280,820],[1024,600],[768,720],[580,690],[390,844],[320,680],[1440,900]]) {
    await page.setViewportSize({width,height});
    await sync();
    const [overflow,clipped] = await page.evaluate(()=>{
      const el=document.getElementById("laneDialog");
      return [el.scrollWidth-el.clientWidth,[...el.querySelectorAll("button, select, td, th, li, dd")]
        .filter(b=>b.scrollWidth>b.clientWidth+1).map(b=>b.textContent)];
    });
    assert.ok(overflow<=1,"Lane overflow at "+width+" by "+overflow);
    assert.deepEqual(clipped,[],"Lane clipping at "+width);
    await page.screenshot({path:path("lanes-"+width+".png")});
    if (width<=580) {
      await click("laneDetails");
      assert.equal(await page.locator("#laneRows tr:first-child td:visible").count(),3);
      assert.ok(await page.locator("#laneRows tr:first-child td:last-child").isVisible());
      await click("laneDetails");
    }
  }
  await page.fill("#laneFreq","42e6");
  assert.ok(await page.isDisabled("#laneCsv"));
  await page.fill("#laneFreq","37,191e6");
  await page.selectOption("#laneSegment","6");
  assert.match(await text("laneStats"),/задана37,191 МГц/);
  const lanes=(await readFile(path(await saving("laneCsv")),"utf8")).trim().split(/\r?\n/);
  assert.equal(lanes.length,9);
  assert.match(lanes[1],/^1,\d+,7,1,950000000,37191000,0,9504,0,5,/);
  const rawSine=await saving("laneSave");
  assert.deepEqual(await readFile(path(rawSine)),inflateSync(Buffer.from(sineExample,"base64")));
  await click("laneAuto");
  assert.match(await text("laneStats"),/авто/);
  await click("laneClose");
  assert.match(await text("eventSelection"),/4$/);
  await click("eventMask");
  await sync();
  assert.match(await text("maskStats"),/В допуске145Вне допуска1Без оценки0/);
  assert.match(await text("maskPick"),/Сегмент 4 · Импульс 5 · 25,263 нс/);
  assert.match(await text("maskCursor"),/№ 609/);
  assert.equal(await page.inputValue("#maskPulse"),"4");
  for (const [width,height] of [[1280,820],[1024,600],[768,720],[580,690],[390,844],[320,680],[1440,900]]) {
    await page.setViewportSize({width,height});
    await sync();
    const [overflow,clipped] = await page.evaluate(()=>{
      const el=document.getElementById("maskDialog");
      return [el.scrollWidth-el.clientWidth,[...el.querySelectorAll("button, select, dd")]
        .filter(b=>b.scrollWidth>b.clientWidth+1).map(b=>b.textContent)];
    });
    assert.ok(overflow<=1,"Mask overflow at "+width+" by "+overflow);
    assert.deepEqual(clipped,[],"Mask clipping at "+width);
    await page.screenshot({path:path("mask-"+width+".png")});
  }
  await page.focus("#maskPlot");
  await page.keyboard.press("Home");
  await sync();
  assert.match(await text("maskCursor"),/№ 589/);
  const maskCsv=(await readFile(path(await saving("maskCsv")),"utf8")).trim().split(/\r?\n/);
  assert.equal(maskCsv.length,150);
  assert.equal(maskCsv.filter(row=>row.includes(",fail,")).length,1);
  await page.selectOption("#maskFilter","pass");
  await click("maskNext");
  await click("maskPrev");
  await click("maskPeak");
  assert.match(await text("maskPick"),/Сегмент 4 · Импульс 5/);
  await page.selectOption("#maskChannels","2");
  assert.match(await text("maskStats"),/В допуске146Вне допуска0/);
  await page.fill("#maskTime","-1");
  assert.equal(await page.getAttribute("#maskTime","aria-invalid"),"true");
  assert.ok(await page.isDisabled("#maskCsv"));
  await page.fill("#maskTime","1,5");
  assert.equal(await page.getAttribute("#maskTime","aria-invalid"),"false");
  assert.ok(await page.isEnabled("#maskCsv"));
  await page.fill("#maskPulse","90");
  assert.match(await text("maskError"),/номер импульса/);
  await click("maskAuto");
  await page.selectOption("#maskSign","0");
  assert.match(await text("maskPick"),/Сегмент 4 · Импульс 6/);
  await page.setInputFiles("#maskFile",path(rawSine));
  await page.waitForFunction(()=>document.getElementById("maskReference").textContent.includes(".fse"));
  assert.ok(await page.isEnabled("#maskLocal"));
  await click("maskLocal");
  await page.setInputFiles("#maskFile",{name:"damaged.fse",mimeType:"application/octet-stream",buffer:demo.subarray(0,49)});
  await page.waitForSelector("#maskError:visible");
  assert.match(await text("maskError"),/без изменений/);
  await click("maskClose");
  assert.match(await text("eventSelection"),/4$/);
  assert.equal((await page.evaluate(()=>state.traffic)).length,0);
  await click("eventDepth");
  await sync();
  assert.match(await text("depthStats"),/147/);
  assert.match(await text("depthStats"),/25\.263/);
  assert.match(await text("depthLabel"),/25\.263/);
  assert.equal(await page.inputValue("#depthMetric"),"high");
  assert.equal(await page.inputValue("#depthCh"),"0");
  for (const [width,height] of [[1280,820],[1024,600],[390,844],[320,680],[1440,900]]) {
    await page.setViewportSize({width,height});
    await sync();
    const [overflow,clipped] = await page.evaluate(()=>{
      const el=document.getElementById("depthDialog");
      return [el.scrollWidth-el.clientWidth,[...el.querySelectorAll("button, select")]
        .filter(b=>b.scrollWidth>b.clientWidth+1).map(b=>b.textContent)];
    });
    assert.ok(overflow<=1,"Depth overflow at "+width+" by "+overflow);
    assert.deepEqual(clipped,[],"Depth clipping at "+width);
    await page.screenshot({path:path("depth-"+width+".png")});
  }
  await click("depthMin");
  await sync();
  assert.equal(await page.inputValue("#depthSegment"),"3");
  assert.match(await text("depthLabel"),/25\.263/);
  assert.equal(await page.getAttribute("#depthZoom","aria-pressed"),"true");
  await page.screenshot({path:path("depth-min.png")});
  await click("depthZoom");
  await page.focus("#depthPlot");
  await page.keyboard.press("End");
  await sync();
  assert.match(await text("depthPoint"),/952 из 952/);
  const raw=(await readFile(path(await saving("depthWave")),"utf8")).trim().split(/\r?\n/);
  assert.equal(raw.length,953);
  assert.match(raw[0],/time_from_bank_start_ns/);
  assert.equal(raw.at(-1).split(",")[6],"951");
  const measured=(await readFile(path(await saving("depthCsv")),"utf8")).trim().split(/\r?\n/);
  assert.equal(measured.length,148);
  await page.selectOption("#depthMetric","delayRise");
  assert.match(await text("depthStats"),/8\.421/);
  await page.selectOption("#depthCh","1");
  assert.match(await text("depthStats"),/-8\.421/);
  await page.selectOption("#depthSegment","7");
  assert.match(await text("depthInfo"),/Пропущено/);
  assert.ok(await page.isDisabled("#depthCsv"));
  await page.selectOption("#depthSegment","saved");
  assert.equal(await page.inputValue("#depthSet"),"one");
  await page.selectOption("#depthCh","0");
  await page.selectOption("#depthSet","all");
  await page.selectOption("#depthMetric","stepFall");
  await page.locator("#depthBars button:enabled").first().click();
  assert.match(await text("depthLabel"),/-42\.105/);
  await click("depthNext");
  await click("depthPrev");
  await click("depthMax");
  assert.match(await text("depthLabel"),/84\.211/);
  await page.screenshot({path:path("depth-delta.png")});
  await click("depthClose");
  await click("eventAlign");
  await sync();
  assert.equal(await text("traceCsv"),"Группа CSV");
  assert.match(await text("eventQuality"),/25\.263 нс … 67\.368 нс/);
  await page.screenshot({path:path("fpga-aligned.png")});
  await page.focus("#eventPlot");
  await page.keyboard.press("Home");
  await sync();
  assert.match(await text("eventTime"),/-257\.895/);
  const aligned = (await readFile(path(await saving("traceCsv")),"utf8")).trim().split(/\r?\n/);
  assert.match(aligned[0],/time_from_edge_ns/);
  assert.equal(aligned.length,21*256+1);
  await page.locator("#bankBar button").first().click();
  assert.equal(await text("traceCsv"),"Группа CSV");
  await page.locator("#bankBar button").nth(7).click();
  assert.ok(await page.isDisabled("#eventAlign"));
  assert.equal(await text("traceCsv"),"Сигнал CSV");
  assert.match(await text("eventQuality"),/Перегрузка/);
  await page.locator("#bankBar button").nth(9).click();
  assert.match(await text("bankDetails"),/Отклонён/);
  await click("eventSaved");
  assert.match(await text("eventSelection"),/Минимум/);
  await page.focus("#eventPlot");
  await page.keyboard.press("Home"); await sync();
  assert.equal(await text("eventTime"),"Δt  0 нс");
  await page.keyboard.press("ArrowRight"); await sync();
  assert.match(await text("eventTime"),/2\.105/);
  const fse=await saving("eventSave");
  assert.deepEqual(await readFile(path(fse)),demo);
  for(const [id,n] of [["traceCsv",257],["bankCsv",25]]) {
    const name=await saving(id);
    assert.equal((await readFile(path(name),"utf8")).trim().split("\n").length,n);
  }
  await page.locator("#eventFile").setInputFiles(path(fse));
  await page.waitForFunction(()=>document.querySelector("#eventOrigin").textContent.startsWith("Файл"));
  assert.match(await text("eventOrigin"),/ДЕМО/);
  if (process.argv.includes("--arm")) {
    const origin=await text("eventOrigin");
    for (const [file,count] of [["stop.wav",6],["legacy.wav",1]]) {
      await page.locator("#eventFile").setInputFiles(fileURLToPath(local("build/t10/waves/"+file)));
      await page.waitForSelector("#depthDialog[open]");
      assert.equal(await text("depthTitle"),"Запись с карты");
      assert.ok((await text("depthSource")).includes(file));
      assert.match(await text("depthNote"),count===6?/Обе CRC верны/:/Без CRC.*1 из 6/);
      assert.match(await text("depthNote"),/Шаг сетки.*Шаг АЦП/);
      assert.equal(await page.locator("#depthSegment option").count(),count);
      assert.equal(await page.locator("#depthSet option:enabled").count(),2);
      await page.selectOption("#depthMetric","delayRise");
      assert.match(await text("depthStats"),count===6?/239/:/40/);
      await page.selectOption("#depthSegment",String(count-1));
      const csv=(await readFile(path(await saving("depthWave")),"utf8")).trim().split(/\r?\n/);
      assert.equal(csv.length,4753);
      assert.match(csv[0],/display_sample.*grid_hz,adc_hz/);
      assert.equal(csv[1].split(",")[1],String(count));
      await click("depthLogic");
      assert.equal(await page.inputValue("#logicSource"),"data");
      assert.equal(await page.inputValue("#logicSegment"),String(count-1));
      assert.match(await text("logicOrigin"),/После обработки/);
      await click("logicClose");
      assert.ok(await page.isVisible("#depthDialog"));
      for (const width of [320,390,800,1280,1440]) {
        await page.setViewportSize({width,height:820});
        await sync();
        const overflow=await page.locator("#depthDialog").evaluate(d=>d.scrollWidth-d.clientWidth);
        assert.ok(overflow<=1,"WAV overflow at "+width+" by "+overflow);
        if(width===1280 && count===6) await page.screenshot({path:path("native-wave.png")});
      }
      await click("depthClose");
      assert.equal(await text("eventOrigin"),origin);
      assert.deepEqual(await readFile(path(await saving("eventSave"))),demo);
    }
  }
  if (process.argv.includes("--r21")) {
    const file=fileURLToPath(local("build/t10/ui-review/viewer-test-R21.fse"));
    await page.locator("#eventFile").setInputFiles(file);
    await page.waitForFunction(()=>document.querySelector("#eventOrigin").textContent.includes("R21.fse"));
    assert.match(await text("eventOrigin"),/ДЕМО/);
    assert.equal(await page.locator("#bankBar button").count(),4);
    assert.match(await text("modResults"),/4000\.00 ns/);
    await click("eventDepth");
    await page.selectOption("#depthMetric","high");
    assert.match(await text("depthStats"),/4 (мкс|µs)/);
    await click("depthClose");
    assert.deepEqual(await readFile(path(await saving("eventSave"))),await readFile(file));
  }
  if (process.argv.includes("--arm")) {
    for(const mask of [1,2,3]) {
      const file="arm-sine-"+mask+".fse";
      await page.locator("#eventFile").setInputFiles(fileURLToPath(local("build/t10/lanes/"+file)));
      await page.waitForFunction(f=>document.querySelector("#eventOrigin").textContent.includes(f),file);
      await click("eventLanes");
      if(mask===3) await page.selectOption("#laneInput","1");
      assert.equal(await page.inputValue("#laneInput"),mask===1?"0":"1");
      assert.equal(await page.locator("#laneRows tr").count(),mask===3?4:8);
      assert.match(await text("laneStats"),/37,19/);
      assert.ok(!await page.isDisabled("#laneCsv"));
      await click("laneClose");
    }
  }
  await click("modEdit");
  await page.locator("#modTest summary").click();
  await page.screenshot({path:path("module-editor.png")});
  for (const name of ["glitch","gain","pwm","stability","ripple","power","pair"]) {
    await page.selectOption("#modTemplate",name);
    assert.equal(await saving("modBuild"),"SCOPE.MOD");
    const reference=path(name+".mod");
    execFileSync(process.env.PYTHON || "python",["-B",fileURLToPath(local("tools/scope-module.py")),
      "compile",fileURLToPath(local("modules/"+name+".json")),"-o",reference],{windowsHide:true});
    assert.deepEqual(await readFile(path("SCOPE.MOD")),await readFile(reference));
  }
  await page.locator("#modCode").fill('{"name":"bad","outputs":[{"label":"x","expr":"Math.abs(1)"}]}');
  assert.ok(await page.isDisabled("#modBuild"));
  assert.match(await text("modCheck"),/Строка 1/);
  await click("modClose");
  await click("connect");
  await page.waitForFunction(()=>document.querySelector("#connect").classList.contains("connected"));
  assert.match(await text("link"),/ДЕМО/);
  await click("eventRead");
  await page.waitForFunction(()=>document.querySelector("#eventOrigin").textContent==="USB");
  assert.match(await text("link"),/T10/);
  assert.equal((await page.evaluate(()=>state.reads)).length,27);
  await click("eventAlign");
  await click("eventAlign");
  assert.equal((await page.evaluate(()=>state.reads)).length,27);
  const live=await readFile(path(await saving("eventSave")));
  assert.equal(decodeArchive(Uint8Array.from(live).buffer).synthetic,false);
  assert.ok(await page.isDisabled("#eventDepth"));
  await click("eventFull");
  await page.waitForSelector("#depthDialog[open]");
  assert.equal((await page.evaluate(()=>state.reads)).length,77);
  assert.doesNotMatch(await text("depthSource"),/ДЕМО/);
  await click("depthClose");
  const deep=await readFile(path(await saving("eventSave")));
  assert.deepEqual(deep.subarray(16),demo.subarray(16));
  await click("eventLogic");
  assert.equal(await page.inputValue("#logicSource"),"data");
  assert.doesNotMatch(await text("logicOrigin"),/ДЕМО/);
  assert.ok(!await page.isVisible("#logicFile"));
  await page.selectOption("#logicSource","demo");
  await page.selectOption("#logicProtocol","spi");
  await page.selectOption("#logicSource","data");
  await sync();
  assert.doesNotMatch(await text("logicOrigin"),/ДЕМО/);
  await click("logicClose");
  assert.deepEqual(await readFile(path(await saving("eventSave"))),deep);
  await click("eventLanes");
  assert.ok(!await page.isDisabled("#laneHealth"));
  assert.equal((await page.evaluate(()=>state.reads)).length,77);
  await click("laneHealth");
  await page.waitForFunction(()=>document.querySelector("#laneStatus").textContent.includes("Срывов 12"));
  assert.match(await text("laneStatus"),/Поздних IRQ 9.*0 . 0 . 5 . 0 . 0 . 0 . 0 . 7/);
  assert.match(await text("laneStatus"),/FPGA в Auto 23.*В Roll 7/);
  assert.match(await text("laneStatus"),/CLK0 АЦП 94973751 Гц.*CLK1 GEN нет подтверждения, ошибок записи 2/);
  assert.match(await text("laneStatus"),/команд FPGA 7.*Нет приёма 4.*Нет результата 3.*группы B7, C3/);
  assert.equal((await page.evaluate(()=>state.reads)).at(-1),5);
  await click("laneClose");
  await page.evaluate(()=>state.blocked=true);
  await click("eventFull");
  await page.waitForFunction(()=>state.busy>0);
  await click("eventFull");
  await page.waitForFunction(()=>!state.busy && !document.getElementById("eventRead").disabled);
  assert.ok(!await page.locator("#depthDialog").isVisible());
  assert.deepEqual(await readFile(path(await saving("eventSave"))),deep);
  await page.evaluate(()=>state.blocked=false);
  await page.evaluate(()=>state.old=true);
  await click("eventLanes");
  await click("laneHealth");
  await page.waitForFunction(()=>document.querySelector("#laneStatus").textContent.includes("требуется Plus T10"));
  await click("laneClose");
  await click("eventRead");
  await page.waitForFunction(()=>document.querySelector("#notice").textContent.includes("T10"));
  assert.match(await text("notice"),/требуется Plus T10/);
  await page.evaluate(()=>{state.old=false; state.blocked=true;});
  await click("eventStream");
  await page.waitForFunction(()=>state.busy>0);
  await click("connect");
  await page.waitForFunction(()=>state.closed===1);
  assert.match(await text("eventOrigin"),/Сохранённый кадр USB/);
  const report=await page.evaluate(()=>state);
  assert.equal(report.overlap,0);
  assert.ok(report.traffic.every(code=>[0x40,0x50,0x5c,0x60].includes(code)));
  assert.deepEqual(errors,[]);
  console.log("Studio FPGA: 320–1440 px, 24 paired segments, cursor, CSV, FSE, UART, I2C, SPI, TIADC, DHC3, seven SCM1 examples, USB read, legacy and in-flight close OK");
} finally { await browser.close(); }
