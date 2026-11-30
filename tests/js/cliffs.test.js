// Activity cliffs as the page reasons about them: run with `npm test`.
import {test} from "node:test";
import assert from "node:assert/strict";

import * as C from "../../proteinviewer/app/js/model/cliffs.js";

const regression = (over = {}) => Object.assign({
  status: "ready", units: "pKi", limit: 50,
  thresholds: {min_similarity: 0.55, min_delta: 2, min_similarity_default: 0.55, min_delta_default: 2},
  candidates: {total_qualifying: 1151, examined: 1151, truncated: false, incomplete: false, complete: true,
    work: {pairs_examined: 5565, pairs_total: 5565}},
  counts: {pairs_compared: 900, cliffs: 3, not_a_cliff: 880, indistinguishable: 1, excluded: {censored: 5, different_assay: 2},
    excluded_total: 7, same_structure: 0, replicated_structures: 1},
  reasons: {censored: "one measurement is a bound", different_assay: "not the same assay"},
  cliffs: [
    {high: {row_id: 0, value: 9.1}, low: {row_id: 1, value: 5.5}, assay: "A", similarity: 0.783, delta: 3.6, sali: 16.59},
    {high: {row_id: 2, value: 8.8}, low: {row_id: 1, value: 5.5}, assay: "A", similarity: 0.564, delta: 3.3, sali: 7.57},
  ],
  indistinguishable: [{high: {row_id: 4, value: 8}, low: {row_id: 5, value: 5}, assay: null, similarity: 1, delta: 3, identity: "indistinguishable_by_ecfp4"}],
  same_structure: {pairs: [], replicated: [{row_id: 0, row_ids: [0, 6], assays: [{assay: "A", n: 2, median: 9.1, spread: {min: 9, max: 9.2}}]}]},
}, over);

test("a blank field is left out of the request so the server states its default", () => {
  const r = C.requestBody("ds-1", {minSimilarity: "", minDelta: " ", limit: "50"});
  assert.deepEqual(r.body, {dataset_id: "ds-1", limit: 50});
  assert.deepEqual(C.requestBody("ds-1", {minSimilarity: "0.4", minDelta: "1.5"}).body,
    {dataset_id: "ds-1", min_similarity: 0.4, min_delta: 1.5});
});

test("a threshold that cannot be sent says why", () => {
  assert.match(C.requestBody("d", {minSimilarity: "1.2"}).error, /similarity must be a number from 0 to 1/);
  assert.match(C.requestBody("d", {minSimilarity: "abc"}).error, /similarity/);
  assert.match(C.requestBody("d", {minDelta: "-1"}).error, /difference/);
});

test("the list waits through preparing and searching and then shows the result", () => {
  const ask = {dataset_id: "d"};
  let t = C.startTask("d", ask);
  assert.equal(t.phase, "waiting");
  t = C.answered(t, "d", ask, {state: "searching", job: {}});
  assert.equal(t.state, "searching");
  assert.match(C.waitingText("searching"), /Searching for pairs/);
  assert.match(C.waitingText("preparing"), /fingerprints/);
  assert.deepEqual(C.nextAction(t), {delay: C.POLL_MS});
  t = C.answered(t, "d", ask, {state: "done", result: regression()});
  assert.equal(t.phase, "ready");
  assert.equal(C.nextAction(t), null);
});

test("an answer for another dataset or another request paints nothing", () => {
  const ask = {dataset_id: "d"}, t = C.startTask("d", ask);
  assert.equal(C.answered(t, "other", ask, {state: "done", result: regression()}), t);
  assert.equal(C.answered(t, "d", {dataset_id: "d", limit: 5}, {state: "done", result: regression()}), t);
  assert.equal(C.failed(t, "other", ask, new Error("x")), t);
});

test("a stopped search is an error and repeated failures give up", () => {
  const ask = {dataset_id: "d"};
  let t = C.answered(C.startTask("d", ask), "d", ask, {state: "error", error: "too many jobs"});
  assert.equal(t.phase, "error");
  assert.equal(t.error, "too many jobs");
  t = C.startTask("d", ask);
  for (let i = 0; i < C.MAX_FAILURES - 1; i++) t = C.failed(t, "d", ask, {message: "boom", status: 500});
  assert.equal(t.phase, "waiting");
  t = C.failed(t, "d", ask, {message: "boom", status: 500});
  assert.equal(t.phase, "error");
  assert.equal(C.failed(C.startTask("d", ask), "d", ask, {message: "no", status: 409}).phase, "error");
});

test("the refusals are recognised and have their own titles", () => {
  for (const status of ["no_target", "assay_undeclared", "needs_threshold"]){
    assert.ok(C.isRefusal({status}));
    assert.ok(C.REFUSALS[status]);
  }
  assert.ok(!C.isRefusal(regression()));
  assert.match(C.REFUSALS.assay_undeclared, /Declare the assay/);
});

test("the headline names its populations and the display limit", () => {
  assert.equal(C.headline(regression()), "3 cliffs among 900 comparable pairs.");
  const many = regression({limit: 2, counts: Object.assign({}, regression().counts, {cliffs: 1200, pairs_compared: 5000})});
  assert.equal(C.headline(many), "1,200 cliffs among 5,000 comparable pairs; the top 2 by SALI are shown.");
  const flips = regression({status: "ready_labels"});
  assert.match(C.headline(flips), /label flips/);
});

test("thresholds are shown with their defaults, and flips have no difference threshold", () => {
  assert.equal(C.thresholdText(regression()), "Thresholds: similarity ≥ 0.55, |difference| ≥ 2.00 pKi.");
  const changed = regression({thresholds: {min_similarity: 0.4, min_delta: 1, min_similarity_default: 0.55, min_delta_default: 2}});
  assert.match(C.thresholdText(changed), /default similarity 0\.55; default difference 2\.00/);
  const flips = regression({status: "ready_labels", thresholds: {min_similarity: 0.6, min_delta: null, min_similarity_default: 0.55, min_delta_default: null}});
  assert.ok(!/difference/.test(C.thresholdText(flips)));
});

test("an incomplete or truncated pair search is labelled, never silent", () => {
  assert.deepEqual(C.candidateNotes(regression()).map(n => n.kind), ["info"]);
  const inc = regression({candidates: {total_qualifying: 10, examined: 10, truncated: false, incomplete: true, complete: false,
    work: {pairs_examined: 1000, pairs_total: 5000}}});
  const notes = C.candidateNotes(inc);
  assert.equal(notes[0].kind, "warn");
  assert.match(notes[0].text, /Incomplete.*1,000 of 5,000/);
  const cut = regression({candidates: {total_qualifying: 9000, examined: 5000, truncated: true, incomplete: false, complete: false, work: {}}});
  assert.match(C.candidateNotes(cut)[0].text, /5,000 most similar of 9,000/);
});

test("excluded pairs are counted with their reasons", () => {
  assert.deepEqual(C.exclusionRows(regression()), [
    {label: "censored", value: "5", note: "one measurement is a bound"},
    {label: "different assay", value: "2", note: "not the same assay"},
  ]);
});

test("a cliff row shows the higher and lower end, the difference and the SALI", () => {
  const rows = C.cliffRows(regression());
  assert.equal(rows[0].rank, 1);
  assert.deepEqual([rows[0].rows, rows[0].similarity, rows[0].delta, rows[0].score, rows[0].assay],
    [[0, 1], "0.783", "3.60 pKi", "16.6", "assay A"]);
  assert.notEqual(rows[0].key, rows[1].key);
});

test("similarity-1 pairs are listed apart, with a difference and no SALI", () => {
  const ind = C.indistinguishableRows(regression());
  assert.equal(ind.length, 1);
  assert.equal(ind[0].delta, "3.00 pKi");
  assert.equal(ind[0].assay, "the one assay");
  assert.ok(!("score" in ind[0]));
  assert.match(C.INDISTINGUISHABLE_NOTE, /Not duplicates/);
  assert.match(C.SAME_STRUCTURE_NOTE, /excluded from cliffs/);
  assert.deepEqual(C.replicatedRows(regression()), [{rows: "0, 6", assays: "A: n=2 (9.00–9.20)"}]);
});

test("label flips list the two labels instead of a difference", () => {
  const flips = {status: "ready_labels", units: null, cliffs: [{a: {row_id: 1, label: "inactive"}, b: {row_id: 0, label: "active"}, assay: null, similarity: 0.9, flip: true}], indistinguishable: []};
  const [r] = C.cliffRows(flips);
  assert.deepEqual([r.first, r.second, r.score, r.delta], ["inactive", "active", "", ""]);
});

// -- one pair's comparison ---------------------------------------------------------------

const done = result => ({id: "j", state: "done", result});

test("a comparison runs, completes and highlights", () => {
  let t = C.startCompare("p");
  assert.equal(C.comparisonView(t).kind, "running");
  t = C.compareProgressed(t, "p", {id: "j", state: "running"});
  assert.ok(C.canCancel(t));
  assert.equal(C.compareDelay(t), C.COMPARE_POLL_MS);
  t = C.compareProgressed(t, "p", done({status: "complete", mcs: {n_atoms: 6}, settings: {timeout_s: 5}}));
  const v = C.comparisonView(t);
  assert.equal(v.kind, "complete");
  assert.ok(v.highlight);
  assert.ok(!C.canCancel(t));
  assert.equal(C.compareDelay(t), null);
});

test("a partial comparison is labelled partial and says it is the best so far", () => {
  const t = C.compareProgressed(C.startCompare("p"), "p", done({status: "partial", mcs: {n_atoms: 29}, settings: {timeout_s: 1}}));
  const v = C.comparisonView(t);
  assert.equal(v.label, "partial");
  assert.ok(v.highlight);
  assert.match(v.text, /best common substructure found so far \(29 atoms\)/);
});

test("a comparison that was stopped shows the pair without highlighting", () => {
  const t = C.compareProgressed(C.startCompare("p"), "p", done({status: "no_highlight", reason: "did not finish in 15 seconds and was stopped"}));
  const v = C.comparisonView(t);
  assert.ok(!v.highlight);
  assert.equal(v.label, "no highlighting");
  assert.match(v.text, /did not finish/);
});

test("cancelling ends the comparison and a stale answer paints nothing", () => {
  let t = C.compareProgressed(C.startCompare("p"), "p", {id: "j", state: "running"});
  assert.equal(C.compareProgressed(t, "other", done({status: "complete"})), t);
  t = C.compareProgressed(t, "p", {id: "j", state: "cancelled"});
  assert.equal(C.comparisonView(t).kind, "cancelled");
  assert.equal(C.compareProgressed(C.idleCompare(), "p", done({status: "complete"})).phase, "idle");
});

test("a comparison that cannot start is an error, and a few poll failures are survived", () => {
  assert.equal(C.compareFailed(C.startCompare("p"), "p", {message: "busy", status: 409}).phase, "error");
  let t = C.compareProgressed(C.startCompare("p"), "p", {id: "j", state: "running"});
  t = C.compareFailed(t, "p", {message: "x", status: 502});
  assert.equal(t.phase, "running");
  assert.equal(C.compareDelay(t), 2000);
});

// -- the model overlay ---------------------------------------------------------------------

const model = (over = {}) => Object.assign({
  key: "k", experiment: {id: "e", name: "xgb"}, kind: "regression", label: "predicted pKi", units: "pKi",
  predictions: {high: {row_id: 0, prediction: 8, error: ""}, low: {row_id: 1, prediction: 6, error: ""}},
  comparable: true, measured_delta: 3.5, predicted_delta: 2, misses: false, misses_reason: "",
  wording: "agreement with these measurements, not the model's performance.",
  training_data: {available: false, reason: "no structure keys"},
}, over);

test("a model that agrees is not said to miss, and the wording is about the data", () => {
  const v = C.modelView(model(), "pKi");
  assert.match(v.delta, /Predicted difference 2\.00 pKi against the measured 3\.50 pKi/);
  assert.match(v.flag.text, /agree with the data/);
  assert.ok(v.flag.ok);
  assert.match(v.flag.note, /not the model's performance/);
});

test("the miss flag appears only for a comparable pair and gives its reason", () => {
  const miss = C.modelView(model({misses: true, misses_reason: "the predicted difference has the wrong sign"}), "pKi");
  assert.match(miss.flag.text, /misses this cliff: the predicted difference has the wrong sign/);
  const not = C.modelView(model({comparable: false, misses: null, reason: "the model predicts in nM, the dataset's target is in pKi"}), "pKi");
  assert.ok(!/misses/.test(not.flag.text));
  assert.match(not.flag.text, /No comparison with the measurements: the model predicts in nM/);
  assert.equal(not.delta, null);
});

test("the training-data statement is only what provenance supports and never says held out", () => {
  const none = C.modelView(model(), "pKi").training;
  assert.match(none.text, /cannot be said/);
  assert.deepEqual(none.lines, []);
  const has = C.modelView(model({training_data: {available: true, basis: "canonical structure match against the training dataset abcdef123456",
    found: [true, false], wording: ["found in the training data of this model", "not found in the training data of this model"]}}), "pKi").training;
  assert.deepEqual(has.lines, ["higher-activity structure found in the training data of this model",
    "lower-activity structure not found in the training data of this model"]);
  for (const t of [none, has]) assert.ok(!/held[- ]out/i.test(JSON.stringify(t)));
});

test("a classifier is shown with its classes and is not subtracted", () => {
  const v = C.modelView({key: "c", experiment: {id: "c", name: "cls"}, kind: "classification", label: "predicted class", comparable: false, misses: null,
    reason: "a classifier's class is not subtracted from a measured value",
    predictions: {high: {row_id: 0, prediction: "active", error: "", probabilities: [{class: "active", probability: 0.9}]},
      low: {row_id: 1, prediction: "inactive", error: "", probabilities: [{class: "active", probability: 0.2}]}},
    training_data: {available: false, reason: "r"}}, "");
  assert.match(v.sides[0].text, /active \(P\(active\) 0\.90\)/);
  assert.match(v.flag.text, /not subtracted/);
});
