// Standalone HTML in local headless Edge. No host USB object is exposed.
import assert from "node:assert/strict";
import { mkdir,readFile } from "node:fs/promises";
import { inflateSync } from "node:zlib";
import { fileURLToPath } from "node:url";
import { chromium } from "../local/tools/simulator/playwright-core/index.mjs";
import { stepWave } from "./fpga-step-fixture.mjs";
import { decodeArchive } from "../web/fpga-data.mjs";
import { deepExample } from "../web/fpga-deep-demo.mjs";
import { stepExample } from "../web/fpga-step-demo.mjs";
import { analyzeStepPair,stepCsv } from "../web/fpga-step.mjs";

const local=file=>new URL("../"+file,import.meta.url);
const path=file=>fileURLToPath(local("build/t10/studio/"+file));
const raw=sample=>inflateSync(Buffer.from(sample,"base64"));
const decode=sample=>decodeArchive(Uint8Array.from(raw(sample)).buffer);
const expected=analyzeStepPair(decode(stepExample));
const html=local(process.argv.includes("--audit")?"build/audit/step-studio.html":"build/plus/DPOS350P_Studio.html");
const widths=[320,390,480,600,680,720,761,820,881,960,1024,1280,1440];
await mkdir(path(""),{recursive:true});
const browser=await chromium.launch({
  executablePath:fileURLToPath(local("local/tools/simulator/edge/msedge.exe")),
  headless:true,args:["--disable-background-networking","--no-first-run"]
});
try {
  const page=await browser.newPage({viewport:{width:1280,height:820}});
  const errors=[];
  page.setDefaultTimeout(7500);
  page.on("pageerror",e=>{errors.push(e.message.slice(0,200));console.error(e.message.slice(0,200));});
  await page.route(/^https?:/,r=>{errors.push(r.request().url());return r.abort();});
  await page.addInitScript(()=>{
    const usb=new EventTarget();
    usb.requestDevice=()=>{throw new Error("USB access forbidden");};
    Object.defineProperty(navigator,"usb",{value:usb});
  });
  const click=id=>page.locator("#"+id).click();
  const text=id=>page.locator("#"+id).textContent();
  const select=(id,v)=>page.selectOption("#"+id,String(v));
  const value=id=>page.inputValue("#"+id);
  const event=n=>page.waitForFunction(n=>document.querySelector("#stepLabel").textContent.includes("из "+n+" "),n);
  const drawn=()=>page.waitForSelector("#stepCross:visible");
  const field=(k,i)=>page.locator('#stepBody tr[data-metric="'+k+'"] > :nth-child('+i+')');
  const screenshot=file=>page.screenshot({path:path("step-"+file+".png")});
  const readCsv=async()=>{
    const [download]=await Promise.all([page.waitForEvent("download"),click("stepCsv")]);
    assert.match(download.suggestedFilename(),/_steps\.csv$/);
    const contents=await readFile(await download.path(),"utf8");
    await download.delete();
    return contents;
  };
  const upload=(name,buffer)=>page.setInputFiles("#eventFile",{name,mimeType:"application/octet-stream",buffer});
  const layout=async(id,prefix,targets=widths)=>{
    for(const width of targets) {
      await page.setViewportSize({width,height:width>=1280?900:820});
      await page.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r()))));
      const [over,clipped]=await page.locator("#"+id).evaluate(el=>[el.scrollWidth-el.clientWidth,
        [...el.querySelectorAll("button, select, td, th, label")].filter(
          b=>b.offsetWidth && b.scrollWidth>b.clientWidth+1).map(b=>b.id || b.textContent)]);
      if([320,390,1280].includes(width)) await screenshot(prefix+"-"+width);
      assert.ok(over<=1,id+" overflows at "+width+" by "+over);
      assert.deepEqual(clipped,[],id+" clipped at "+width+" "+JSON.stringify(clipped));
    }
  };

  await page.goto(html.href);
  await click("eventTab");
  await page.waitForSelector("#bankBar button[data-state='hit']");
  await click("eventSteps"); await event(40); await drawn();
  assert.equal(await value("stepSource"),"demo");
  assert.match(await text("stepOrigin"),/ДЕМО.*535/);
  assert.match(await text("stepLabel"),/№ 1 из 40/);
  assert.match(await field("settle",7).textContent(),/39 \/ 40/);
  await screenshot("initial");
  await click("stepPeak"); await drawn();
  assert.match(await text("stepLabel"),/№ 18 .*Сегмент 4/);
  assert.match(await field("post",2).textContent(),/36\.84 %/);
  assert.match(await text("stepWarning"),/устойчивого/);
  assert.ok((await readCsv())===stepCsv(expected.rise,expected.fall),"UI and standalone CSV differ");
  assert.match(await field("rise",1).textContent(),/Подъём 10→90 %/);
  assert.match(await field("fall",1).textContent(),/Спад 90→10 %/);
  assert.equal(await field("rise",2).textContent(),"24.23 нс");
  assert.equal(await field("fall",2).textContent(),"32.21 нс");
  await field("fall",1).locator("button").click(); await drawn();
  assert.match(await text("stepLabel"),/№ 18 .*Сегмент 4/);
  assert.equal(await value("stepDirection"),"fall");
  assert.equal(await field("rise",2).textContent(),"24.23 нс");
  await screenshot("fall");
  await field("rise",1).locator("button").click(); await drawn();
  assert.equal(await value("stepDirection"),"rise");
  await click("stepPeak"); await drawn();
  await layout("stepDialog","peak");
  await select("stepWindow",10); await drawn();
  assert.equal(await text("stepWarning"),"");
  assert.match(await field("settle",2).textContent(),/183\.5 нс/);
  await field("rise",4).locator("button").click();
  assert.match(await text("stepLabel"),/№ 18 /);
  await field("rise",5).locator("button").click();
  // Equal peaks on all five identical rises of segment one.
  assert.match(await text("stepLabel"),/№ 1 /);
  await select("stepWindow",5);
  await click("stepProblem"); await drawn();
  assert.match(await text("stepLabel"),/№ 18 /);
  await click("stepZoom"); await drawn();
  await page.locator("#stepPlot").press("Home");
  assert.match(await text("stepCursor"),/^№ 0 /);
  await page.locator("#stepPlot").press("ArrowRight");
  assert.match(await text("stepCursor"),/^№ 1 /);
  await page.locator("#stepPlot").press("End");
  assert.match(await text("stepCursor"),/^№ 4751 /);
  await page.locator("#stepPlot").press("ArrowDown");
  assert.match(await text("stepLabel"),/№ 19 /);
  await click("stepZoom"); await drawn();
  await select("stepSet","bank3"); await event(5);
  assert.equal(await value("stepLevels"),"auto");
  await select("stepLevels","minmax");
  assert.match(await text("stepAuto"),/-222\.2 мВ \/ 2\.476 В/);
  await select("stepSet","bank0");
  assert.match(await text("stepAuto"),/-317\.5 мВ \/ 2\.127 В/);
  await select("stepSet","bank3");
  await select("stepLevels","manual");
  assert.ok(Math.abs(+await value("stepHigh")-156/63)<1e-10);
  await select("stepDirection","fall");
  await select("stepCh",1);
  assert.equal(await value("stepLevels"),"auto");
  assert.match(await field("slew",2).textContent(),/^-/);
  assert.match(await field("post",2).textContent(),/^0 %/);
  await select("stepPercent",20); await select("stepTolerance",5);
  await select("stepLevels","manual");
  assert.equal(await value("stepLow"),"0");
  await page.fill("#stepHigh","NaN");
  assert.ok(await page.isDisabled("#stepCsv"));
  assert.ok(await page.isHidden("#stepStats"));
  assert.match(await text("stepWarning"),/числовых/);
  await page.fill("#stepHigh","1,81"); await event(5);
  assert.match(await field("fall",1).textContent(),/Спад 80→20 %/);
  assert.equal(await field("fall",6).textContent(),"0 нс");
  assert.equal(await field("settle",6).textContent(),"0 нс");
  await layout("stepDialog","manual",[320,390,761,1280]);
  await page.setViewportSize({width:320,height:820});
  await click("stepDetails"); assert.ok(await field("fall",5).isVisible());
  await click("stepDetails"); assert.ok(await field("fall",5).isHidden());
  await page.setViewportSize({width:1280,height:820});
  await select("stepSet","timeout");
  assert.ok(await page.isDisabled("#stepCsv"));
  assert.ok(await page.isHidden("#stepGraph"));
  assert.match(await text("stepWarning"),/сегментов нет/);
  await select("stepSet","all"); await event(40);
  await select("stepLevels","minmax");
  await select("stepSource","data"); await event(147);
  assert.equal(await value("stepLevels"),"auto");
  assert.match(await text("stepWarning"),/Меньше пяти/);
  const clip=decode(deepExample).traces.find(t=>t.clip[0]);
  await select("stepSet","bank"+clip.index);
  await select("stepLevels","minmax");
  assert.match(await text("stepWarning"),/Перегрузка/);
  assert.ok((await readCsv()).includes(",clip\r\n"));
  await page.keyboard.press("Escape");
  await click("eventDepth");
  await layout("depthDialog","depth");
  await click("depthSteps"); await event(147);
  assert.equal(await value("stepSource"),"data");
  await click("stepClose"); await click("depthClose");

  await upload("step-arm.fse",raw(stepExample));
  await page.waitForFunction(()=>document.querySelector("#eventOrigin").textContent.includes("step-arm.fse"));
  await click("eventSteps"); await event(40);
  assert.equal(await value("stepSource"),"data");
  await click("stepClose"); await click("eventDepth");
  await select("depthCh",1); await select("depthMetric","fall"); await select("depthSegment",3);
  await click("depthSteps"); await event(5);
  assert.equal(await value("stepDirection"),"fall");
  assert.equal(await value("stepCh"),"1"); assert.equal(await value("stepSet"),"bank3");
  await page.keyboard.press("Escape"); assert.ok(await page.isVisible("#depthDialog"));
  await click("depthClose");

  for(const factor of [1,40]) {
    const name="step-"+"x".repeat(90)+".wav";
    await upload(name,stepWave({factor,partial:true}));
    await page.waitForSelector("#depthDialog:visible");
    await click("depthSteps"); await event(1); await drawn();
    assert.equal(await value("stepCh"),"1");
    assert.ok(await page.isDisabled("#stepCh option[value='0']"));
    assert.equal(await page.locator("#stepSet option").count(),2);
    assert.match(await text("stepNote"),/неполного Roll/);
    if(factor>1) {
      assert.match(await text("stepNote"),/Интерполяция ×40/);
      assert.match(await text("stepWarning"),/Меньше пяти/);
      assert.equal(await field("rise",2).textContent(),"—");
      assert.ok((await readCsv()).includes(",sparse\r\n"));
    } else assert.match(await field("rise",2).textContent(),/33\.68 нс/);
    assert.equal(await field("fall",2).textContent(),"—");
    await layout("stepDialog","wave-"+factor,[320,1280]);
    await click("stepClose"); await click("depthClose");
    assert.match(await text("eventOrigin"),/step-arm\.fse/);
  }

  await upload("sine.wav",stepWave({sample:i=>Math.round(16000-8000*Math.cos(2*Math.PI*i/128))}));
  await page.waitForSelector("#depthDialog:visible");
  await click("depthSteps"); await drawn();
  assert.match(await text("stepWarning"),/Min-Max/);
  await select("stepLevels","minmax"); await event(8); await drawn();
  assert.equal(await text("stepWarning"),"");
  assert.match(await text("stepNote"),/Выбросы и установление требуют полок/);
  for(const id of ["stepPeak","stepWindow","stepTolerance","stepFields"])
    assert.ok(await page.isHidden("#"+id));
  for(const k of ["pre","post","settle"]) assert.ok(await field(k,2).isHidden());
  for(const k of ["rise","fall"]) assert.equal(await field(k,2).textContent(),"79.55 нс");
  assert.ok(await page.isDisabled("#stepProblem"));
  const csv=await readCsv();
  assert.equal(csv.match(/,minmax,/g)?.length,8);
  assert.doesNotMatch(csv,/shortBefore|shortAfter|shortWindow|unstable/);
  await layout("stepDialog","minmax");
  await select("stepPercent",20);
  for(const k of ["rise","fall"]) assert.equal(await field(k,2).textContent(),"55.2 нс");
  await field("fall",1).locator("button").click(); await drawn();
  assert.match(await field("fall",1).textContent(),/Спад 80→20 %/);
  assert.match(await field("slew",2).textContent(),/^-/);
  await select("stepLevels","auto");
  assert.match(await text("stepWarning"),/Min-Max/);
  assert.ok(await page.isVisible("#stepTolerance"));
  assert.ok(await page.isHidden("#stepStats"));
  await click("stepClose"); await click("depthClose");
  assert.deepEqual(errors,[]);
  console.log("Step response UI passed",widths.length,"sizes, three level modes, ARM example, FSE2, DSW1, CSV, cursor and nested intervals");
} finally { await browser.close(); }
