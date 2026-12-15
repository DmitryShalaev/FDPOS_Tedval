// The WebUSB surface is virtual. All EP0 responses, including FDSS and
// rejected requests, come from the ARM image via plus.pc_bridge.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { delimiter } from "node:path";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";

const local = path => fileURLToPath(new URL(path, import.meta.url));

export function bridge(t) {
  const python = process.env.PYTHON || "python";
  const env = { ...process.env, PYTHONPATH: [local("../local/plus/pylib"), process.env.PYTHONPATH]
    .filter(Boolean).join(delimiter) };
  const child = spawn(python, ["-B", "-m", "plus.pc_bridge"], { cwd: local("."), env, windowsHide: true });
  let errors = "";
  child.stderr.setEncoding("utf8").on("data", s => { errors += s; });
  child.stdin.on("error", e => { errors += e.message; });
  child.on("error", e => { errors += e.message; });
  const closed = new Promise(resolve => child.on("close", resolve));
  const lines = createInterface({ input: child.stdout, crlfDelay: Infinity })[Symbol.asyncIterator]();
  t.after(async () => {
    child.stdin.end();
    const timer = setTimeout(() => child.kill(), 5000);
    const exit = await closed;
    clearTimeout(timer);
    assert.equal(exit, 0, errors);
  });
  return async request => {
    child.stdin.write(JSON.stringify(request) + "\n");
    const line = await lines.next();
    assert.ok(!line.done, "ARM bridge closed. " + errors);
    if (line.value === "-") return null;
    const bytes = Buffer.from(line.value, "base64");
    return new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  };
}
