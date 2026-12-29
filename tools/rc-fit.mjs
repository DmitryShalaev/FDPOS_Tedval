// node tools/rc-fit.mjs points.json
// Offline comparison with a one-pole RC response, CH2 / CH1, lag negative.
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
import { decodeReference } from "../web/bode-files.mjs";
import { fitRC } from "../web/rc-model.mjs";

export { fitRC };

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  try {
    if (process.argv.length !== 3) throw new Error("node tools/rc-fit.mjs points.json");
    const text = readFileSync(process.argv[2], "utf8").replace(/^\uFEFF/, "");
    const input = JSON.parse(text);
    const { points, source } = input?.format === "FDPOS.Bode.Reference" ? decodeReference(text) :
      Array.isArray(input) ? { points: input } : input;
    console.log(JSON.stringify({ source, ...fitRC(points) }, null, 2));
  } catch (error) {
    console.error(error.message);
    process.exitCode = 1;
  }
}
