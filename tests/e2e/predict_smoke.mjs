// Applying a registered model to a dataset, in a browser, against the real backend: train and
// register a model on a dataset with a target, open one with no target, pick the model, "Predict
// entire dataset", and sort, filter and inspect by the prediction; a dataset opened while a job
// is being polled is not touched by it; the predictions survive a reload, and outlive a deleted
// model, labelled.
//
//   npm install                                  # playwright-core, once
//   node tests/e2e/predict_smoke.mjs [OUTDIR]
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
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "dh-predict-smoke-"));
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
const problems = [], failures = [], external = [], posts = [];
page.on("console", m => { if (m.type() === "error" && !/^Failed to load resource/.test(m.text())) problems.push(m.text()); });
page.on("pageerror", e => problems.push("pageerror: " + e.message));
page.on("response", r => { const u = r.url(); if (r.status() >= 400 && !u.endsWith("/favicon.ico") && !u.includes("/api/dataset?")) problems.push(r.status() + " " + u); });
page.on("request", r => { if (r.method() === "POST" && /\/api\/dataset\/(predict|rows|explain)$/.test(new URL(r.url()).pathname)) posts.push({ path: new URL(r.url()).pathname, body: JSON.parse(r.postData() || "{}") }); });
await context.route(u => !u.href.startsWith("http://127.0.0.1"), route => {
  if (!/(^|\.)(googleapis|gstatic)\.com$/.test(new URL(route.request().url()).hostname)) external.push(route.request().url());
  return route.abort();
});
const check = (name, ok, detail = "") => { if (!ok) failures.push(name + (detail ? " -- " + detail : "")); console.log((ok ? "  ok   " : "  FAIL ") + name + (ok ? "" : "  " + detail)); };
const tc = sel => page.locator(sel).first().textContent();
const shot = async (name, sel) => { if (OUT) await page.locator(sel).screenshot({ path: path.join(OUT, "predict-" + name + ".png") }); };
const hasText = (sel, t, ms = 60000) => page.waitForFunction(([s, x]) => (document.querySelector(s) || {}).textContent?.includes(x), [sel, t], { timeout: ms });
const sortOptions = () => page.locator("#mol-sort-key option").allTextContents();
const api = (p, body) => fetch(BASE + p, body ? { method: "POST", headers: { "content-type": "application/json", origin: BASE }, body: JSON.stringify(body) } : {}).then(r => r.json());

async function openCsv(choices) {
  await page.setInputFiles("#ds-file", CDD);
  await page.waitForSelector("#datadlg[open]");
  await choices();
  await page.click("#dd-go");
  await page.waitForFunction(() => !document.getElementById("datadlg").open, null, { timeout: 60000 });
  await page.waitForSelector("#mol-grid .mcard", { timeout: 60000 });
  return page.url().split("/").pop();
}
const withTarget = async () => {
  await page.selectOption("#dd-target", "4");
  await page.check("input[name=dd-kind][value=regression]");
  await page.selectOption("#dd-qualifier", "5");
  await page.selectOption("#dd-units", "u:nM");
  await page.check("input[name=dd-transform][value=pki]");
};
const noTarget = async () => { await page.selectOption("#dd-target", "-1"); };

console.log("train and register a model");
await page.goto(BASE + "/ligands?profile=tiny");
await page.waitForFunction(() => document.getElementById("version").textContent.startsWith("v"), null, { timeout: 60000 });
await openCsv(withTarget);
await page.waitForSelector("#trn-panel:not([hidden])");
await page.click("#trn-go");
await page.waitForSelector("#trn-run-id", { timeout: 120000 });
await page.fill("#trn-register .reg-name", "HIV protease Ki");
await page.click("#trn-register .reg-go");
await hasText("#trn-register .pdbq-msg", "Registered as");

console.log("a dataset with no target");
const B = await openCsv(noTarget);
check("it has no target, and a selector for registered models", await page.locator("#pr-panel").isVisible() && (await tc("#mol-n")).includes("106"));
await page.waitForFunction(() => document.querySelectorAll("#pr-model option").length > 1);
const opt = (await page.locator("#pr-model option").allTextContents()).find(t => t.includes("HIV protease Ki")) || "";
check("the option is the model's name and one labelled metric, short enough not to be cut off at 1400px",
  opt.startsWith("HIV protease Ki — RMSE (scaffold test)") && opt.length < 60, opt);
const optTitle = await page.locator("#pr-model option", { hasText: "HIV protease Ki" }).getAttribute("title");
check("the rest (id, family, target, units) is its tooltip", ["xgboost", "pKi", "regression"].every(t => optTitle.includes(t)), optTitle);
check("nothing is chosen for the user, and Predict is off until a model is", (await page.inputValue("#pr-model")) === "" && await page.locator("#pr-go").isDisabled());
check("the action says it is the whole dataset; the long note is behind an info control, a short caveat stays in view",
  (await tc("#pr-go")) === "Predict entire dataset" && (await tc("#pr-note")).includes("not a test of the model") &&
  await page.locator("#pr-note").isHidden() && (await tc("#pr-reason")).includes("estimates, not measurements"));
await page.click("#pr-info");
check("the info control shows the note", await page.locator("#pr-note").isVisible());
await page.click("#pr-info");

console.log("a job followed while another dataset is opened");
const held = [];
const isPoll = u => u.pathname === "/api/dataset/predict" && !u.search.includes("zzz");
const hold = async route => { if (route.request().method() === "GET") held.push(route); else await route.continue(); };
await page.route(isPoll, hold);
await page.selectOption("#pr-model", { label: opt });
await page.selectOption("#mol-size", "25");
await page.click("#pr-go");
await page.waitForFunction(() => /Starting|queued|running|finishing/i.test(document.getElementById("pr-status").textContent));
const body = posts.find(p => p.path === "/api/dataset/predict").body;
check("the request names the dataset and the model and nothing about the page (no filter, sort or page)",
  Object.keys(body).sort().join() === "dataset_id,experiment_id" && body.dataset_id === B, JSON.stringify(body));
while (!held.length) await page.waitForTimeout(50);
const C = await openCsv(noTarget);                       // another dataset takes the panel; B's poll is still out
check("the new dataset is another id", C !== B);
for (const r of held.splice(0)) await r.continue();      // B's job answers now
await page.waitForTimeout(2500);
check("the answer for B painted nothing on C: no prediction column, no status, no kept set",
  !(await sortOptions()).some(t => t.includes("predicted")) && (await tc("#pr-status")).trim() === "" && (await page.locator("#pr-sets li").count()) === 0);
await page.unroute(isPoll, hold);

console.log("the predictions are B's, however it is opened");
await page.goto(BASE + "/ligands/" + B + "?profile=tiny");
await page.waitForSelector("#mol-grid .mcard", { timeout: 60000 });
await page.waitForFunction(() => document.querySelectorAll("#pr-sets li").length === 1, null, { timeout: 30000 }).catch(() => {});
const kept = await api("/api/dataset/predictions?dataset_id=" + B);
check("the server kept one set for B, every row predicted but the none unreadable", kept.predictions.length === 1 && kept.predictions[0].n_rows === 106 && kept.predictions[0].n_failed === 0, JSON.stringify(kept.predictions.map(p => [p.n_rows, p.n_failed])));
const opts = await sortOptions();
const predOpt = opts.find(t => t.includes("predicted"));
check("the column is in the sort list, named for the model with its units", !!predOpt && predOpt.includes("HIV protease Ki") && predOpt.includes("pKi"), opts.join(" | "));
check("the kept sets are behind one button that counts them",
  (await tc("#pr-sets-tog")).includes("1 prediction set kept") && await page.locator("#pr-sets").isHidden());
await page.click("#pr-sets-tog");
check("the kept set is listed and can be removed", (await tc("#pr-sets")).includes("HIV protease Ki") && (await tc("#pr-sets")).includes("every row predicted"));
await page.click("#pr-sets-tog");
check("a card shows the predicted value only, with the model's name in its tooltip",
  (await page.locator(".mpred").count()) > 0 && /^≈ [\d.]+ pKi$/.test((await tc(".mpred")).trim()) && (await page.locator(".mpred").first().getAttribute("title")).includes("HIV protease Ki"));

console.log("the ligand grid has room, with a model chosen and a prediction set kept");
await page.selectOption("#pr-model", { label: opt });
const cardH = await page.locator("#mol-grid .mcard").first().evaluate(e => e.getBoundingClientRect().height);
const gridBox = async () => page.locator("#mol-scroll").evaluate(e => { const r = e.getBoundingClientRect(); return { h: r.height, top: r.top, bottom: r.bottom }; });
const geo = await gridBox();
check("the grid is at least two card rows tall at 1400x900", geo.h >= 2 * cardH, `grid ${geo.h}px, card ${cardH}px`);
const hits = await page.evaluate(() => {
  const bad = [];
  document.querySelectorAll("#mol-grid .mcard").forEach(c => {
    const r = c.getBoundingClientRect(), box = document.getElementById("mol-scroll").getBoundingClientRect();
    if (r.bottom <= box.top || r.top >= box.bottom) return;       // scrolled out of the grid's box
    const x = r.left + r.width / 2, y = Math.min(Math.max(r.top + r.height / 2, box.top + 2), box.bottom - 2);
    const at = document.elementFromPoint(x, y);
    if (!at || !c.contains(at)) bad.push(at ? (at.id || at.className || at.tagName) : "nothing");
  });
  return bad;
});
check("nothing overlaps a card or takes its clicks", hits.length === 0, hits.join(", "));
await page.setViewportSize({ width: 1280, height: 720 });
const small = await gridBox();
check("and at 1280x720 the grid is still at least one card row", small.h >= cardH, `grid ${small.h}px`);
await page.locator("#mol-grid .mcard").first().click({ trial: true, timeout: 3000 }).then(() => check("a card can be clicked at 1280x720", true), e => check("a card can be clicked at 1280x720", false, e.message.split("\n")[0]));
await page.setViewportSize({ width: 1400, height: 900 });

console.log("sort and filter by a prediction, over every row");
const key = kept.schema.find(c => c.kind === "prediction").key;
await page.selectOption("#mol-size", "25");
await page.selectOption("#mol-sort-key", key);
await page.click("#mol-sort-dir");                      // asc -> desc
await page.waitForFunction(() => document.getElementById("mol-sort-dir").textContent.includes("descending"));
await hasText("#mol-range", "1–25 of 106");
const q = posts.filter(p => p.path === "/api/dataset/rows").pop().body;
check("the server was asked to sort by it, across all rows, before it cut a page", q.sort.key === key && q.sort.dir === "desc" && q.limit === 25 && q.dataset_id === B, JSON.stringify(q.sort));
check("the filter row is behind a Filter control", await page.locator("#mol-filter").isHidden());
await page.click("#mol-f-tog");
await page.selectOption("#mol-f-key", key);
await page.selectOption("#mol-f-op", "gte");
await page.fill("#mol-f-val", "-1000");
await page.click("#mol-f-add");
await hasText("#mol-range", "of 106");
check("filtering by it is the ordinary filter", (await tc("#mol-chips")).includes("≥"));
await page.click("#mol-f-tog");
check("the active filter stays visible with the filter row closed", await page.locator("#mol-chips").isVisible() && await page.locator("#mol-filter").isHidden());
await page.click("#mol-chips button");
await page.locator("#mol-grid .mcard").first().click();
await page.waitForSelector("#mol-detail table.pred");
const det = await tc("#mol-detail");
check("the detail shows it as a prediction, apart from measurements, with units", det.includes("Predictions (not measurements)") && det.includes("pKi") && det.includes("HIV protease Ki"));
await shot("table", "#mtab");

console.log("why this prediction");
const explains = () => posts.filter(p => p.path === "/api/dataset/explain");
check("nothing was explained by predicting, sorting or inspecting", explains().length === 0);
await page.selectOption("#pr-model", "");               // the layout check chose one; the page starts with none
check("the inspector asks for a model first (the page was reloaded, so none is chosen)", await page.locator("#ex-go").isDisabled() && (await tc("#ex-panel")).includes("Choose a model"));
await page.selectOption("#pr-model", { label: opt });
check("and offers it once one is chosen", await page.locator("#ex-go").isEnabled());
await page.click("#ex-go");
await page.waitForSelector("#ex-panel .exmap svg", { timeout: 60000 });
const ex = await tc("#ex-panel");
check("one request, for the one row, the open dataset and the chosen model",
  explains().length === 1 && Object.keys(explains()[0].body).sort().join() === "dataset_id,experiment_id,row_id" && explains()[0].body.dataset_id === B);
check("the explanation takes the place of the cards", await page.locator("#mol-scroll").isHidden() && await page.locator("#ex-panel").isVisible());
check("it states the units, the margin accounting, fragments, descriptors and the absent-bit bucket",
  ["pKi", "Base value", "Atom terms", "Whole-molecule descriptors", "Absent / unmapped fingerprint terms", "= Raw margin", "Fragments", "Strongest atoms"].every(t => ex.includes(t)), ex.slice(0, 300));
check("it says these are model attributions, and names the scaffold status without claiming reliability",
  ex.includes("model attributions, not a mechanism or an SAR claim") && /scaffold/i.test(ex) && ex.includes("not a validated applicability domain"));
check("the legend is a zero-centred scale", (await page.locator("#ex-panel .exlegend").count()) === 1 && (await tc("#ex-panel .exticks")).includes("0 pKi"));
const fit = await page.evaluate(() => {
  const inside = el => { const r = el.getBoundingClientRect(), box = el.closest(".icol").getBoundingClientRect();
    return r.top >= box.top - 1 && r.bottom <= box.bottom + 1 && r.bottom <= innerHeight && r.height > 5; };
  return { map: inside(document.querySelector("#ex-panel .exmap svg")), legend: inside(document.querySelector("#ex-panel .exlegend")),
           table: inside(document.querySelector("#ex-panel table.acct")), sum: inside(document.querySelector("#ex-panel tr.total")) };
});
check("the atom map, its legend and the whole accounting, sum line included, are in view at 1400x900 without scrolling", fit.map && fit.legend && fit.table && fit.sum, JSON.stringify(fit));
check("the accounting names its unit in the header and draws a bar for each push", (await tc("#ex-panel table.acct thead")).includes("pKi") && (await page.locator("#ex-panel .acct .fill").count()) === 3);
check("atom numbers are off until asked for",
  (await page.locator("#ex-panel .exmap path.note").first().evaluate(e => getComputedStyle(e).display)) === "none");
await page.check("#ex-idx");
check("and a tick box shows them", (await page.locator("#ex-panel .exmap path.note").first().evaluate(e => getComputedStyle(e).display)) !== "none");
await page.uncheck("#ex-idx");
check("fragments, descriptors and strongest atoms open on demand", (await page.locator("#ex-panel details[open]").count()) === 0);
check("the allocation note is behind an info control", await page.locator("#ex-note").isHidden());
await shot("explain", "#ex-panel");
const first = (await tc("#ex-panel .ihd .aside")).trim();
await page.click("#ex-next");
check("Next moves to the adjacent ligand and shows no explanation for it, only the way to ask",
  (await tc("#ex-panel .ihd .aside")).includes("2 of 25") && await page.locator("#ex-go").isVisible() && (await page.locator("#ex-panel .exmap").count()) === 0, first);
check("Previous is on once Next has moved off the first ligand", (await page.locator("#ex-prev").isEnabled()) === true);
await page.click("#ex-prev");
await page.waitForSelector("#ex-panel .exmap svg");
check("going back restores that ligand's explanation without asking again", explains().length === 1 && (await tc("#ex-panel .ihd .aside")).trim() === first);
check("Previous is off on the first ligand", await page.locator("#ex-prev").isDisabled());
await page.click("#ex-next");
await page.click("#ex-go");
await page.waitForSelector("#ex-panel .exmap svg");
check("the second ligand costs a request of its own", explains().length === 2 && explains()[1].body.row_id !== explains()[0].body.row_id);
await page.click("#ex-close");
check("closing brings the cards back, on the ligand last explained", await page.locator("#mol-scroll").isVisible() &&
  (await page.locator(".mcard[aria-pressed=true]").count()) === 1);
await page.locator("#mol-grid .mcard").first().click();
check("selecting a ligand outside the inspector shows its explanation on request, not by itself",
  await page.locator("#ex-go").isVisible() && (await tc("#ex-go")).includes("Show the explanation") && (await page.locator("#ex-panel .exmap").count()) === 0 && explains().length === 2);

console.log("the error column, the empty page and the keys");
await page.goto(BASE + "/ligands?profile=tiny");
await page.waitForFunction(() => document.getElementById("version").textContent.startsWith("v"), null, { timeout: 60000 });
const reg = await page.evaluate(() => { const r = document.getElementById("reg-panel").getBoundingClientRect(), p = document.getElementById("ds-prompt").getBoundingClientRect();
  return { top: r.top, bottom: r.bottom, left: r.left, pRight: p.right, h: innerHeight }; });
check("with no dataset open, the registry is beside the prompt and in view", reg.left >= reg.pRight - 1 && reg.top < reg.h && reg.bottom <= reg.h + 1, JSON.stringify(reg));
const T = await openCsv(withTarget);
await page.waitForFunction(() => document.querySelectorAll("#pr-model option").length > 1);
await page.selectOption("#pr-model", { label: opt });
await page.click("#pr-go");
await page.waitForFunction(() => [...document.querySelectorAll("#mol-sort-key option")].some(o => /predicted/.test(o.textContent)), null, { timeout: 120000 });
const errOpt = (await sortOptions()).find(t => t.startsWith("Prediction − measurement"));
check("a dataset with a target gets a prediction-minus-measurement column, labelled, in its units", !!errOpt && errOpt.includes("pKi"), (await sortOptions()).join(" | "));
const errKey = await page.locator("#mol-sort-key option", { hasText: "Prediction − measurement" }).getAttribute("value");
await page.selectOption("#mol-sort-key", errKey);
await page.waitForFunction(() => document.getElementById("mol-sort-dir").textContent.includes("ascending"));
await page.locator("#mol-grid .mcard").first().click();
await page.waitForSelector("#mol-detail table.pred");
check("the detail lists the error as a labelled difference", (await tc("#mol-detail table.pred")).includes("Prediction − measurement"));
await page.keyboard.press("ArrowRight");
await page.waitForFunction(() => document.querySelector(".mcard[aria-pressed=true]")?.dataset.row !== document.querySelector(".mcard")?.dataset.row);
check("the right arrow moves to the next ligand", await page.evaluate(() => document.querySelector(".mcard[aria-pressed=true]").dataset.row !== document.querySelector(".mcard").dataset.row));
await page.keyboard.press("ArrowLeft");
await page.waitForFunction(() => document.querySelector(".mcard[aria-pressed=true]")?.dataset.row === document.querySelector(".mcard")?.dataset.row);
check("and the left arrow back", await page.evaluate(() => document.querySelector(".mcard[aria-pressed=true]").dataset.row === document.querySelector(".mcard").dataset.row));
const before = explains().length;
await page.keyboard.press("e");
await page.waitForSelector("#ex-panel .ihd, #ex-panel #ex-go");
await page.waitForSelector("#ex-panel .exmap svg", { timeout: 60000 });
check("E explains the selected ligand, in the inspector", explains().length === before + 1 && await page.locator("#mol-scroll").isHidden());
await page.keyboard.press("ArrowRight");
await page.waitForFunction(() => !document.querySelector("#ex-panel .exmap"));
await page.keyboard.press("Escape");
check("Escape leaves the inspector", await page.locator("#mol-scroll").isVisible());
await page.locator("#mol-grid .mcard").nth(2).dblclick();
await page.waitForSelector("#ex-panel .exmap svg", { timeout: 60000 });
check("a double-click on a card explains it", explains().length === before + 2 && await page.locator("#mol-scroll").isHidden());
await page.goto(BASE + "/ligands/" + B + "?profile=tiny");
await page.waitForSelector("#mol-grid .mcard", { timeout: 60000 });

console.log("a model that is deleted");
const exp = (await api("/api/experiments")).experiments[0];
const gone = await api("/api/experiments/delete", { id: exp.id });
check("the model is deleted", gone.complete === true);
await page.reload();
await page.waitForSelector("#mol-grid .mcard", { timeout: 60000 });
await page.waitForFunction(() => document.querySelectorAll("#pr-sets li").length === 1);
check("its predictions remain, labelled as from a deleted model", (await tc("#pr-sets")).includes("source model deleted"));
check("and so does its column, in the sort list", (await sortOptions()).some(t => t.includes("source model deleted")));
check("it can no longer be chosen", (await page.locator("#pr-model option").allTextContents()).every(t => !t.includes("HIV protease Ki")));
if (await page.locator("#pr-sets").isHidden()) await page.click("#pr-sets-tog");   // open it, whatever it was left as
await page.click("[data-remove]");
await page.waitForFunction(() => document.querySelectorAll("#pr-sets li").length === 0);
check("removing the predictions removes the column", !(await sortOptions()).some(t => t.includes("predicted")) && (await tc("#pr-notice")).includes("Removed"));

check("the page asked for nothing outside its own server", external.length === 0, external.join(", "));
await browser.close();
server.kill();
fs.rmSync(tmp, { recursive: true, force: true });
if (problems.length) console.log("page problems:\n  " + problems.join("\n  "));
if (failures.length || problems.length) { console.log(`\n${failures.length} check(s) failed, ${problems.length} page problem(s)`); process.exit(1); }
console.log("\nall checks passed");
