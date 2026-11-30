"""The chemical-space map through the service, with the real ligandbench behind it: a layout
of prepared fingerprints (cached by identity, recorded when sampled, usable above the
pairwise size limit) and its colours (cached apart from it, one answer per model).
"""

import json

import pytest

pytest.importorskip("rdkit")
pytest.importorskip("numpy")

from proteinviewer.errors import BadRequest, Conflict, NotFound  # noqa: E402
from proteinviewer.ligandbench import Ligandbench  # noqa: E402
from proteinviewer.predictions import build_set, set_key  # noqa: E402
from proteinviewer.schemas import (  # noqa: E402
    DatasetResolveRequest,
    DatasetUploadRequest,
    SimilarityNeighboursRequest,
    SpaceColourRequest,
    SpaceLayoutRequest,
    SpaceMatchRequest,
)
from proteinviewer.service import ViewerService  # noqa: E402
from proteinviewer.similarity import Similarity  # noqa: E402
from proteinviewer.space import SpaceMap, colour_key  # noqa: E402
from proteinviewer.web import Api, ApiRequest  # noqa: E402
from tests.test_similarity import wait  # noqa: E402

CSV = (
    "smiles,y,q,assay\n"
    "CCO,1,=,A\n"
    "OCC,3,=,A\n"  # the same molecule as row 0
    "CCCO,2,=,A\n"
    "CCCCO,4,>,A\n"  # a bound
    "c1ccccc1,,=,A\n"  # no measurement
    "c1ccccc1C,6,=,A\n"
    "not a smiles,7,=,A\n"
    "CCN,8,=,A\n"
    "CCCN,9,=,A\n"
)


class Capped(Ligandbench):
    """The real tool, declaring smaller limits so a small dataset is a large one."""

    def __init__(self, *, max_structures=None, max_fit=None):
        super().__init__()
        self.cap = (max_structures, max_fit)

    def similarity_versions(self):
        v = super().similarity_versions()
        if self.cap[0]:
            v["limits"] = {**v["limits"], "max_structures": self.cap[0]}
        return v

    def space_versions(self):
        v = super().space_versions()
        if self.cap[1]:
            v["limits"] = {**v["limits"], "max_fit": self.cap[1]}
        return v


class Rig:
    def __init__(self, tmp_path, csv=CSV, tool=None, **choices):
        from proteinviewer.dataset import DatasetStore

        self.tool = tool or Capped()
        self.store = DatasetStore(tmp_path / "data")
        self.sim = Similarity(self.tool, self.store, tmp_path / "work", timeout=120)
        self.map = SpaceMap(self.tool, self.store, self.sim)
        self.svc = ViewerService(
            None,
            None,
            None,
            None,
            ligands=self.tool,
            datasets=self.store,
            similarity=self.sim,
            space=self.map,
        )
        staged = self.svc.upload_dataset(DatasetUploadRequest.parse({"name": "a.csv", "data": csv}))
        body = {
            "dataset_id": staged["dataset_id"],
            "structure_column": "smiles",
            "target_column": "y",
            "target_kind": "regression",
            "qualifier_column": "q",
            "source_units": "nM",
            "transform": "identity",
            "assay_column": "assay",
            **choices,
        }
        self.meta = self.svc.resolve_dataset(DatasetResolveRequest.parse(body))
        self.id = self.meta["dataset_id"]

    def prepare(self):
        wait(self.sim, self.sim.prepare(self.id))

    def layout(self, **kw):
        return self.svc.space_layout(SpaceLayoutRequest.parse({"dataset_id": self.id, **kw}))

    def colour(self, layout, mode="target", prediction_set=""):
        return self.svc.space_colour(
            SpaceColourRequest.parse(
                {
                    "dataset_id": self.id,
                    "layout": layout["key"],
                    "mode": mode,
                    "prediction_set": prediction_set,
                }
            )
        )

    def predictions(self, name, values):
        """A kept set of predictions of an experiment named ``name``; ``values`` by row id."""
        target = self.meta["target"]
        exp = {
            "id": "%08x-0000-0000-0000-000000000000" % (abs(hash(name)) % 2**32),
            "name": name,
            "checksum": (name.encode().hex() * 8)[:64].ljust(64, "0"),
            "target": {"column": "y", "transform": "identity", "units": target["output_units"]},
        }
        rows = self.store.rows(self.id)
        answers = [
            {"row_id": r["row_id"], "value": values[r["row_id"]]}
            if r["row_id"] in values
            else {"row_id": r["row_id"], "error": "no structure"}
            for r in rows
        ]
        kept = build_set(
            key=set_key(exp["id"], exp["checksum"]),
            dataset={"dataset_id": self.id, "content_hash": self.meta["content_hash"]},
            experiment=exp,
            result={"rows": answers, "target": {"kind": "regression"}},
            rows=rows,
        )
        self.store.put_prediction(self.id, kept["key"], kept)
        return kept


@pytest.fixture
def rig(tmp_path):
    r = Rig(tmp_path)
    r.prepare()
    return r


def index_of(layout, row_id):
    return next(i for i, rids in enumerate(layout["row_ids"]) if row_id in rids)


def test_the_map_needs_the_prepared_fingerprints_and_does_not_start_them(tmp_path):
    r = Rig(tmp_path)
    with pytest.raises(Conflict, match="not prepared"):
        r.layout()


def test_the_map_renders_above_the_pairwise_limit(tmp_path):
    r = Rig(tmp_path, tool=Capped(max_structures=3))
    r.prepare()
    with pytest.raises(Conflict, match="above the 3"):  # neighbours are refused ...
        r.svc.similarity_neighbours(
            SimilarityNeighboursRequest.parse({"dataset_id": r.id, "row_ids": [0]})
        )
    lay = r.layout()  # ... the map is not
    assert lay["status"] == "ok" and lay["n_structures"] == 7
    assert len(lay["x"]) == len(lay["y"]) == 7
    assert lay["n_skipped_rows"] == 1  # the row with no structure is on the map nowhere
    assert 0 < lay["variance_explained"][1] <= lay["variance_explained"][0] <= 1


def test_a_layout_is_deterministic_and_kept_by_its_identity(rig, tmp_path):
    a = rig.layout(seed=5)
    assert a["cache"] == "miss"
    b = rig.layout(seed=5)
    assert b["cache"] == "hit" and b["key"] == a["key"] and b["x"] == a["x"]
    assert rig.layout(seed=6)["key"] != a["key"]  # the seed is part of the identity
    other = Rig(tmp_path / "other")
    other.prepare()
    again = other.layout(seed=5)  # another store, the same dataset, the same settings
    assert (again["x"], again["y"]) == (a["x"], a["y"])
    assert again["fingerprints"] == a["fingerprints"] and again["key"] == a["key"]
    assert a["assay"] == {
        "kind": "column",
        "column": "assay",
        **{k: v for k, v in a["assay"].items() if k not in ("kind", "column")},
    }


def test_the_layout_of_another_assay_choice_is_another_layout(tmp_path):
    a, b = Rig(tmp_path / "a"), Rig(tmp_path / "b", assay_column=None, assay_single=True)
    a.prepare()
    b.prepare()
    assert a.layout()["fingerprints"] != b.layout()["fingerprints"]


def test_a_sampled_layout_records_its_seed_sample_and_projected_count(tmp_path):
    r = Rig(tmp_path, tool=Capped(max_fit=4))
    r.prepare()
    lay = r.layout(seed=2)
    assert lay["sampled"] and lay["seed"] == 2 and lay["max_fit"] == 4
    assert lay["n_fitted"] == 4 and lay["n_projected"] == 3
    assert len(lay["fitted_row_ids"]) == 4 and set(lay["fitted_row_ids"]) <= set(lay["row_id"])
    assert len(lay["x"]) == 7  # the rest are projected, not dropped
    assert r.layout(seed=2)["fitted_row_ids"] == lay["fitted_row_ids"]
    assert r.layout(seed=3)["fitted_row_ids"] != lay["fitted_row_ids"]
    assert r.layout(seed=2, max_fit=3)["max_fit"] == 3  # a request may lower the bound ...
    assert r.layout(seed=2, max_fit=50)["max_fit"] == 4  # ... never raise it


def test_degenerate_datasets_say_so(tmp_path):
    few = Rig(tmp_path / "few", csv="smiles,y,q,assay\nCCO,1,=,A\nCCCO,2,=,A\nbad,3,=,A\n")
    few.prepare()
    lay = few.layout()
    assert lay["status"] == "degenerate" and "at least 3" in lay["message"]
    assert "x" not in lay
    c = few.colour(lay)
    assert c["available"] is False and c["reason"] == lay["message"]
    flat = Rig(tmp_path / "flat", csv="smiles,y,q,assay\nCCO,1,=,A\nOCC,2,=,A\nC(C)O,3,=,A\n")
    flat.prepare()  # three spellings of one structure: one point
    assert flat.layout()["status"] == "degenerate"


def test_colour_by_target_has_values_bounds_and_missing(rig):
    lay = rig.layout()
    c = rig.colour(lay)
    assert c["available"] and c["kind"] == "regression" and c["mode"] == "target"
    state = c["state"]
    i_replicate, i_bound = index_of(lay, 0), index_of(lay, 3)
    i_missing = index_of(lay, 4)
    assert state[i_replicate] == "v" and c["value"][i_replicate] == 2.0  # median of 1 and 3
    assert state[i_bound] == "c" and c["value"][i_bound] is None
    assert "bound" in c["notes"][str(i_bound)]
    assert state[i_missing] == "m"
    # the scale is the range of the exact values; the bound's 4 is not in it
    exact = [v for s, v in zip(state, c["value"], strict=True) if s == "v"]
    assert c["scale"] == {"min": min(exact), "max": max(exact), "diverging": False}
    assert c["n_points"] == {"value": 5, "censored": 1, "missing": 1, "unavailable": 0}
    assert c["units"] and "y" in c["label"]


def test_colour_and_layout_are_cached_apart(rig):
    lay = rig.layout()
    path = rig.sim._dir(rig.id, lay["fingerprints"]) / "space"
    layout_file = path / ("layout-%s.json" % lay["key"])
    stamp = layout_file.stat().st_mtime_ns
    c1 = rig.colour(lay)
    assert c1["cache"] == "miss" and (path / ("colour-%s.json" % c1["key"])).is_file()
    assert layout_file.stat().st_mtime_ns == stamp  # colouring never touched the layout
    assert rig.colour(lay)["cache"] == "hit"
    assert rig.layout()["cache"] == "hit"
    assert c1["key"] != lay["key"]


def test_switching_model_never_reuses_another_models_colours_or_scale(rig):
    lay = rig.layout()
    rows = {r["row_id"] for r in rig.store.rows(rig.id) if r["smiles"]}
    a = rig.predictions("model a", {r: 1.0 + r for r in rows})
    b = rig.predictions("model b", {r: 100.0 + 10 * r for r in rows})
    ca = rig.colour(lay, "prediction", a["key"])
    cb = rig.colour(lay, "prediction", b["key"])
    assert ca["key"] != cb["key"] and ca["model"]["name"] == "model a"
    assert ca["scale"]["max"] <= 1 + max(rows) and cb["scale"]["min"] >= 100.0
    assert ca["scale"] != cb["scale"] and ca["value"] != cb["value"]
    # asking for A again after B gives A's own, from its own file
    again = rig.colour(lay, "prediction", a["key"])
    assert again["cache"] == "hit" and again["scale"] == ca["scale"]
    ra, rb = rig.colour(lay, "residual", a["key"]), rig.colour(lay, "residual", b["key"])
    assert ra["scale"]["diverging"] and ra["scale"]["min"] == -ra["scale"]["max"]
    assert ra["scale"] != rb["scale"]
    assert len({ca["key"], cb["key"], ra["key"], rb["key"], rig.colour(lay)["key"]}) == 5


def test_a_colour_key_follows_the_prediction_set_and_the_layout(rig):
    lay = rig.layout()
    a = rig.predictions("model a", {0: 1.0})
    k = colour_key(lay["key"], "prediction", a)
    assert k == colour_key(lay["key"], "prediction", a)
    assert k != colour_key(lay["key"], "residual", a)
    assert k != colour_key("other", "prediction", a)
    assert k != colour_key(lay["key"], "prediction", {**a, "created_utc": "later"})
    assert k != colour_key(
        lay["key"], "prediction", {**a, "experiment": {**a["experiment"], "id": "x"}}
    )


def test_residuals_only_where_comparable(rig):
    lay = rig.layout()
    rows = [r for r in rig.store.rows(rig.id) if r["smiles"]]
    kept = rig.predictions("m", {r["row_id"]: 5.0 for r in rows})
    res = rig.colour(lay, "residual", kept["key"])
    i_bound, i_missing, i_one = index_of(lay, 3), index_of(lay, 4), index_of(lay, 2)
    assert res["state"][i_one] == "v" and res["value"][i_one] == 5.0 - 2.0
    assert res["state"][i_bound] == "c" and "bound" in res["notes"][str(i_bound)]
    assert res["state"][i_missing] == "m"
    # a model of another target is not subtracted from this one
    kept["experiment"]["target"] = {"column": "other", "transform": "identity", "units": "nM"}
    rig.store.put_prediction(rig.id, kept["key"], kept)
    other = rig.colour(lay, "residual", kept["key"])
    assert other["available"] is False and "not the dataset's target" in other["reason"]
    assert rig.colour(lay, "prediction", kept["key"])["available"]  # still shown, as a prediction


def test_a_failed_prediction_is_missing_not_zero(rig):
    lay = rig.layout()
    kept = rig.predictions("m", {0: 5.0, 1: 5.0, 2: 6.0})
    c = rig.colour(lay, "prediction", kept["key"])
    i = index_of(lay, 5)
    assert c["state"][i] == "m" and "no prediction" in c["notes"][str(i)]
    assert c["n_points"]["value"] == 2


def test_replicates_of_an_undeclared_assay_are_not_averaged(tmp_path):
    r = Rig(tmp_path, assay_column=None)
    r.prepare()
    lay = r.layout()
    c = r.colour(lay)
    i = index_of(lay, 0)  # rows 0 and 1 are one structure with two measurements
    assert c["state"][i] == "x" and "undeclared" in c["notes"][str(i)]
    assert "undeclared" in c["caveat"]
    assert c["state"][index_of(lay, 2)] == "v"


def test_classification_and_no_target(tmp_path):
    cls = Rig(
        tmp_path / "cls",
        csv="smiles,y,assay\nCCO,a,A\nCCCO,b,A\nCCCCO,a,A\nc1ccccc1,,A\nCCN,b,A\n",
        target_kind="classification",
        qualifier_column=None,
        source_units=None,
        transform=None,
        positive_class="a",
    )
    cls.prepare()
    lay = cls.layout()
    c = cls.colour(lay)
    assert c["kind"] == "classification" and c["classes"] == ["a", "b"] and c["scale"] is None
    assert c["state"][index_of(lay, 0)] == "v" and c["value"][index_of(lay, 0)] == 0
    assert c["value"][index_of(lay, 1)] == 1 and c["state"][index_of(lay, 3)] == "m"
    rows = cls.store.rows(cls.id)
    exp = {
        "id": "c" * 8 + "-0000-0000-0000-000000000000",
        "name": "cls model",
        "checksum": "d" * 64,
    }
    kept = build_set(
        key=set_key(exp["id"], exp["checksum"]),
        dataset={"dataset_id": cls.id, "content_hash": cls.meta["content_hash"]},
        experiment=exp,
        result={
            "rows": [
                {
                    "row_id": r["row_id"],
                    "predicted_class": "b",
                    "probabilities": {"a": 0.2, "b": 0.8},
                }
                for r in rows
            ],
            "target": {"kind": "binary", "classes": ["a", "b"]},
        },
        rows=rows,
    )
    cls.store.put_prediction(cls.id, kept["key"], kept)
    pred = cls.colour(lay, "prediction", kept["key"])
    assert pred["kind"] == "classification" and pred["classes"] == ["a", "b"]
    assert set(pred["value"]) == {1} and pred["model"]["name"] == "cls model"
    res = cls.colour(lay, "residual", kept["key"])  # a class is not subtracted
    assert res["available"] is False and "not subtracted" in res["reason"]

    plain = Rig(
        tmp_path / "plain",
        csv="smiles\nCCO\nCCCO\nCCCCO\nCCN\n",
        target_column=None,
        target_kind=None,
        qualifier_column=None,
        source_units=None,
        transform=None,
        assay_column=None,
    )
    plain.prepare()
    lay = plain.layout()
    assert lay["status"] == "ok"  # layout only: structure needs no target (C1)
    c = plain.colour(lay)
    assert c["available"] is False and "no target" in c["reason"]


def test_the_grids_filter_dims_points_and_removes_none(rig):
    lay = rig.layout()

    def match(filters):
        return rig.svc.space_match(
            SpaceMatchRequest.parse(
                {"dataset_id": rig.id, "layout": lay["key"], "filters": filters}
            )
        )

    assert match([])["all"] is True
    some = match([{"key": "row_id", "op": "gt", "value": 4}])
    assert some["all"] is False and some["n_points"] == 7
    assert sorted(some["matched"]) == sorted(
        i for i, rids in enumerate(lay["row_ids"]) if any(r > 4 for r in rids)
    )
    assert match([{"key": "row_id", "op": "eq", "value": 1}])["matched"] == [index_of(lay, 0)]
    with pytest.raises(BadRequest):
        match([{"key": "nonesuch", "op": "eq", "value": 1}])


def test_a_layout_that_is_not_kept_is_not_guessed(rig):
    with pytest.raises(NotFound):
        rig.svc.space_colour(
            SpaceColourRequest.parse({"dataset_id": rig.id, "layout": "0" * 24, "mode": "target"})
        )
    lay = rig.layout()
    with pytest.raises(BadRequest):
        rig.svc.space_colour(
            SpaceColourRequest.parse(
                {"dataset_id": rig.id, "layout": lay["key"], "mode": "prediction"}
            )
        )


def test_the_routes_answer_json(rig):
    api = Api(rig.svc)
    out = api.routes[("POST", "/api/dataset/space")](
        ApiRequest(query={}, body={"dataset_id": rig.id})
    )
    json.dumps(out, allow_nan=False)
    assert out["status"] == "ok"
    c = api.routes[("POST", "/api/dataset/space/colour")](
        ApiRequest(query={}, body={"dataset_id": rig.id, "layout": out["key"]})
    )
    assert c["mode"] == "target" and c["layout"] == out["key"]
