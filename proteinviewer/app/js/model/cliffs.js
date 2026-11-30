/* Activity cliffs, as the page reasons about them: how a request is put, how the answer's
   states are worded (waiting, refused, ready), which labels a pair list must carry so no
   number is of an unnamed population, how one pair's comparison lives (start, poll, cancel,
   partial, killed) and how a model's reading of a pair is worded. Pure -- no DOM, no fetch,
   no clock -- so it is testable without a browser (`npm test`).

   The server's side is /api/dataset/cliffs (docs/proteinviewer.md): POST answers `state`
   `preparing` or `searching` (with the similarity job) until the list is made, then `done`
   with a `result` whose `status` is `ready`, `ready_labels` (classification) or a refusal
   (`no_target`, `assay_undeclared`, `needs_threshold`). The definition itself is
   ligandbench's cliff_definition; nothing here recomputes it. */

export const POLL_MS = 700;
export const COMPARE_POLL_MS = 400;
export const MAX_FAILURES = 5;

export const DEFINITION_NOTE =
  "A fingerprint cliff: two different structures with ECFP4 Tanimoto similarity at or above the minimum and " +
  "measured activities (exact values, one assay, one scale) that differ by at least the minimum difference. " +
  "Ranked by SALI = |difference| / (1 − similarity). This is not a matched-molecular-pair cliff.";

/* ---------------- the request ---------------- */

/* The body of a list request from the form's raw text. A blank field is left out, so the server
   says what its default is. `error` says what cannot be sent. */
export function requestBody(datasetId, form){
  const body = {dataset_id: datasetId};
  const num = (text, label, lo, hi) => {
    const t = String(text === undefined || text === null ? "" : text).trim();
    if (!t) return {};
    const v = Number(t);
    if (!Number.isFinite(v) || v < lo || (hi !== undefined && v > hi))
      return {error: label + " must be a number from " + lo + (hi !== undefined ? " to " + hi : " up")};
    return {value: v};
  };
  const s = num(form.minSimilarity, "Minimum similarity", 0, 1);
  if (s.error) return {error: s.error};
  const d = num(form.minDelta, "Minimum difference", 0);
  if (d.error) return {error: d.error};
  if (s.value !== undefined) body.min_similarity = s.value;
  if (d.value !== undefined) body.min_delta = d.value;
  if (form.limit) body.limit = Number(form.limit);
  return {body};
}

export const LIMITS = [25, 50, 100, 250, 500];

/* ---------------- the task ---------------- */

/* phase: idle | waiting | ready | error. `ask` is the request body it was started with. */
export const idleTask = () => ({dataset: null, phase: "idle", ask: null, state: null, result: null,
  error: null, failures: 0, selected: null});

export const startTask = (datasetId, ask) =>
  datasetId ? {dataset: datasetId, phase: "waiting", ask, state: "preparing", result: null,
    error: null, failures: 0, selected: null} : idleTask();

/* An answer to the POST, believed only for the dataset and request it was asked for. */
export function answered(task, datasetId, ask, ans){
  if (task.dataset !== datasetId || task.ask !== ask) return task;
  if (ans.state === "done")
    return Object.assign({}, task, {phase: "ready", state: "done", result: ans.result, error: null, failures: 0});
  if (ans.state === "error")
    return Object.assign({}, task, {phase: "error", state: "error", error: ans.error || "the search stopped"});
  return Object.assign({}, task, {phase: "waiting", state: ans.state, failures: 0});
}

export function failed(task, datasetId, ask, err){
  if (task.dataset !== datasetId || task.ask !== ask || task.phase !== "waiting") return task;
  const m = String((err && err.message) || err || "unknown error");
  const failures = task.failures + 1;
  if ((err && err.status && err.status < 500) || (err && err.stale) || failures >= MAX_FAILURES)
    return Object.assign({}, task, {phase: "error", state: "error", error: errorText(m), failures});
  return Object.assign({}, task, {failures});
}

export const nextAction = task => task.phase === "waiting" ? {delay: task.failures ? 2000 : POLL_MS} : null;

export function errorText(message){
  const m = String(message || "");
  if (/predates|restart/i.test(m)) return "This server predates activity cliffs — restart it.";
  return m || "Something went wrong.";
}

export function waitingText(state){
  return state === "searching" ? "Searching for pairs above the similarity threshold…"
    : "Preparing the dataset's fingerprints…";
}

/* ---------------- what the answer says ---------------- */

export const REFUSALS = {
  no_target: "No cliff view",
  assay_undeclared: "Declare the assay to see cliffs",
  needs_threshold: "Say the smallest difference that counts",
};

export const isRefusal = result => !!result && Object.prototype.hasOwnProperty.call(REFUSALS, result.status);
export const isLabels = result => !!result && result.status === "ready_labels";

export const fixed = (v, n) => v === null || v === undefined || !Number.isFinite(v) ? "—" : v.toFixed(n);
export const count = n => String(Math.round(n)).replace(/\B(?=(\d{3})+(?!\d))/g, ",");

export function thresholdText(result){
  const t = result.thresholds, units = result.units ? " " + result.units : "";
  const parts = ["similarity ≥ " + fixed(t.min_similarity, 2)];
  if (!isLabels(result) && t.min_delta !== null) parts.push("|difference| ≥ " + fixed(t.min_delta, 2) + units);
  const d = [];
  if (t.min_similarity !== t.min_similarity_default) d.push("default similarity " + fixed(t.min_similarity_default, 2));
  if (!isLabels(result) && t.min_delta_default !== null && t.min_delta !== t.min_delta_default)
    d.push("default difference " + fixed(t.min_delta_default, 2));
  return "Thresholds: " + parts.join(", ") + (d.length ? " (" + d.join("; ") + ")" : "") + ".";
}

/* The headline: how many, out of what, and how many of them are shown. */
export function headline(result){
  const c = result.counts, labels = isLabels(result);
  const what = labels ? "label flips" : "cliffs";
  const shown = Math.min(result.limit, c.cliffs);
  return count(c.cliffs) + " " + what + " among " + count(c.pairs_compared) + " comparable pairs" +
    (c.cliffs > shown ? "; the top " + count(shown) + " by " + (labels ? "similarity" : "SALI") + " are shown" : "") + ".";
}

/* The notes on the pair search the list is made from. {kind: "warn"|"info", text}. */
export function candidateNotes(result){
  const k = result.candidates, notes = [];
  if (k.incomplete)
    notes.push({kind: "warn", text: "Incomplete: the pair search stopped at its work limit after " +
      count(k.work.pairs_examined) + " of " + count(k.work.pairs_total) + " comparisons, so qualifying pairs " +
      "in the part not searched are missing. Raise the minimum similarity to search less."});
  if (k.truncated)
    notes.push({kind: "warn", text: "Only the " + count(k.examined) + " most similar of " + count(k.total_qualifying) +
      " pairs at this similarity could be examined; qualifying pairs of lower similarity are not in this list. " +
      "Raise the minimum similarity to examine all of them."});
  if (k.complete)
    notes.push({kind: "info", text: count(k.total_qualifying) + " pairs at or above the minimum similarity were examined."});
  return notes;
}

/* [{label, value, note}] for the excluded pairs: the count and why, never silent. */
export function exclusionRows(result){
  const ex = result.counts.excluded, why = result.reasons;
  return Object.keys(ex).map(k => ({label: k.replace(/_/g, " "), value: String(ex[k]), note: why[k] || ""}));
}

const unitsOf = result => result.units ? " " + result.units : "";

/* One row per listed pair. `key` names it for selection. Regression: the pair's high and low ends. */
export function cliffRows(result){
  const u = unitsOf(result);
  return result.cliffs.map((c, i) => {
    if (isLabels(result))
      return {key: pairKey(c.a.row_id, c.b.row_id, c.assay), rank: i + 1, rows: [c.a.row_id, c.b.row_id],
        similarity: fixed(c.similarity, 3), first: String(c.a.label), second: String(c.b.label),
        score: "", delta: "", assay: assayText(c.assay), pair: c};
    return {key: pairKey(c.low.row_id, c.high.row_id, c.assay), rank: i + 1, rows: [c.high.row_id, c.low.row_id],
      similarity: fixed(c.similarity, 3), first: fixed(c.high.value, 2) + u, second: fixed(c.low.value, 2) + u,
      score: fixed(c.sali, 1), delta: fixed(c.delta, 2) + u, assay: assayText(c.assay), pair: c};
  });
}

export const pairKey = (a, b, assay) => a + ":" + b + ":" + (assay === null || assay === undefined ? "" : assay);
export const assayText = a => a === null || a === undefined ? "the one assay" : "assay " + a;

/* Similarity-1 pairs between different structures: a delta, no SALI, ranked by |delta|. */
export function indistinguishableRows(result){
  const u = unitsOf(result);
  return result.indistinguishable.map(c => isLabels(result)
    ? {key: pairKey(c.a.row_id, c.b.row_id, c.assay), rows: [c.a.row_id, c.b.row_id], first: String(c.a.label),
       second: String(c.b.label), delta: "", assay: assayText(c.assay), pair: c}
    : {key: pairKey(c.low.row_id, c.high.row_id, c.assay), rows: [c.high.row_id, c.low.row_id],
       first: fixed(c.high.value, 2) + u, second: fixed(c.low.value, 2) + u, delta: fixed(c.delta, 2) + u,
       assay: assayText(c.assay), pair: c});
}

export const INDISTINGUISHABLE_NOTE =
  "Different structures that ECFP4 cannot tell apart (similarity 1). They have no finite SALI, so they are " +
  "ranked by the size of the difference and never mixed into the cliffs above. Not duplicates.";
export const SAME_STRUCTURE_NOTE =
  "The same canonical structure written on several rows: one compound for analysis (the median of its exact " +
  "measurements in each assay), excluded from cliffs and shown here for data quality.";

export function replicatedRows(result){
  return result.same_structure.replicated.map(r => ({
    rows: r.row_ids.join(", "),
    assays: r.assays.map(a => (a.assay === null ? "n=" : a.assay + ": n=") + a.n +
      (a.spread && a.spread.min !== a.spread.max ? " (" + fixed(a.spread.min, 2) + "–" + fixed(a.spread.max, 2) + ")" : "")).join("; "),
  }));
}

/* ---------------- one pair's comparison ---------------- */

/* phase: idle | starting | running | done | cancelled | error. */
export const idleCompare = () => ({pair: null, phase: "idle", job: null, result: null, error: null, failures: 0});

export const startCompare = pair => ({pair, phase: "starting", job: null, result: null, error: null, failures: 0});

/* A progress dict (from the POST or a poll) for this pair's job. A job's answer for another pair
   paints nothing. */
export function compareProgressed(task, pair, p){
  if (!task.pair || task.pair !== pair || !p) return task;
  if (p.state === "done")
    return Object.assign({}, task, {phase: "done", job: p, result: p.result || null, error: null});
  if (p.state === "cancelled") return Object.assign({}, task, {phase: "cancelled", job: p});
  if (p.state === "error") return Object.assign({}, task, {phase: "error", job: p, error: p.error || "the comparison failed"});
  return Object.assign({}, task, {phase: "running", job: p, failures: 0});
}

export function compareFailed(task, pair, err){
  if (!task.pair || task.pair !== pair || (task.phase !== "starting" && task.phase !== "running")) return task;
  const m = String((err && err.message) || err || "unknown error");
  const failures = task.failures + 1;
  if (task.phase === "starting" || (err && err.status && err.status < 500) || failures >= MAX_FAILURES)
    return Object.assign({}, task, {phase: "error", error: m, failures});
  return Object.assign({}, task, {failures});
}

export const canCancel = task => (task.phase === "running" || task.phase === "starting") && !!task.job && !!task.job.id;

export function compareDelay(task){
  return task.phase === "running" ? (task.failures ? 2000 : COMPARE_POLL_MS) : null;
}

/* What the comparison shows: a status line, a label when it is not the whole answer, and whether the
   atoms are highlighted. */
export function comparisonView(task){
  switch (task.phase){
    case "idle": return null;
    case "starting": case "running":
      return {kind: "running", text: "Comparing the two structures (maximum common substructure)…", highlight: false};
    case "cancelled": return {kind: "cancelled", text: "Comparison cancelled.", highlight: false};
    case "error": return {kind: "error", text: "The comparison failed: " + task.error, highlight: false};
    default: break;
  }
  const r = task.result;
  if (!r) return {kind: "error", text: "The comparison returned nothing.", highlight: false};
  const t = r.settings ? r.settings.timeout_s : null;
  if (r.status === "complete")
    return {kind: "complete", highlight: true, text: "Common substructure: " + r.mcs.n_atoms + " atoms. Highlighted atoms differ.", label: ""};
  if (r.status === "partial")
    return {kind: "partial", highlight: true, label: "partial",
      text: "Partial result: the search hit its " + (t || "") + " s time limit, so this is the best common substructure found so far (" +
        r.mcs.n_atoms + " atoms), not necessarily the largest. Highlighted atoms differ from it."};
  if (r.status === "none")
    return {kind: "none", highlight: false, label: "", text: "No common substructure was found under these settings."};
  return {kind: "no_highlight", highlight: false, label: "no highlighting", text: r.reason || "No highlighting could be made."};
}

export function settingsText(r){
  const s = r && r.settings;
  if (!s) return "";
  return "Matching: atoms by element, bonds by order, rings only to rings" + (s.complete_rings_only ? ", complete rings only" : "") +
    "; time limit " + s.timeout_s + " s; deterministic atom order (" + (r.version ? "v" + r.version : "") + ").";
}

/* ---------------- the model overlay ---------------- */

/* One model's reading of the pair as lines of text. The flag is agreement with the data, never
   performance, and the training-data statement is only what the model's provenance supports. */
export function modelView(m, units){
  const u = units ? " " + units : "";
  const sides = ["high", "low"].map(s => {
    const p = m.predictions[s];
    if (!p) return null;
    if (m.kind === "classification")
      return {side: s, row: p.row_id, text: p.error ? p.error : String(p.prediction) +
        (p.probabilities && p.probabilities.length ? " (" + p.probabilities.map(x => "P(" + x.class + ") " + fixed(x.probability, 2)).join(", ") + ")" : "")};
    return {side: s, row: p.row_id, text: p.error ? p.error : fixed(p.prediction, 2) + (m.units ? " " + m.units : u)};
  }).filter(Boolean);
  const out = {name: m.experiment.name, label: m.label, sides, comparable: m.comparable, reason: m.reason || "",
    delta: null, flag: null, training: trainingView(m.training_data)};
  if (m.comparable)
    out.delta = "Predicted difference " + fixed(m.predicted_delta, 2) + (m.units ? " " + m.units : "") +
      " against the measured " + fixed(m.measured_delta, 2) + (m.units ? " " + m.units : "") + ".";
  if (m.misses === true) out.flag = {text: "The model misses this cliff: " + m.misses_reason + ".", note: m.wording};
  else if (m.misses === false) out.flag = {text: "The model's predictions agree with the data for this pair.", note: m.wording, ok: true};
  else out.flag = {text: "No comparison with the measurements: " + (m.reason || "not comparable") + ".", note: ""};
  return out;
}

export function trainingView(td){
  if (!td) return {text: "", lines: []};
  if (!td.available) return {text: "Whether these structures are in the model's training data cannot be said: " + td.reason + ".", lines: []};
  return {text: "By canonical structure, against " + td.basis.replace(/^canonical structure match against /, "") + ":",
    lines: td.found.map((f, i) => (i === 0 ? "higher" : "lower") + "-activity structure " + (f ? td.wording[0] : td.wording[1]))};
}
