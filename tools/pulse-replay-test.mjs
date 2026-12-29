import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { gzipSync } from "node:zlib";
import { measure, parse } from "./scope-bench.mjs";
import { replay } from "./pulse-replay.mjs";

const cli = fileURLToPath(new URL("./pulse-replay.mjs", import.meta.url));

function fixture(t) {
  const dir = mkdtempSync(join(tmpdir(), "dpos-pulse-"));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const path = name => join(dir, name);
  const archive = path("sweep-pairs.gz");
  function run(...args) {
    const r = spawnSync(process.execPath, [cli, archive, ...args], { encoding: "utf8", timeout: 10000 });
    assert.ifError(r.error);
    return r;
  }
  return { dir, path, archive, run };
}

function pair(sequence = 8, length = 640) {
  const channel = (width, shift) => Array.from({ length }, (_, i) =>
    (i + 64 - shift) % 64 < width ? 16000 : 8000);
  return { hz: 1000, rate: 64000, sequence, boxcar: 1, correction: 1,
    zero1: 8000, zero2: 8000, scale1: 1 / 4000, scale2: 1 / 4000,
    ch1: channel(16, 0), ch2: channel(48, 16) };
}
const line = q => JSON.stringify(q) + "\n";
const member = q => gzipSync(line(q));

test("the recorder's real gzip members and pulse.csv round-trip over sequence wrap", async t => {
  const { dir, path, archive, run } = fixture(t);
  const options = parse(["pulse", "--hz", "1000", "--frames", "2", "--pairs", "--out", dir]);
  let captures = 0, stops = 0;
  const source = {
    capture(hz, config, repeat) {
      assert.equal(hz, 1000);
      assert.equal(config.rawSamples, true);
      assert.equal(repeat, !!captures);
      const p = pair(captures++ ? 0 : 0xffffffff, 8192);
      return { ...p, ch1: Uint16Array.from(p.ch1), ch2: Uint16Array.from(p.ch2) };
    },
    stop() { ++stops; }
  };
  await measure(source, options, (name, data) => writeFileSync(path(name), data), new AbortController().signal);
  assert.equal(stops, 1);
  const points = await replay(archive);
  assert.deepEqual(points.map(p => p.sequence), [0xffffffff, 0]);
  for (const p of points) {
    assert.deepEqual([p.ch1.duty, p.ch2.duty, p.ch1.hz, p.ch2.hz], [25, 75, 1000, 1000]);
    assert.equal(p.delay_s, 0.00025);
    assert.equal(p.phase_deg, -90);
  }
  const saved = path("pulse.csv"), out = path("new file.csv");
  const csv = readFileSync(saved, "utf8");
  const plain = run();
  assert.equal(plain.status, 0, plain.stderr);
  assert.equal(plain.stdout, csv);
  const falling = run("--edge", "falling");
  assert.equal(falling.status, 0, falling.stderr);
  assert.match(falling.stdout, /CH1_timing_edge;CH2_timing_edge/);
  for (const row of falling.stdout.trim().split("\r\n").slice(1)) {
    assert.ok(Math.abs(+row.split(";")[5] - 90) < 1e-10);
    assert.match(row, /;falling;falling$/);
  }
  assert.equal(run("--edge", "auto").stdout, csv);
  assert.equal(run("--edge", "nope").status, 1);
  writeFileSync(saved, "\uFEFF" + csv.trimEnd().replaceAll("\r\n", "\n"));
  const checked = run("--check", saved, "--out", out);
  assert.equal(checked.status, 0, checked.stderr);
  assert.equal(checked.stdout, "");
  assert.equal(readFileSync(out, "utf8"), csv);
  writeFileSync(out, "keep");
  assert.equal(run("--out", out).status, 1);
  assert.equal(readFileSync(out, "utf8"), "keep");
});

test("compact archived captures keep the post-decimation rate and a failed channel stays a gap", async t => {
  const { archive, run } = fixture(t);
  const p = { ...pair(), boxcar: 12, correction: 1.0004 };
  const bad = { ...p, sequence: 10, ch2: p.ch2.slice() };
  bad.ch2[0] = 0;
  writeFileSync(archive, Buffer.concat([member(p), member(bad)]));
  const [clean, clipped] = await replay(archive);
  assert.equal(clean.boxcar, 12);
  assert.equal(clean.ch2.hz, 1000);
  assert.equal(clipped.ch1.duty, 25);
  assert.equal(clipped.ch2.reason, "clipping");
  assert.equal(clipped.phase_deg, null);
  const result = run();
  assert.equal(result.status, 0);
  assert.match(result.stdout, /10;64000;12;0;;;true;.*;false;clipping;/);
  assert.match(result.stderr, /1 из 2/);
});

test("bad metadata, missing inputs and non-uint16 values cannot be silently converted", async t => {
  const { archive } = fixture(t);
  const p = pair(), q = pair(9);
  for (const change of [
    { sequence: 8 }, { sequence: 7 }, { sequence: 2 ** 32 }, { sequence: undefined },
    { hz: 1001 }, { hz: null }, { rate: "64000" }, { rate: 3999 }, { rate: 19e9 + 1 },
    { scale1: 0 }, { scale2: -1 }, { zero1: null }, { zero2: 2 ** 40 }, { correction: -1 },
    { boxcar: 0 }, { boxcar: 51 }, { boxcar: 1.5 }, { boxcar: undefined },
    { ch1: undefined }, { ch2: null }, { ch1: [] }, { ch2: p.ch2.slice(1) },
    { ...pair(9, 15) }, { ...pair(9, 4021), boxcar: 50 },
    ...[-1, 65536, 1.5, "12", null].map(x => ({ ch2: [x, ...p.ch2.slice(1)] }))
  ]) {
    writeFileSync(archive, Buffer.concat([member(p), member({ ...q, ...change })]));
    await assert.rejects(replay(archive), /Пара 2\./);
  }
});

test("gzip corruption, incomplete lines and oversized inputs fail before output", async t => {
  const { archive, path, run } = fixture(t);
  const good = member(pair()), second = member(pair(9));
  second[second.length - 8] ^= 1; // CRC32
  for (const data of [Buffer.alloc(0), Buffer.from("not gzip"), gzipSync(""), gzipSync("{\n"),
    gzipSync(JSON.stringify(pair())), good.subarray(0, -2), Buffer.concat([good, second])]) {
    writeFileSync(archive, data);
    await assert.rejects(replay(archive));
  }
  const out = path("broken.csv"), result = run("--out", out);
  assert.equal(result.status, 1);
  assert.equal(result.stdout, "");
  assert.equal(existsSync(out), false);
  writeFileSync(archive, good);
  await assert.rejects(replay(archive, { maxCompressedBytes: good.length - 1 }), /размером/);
  await assert.rejects(replay(archive, { maxExpandedBytes: line(pair()).length - 1 }), /распакованного/);
  assert.equal((await replay(archive, { maxCompressedBytes: good.length, maxExpandedBytes: line(pair()).length })).length, 1);
  writeFileSync(archive, member(pair(20, 201000)));
  assert.equal((await replay(archive))[0].ch1.duty, 25);
  writeFileSync(archive, gzipSync(" ".repeat(2_417_000)));
  await assert.rejects(replay(archive), /длинная строка/);
  const rows = Array.from({ length: 481 }, (_, i) => line(pair(i, 16)));
  writeFileSync(archive, gzipSync(rows.join("")));
  await assert.rejects(replay(archive), /480/);
  writeFileSync(archive, gzipSync(rows.slice(0, 480).join("")));
  assert.equal((await replay(archive)).length, 480);
});

test("verification reports a changed header, row count, missing field or mismatched value", t => {
  const { archive, path, run } = fixture(t);
  writeFileSync(archive, member(pair()));
  const saved = path("pulse.csv"), out = path("copy.csv");
  const csv = run().stdout;
  for (const [invalid, reason] of [
    [csv.replace("CH2_duty", "CH1_duty"), /заголовок/],
    [csv.split("\r\n")[0], /число пар/],
    [csv.replace(";75;", ";"), /число полей/],
    [csv.replace(";75;", ";25;"), /Пара 1\. Не совпадает поле CH2_duty/],
    [csv.replace(";-90;", ";;"), /phase_deg/],
    ["x".repeat(1024 * 1024 + 1), /1 МиБ/]
  ]) {
    writeFileSync(saved, invalid);
    const result = run("--check", saved, "--out", out);
    assert.equal(result.status, 1);
    assert.match(result.stderr, reason);
    assert.equal(result.stdout, "");
    assert.equal(existsSync(out), false);
  }
  for (const args of [["--out", out, "--out", out], ["--check", ""], ["--hz", "10"], ["extra.gz"]])
    assert.equal(run(...args).status, 1);
  assert.equal(existsSync(out), false);
});
