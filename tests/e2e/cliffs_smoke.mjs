// Activity cliffs, in a browser, against the real backend: open the view on a hand-built dataset,
// read the ranked pairs and what was left out, select a pair and see the two structures side by
// side with the differing atoms highlighted, select a pair whose comparison exceeds its time
// limit and see it labelled partial, see the declaration prompt for an undeclared dataset, and
// keep the narrow layout whole.
//
//   npm install                                  # playwright-core, once
//   node tests/e2e/cliffs_smoke.mjs [OUTDIR]
//   (or: npm run e2e:cliffs)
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
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "dh-cliffs-smoke-"));

const CORE = o => `CC(=O)Nc1ccc(${o})cc1C(=O)NCc1ccccc1`;
const CSV = [
  "smiles,pki,qual,assay",
  `${CORE("OC")},9.0,,A`,
  `${CORE("OCC")},5.5,,A`,
  `CC(=O)Nc1ccc(OC)cc1C(=O)NCc1ccccc1F,8.8,,A`,
  `CC(=O)Nc1ccc(OC)cc1C(=O)NCc1ccccc1Cl,5.0,>,A`,
  `C[C@H](N)C(=O)Nc1ccccc1,8.0,,A`,
  `C[C@@H](N)C(=O)Nc1ccccc1,5.0,,A`,
  `${CORE("OC")},9.2,,A`,
  `${CORE("OC")},4.0,,B`,
  `${CORE("OCCC")},9.5,,C`,
].join("\n") + "\n";
const SLOW_A = "C1CC2CCC1C2C1CC2CCC1C2C1CC2CCC1C2C1CC2CCC1C2C1CC2CCC1C2";
const SLOW_B = "C1CC2CCC1C2C1CC2CCC1C2C1CC2CCC1C2C1CC2CCC1C2CC1CC2CCC1C2";
const SLOW = `smiles,pki,qual\n${SLOW_A},9,\n${SLOW_B},5,\n`;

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
const api = (p, body) => fetch(BASE + p, body ? { method: "POST", headers: { "content-type": "application/json", origin: BASE }, body: JSON.stringify(body) } : {}).then(r => r.json());
async function dataset(name, data, choices) {
  const staged = await api("/api/dataset/upload", { name, data });
  const ready = await api("/api/dataset/resolve", { dataset_id: staged.dataset_id, structure_column: "smiles", target_column: "pki", target_kind: "regression", source_units: "pKi", transform: "identity", ...choices });
  if (!ready.dataset_id || ready.state !== "ready") throw new Error("could not make the dataset: " + JSON.stringify(ready));
  return ready.dataset_id;
}

const browser = await chromium.launch({ executablePath: process.env.CHROME_BIN || undefined, args: ["--use-gl=swiftshader", "--enable-unsafe-swiftshader"] });
const context = await browser.newContext({ viewport: { width: 1400, height: 1000 }, colorScheme: "light" });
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
const text = sel => page.locator(sel).first().innerText();
const hasText = (sel, t, ms = 60000) => page.waitForFunction(([s, x]) => (document.querySelector(s) || {}).textContent?.includes(x), [sel, t], { timeout: ms });
const shot = async (name, sel) => { if (OUT) await page.locator(sel).screenshot({ path: path.join(OUT, "cliffs-" + name + ".png") }); };

console.log("open a dataset with a declared assay");
const ID = await dataset("cliffs.csv", CSV, { assay_column: "assay", qualifier_column: "qual" });
await page.goto(BASE + "/ligands/" + ID);
await page.waitForSelector("#cl-panel:not([hidden])", { timeout: 60000 });
await page.fill("#cl-sim", "0.5");
await page.click("#cl-go");
await page.waitForSelector("#cl-result .clrows", { timeout: 90000 });
const head = await text("#cl-result .clhead");
check("the headline names its population and the thresholds", /2 cliffs among \d+ comparable pairs/.test(head) && head.includes("similarity ≥ 0.50"), head);
const ranked = await page.locator("#cl-result .clrows").first().locator("tbody tr").allInnerTexts();
check("the pairs are ranked by SALI, best first", ranked.length === 2 && /^1\s/.test(ranked[0]) && /3\.60/.test(ranked[0]) && /3\.30/.test(ranked[1]), ranked.join(" | "));
const body = await text("#cl-result");
check("excluded pairs are counted with reasons", /censored/.test(body) && /different assay/.test(body) && /left out as not comparable/.test(body));
check("a pair the fingerprint cannot tell apart is listed apart, with no SALI", /Indistinguishable by ECFP4, different structures/.test(body) && /no SALI/.test(body) && /Not duplicates/.test(body));
check("replicates of one canonical structure are shown for data quality", /Same canonical structure/.test(body) && /rows 0, 6, 7/.test(body));
check("the pair search is stated complete", /pairs at or above the minimum similarity were examined/.test(body));

console.log("select a pair");
await page.locator("#cl-result .clpick").first().click();
await page.waitForSelector("#cl-compare:not([hidden]) .clfigs .clsvg svg", { timeout: 60000 });
await hasText("#cl-compare", "Common substructure");
const cmp = await text("#cl-compare");
check("two structures are drawn, with the matching rule recorded", (await page.locator("#cl-compare .clsvg svg").count()) === 2 && /time limit 5 s/.test(cmp) && /rings only to rings/.test(cmp), cmp.slice(0, 200));
const svgs = await page.locator("#cl-compare .clsvg").evaluateAll(els => els.map(e => e.innerHTML));
check("the atoms that differ are highlighted (the methoxy side has none: its atoms are all shared)", svgs.length === 2 && svgs.some(s => /#E56000|rgb\(229, ?96, ?0\)/i.test(s)), svgs.map(s => s.length).join(","));
check("no model overlay is invented when no model was applied", /No model has been applied/.test(cmp));
check("the pair is captioned with its row and measurement", /row 0 · 9\.10/.test(cmp) && /row 1 · 5\.50/.test(cmp), cmp);
await shot("pair", "#cl-panel");

console.log("the narrow layout keeps working");
await page.setViewportSize({ width: 700, height: 900 });
await page.waitForTimeout(200);
const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
const stacked = await page.locator("#cl-compare figure").evaluateAll(els => els.length === 2 && Math.abs(els[0].getBoundingClientRect().left - els[1].getBoundingClientRect().left) < 4);
check("no horizontal page scroll at 700px", overflow <= 1, String(overflow));
check("the two structures stack at 700px", stacked);
await shot("narrow", "#cl-panel");
await page.setViewportSize({ width: 1400, height: 1000 });

console.log("a comparison that exceeds its time limit is labelled partial");
const SID = await dataset("slow.csv", SLOW, { assay_single: true, qualifier_column: null });
await page.goto(BASE + "/ligands/" + SID);
await page.waitForSelector("#cl-panel:not([hidden])", { timeout: 60000 });
await page.fill("#cl-sim", "0.3");
await page.click("#cl-go");
await page.waitForSelector("#cl-result .clpick", { timeout: 90000 });
await page.locator("#cl-result .clpick").first().click();
await page.waitForSelector("#cl-compare .cllabel", { timeout: 60000 });
const slow = await text("#cl-compare");
check("the result says partial and that it is the best found so far", /partial/i.test(await text("#cl-compare .cllabel")) && /best common substructure found so far/.test(slow), slow.slice(0, 300));
check("a partial comparison still draws both structures", (await page.locator("#cl-compare .clsvg svg").count()) === 2);

console.log("an undeclared dataset shows the declaration prompt");
const UID = await dataset("undeclared.csv", CSV, { qualifier_column: "qual" });
await page.goto(BASE + "/ligands/" + UID);
await page.waitForSelector("#cl-result .sempty", { timeout: 60000 });
const prompt = await text("#cl-result");
check("the prompt asks for the declaration and lists no pairs", /Declare the assay/.test(prompt) && (await page.locator("#cl-result .clpick").count()) === 0, prompt);

check("the page asked for nothing outside its own server", external.length === 0, external.join(", "));
await browser.close();
server.kill();
fs.rmSync(tmp, { recursive: true, force: true });
if (problems.length) console.log("page problems:\n  " + problems.join("\n  "));
if (failures.length || problems.length) { console.log(`\n${failures.length} check(s) failed, ${problems.length} page problem(s)`); process.exit(1); }
console.log("\nall checks passed");
