"""The fingerprint cliff definition (contracts C1-C3, C7), on sets built by hand.

Fingerprints are given as bit sets, so every similarity is worked out by hand,
c / (a + b - c); the activity is written into each structure as ``prepare`` would.
"""

import json
import subprocess
import sys

import pytest

pytest.importorskip("rdkit")

from rdkit import DataStructs  # noqa: E402

from ligandbench import cliff_definition as cd  # noqa: E402
from ligandbench import similarity  # noqa: E402
from ligandbench.resolve import resolve  # noqa: E402
from ligandbench.similarity import Set, pairs, prepare  # noqa: E402

PKI = {"column": "pKi", "kind": "regression", "transform": "identity", "output_units": "pKi"}


def fp_text(bits):
    v = DataStructs.ExplicitBitVect(2048)
    for b in bits:
        v.SetBit(b)
    return DataStructs.BitVectToFPSText(v)


def act(value, *, assay=None, units="pKi", censored=False, name_rows=None):
    """One structure's activity as ``prepare`` aggregates it, in one assay."""
    entry = {
        "assay": assay,
        "n": 0 if censored else 1,
        "n_censored": 1 if censored else 0,
        "row_ids": [],
        "exact_row_ids": [],
        "median": None if censored else value,
        "spread": None if censored else {"min": value, "max": value},
    }
    return {"available": True, "units": units, "assays": [entry], "unassigned_row_ids": []}


def blank():
    return {"available": True, "units": "pKi", "assays": [], "unassigned_row_ids": [0]}


def prepared(structures, assay=None):
    """``structures``: ``(bits, activity)`` or ``(bits, activity, key)``, row id = position."""
    out = []
    for i, st in enumerate(structures):
        bits, activity = st[0], st[1]
        out.append(
            {
                "key": st[2] if len(st) > 2 else "S%d" % i,
                "row_id": i,
                "row_ids": [i],
                "n_bits_on": len(bits),
                "fp": fp_text(bits),
                "activity": activity,
            }
        )
    return {
        "schema": similarity.SCHEMA,
        "settings": dict(similarity.SETTINGS),
        "assay": assay or {"kind": "single", "column": None, "n_blank": None},
        "structures": out,
        "skipped": [],
    }


def run(data, t=0.55, **kw):
    found = pairs(Set(data), t, max_results=similarity.LIMITS["max_results"])
    return cd.assess(data, found, {"target": PKI}, min_similarity=t, **kw)


A = set(range(1, 11))  # |A| = 10
B = set(range(1, 10))  # A minus bit 10: A/B = 9/10
C = A | {11}  # A/C = 10/11, B/C = 9/11
CENSORED = A | {12}  # 10/11 with A
OTHER_ASSAY = A | {13}


def test_sali_is_delta_over_one_minus_similarity_and_undefined_at_one():
    assert cd.sali(3.0, 0.9) == pytest.approx(30.0)
    assert cd.sali(-3.0, 0.5) == pytest.approx(6.0)  # the sign does not matter
    with pytest.raises(ValueError):
        cd.sali(1.0, 1.0)


def test_a_known_cliff_a_non_cliff_and_the_ranking():
    data = prepared([(A, act(8.5)), (B, act(5.5)), (C, act(8.4))])
    out = run(data)
    assert out["status"] == "ready" and out["units"] == "pKi"
    got = {(c["low"]["row_id"], c["high"]["row_id"]): c for c in out["cliffs"]}
    # A-B: delta 3.0 at 0.9; B-C: delta 2.9 at 9/11; A-C: delta 0.1, not a cliff.
    assert set(got) == {(1, 0), (1, 2)}
    assert got[(1, 0)]["delta"] == pytest.approx(3.0)
    assert got[(1, 0)]["sali"] == pytest.approx(30.0)
    assert got[(1, 2)]["sali"] == pytest.approx(2.9 / (1 - 9 / 11))
    assert [(c["low"]["row_id"], c["high"]["row_id"]) for c in out["cliffs"]] == [(1, 0), (1, 2)]
    assert out["counts"]["not_a_cliff"] == 1 and out["counts"]["cliffs"] == 2
    assert out["thresholds"]["min_similarity"] == 0.55 and out["thresholds"]["min_delta"] == 2.0
    assert out["definition"]["similarity"] == "Tanimoto, ECFP4"


def test_a_cliff_outside_both_top_k_lists_is_listed():
    # a and b score 1/3 and are each other's 11th neighbour at best; ten decoys each beat it.
    a, b = set(range(10)), set(range(5)) | set(range(100, 105))
    decoys_a = [set(range(9)) | {200 + i} for i in range(10)]
    decoys_b = [(b - {4}) | {300 + i} for i in range(10)]
    s = [(a, act(9.0)), (b, act(5.0))]
    s += [(d, act(8.9)) for d in decoys_a] + [(d, act(5.1)) for d in decoys_b]
    data = prepared(s)
    top = similarity.neighbours(Set(data), [0, 1])["results"]
    assert 1 not in [n["row_id"] for n in top[0]["neighbours"]]
    assert 0 not in [n["row_id"] for n in top[1]["neighbours"]]
    out = run(data, t=0.3, min_delta=2.0)
    assert (1, 0) in [(c["low"]["row_id"], c["high"]["row_id"]) for c in out["cliffs"]]


def test_the_display_limit_applies_after_ranking_and_the_total_is_kept():
    # Row 0 is a base; rows 1..4 each differ from it by a growing amount, at one similarity.
    base = set(range(1, 11))
    data = prepared(
        [(base, act(9.0))]
        + [((base - {i}) | {50 + i}, act(9.0 - 1.0 - i)) for i in range(1, 5)]  # sim 9/11 each
    )
    out = run(data, t=0.8, limit=2)
    assert out["counts"]["cliffs"] == 4 and out["shown"] == 2 and len(out["cliffs"]) == 2
    deltas = [c["delta"] for c in out["cliffs"]]
    assert deltas == sorted(deltas, reverse=True) and deltas[0] == pytest.approx(5.0)


def test_a_truncated_or_incomplete_query_is_labelled():
    data = prepared([(A, act(8.5)), (B, act(5.5)), (C, act(8.4))])
    found = pairs(Set(data), 0.0, max_results=1)
    out = cd.assess(data, found, {"target": PKI}, min_similarity=0.0)
    assert out["candidates"]["truncated"] and not out["candidates"]["complete"]
    assert out["candidates"]["total_qualifying"] == 3 and out["candidates"]["examined"] == 1
    inc = pairs(Set(data), 0.0, work_limit=2)
    out = cd.assess(data, inc, {"target": PKI}, min_similarity=0.0)
    assert out["candidates"]["incomplete"]


def test_censored_cross_assay_blank_assay_and_cross_unit_pairs_never_appear():
    col = {"kind": "column", "column": "assay", "n_blank": 1}
    data = prepared(
        [
            (A, act(8.5, assay="X")),
            (B, act(5.5, assay="X")),  # a cliff with A
            (CENSORED, act(None, assay="X", censored=True)),
            (OTHER_ASSAY, act(3.0, assay="Y")),
            (A | {14}, blank()),
            (A | {15}, act(2.0, assay="X", units="pIC50")),
        ],
        assay=col,
    )
    out = run(data, t=0.5)
    listed = {(c["low"]["row_id"], c["high"]["row_id"]) for c in out["cliffs"]}
    assert listed == {(1, 0)}
    ex = out["counts"]["excluded"]
    assert ex["censored"] == 2  # row 2 with rows 0 and 1
    assert ex["different_assay"] >= 2 and ex["blank_assay"] >= 1 and ex["different_units"] >= 1
    assert out["counts"]["excluded_total"] == sum(ex.values())
    assert set(out["reasons"]) == set(ex)
    assert all(
        2 not in (e["low"]["row_id"], e["high"]["row_id"])
        for e in out["cliffs"] + out["indistinguishable"]
    )


def test_similarity_one_pairs_are_split_by_canonical_identity():
    # Rows 0 and 1 have the same bits but are different structures; row 2 is another structure.
    data = prepared([(A, act(8.5), "CCO"), (A, act(5.0), "OCC-different"), (B, act(8.4))])
    # Replicates of row 3 (same canonical key, two rows) are one structure with several row_ids.
    data["structures"][2]["row_ids"] = [2, 7]
    out = run(data, t=0.8)
    assert out["counts"]["indistinguishable"] == 1
    ind = out["indistinguishable"][0]
    assert ind["delta"] == pytest.approx(3.5) and "sali" not in ind
    assert ind["identity"] == "indistinguishable_by_ecfp4"
    assert all("sali" in c for c in out["cliffs"])
    assert out["same_structure"]["replicated"][0]["row_ids"] == [2, 7]
    assert out["counts"]["replicated_structures"] == 1
    # A pair the query calls the same structure is excluded, never ranked.
    fake = {
        "pairs": [
            {
                "a": {"row_id": 0},
                "b": {"row_id": 1},
                "similarity": 1.0,
                "identity": "same_structure",
            }
        ]
    }
    again = cd.assess(data, fake, {"target": PKI}, min_similarity=0.8)
    assert (
        again["counts"]["same_structure"] == 1
        and not again["cliffs"]
        and not again["indistinguishable"]
    )


def test_indistinguishable_pairs_rank_by_delta_without_a_sali():
    data = prepared([(A, act(9.0)), (A, act(7.0)), (A, act(4.0))])
    out = run(data, t=0.9)
    assert [round(e["delta"], 6) for e in out["indistinguishable"]] == [5.0, 3.0, 2.0]
    assert out["cliffs"] == []


def test_undeclared_assay_and_no_target_show_a_reason_not_pairs():
    data = prepared([(A, act(8.5)), (B, act(5.5))], assay={"kind": "undeclared", "column": None})
    out = cd.assess(data, None, {"target": PKI})
    assert out["status"] == "assay_undeclared" and "undeclared" in out["reason"]
    out = cd.assess(prepared([(A, act(1))]), None, {"target": None})
    assert out["status"] == "no_target" and out["reason"]


def test_without_pairs_the_answer_is_a_refusal_or_a_request_for_them():
    assert (
        cd.assess(None, None, {"target": PKI, "assay": {"kind": "single"}})["status"]
        == "needs_pairs"
    )
    undeclared = cd.assess(None, None, {"target": PKI})
    assert (
        undeclared["status"] == "assay_undeclared" and undeclared["assay"]["kind"] == "undeclared"
    )


def test_the_default_difference_exists_only_for_a_pactivity_scale():
    assert cd.default_thresholds(PKI).min_delta == 2.0
    assert (
        cd.default_thresholds(
            {"kind": "regression", "transform": "pki", "output_units": "pKi"}
        ).min_delta
        == 2.0
    )
    assert (
        cd.default_thresholds(
            {"kind": "regression", "transform": "identity", "output_units": "nM"}
        ).min_delta
        is None
    )
    nm = {"kind": "regression", "transform": "identity", "output_units": "nM", "column": "IC50"}
    out = cd.assess(prepared([(A, act(1))]), {"pairs": []}, {"target": nm})
    assert out["status"] == "needs_threshold"
    ok = cd.assess(prepared([(A, act(1))]), {"pairs": []}, {"target": nm}, min_delta=100.0)
    assert ok["status"] == "ready" and ok["thresholds"]["min_delta"] == 100.0


def test_classification_lists_label_flips_not_deltas():
    cls = {"column": "class", "kind": "classification"}
    data = prepared([(A, act(0)), (B, act(0)), (C, act(0)), (A | {12}, act(0))])
    rows = [
        {"row_id": 0, "target": "active", "assay": None},
        {"row_id": 1, "target": "inactive", "assay": None},
        {"row_id": 2, "target": "active", "assay": None},
        {"row_id": 3, "target": "active", "assay": None},
    ]
    found = pairs(Set(data), 0.8, max_results=100)
    out = cd.assess(data, found, {"target": cls}, rows=rows, min_similarity=0.8)
    assert out["status"] == "ready_labels"
    assert all("delta" not in c and "sali" not in c for c in out["cliffs"])
    flips = {(c["a"]["row_id"], c["b"]["row_id"]) for c in out["cliffs"]}
    # 0-1 at 0.9, then 1-2 and 1-3 at 9/11 = 0.818: the only pairs that differ in label.
    assert flips == {(0, 1), (1, 2), (1, 3)}
    assert out["cliffs"][0]["similarity"] == pytest.approx(0.9)  # ranked by similarity


def test_the_defaults_and_definition_are_recorded_with_the_result():
    out = run(prepared([(A, act(8.5)), (B, act(5.5))]))
    assert out["definition"]["version"] == cd.CLIFF_VERSION
    assert out["thresholds"]["min_similarity_default"] == cd.DEFAULT_MIN_SIMILARITY
    assert out["settings"]["fingerprint"] == "ECFP4"
    json.dumps(out, allow_nan=False)  # plain JSON


def test_the_module_needs_no_rdkit():
    code = (
        "import sys; sys.modules['rdkit'] = None; "
        "import ligandbench.cliff_definition as c; print(c.sali(2, 0.5))"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.returncode == 0 and done.stdout.strip() == "4.0", done.stderr


# -- from a real dataset, through the command line ---------------------------------------

CSV = (
    b"smiles,pki,qual,assay\n"
    b"CCOc1ccccc1C(=O)N,8.5,,A\n"
    b"CCNc1ccccc1C(=O)N,5.5,,A\n"  # a cliff with row 0
    b"CCOc1ccccc1C(=O)N,8.9,,A\n"  # a replicate of row 0 in assay A: one compound
    b"CCSc1ccccc1C(=O)N,6.0,>,A\n"  # a bound: never subtracted
    b"CCOc1ccccc1C(=O)N,2.0,,B\n"  # row 0's structure in another assay
)
CFG = {
    "structure_column": "smiles",
    "target": {
        "column": "pki",
        "kind": "regression",
        "qualifier_column": "qual",
        "transform": "identity",
        "source_units": "pKi",
    },
    "assay": {"kind": "column", "column": "assay"},
}


def test_through_resolve_prepare_and_the_cli(tmp_path):

    meta, rows = resolve(CSV, CFG)
    ds = tmp_path / "ds"
    ds.mkdir()
    (ds / "dataset.json").write_text(json.dumps(meta))
    (ds / "rows.json").write_text(json.dumps({"rows": rows}))
    fps = prepare(meta, rows)
    (tmp_path / "fp.json").write_text(json.dumps(fps))
    found = pairs(Set(fps), 0.2)
    (tmp_path / "pairs.json").write_text(json.dumps(found))
    done = subprocess.run(
        [
            sys.executable,
            "-m",
            "ligandbench",
            "cliffs",
            str(ds),
            "--fingerprints",
            str(tmp_path / "fp.json"),
            "--pairs",
            str(tmp_path / "pairs.json"),
            "--min-similarity",
            "0.2",
        ],
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    out = json.loads(done.stdout)
    assert out["status"] == "ready" and out["assay"]["kind"] == "column"
    assert len(out["cliffs"]) == 1
    c = out["cliffs"][0]
    # Rows 0, 2 are one compound in A (median 8.7), against row 1 (5.5): delta 3.2.
    assert c["delta"] == pytest.approx(3.2) and c["assay"] == "A"
    assert c["high"]["n"] == 2 and c["high"]["row_ids"] == [0, 2]
    assert out["counts"]["excluded"].get("censored", 0) >= 1
