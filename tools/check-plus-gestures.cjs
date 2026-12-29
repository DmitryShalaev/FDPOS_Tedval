// T10 touch through the ARM window handler in R21 and the packaged Studio demo.
"use strict";
const path = require("node:path");
const fs = require("node:fs");
const assert = require("node:assert/strict");
const { pathToFileURL } = require("node:url");
const { model, inputs, withSimulator, frame, loadPlus } = require("./check-plus-ui.cjs");
const dir = path.join(__dirname, "../build/t10/gestures");
const studio = pathToFileURL(path.join(__dirname, "../build/plus/DPOS350P_Studio.html")).href;

async function device(page) {
  await page.goto(model);
  const { worker } = await loadPlus(page, { ...inputs(), motion:false });
  async function snapshot(label) {
    const screen = await worker.evaluate(frame, { capture:true });
    assert.equal(screen.root,5);
    fs.writeFileSync(path.join(dir,label+".png"),Buffer.from(screen.png,"base64"));
  }
  await snapshot("start");
  const read = () => worker.evaluate(()=>{
    const c=panel.cpu, r=o=>c.read(SYS+o)|0;
    const time=o=>Number(c.m.getBigInt64(SYS-RAM+o,true));
    return { level:[r(0x60),r(0x120)], delay:time(0x570), pixel:time(0x590),
      trigger:c.read(SYS+0x27e,2), source:c.read(SYS+0x27c,1), target:c.read(0x42e68998,1) };
  });
  const point = (x,y,p)=>worker.evaluate(([x,y,p])=>{panel.event(x,y,p);},[x,y,p]);
  // Boot gives two coincident channel zeros. Grab a finger-width
  // outside the painted arrow, including the last active column.
  const initial = await read();
  assert.equal(initial.level[0],initial.level[1]);
  const zero = 550-initial.level[0];
  for (const [ch,x,edge,dy] of [[0,72,-32,-46],[1,72,32,38],[1,44,1,39],[0,57,-1,-41]]) {
    const y = zero+edge;
    await point(x,y,1);
    await point(x+4,y-4,3);
    const jitter=await read();
    assert.deepEqual(jitter.level,initial.level);
    assert.equal(jitter.delay,initial.delay);
    await point(x+215,y+dy,3);
    const moved=await read(), expected=initial.level.slice();
    expected[ch]-=dy;
    assert.deepEqual(moved.level,expected);
    assert.equal(moved.trigger,initial.trigger-(initial.source===ch?dy:0));
    assert.equal(moved.delay,initial.delay);
    if(x===72) await snapshot("left-ch"+(ch+1));
    await point(x,y,3);
    await point(x,y,2);
    const after=await read();
    for (const key of ["level","delay","pixel","trigger","source"])
      assert.deepEqual(after[key],initial[key],key);
  }
  console.log("R21 overlapping CH1/CH2, left 72 x 65 targets, reversal and no time shift OK");
  for (const [label,x,y,axes] of [
    ["time",350,90,"x"], ["level",902,265,"y"], ["both",473,273,"xy"],
    ["corner-time",881,77,"x"], ["corner-level",935,97,"y"]]) {
    const before = await read();
    await point(x,y,1);
    const pressed=await read();
    assert.ok(pressed.target===3||pressed.target===4,label);
    const ch=pressed.target-3;
    for (const [u,v,p] of [[-114,65,3],[-45,25,3],[-45,25,2]]) {
      await point(x+u,y+v,p);
      const now=await read(), offset=axes.includes("y") ? v : 0;
      const expected=before.level.slice();
      expected[ch]-=offset;
      assert.deepEqual(now.level,expected,label+" vertical");
      assert.equal(now.delay,before.delay+(axes.includes("x") ? u*before.pixel : 0),label+" horizontal");
      assert.equal(now.trigger,before.trigger-(before.source===ch ? offset : 0),label+" trigger");
    }
    await snapshot(label);
  }
  console.log("R21 ARM input, channel selection, trigger and delays OK");
  // Use native menu clicks and cursor positions. A covered waveform must
  // not move, either during acquisition or after STOP.
  const touch = (x,y,dest) => worker.evaluate(frame,{x,y,dest,hold:dest?20:0});
  const cursor = () => worker.evaluate(()=>[0x808,0x80c,0x810,0x814].map(i=>panel.cpu.read(SYS+i)));
  async function protectedDrag(x,y,dest) {
    const before = await read();
    await touch(x,y,dest);
    const now = await read();
    for (const key of ["level","delay","pixel","trigger","source"])
      assert.deepEqual(now[key],before[key],[key,x,y]);
  }
  await protectedDrag(410,532,[377,430]); // F / Vpp / AVG / RMS
  for (const xyMode of [1,0]) {
    await touch(155,18); await touch(506,321); await touch(880,304);
    assert.equal(await worker.evaluate(()=>panel.cpu.read(SYS+0x652,1)),xyMode);
    await protectedDrag(410,531,[300,477]);
  }
  // V2 remains usable even at the last measurement's right edge.
  await touch(561,16);
  const y2 = (await cursor())[3]+49;
  await protectedDrag(940,y2,[885,531]);
  assert.equal((await cursor())[3]+49,531);
  await protectedDrag(940,531,[885,y2]);
  assert.equal((await cursor())[3]+49,y2);
  await touch(561,16);
  await protectedDrag(182,86,[445,225]);
  await touch(251,21); await touch(98,292); // CH2 / CH1
  await protectedDrag(534,89,[500,183]);
  await touch(470,16); await touch(561,16); // X and Y cursors
  const xy = await cursor();
  const next = [xy[0]+72,xy[1]-82,xy[2]+30,xy[3]-38];
  async function moveCursors(from,to) {
    const expected = from.slice();
    for (let i=0;i<4;i++) {
      if (i<2) await protectedDrag(from[i],56,[to[i],132]);
      else await protectedDrag(940,from[i]+49,[830,to[i]+49]);
      expected[i] = to[i];
      assert.deepEqual(await cursor(),expected);
    }
  }
  await moveCursors(xy,next);
  await snapshot("protected-cursors");
  await touch(470,16); await touch(561,16);
  await touch(251,21); await touch(98,292);
  await touch(251,21); await touch(101,81); // compact voltmeter
  const meter = ()=>worker.evaluate(()=>[review.symbols.xwin,review.symbols.ywin].map(i=>panel.cpu.read(i)));
  const initialWindow = await meter();
  await protectedDrag(799,130,[734,255]);
  const window = await meter();
  assert.deepEqual(window,[initialWindow[0]-65,initialWindow[1]+125]);
  await touch(window[0]+265,window[1]+25);
  await touch(451,575); await touch(182,299); await touch(839,173); // segments
  await protectedDrag(800,88,[571,234]);
  await touch(981,26);
  assert.equal(await worker.evaluate(()=>panel.cpu.read(SYS+0x3c,1)),1);
  await protectedDrag(410,532,[377,430]);
  await protectedDrag(800,88,[691,225]);
  await protectedDrag(172,93,[285,267]);
  await snapshot("protected-stop");
  await touch(470,16); await touch(561,16);
  await moveCursors(next,xy);
  await snapshot("protected-cursors-stop");
  console.log("R21 live and STOP cards, cursor labels and compact meter ownership OK");
}

// Read the rendered channel traces and H marker independently of the
// demo's variables. Use actual pointer capture in a scaled browser canvas.
function measurements() {
  const c=document.getElementById("preview"), w=c.width;
  const data=c.getContext("2d").getImageData(0,0,w,c.height).data;
  function average(lo,hi,loc,color) {
    let n=0,sum=0;
    for(let i=lo;i<hi;i++){
      const p=4*loc(i), r=data[p],g=data[p+1],b=data[p+2];
      if(g>175 && (color===0?r>175&&b<80:color===1?b>175&&r<80:r<80&&b<80)){ n++;sum+=i; }
    }
    if(!n) throw Error("Missing pixel in demo channel "+color);
    return sum/n;
  }
  const lines = [0,1].map(k=>Array.from({length:220},(_,j)=>
    average(71,535,y=>w*y+400+j,k)));
  return { h:average(35,980,x=>w*53+x,2),lines,paths:c.paths };
}

function unchangedPlot(now,before) {
  // Chromium can change raster backends on repeated canvas readbacks.
  // Antialiased edges may gain one boundary pixel even when both sets
  // of 1020 line segments are identical. Check the actual paths exactly
  // and independently bound changes of the rendered line centres.
  assert.equal(now.h,before.h);
  for (const [k,p] of now.paths.entries()) {
    assert.equal(p.length,2042);
    assert.deepEqual(p,before.paths[k]);
    for (const [j,y] of now.lines[k].entries())
      assert.ok(Math.abs(y-before.lines[k][j])<=0.50001,[k,j,y,before.lines[k][j]]);
  }
}

// Sample the rendered H and T directly. X=1019 remains visible when a
// down-facing H overlaps T near the corner.
function arrows() {
  const c=document.querySelector("#preview"), data=c.getContext("2d").getImageData(0,0,c.width,c.height).data;
  function center(low,high,index,match) {
    let a=Infinity,b=-Infinity;
    for(let i=low;i<high;++i) {
      const k=4*index(i);
      if (match(data[k],data[k+1],data[k+2])) { a=Math.min(a,i); b=i; }
    }
    return (a+b+1)/2;
  }
  return {
    h:center(0,1022,x=>52*c.width+x,(r,g,b)=>r<40&&g>220&&b<40),
    t:center(48,552,y=>y*c.width+1019,(r,g,b)=>r>130&&r<190&&g<30&&b>220),
    status:document.querySelector("#streamStats").textContent
  };
}

async function demoMarkers(page,width) {
  const canvas=page.locator("#preview");
  let box;
  async function locate() {
    await canvas.scrollIntoViewIfNeeded();
    box=await canvas.boundingBox();
  }
  async function click(id) { await page.locator("#"+id).click(); await locate(); }
  const move=(x,y)=>page.mouse.move(box.x+x*box.width/1022,box.y+y*box.height/600);
  async function stroke(a,b,cursor,back=false) {
    await move(...a);
    assert.equal(await canvas.evaluate(c=>getComputedStyle(c).cursor),cursor,[width,a]);
    await page.mouse.down();
    await move(...b);
    if (back) await move(...a);
    await page.mouse.up();
  }
  async function check(h,t) {
    const now=await page.evaluate(arrows);
    assert.ok(Math.abs(now.h-h)<1.1 && Math.abs(now.t-t)<1.1,[width,h,t,now.h,now.t]);
    return now;
  }
  const vertical="ns-resize", horizontal="ew-resize";
  await click("defaults");
  const baseline=await page.evaluate(measurements);
  await check(511,183);
  await stroke([460,235],[998,80],"move",true);
  unchangedPlot(await page.evaluate(measurements),baseline);
  await stroke([1011,183],[520,284],vertical,true);
  await check(511,183);
  await stroke([1011,183],[877,120],vertical);
  const marker=await check(511,120);
  assert.match(marker.status,/Метка T · CH1 \+/);
  unchangedPlot(await page.evaluate(measurements),baseline);
  await page.locator("#scale1").selectOption("1");
  await locate();
  assert.equal((await check(511,152)).status,marker.status);
  await click("visible1");
  await check(511,417);
  await stroke([1011,417],[883,480],vertical);
  assert.match((await check(511,480)).status,/Метка T · CH2 −/);
  await click("visible1");
  await check(511,152);
  await click("fitDemo");
  await check(511,183);
  await click("defaults");
  // The press location is converted back to LCD coordinates, even when
  // the canvas is smaller than the instrument's physical screen.
  await stroke([66,157],[210,186],vertical);
  await check(511,212);
  await stroke([65,238],[160,209],vertical);
  await check(511,183);
  await stroke([68,389],[219,372],vertical,true);
  await check(511,183);
  await stroke([81,183],[208,119],"move",true);
  await check(511,183);
  await stroke([11,183],[166,68],vertical);
  await check(511,68);
  await stroke([11,68],[238,138],vertical);
  await check(511,138);
  await click("defaults");
  await stroke([511,58],[1007,120],horizontal);
  await stroke([1011,183],[907,42],vertical);
  await check(1007,58);
  if(width===1440) await canvas.screenshot({path:path.join(dir,"demo-overlap.png")});
  await stroke([1019,58],[875,195],vertical,true);
  await check(1007,58);
  await stroke([1011,58],[790,202],horizontal);
  await check(786,58);
  await stroke([1011,58],[865,185],vertical);
  await check(786,185);
  await click("defaults");
  await canvas.evaluate(c=>c.addEventListener("pointerdown",e=>{c.dataset.pressed=e.pointerId;},{once:true}));
  await move(1011,183);
  await page.mouse.down();
  await move(912,163);
  await canvas.evaluate(c=>c.dispatchEvent(new PointerEvent("pointercancel",{ pointerId:Number(c.dataset.pressed) })));
  assert.equal(await canvas.evaluate(c=>c.style.cursor),"default");
  await move(630,401);
  await page.mouse.up();
  await check(511,163);
  await click("defaults");
}

async function demo(page) {
  await page.emulateMedia({reducedMotion:"reduce"});
  // Observe the last two complete strokes without replacing their drawing
  // or reading the simulation's internal state.
  await page.addInitScript(()=>{
    const proto=CanvasRenderingContext2D.prototype;
    const {beginPath,lineTo,stroke}=proto;
    proto.beginPath=function(...args){
      if(this.canvas.id==="preview") this.pathPoints=[];
      return beginPath.apply(this,args);
    };
    proto.lineTo=function(x,y){
      if(this.pathPoints) this.pathPoints.push(x,y);
      return lineTo.call(this,x,y);
    };
    proto.stroke=function(...args){
      if(this.pathPoints?.length>=2042) {
        const paths=this.canvas.paths??=[];
        paths.push(this.pathPoints);
        if(paths.length>2) paths.shift();
      }
      return stroke.apply(this,args);
    };
  });
  await page.goto(studio);
  await page.waitForSelector("#preview");
  await page.waitForFunction(()=>document.querySelector("#timebase").options.length>0);
  for (const [width,height] of [[320,720],[760,810],[1024,712],[1440,900]]) {
    await page.setViewportSize({width,height});
    await page.locator("#help").click();
    await page.waitForSelector("#helpScope[open]");
    const help=page.locator(".scopeGestures");
    await help.scrollIntoViewIfNeeded();
    assert.ok(await help.evaluate(el=>el.scrollWidth<=el.clientWidth+1&&el.querySelector("svg").clientHeight>80));
    if(width===320||width===1440)
      await help.screenshot({path:path.join(dir,"guide-"+width+".png")});
    await page.keyboard.press("Escape");
    for (const [x,y,kind] of [[210,87,"x"],[970,181,"y"],[507,180,"xy"],[940,84,"x"],[996,105,"y"]]) {
      await page.locator("#defaults").click();
      const canvas=page.locator("#preview");
      await canvas.scrollIntoViewIfNeeded();
      const before=await page.evaluate(measurements);
      const box=await canvas.boundingBox();
      const move=(a,b)=>page.mouse.move(box.x+a*box.width/1022,box.y+b*box.height/600);
      await move(x,y);
      const cursor=await canvas.evaluate(e=>getComputedStyle(e).cursor);
      assert.equal(cursor,kind==="x"?"ew-resize":kind==="y"?"ns-resize":"move");
      await page.mouse.down();
      await move(x-120,y+115);
      await move(x-62,y+24);
      await page.mouse.up();
      const now=await page.evaluate(measurements);
      const shift=kind.includes("x") ? -62 : 0;
      assert.ok(Math.abs((now.h-before.h)-shift)<1.1, [width,kind,now.h,before.h]);
      for (let k=0;k<2;k++) {
        const d=!k&&kind.includes("y")?24:0;
        for(let i=0;i<150;i++){
          const err=now.lines[k][i]-before.lines[k][i-shift]-d;
          assert.ok(Math.abs(err)<1.2,[width,kind,k,i,err]);
        }
      }
    }
    await demoMarkers(page,width);
  }
  console.log("Studio demo: H/T and CH markers, 6000 waveform positions, help at 320–1440 px OK");
}

fs.mkdirSync(dir,{recursive:true});
withSimulator(false, async page=>{
  await device(page);
  await demo(page);
}).catch(error=>{console.error(error);process.exitCode=1;});
