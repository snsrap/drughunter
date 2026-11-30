// The chemical-space map in a browser, against the real backend: open a dataset, open the map,
// hover (the structure), click (the same row the grid opens), filter (points dim, none go),
// colour by target, then by a registered model's prediction and residual (each its own legend),
// and keep the narrow layout working.
//
//   npm install                                  # playwright-core, once
//   node tests/e2e/space_smoke.mjs [OUTDIR]
//   (or: npm run e2e:space)
//
// Starts its own server (python serve.py, a free port, fresh dataset and registry directories)
// and stops it. PYTHON picks the interpreter that has drughunter installed; CHROME_BIN the browser.
// Exits non-zero if anything fails or the page logged an error.
import { chromium } from "playwright-core";
import { spawn } from "node:child_process";
import fs from "node:fs";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..");
const OUT = process.argv[2];
if (OUT) fs.mkdirSync(OUT, { recursive: true });
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "dh-space-smoke-"));
const CDD = path.join(ROOT, "tests/ligandbench/data/cdd_export_hiv1_protease.csv");

const freePort = () => new Promise(res => {
  const s = net.createServer().listen(0, "127.0.0.1", () => { const p = s.address().port; s.close(() => res(p)); });
});
const port = await freePort();
const server = spawn(process.env.PYTHON || "python", ["serve.py", String(port), "--no-open"], {
  cwd: ROOT, stdio: "ignore",
  env: { ...process.env, PV_DATASET_DIR: path.join(tmp, "datasets"), PV_PROJECT_DIR: path.join(tmp, "projects"), PV_EXPERIMENT_DIR: path.join(tmp, "experiments") },
});
const BASE = `http://127.0.0.1:${port}`;
for (let i = 0; ; i++) {
  try { if ((await fetch(BASE + "/api/status")).ok) break; } catch {}
  if (i > 240) { server.kill(); throw new Error("the server did not start"); }
  await new Promise(r => setTimeout(r, 500));
}

const browser = await chromium.launch({ executablePath: process.env.CHROME_BIN || undefined, args: ["--use-gl=swiftshader", "--enable-unsafe-swiftshader"] });
// reducedMotion: the map has none, and the page must work with it asked for.
const context = await browser.newContext({ viewport: { width: 1400, height: 1000 }, colorScheme: "light", reducedMotion: "reduce" });
const page = await context.newPage();
const problems = [], failures = [], external = [];
page.on("console", m => { if (m.type() === "error" && !/^Failed to load resource/.test(m.text())) problems.push(m.text()); });
page.on("pageerror", e => problems.push("pageerror: " + e.message));
page.on("response", r => { const u = r.url(); if (r.status() >= 400 && !u.endsWith("/favicon.ico") && !u.includes("/api/dataset?")) problems.push(r.status() + " " + u); });
await context.route(u => !u.href.startsWith("http://127.0.0.1"), route => {
  if (!/(^|\.)(googleapis|gstatic)\.com$/.test(new URL(route.request().url()).hostname)) external.push(route.request().url());
  return route.abort();
});
const check = (name, ok, detail = "") => { if (!ok) failures.push(name + (detail ? " -- " + detail : "")); console.log((ok ? "  ok   " : "  FAIL ") + name + (ok ? "" : "  " + detail)); };
const hasText = (sel, t, ms = 60000) => page.waitForFunction(([s, x]) => (document.querySelector(s) || {}).textContent?.includes(x), [sel, t], { timeout: ms });
const attrOf = (sel, a) => page.locator(sel).first().getAttribute(a);
const api = (p, body) => fetch(BASE + p, body ? { method: "POST", headers: { "content-type": "application/json", origin: BASE }, body: JSON.stringify(body) } : {}).then(r => r.json());
const shot = async (name, sel) => { if (OUT) await page.locator(sel).screenshot({ path: path.join(OUT, "space-" + name + ".png") }); };

console.log("open the dataset");
await page.goto(BASE + "/ligands?profile=tiny");
await page.waitForFunction(() => document.getElementById("version").textContent.startsWith("v"), null, { timeout: 60000 });
await page.setInputFiles("#ds-file", CDD);
await page.waitForSelector("#datadlg[open]");
await page.selectOption("#dd-target", "4");
await page.check("input[name=dd-kind][value=regression]");
await page.selectOption("#dd-qualifier", "5");
await page.selectOption("#dd-units", "u:nM");
await page.check("input[name=dd-transform][value=pki]");
await page.click("#dd-go");
await page.waitForFunction(() => !document.getElementById("datadlg").open, null, { timeout: 60000 });
await page.waitForSelector("#mol-grid .mcard", { timeout: 60000 });
const ID = page.url().split("/").pop().split("?")[0];

console.log("the map is closed until it is opened");
check("the panel is there, closed, and nothing was prepared", await page.locator("#map-panel.closed").count() === 1 && (await api("/api/dataset/similarity?dataset_id=" + ID)).fingerprints.state === "absent");
await page.click("#map-tog");
await page.waitForFunction(() => document.getElementById("map-canvas").dataset.state === "ready" && !document.getElementById("map-canvas").hidden, null, { timeout: 120000 });
const layout = await api("/api/dataset/space", { dataset_id: ID });
const nPoints = +await attrOf("#map-canvas", "data-points");
check("every structurally eligible molecule is a point", nPoints === layout.n_structures && nPoints > 50, `${nPoints} of ${layout.n_structures}`);
check("the axes are labelled as an embedding, with the variance explained", /Embedding: PCA/.test(await page.locator("#map-axes").textContent()) && /% of the variance/.test(await page.locator("#map-axes").textContent()));
check("the caption says how many structures were fitted", /distinct structures, all used to fit/.test(await page.locator("#map-fit").textContent()));
await page.waitForFunction(() => document.getElementById("map-canvas").dataset.colour);
check("coloured by the target, with a legend of its own range", /pKi|Ki/.test(await page.locator("#map-legend").textContent()) && await page.locator("#map-legend .lg-ramp").count() === 1, await page.locator("#map-legend").textContent());
await shot("target", "#map-panel");

console.log("hover shows the structure; a click opens the grid's row");
const canvas = page.locator("#map-canvas");
await canvas.focus();
await page.keyboard.press("ArrowRight");
await page.keyboard.press("ArrowRight");
const xy = (await attrOf("#map-canvas", "data-focus-xy")).split(",").map(Number);
const live = await page.locator("#map-live").textContent();
const rowId = +/row id (\d+)/.exec(live)[1];
check("the keyboard moves between points and says which row", rowId >= 0 && /Point 2 of /.test(live), live);
const box = await canvas.boundingBox();
await page.mouse.move(box.x + xy[0], box.y + xy[1]);
await page.waitForSelector("#map-tip:not([hidden]) .mdepict svg", { timeout: 10000 });
check("hovering draws the structure and names the row", (await page.locator("#map-tip").textContent()).includes("row id " + rowId));
await page.mouse.click(box.x + xy[0], box.y + xy[1]);
await page.waitForSelector("#mol-detail:not([hidden])", { timeout: 10000 });
check("the click opened the same row the grid's detail shows", (await page.locator("#mol-detail .sub").textContent()).includes("row id " + rowId), await page.locator("#mol-detail .sub").textContent());
check("and the map remembers which row is selected", +await attrOf("#map-canvas", "data-selected-row") === rowId);

console.log("the grid's filter dims points and removes none");
await page.click("#mol-f-tog");
await page.selectOption("#mol-f-key", "row_id");
await page.selectOption("#mol-f-op", "gte");
await page.fill("#mol-f-val", "60");
await page.click("#mol-f-add");
await page.waitForFunction(() => document.getElementById("map-canvas").dataset.matched !== "all", null, { timeout: 30000 });
const matched = +await attrOf("#map-canvas", "data-matched");
check("fewer points match, all are still on the map", matched > 0 && matched < nPoints && +await attrOf("#map-canvas", "data-points") === nPoints, `${matched} of ${nPoints}`);
await shot("filtered", "#map-panel");
await page.click("#mol-chips .chip");
await page.waitForFunction(() => document.getElementById("map-canvas").dataset.matched === "all", null, { timeout: 30000 });
check("removing the filter lights every point again", true);

console.log("a model's prediction and residual are colourings of their own");
await page.waitForSelector("#trn-panel:not([hidden])");
await page.click("#trn-go");
await page.waitForSelector("#trn-run-id", { timeout: 180000 });
await page.fill("#trn-register .reg-name", "Map model");
await page.click("#trn-register .reg-go");
await hasText("#trn-register .pdbq-msg", "Registered as");
await page.click("#pr-refresh");
await page.waitForFunction(() => document.querySelectorAll("#pr-model option").length > 1);
await page.selectOption("#pr-model", { label: (await page.locator("#pr-model option").allTextContents()).find(t => t.includes("Map model")) });
await page.click("#pr-go");
await page.waitForFunction(() => [...document.querySelectorAll("#map-colour option")].some(o => /Prediction: Map model/.test(o.textContent)), null, { timeout: 180000 });
const keyOf = () => attrOf("#map-canvas", "data-colour");
const targetKey = await keyOf();
await page.selectOption("#map-colour", { label: "Prediction: Map model" });
await page.waitForFunction(k => document.getElementById("map-canvas").dataset.colour && document.getElementById("map-canvas").dataset.colour !== k, targetKey, { timeout: 30000 });
const predKey = await keyOf();
check("the prediction has its own colouring and legend, labelled as a prediction", predKey !== targetKey && /predicted/i.test(await page.locator("#map-legend .lg-t").textContent()) && /not measurements/i.test(await page.locator("#map-legend").textContent()), await page.locator("#map-legend").textContent());
const predLegend = await page.locator("#map-legend .lg-r").textContent();
await page.selectOption("#map-colour", { label: "Residual: Map model" });
await page.waitForFunction(k => document.getElementById("map-canvas").dataset.colour && document.getElementById("map-canvas").dataset.colour !== k, predKey, { timeout: 30000 });
const resLegend = await page.locator("#map-legend .lg-r").textContent();
check("the residual has a diverging scale of its own, centred on zero", resLegend !== predLegend && /^-/.test(resLegend) && resLegend.includes("0"), `${resLegend} vs ${predLegend}`);
await shot("residual", "#map-panel");
await page.selectOption("#map-colour", { label: "Target: " + (await api("/api/dataset?id=" + ID)).target.column });
await page.waitForFunction(k => document.getElementById("map-canvas").dataset.colour === k, targetKey, { timeout: 30000 });
check("going back to the target brings back the target's own colouring", true);

console.log("the narrow layout");
await page.setViewportSize({ width: 600, height: 900 });
await page.waitForTimeout(500);
const narrow = await page.evaluate(() => ({ scroll: document.documentElement.scrollWidth, width: window.innerWidth, canvas: document.getElementById("map-canvas").getBoundingClientRect().width, legendBelow: document.getElementById("map-legend").getBoundingClientRect().top >= document.getElementById("map-canvas").getBoundingClientRect().bottom - 1 }));
check("no horizontal scroll, the canvas fits and the legend sits below it", narrow.scroll <= narrow.width && narrow.canvas <= narrow.width && narrow.canvas > 200 && narrow.legendBelow, JSON.stringify(narrow));
await shot("narrow", "#map-panel");
check("the page asked for nothing outside its own server", external.length === 0, external.join(", "));
await browser.close();
server.kill();
fs.rmSync(tmp, { recursive: true, force: true });
if (problems.length) console.log("page problems:\n  " + problems.join("\n  "));
if (failures.length || problems.length) { console.log(`\n${failures.length} check(s) failed, ${problems.length} page problem(s)`); process.exit(1); }
console.log("\nall checks passed");
