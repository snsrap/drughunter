/* "Similar molecules" in a ligand's detail, as the page reasons about it: how the
   server's answer is worded (what was measured, what is a summary of what, what a
   prediction may be subtracted from), and how fingerprint preparation is followed.
   Pure -- no DOM, no fetch, no clock -- so it is testable without a browser
   (`npm test`).

   The server's side is POST /api/dataset/similarity/molecule {dataset_id, row_id, k}
   (docs/proteinviewer.md): each neighbour is listed whatever its target state
   (contract C1), each measurement carries `comparable` and, if not, `why` (C1, C2),
   and each prediction carries its residual or the reason there is none (C5). The
   server decides what may be compared; this module only does the arithmetic over
   what it marked comparable, and names n, the assay and every exclusion. */

import {targetText} from "./dataset.js";

export const TITLE = "Similar molecules";
export const FINGERPRINT = "Tanimoto on ECFP4";
export const DEFAULT_K = 10;

export const UNDECLARED_PROMPT =
  "The assay of this dataset is not declared, so no activity is compared across molecules. " +
  "Resolve the dataset again and say which column names the assay, or that every row is one assay. " +
  "The neighbours are listed below without a summary.";

/* ---------------- asking ---------------- */

export const requestBody = (ds, row, k) =>
  ({dataset_id: ds.dataset_id, row_id: row.row_id, k: k || DEFAULT_K});

/* The ordinary rows request for one row by id: how a neighbour that is not on the current page, or
   not matched by the current filter, is opened. The row-id column is always there. */
export const rowBody = (datasetId, rowId) => ({dataset_id: datasetId, offset: 0, limit: 1,
  sort: {key: "row_id", dir: "asc"}, filters: [{key: "row_id", op: "eq", value: rowId}]});

/* A page's own row when it is there (it carries what the page was built from), else null. */
export const rowOnPage = (page, rowId) => (page && page.rows || []).find(r => r.row_id === rowId) || null;

/* ---------------- following fingerprint preparation ----------------

   What the page does next, from the status of the dataset's similarity service:
   {do: "ask"} when the fingerprints are ready, {do: "prepare"} to start them,
   {do: "unavailable", reason} when this server cannot. */
export function afterStatus(status){
  const f = status && status.fingerprints;
  if (!f) return {do: "unavailable", reason: "the server gave no fingerprint status"};
  if (f.state === "ready") return {do: "ask"};
  if (f.state === "absent") return {do: "prepare"};
  return {do: "unavailable", reason: f.reason || "similarity is not available on this server"};
}

/* After POST prepare: a kept result is done; otherwise a job to follow. */
export function afterPrepare(p){
  if (!p) return {do: "failed", error: "the server gave no answer"};
  if (p.state === "done") return {do: "ask"};
  if (p.state === "error") return {do: "failed", error: p.error || "preparing the fingerprints failed"};
  if (p.state === "cancelled") return {do: "cancelled"};
  return p.id ? {do: "poll", id: p.id} : {do: "failed", error: "the server named no job"};
}

export const POLL_MS = 700;

/* The text beside a running job. */
export const waitingText = p => p && p.state === "queued"
  ? "Waiting for a free slot to prepare the fingerprints…" : "Preparing the fingerprints of this dataset…";

/* ---------------- words ---------------- */

const fmt = v => (typeof v === "number" && Number.isFinite(v)) ? String(+v.toPrecision(4)) : String(v);
export const similarityText = s => (+s).toFixed(2);

/* The population the list is of, and what was left out of it. */
export function headerText(view){
  const others = Math.max(0, (view.n_structures || 0) - 1), shown = view.neighbours.length;
  if (view.status !== "ok") return "";
  if (!shown) return "No other molecule to compare with.";
  const hidden = (view.n_found || shown) - shown;
  return shown + " nearest of " + others + " eligible molecule" + (others === 1 ? "" : "s") + ", " + FINGERPRINT +
    (hidden > 0 && !view.below_threshold
      ? "; " + hidden + " more below " + view.threshold.toFixed(2) + " not shown" : "") + ".";
}

/* The lowest-similarity case: nothing reached the display threshold. */
export const belowThresholdText = view => view.below_threshold
  ? "Nothing reaches a similarity of " + view.threshold.toFixed(2) + ". The nearest molecule is shown anyway; it is not close."
  : "";

export function emptyText(view){
  if (view.status === "no_structure") return "This row has no valid structure (" + view.reason + "), so it has no neighbours.";
  return "No neighbours: " + (view.empty_reason || "no other valid structure in this dataset") + ".";
}

export const IDENTITY = {indistinguishable_by_ecfp4: "indistinguishable by ECFP4 (not the same structure)",
                         same_structure: "same structure"};
export const identityText = n => n.identity ? (IDENTITY[n.identity] || n.identity) : "";

/* The assay a summary is within. */
export function scopeText(view){
  const a = view.assay || {kind: "undeclared"};
  if (a.kind === "single") return "assay: every row declared one assay";
  if (a.kind === "column")
    return view.assay_value ? "assay: " + view.assay_value + " (column " + a.column + ")"
      : "assay: this molecule has no value in column " + a.column;
  return "assay: not declared";
}

/* One measurement as the card says it: its value with qualifier and units, or its state. */
export function memberText(m, ds){
  if (m.state === "none") return "";
  if (m.state === "missing") return "no measurement";
  const text = targetText(m, ds);
  if (m.state === "censored") return text + " (censored)";
  return ds.target && ds.target.kind === "classification" ? "class " + text : text;
}

/* A structure's measurements: one line per row, with the row ids when there are several. */
export function valueLines(structure, ds){
  const members = structure.members || [];
  return members.map(m => ({
    text: memberText(m, ds), state: m.state, comparable: m.comparable, why: m.why,
    row: members.length > 1 ? m.row_id : null,
  })).filter(l => l.text);
}

/* ---------------- the summary ---------------- */

export const median = xs => {
  const s = xs.slice().sort((a, b) => a - b), n = s.length;
  return n % 2 ? s[(n - 1) / 2] : (s[n / 2 - 1] + s[n / 2]) / 2;
};

/* Why a measurement was left out of a summary, in groups. */
function exclusionKey(m){
  if (m.state === "censored") return "censored";
  if (m.state === "missing") return "missing";
  if (/different assay/.test(m.why)) return "a different assay";
  if (/assay value/.test(m.why)) return "no assay value";
  return "not comparable";
}

/* What the neighbours say together, over the comparable ones only (C1/C2): {kind, ...}.
   kind: "none" (no target: nothing to say), "prompt" (assay undeclared), "empty" (no neighbours),
   "numbers" (regression), "classes" (classification), each with `lines` to show and, for the
   last two, n (compounds counted), `of` (neighbours listed) and `excluded` ([{label, n}]). Several
   comparable rows of one structure count once: their median (regression), or their label when
   they agree (a structure whose labels disagree is excluded and said so). */
export function summary(view, ds){
  if (view.target_kind === "none")
    return {kind: "none", lines: ["This dataset has no target: structure and similarity only."]};
  if (!view.neighbours.length) return {kind: "empty", lines: []};
  if ((view.assay || {}).kind === "undeclared") return {kind: "prompt", lines: [UNDECLARED_PROMPT]};
  const counted = [], excluded = {};
  const skip = (key, n) => { excluded[key] = (excluded[key] || 0) + n; };
  view.neighbours.forEach(nb => {
    const ok = nb.members.filter(m => m.comparable);
    nb.members.filter(m => !m.comparable).forEach(m => skip(exclusionKey(m), 1));
    if (!ok.length) return;
    if (view.target_kind === "regression") counted.push(median(ok.map(m => m.target)));
    else if (new Set(ok.map(m => m.target)).size === 1) counted.push(ok[0].target);
    else { skip("conflicting replicates", ok.length); }
  });
  const base = {n: counted.length, of: view.neighbours.length, scope: scopeText(view),
    excluded: Object.keys(excluded).map(label => ({label, n: excluded[label]}))};
  const lead = "n = " + counted.length + " comparable of " + view.neighbours.length + " listed";
  const tail = [base.scope].concat(base.excluded.length
    ? ["left out: " + base.excluded.map(e => e.n + " " + e.label).join(", ")] : []);
  if (view.target_kind === "classification"){
    const tally = {};
    counted.forEach(c => { tally[c] = (tally[c] || 0) + 1; });
    const classes = Object.keys(tally).sort((a, b) => tally[b] - tally[a] || (a < b ? -1 : 1));
    const comp = classes.map(c => "class " + c + ": " + tally[c]).join(", ");
    return Object.assign(base, {kind: "classes", classes: classes.map(c => ({label: c, n: tally[c]})),
      majority: classes.length ? classes[0] : null,
      lines: [lead + (classes.length ? " · " + comp + " · majority class " + classes[0] : " · none to count")].concat(tail)});
  }
  if (!counted.length)
    return Object.assign(base, {kind: "numbers", mean: null, sd: null, lines: [lead + " · no mean"].concat(tail)});
  const mean = counted.reduce((a, b) => a + b, 0) / counted.length;
  const sd = counted.length > 1
    ? Math.sqrt(counted.reduce((a, b) => a + (b - mean) * (b - mean), 0) / (counted.length - 1)) : null;
  const at = v => targetText({target: v, censored: false}, ds);
  const spread = sd === null ? "spread needs two or more" : "SD " + fmt(sd);
  return Object.assign(base, {kind: "numbers", mean, sd, min: Math.min(...counted), max: Math.max(...counted),
    lines: [lead + " · mean " + at(mean) + " · " + spread + " · range " + fmt(Math.min(...counted)) + "–" + fmt(Math.max(...counted))].concat(tail)});
}

/* ---------------- predictions (C5) ---------------- */

/* What one model said about a structure, every value under the model's own label; and the
   residual only when the server said it is available, else "unavailable" and why. */
export function predictionLines(structure){
  return (structure.predictions || []).map(p => {
    const name = p.experiment && p.experiment.name || "model";
    if (p.error) return {model: name, rows: [], residual: null, error: p.error};
    const rows = p.outputs.map(o => ({
      label: o.label,
      text: o.value === null || o.value === undefined ? "—"
        : (typeof o.value === "number" ? fmt(o.value) : String(o.value)) + (o.type === "number" && o.units && !o.class ? " " + o.units : ""),
    }));
    let residual = null;
    if (p.residual) residual = p.residual.available
      ? {text: (p.residual.value > 0 ? "+" : "") + fmt(p.residual.value) + (p.residual.units ? " " + p.residual.units : ""), reason: ""}
      : {text: "unavailable", reason: p.residual.reason};
    return {model: name, rows, residual, error: ""};
  });
}
