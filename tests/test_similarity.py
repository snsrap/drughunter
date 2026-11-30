"""The similarity service through the server, with the real ligandbench behind it:
the assay choice in the resolve request, fingerprints prepared once and kept, neighbour
lookups, threshold pairs as cached jobs, and the keys that say what a result is of.
"""

import json
import time
from pathlib import Path

import pytest

pytest.importorskip("rdkit")

from proteinviewer.assay import assay_configuration, assay_key  # noqa: E402
from proteinviewer.dataset import DatasetStore  # noqa: E402
from proteinviewer.errors import BadRequest, Conflict, NotFound  # noqa: E402
from proteinviewer.ligandbench import Ligandbench  # noqa: E402
from proteinviewer.schemas import (  # noqa: E402
    DatasetIdRequest,
    DatasetResolveRequest,
    DatasetUploadRequest,
    SimilarityJobQuery,
    SimilarityNeighboursRequest,
    SimilarityPairsRequest,
)
from proteinviewer.service import ViewerService  # noqa: E402
from proteinviewer.similarity import Similarity, fingerprint_key  # noqa: E402
from proteinviewer.web import Api, ApiRequest  # noqa: E402

CSV = (
    "smiles,y,assay\n"
    "CCO,1,A\n"
    "OCC,3,A\n"  # the same molecule as row 0, spelled differently
    "CCCO,2,A\n"
    "CCCCO,4,B\n"
    "c1ccccc1,5,\n"
    "c1ccccc1C,6,B\n"
    "not a smiles,7,A\n"
    "CCN,8,A\n"
)


@pytest.fixture(scope="module")
def tool():
    return Ligandbench()


def build(tmp_path, tool):
    store = DatasetStore(tmp_path / "data")
    sim = Similarity(tool, store, tmp_path / "work", concurrency=2, queue=4, timeout=120)
    svc = ViewerService(None, None, None, None, ligands=tool, datasets=store, similarity=sim)
    return svc, sim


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


def wait(sim, started, timeout=60):
    """The finished job (or the kept answer) for what a start returned."""
    if started["state"] == "done":
        return started
    end = time.time() + timeout
    while time.time() < end:
        info = sim.progress(started["id"])
        if info["state"] in ("done", "error", "cancelled"):
            return info
        time.sleep(0.05)
    raise AssertionError("the job did not finish: %s" % sim.progress(started["id"]))


# -- the resolve request -------------------------------------------------------------


def test_a_resolve_request_carries_an_assay_column(tmp_path, tool):
    svc, _ = build(tmp_path, tool)
    meta = resolve(svc, assay_column="assay")
    assert meta["assay"]["kind"] == "column" and meta["assay"]["column"] == "assay"
    assert meta["assay"]["n_blank"] == 1  # row 4
    assert svc.dataset_assay(meta["dataset_id"])["kind"] == "column"


def test_a_resolve_request_can_declare_one_assay(tmp_path, tool):
    svc, _ = build(tmp_path, tool)
    meta = resolve(svc, assay_single=True)
    assert meta["assay"] == {"kind": "single", "column": None, "n_blank": None}


def test_without_a_choice_the_dataset_is_undeclared(tmp_path, tool):
    svc, _ = build(tmp_path, tool)
    meta = resolve(svc)
    assert meta["assay"]["kind"] == "undeclared"


@pytest.mark.parametrize(
    "extra",
    [
        {"assay_column": "assay", "assay_single": True},
        {"assay_column": ""},
        {"assay_single": "yes"},
    ],
)
def test_a_contradictory_assay_choice_is_refused(extra):
    with pytest.raises(BadRequest):
        DatasetResolveRequest.parse(
            {
                "dataset_id": "ds-0123456789ab",
                "structure_column": "smiles",
                "target_column": None,
                **extra,
            }
        )


def test_an_assay_column_that_is_not_there_is_refused_with_the_columns(tmp_path, tool):
    svc, _ = build(tmp_path, tool)
    with pytest.raises(BadRequest, match="not in the file"):
        resolve(svc, assay_column="nope")


def test_a_dataset_resolved_before_assays_loads_as_undeclared_and_is_not_rewritten(tmp_path, tool):
    svc, _ = build(tmp_path, tool)
    meta = resolve(svc)
    path = Path(svc.datasets.directory(meta["dataset_id"])) / "dataset.json"
    stored = json.loads(path.read_text())
    stored.pop("assay")  # what a dataset written before this change looks like
    path.write_text(json.dumps(stored))
    reopened, _ = build(tmp_path, tool)  # a restart
    view = reopened.dataset_status(DatasetIdRequest.parse({"dataset_id": meta["dataset_id"]}))
    assert view["assay"] == {"kind": "undeclared", "column": None, "n_blank": None}
    assert reopened.dataset_assay(meta["dataset_id"])["kind"] == "undeclared"
    assert "assay" not in json.loads(path.read_text())  # nothing migrated silently


def test_the_accessor_reads_the_three_states():
    assert assay_configuration({})["kind"] == "undeclared"
    assert assay_configuration({"assay": {"kind": "single"}})["kind"] == "single"
    col = assay_configuration({"assay": {"kind": "column", "column": "A", "n_blank": 3}})
    assert col == {"kind": "column", "column": "A", "n_blank": 3}
    assert assay_key({"assay": {"kind": "column", "column": "A", "n_blank": 3}}) == "column:A"
    assert assay_configuration({"assay": "garbage"})["kind"] == "undeclared"


# -- fingerprints, without any pairwise job ------------------------------------------


def test_fingerprints_are_prepared_kept_and_reused(tmp_path, tool):
    svc, sim = build(tmp_path, tool)
    ds = resolve(svc, assay_column="assay")["dataset_id"]
    assert (
        svc.similarity_status(DatasetIdRequest.parse({"dataset_id": ds}))["fingerprints"]["state"]
        == "absent"
    )
    started = svc.similarity_prepare(DatasetIdRequest.parse({"dataset_id": ds}))
    done = wait(sim, started)
    assert done["state"] == "done", done
    again = svc.similarity_prepare(DatasetIdRequest.parse({"dataset_id": ds}))
    assert again["state"] == "done" and again["cache"] == "hit"
    s = again["summary"]
    assert s["n_structures"] == 6 and s["n_rows"] == 8 and s["n_replicated_structures"] == 1
    assert s["n_skipped"] == 1 and s["skipped_examples"][0]["row_id"] == 6
    assert s["settings"]["fingerprint"] == "ECFP4" and s["rdkit"]
    assert s["assay"]["kind"] == "column" and s["n_blank_assay_rows"] == 1
    # a restart finds them on disk
    svc2, _ = build(tmp_path, tool)
    assert (
        svc2.similarity_status(DatasetIdRequest.parse({"dataset_id": ds}))["fingerprints"]["state"]
        == "ready"
    )


def test_neighbours_and_pairs_need_the_fingerprints_first(tmp_path, tool):
    svc, _ = build(tmp_path, tool)
    ds = resolve(svc)["dataset_id"]
    with pytest.raises(Conflict, match="not prepared"):
        svc.similarity_neighbours(
            SimilarityNeighboursRequest.parse({"dataset_id": ds, "row_id": 0})
        )
    with pytest.raises(Conflict, match="not prepared"):
        svc.similarity_pairs(SimilarityPairsRequest.parse({"dataset_id": ds, "threshold": 0.5}))


def prepared(tmp_path, tool, **choices):
    svc, sim = build(tmp_path, tool)
    ds = resolve(svc, **choices)["dataset_id"]
    assert (
        wait(sim, svc.similarity_prepare(DatasetIdRequest.parse({"dataset_id": ds})))["state"]
        == "done"
    )
    return svc, sim, ds


def test_the_cache_key_names_the_dataset_assay_settings_and_versions(tmp_path, tool):
    svc = build(tmp_path, tool)[0]
    versions = tool.similarity_versions()
    a = svc.datasets.get(resolve(svc, assay_column="assay")["dataset_id"])
    b = svc.datasets.get(resolve(svc, assay_single=True)["dataset_id"])
    c = svc.datasets.get(resolve(svc)["dataset_id"])
    keys = {fingerprint_key(m, versions) for m in (a, b, c)}
    assert len(keys) == 3
    # the same dataset with the assay configuration alone changed in the metadata
    flipped = {**a, "assay": {"kind": "single"}}
    assert fingerprint_key(flipped, versions) != fingerprint_key(a, versions)
    for name, value in (
        ("rdkit", "0"),
        ("similarity", "0"),
        ("ligandbench", "0"),
        ("settings", {}),
    ):
        assert fingerprint_key(a, {**versions, name: value}) != fingerprint_key(a, versions)


# -- neighbours ------------------------------------------------------------------------


def test_neighbours_are_the_rows_own_ranked_list(tmp_path, tool):
    svc, _, ds = prepared(tmp_path, tool)
    got = svc.similarity_neighbours(
        SimilarityNeighboursRequest.parse({"dataset_id": ds, "row_ids": [0, 1, 6, 4], "k": 2})
    )
    r = {e["row_id"]: e for e in got["results"]}
    assert r[0]["structure_row_id"] == 0 and r[0]["same_structure_row_ids"] == [1]
    assert r[1]["same_structure_row_ids"] == [0]
    assert r[0]["neighbours"] == r[1]["neighbours"]  # one structure, one list
    assert r[0]["nearest"]["row_id"] == 2  # ethanol's nearest is propanol
    assert len(r[0]["neighbours"]) == 2 and r[0]["nearest"] == r[0]["neighbours"][0]
    assert all(n["row_id"] != 0 and 1 not in n["row_ids"] for n in r[0]["neighbours"])
    assert r[6]["status"] == "no_structure" and r[6]["reason"] == "not a valid SMILES"
    assert [n["row_id"] for n in r[4]["neighbours"]][0] == 5  # benzene's nearest is toluene
    assert got["assay"]["kind"] == "undeclared" and got["key"]


def test_a_row_that_is_not_in_the_dataset_is_a_bad_request(tmp_path, tool):
    svc, _, ds = prepared(tmp_path, tool)
    with pytest.raises(BadRequest, match="no row 99"):
        svc.similarity_neighbours(
            SimilarityNeighboursRequest.parse({"dataset_id": ds, "row_id": 99})
        )


# -- threshold pairs ---------------------------------------------------------------------


def test_threshold_pairs_are_a_cached_job_keyed_by_the_threshold(tmp_path, tool):
    svc, sim, ds = prepared(tmp_path, tool, assay_single=True)
    ask = lambda t, **kw: svc.similarity_pairs(  # noqa: E731
        SimilarityPairsRequest.parse({"dataset_id": ds, "threshold": t, **kw})
    )
    first = wait(sim, ask(0.3))
    assert first["state"] == "done"
    result = first["result"]
    assert not result["incomplete"] and result["total"] == len(result["pairs"]) > 0
    assert all(p["similarity"] >= 0.3 for p in result["pairs"])
    sims = [p["similarity"] for p in result["pairs"]]
    assert sims == sorted(sims, reverse=True)
    assert result["assay"]["kind"] == "single" and result["threshold"] == 0.3
    hit = ask(0.3)
    assert hit["state"] == "done" and hit["cache"] == "hit" and hit["result"] == result
    # a lower threshold is a new query with its own answer; the old one is untouched
    lower = wait(sim, ask(0.1))
    assert lower["state"] == "done" and lower["result"]["key"] != result["key"]
    assert lower["result"]["total"] >= result["total"]
    # another result limit is another key too
    assert ask(0.3, max_results=1)["state"] != "done"


def test_a_result_limit_is_applied_after_ranking_and_the_total_is_kept(tmp_path, tool):
    svc, sim, ds = prepared(tmp_path, tool)
    full = wait(
        sim, svc.similarity_pairs(SimilarityPairsRequest.parse({"dataset_id": ds, "threshold": 0}))
    )
    cut = wait(
        sim,
        svc.similarity_pairs(
            SimilarityPairsRequest.parse({"dataset_id": ds, "threshold": 0, "max_results": 2})
        ),
    )
    assert cut["result"]["total"] == full["result"]["total"] == 15  # 6 structures, 15 pairs
    assert cut["result"]["truncated"] and cut["result"]["returned"] == 2
    assert cut["result"]["pairs"] == full["result"]["pairs"][:2]


def test_the_work_limit_is_reported_as_incomplete_by_the_command(tmp_path, tool):
    svc, sim, ds = prepared(tmp_path, tool)
    out = tool.similarity_outcome(
        "pairs", *_run(tool.start_pairs(str(_fp_path(svc, ds)), 0.0, 10, 5))
    )
    assert (
        out["incomplete"] and out["examined"]["pairs_examined"] == 5
    )  # one structure's 5; 4 more is 9
    assert out["examined"]["pairs_total"] == 15 and out["examined"]["structures_searched"] == 1


def _run(proc):
    stdout, stderr = proc.communicate(timeout=60)
    return proc.returncode, stdout, stderr


def _fp_path(svc, ds):
    (found,) = (Path(svc.datasets.directory(ds)) / "similarity").glob("*/fingerprints.json")
    return found


def test_above_the_size_limit_pairwise_queries_refuse_but_preparation_works(
    tmp_path, tool, monkeypatch
):
    svc, sim, ds = prepared(tmp_path, tool)
    info = tool.similarity_versions()
    monkeypatch.setattr(
        tool,
        "similarity_versions",
        lambda: {**info, "limits": {**info["limits"], "max_structures": 3}},
    )
    with pytest.raises(Conflict, match="above the 3"):
        svc.similarity_pairs(SimilarityPairsRequest.parse({"dataset_id": ds, "threshold": 0.5}))
    with pytest.raises(Conflict, match="above the 3"):
        svc.similarity_neighbours(
            SimilarityNeighboursRequest.parse({"dataset_id": ds, "row_id": 0})
        )
    # preparing again is still fine (it is a cache hit here, and a job for a new dataset)
    ds2 = resolve(svc, assay_single=True)["dataset_id"]
    assert (
        wait(sim, svc.similarity_prepare(DatasetIdRequest.parse({"dataset_id": ds2})))["state"]
        == "done"
    )


def test_a_job_can_be_cancelled(tmp_path, tool):
    svc, sim, ds = prepared(tmp_path, tool)

    class Slow(Ligandbench):
        def start_pairs(self, *a, **k):
            import subprocess
            import sys

            return subprocess.Popen(
                [sys.executable, "-c", "import time; time.sleep(60)"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                start_new_session=True,
            )

    slow = Slow()
    slow._info = tool._info
    sim.tool = slow
    started = svc.similarity_pairs(
        SimilarityPairsRequest.parse({"dataset_id": ds, "threshold": 0.9})
    )
    deadline = time.time() + 20
    while sim.progress(started["id"])["state"] != "running" and time.time() < deadline:
        time.sleep(0.02)
    time.sleep(0.2)
    sim.cancel(started["id"])
    assert wait(sim, started, 20)["state"] == "cancelled"
    # nothing was kept for it, so asking again is a new job, not a hit
    sim.tool = tool
    again = svc.similarity_pairs(SimilarityPairsRequest.parse({"dataset_id": ds, "threshold": 0.9}))
    assert again["state"] != "done"
    assert wait(sim, again)["state"] == "done"


def test_the_same_question_joins_the_job_already_running(tmp_path, tool):
    svc, sim, ds = prepared(tmp_path, tool)
    a = svc.similarity_pairs(SimilarityPairsRequest.parse({"dataset_id": ds, "threshold": 0.2}))
    b = svc.similarity_pairs(SimilarityPairsRequest.parse({"dataset_id": ds, "threshold": 0.2}))
    if a["state"] != "done" and b["state"] != "done":
        assert a["id"] == b["id"]
    wait(sim, a)


def test_unknown_jobs_and_datasets_are_not_found(tmp_path, tool):
    svc, sim = build(tmp_path, tool)
    with pytest.raises(NotFound):
        svc.similarity_job(SimilarityJobQuery.parse({"id": "nope"}))
    with pytest.raises(NotFound):
        svc.similarity_prepare(DatasetIdRequest.parse({"dataset_id": "ds-000000000000"}))


def test_the_routes_answer(tmp_path, tool):
    svc, sim, ds = prepared(tmp_path, tool)
    api = Api(svc)
    code, body = api.handle("GET", "/api/dataset/similarity", ApiRequest({"id": ds}, {}))
    assert code == 200 and body["fingerprints"]["state"] == "ready"
    code, body = api.handle(
        "POST",
        "/api/dataset/similarity/neighbours",
        ApiRequest({}, {"dataset_id": ds, "row_id": 0}),
    )
    assert code == 200 and body["results"][0]["row_id"] == 0
    code, body = api.handle(
        "POST", "/api/dataset/similarity/pairs", ApiRequest({}, {"dataset_id": ds, "threshold": 2})
    )
    assert code == 400
    code, body = api.handle(
        "POST", "/api/dataset/similarity/pairs", ApiRequest({}, {"dataset_id": ds})
    )
    assert code == 400
    code, body = api.handle("GET", "/api/dataset/similarity/job", ApiRequest({"id": "zz"}, {}))
    assert code == 404
