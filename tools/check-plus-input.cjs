// R21. Use the actual keyboard window, touch buttons and unit callbacks.
"use strict";
const assert = require("node:assert/strict");
const { inputs, model, withSimulator, frame, loadPlus } = require("./check-plus-ui.cjs");

async function main() {
  await withSimulator(false, async page => {
    await page.goto(model);
    const { worker } = await loadPlus(page, inputs());
    async function tap(x,y) {
      return (await worker.evaluate(frame, {x,y})).layers.at(-1);
    }
    const value = a => worker.evaluate(a => panel.cpu.read(0x42e42880+a)|0,a);
    async function type(s) {
      const row = ["789b","456h","123k","-0.m"];
      for (const char of s) {
        const y = row.findIndex(r=>r.includes(char));
        assert.ok(y>=0);
        const layer = await tap([491,583,676,768][row[y].indexOf(char)], [261,324,388,451][y]);
        assert.equal(layer, "hkm".includes(char) ? 18 : 33);
      }
    }
    assert.equal(await tap(739,578),18);
    assert.equal(await tap(911,140),33);
    await type("1..002b5m");
    assert.equal(await value(0),1005000);
    for (const [y,text,offset,wanted] of [[204,"1.003k",4,1003],[263,"-1.001k",8,-1001],
                                          [263,"-.k",8,-1001],[328,"37.5h",12,375]]) {
      assert.equal(await tap(380,y),18);
      assert.equal(await tap(911,140),33);
      await type(text);
      assert.equal(await value(offset),wanted,text);
    }
    console.log("PASS R21: MHz, Vpp, negative offset, duplicate point, erase, empty input and fractional duty");
    await tap(95,233);
    await tap(155,18);
    assert.equal((await worker.evaluate(frame,{x:504,y:555})).root,40);
    const values = await worker.evaluate(() => {
      const c = panel.cpu, f = 0x42e68668;
      const inputs = [[1,9,4,0,0],[2,50,12,1,1],[3,0,100,10,75],[4,0,1,11,15],[4,0,2,99,15]];
      c.write(f+0x108,100);
      c.write(f+0x10c,0);
      return inputs.map(([mode,...fields]) => {
        c.write(f+0x18c,mode);
        fields.forEach((v,j) => { c.write(f+0x120+j*8,v); c.write(f+0x124+j*8,0); });
        c.run(0x400617ac);
        return fields.map((_,j)=>c.read(f+0x120+j*8));
      });
    });
    assert.deepEqual(values,[[3,4,3,1],[50,51,50,1],[0,21,10,21],[4,19,11,15],[85,100,92,15]]);
    console.log("PASS R21: analyzer edges, maximum frequency, changed centre and odd span");
  });
}
main().catch(e=>{ console.error(e); process.exitCode = 1; });
