"""The series view through the server, with the real ligandbench behind it: the request,
the cache and what it is keyed by, the routes, and kept predictions joined to the table
under contract C5.
"""

import pytest

pytest.importorskip("rdkit")

from proteinviewer.dataset import DatasetStore  # noqa: E402
from proteinviewer.errors import BadRequest, NotFound  # noqa: E402
from proteinviewer.ligandbench import Ligandbench  # noqa: E402
from proteinviewer.schemas import (  # noqa: E402
    DatasetResolveRequest,
    DatasetUploadRequest,
    SeriesRequest,
    SeriesRgroupsRequest,
)
from proteinviewer.series import cache_key, prediction_columns  # noqa: E402
from proteinviewer.service import ViewerService  # noqa: E402
from proteinviewer.web import Api, ApiRequest  # noqa: E402

CSV = (
    "smiles,y,assay\n"
    "Cc1ccccc1,10,A\n"
    "Clc1ccccc1,20,A\n"
    "Cc1ccc(O)cc1,40,A\n"
    "NC(=O)c1ccccc1,100,A\n"
    "CCO,9,A\n"
)


@pytest.fixture(scope="module")
def tool():
    return Ligandbench()


def build(tmp_path, tool):
    store = DatasetStore(tmp_path / "data")
    return ViewerService(None, None, None, None, ligands=tool, datasets=store), store


def resolve(svc, **choices):
    staged = svc.upload_dataset(DatasetUploadRequest.parse({"name": "a.csv", "data": CSV}))
    body = {
        "dataset_id": staged["dataset_id"],
        "structure_column": "smiles",
        "target_column": "y",
        "target_kind": "regression",
        "qualifier_column": None,
        "source_units": "nM",
        "transform": "identity",
        **choices,
    }
    return svc.resolve_dataset(DatasetResolveRequest.parse(body))


def test_series_are_kept_by_dataset_hash_and_assay_configuration(tmp_path, tool):
    svc, store = build(tmp_path, tool)
    meta = resolve(svc, assay_single=True)
    ds = meta["dataset_id"]
    first = svc.dataset_series(SeriesRequest(ds, 3))
    assert first["cache"] == "miss" and first["n_series"] == 1
    again = svc.dataset_series(SeriesRequest(ds, 3))
    assert again["cache"] == "hit" and again["cache_key"] == first["cache_key"]
    assert again["groups"] == first["groups"]
    # another minimum size is another result
    other = svc.dataset_series(SeriesRequest(ds, 6))
    assert other["cache"] == "miss" and other["cache_key"] != first["cache_key"]
    assert (store.directory(ds) / "series" / (first["cache_key"] + ".json")).is_file()


def test_the_key_names_hash_assay_version_size_core_and_assay_shown():
    a = {"content_hash": "h", "assay": {"kind": "single", "column": None}}
    base = cache_key(a, "1", 3)
    assert base == cache_key(dict(a), "1", 3)
    assert base != cache_key({**a, "content_hash": "g"}, "1", 3)
    assert base != cache_key({"content_hash": "h"}, "1", 3)  # undeclared
    assert base != cache_key({**a, "assay": {"kind": "column", "column": "x"}}, "1", 3)
    assert base != cache_key(a, "2", 3) and base != cache_key(a, "1", 4)
    assert base != cache_key(a, "1", 3, "c1ccccc1")
    assert cache_key(a, "1", 3, "c1ccccc1") != cache_key(a, "1", 3, "c1ccccc1", "A")


def test_an_undeclared_dataset_shows_counts_and_the_declaration_prompt(tmp_path, tool):
    svc, _ = build(tmp_path, tool)
    ds = resolve(svc)["dataset_id"]
    out = svc.dataset_series(SeriesRequest(ds, 3))
    g = next(g for g in out["groups"] if g["scaffold"] == "c1ccccc1")
    assert g["n_compounds"] == 4 and g["stats"]["state"] == "assay_undeclared"


def test_rgroups_cache_and_errors(tmp_path, tool):
    svc, _ = build(tmp_path, tool)
    ds = resolve(svc, assay_single=True)["dataset_id"]
    t = svc.dataset_series_rgroups(SeriesRgroupsRequest(ds, "c1ccccc1", 3, None))
    assert t["cache"] == "miss" and len(t["rows"]) == 4 and t["predictions"] == []
    assert (
        svc.dataset_series_rgroups(SeriesRgroupsRequest(ds, "c1ccccc1", 3, None))["cache"] == "hit"
    )
    with pytest.raises(BadRequest, match="no compound"):
        svc.dataset_series_rgroups(SeriesRgroupsRequest(ds, "c1ccncc1", 3, None))
    with pytest.raises(NotFound):
        svc.dataset_series(SeriesRequest("ds-000000000000", 3))


def test_the_routes_answer_and_refuse(tmp_path, tool):
    svc, _ = build(tmp_path, tool)
    ds = resolve(svc, assay_single=True)["dataset_id"]
    api = Api(svc)
    code, body = api.handle(
        "GET", "/api/dataset/series", ApiRequest({"id": ds, "min_size": "3"}, {})
    )
    assert code == 200 and body["min_size"] == 3
    code, body = api.handle(
        "POST",
        "/api/dataset/series/rgroups",
        ApiRequest({}, {"dataset_id": ds, "scaffold": "c1ccccc1"}),
    )
    assert code == 200 and body["attachment_points"] == ["R1", "R2"]
    for bad in ({"dataset_id": ds}, {"dataset_id": ds, "scaffold": " "}):
        code, _ = api.handle("POST", "/api/dataset/series/rgroups", ApiRequest({}, bad))
        assert code == 400
    code, _ = api.handle("GET", "/api/dataset/series", ApiRequest({"id": ds, "min_size": "1"}, {}))
    assert code == 400
    code, _ = api.handle(
        "POST",
        "/api/dataset/series/rgroups",
        ApiRequest({}, {"dataset_id": ds, "scaffold": "c1ccncc1"}),
    )
    assert code == 400  # a scaffold with no compounds is a bad request, not a server error


# -- predictions beside the table (C5) -----------------------------------------------------


def kept(target_column="y", transform="identity", units="nM", errors=None):
    return {
        "key": "pred_" + "a" * 32 + "_" + "b" * 12,
        "experiment": {
            "id": "e" * 32,
            "name": "m",
            "checksum": "c" * 12,
            "target": {"column": target_column, "transform": transform},
        },
        "outputs": [{"key": "k_value", "name": "value", "units": units}],
        "values": {"0": {"k_value": 15.0}, "1": {"k_value": 18.0}},
        "errors": errors or {"2": "no features"},
    }


META = {
    "target": {"column": "y", "kind": "regression", "transform": "identity", "output_units": "nM"}
}


def table_rows():
    exact = {"state": "exact", "value": 10.0}
    return [
        {"row_ids": [0], "measurement": exact},
        {"row_ids": [1], "measurement": {"state": "censored", "qualifier": "<"}},
        {"row_ids": [2], "measurement": exact},
    ]


def test_a_residual_needs_a_comparable_model_and_an_exact_measurement():
    (block,) = prediction_columns(META, [kept()], table_rows())
    a, b, c = block["values"]
    assert a["value"] == 15.0 and a["residual"] == 5.0 and a["residual_reason"] is None
    assert b["value"] == 18.0 and b["residual"] is None and "bound" in b["residual_reason"]
    assert c["value"] is None and c["error"] == "no features" and c["residual"] is None


@pytest.mark.parametrize(
    "model, why",
    [
        ({"target_column": "other"}, "model's target"),
        ({"transform": "pki"}, "transform"),
        ({"units": "pKi"}, "model predicts in"),
    ],
)
def test_a_prediction_of_another_target_is_shown_without_a_residual(model, why):
    (block,) = prediction_columns(META, [kept(**model)], table_rows())
    first = block["values"][0]
    assert first["value"] == 15.0 and first["residual"] is None and why in first["residual_reason"]


def test_a_classification_set_has_labelled_probabilities_and_no_subtraction():
    s = kept()
    s["outputs"] = [
        {"key": "k_class", "name": "class"},
        {"key": "k_p0", "name": "p0", "class": "lo"},
        {"key": "k_p1", "name": "p1", "class": "hi"},
    ]
    s["values"] = {"0": {"k_class": "hi", "k_p0": 0.2, "k_p1": 0.8}}
    s["errors"] = {}
    (block,) = prediction_columns({"target": {"kind": "classification"}}, [s], table_rows()[:1])
    cell = block["values"][0]
    assert cell["predicted"] == "hi" and "residual" not in cell
    assert cell["probabilities"] == [{"class": "lo", "p": 0.2}, {"class": "hi", "p": 0.8}]
