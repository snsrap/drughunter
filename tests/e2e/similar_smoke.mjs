// "Similar molecules" in the molecule detail, in a browser, against the real backend: the
// computing state with its cancel, neighbours with value / class / nothing by target kind, censored
// neighbours listed with their bound, the summary over comparable neighbours only (and the prompt
// when the assay is undeclared), the nearest-neighbour fallback and the empty state, opening a
// neighbour off the page and off the filter, arrow keys, and the narrow layout.
//
//   npm install                                  # playwright-core, once
//   node tests/e2e/similar_smoke.mjs [OUTDIR]
//   (or: npm run e2e:similar)
//
// Starts its own server (python serve.py, a free port, fresh directories) and stops it. PYTHON
// picks the interpreter that has drughunter installed; CHROME_BIN the browser. Exits non-zero if
// anything fails or the page logged an error.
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
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "dh-similar-smoke-"));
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
const context = await browser.newContext({ viewport: { width: 1400, height: 900 }, colorScheme: "light" });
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
const tc = sel => page.locator(sel).first().textContent();
const shot = async (name, sel) => { if (OUT) await page.locator(sel).screenshot({ path: path.join(OUT, "similar-" + name + ".png") }); };
const hasText = (sel, t, ms = 60000) => page.waitForFunction(([s, x]) => (document.querySelector(s) || {}).textContent?.includes(x), [sel, t], { timeout: ms });
const api = (p, body) => fetch(BASE + p, body ? { method: "POST", headers: { "content-type": "application/json", origin: BASE }, body: JSON.stringify(body) } : {}).then(r => r.json());
const detailRow = async () => +/row id (\d+)/.exec(await tc("#mol-detail .sub"))[1];

// Open a CSV through the resolution dialog. `pick` fills the dialog; `n` is the row count to wait for.
async function openCsv(file, n, pick) {
  await page.setInputFiles("#ds-file", file);
  await page.waitForSelector("#datadlg[open]");
  await pick();
  await page.click("#dd-go");
  await page.waitForFunction(() => !document.getElementById("datadlg").open, null, { timeout: 60000 });
  await page.waitForFunction(c => document.getElementById("ds-n").textContent === c + " rows", n, { timeout: 60000 });
  await page.waitForSelector("#mol-grid .mcard", { timeout: 60000 });
  return page.url().split("/").pop().split("?")[0];
}
const cddTarget = assay => async () => {
  await page.selectOption("#dd-target", "4");
  await page.check("input[name=dd-kind][value=regression]");
  await page.selectOption("#dd-qualifier", "5");
  await page.selectOption("#dd-units", "u:nM");
  await page.check("input[name=dd-transform][value=pki]");
  if (assay !== undefined) await page.selectOption("#dd-assay", assay);
};
const open = row => page.locator(`#mol-grid .mcard[data-row='${row}']`).click();
const section = () => page.locator("#mol-similar");

await page.goto(BASE + "/ligands");
await page.waitForFunction(() => document.getElementById("version").textContent.startsWith("v"), null, { timeout: 60000 });

// ---- the CDD export, assay not declared -----------------------------------------------------------------
console.log("regression target, assay undeclared: computing state, cancel, neighbours");
const ID = await openCsv(CDD, 106, cddTarget());
// Hold the preparation back, so the computing state can be seen and cancelled.
let hold = true;
await page.route("**/api/dataset/similarity/prepare", async route => { if (hold) await new Promise(r => setTimeout(r, 2500)); await route.continue(); });
await open(20);
await hasText("#mol-similar", "Preparing the fingerprints");
check("a computing state with a cancel button is shown while the fingerprints are prepared", await page.locator("#sim-cancel").isVisible());
await page.click("#sim-cancel");
await hasText("#mol-similar", "Cancelled");
check("cancelling stops the wait and offers to try again", await page.locator("#sim-retry").isVisible() && !(await page.locator("#sim-cancel").count()));
hold = false;
await page.click("#sim-retry");
await page.waitForSelector("#mol-similar .nbr", { timeout: 120000 });
const head = await tc("#mol-similar .simhead");
check("the header states the population, k and the measure", /^10 nearest of \d+ eligible molecules, Tanimoto on ECFP4/.test(head), head);
const count = await page.locator("#mol-similar .nbr").count();
check("at most k neighbours, each with a drawing and a similarity", count === 10 && (await page.locator("#mol-similar .nbr svg").count()) === 10 && /similarity 0\.\d\d/.test(await tc("#mol-similar .nbr")), String(count));
const sims = (await page.locator("#mol-similar .nsim").allTextContents()).map(t => +/(\d\.\d\d)/.exec(t)[1]);
check("ranked best first", sims.every((s, i) => i === 0 || sims[i - 1] >= s), sims.join(","));
check("each neighbour shows its measured value with units", /pKi \d/.test(await tc("#mol-similar .nbr .nval")), await tc("#mol-similar .nbr"));
const prompt = await tc("#mol-similar .simsum[data-kind=prompt]");
check("with the assay undeclared the figures are replaced by the declaration prompt", /not declared/.test(prompt) && !/mean/.test(await section().textContent()), prompt);
await shot("undeclared", "#mol-detail");

// A censored neighbour is listed with its bound, not as a number and not in a mean.
console.log("a censored neighbour");
const allRows = async id => (await Promise.all([0, 100].map(offset => api("/api/dataset/rows", { dataset_id: id, offset, limit: 100, sort: { key: "row_id", dir: "asc" }, filters: [], depict: false })))).flatMap(p => p.rows);
const censored = (await allRows(ID)).filter(r => r.censored).map(r => r.row_id);
check("the dataset has censored rows to find", censored.length >= 2, censored.join(","));
let nearCensored = null, nearAnswer = null;
for (let id = 0; id < 106 && nearCensored === null; id += 10) {
  const ids = Array.from({ length: 10 }, (_, i) => id + i).filter(i => i < 106 && !censored.includes(i));
  for (const rid of ids) {
    const a = await api("/api/dataset/similarity/molecule", { dataset_id: ID, row_id: rid, k: 10 });
    if (a.neighbours && a.neighbours.some(n => n.members.some(m => m.state === "censored"))) { nearCensored = rid; nearAnswer = a; break; }
  }
}
check("some molecule has a censored neighbour", nearCensored !== null);
await page.click("#mol-f-tog");
await page.selectOption("#mol-f-key", "row_id");
await page.selectOption("#mol-f-op", "eq");
await page.fill("#mol-f-val", String(nearCensored));
await page.click("#mol-f-add");
await hasText("#mol-range", "1–1 of 1");
await open(nearCensored);
await hasText("#mol-similar", "(censored)");
const censoredLine = (await page.locator("#mol-similar .nval.off").allTextContents()).find(t => /censored/.test(t));
check("the censored neighbour is listed with its qualifier and says it is censored", /[<>]\s*\d.*\(censored\)/.test(censoredLine || ""), censoredLine);

// Off the page and off the filter: a neighbour is opened whatever the page shows.
console.log("selecting a neighbour that is off the page and off the filter");
const target = nearAnswer.neighbours[0];
const before = await detailRow();
await page.locator(`#mol-similar .nbr[data-row='${target.row_id}']`).click();
await page.waitForFunction(r => /row id (\d+)/.exec(document.querySelector("#mol-detail .sub").textContent)[1] === String(r), target.row_id);
check("the neighbour opens although the filter shows only one other row", (await detailRow()) === target.row_id && before === nearCensored && (await page.locator("#mol-grid .mcard").count()) === 1, String(await detailRow()));
await page.waitForSelector("#mol-similar .nbr");
check("and shows its own neighbours", (await page.locator("#mol-similar .nbr").count()) > 0 && (await page.locator("#mol-detail .mdepict.big svg").count()) === 1);
await page.click("#mol-chips .chip");
await hasText("#mol-range", "1–50 of 106");

// Arrow keys keep stepping through the page.
await open(30);
await page.waitForSelector("#mol-similar .nbr");
await page.locator("#mol-detail").click({ position: { x: 4, y: 4 } });
await page.keyboard.press("ArrowRight");
await page.waitForFunction(() => /row id 31\b/.test(document.querySelector("#mol-detail .sub").textContent));
check("the arrow keys still step to the next ligand", (await detailRow()) === 31);
await page.keyboard.press("ArrowLeft");
await page.waitForFunction(() => /row id 30\b/.test(document.querySelector("#mol-detail .sub").textContent));
check("and back", (await detailRow()) === 30);

// ---- the same data with one declared assay --------------------------------------------------------------
console.log("assay declared: the summary over comparable neighbours");
const ID2 = await openCsv(CDD, 106, cddTarget("-2"));
await open(20);
await page.waitForSelector("#mol-similar .simsum[data-kind=numbers]", { timeout: 120000 });
const sum = await tc("#mol-similar .simsum");
check("the summary names n, the neighbours listed, mean, spread and the assay", /n = \d+ comparable of 10 listed · mean pKi [\d.]+ · SD [\d.]+ · range/.test(sum) && /assay: every row declared one assay/.test(sum), sum);
const a20 = await api("/api/dataset/similarity/molecule", { dataset_id: ID2, row_id: 20, k: 10 });
const exact = a20.neighbours.filter(n => n.members.some(m => m.comparable)).length;
check("n counts the comparable neighbours only", new RegExp("n = " + exact + " comparable").test(sum), `${exact} in ${sum}`);
await shot("declared", "#mol-detail");
// A molecule whose neighbours include a bound: the summary says what it left out.
const cs = await api("/api/dataset/similarity/molecule", { dataset_id: ID2, row_id: nearCensored, k: 10 });
check("a bound is counted as left out, not averaged (server marks it not comparable)", cs.neighbours.some(n => n.members.some(m => m.state === "censored" && !m.comparable)));

// ---- no target, and the empty and fallback states ------------------------------------------------------
console.log("no target; nearest neighbour below the threshold; no other structure");
const FAR = path.join(tmp, "far.csv");
fs.writeFileSync(FAR, "name,smiles\nethanol,CCO\nclopidogrel-ish,Clc1ccc(cc1)C(=O)Nc1ccc2ccccc2c1C(=O)OC\nbroken,C(C(\n");
const noTarget = async () => { await page.selectOption("#dd-target", "-1"); };
await openCsv(FAR, 3, noTarget);
await open(0);
await page.waitForSelector("#mol-similar .nbr", { timeout: 120000 });
const far = await section().textContent();
check("below the display threshold the nearest is shown alone and labelled", (await page.locator("#mol-similar .nbr").count()) === 1 && /Nothing reaches a similarity of 0\.30/.test(far), far);
check("with no target there are structure and similarity only, with the reason", /no target/.test(far) && (await page.locator("#mol-similar .nval").count()) === 0, far);
check("the one nearest neighbour is the other valid structure, not the broken row", /clopidogrel/.test(await tc("#mol-similar .nbr .mname")));
await open(2);
await hasText("#mol-similar", "no valid structure");
check("a row with no structure has no neighbours and says why", /has no valid structure/.test(await section().textContent()));
const ONE = path.join(tmp, "one.csv");
fs.writeFileSync(ONE, "name,smiles\nethanol,CCO\n");
await openCsv(ONE, 1, noTarget);
await open(0);
await hasText("#mol-similar", "No neighbours");
check("a dataset with one valid structure shows the empty state", /No neighbours: no other valid structure/.test(await section().textContent()) && (await page.locator("#mol-similar .nbr").count()) === 0);

// ---- classification -------------------------------------------------------------------------------------
console.log("classification target: labels and class composition");
const CLS = path.join(tmp, "cls.csv");
fs.writeFileSync(CLS, "name,smiles,active\na,CCO,1\nb,CCCO,1\nc,CCCCO,0\nd,CCCCCO,1\ne,c1ccccc1,0\n");
await openCsv(CLS, 5, async () => {
  await page.selectOption("#dd-target", "2");
  await page.check("input[name=dd-kind][value=classification]");
  await page.selectOption("#dd-positive", "1");
  await page.selectOption("#dd-assay", "-2");
});
await open(0);
await page.waitForSelector("#mol-similar .simsum[data-kind=classes]", { timeout: 120000 });
const cl = await section().textContent();
check("neighbours show a class label and the summary the class counts and majority", /majority/.test(cl) && /n = 3 comparable of 3 listed/.test(cl) && /class 1: 2, class 0: 1/.test(cl) && !/mean/.test(cl), cl);
await shot("classification", "#mol-detail");

// ---- narrow layout, and the page's own hygiene -----------------------------------------------------------
console.log("narrow layout");
await page.setViewportSize({ width: 600, height: 900 });
await open(0);
await page.waitForSelector("#mol-similar .nbr");
const widths = await page.evaluate(() => ({ doc: document.documentElement.scrollWidth, win: window.innerWidth, nbr: document.querySelector("#mol-similar .nbr").getBoundingClientRect().width, det: document.getElementById("mol-detail").clientWidth }));
check("no horizontal page scroll and the neighbours fit the detail", widths.doc <= widths.win && widths.nbr <= widths.det, JSON.stringify(widths));
await shot("narrow", "#mol-detail");
check("the page asked for nothing outside its own server", external.length === 0, external.join(", "));
await browser.close();
server.kill();
fs.rmSync(tmp, { recursive: true, force: true });
if (problems.length) console.log("page problems:\n  " + problems.join("\n  "));
if (failures.length || problems.length) { console.log(`\n${failures.length} check(s) failed, ${problems.length} page problem(s)`); process.exit(1); }
console.log("\nall checks passed");
