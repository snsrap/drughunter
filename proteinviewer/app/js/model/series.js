/* The series view, as the page reasons about it: how each group and statistic is worded,
   which of the states (regression, classification, no target, undeclared assay) it is in,
   how the R-group table's columns are sorted and how its cells are shaded. Pure -- no DOM,
   no fetch -- so it is testable without a browser (`npm test`).

   The server sends the answers (ligandbench/series.py): group counts that reconcile with
   the dashboard, statistics over comparable exact members only, and an R-group table with
   its undecomposed molecules and reasons. Nothing here recomputes a statistic; it only
   chooses words and colours. */

import {count, number} from "./summary.js";

export {idleTask, startTask, finishTask, failTask} from "./summary.js";

/* What the server's refusal says; a server older than this page has no such endpoint. */
export function errorText(message){
  return /no such endpoint/i.test(message || "")
    ? "This server predates the series view — restart it." : String(message || "The series could not be computed.");
}

export function panelState(task){
  if (!task || !task.id) return {kind: "idle"};
  if (task.status === "loading") return {kind: "loading"};
  if (task.status === "error") return {kind: "error", message: task.error || "The series could not be computed."};
  if (task.status === "ready" && task.data) return {kind: "ready"};
  return {kind: "error", message: "The series came back empty."};
}

const plural = (n, one, many) => count(n) + " " + (n === 1 ? one : (many || one + "s"));

/* ---------------- the groups ---------------- */

export const SPREAD_LEGEND =
  "Spread is the interquartile range: the third quartile minus the first, over the exact " +
  "measurements of one compound each (replicates take their median). Bounds (<, >) and " +
  "missing values are counted beside it and never averaged.";

/* "5 compounds (6 rows)": compounds are distinct canonical structures, rows may repeat them. */
export function sizeText(g){
  const c = plural(g.n_compounds, "compound");
  return g.n_rows === g.n_compounds ? c : c + " (" + plural(g.n_rows, "row") + ")";
}

/* One statistic line per assay: [label, value] pairs naming n, and a note for what is not in it. */
export function statLines(entry, units, classification){
  const u = units ? " " + units : "";
  if (classification){
    const rows = entry.classes.map(c => [c.label, count(c.n)]);
    const majority = entry.majority !== null && entry.majority !== undefined
      ? "majority class: " + entry.majority
      : entry.majority_tie ? "tie between " + entry.majority_tie.join(", ") : "";
    return {n: entry.n, cells: rows, majority, note: classNote(entry)};
  }
  const cells = entry.n ? [
    ["min", number(entry.min) + u], ["median", number(entry.median) + u], ["max", number(entry.max) + u],
    ["spread (IQR)", number(entry.iqr) + u],
  ] : [];
  return {n: entry.n, cells, majority: "", note: regressionNote(entry)};
}

function regressionNote(e){
  const parts = [];
  if (e.n_censored) parts.push(plural(e.n_censored, "compound") + " with only a bound (<, >), not averaged");
  if (e.n_missing) parts.push(plural(e.n_missing, "compound") + " without a value");
  return parts.join("; ");
}

function classNote(e){
  const parts = [];
  if (e.n_conflicting) parts.push(plural(e.n_conflicting, "compound") + " with disagreeing labels");
  if (e.n_missing) parts.push(plural(e.n_missing, "compound") + " without a label");
  return parts.join("; ");
}

/* "best" appears only when the server recorded the target's direction (it sends `best`). */
export function bestText(entry, units){
  if (!entry.best) return "";
  return "best compound: " + number(entry.best.value) + (units ? " " + units : "") + " (row " + entry.best.row_id + ")";
}

/* What a group shows where its statistics would be. */
export function statsView(stats){
  if (stats.state === "no_target") return {kind: "none", message: "No target: size and scaffold only."};
  if (stats.state === "assay_undeclared") return {kind: "prompt", message: stats.reason};
  const classification = stats.state === "classification";
  return {
    kind: stats.state,
    units: stats.units || "",
    unassigned: stats.n_unassigned
      ? plural(stats.n_unassigned, "compound") + " with a blank assay, compared with nothing" : "",
    direction: classification ? "" : (stats.direction ? "" : stats.direction_note || ""),
    assays: stats.assays.map(a => ({
      name: a.assay, ...statLines(a, stats.units, classification),
      best: classification ? "" : bestText(a, stats.units),
    })),
  };
}

/* The group list, in the order the server gave: series, then the acyclic group. The container of
   small groups is last and is never a series. */
export function groupViews(data){
  const groups = data.groups.map(g => ({
    kind: g.empty_scaffold ? "empty" : "series",
    id: g.scaffold, title: g.empty_scaffold ? "no ring scaffold" : g.scaffold, svg: g.svg,
    size: sizeText(g), decomposable: g.decomposable, reason: g.decomposable_reason || "",
    stats: statsView(g.stats),
  }));
  const o = data.other;
  const other = {
    kind: "other", id: "", title: "other small groups", svg: "",
    size: plural(o.n_compounds, "compound") + " (" + plural(o.n_rows, "row") + ") in " +
      plural(o.n_scaffolds, "scaffold"),
    decomposable: false, reason: "", stats: null, note: o.note,
    scaffolds: o.scaffolds.map(s => ({scaffold: s.scaffold, text: plural(s.n_compounds, "compound")})),
    truncated: o.scaffolds_truncated,
  };
  return other.scaffolds.length || o.n_scaffolds ? [...groups, other] : groups;
}

/* One line saying how the counts tie back to the dashboard's scaffold concentration. */
export function reconcileText(data){
  const r = data.reconcile;
  const parts = [plural(r.n_distinct, "distinct scaffold"), "largest group " + plural(r.largest_group_size, "row"),
    plural(r.acyclic_rows, "acyclic row")];
  if (r.n_unscaffolded) parts.push(plural(r.n_unscaffolded, "row") + " without a scaffold");
  return "Same counts as the dashboard's scaffold concentration over " + plural(r.n_structures, "valid structure") +
    ": " + parts.join(", ") + ".";
}

export function omittedText(data){
  const o = data.omitted;
  return o && o.n_series ? plural(o.n_series, "smaller series") + " (" + plural(o.n_compounds, "compound") +
    ") not listed: " + o.reason + "." : "";
}

/* ---------------- the R-group table ---------------- */

/* Colour-blind safe: a sequential single-hue scale (ColorBrewer Blues, light to dark) for a
   measurement; the Okabe-Ito palette for classes, always beside the class name. */
const RAMP = [[222, 235, 247], [158, 202, 225], [66, 146, 198], [8, 81, 156]];
const OKABE_ITO = ["#0072b2", "#e69f00", "#009e73", "#cc79a7", "#56b4e9", "#d55e00", "#f0e442", "#999999"];

const mix = (a, b, t) => a.map((x, i) => Math.round(x + (b[i] - x) * t));
const rgb = c => "rgb(" + c.join(",") + ")";
const luminance = c => (0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]) / 255;

/* {background, color} for a value between lo and hi; the text colour is chosen for contrast. */
export function shade(value, lo, hi){
  if (value === null || value === undefined || !Number.isFinite(value)) return null;
  const t = hi > lo ? Math.min(1, Math.max(0, (value - lo) / (hi - lo))) : 0.5;
  const pos = t * (RAMP.length - 1), i = Math.min(RAMP.length - 2, Math.floor(pos));
  const c = mix(RAMP[i], RAMP[i + 1], pos - i);
  return {background: rgb(c), color: luminance(c) > 0.55 ? "#111a1c" : "#ffffff"};
}

export function classColor(label, labels){
  const i = labels.indexOf(label);
  if (i < 0) return null;
  const hex = OKABE_ITO[i % OKABE_ITO.length];
  const c = [1, 3, 5].map(k => parseInt(hex.slice(k, k + 2), 16));
  return {background: hex, color: luminance(c) > 0.55 ? "#111a1c" : "#ffffff"};
}

export const isRegression = t => t.state === "regression";
export const isClassification = t => t.state === "classification";

/* The classes of a classification table, in a stable order. */
export function tableClasses(t){
  return [...new Set(t.rows.map(r => r.measurement && r.measurement.state === "class" ? r.measurement.label : null)
    .filter(x => x !== null))].sort();
}

/* The range the shading runs over: the table's own exact values. */
export function valueRange(t){
  const v = t.rows.map(r => r.measurement && r.measurement.state === "exact" ? r.measurement.value : null)
    .filter(x => x !== null);
  return v.length ? {lo: Math.min(...v), hi: Math.max(...v)} : null;
}

/* What the value column says and how it is shaded, per row: {text, style|null, title}. */
export function measurementCell(row, t, range, classes){
  const m = row.measurement;
  if (!m) return {text: "", style: null, title: ""};
  const units = t.target && t.target.units ? " " + t.target.units : "";
  if (m.state === "exact"){
    const rep = m.n > 1 ? " (median of " + m.n + ", " + number(m.min) + " to " + number(m.max) + ")" : "";
    return {text: number(m.value) + (m.n > 1 ? " ×" + m.n : ""), title: number(m.value) + units + rep,
      style: range ? shade(m.value, range.lo, range.hi) : null};
  }
  if (m.state === "class") return {text: m.label, title: "class " + m.label, style: classColor(m.label, classes)};
  if (m.state === "censored") return {text: m.qualifier + " (bound)", title: "a bound, not a measurement: not shaded", style: null};
  if (m.state === "conflicting") return {text: "labels differ", title: m.labels.join(" / "), style: null};
  if (m.state === "other_assay") return {text: "other assay", title: "no measurement in the assay shown", style: null};
  return {text: "—", title: "no value", style: null};
}

/* The legend under the table: what the colours mean, in the target's units. */
export function legendView(t){
  if (t.state === "no_target") return {kind: "none", text: "No target: the cells are not shaded."};
  if (t.state === "assay_undeclared") return {kind: "none", text: t.state_reason};
  if (t.state === "classification")
    return {kind: "classes", classes: tableClasses(t), text: "Cell colour is the class (Okabe-Ito palette); the class name is always written."};
  const r = valueRange(t);
  const units = t.target && t.target.units ? " " + t.target.units : "";
  return r ? {kind: "ramp", lo: number(r.lo) + units, hi: number(r.hi) + units,
    text: "Cell shade runs from the lowest to the highest exact value in this table" + (units ? " (" + units.trim() + ")" : "") +
      (t.target && t.target.direction === "higher" ? "; darker is higher (more potent)" : "; darker is a higher value, not necessarily better") + "."}
    : {kind: "none", text: "No exact measurement in this table to shade."};
}

/* Sortable columns: the attachment points, the value, and each prediction's value and residual. */
export function columns(t){
  const cols = t.attachment_points.map(p => ({key: "r:" + p, label: p, kind: "rgroup", point: p}));
  if (t.state === "regression" || t.state === "classification")
    cols.push({key: "value", label: t.state === "regression"
      ? (t.target.column || "value") + (t.target.units ? " (" + t.target.units + ")" : "")
      : t.target.column || "class", kind: "value"});
  (t.predictions || []).forEach((p, i) => {
    cols.push({key: "pred:" + i, label: p.label + (p.units ? " (" + p.units + ")" : ""), kind: "prediction", set: i});
    if (p.kind === "regression") cols.push({key: "resid:" + i, label: "residual (prediction − measurement)", kind: "residual", set: i});
  });
  return cols;
}

/* The sort key of a row in a column: a number, a string, or null (always last). */
export function sortValue(row, col, t){
  if (col.kind === "rgroup"){
    const c = row.cells[col.point];
    return c === null || c === undefined ? null : c === "H" ? "" : c;
  }
  if (col.kind === "value"){
    const m = row.measurement;
    if (!m) return null;
    return m.state === "exact" ? m.value : m.state === "class" ? m.label : null;
  }
  const idx = t.rows.indexOf(row);
  const cell = ((t.predictions || [])[col.set] || {values: []}).values[idx];
  if (!cell) return null;
  if (col.kind === "prediction") return cell.value !== undefined ? cell.value : cell.predicted;
  return cell.residual === undefined ? null : cell.residual;
}

/* A stable sort; rows with no value stay at the end whichever way it runs. */
export function sortRows(t, key, dir){
  const col = columns(t).find(c => c.key === key);
  const rows = t.rows.slice();
  if (!col) return rows;
  const sign = dir === "desc" ? -1 : 1;
  const keyed = rows.map((r, i) => ({r, i, v: sortValue(r, col, t)}));
  keyed.sort((a, b) => {
    if (a.v === null && b.v === null) return a.i - b.i;
    if (a.v === null) return 1;
    if (b.v === null) return -1;
    const c = typeof a.v === "number" && typeof b.v === "number" ? a.v - b.v : String(a.v).localeCompare(String(b.v));
    return c ? sign * c : a.i - b.i;
  });
  return keyed.map(k => k.r);
}

/* A prediction cell as text: a value with its own target label, or why there is none. */
export function predictionText(block, cell){
  if (!cell) return "";
  if (cell.error) return "no prediction";
  if (block.kind === "regression") return number(cell.value);
  return cell.predicted + " (" + cell.probabilities.map(p => p.class + " " + number(p.p)).join(", ") + ")";
}

export const residualText = cell =>
  !cell ? "" : cell.residual === null || cell.residual === undefined ? "unavailable" : number(cell.residual);

/* Where a bounded table says so. */
export function boundText(t){ return t.bounded ? t.bound_note : ""; }

/* One request key per (dataset, series, minimum size, assay), so a stale answer is dropped. */
export const tableKey = (id, scaffold, minSize, assay) => [id, scaffold, minSize, assay || ""].join("\u0001");
