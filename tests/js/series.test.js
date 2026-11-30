// The series view's own logic -- how groups and statistics are worded, which state each is in,
// how the R-group table is sorted and shaded: run with `npm test`. The answers below have the
// shape ligandbench/series.py returns (and proteinviewer/series.py joins predictions onto).
import {test} from "node:test";
import assert from "node:assert/strict";

import {
  sizeText, statsView, groupViews, reconcileText, omittedText, shade, classColor, columns,
  sortRows, measurementCell, legendView, valueRange, tableClasses, predictionText, residualText,
  panelState, startTask, errorText, tableKey, bestText,
} from "../../proteinviewer/app/js/model/series.js";

const entry = (over = {}) => ({assay: null, n_in_assay: 5, n: 4, n_censored: 1, n_missing: 0,
  min: 10, q1: 17.5, median: 30, q3: 55, max: 100, iqr: 37.5, ...over});

const group = (stats, over = {}) => ({scaffold: "c1ccccc1", label: "c1ccccc1", empty_scaffold: false, svg: "",
  is_series: true, n_compounds: 5, n_rows: 5, decomposable: true, decomposable_reason: null, stats, ...over});

const regressionStats = (e = entry(), over = {}) => ({state: "regression", n_unassigned: null, units: "nM",
  direction: null, direction_note: "no direction is recorded for y", assays: [e], ...over});

const data = (groups, other = {}) => ({
  reconcile: {n_structures: 13, n_distinct: 6, largest_group_size: 5, acyclic_rows: 3, n_unscaffolded: 0},
  omitted: {n_series: 0, n_compounds: 0, n_rows: 0, reason: null},
  groups,
  other: {n_scaffolds: 2, n_compounds: 2, n_rows: 2, note: "not a chemical series", scaffolds: [], scaffolds_truncated: false, ...other},
});

test("a regression group names n and gives min, median, max and the interquartile range", () => {
  const v = statsView(regressionStats());
  assert.equal(v.kind, "regression");
  const [a] = v.assays;
  assert.equal(a.n, 4);
  assert.deepEqual(a.cells.map(c => c[0]), ["min", "median", "max", "spread (IQR)"]);
  assert.equal(a.cells[3][1], "37.5 nM");
  assert.match(a.note, /1 compound with only a bound/);
  assert.equal(a.best, "");
});

test("no best compound without a recorded direction, and the reason is said", () => {
  assert.match(statsView(regressionStats()).direction, /no direction is recorded/);
  const e = entry({best: {smiles: "CCO", row_id: 3, value: 8.1}});
  const v = statsView(regressionStats(e, {direction: "higher", direction_note: "pKi"}));
  assert.equal(v.assays[0].best, "best compound: 8.1 nM (row 3)");
  assert.equal(v.direction, "");
  assert.equal(bestText(entry(), "nM"), "");
});

test("classification shows class counts and the majority, never a mean or a spread", () => {
  const e = {assay: null, n_in_assay: 5, n: 5, n_missing: 0, n_conflicting: 1,
    classes: [{label: "hi", n: 3}, {label: "lo", n: 2}], majority: "hi", majority_tie: null};
  const v = statsView({state: "classification", n_unassigned: null, units: null, assays: [e]});
  assert.equal(v.kind, "classification");
  assert.deepEqual(v.assays[0].cells, [["hi", "3"], ["lo", "2"]]);
  assert.equal(v.assays[0].majority, "majority class: hi");
  assert.match(v.assays[0].note, /disagreeing labels/);
  const tie = statsView({state: "classification", assays: [{...e, majority: null, majority_tie: ["hi", "lo"]}]});
  assert.match(tie.assays[0].majority, /tie between hi, lo/);
});

test("no target and an undeclared assay are states with their own message", () => {
  assert.deepEqual(statsView({state: "no_target", reason: "x"}), {kind: "none", message: "No target: size and scaffold only."});
  const p = statsView({state: "assay_undeclared", reason: "declare the assay"});
  assert.equal(p.kind, "prompt");
  assert.equal(p.message, "declare the assay");
});

test("the group list ends with the container, which is not a series and has no statistics", () => {
  const empty = group({state: "regression", assays: [entry()]}, {scaffold: "", empty_scaffold: true,
    is_series: false, decomposable: false, decomposable_reason: "no ring scaffold", n_compounds: 2, n_rows: 3});
  const views = groupViews(data([group(regressionStats()), empty]));
  assert.deepEqual(views.map(v => v.kind), ["series", "empty", "other"]);
  assert.equal(views[1].title, "no ring scaffold");
  assert.equal(views[1].decomposable, false);
  assert.equal(views[1].size, "2 compounds (3 rows)");
  assert.equal(views[0].size, "5 compounds");
  assert.equal(views[2].stats, null);
  assert.match(views[2].size, /2 compounds \(2 rows\) in 2 scaffolds/);
});

test("the counts are tied to the dashboard in words", () => {
  assert.match(reconcileText(data([])), /Same counts as the dashboard.*13 valid structures.*6 distinct scaffolds.*3 acyclic rows/);
  assert.equal(omittedText(data([])), "");
  const d = data([]); d.omitted = {n_series: 2, n_compounds: 6, n_rows: 6, reason: "only the 200 largest series are listed"};
  assert.match(omittedText(d), /2 smaller series.*not listed/);
});

test("shading is a single-hue ramp with readable text, and bounds are not shaded", () => {
  const lo = shade(0, 0, 10), hi = shade(10, 0, 10);
  assert.notEqual(lo.background, hi.background);
  assert.equal(lo.color, "#111a1c");   // dark text on the light end
  assert.equal(hi.color, "#ffffff");   // light text on the dark end
  assert.equal(shade(null, 0, 1), null);
  assert.ok(shade(5, 5, 5));            // a one-value table still shades
  assert.equal(classColor("x", ["a", "b"]), null);
  assert.notEqual(classColor("a", ["a", "b"]).background, classColor("b", ["a", "b"]).background);
});

const table = (over = {}) => ({
  state: "regression", state_reason: null, attachment_points: ["R1", "R2"],
  target: {column: "ki", units: "nM", direction: null}, bounded: false,
  rows: [
    {smiles: "a", row_ids: [0], cells: {R1: "H", R2: "C[*:2]"}, measurement: {state: "exact", n: 1, value: 20, min: 20, max: 20}},
    {smiles: "b", row_ids: [1], cells: {R1: "O[*:1]", R2: "C[*:2]"}, measurement: {state: "exact", n: 3, value: 5, min: 4, max: 9}},
    {smiles: "c", row_ids: [2], cells: {R1: "H", R2: "Cl[*:2]"}, measurement: {state: "censored", n: 1, qualifier: "<"}},
    {smiles: "d", row_ids: [3], cells: {R1: "H", R2: "N[*:2]"}, measurement: {state: "missing", n: 0}},
  ],
  predictions: [], undecomposed: [], assay_choices: ["A"], ...over,
});

test("the table's columns are the attachment points, the value and each model's prediction and residual", () => {
  const t = table({predictions: [
    {label: "m1", kind: "regression", units: "nM", values: []},
    {label: "m2", kind: "classification", values: []}]});
  assert.deepEqual(columns(t).map(c => c.key), ["r:R1", "r:R2", "value", "pred:0", "resid:0", "pred:1"]);
  assert.equal(columns(t)[2].label, "ki (nM)");
});

test("sorting is stable and rows without a value stay last in both directions", () => {
  const t = table();
  assert.deepEqual(sortRows(t, "value", "asc").map(r => r.smiles), ["b", "a", "c", "d"]);
  assert.deepEqual(sortRows(t, "value", "desc").map(r => r.smiles), ["a", "b", "c", "d"]);
  assert.deepEqual(sortRows(t, "r:R2", "asc").map(r => r.smiles), ["a", "b", "c", "d"]);  // C, C, Cl, N
  assert.equal(sortRows(t, "nope", "asc").length, 4);
});

test("a residual column sorts with unavailable residuals last", () => {
  const t = table({predictions: [{label: "m", kind: "regression", units: "nM", values: [
    {value: 25, residual: 5}, {value: 7, residual: null, residual_reason: "x"}, {value: 3, residual: -1}, {error: "no", residual: null}]}]});
  assert.deepEqual(sortRows(t, "resid:0", "asc").map(r => r.smiles), ["c", "a", "b", "d"]);
  assert.equal(residualText(t.predictions[0].values[1]), "unavailable");
  assert.equal(residualText(t.predictions[0].values[0]), "5");
  assert.equal(predictionText(t.predictions[0], t.predictions[0].values[3]), "no prediction");
});

test("value cells: exact values shade, replicates say so, bounds and gaps do not shade", () => {
  const t = table(), range = valueRange(t);
  assert.deepEqual(range, {lo: 5, hi: 20});
  const [a, b, c, d] = t.rows.map(r => measurementCell(r, t, range, []));
  assert.ok(a.style && b.style);
  assert.match(b.text, /×3/);
  assert.match(b.title, /median of 3, 4 to 9/);
  assert.equal(c.style, null);
  assert.match(c.title, /not shaded/);
  assert.equal(d.text, "—");
});

test("the legend gives units for a measurement, classes for a classification and a reason otherwise", () => {
  const l = legendView(table());
  assert.equal(l.kind, "ramp");
  assert.match(l.lo, /5 nM/);
  assert.match(l.text, /nM/);
  const cls = table({state: "classification", rows: [
    {measurement: {state: "class", label: "lo"}}, {measurement: {state: "class", label: "hi"}}, {measurement: {state: "class", label: "lo"}}]});
  assert.deepEqual(tableClasses(cls), ["hi", "lo"]);
  assert.equal(legendView(cls).kind, "classes");
  assert.match(legendView(table({state: "no_target"})).text, /No target/);
  assert.match(legendView(table({state: "assay_undeclared", state_reason: "declare it"})).text, /declare it/);
});

test("tasks and errors", () => {
  assert.equal(panelState(startTask("ds-1")).kind, "loading");
  assert.equal(panelState(null).kind, "idle");
  assert.match(errorText("no such endpoint"), /predates the series view/);
  assert.equal(errorText("bad scaffold"), "bad scaffold");
  assert.notEqual(tableKey("d", "c1ccccc1", 3, null), tableKey("d", "c1ccccc1", 3, "A"));
  assert.equal(sizeText({n_compounds: 1, n_rows: 1}), "1 compound");
});
