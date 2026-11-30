"""The cliff list and the pair comparison through the server, with the real ligandbench behind
them: eligibility (C1-C3), the threshold-pair query as the source of pairs, the display limit
after ranking, similarity-1 pairs split by canonical identity, the comparison's timeout,
cancellation and partial state, and the model overlay (C5).
"""

import json
import sys
import time

import pytest

pytest.importorskip("rdkit")

from proteinviewer.cliffs import Cliffs, overlay  # noqa: E402
from proteinviewer.dataset import PREDICTION_SCHEMA, DatasetStore  # noqa: E402
from proteinviewer.errors import BadRequest, Conflict  # noqa: E402
from proteinviewer.ligandbench import Ligandbench  # noqa: E402
from proteinviewer.schemas import (  # noqa: E402
    CliffPairRequest,
    CliffsRequest,
    DatasetResolveRequest,
    DatasetUploadRequest,
    SimilarityJobQuery,
)
from proteinviewer.service import ViewerService  # noqa: E402
from proteinviewer.similarity import Similarity  # noqa: E402
from proteinviewer.web import Api, ApiRequest  # noqa: E402

CORE = "CC(=O)Nc1ccc({})cc1C(=O)NCc1ccccc1"
SLOW_A = "C1CC2CCC1C2C1CC2CCC1C2C1CC2CCC1C2C1CC2CCC1C2C1CC2CCC1C2"
SLOW_B = "C1CC2CCC1C2C1CC2CCC1C2C1CC2CCC1C2C1CC2CCC1C2CC1CC2CCC1C2"
CSV = (
    "smiles,pki,qual,assay\n"
    + "\n".join(
        [
            CORE.format("OC") + ",9.0,,A",  # 0: the high end of a cliff with row 1
            CORE.format("OCC") + ",5.5,,A",  # 1
            "CC(=O)Nc1ccc(OC)cc1C(=O)NCc1ccccc1F,8.8,,A",  # 2: close to 0 in activity, far from 1
            "CC(=O)Nc1ccc(OC)cc1C(=O)NCc1ccccc1Cl,5.0,>,A",  # 3: a bound
            "C[C@H](N)C(=O)Nc1ccccc1,8.0,,A",  # 4: ECFP4 cannot tell 4 from 5
            "C[C@@H](N)C(=O)Nc1ccccc1,5.0,,A",  # 5
            CORE.format("OC") + ",9.2,,A",  # 6: the same canonical structure as row 0
            CORE.format("OC") + ",4.0,,B",  # 7: row 0's structure in another assay
            CORE.format("OCCC") + ",9.5,,C",  # 8: a lone measurement in a third assay
            CORE.format("OC(C)C") + ",9.1,,",  # 9: a blank assay
        ]
    )
    + "\n"
)


@pytest.fixture(scope="module")
def tool():
    return Ligandbench()


def build(tmp_path, tool, **kw):
    store = DatasetStore(tmp_path / "data")
    sim = Similarity(tool, store, tmp_path / "sim", concurrency=2, queue=4, timeout=120)
    cliffs = Cliffs(tool, store, sim, tmp_path / "cliffs", **kw)
    svc = ViewerService(
        None, None, None, None, ligands=tool, datasets=store, similarity=sim, cliffs=cliffs
    )
    return svc, sim, cliffs


def resolve(svc, csv=CSV, **choices):
    staged = svc.upload_dataset(DatasetUploadRequest.parse({"name": "a.csv", "data": csv}))
    body = {
        "dataset_id": staged["dataset_id"],
        "structure_column": "smiles",
        "target_column": "pki",
        "target_kind": "regression",
        "qualifier_column": "qual",
        "source_units": "pKi",
        "transform": "identity",
        "assay_column": "assay",
        **choices,
    }
    return svc.resolve_dataset(DatasetResolveRequest.parse(body))


def listed(svc, dataset_id, timeout=90, **settings):
    """The cliff list, asked for again until it is made."""
    end = time.time() + timeout
    while time.time() < end:
        out = svc.cliffs_list(CliffsRequest.parse({"dataset_id": dataset_id, **settings}))
        if out["state"] == "done":
            return out["result"]
        assert out["state"] in ("preparing", "searching"), out
        time.sleep(0.05)
    raise AssertionError("the list was not made")


def finished(cliffs, started, timeout=60):
    if started["state"] == "done":
        return started
    end = time.time() + timeout
    while time.time() < end:
        info = cliffs.progress(started["id"])
        if info["state"] in ("done", "error", "cancelled"):
            return info
        time.sleep(0.05)
    raise AssertionError("the comparison did not finish")


def pair(c):
    return (c["low"]["row_id"], c["high"]["row_id"])


# -- the list ------------------------------------------------------------------------------


def test_the_cliff_list_from_a_hand_built_set(tmp_path, tool):
    svc, _, _ = build(tmp_path, tool)
    ds = resolve(svc)
    out = listed(svc, ds["dataset_id"], min_similarity=0.5)
    assert out["status"] == "ready"
    # Row 0 and 6 are one compound in assay A (median 9.1); row 1 is 5.5: delta 3.6.
    by = {pair(c): c for c in out["cliffs"]}
    assert set(by) == {(1, 0), (1, 2)}
    assert by[(1, 0)]["delta"] == pytest.approx(3.6)
    assert by[(1, 0)]["high"]["n"] == 2 and by[(1, 0)]["high"]["row_ids"] == [0, 6]
    assert by[(1, 0)]["sali"] == pytest.approx(3.6 / (1 - by[(1, 0)]["similarity"]))
    assert [pair(c) for c in out["cliffs"]] == [(1, 0), (1, 2)]  # ranked by SALI
    assert out["counts"]["not_a_cliff"] >= 1  # 0 and 2 differ by 0.3
    assert out["thresholds"] == {
        "min_similarity": 0.5,
        "min_delta": 2.0,
        "min_similarity_default": 0.55,
        "min_delta_default": 2.0,
    }
    # What the result was made under travels with it.
    assert out["identity"]["assay"]["kind"] == "column"
    assert out["identity"]["dataset_hash"] == ds["content_hash"]
    assert out["identity"]["versions"]["cliffs"] and out["identity"]["keys"]["pairs"]


def test_the_pairs_come_from_the_threshold_pair_query_not_the_top_k_lists(tmp_path, tool):
    svc, sim, _ = build(tmp_path, tool)
    ds = resolve(svc)
    calls = []
    real_pairs, real_neighbours = sim.pairs, sim.neighbours
    sim.pairs = lambda *a, **k: calls.append(("pairs", a)) or real_pairs(*a, **k)
    sim.neighbours = lambda *a, **k: calls.append(("neighbours", a)) or real_neighbours(*a, **k)
    out = listed(svc, ds["dataset_id"], min_similarity=0.5)
    kinds = {c[0] for c in calls}
    assert kinds == {"pairs"} and calls[0][1][1] == 0.5
    # Every candidate is a pair of the query's answer; the totals say what that answer was.
    cand = out["candidates"]
    assert cand["total_qualifying"] >= cand["examined"] >= len(out["cliffs"]) and cand["complete"]


def test_lowering_the_similarity_is_a_new_query(tmp_path, tool):
    svc, sim, _ = build(tmp_path, tool)
    ds = resolve(svc)
    high = listed(svc, ds["dataset_id"], min_similarity=0.7)
    low = listed(svc, ds["dataset_id"], min_similarity=0.5)
    assert {pair(c) for c in high["cliffs"]} == {(1, 0)}
    assert {pair(c) for c in low["cliffs"]} == {(1, 0), (1, 2)}
    assert high["identity"]["keys"]["pairs"] != low["identity"]["keys"]["pairs"]


def test_the_display_limit_applies_after_ranking_and_the_total_is_shown(tmp_path, tool):
    svc, _, _ = build(tmp_path, tool)
    ds = resolve(svc)
    out = listed(svc, ds["dataset_id"], min_similarity=0.5, limit=1)
    assert out["counts"]["cliffs"] == 2 and out["shown"] == 1 and len(out["cliffs"]) == 1
    assert pair(out["cliffs"][0]) == (1, 0)  # the top-ranked, not the first found


def test_an_incomplete_pair_query_is_labelled(tmp_path, tool, monkeypatch):
    svc, sim, _ = build(tmp_path, tool)
    ds = resolve(svc)
    real = sim.pairs

    def small_work(dataset_id, threshold, max_results=None, work_limit=None):
        return real(dataset_id, threshold, max_results, work_limit=3)

    monkeypatch.setattr(sim, "pairs", small_work)
    out = listed(svc, ds["dataset_id"], min_similarity=0.5)
    assert out["candidates"]["incomplete"] and not out["candidates"]["complete"]


def test_similarity_one_pairs_are_split_by_canonical_identity(tmp_path, tool):
    svc, _, _ = build(tmp_path, tool)
    ds = resolve(svc)
    out = listed(svc, ds["dataset_id"], min_similarity=0.5)
    # 4 and 5 are two structures one fingerprint cannot tell apart: listed with a delta, no SALI.
    ind = out["indistinguishable"]
    assert [pair(e) for e in ind] == [(5, 4)] and ind[0]["delta"] == pytest.approx(3.0)
    assert "sali" not in ind[0] and ind[0]["identity"] == "indistinguishable_by_ecfp4"
    # Rows 0, 6 and 7 are one canonical structure (7 in another assay): shown for data quality,
    # excluded from cliffs as a pair with itself, and a replicate within assay A.
    rep = out["same_structure"]["replicated"]
    assert [r["row_ids"] for r in rep] == [[0, 6, 7]]
    assert {a["assay"]: a["n"] for a in rep[0]["assays"]} == {"A": 2, "B": 1}
    assert out["counts"]["replicated_structures"] == 1
    assert not any(c["low"]["row_id"] == 6 or c["high"]["row_id"] == 6 for c in out["cliffs"])


def test_censored_cross_assay_and_blank_assay_pairs_never_appear(tmp_path, tool):
    svc, _, _ = build(tmp_path, tool)
    ds = resolve(svc)
    out = listed(svc, ds["dataset_id"], min_similarity=0.3)
    shown = {r for c in out["cliffs"] + out["indistinguishable"] for r in pair(c)}
    assert 3 not in shown  # a bound
    assert 8 not in shown and 9 not in shown  # a lone assay; a blank one
    ex = out["counts"]["excluded"]
    assert ex.get("censored", 0) >= 1 and ex.get("different_assay", 0) >= 1
    assert ex.get("blank_assay", 0) >= 1
    assert set(out["reasons"]) == set(ex) and out["counts"]["excluded_total"] == sum(ex.values())


def test_an_undeclared_dataset_shows_the_declaration_prompt_and_starts_no_query(tmp_path, tool):
    svc, sim, _ = build(tmp_path, tool)
    ds = svc.resolve_dataset(
        DatasetResolveRequest.parse(
            {
                "dataset_id": svc.upload_dataset(
                    DatasetUploadRequest.parse({"name": "u.csv", "data": CSV})
                )["dataset_id"],
                "structure_column": "smiles",
                "target_column": "pki",
                "target_kind": "regression",
                "qualifier_column": "qual",
                "source_units": "pKi",
                "transform": "identity",
            }
        )
    )
    out = svc.cliffs_list(CliffsRequest.parse({"dataset_id": ds["dataset_id"]}))
    assert out["state"] == "done" and out["result"]["status"] == "assay_undeclared"
    assert "Declare an assay" in out["result"]["reason"]
    assert sim.status(ds["dataset_id"])["jobs"] == []  # nothing was prepared or searched


def test_a_dataset_with_no_target_has_no_cliff_view(tmp_path, tool):
    svc, sim, _ = build(tmp_path, tool)
    staged = svc.upload_dataset(DatasetUploadRequest.parse({"name": "n.csv", "data": CSV}))
    ds = svc.resolve_dataset(
        DatasetResolveRequest.parse(
            {
                "dataset_id": staged["dataset_id"],
                "structure_column": "smiles",
                "target_column": None,
            }
        )
    )
    out = svc.cliffs_list(CliffsRequest.parse({"dataset_id": ds["dataset_id"]}))
    assert out["result"]["status"] == "no_target" and "no target" in out["result"]["reason"]


def test_a_classification_dataset_gets_label_flips(tmp_path, tool):
    svc, _, _ = build(tmp_path, tool)
    csv = (
        "smiles,label\n"
        + CORE.format("OC")
        + ",active\n"
        + CORE.format("OCC")
        + ",inactive\n"
        + CORE.format("OCCC")
        + ",active\n"
        + "CCCCCCCC(=O)O,inactive\n"
    )
    staged = svc.upload_dataset(DatasetUploadRequest.parse({"name": "c.csv", "data": csv}))
    ds = svc.resolve_dataset(
        DatasetResolveRequest.parse(
            {
                "dataset_id": staged["dataset_id"],
                "structure_column": "smiles",
                "target_column": "label",
                "target_kind": "classification",
                "qualifier_column": None,
                "positive_class": "active",
                "assay_single": True,
            }
        )
    )
    out = listed(svc, ds["dataset_id"], min_similarity=0.5)
    assert out["status"] == "ready_labels"
    assert out["cliffs"] and all("sali" not in c and "delta" not in c for c in out["cliffs"])
    assert all(c["a"]["label"] != c["b"]["label"] for c in out["cliffs"])


def test_the_route_answers_with_the_state_while_the_pair_query_runs(tmp_path, tool):
    svc, _, _ = build(tmp_path, tool)
    ds = resolve(svc)
    api = Api(svc)
    handler = api.routes[("POST", "/api/dataset/cliffs")]
    first = handler(ApiRequest(body={"dataset_id": ds["dataset_id"]}, query={}))
    assert first["state"] in ("preparing", "searching", "done")


def test_the_request_is_validated():
    with pytest.raises(BadRequest):
        CliffsRequest.parse({})
    with pytest.raises(BadRequest):
        CliffsRequest.parse({"dataset_id": "x", "min_similarity": 1.5})
    with pytest.raises(BadRequest):
        CliffPairRequest.parse({"dataset_id": "x", "row_a": 1, "row_b": 1})
    assert CliffsRequest.parse({"dataset_id": "x"}).min_delta is None


# -- the comparison ----------------------------------------------------------------------------


def test_a_pair_is_compared_on_demand_and_the_answer_is_kept(tmp_path, tool):
    svc, _, cliffs = build(tmp_path, tool)
    ds = resolve(svc)
    started = cliffs.compare(ds["dataset_id"], 1, 0)  # either order: lower id is first
    done = finished(cliffs, started)
    assert done["state"] == "done" and done["rows"] == [0, 1]
    r = done["result"]
    assert r["status"] == "complete" and r["settings"]["timeout_s"] == 5
    assert r["correspondence"] and r["svg_a"].startswith("<svg")
    again = cliffs.compare(ds["dataset_id"], 0, 1)
    assert again["state"] == "done" and again["cache"] == "hit" and again["result"] == r


def test_the_same_structure_is_not_compared_with_itself(tmp_path, tool):
    svc, _, cliffs = build(tmp_path, tool)
    ds = resolve(svc)
    with pytest.raises(BadRequest, match="same structure"):
        cliffs.compare(ds["dataset_id"], 0, 6)


def test_a_pair_that_exceeds_the_timeout_comes_back_partial(tmp_path, tool):
    svc, _, cliffs = build(tmp_path, tool)
    csv = "smiles,pki,qual,assay\n%s,9,,A\n%s,5,,A\n" % (SLOW_A, SLOW_B)
    ds = resolve(svc, csv=csv)
    done = finished(cliffs, cliffs.compare(ds["dataset_id"], 0, 1, timeout=1), timeout=60)
    assert done["state"] == "done" and done["result"]["status"] == "partial"
    assert done["result"]["timed_out"] and done["result"]["correspondence"]
    # A partial answer depends on the time it had and is not kept.
    assert cliffs.compare(ds["dataset_id"], 0, 1, timeout=1)["state"] != "done"


class HangingTool(Ligandbench):
    """A comparison that never ends, after writing its plain drawings, as a wedged one would."""

    def start_mcs(self, smiles_a, smiles_b, timeout, out_dir):
        code = (
            "import json, sys, time\n"
            "open(sys.argv[1] + '/plain.json', 'w').write("
            "json.dumps({'svg_a': '<svg></svg>', 'svg_b': '<svg></svg>'}))\n"
            "time.sleep(120)\n"
        )
        return self._start([sys.executable, "-c", code, out_dir])


def test_a_comparison_that_will_not_stop_is_killed_and_the_pair_shown_without_highlighting(
    tmp_path,
):
    hanging = HangingTool()
    svc, _, cliffs = build(tmp_path, hanging, grace=0.5)
    ds = resolve(svc)
    started = cliffs.compare(ds["dataset_id"], 0, 1, timeout=0.5)
    done = finished(cliffs, started, timeout=30)
    assert done["state"] == "done"
    r = done["result"]
    assert r["status"] == "no_highlight" and r["correspondence"] == []
    assert r["svg_a"] == "<svg></svg>" and "without highlighting" in r["reason"]


def test_a_comparison_can_be_cancelled(tmp_path):
    hanging = HangingTool()
    svc, _, cliffs = build(tmp_path, hanging, grace=60)
    ds = resolve(svc)
    started = cliffs.compare(ds["dataset_id"], 0, 1, timeout=30)
    deadline = time.time() + 20
    while cliffs._get(started["id"]).proc is None and time.time() < deadline:
        time.sleep(0.02)
    proc = cliffs._get(started["id"]).proc
    assert proc is not None and proc.poll() is None
    assert cliffs.cancel(started["id"])["state"] == "cancelled"
    assert proc.wait(timeout=10) is not None  # the child (and its group) is gone
    assert cliffs.progress(started["id"])["state"] == "cancelled"


def test_too_many_comparisons_at_once_are_refused(tmp_path):
    hanging = HangingTool()
    svc, _, cliffs = build(tmp_path, hanging, grace=60, concurrency=1)
    ds = resolve(svc)
    first = cliffs.compare(ds["dataset_id"], 0, 1, timeout=30)
    with pytest.raises(Conflict):
        cliffs.compare(ds["dataset_id"], 1, 2, timeout=30)
    same = cliffs.compare(ds["dataset_id"], 1, 0, timeout=30)  # the same pair joins the first
    assert same["id"] == first["id"]
    cliffs.cancel(first["id"])
    cliffs.shutdown()


def test_the_job_routes_exist(tmp_path, tool):
    svc, _, cliffs = build(tmp_path, tool)
    ds = resolve(svc)
    api = Api(svc)
    for route in (
        ("POST", "/api/dataset/cliffs/compare"),
        ("GET", "/api/dataset/cliffs/compare"),
        ("POST", "/api/dataset/cliffs/compare/cancel"),
        ("GET", "/api/dataset/cliffs/models"),
    ):
        assert route in api.routes
    out = api.routes[("POST", "/api/dataset/cliffs/compare")](
        ApiRequest(body={"dataset_id": ds["dataset_id"], "row_a": 0, "row_b": 1}, query={})
    )
    done = finished(cliffs, out)
    got = api.routes[("GET", "/api/dataset/cliffs/compare")](
        ApiRequest(body={}, query={"id": done["id"]})
    )
    assert got["state"] == "done"
    api.routes[("POST", "/api/dataset/cliffs/compare/cancel")]  # present
    assert SimilarityJobQuery.parse({"id": done["id"]}).job_id == done["id"]


# -- the model overlay (C5) -------------------------------------------------------------------

META = {
    "content_hash": "h" * 64,
    "target": {
        "column": "pki",
        "kind": "regression",
        "transform": "identity",
        "output_units": "pKi",
    },
}
HI = {"row_id": 0, "smiles": "A", "value": 9.0}
LO = {"row_id": 1, "smiles": "B", "value": 5.5}


def kept(values, *, units="pKi", column="pki", errors=None, key="pred_x"):
    return {
        "key": key,
        "experiment": {
            "id": "e" * 32,
            "name": "model",
            "target": {"column": column, "transform": "identity"},
        },
        "outputs": [{"key": "k", "name": "value", "units": units, "label": "model"}],
        "values": {str(r): {"k": v} for r, v in values.items()},
        "errors": errors or {},
    }


def read(sets, records=None):
    return overlay(META, sets, records or {}, {"high": HI, "low": LO})


def test_a_model_that_gets_the_pair_right_does_not_miss():
    (m,) = read([kept({0: 8.0, 1: 6.0})])  # predicted delta 2.0 of a measured 3.5
    assert m["comparable"] and m["misses"] is False
    assert m["measured_delta"] == 3.5 and m["predicted_delta"] == 2.0


def test_a_model_misses_with_the_wrong_sign_or_under_half_the_size():
    (wrong,) = read([kept({0: 6.0, 1: 8.0})])
    assert wrong["misses"] is True and "wrong sign" in wrong["misses_reason"]
    (small,) = read([kept({0: 7.0, 1: 6.0})])  # 1.0 < 3.5 / 2
    assert small["misses"] is True and "under half" in small["misses_reason"]
    assert "not the model's performance" in small["wording"]


def test_the_flag_needs_comparable_predictions():
    (units,) = read([kept({0: 8.0, 1: 6.0}, units="nM")])
    assert not units["comparable"] and units["misses"] is None and "nM" in units["reason"]
    (target,) = read([kept({0: 8.0, 1: 6.0}, column="other")])
    assert not target["comparable"] and target["misses"] is None
    (failed,) = read([kept({0: 8.0}, errors={"1": "bad input"})])
    assert not failed["comparable"] and "no prediction" in failed["reason"]
    assert failed["predictions"]["high"]["prediction"] == 8.0  # still shown, with its label


def test_the_training_data_statement_needs_provenance_and_never_says_held_out():
    (no_keys,) = read([kept({0: 8.0, 1: 6.0})], {"e" * 32: {"dataset_hash": "d" * 64}})
    td = no_keys["training_data"]
    assert not td["available"] and "canonical identity" in td["reason"]
    (gone,) = read([kept({0: 8.0, 1: 6.0})], {})
    assert not gone["training_data"]["available"]
    (has,) = read(
        [kept({0: 8.0, 1: 6.0})],
        {"e" * 32: {"dataset_hash": "d" * 64, "training_structure_keys": ["A"]}},
    )
    td = has["training_data"]
    assert td["available"] and td["found"] == [True, False]
    assert td["wording"] == [
        "found in the training data of this model",
        "not found in the training data of this model",
    ]
    for entry in (no_keys, gone, has):
        assert (
            "held out" not in json.dumps(entry).lower()
            and "held-out" not in json.dumps(entry).lower()
        )


def test_a_classifier_is_shown_with_its_classes_and_not_subtracted():
    k = {
        "key": "pred_c",
        "experiment": {"id": "c" * 32, "name": "cls", "target": {"column": "pki"}},
        "outputs": [
            {"key": "c", "name": "class", "label": "predicted class"},
            {"key": "p0", "name": "p0", "class": "active", "label": "P(active)"},
        ],
        "values": {"0": {"c": "active", "p0": 0.9}, "1": {"c": "inactive", "p0": 0.2}},
        "errors": {},
    }
    (m,) = read([k])
    assert m["kind"] == "classification" and not m["comparable"] and m["misses"] is None
    assert m["predictions"]["high"]["probabilities"] == [{"class": "active", "probability": 0.9}]


def test_models_for_a_pair_of_a_real_dataset(tmp_path, tool):
    svc, _, cliffs = build(tmp_path, tool)
    ds = resolve(svc)
    store = svc.datasets
    payload = kept({i: 8.0 if i == 0 else 6.0 for i in range(10)})
    payload.update(
        {
            "schema": PREDICTION_SCHEMA,
            "key": "pred_" + "0" * 32 + "_" + "1" * 12,
            "dataset": {"id": ds["dataset_id"], "hash": ds["content_hash"], "n_rows": 10},
            "experiment": {**payload["experiment"], "checksum": "c" * 64},
            "created_utc": "2026-01-01T00:00:00Z",
            "n_failed": 0,
        }
    )
    store.put_prediction(ds["dataset_id"], payload["key"], payload)
    got = svc.cliffs_models(
        CliffPairRequest.parse({"dataset_id": ds["dataset_id"], "row_a": 0, "row_b": 1})
    )
    assert got["available"] and len(got["models"]) == 1
    m = got["models"][0]
    assert m["comparable"] and m["measured_delta"] == pytest.approx(3.6)  # median of rows 0 and 6
    # A pair with a bound has no exact measurement to compare with.
    none = svc.cliffs_models(
        CliffPairRequest.parse({"dataset_id": ds["dataset_id"], "row_a": 0, "row_b": 3})
    )
    assert not none["available"] and "exact measurement" in none["reason"]
