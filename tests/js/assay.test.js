// The assay choice in the resolution dialog (contract C2): run with `npm test`.
import {test} from "node:test";
import assert from "node:assert/strict";

import {
  newForm, describeForm, settle, buildResolveRequest, summaryRows, assayText,
  NO_TARGET, ASSAY_SINGLE, ASSAY_UNDECLARED,
} from "../../proteinviewer/app/js/model/dataset.js";

function staged(){
  const c = (index, name, type, n_filled) => ({index, key: "c" + index, name, type, n_filled,
    examples: [], values: null, qualifier_like: false});
  return {
    dataset_id: "ds-aaaaaaaaaaaa", state: "staged", name: "a.csv", n_rows: 10,
    structure_candidates: ["smiles"],
    columns: [c(0, "smiles", "text", 10), c(1, "Ki (nM)", "number", 10), c(2, "Assay ID", "text", 8),
              c(3, "<script>x</script>", "text", 10)],
  };
}
const ready = () => settle(staged(), Object.assign(newForm(staged()), {target: NO_TARGET}), "x");

test("the assay starts undeclared, which is an answer and needs no confirmation", () => {
  const s = staged(), f = newForm(s);
  assert.equal(f.assay, ASSAY_UNDECLARED);
  assert.ok(!describeForm(s, f).errors.some(e => /assay/i.test(e)));
  assert.match(describeForm(s, f).assayNote, /Not declared.*not assumed/);
});

test("an undeclared assay sends neither choice", () => {
  const body = buildResolveRequest(staged(), ready());
  assert.ok(!("assay_column" in body) && !("assay_single" in body));
});

test("one assay for every row is sent as a declaration", () => {
  const body = buildResolveRequest(staged(), Object.assign(ready(), {assay: ASSAY_SINGLE}));
  assert.equal(body.assay_single, true);
  assert.ok(!("assay_column" in body));
});

test("an assay column is sent by name, and its blanks are counted in the note", () => {
  const s = staged(), f = Object.assign(ready(), {assay: 2});
  assert.equal(buildResolveRequest(s, f).assay_column, "Assay ID");
  assert.match(describeForm(s, f).assayNote, /2 rows have no value there.*not compared with any row/);
  const full = staged(); full.columns[2].n_filled = 10;
  assert.match(describeForm(full, f).assayNote, /Every row has a value/);
});

test("the structure and the target cannot be the assay column", () => {
  const s = staged();
  assert.ok(!describeForm(s, ready()).assayOptions.some(c => c.index === 0));
  const f = settle(s, Object.assign(ready(), {target: 1, kind: "regression", assay: 1}), "kind");
  assert.equal(f.assay, ASSAY_UNDECLARED);
  assert.ok(!describeForm(s, f).assayOptions.some(c => c.index === 1 || c.index === 0));
  const g = settle(s, Object.assign(ready(), {assay: 0}), "x");
  assert.equal(g.assay, ASSAY_UNDECLARED);
});

test("the rail words each assay state, and a dataset from before assays is undeclared", () => {
  assert.match(assayText(undefined), /^not declared/);
  assert.match(assayText({kind: "undeclared"}), /^not declared/);
  assert.equal(assayText({kind: "single"}), "one assay (declared)");
  assert.equal(assayText({kind: "column", column: "Assay ID", n_blank: 2, n_assays: 3}),
    "column Assay ID · 3 assays · 2 rows with no value, not comparable");
  assert.equal(assayText({kind: "column", column: "A", n_blank: 0, n_assays: 1}), "column A · 1 assay");
  const meta = {name: "a.csv", n_rows: 10, structure_column: "smiles", target: null, trainable: false,
    n_parse_failures: 0, parse_failures: [], n_prediction_eligible: 10, n_training_eligible: 0,
    exclusions: {}, duplicates: {n_structures: 0}};
  assert.match(Object.fromEntries(summaryRows(meta))["Assay"], /^not declared/);
});
