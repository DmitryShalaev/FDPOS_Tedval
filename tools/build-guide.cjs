// Print the field guides with the same project-local browser as the simulator.
"use strict";
const path = require("node:path");
const fs = require("node:fs/promises");
const { pathToFileURL } = require("node:url");
const { parseArgs } = require("node:util");

const root = path.resolve(__dirname, "..");
const runtime = path.join(root, "local/tools/simulator");
const { chromium } = require(path.join(runtime, "playwright-core"));

const version = "v0.2.7";
const outputDir = path.join(root, "build", "guides");
const sections = [
  "start", "math", "move", "eyes", "fft", "shortcut", "styles", "measure", "crowded",
  "zoom", "readings", "light", "capture", "profiles", "system", "usb", "viewer",
  "control", "waiting", "performance", "install"
];

async function printGuide(browser, lang) {
  const source = path.join(__dirname, `guide-full-${version}-${lang}.html`);
  const output = path.join(outputDir, `FDPOS_Tedval_${version}_${lang.toUpperCase()}.pdf`);
  const [features, usb] = await Promise.all([
    fs.readFile(path.join(__dirname, `guide-features-${lang}.html`), "utf8"),
    fs.readFile(path.join(__dirname, `guide-usb-${version}-${lang}.html`), "utf8"),
  ]);
  const page = await browser.newPage();
  const scriptErrors = [];
  page.on("pageerror", error => scriptErrors.push(error.message));
  try {
    await page.route(/^https?:\/\//i, route => route.abort());
    await page.addInitScript(({features, usb}) => {
      window.guideFeatures = features;
      window.usbPages = usb;
    }, {features, usb});
    await page.goto(pathToFileURL(source).href);
    if (scriptErrors.length) throw Error(scriptErrors.join("\n"));
    if (!(await page.title()).includes(version) || await page.locator("html").getAttribute("lang") !== lang) {
      throw new Error("Unexpected guide edition in " + source);
    }
    const pages = await page.locator("section.sheet").evaluateAll(items => items.map(item => item.id));
    if (pages.join() !== sections.join()) throw Error("Unexpected guide order: " + pages.join());
    const toc = await page.locator('nav.toc a[href^="#"]').evaluateAll(links => links.map(a => a.hash.slice(1)));
    if (toc.join() !== sections.slice(1).join()) throw Error("Missing guide links: " + toc.join());
    for (const id of ["shortcut", "light"]) {
      if (await page.locator(`#${id} figure[data-view='0 0 1022 600']`).count() !== 1) {
        throw Error("Missing full instrument view in " + id);
      }
    }
    const assetNames = await page.locator("svg image").evaluateAll(images =>
      [...new Set(images.map(image => image.getAttribute("href")))]
    );
    if (!assetNames.length) throw new Error("Guide has no screenshots: " + source);
    // Embed the LCD images so they also print under a restricted file origin.
    const images = {};
    for (const asset of assetNames) {
      const file = path.resolve(path.dirname(source), asset);
      images[asset] = "data:image/png;base64," + (await fs.readFile(file)).toString("base64");
    }
    await page.evaluate(async images => {
      for (const image of document.querySelectorAll("svg image")) {
        image.setAttribute("href", images[image.getAttribute("href")]);
      }
      await Promise.all(Object.values(images).map(data => {
        const test = new Image();
        test.src = data;
        return test.decode();
      }));
      await document.fonts.ready;
    }, images);
    await page.emulateMedia({media:"print"});
    const errors = await page.evaluate(() => Array.from(document.querySelectorAll(".sheet")).flatMap((sheet, i) => {
      const bounds = sheet.getBoundingClientRect();
      const limit = sheet.querySelector("footer").getBoundingClientRect().top - 4;
      const out = [];
      const nav = sheet.querySelector(".from-stock");
      const summary = sheet.querySelector(".cover-footline");
      if (nav && summary && nav.getBoundingClientRect().bottom + 4 > summary.getBoundingClientRect().top) {
        out.push("Contents overlap the cover credits on page " + (i + 1));
      }
      for (const el of sheet.querySelectorAll("h1,h2,h3,p,figcaption,figure,li,aside,nav,.file")) {
        const r = el.getBoundingClientRect();
        if (r.bottom > limit || r.right > bounds.right || r.left < bounds.left) {
          out.push("page "+(i+1)+" "+el.tagName+" "+el.textContent.slice(0,40)+" bottom="+r.bottom.toFixed(1)+" limit="+limit.toFixed(1));
        }
      }
      return out;
    }));
    if (errors.length) throw Error(errors.join("\n"));
    await page.pdf({path:output, printBackground:true, preferCSSPageSize:true, tagged:true, outline:true});
    console.log(output);
  } finally { await page.close(); }
}

async function main() {
  const { positionals, values: {kind} } = parseArgs({
    options: { kind: {type:"string", default:"full"} },
    allowPositionals: true,
  });
  const languages = ["en", "ru"];
  if (positionals[0] === version) positionals.shift();
  if (kind !== "full" || positionals.length > 1 || positionals.some(lang => !languages.includes(lang))) {
    throw new Error(`Usage: node tools/build-guide.cjs [${version}] [en|ru] [--kind full]`);
  }
  await fs.mkdir(outputDir, {recursive:true});
  const browser = await chromium.launch({
    executablePath: path.join(runtime, "edge/msedge.exe"), headless:true,
    args:["--disable-background-networking", "--no-first-run"]
  });
  try {
    for (const lang of positionals.length ? positionals : languages) await printGuide(browser, lang);
  } finally { await browser.close(); }
}
main().catch(error => { console.error(error); process.exitCode = 1; });
