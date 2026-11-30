// The words and arithmetic of "Similar molecules": run with `npm test`.
import {test} from "node:test";
import assert from "node:assert/strict";

import * as S from "../../proteinviewer/app/js/model/similar.js";

const REG = {dataset_id: "ds-0123456789ab", target: {kind: "regression", transform: "pki", output_units: "pKi", source_units: "nM"}};
const CLS = {dataset_id: "ds-0123456789ab", target: {kind: "classification"}};

const member = (row_id, o = {}) => Object.assign({row_id, state: "exact", target: 7, target_source: "100", qualifier: "=",
  censored: false, comparable: true, why: ""}, o);
const nbr = (row_id, members, o = {}) => Object.assign({row_id, row_ids: members.map(m => m.row_id), similarity: 0.8, members,
  predictions: []}, o);
const view = (neighbours, o = {}) => Object.assign({status: "ok", target_kind: "regression", units: "pKi", assay: {kind: "single"},
  assay_value: null, n_structures: 41, n_found: neighbours.length, threshold: 0.3, below_threshold: false, neighbours}, o);

test("the header names how many, of which population, and the measure", () => {
  const v = view([nbr(1, [member(1)]), nbr(2, [member(2)])], {n_found: 10});
  assert.equal(S.headerText(v), "2 nearest of 40 eligible molecules, Tanimoto on ECFP4; 8 more below 0.30 not shown.");
  assert.equal(S.headerText(view([nbr(1, [member(1)])], {n_structures: 2})), "1 nearest of 1 eligible molecule, Tanimoto on ECFP4.");
});

test("the fallback is labelled with its low similarity, and the empty state says why", () => {
  const v = view([nbr(1, [member(1)], {similarity: 0.12})], {below_threshold: true, n_found: 5});
  assert.match(S.belowThresholdText(v), /Nothing reaches a similarity of 0\.30/);
  assert.equal(S.similarityText(0.12), "0.12");
  assert.doesNotMatch(S.headerText(v), /not shown/);
  assert.equal(S.belowThresholdText(view([])), "");
  assert.match(S.emptyText(view([], {empty_reason: "no other valid structure in this dataset"})), /No neighbours: no other valid structure/);
  assert.match(S.emptyText({status: "no_structure", reason: "did not parse"}), /no valid structure \(did not parse\)/);
  assert.equal(S.headerText(view([])), "No other molecule to compare with.");
});

test("a measurement is its value with qualifier and units; a censored or missing one says what it is", () => {
  assert.equal(S.memberText(member(1), REG), "pKi 7");
  const bound = member(2, {state: "censored", censored: true, target: null, target_source: "<10", comparable: false});
  assert.equal(S.memberText(bound, REG), "<10 (censored)");
  assert.equal(S.memberText(member(3, {state: "missing", target: null, comparable: false}), REG), "no measurement");
  assert.equal(S.memberText(member(4, {state: "exact", target: "active"}), CLS), "class active");
  assert.equal(S.memberText(member(5, {state: "none", target: null}), {dataset_id: "x", target: null}), "");
});

test("a structure with several rows lists each, labelled by its row", () => {
  const lines = S.valueLines(nbr(1, [member(1), member(9, {target: 8})]), REG);
  assert.deepEqual(lines.map(l => l.row), [1, 9]);
  assert.equal(S.valueLines(nbr(1, [member(1)]), REG)[0].row, null);
});

test("the summary uses comparable exact neighbours only, and names n, the assay and every exclusion", () => {
  const v = view([
    nbr(1, [member(1, {target: 6})]),
    nbr(2, [member(2, {target: 8})]),
    nbr(3, [member(3, {state: "censored", target: null, comparable: false, why: "the value is a bound (<), not an exact measurement"})]),
    nbr(4, [member(4, {state: "missing", target: null, comparable: false, why: "no measurement"})]),
    nbr(5, [member(5, {comparable: false, why: "a different assay (B)"})]),
  ], {assay: {kind: "column", column: "assay"}, assay_value: "A"});
  const s = S.summary(v, REG);
  assert.equal(s.kind, "numbers");
  assert.equal(s.n, 2);
  assert.equal(s.of, 5);
  assert.equal(s.mean, 7);
  assert.ok(Math.abs(s.sd - Math.SQRT2) < 1e-9);
  assert.deepEqual(s.excluded.map(e => e.label + ":" + e.n), ["censored:1", "missing:1", "a different assay:1"]);
  assert.match(s.lines[0], /n = 2 comparable of 5 listed · mean pKi 7 · SD 1\.414 · range 6–8/);
  assert.ok(s.lines.includes("assay: A (column assay)"));
  assert.ok(s.lines.some(l => /left out: 1 censored, 1 missing, 1 a different assay/.test(l)));
});

test("replicates of one structure count once, as their median", () => {
  const v = view([nbr(1, [member(1, {target: 6}), member(2, {target: 7}), member(3, {target: 10})]), nbr(4, [member(4, {target: 8})])]);
  const s = S.summary(v, REG);
  assert.equal(s.n, 2);
  assert.equal(s.mean, 7.5);
  assert.equal(S.median([1, 2, 3, 4]), 2.5);
});

test("an undeclared assay replaces the figures with the prompt, and the list is still there", () => {
  const v = view([nbr(1, [member(1, {comparable: false, why: "the assay is not declared"})])], {assay: {kind: "undeclared"}});
  const s = S.summary(v, REG);
  assert.equal(s.kind, "prompt");
  assert.equal(s.mean, undefined);
  assert.match(s.lines[0], /not declared/);
  assert.equal(S.valueLines(v.neighbours[0], REG).length, 1);
});

test("a molecule without its own assay value summarises nothing but says why", () => {
  const v = view([nbr(1, [member(1, {comparable: false, why: "this molecule has no assay value"})])],
    {assay: {kind: "column", column: "assay"}, assay_value: ""});
  const s = S.summary(v, REG);
  assert.equal(s.n, 0);
  assert.match(s.lines[0], /no mean/);
  assert.ok(s.lines.includes("assay: this molecule has no value in column assay"));
});

test("one comparable neighbour has a mean but no spread, and says so", () => {
  const s = S.summary(view([nbr(1, [member(1)])]), REG);
  assert.equal(s.sd, null);
  assert.match(s.lines[0], /spread needs two or more/);
});

test("classification shows class composition and the majority, not a mean", () => {
  const m = (id, t, o = {}) => nbr(id, [member(id, Object.assign({target: t}, o))]);
  const v = view([m(1, "active"), m(2, "active"), m(3, "inactive"), m(4, "active", {comparable: false, why: "a different assay (B)"})],
    {target_kind: "classification", units: ""});
  const s = S.summary(v, CLS);
  assert.equal(s.kind, "classes");
  assert.deepEqual(s.classes, [{label: "active", n: 2}, {label: "inactive", n: 1}]);
  assert.equal(s.majority, "active");
  assert.match(s.lines[0], /n = 3 comparable of 4 listed · class active: 2, class inactive: 1 · majority class active/);
  const flip = S.summary(view([nbr(1, [member(1, {target: "a"}), member(2, {target: "b"})])], {target_kind: "classification"}), CLS);
  assert.equal(flip.n, 0);
  assert.deepEqual(flip.excluded, [{label: "conflicting replicates", n: 2}]);
});

test("no target: structure and similarity only, with the reason", () => {
  const s = S.summary(view([nbr(1, [member(1, {state: "none", target: null})])], {target_kind: "none"}), {dataset_id: "x", target: null});
  assert.equal(s.kind, "none");
  assert.match(s.lines[0], /no target/);
});

test("a prediction is under the model's own label; the residual only when the server allowed it", () => {
  const st = nbr(1, [member(1)], {predictions: [
    {set: "a", experiment: {name: "M1"}, outputs: [{label: "Predicted pKi", type: "number", units: "pKi", value: 7.25, class: null}],
      residual: {available: true, value: 0.25, units: "pKi"}},
    {set: "b", experiment: {name: "M2"}, outputs: [{label: "Predicted logD", type: "number", units: "", value: 1.5, class: null}],
      residual: {available: false, reason: "the model's target (logD) is not the dataset's target (y)"}},
    {set: "c", experiment: {name: "M3"}, error: "bad atom"},
    {set: "d", experiment: {name: "M4"}, outputs: [{label: "Predicted class", type: "text", value: "active", class: null},
      {label: "P(active)", type: "number", value: 0.8, class: "active"}]},
  ]});
  const [a, b, c, d] = S.predictionLines(st);
  assert.deepEqual(a.rows, [{label: "Predicted pKi", text: "7.25 pKi"}]);
  assert.equal(a.residual.text, "+0.25 pKi");
  assert.deepEqual(b.residual, {text: "unavailable", reason: "the model's target (logD) is not the dataset's target (y)"});
  assert.equal(b.rows[0].label, "Predicted logD");
  assert.equal(c.error, "bad atom");
  assert.equal(d.residual, null);   /* classification: class and probability, never a subtraction */
  assert.deepEqual(d.rows.map(r => r.label + "=" + r.text), ["Predicted class=active", "P(active)=0.8"]);
});

test("fingerprint preparation: what to do after the status and after the start", () => {
  assert.deepEqual(S.afterStatus({fingerprints: {state: "ready"}}), {do: "ask"});
  assert.deepEqual(S.afterStatus({fingerprints: {state: "absent"}}), {do: "prepare"});
  assert.equal(S.afterStatus({fingerprints: {state: "unavailable", reason: "no RDKit"}}).reason, "no RDKit");
  assert.equal(S.afterStatus({}).do, "unavailable");
  assert.deepEqual(S.afterPrepare({state: "done", cache: "hit"}), {do: "ask"});
  assert.deepEqual(S.afterPrepare({state: "running", id: "j1"}), {do: "poll", id: "j1"});
  assert.equal(S.afterPrepare({state: "error", error: "boom"}).error, "boom");
  assert.equal(S.afterPrepare({state: "cancelled"}).do, "cancelled");
  assert.match(S.waitingText({state: "queued"}), /free slot/);
});

test("a neighbour off the page is fetched by its row id; one on the page is taken from it", () => {
  assert.deepEqual(S.rowBody("ds-0123456789ab", 7), {dataset_id: "ds-0123456789ab", offset: 0, limit: 1,
    sort: {key: "row_id", dir: "asc"}, filters: [{key: "row_id", op: "eq", value: 7}]});
  const page = {rows: [{row_id: 1}, {row_id: 2}]};
  assert.equal(S.rowOnPage(page, 2), page.rows[1]);
  assert.equal(S.rowOnPage(page, 9), null);
  assert.equal(S.rowOnPage(null, 1), null);
  assert.deepEqual(S.requestBody(REG, {row_id: 3}), {dataset_id: "ds-0123456789ab", row_id: 3, k: 10});
});
