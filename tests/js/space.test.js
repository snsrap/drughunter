// The chemical-space map's own logic: colours and palettes, placement and hit-testing, the
// words under the plot and in the legend, the colourings a dataset offers, and that one
// model's colouring is never another's: run with `npm test`.
import {test} from "node:test";
import assert from "node:assert/strict";

import {
  SEQUENTIAL, DIVERGING, CATEGORICAL, GREY, colourAt, categoryColour, pointStyle, project, hits,
  stepIndex, rowIndex, axisText, fitText, legend, pointText, colourOptions, keepOption,
  colourRequestKey, filterKey, isTerminal, prepareFailure,
} from "../../proteinviewer/app/js/model/space.js";

const layout = {x: [0, 10, 5], y: [0, 0, 10], row_id: [0, 2, 5], row_ids: [[0, 1], [2], [5]],
  n_structures: 3, n_skipped_rows: 1, sampled: false, variance_explained: [0.234, 0.1]};

test("the palettes are the colour-blind safe ones, and categories repeat only past seven", () => {
  assert.equal(CATEGORICAL.length, 7);           // Okabe-Ito
  assert.equal(new Set(CATEGORICAL).size, 7);
  assert.equal(categoryColour(0), categoryColour(7));
  assert.equal(categoryColour(-1), CATEGORICAL[6]);
  assert.equal(colourAt({min: 0, max: 1}, 0), SEQUENTIAL[0]);
  assert.equal(colourAt({min: 0, max: 1}, 1), SEQUENTIAL[4]);
  assert.equal(colourAt({min: -2, max: 2, diverging: true}, 0), DIVERGING[2]);   // zero is the neutral
  assert.equal(colourAt({min: 0, max: 1}, 99), SEQUENTIAL[4]);                    // clamped, not extrapolated
  assert.equal(colourAt({min: 3, max: 3}, 3), colourAt({min: 0, max: 2}, 1));     // a flat scale is its middle
});

test("a point's style: values coloured, bounds hollow diamonds, the rest grey", () => {
  const c = {available: true, kind: "regression", scale: {min: 0, max: 10, diverging: false},
    state: "vcmx", value: [10, null, null, null]};
  assert.deepEqual(pointStyle(c, 0), {fill: SEQUENTIAL[4], shape: "circle"});
  assert.deepEqual(pointStyle(c, 1), {fill: null, shape: "diamond"});    // never on the scale
  assert.deepEqual(pointStyle(c, 2), {fill: GREY, shape: "circle"});
  assert.deepEqual(pointStyle(c, 3), {fill: GREY, shape: "square"});
  assert.equal(pointStyle(null, 0).fill, GREY);                            // no colouring yet or at all
  const k = {available: true, kind: "classification", classes: ["a", "b"], state: "vv", value: [0, 1]};
  assert.equal(pointStyle(k, 1).fill, CATEGORICAL[1]);
});

test("project keeps distances (one scale), centres, and puts larger y higher", () => {
  const {px, py} = project(layout, 200, 120, 10);
  assert.equal(px.length, 3);
  const dx = px[1] - px[0], dy = py[0] - py[2];            // x 0..10 and y 0..10 are the same length
  assert.ok(Math.abs(dx - dy) < 1e-3);
  assert.ok(py[2] < py[0]);                                  // y grows upward
  assert.ok(px[0] >= 10 && px[1] <= 190 && py[2] >= 10 && py[0] <= 110);
  assert.ok(Math.abs((px[0] + px[1]) / 2 - 100) < 1e-3);
  const one = project({x: [3], y: [3]}, 100, 100, 10);
  assert.ok(Number.isFinite(one.px[0]) && Number.isFinite(one.py[0]));
});

test("hits list every overlapping point, nearest first, and none far away", () => {
  const px = Float32Array.from([10, 10, 12, 80]), py = Float32Array.from([10, 10, 10, 10]);
  assert.deepEqual(hits(px, py, 10, 10, 5), [0, 1, 2]);       // duplicates at one position are all there
  assert.deepEqual(hits(px, py, 11.9, 10, 5), [2, 0, 1]);
  assert.deepEqual(hits(px, py, 50, 50, 5), []);
});

test("the keyboard walks the points and wraps", () => {
  assert.equal(stepIndex(-1, 1, 3), 0);
  assert.equal(stepIndex(-1, -1, 3), 2);
  assert.equal(stepIndex(2, 1, 3), 0);
  assert.equal(stepIndex(0, -1, 3), 2);
  assert.equal(stepIndex(0, 1, 0), -1);
});

test("every row of a structure reaches its point", () => {
  const m = rowIndex(layout);
  assert.equal(m.get(0), 0); assert.equal(m.get(1), 0); assert.equal(m.get(2), 1); assert.equal(m.get(5), 2);
  assert.equal(m.get(3), undefined);                         // a row with no structure is on no point
});

test("the captions say what the axes are and how many were fitted", () => {
  const a = axisText({...layout, method: "PCA"});
  assert.match(a, /Embedding: PCA/); assert.match(a, /23\.4%/); assert.match(a, /10%/);
  assert.match(fitText(layout), /3 distinct structures, all used to fit/);
  assert.match(fitText(layout), /1 row with no valid structure is not on the map/);
  const s = fitText({...layout, sampled: true, n_fitted: 2, n_projected: 1, seed: 7, n_skipped_rows: 0});
  assert.match(s, /2 of 3 distinct structures/); assert.match(s, /seed 7/); assert.match(s, /1 are projected/);
});

test("the legend carries the colouring's own scale, units and markers", () => {
  const c = {available: true, kind: "regression", label: "Ki (nM)", units: "nM", caveat: "",
    scale: {min: 1, max: 9, diverging: false}, n_points: {value: 5, censored: 2, missing: 1, unavailable: 0},
    model: null};
  const l = legend(c);
  assert.equal(l.kind, "ramp"); assert.equal(l.min, 1); assert.equal(l.max, 9); assert.equal(l.units, "nM");
  assert.deepEqual(l.markers.map(m => [m.shape, m.n]), [["diamond", 2], ["circle-grey", 1]]);
  const r = legend({...c, scale: {min: -3, max: 3, diverging: true}, model: {name: "m"}});
  assert.equal(r.diverging, true); assert.equal(r.model, "m"); assert.deepEqual(r.stops, DIVERGING);
  const k = legend({available: true, kind: "classification", label: "c", classes: ["a", "b"], n_points: {}});
  assert.deepEqual(k.items.map(i => i.label), ["a", "b"]);
  assert.equal(legend({available: false, reason: "why"}).reason, "why");
  assert.equal(legend(null), null);
});

test("a point's text is its value, or why it has none", () => {
  const c = {available: true, kind: "regression", units: "nM", state: "vc", value: [2.12345, null], notes: {"1": "bound >10"}};
  assert.equal(pointText(c, 0), "2.123 nM");
  assert.equal(pointText(c, 1), "bound >10");
  assert.equal(pointText(null, 0), "");
});

test("colourings: the target, then each model's prediction and (for a number) its residual", () => {
  const regression = {target: {column: "pKi", kind: "regression"}, predictions: [
    {key: "pred_a", experiment: {name: "A"}, outputs: [{name: "value"}]},
    {key: "pred_b", experiment: {name: "B", deleted: true}, outputs: [{name: "value"}]}]};
  assert.deepEqual(colourOptions(regression).map(o => o.value),
    ["target", "prediction:pred_a", "residual:pred_a", "prediction:pred_b", "residual:pred_b"]);
  assert.match(colourOptions(regression)[3].label, /model deleted/);
  const cls = {target: {column: "c", kind: "classification"}, predictions: [
    {key: "pred_a", experiment: {name: "A"}, outputs: [{name: "class"}]}]};
  assert.deepEqual(colourOptions(cls).map(o => o.value), ["target", "prediction:pred_a"]);   // no residual of a class
  assert.deepEqual(colourOptions({target: null}).map(o => o.mode), ["none"]);                 // layout only
  assert.equal(keepOption(colourOptions(regression), "residual:pred_gone"), "target");        // a removed model falls back
  assert.equal(keepOption(colourOptions(regression), "residual:pred_b"), "residual:pred_b");
});

test("a colouring's request key changes with the layout, the mode and the model", () => {
  const a = colourRequestKey("L", {mode: "prediction", set: "pred_a"});
  assert.notEqual(a, colourRequestKey("L", {mode: "prediction", set: "pred_b"}));    // another model, another colouring
  assert.notEqual(a, colourRequestKey("L", {mode: "residual", set: "pred_a"}));
  assert.notEqual(a, colourRequestKey("M", {mode: "prediction", set: "pred_a"}));
  assert.equal(a, colourRequestKey("L", {mode: "prediction", set: "pred_a"}));
});

test("the grid's filters are a stable key", () => {
  assert.equal(filterKey(null), "[]");
  assert.equal(filterKey({filters: []}), "[]");
  const f = {filters: [{key: "row_id", op: "gt", value: 3}]};
  assert.equal(filterKey(f), filterKey({filters: [{key: "row_id", op: "gt", value: 3}]}));
  assert.notEqual(filterKey(f), "[]");
});

test("the preparation job: when it is over and what failure says", () => {
  assert.ok(isTerminal("done") && isTerminal("error") && isTerminal("cancelled"));
  assert.ok(!isTerminal("running") && !isTerminal("queued"));
  assert.equal(prepareFailure({state: "done"}), "");
  assert.match(prepareFailure({state: "error", error: "no RDKit"}), /no RDKit/);
  assert.match(prepareFailure({state: "cancelled"}), /cancelled/);
});
