"""Explaining one inspected row: on demand, cached by model, version and canonical
structure, forgotten with its experiment, and never started by a bulk prediction.
Real tiny models behind the real adapter, registry and dataset store.
"""

import pytest

pytest.importorskip("rdkit")
pytest.importorskip("xgboost")

from proteinviewer.errors import BadRequest, Conflict, NotFound
from proteinviewer.explanations import Explanations, entry_key
from proteinviewer.schemas import ExperimentIdRequest, ExplainRequest

from . import test_predictions as _predictions
from .test_predictions import Rig

made = _predictions.made  # the same real models, made once per module


@pytest.fixture
def rig(tmp_path, made):
    r = Rig(tmp_path, made)
    r.explanations = Explanations(r.tool, r.registry, r.datasets, tmp_path / "explanations")
    r.service.explanations = r.explanations
    yield r
    r.predictions.shutdown()


def a_row(rig, ds):
    return next(r for r in rig.datasets.rows(ds) if r["smiles"])


def ask(rig, ds, row, exp):
    return rig.service.explain_row(ExplainRequest(ds, row["row_id"], exp))


def test_a_row_is_explained_with_the_accounting_and_cached(rig, made):
    ds, exp = rig.dataset(), rig.register(made["run_a"], "m")
    row = a_row(rig, ds)
    first = ask(rig, ds, row, exp)
    c = first["classes"][0]
    total = (
        c["base"]
        + sum(a["contribution"] for a in c["atoms"])
        + sum(d["contribution"] for d in c["descriptors"])
        + c["absent"]["total"]
    )
    assert total == pytest.approx(c["raw_margin"], abs=c["tolerance"])
    assert first["cache"] == "miss" and first["smiles"] == row["smiles"]
    assert first["units"] == "pKi" and "not a mechanism" in first["disclaimer"]
    second = ask(rig, ds, row, exp)
    assert second["cache"] == "hit" and second["key"] == first["key"]
    assert rig.explanations.computed == 1


def test_a_bulk_prediction_does_not_explain_anything(rig, made):
    ds, exp = rig.dataset(), rig.register(made["run_a"], "m")
    rig.run(ds, exp)
    assert rig.explanations.computed == 0 and rig.explanations.count(exp) == 0


def test_deleting_the_experiment_forgets_its_explanations(rig, made):
    ds, exp = rig.dataset(), rig.register(made["run_a"], "m")
    ask(rig, ds, a_row(rig, ds), exp)
    assert rig.explanations.count(exp) == 1
    assert rig.service.delete_experiment(ExperimentIdRequest(exp))["complete"]
    assert rig.explanations.count(exp) == 0
    with pytest.raises(NotFound):
        ask(rig, ds, a_row(rig, ds), exp)


def test_each_experiment_keeps_its_own_entries_and_the_key_names_the_model(rig, made):
    ds = rig.dataset()
    a, b = rig.register(made["run_a"], "A"), rig.register(made["run_b"], "B")
    row = a_row(rig, ds)
    ask(rig, ds, row, a)
    ask(rig, ds, row, b)
    assert (rig.explanations.count(a), rig.explanations.count(b)) == (1, 1)
    assert rig.explanations.computed == 2  # identical model bytes would still not share a cache
    base = ("x" * 64, "v1", "f1", "CC")
    assert entry_key(*base) != entry_key("y" * 64, *base[1:])
    assert entry_key(*base) != entry_key(base[0], "v2", *base[2:])
    assert entry_key(*base) != entry_key(*base[:3], "CCC")


def test_a_row_without_a_structure_or_a_row_that_is_not_there_is_refused(rig, made):
    ds, exp = rig.dataset(), rig.register(made["run_a"], "m")
    bad = next(r for r in rig.datasets.rows(ds) if r["smiles"] is None)
    with pytest.raises(BadRequest):
        ask(rig, ds, bad, exp)
    with pytest.raises(BadRequest):
        ask(rig, ds, {"row_id": 10**9}, exp)


def test_classification_models_explain_each_class(rig, made):
    ds, exp = rig.dataset("multi"), rig.register(made["multi_run"], "multi")
    out = ask(rig, ds, a_row(rig, ds), exp)
    assert sorted(c["class"] for c in out["classes"]) == sorted(out["prediction"]["probabilities"])
    assert out["link"] == "softmax"
    ds, exp = rig.dataset("binary"), rig.register(made["binary_run"], "bin")
    out = ask(rig, ds, a_row(rig, ds), exp)
    assert out["link"] == "sigmoid" and 0 <= out["prediction"]["probability"] <= 1


def test_the_request_is_validated():
    with pytest.raises(BadRequest):
        ExplainRequest.parse(
            {"dataset_id": "d", "experiment_id": "123e4567-e89b-42d3-a456-426614174000"}
        )
    with pytest.raises(BadRequest):
        ExplainRequest.parse({"dataset_id": "d", "row_id": 1, "experiment_id": "nope"})


def test_a_server_without_explanations_says_so(rig):
    rig.service.explanations = None
    with pytest.raises(Conflict):
        rig.service.explain_row(
            ExplainRequest(rig.dataset(), 0, "123e4567-e89b-42d3-a456-426614174000")
        )


def test_the_key_carries_the_tools_real_versions(rig, made):
    info = rig.tool.describe()
    assert info["explain"] and info["featuriser"]
    ds, exp = rig.dataset(), rig.register(made["run_a"], "m")
    row = a_row(rig, ds)
    out = ask(rig, ds, row, exp)
    checksum = rig.registry.get(exp)["checksums"]["model.json"]["sha256"]
    assert out["key"] == entry_key(checksum, info["explain"], info["featuriser"], row["smiles"])
    assert out["key"] != entry_key(checksum, "None", "None", row["smiles"])


def test_a_result_whose_drawing_failed_is_returned_but_not_kept(rig, made, monkeypatch):
    ds, exp = rig.dataset(), rig.register(made["run_a"], "m")
    row = a_row(rig, ds)
    real = rig.tool.explain

    def undrawn(run_dir, smiles):
        out = real(run_dir, smiles)
        for c in out["classes"]:
            c["svg"] = ""
        return out

    monkeypatch.setattr(rig.tool, "explain", undrawn)
    assert ask(rig, ds, row, exp)["cache"] == "uncached" and rig.explanations.count(exp) == 0
    monkeypatch.setattr(rig.tool, "explain", real)
    assert ask(rig, ds, row, exp)["cache"] == "miss" and rig.explanations.count(exp) == 1


def test_a_missing_or_empty_row_id_is_refused_not_read_as_row_zero():
    ok = {"dataset_id": "d", "experiment_id": "123e4567-e89b-42d3-a456-426614174000"}
    for bad in (None, ""):
        with pytest.raises(BadRequest):
            ExplainRequest.parse({**ok, "row_id": bad})
    assert ExplainRequest.parse({**ok, "row_id": 0}).row_id == 0


def test_a_damaged_kept_entry_is_made_again(rig, made):
    ds, exp = rig.dataset(), rig.register(made["run_a"], "m")
    row = a_row(rig, ds)
    first = ask(rig, ds, row, exp)
    path = rig.explanations._path(exp, first["key"])
    path.write_text('{"classes": []}', encoding="utf-8")
    again = ask(rig, ds, row, exp)
    assert again["cache"] == "miss" and rig.explanations.computed == 2
