// Real touch handlers, ARM FatFs, IndexedDB sectors and full-screen redraw.
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { inputs, model, withSimulator, frame, loadPlus } = require("./check-plus-ui.cjs");

const out = path.resolve(__dirname, "../build/t10/gallery-r21");
async function main() {
  fs.mkdirSync(out, { recursive: true });
  await withSimulator(false, async page => {
    const boot = async () => {
      await page.goto(model);
      return (await loadPlus(page, inputs())).worker;
    };
    let worker = await boot();
    async function tap(x,y,root,name,grid = root === 5) {
      const result = await worker.evaluate(frame, {x,y,capture:!!name});
      assert.equal(result.root, root);
      // USB shortcuts must follow the actual window state. A saved BMP
      // may show a perfect grid and a stored trace even has root == 5.
      const state = await worker.evaluate(() => {
        const c = panel.cpu;
        c.run(review.gate.freeze_screen);
        return c.read(review.gate.frozenScreen,1);
      });
      assert.equal(state, grid ? 12 : 4, name ?? [x,y].join(","));
      if (name) fs.writeFileSync(path.join(out,name+".png"), Buffer.from(result.png,"base64"));
    }
    const inspect = () => worker.evaluate(() => {
      const c = panel.cpu, ptr = SYS+0x360404, n = c.read(SYS+0x2b0);
      const k = c.read(SYS+0x550,2);
      const hash = (a,size) => crc32(c.u8.subarray(a-RAM, a-RAM+size));
      return { read:c.read(SYS+0x665,1), stop:c.read(SYS+0x3c,1),
        n,k,size:c.read(SYS+0x774),count:c.read(SYS+0xfa0,2),
        thumb:hash(SYS+0x109684,56032),tile:hash(SYS+0x12ed5c,56032),
        label:c.read(ptr+28), words:[0x42ac7cf4,0x42b29f44].map(a=>hash(a,2*n*k)) };
    });

    await tap(693,23,5); // Save waveform
    const saved = await inspect();
    assert.equal(saved.count,1);
    assert.equal(saved.size,56923+saved.k*saved.n*4);
    assert.equal(saved.label,0x31575344); // DSW1
    assert.ok(saved.k>1);
    await tap(795,27,5); // Save screenshot
    const screenshot = await inspect();
    assert.equal(screenshot.count,1);
    assert.notEqual(screenshot.thumb,saved.thumb);
    await worker.evaluate(() => panel.card.commit());

    // A completely new worker must recover the same files from FAT.
    await page.goto("about:blank");
    worker = await boot();
    await tap(361,22,12);
    await tap(648,136,24,"wave-index");
    assert.equal((await inspect()).tile,saved.thumb);
    // Deliberately change every sample in the live held record, independently
    // of the file. The menu may not replace these until a valid open.
    await worker.evaluate(() => {
      const c=panel.cpu;
      c.write(SYS+0x3c,1,1);
      const start = 0x42ac7cf4-RAM;
      c.u8.fill(0x5a,start,start+804000);
    });
    const before = await inspect();
    assert.notDeepEqual(before.words,saved.words);
    await tap(90,100,5,"wave-open",false);
    const opened = await inspect();
    assert.deepEqual(opened.words,saved.words);
    assert.equal(opened.read,1);
    assert.equal(opened.stop,1);
    await tap(988,29,5);
    const after = await inspect();
    assert.equal(after.read,0);
    assert.equal(after.stop,1);
    assert.deepEqual(after.words,before.words);

    await tap(368,19,12);
    await tap(652,76,20,"bmp-index");
    assert.equal((await inspect()).tile,screenshot.thumb);
    await tap(91,96,22,"bmp-open");
    const bad = await worker.evaluate(() => {
      const c=panel.cpu, base=0x42468a58-RAM;
      const pixels=new Uint16Array(c.u8.buffer,base,1022*600);
      let bad=0;
      for(let y=0;y<600;++y) for(let x=0;x<1022;++x)
        if (panel.frame[y*1022+x]!==pixels[(599-y)*1022+x]) ++bad;
      return bad;
    });
    assert.equal(bad,0);
    console.log("PASS T10 R21 touch, remount, WAV "+saved.k+"x"+saved.n+
                " dual words, STOP restored, FDSS grid flag, all BMP pixels and both previews.");
  });
}
main().catch(e=>{ console.error(e); process.exitCode=1; });
