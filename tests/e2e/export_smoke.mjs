// Export of the filtered table with its predictions, in a browser, against the real backend: train
// and register a model, apply it to the dataset, filter and sort and page, press Export, and parse
// the two downloads (the CSV and its sidecar JSON) -- every matching row, in the sort, with the
// model's block, and the sidecar agreeing with the file.
//
//   npm install                                  # playwright-core, once
//   node tests/e2e/export_smoke.mjs [OUTDIR]
//   (or: npm run e2e:export)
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
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "dh-export-smoke-"));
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
const context = await browser.newContext({ acceptDownloads: true, viewport: { width: 1400, height: 900 }, colorScheme: "light" });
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

// A small RFC 4180 reader: quoted fields, doubled quotes, embedded newlines.
function parseCsv(text) {
  const rows = []; let row = [], cell = "", q = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (q) { if (c === '"') { if (text[i + 1] === '"') { cell += '"'; i++; } else q = false; } else cell += c; }
    else if (c === '"') q = true;
    else if (c === ",") { row.push(cell); cell = ""; }
    else if (c === "\r" && text[i + 1] === "\n") { row.push(cell); rows.push(row); row = []; cell = ""; i++; }
    else if (c === "\n") { row.push(cell); rows.push(row); row = []; cell = ""; }
    else cell += c;
  }
  if (cell !== "" || row.length) { row.push(cell); rows.push(row); }
  return rows;
}

console.log("train, register, open the dataset and predict it");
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
await page.waitForSelector("#trn-panel:not([hidden])");
await page.click("#trn-go");
await page.waitForSelector("#trn-run-id", { timeout: 180000 });
await page.fill("#trn-register .reg-name", "Export model");
await page.click("#trn-register .reg-go");
await hasText("#trn-register .pdbq-msg", "Registered as");
await page.click("#pr-refresh");
await page.waitForFunction(() => document.querySelectorAll("#pr-model option").length > 1);
await page.selectOption("#pr-model", { label: (await page.locator("#pr-model option").allTextContents()).find(t => t.includes("Export model")) });
await page.click("#pr-go");
await page.waitForFunction(() => [...document.querySelectorAll("#mol-sort-key option")].some(o => /predicted/.test(o.textContent)), null, { timeout: 180000 });

console.log("filter, sort, page, and press Export");
const predKey = (await api("/api/dataset?id=" + ID)).schema.find(c => c.kind === "prediction" && c.meta.output === "value").key;
await page.selectOption("#mol-size", "25");
await page.selectOption("#mol-sort-key", predKey);
await page.click("#mol-sort-dir");
await page.waitForFunction(() => document.getElementById("mol-sort-dir").textContent.includes("descending"));
await page.click("#mol-f-tog");
await page.selectOption("#mol-f-key", "row_id");
await page.selectOption("#mol-f-op", "gte");
await page.fill("#mol-f-val", "10");
await page.click("#mol-f-add");
await hasText("#mol-range", "of 96");
await page.click("#mol-next");                                    // off the first page: the export must not care
await hasText("#mol-range", "26–50 of 96");
const downloads = [];
page.on("download", d => downloads.push(d));
await page.click("#mol-export");
while (downloads.length < 2) await page.waitForTimeout(100);
const read = async d => fs.readFileSync(await d.path(), "utf8");
const byName = Object.fromEntries(downloads.map(d => [d.suggestedFilename().split(".").pop(), d]));
check("two files: the CSV and its sidecar", !!byName.csv && !!byName.json, downloads.map(d => d.suggestedFilename()).join(", "));
const rows = parseCsv(await read(byName.csv));
const side = JSON.parse(await read(byName.json));
const head = rows[0], data = rows.slice(1);
check("every matching row is in the file, not the page", data.length === 96 && side.rows_exported === 96 && side.rows_in_dataset === 106, `${data.length}`);
check("the sidecar's headers are the file's headers, in order", JSON.stringify(side.header_mapping.map(m => m.written)) === JSON.stringify(head));
const idCol = head.indexOf("dh_row_id");
const predCol = head.findIndex(h => h.startsWith("dh_[") && h.includes("prediction (pKi)"));
const ids = data.map(r => +r[idCol]);
check("the filter held (row ids from 10)", Math.min(...ids) === 10);
const preds = data.map(r => r[predCol]).filter(v => v !== "").map(Number);
check("sorted by the prediction, descending", preds.length > 50 && preds.every((v, i) => i === 0 || preds[i - 1] >= v));
check("the model block is labelled by registry id and name, with a status and a residual", head.some(h => /^dh_\[[0-9a-f]{8}\] Export model: status$/.test(h)) && head.some(h => h.endsWith("residual (prediction - measurement)")), head.slice(-5).join(" | "));
check("the sidecar names the filter, sort, model, assay configuration and escaping rule",
  side.filter.length === 1 && side.sort.key === predKey && side.sort.dir === "desc" && side.models.length === 1 && side.models[0].name === "Export model" &&
  side.assay_configuration.kind === "undeclared" && side.escaping.rule.includes("single quote") && typeof side.escaping.escaped_cells === "number" && side.dataset.content_hash.length === 64);
check("source columns are first and verbatim: the file starts with the upload's own header", head[0] === (await api("/api/dataset?id=" + ID)).columns[0].name);
check("the page asked for nothing outside its own server", external.length === 0, external.join(", "));
await browser.close();
server.kill();
fs.rmSync(tmp, { recursive: true, force: true });
if (problems.length) console.log("page problems:\n  " + problems.join("\n  "));
if (failures.length || problems.length) { console.log(`\n${failures.length} check(s) failed, ${problems.length} page problem(s)`); process.exit(1); }
console.log("\nall checks passed");
