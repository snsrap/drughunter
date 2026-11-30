// The Series panel on the Ligands page: molecules grouped by scaffold, per-series statistics,
// the R-group table. Checked on a hand-made dataset (a benzene series, a naphthalene series,
// two one-compound scaffolds and acyclic molecules) through the dialog, the server and
// ligandbench: the assay prompt while undeclared, the container of small groups, the empty
// scaffold, statistics and "best" only with a recorded direction, the table (drawn
// substituents, shading with a legend, sorting), classification and no-target states, and the
// narrow layout.
//
//   npm install                      # playwright-core, once
//   node tests/e2e/series_smoke.mjs [OUTDIR]
//
// Starts its own server on a free port with a fresh dataset directory. PYTHON picks the
// interpreter that has drughunter installed; CHROME_BIN the browser. Exits non-zero if a check
// fails or the page logged an error.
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
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "dh-series-smoke-"));

// Columns: Name(0), SMILES(1), Ki nM(2), Qualifier(3), Class(4).
const ROWS = [
  ["a", "Cc1ccccc1", "10", "", "hi"],
  ["b", "Clc1ccccc1", "20", "", "hi"],
  ["c", "Cc1ccc(O)cc1", "40", "", "lo"],
  ["d", "NC(=O)c1ccccc1", "100", "", "lo"],
  ["e", "OCc1ccccc1", "5", "<", "hi"],
  ["f", "Cc1ccc2ccccc2c1", "1", "", "hi"],
  ["g", "Clc1ccc2ccccc2c1", "2", "", "lo"],
  ["h", "Brc1ccc2ccccc2c1", "3", "", "lo"],
  ["i", "c1ccncc1", "7", "", "hi"],
  ["j", "C1CCOC1", "8", "", "lo"],
  ["k", "CCO", "9", "", "hi"],
  ["l", "CCCN", "11", "", "lo"],
];
const CSV = path.join(tmp, "series.csv");
fs.writeFileSync(CSV, ["Name,SMILES,Ki,Qual,Class", ...ROWS.map(r => r.join(","))].join("\n") + "\n");

const port = await new Promise(res => {
  const s = net.createServer().listen(0, "127.0.0.1", () => { const p = s.address().port; s.close(() => res(p)); });
});
const server = spawn(process.env.PYTHON || "python", ["serve.py", String(port), "--no-open"], {
  cwd: ROOT, stdio: "ignore",
  env: { ...process.env, PV_DATASET_DIR: path.join(tmp, "datasets"), PV_PROJECT_DIR: path.join(tmp, "projects") },
});
const BASE = `http://127.0.0.1:${port}`;
for (let i = 0; ; i++) {
  try { if ((await fetch(BASE + "/api/status")).ok) break; } catch {}
  if (i > 240) { server.kill(); throw new Error("the server did not start"); }
  await new Promise(r => setTimeout(r, 500));
}

const browser = await chromium.launch({
  executablePath: process.env.CHROME_BIN || undefined,
  args: ["--use-gl=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"],
});
const page = await (await browser.newContext({ viewport: { width: 1400, height: 1000 }, colorScheme: "light" })).newPage();
const problems = [], failures = [];
let expectRefusal = false;
page.on("console", m => { if (m.type() === "error" && !/^Failed to load resource/.test(m.text())) problems.push(m.text()); });
page.on("pageerror", e => problems.push("pageerror: " + e.message));
page.on("response", r => {
  const u = r.url();
  const expected = u.includes("/api/dataset?") || (expectRefusal && u.includes("/api/dataset/series/rgroups"));
  if (r.status() >= 400 && !u.endsWith("/favicon.ico") && !expected) problems.push(r.status() + " " + u);
});
const check = (name, ok, detail = "") => { if (!ok) failures.push(name + (detail ? " -- " + detail : "")); console.log((ok ? "  ok   " : "  FAIL ") + name + (ok ? "" : "  " + detail)); };
const flat = t => t.replace(/\s+/g, " ");
const text = sel => page.locator(sel).first().innerText();
const shot = async name => { if (OUT) await page.screenshot({ path: path.join(OUT, name + ".png"), fullPage: true }); };
const cardText = async title => {
  const cards = page.locator("#ser-body .sercard");
  for (let i = 0, n = await cards.count(); i < n; i++) {
    const t = await cards.nth(i).innerText();
    if (t.split("\n")[0].trim() === title) return t;
  }
  return null;
};
const seriesReady = () => page.waitForFunction(() => document.querySelectorAll("#ser-body .sercard").length > 0
  && document.getElementById("ser-body").getAttribute("aria-busy") === "false", null, { timeout: 60000 });

// target: "4"=Class? Choose by column index in the dialog: Ki=2, Qual=3, Class=4.
async function load({ target, kind, assay, pki = false }) {
  await page.setInputFiles("#ds-file", CSV);
  await page.waitForSelector("#datadlg[open]");
  await page.selectOption("#dd-target", target);
  if (kind) await page.check(`input[name=dd-kind][value=${kind}]`);
  if (kind === "regression") {
    await page.selectOption("#dd-qualifier", "3");
    await page.selectOption("#dd-units", "u:nM");
    if (pki) await page.check("input[name=dd-transform][value=pki]");
  }
  if (kind === "classification") await page.selectOption("#dd-positive", "hi");
  await page.selectOption("#dd-assay", assay);
  await page.click("#dd-go");
  await page.waitForFunction(() => !document.getElementById("datadlg").open, null, { timeout: 60000 });
  await page.waitForSelector("#ser-panel:not([hidden])", { timeout: 60000 });
  await seriesReady();
}

console.log("an undeclared assay");
await page.goto(BASE + "/ligands");
await page.waitForFunction(() => document.getElementById("version").textContent.startsWith("v"), null, { timeout: 60000 });
await load({ target: "2", kind: "regression", assay: "" });
const ID = page.url().split("/").pop().split("?")[0];
check("the panel groups the molecules: two series, the empty scaffold and the container",
  (await page.locator("#ser-body .sercard").count()) === 4 && (await page.locator("#ser-n").innerText()).toLowerCase() === "2 series",
  await page.locator("#ser-n").innerText());
const benzene = await cardText("c1ccccc1");
check("a series shows its size and the declaration prompt, not statistics",
  benzene && benzene.includes("5 compounds") && /assay is undeclared/.test(benzene) && !/median/.test(benzene), benzene);
const other = await cardText("other small groups");
check("the container is labelled 'not a chemical series' and has no statistics or table",
  other && other.includes("not a chemical series") && !/median|n = /.test(other)
  && (await page.locator("#ser-body .sercard.other [data-open]").count()) === 0, other);
const empty = await cardText("no ring scaffold");
check("the empty-scaffold group keeps its count and cannot be decomposed",
  empty && empty.includes("2 compounds") && /no ring to decompose/.test(empty) && !/R-group table\s*$/m.test(empty), empty);
const sum = await (await fetch(`${BASE}/api/dataset/summary?id=${ID}`)).json();
const ser = await (await fetch(`${BASE}/api/dataset/series?id=${ID}&min_size=3`)).json();
check("the group counts reconcile with the dashboard's scaffold concentration",
  ser.reconcile.n_distinct === sum.scaffolds.n_distinct && ser.reconcile.largest_group_size === sum.scaffolds.largest_group_size
  && ser.reconcile.acyclic_rows === sum.scaffolds.acyclic_rows && ser.reconcile.n_structures === sum.scaffolds.n_structures
  && ser.groups.reduce((a, g) => a + g.n_rows, 0) + ser.other.n_rows === sum.scaffolds.n_structures,
  JSON.stringify(ser.reconcile));
check("the page says the counts are the dashboard's", (await text("#ser-body")).includes("Same counts as the dashboard"));
await shot("series-undeclared");

console.log("one declared assay, no direction");
await load({ target: "2", kind: "regression", assay: "-2" });
const b2 = await cardText("c1ccccc1");
check("statistics name n, min, median, max and the spread, in units",
  b2 && /n = 4 exact compounds/.test(b2) && /min 10 nM/i.test(flat(b2)) && /median 30 nM/i.test(flat(b2))
  && /max 100 nM/i.test(flat(b2)) && /spread \(IQR\) 37\.5 nM/i.test(flat(b2)), b2);
check("the bound is counted beside, not in, the statistics", /1 compound with only a bound/.test(b2 || ""));
check("the legend says spread is the interquartile range", (await text("#ser-body")).includes("Spread is the interquartile range"));
check("without a recorded direction there is no best compound", !/best compound/.test(b2 || "") && /No “best” label/.test(b2 || ""));

console.log("the R-group table");
await page.locator("#ser-body .sercard", { hasText: "5 compounds" }).locator("[data-open]").click();
await page.waitForSelector("#ser-table-wrap .sertbl", { timeout: 60000 });
check("the table has a row per compound and a column per attachment point and the measurement",
  (await page.locator(".sertbl tbody tr").count()) === 5 && (await page.locator(".sertbl thead th").allInnerTexts()).join("|").includes("R1")
  && (await page.locator(".sertbl thead th").allInnerTexts()).join("|").includes("Ki (nM)"), (await page.locator(".sertbl thead th").allInnerTexts()).join("|"));
check("substituents are drawn", (await page.locator(".sertbl .sercell svg").count()) >= 4);
check("measurement cells are shaded and there is a legend with units",
  (await page.locator(".sertbl td.val[style*=background]").count()) === 4 && /nM/.test(await text(".serlegend")) && (await page.locator(".serramp").count()) === 1);
check("the bound is shown as a bound and is not shaded",
  (await page.locator(".sertbl td.val", { hasText: "bound" }).count()) === 1 && (await page.locator(".sertbl td.val", { hasText: "bound" }).getAttribute("style")) === null);
const values = async () => page.locator(".sertbl td.val").allInnerTexts();
await page.click("[data-sort='value']");
const asc = await values();
await page.click("[data-sort='value']");
const desc = await values();
check("a column sorts both ways, rows without a value last",
  asc[0].startsWith("10") && desc[0].startsWith("100") && asc[4].includes("bound") && desc[4].includes("bound"),
  asc.join(",") + " / " + desc.join(","));
await shot("series-table");
check("no 'undecomposed' list when every compound decomposed", (await page.locator("#ser-table-wrap h4").count()) === 0);

console.log("the narrow layout");
await page.setViewportSize({ width: 600, height: 900 });
check("no horizontal page scroll at 600px", await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1),
  String(await page.evaluate(() => document.documentElement.scrollWidth)));
await shot("series-narrow");
await page.setViewportSize({ width: 1400, height: 1000 });

console.log("a recorded direction (pKi)");
await load({ target: "2", kind: "regression", assay: "-2", pki: true });
const b3 = await cardText("c1ccccc1");
check("best compound appears when the transform records a direction", /best compound: 8 pKi \(row 0\)/.test(b3 || ""), b3);

console.log("classification and no target");
await load({ target: "4", kind: "classification", assay: "-2" });
const b4 = await cardText("c1ccccc1");
check("classification shows class counts and the majority, no mean or spread",
  /hi/.test(b4 || "") && /majority class/.test(b4 || "") && !/median|spread/.test(b4 || ""), b4);
await page.locator("#ser-body .sercard", { hasText: "5 compounds" }).locator("[data-open]").click();
await page.waitForSelector("#ser-table-wrap .sertbl", { timeout: 60000 });
check("classification cells carry the class name beside the colour, with a legend",
  (await page.locator(".sertbl td.val", { hasText: "hi" }).count()) >= 1 && (await page.locator(".serchip").count()) === 2);
await load({ target: "-1", assay: "" });
const b5 = await cardText("c1ccccc1");
check("no target: size and scaffold only", /No target/.test(b5 || "") && /5 compounds/.test(b5 || ""), b5);
await page.locator("#ser-body .sercard", { hasText: "5 compounds" }).locator("[data-open]").click();
await page.waitForSelector("#ser-table-wrap .sertbl", { timeout: 60000 });
check("no target: the table is not shaded and says so",
  (await page.locator(".sertbl td.val").count()) === 0 && /not shaded/.test(await text("#ser-table-wrap")));

await browser.close();
server.kill();
fs.rmSync(tmp, { recursive: true, force: true });
if (problems.length) console.log("page problems:\n  " + problems.join("\n  "));
if (failures.length || problems.length) { console.log(`\n${failures.length} check(s) failed, ${problems.length} page problem(s)`); process.exit(1); }
console.log("\nall checks passed");
