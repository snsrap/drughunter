// How an attribution is worded: run with `npm test`.
import {test} from "node:test";
import assert from "node:assert/strict";

import * as X from "../../proteinviewer/app/js/model/explain.js";

const colors = {negative: "#2166ac", zero: "#f7f7f7", positive: "#e66101"};
const block = (label, base, atoms, extra = {}) => Object.assign({
  class: label, base, raw_margin: base + atoms + 0.3 - 0.1, atom_total: atoms,
  descriptor_total: 0.3, absent: {total: -0.1, terms: [{bit: 1, value: -0.1}]},
  atoms: [{atom: 0, contribution: 0.5}, {atom: 1, contribution: -0.2}, {atom: 2, contribution: 0.01}],
  fragments: [{id: 0, kind: "scaffold", smiles: "c1ccccc1", atoms: [0, 1], total: 0.3}],
  descriptors: [{name: "mol_wt", value: 120.5, contribution: 0.3}],
  bits: [{flags: ["repeated"]}, {flags: ["collision"]}, {flags: []}],
  atom_scale: {max_abs: 0.5, midpoint: 0, colors}, svg: "<svg></svg>"}, extra);

const reg = {kind: "regression", units: "pKi", prediction: 6.1234, tolerance: 1e-4,
  classes: [block(null, 5, 0.3)], scaffold: {in_training: false, message: "scaffold not represented in training", note: "Not a validated applicability domain."}};

test("a signed number always shows its direction, and zero has none", () => {
  assert.equal(X.signed(0.1234), "+0.123");
  assert.equal(X.signed(-0.1234), "−0.123");
  assert.equal(X.signed(0.0001), "+1.0e-4");
  assert.equal(X.signed(-0.0001), "−1.0e-4");
  assert.equal(X.signed(0), "0.000");
  assert.equal(X.signed(NaN), "—");
});

test("the accounting rows add up to the margin the server sent", () => {
  const cls = reg.classes[0], a = X.accounting(reg, cls);
  assert.deepEqual(a.rows.map(r => r.key), ["base", "atoms", "descriptors", "absent"]);
  assert.ok(Math.abs(a.total - cls.raw_margin) < 1e-9);
});

test("regression is worded in the model's units and binary and multiclass as margins, with probability apart", () => {
  assert.match(X.scaleText(reg), /pKi/);
  assert.equal(X.predictionText(reg), "Prediction 6.123 pKi");
  const bin = {kind: "binary", positive_class: "active", prediction: {class: "active", probability: 0.8}};
  assert.match(X.scaleText(bin), /log odds of active/);
  assert.match(X.scaleText(bin), /probability is shown separately/);
  assert.equal(X.predictionText(bin), "Predicted probability of active: 80.0%");
  const multi = {kind: "multiclass", prediction: {probabilities: {a: 0.2, b: 0.5, c: 0.3}}};
  assert.match(X.scaleText(multi), /class scores/);
  assert.match(X.predictionText(multi, {class: "b"}), /^Predicted probabilities: b 50.0%, c 30.0%, a 20.0% · explaining class b/);
});

test("a multiclass model shows the predicted class unless another is asked for", () => {
  const ex = {kind: "multiclass", prediction: {probabilities: {a: 0.2, b: 0.5, c: 0.3}},
    classes: ["a", "b", "c"].map(c => block(c, 0, 0))};
  assert.equal(X.pickClass(ex).class, "b");
  assert.equal(X.pickClass(ex, "c").class, "c");
  assert.equal(X.pickClass(ex, "zzz").class, "b");
  assert.equal(X.pickClass({classes: [{class: 0}, {class: 1}]}, "1").class, 1);
  assert.equal(X.pickClass({kind: "regression", classes: [block(null, 0, 0)]}).class, null);
});

test("the legend is symmetric about zero and uses the scale's colours", () => {
  const l = X.legend(reg, reg.classes[0]);
  assert.equal(l.min, "−0.500");
  assert.equal(l.max, "+0.500");
  assert.equal(l.mid, "0");
  assert.equal(l.gradient, "linear-gradient(to right,#2166ac,#f7f7f7,#e66101)");
});

test("the strongest atoms come first by size, whichever the sign", () => {
  assert.deepEqual(X.atomRows(reg.classes[0], 2).map(a => a.atom), [0, 1]);
});

test("repeated and colliding bits are counted apart, and absent bits named", () => {
  assert.deepEqual(X.allocationFlags(reg.classes[0]), {repeated: 1, collision: 1, absentBits: 1});
});

test("scaffold novelty never claims reliability", () => {
  const t = X.scaffoldText(reg);
  assert.match(t, /not represented in training/i);
  assert.match(t, /Not a validated applicability domain/);
  assert.doesNotMatch(X.scaffoldText({scaffold: {in_training: true, note: "n."}}), /reliab/i);
});

test("the button is offered only for a row with a structure and a usable model", () => {
  const ds = {dataset_id: "d"}, row = {row_id: 3, smiles: "CC"};
  assert.equal(X.canExplain(ds, row, "e", null).ok, true);
  assert.equal(X.canExplain(ds, row, "", null).ok, false);
  assert.equal(X.canExplain(ds, {row_id: 1, smiles: null}, "e", null).ok, false);
  assert.equal(X.canExplain(ds, row, "e", {disabled: true, reason: "x"}).ok, false);
  assert.deepEqual(X.requestBody(ds, row, "e"), {dataset_id: "d", row_id: 3, experiment_id: "e"});
});

test("an answer is for the dataset, row and model it was asked for", () => {
  const t = {dataset: "d", row: 1, experiment: "e"};
  assert.equal(X.sameTarget(t, {...t}), true);
  for (const k of ["dataset", "row", "experiment"]) assert.equal(X.sameTarget(t, {...t, [k]: "other"}), false);
  assert.equal(X.sameTarget(t, null), false);
});

test("the disclaimer says these are model attributions", () => {
  assert.match(X.DISCLAIMER, /model attributions/);
  assert.match(X.DISCLAIMER, /not a mechanism or an SAR claim/);
});

test("each push in the accounting has a signed share of the largest one; the base has none", () => {
  const cls = block(null, 5, 0.3), a = X.accounting(reg, cls);
  const by = Object.fromEntries(a.rows.map(r => [r.key, r.bar]));
  assert.equal(by.base, null);
  assert.equal(by.atoms, 1);                                 // 0.3 is the largest of 0.3, 0.3, -0.1
  assert.ok(Math.abs(by.absent + 1 / 3) < 1e-9);
  assert.equal(a.unit, "pKi");
  assert.equal(X.accounting({kind: "binary", positive_class: "a"}, cls).unit, "log odds");
});

test("a margin with no pushes has no bars rather than dividing by zero", () => {
  const flat = block(null, 5, 0, {descriptor_total: 0, absent: {total: 0, terms: []}});
  assert.ok(X.accounting(reg, flat).rows.every(r => r.bar === null));
});

test("stepping: the rows either side of a row on the page, none past the ends", () => {
  const rows = [{row_id: 4}, {row_id: 9}, {row_id: 2}];
  assert.deepEqual([X.position(rows, 9).prev.row_id, X.position(rows, 9).next.row_id, X.position(rows, 9).i, X.position(rows, 9).n], [4, 2, 1, 3]);
  assert.equal(X.position(rows, 4).prev, null);
  assert.equal(X.position(rows, 2).next, null);
  assert.deepEqual(X.position(rows, 77), {i: -1, n: 3, prev: null, next: null});
  assert.equal(X.position(null, 1).n, 0);
});

test("an explanation is remembered per dataset, row and model, and only the last few", () => {
  const k = (d, r, e) => X.cacheKey({dataset: d, row: r, experiment: e});
  assert.notEqual(k("a", 1, "m"), k("a", 1, "n"));
  assert.notEqual(k("a", 1, "m"), k("b", 1, "m"));
  const c = new Map();
  for (let i = 0; i < 5; i++) X.remember(c, k("a", i, "m"), i, 3);
  assert.deepEqual([...c.values()], [2, 3, 4]);
  X.remember(c, k("a", 2, "m"), "again", 3);                 // seen again: newest, not duplicated
  assert.deepEqual([...c.values()], [3, 4, "again"]);
});

test("the keys that step through ligands, and none while typing or with a modifier", () => {
  const k = (key, more = {}) => X.navKey(Object.assign({key}, more));
  assert.equal(k("ArrowLeft"), "prev");
  assert.equal(k("ArrowRight", {tag: "BUTTON"}), "next");
  assert.equal(k("Escape"), "close");
  assert.equal(k("e"), "explain");
  assert.equal(k("x"), null);
  assert.equal(k("ArrowLeft", {tag: "SELECT"}), null);
  assert.equal(k("e", {tag: "INPUT"}), null);
  assert.equal(k("ArrowRight", {editable: true}), null);
  assert.equal(k("ArrowRight", {ctrlKey: true}), null);
});
