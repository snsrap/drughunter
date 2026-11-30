"""A molecule's similar molecules: the pure join of neighbours to measurements and
predictions (``neighbourhood.py``), and the same through the server with the real ligandbench.
"""

import pytest

from proteinviewer import neighbourhood as nb
from proteinviewer.errors import Conflict
from proteinviewer.schemas import SimilarMoleculesRequest

# -- the pure join -----------------------------------------------------------------


def meta(kind="regression", assay=None, units="nM"):
    out = {
        "dataset_id": "ds-0123456789ab",
        "columns": [{"index": 0, "name": "smiles"}, {"index": 1, "name": "assay"}],
        "assay": assay or {"kind": "undeclared"},
    }
    if kind != "none":
        out["target"] = {
            "kind": kind,
            "column": "y",
            "transform": "identity",
            "output_units": units,
        }
    return out


def row(rid, target=None, qualifier="=", censored=False, assay=""):
    return {
        "row_id": rid,
        "cells": ["C", assay],
        "target": target,
        "target_source": None if target is None else str(target),
        "qualifier": qualifier,
        "censored": censored,
        "smiles": "C",
    }


ROWS = {
    0: row(0, 5.0, assay="A"),
    1: row(1, 6.0, assay="A"),
    2: row(2, None, "<", True, assay="A"),
    3: row(3, None, assay="A"),
    4: row(4, 7.0, assay="B"),
    5: row(5, 8.0, assay=""),
}
ANSWER = {"key": "k", "n_structures": 6, "k": 10, "settings": {"fp": "ecfp4"}}


def entry(*pairs, **extra):
    found = [{"row_id": r, "row_ids": [r], "similarity": s} for r, s in pairs]
    return {"status": "ok", "k": 10, "neighbours": found, "same_structure_row_ids": [], **extra}


def states(view):
    return {n["row_id"]: [m["state"] for m in n["members"]] for n in view["neighbours"]}


def test_every_target_state_is_listed_but_only_exact_same_assay_is_comparable():
    m = meta(assay={"kind": "column", "column": "assay", "n_blank": 1})
    e = entry((1, 0.9), (2, 0.8), (3, 0.7), (4, 0.6), (5, 0.5))
    v = nb.build(m, ROWS, 0, ANSWER, e)
    assert states(v) == {
        1: ["exact"],
        2: ["censored"],
        3: ["missing"],
        4: ["exact"],
        5: ["exact"],
    }
    by = {n["row_id"]: n["members"][0] for n in v["neighbours"]}
    assert by[1]["comparable"] is True and by[1]["why"] == ""
    assert "bound (<)" in by[2]["why"] and by[2]["comparable"] is False
    assert by[3]["why"] == "no measurement"
    assert "different assay (B)" in by[4]["why"]
    assert by[5]["why"] == "no assay value"  # blank: structurally eligible, compared with nothing
    assert v["assay_value"] == "A"


def test_an_undeclared_assay_makes_nothing_comparable():
    v = nb.build(meta(), ROWS, 0, ANSWER, entry((1, 0.9)))
    member = v["neighbours"][0]["members"][0]
    assert member["state"] == "exact" and member["comparable"] is False
    assert member["why"] == "the assay is not declared"
    assert v["assay"]["kind"] == "undeclared"


def test_one_declared_assay_makes_every_exact_row_comparable():
    v = nb.build(meta(assay={"kind": "single"}), ROWS, 0, ANSWER, entry((1, 0.9), (4, 0.4)))
    assert [n["members"][0]["comparable"] for n in v["neighbours"]] == [True, True]


def test_a_molecule_with_a_blank_assay_is_comparable_with_nothing():
    m = meta(assay={"kind": "column", "column": "assay", "n_blank": 1})
    v = nb.build(m, ROWS, 5, ANSWER, entry((1, 0.9)))
    assert v["neighbours"][0]["members"][0]["why"] == "this molecule has no assay value"


def test_no_target_has_structure_and_similarity_only():
    v = nb.build(meta("none"), ROWS, 0, ANSWER, entry((1, 0.9)))
    assert v["target_kind"] == "none"
    assert v["neighbours"][0]["members"][0]["state"] == "none"
    assert v["neighbours"][0]["members"][0]["comparable"] is False


def test_classification_keeps_the_label_as_the_value():
    rows = {0: row(0, "active"), 1: row(1, "inactive")}
    v = nb.build(meta("classification", {"kind": "single"}), rows, 0, ANSWER, entry((1, 0.9)))
    assert v["target_kind"] == "classification" and v["units"] == ""
    assert v["neighbours"][0]["members"][0]["target"] == "inactive"


def test_replicates_are_one_structure_with_their_rows_kept():
    e = entry((1, 0.9))
    e["neighbours"][0]["row_ids"] = [1, 4]
    v = nb.build(meta(assay={"kind": "single"}), ROWS, 0, ANSWER, e)
    n = v["neighbours"][0]
    assert n["row_ids"] == [1, 4] and len(n["members"]) == 2


def test_below_the_display_threshold_the_nearest_alone_is_shown_and_labelled():
    low = nb.DISPLAY_THRESHOLD - 0.1
    v = nb.build(meta(), ROWS, 0, ANSWER, entry((1, low), (2, low - 0.05)))
    assert v["below_threshold"] is True
    assert [n["row_id"] for n in v["neighbours"]] == [1]
    assert v["n_found"] == 2
    above = nb.build(meta(), ROWS, 0, ANSWER, entry((1, 0.9), (2, low)))
    assert above["below_threshold"] is False and [n["row_id"] for n in above["neighbours"]] == [1]


def test_with_no_other_structure_the_empty_state_says_why():
    v = nb.build(meta(), ROWS, 0, ANSWER, entry(empty_reason="no other valid structure"))
    assert v["neighbours"] == [] and v["empty_reason"] == "no other valid structure"


def test_a_row_without_a_structure_says_why():
    e = {"status": "no_structure", "reason": "could not parse", "neighbours": []}
    v = nb.build(meta(), ROWS, 0, ANSWER, e)
    assert v["status"] == "no_structure" and v["reason"] == "could not parse"


def _set(target_column="y", transform="identity", units="nM", values=None, errors=None):
    return {
        "key": "s1",
        "values": values if values is not None else {"0": {"p": 4.0}, "1": {"p": 7.5}},
        "errors": errors or {},
        "view": {
            "experiment": {
                "id": "e1",
                "name": "M",
                "target": {"column": target_column, "transform": transform},
            },
            "source_deleted": False,
            "outputs": [
                {
                    "key": "p",
                    "name": "value",
                    "label": "Predicted y",
                    "type": "number",
                    "units": units,
                }
            ],
        },
    }


def test_a_residual_exists_only_under_c5():
    m = meta(assay={"kind": "single"})
    ok = nb.build(m, ROWS, 0, ANSWER, entry((1, 0.9)), [_set()])
    res = ok["self"]["predictions"][0]["residual"]
    assert res == {"available": True, "value": -1.0, "units": "nM"}
    assert ok["neighbours"][0]["predictions"][0]["residual"]["value"] == 1.5

    other = nb.build(m, ROWS, 0, ANSWER, entry((1, 0.9)), [_set(target_column="z")])
    r = other["self"]["predictions"][0]["residual"]
    assert r["available"] is False and "model's target" in r["reason"]
    # the prediction itself is still there, with the model's own label
    assert other["self"]["predictions"][0]["outputs"][0]["label"] == "Predicted y"

    cens = nb.build(m, ROWS, 2, ANSWER, entry((1, 0.9)), [_set(values={"2": {"p": 1.0}})])
    r = cens["self"]["predictions"][0]["residual"]
    assert r["available"] is False and "not exact" in r["reason"]


def test_a_failed_prediction_is_shown_with_its_reason_and_no_residual():
    s = _set(values={"1": {"p": 1.0}}, errors={"0": "bad atom"})
    v = nb.build(meta(assay={"kind": "single"}), ROWS, 0, ANSWER, entry((1, 0.9)), [s])
    assert v["self"]["predictions"][0] == {
        "set": "s1",
        "experiment": {"id": "e1", "name": "M"},
        "source_deleted": False,
        "error": "bad atom",
    }


def test_replicated_structures_have_no_single_residual():
    rows = {0: ROWS[0], 1: ROWS[1], 4: ROWS[4]}
    e = entry((1, 0.9))
    e["neighbours"][0]["row_ids"] = [1, 4]
    v = nb.build(meta(assay={"kind": "single"}), rows, 0, ANSWER, e, [_set()])
    r = v["neighbours"][0]["predictions"][0]["residual"]
    assert r["available"] is False and "2 measurements" in r["reason"]


# -- through the server, with the real ligandbench ---------------------------------

pytest.importorskip("rdkit")

from proteinviewer.ligandbench import Ligandbench  # noqa: E402
from tests.test_similarity import build, resolve, wait  # noqa: E402


@pytest.fixture(scope="module")
def tool():
    return Ligandbench()


def prepared(tmp_path, tool, **choices):
    svc, sim = build(tmp_path, tool)
    meta = resolve(svc, **choices)
    started = sim.prepare(meta["dataset_id"])
    assert wait(sim, started)["state"] == "done"
    return svc, meta["dataset_id"]


def ask(svc, dataset_id, row_id, k=10):
    return svc.similarity_molecule(
        SimilarMoleculesRequest.parse({"dataset_id": dataset_id, "row_id": row_id, "k": k})
    )


def test_the_view_needs_the_fingerprints_and_does_not_start_them(tmp_path, tool):
    svc, sim = build(tmp_path, tool)
    meta = resolve(svc)
    with pytest.raises(Conflict, match="not prepared"):
        ask(svc, meta["dataset_id"], 0)


def test_the_view_joins_neighbours_to_their_rows_and_draws_them(tmp_path, tool):
    svc, ds = prepared(tmp_path, tool, assay_column="assay")
    v = ask(svc, ds, 2)  # CCCO
    assert v["status"] == "ok" and v["assay"]["kind"] == "column" and v["assay_value"] == "A"
    ids = [n["row_id"] for n in v["neighbours"]]
    assert 2 not in ids and 6 not in ids  # not itself; the unparsable row is not eligible
    assert v["n_structures"] == 6  # distinct valid structures (rows 0 and 1 are one)
    first = v["neighbours"][0]
    assert first["svg"].startswith("<svg") and first["label"] and first["members"]
    by = {n["row_id"]: n for n in v["neighbours"]}
    if 3 in by:  # CCCCO is in assay B, this molecule's is A
        assert by[3]["members"][0]["comparable"] is False
        assert "different assay" in by[3]["members"][0]["why"]


def test_the_two_spellings_of_one_molecule_are_one_neighbour_with_both_rows(tmp_path, tool):
    svc, ds = prepared(tmp_path, tool, assay_single=True)
    v = ask(svc, ds, 2)
    ethanol = next(n for n in v["neighbours"] if 0 in n["row_ids"])
    assert ethanol["row_ids"] == [0, 1] and [m["row_id"] for m in ethanol["members"]] == [0, 1]
    assert all(m["comparable"] for m in ethanol["members"])


def test_an_undeclared_dataset_still_lists_neighbours(tmp_path, tool):
    svc, ds = prepared(tmp_path, tool)
    v = ask(svc, ds, 2)
    assert v["neighbours"] and not any(
        m["comparable"] for n in v["neighbours"] for m in n["members"]
    )


def test_a_row_with_no_structure_is_answered_with_its_reason(tmp_path, tool):
    svc, ds = prepared(tmp_path, tool)
    v = ask(svc, ds, 6)
    assert v["status"] == "no_structure" and v["reason"] and v["neighbours"] == []


def test_the_route_answers_a_post(tmp_path, tool):
    from proteinviewer.web import Api, ApiRequest

    svc, ds = prepared(tmp_path, tool, assay_single=True)
    api = Api(svc)
    code, body = api.handle(
        "POST",
        "/api/dataset/similarity/molecule",
        ApiRequest({}, {"dataset_id": ds, "row_id": 2}),
    )
    assert code == 200 and body["neighbours"]
    code, _ = api.handle(
        "POST", "/api/dataset/similarity/molecule", ApiRequest({}, {"dataset_id": ds})
    )
    assert code == 400
