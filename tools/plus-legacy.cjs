// Run an existing arithmetic or ABI test against the packaged T10 bytes.
"use strict";
const vm = require("node:vm");
const fs = require("node:fs");
const path = require("node:path");
const plus = process.argv.includes("--plus");
const iso = "build/plus/DPOS350P_Plus_T10.iso";
function cpu(context) {
  if (!plus) return;
  const { installPlusCpu } = require("./plus-cpu.cjs");
  vm.runInContext("(" + installPlusCpu.toString() + ")()",context);
}
function image(legacy) {
  return plus ? iso : legacy;
}
function app(legacy) {
  if (!plus) return fs.readFileSync(legacy);
  return fs.readFileSync(path.join(__dirname,"..",iso)).subarray(0x51020,0xe6800);
}
module.exports={plus,cpu,image,app};
