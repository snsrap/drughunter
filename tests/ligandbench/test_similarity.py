"""Similarity over a fingerprint set: neighbours, threshold pairs, replicates.

The Tanimoto values are worked out by hand from the bit sets, c / (a + b - c), not
taken from RDKit's output.
"""

import json
from fractions import Fraction

import pytest

pytest.importorskip("rdkit")

from rdkit import DataStructs  # noqa: E402

from ligandbench import similarity  # noqa: E402
from ligandbench.errors import BadInput  # noqa: E402
from ligandbench.resolve import resolve  # noqa: E402
from ligandbench.similarity import LIMITS, Set, neighbours, pairs, prepare  # noqa: E402


def fp_text(bits):
    v = DataStructs.ExplicitBitVect(2048)
    for b in bits:
        v.SetBit(b)
    return DataStructs.BitVectToFPSText(v)


def made(*bit_sets, keys=None):
    """A prepared set whose structure ``i`` (row id ``i``) has exactly ``bit_sets[i]`` on."""
    structures = [
        {
            "key": (keys or {}).get(i, "S%d" % i),
            "row_id": i,
            "row_ids": [i],
            "n_bits_on": len(bits),
            "fp": fp_text(bits),
            "activity": {"available": False, "reason": "test"},
        }
        for i, bits in enumerate(bit_sets)
    ]
    return Set(
        {
            "schema": similarity.SCHEMA,
            "settings": dict(similarity.SETTINGS),
            "structures": structures,
            "skipped": [],
        }
    )


# A = {1,2,3,4}  B = {3,4,5}  C = {1,2,3,4,5,6,7,8}  D = {9}
A, B, C, D = {1, 2, 3, 4}, {3, 4, 5}, set(range(1, 9)), {9}


def test_tanimoto_by_hand():
    s = made(A, B, C, D)
    sim = {(r["a"]["row_id"], r["b"]["row_id"]): r["similarity"] for r in pairs(s, 0.0)["pairs"]}
    assert sim[(0, 1)] == 2 / 5  # |A&B| = 2, |A|B| = 5
    assert sim[(0, 2)] == 4 / 8  # A is inside C: 4 / 8
    assert sim[(1, 2)] == 3 / 8  # B&C = {3,4,5}: 3 / (3 + 8 - 3)
    assert sim[(0, 3)] == 0 and sim[(1, 3)] == 0 and sim[(2, 3)] == 0


def test_a_pair_is_stored_once_and_the_score_is_symmetric():
    s = made(A, B, C, D)
    found = pairs(s, 0.0)
    assert found["total"] == 6 == len(found["pairs"])
    assert all(p["a"]["row_id"] < p["b"]["row_id"] for p in found["pairs"])
    ab = DataStructs.TanimotoSimilarity(s.fps[0], s.fps[1])
    ba = DataStructs.TanimotoSimilarity(s.fps[1], s.fps[0])
    assert ab == ba == 2 / 5


def test_the_threshold_includes_a_pair_exactly_at_it():
    s = made(A, B, C, D)
    assert [(p["a"]["row_id"], p["b"]["row_id"]) for p in pairs(s, 0.4)["pairs"]] == [
        (0, 2),
        (0, 1),
    ]
    assert pairs(s, 0.4000001)["total"] == 1


def test_neighbours_are_ranked_directional_and_exclude_self():
    s = made(A, B, C, D)
    out = neighbours(s, [0, 1, 3], k=2)["results"]
    assert [(n["row_id"], n["similarity"]) for n in out[0]["neighbours"]] == [(2, 0.5), (1, 0.4)]
    assert [(n["row_id"], n["similarity"]) for n in out[1]["neighbours"]] == [(0, 0.4), (2, 3 / 8)]
    assert all(n["row_id"] != e["row_id"] for e in out for n in e["neighbours"])
    # D shares nothing with anyone: its nearest neighbour is still kept, at 0.
    assert out[2]["nearest"]["similarity"] == 0 and len(out[2]["neighbours"]) == 2


def test_a_neighbour_list_is_at_most_k_and_does_not_merge_incoming_edges():
    # 0-1 score 4/5, 0-2 4/7, 1-2 4/6: row 2's nearest is row 1, but row 1's is row 0.
    s = made({1, 2, 3, 4, 5}, {1, 2, 3, 4}, {1, 2, 3, 4, 20, 21})
    one = neighbours(s, [0, 1, 2], k=1)["results"]
    assert [e["nearest"]["row_id"] for e in one] == [1, 0, 1]
    assert all(len(e["neighbours"]) == 1 for e in one)
    only_one = neighbours(s, [1], k=1)["results"][0]
    assert [n["row_id"] for n in only_one["neighbours"]] == [0]  # not 2, though 2 lists it


def test_ties_are_broken_by_row_id():
    s = made({1, 2}, {1, 3}, {1, 4}, {1, 5})  # all three others score 1/3 against row 0
    assert [n["row_id"] for n in neighbours(s, [0], k=3)["results"][0]["neighbours"]] == [1, 2, 3]
    assert [n["row_id"] for n in neighbours(s, [0], k=2)["results"][0]["neighbours"]] == [1, 2]
    got = [(p["a"]["row_id"], p["b"]["row_id"]) for p in pairs(s, 0.3)["pairs"]]
    assert got == sorted(got)


def test_a_molecule_with_no_other_structure_has_an_explicit_empty_state():
    only = made(A)
    e = neighbours(only, [0])["results"][0]
    assert (
        e["nearest"] is None
        and e["neighbours"] == []
        and "no other valid structure" in e["empty_reason"]
    )
    assert pairs(only, 0.0)["total"] == 0


def test_a_pair_outside_both_top_k_is_still_a_threshold_pair():
    # a = {0..9}, b = {0..4, 100..104}: 5 / 15 = 1/3. Each has 10 decoys scoring 9/11, so
    # the other is far outside its top-10 (default k).
    a, b = set(range(10)), set(range(5)) | set(range(100, 105))
    decoys_a = [set(range(9)) | {200 + i} for i in range(10)]
    decoys_b = [(b - {4}) | {300 + i} for i in range(10)]
    s = made(a, b, *decoys_a, *decoys_b)
    top = neighbours(s, [0, 1])["results"]
    assert len(top[0]["neighbours"]) == len(top[1]["neighbours"]) == similarity.DEFAULT_K
    assert 1 not in [n["row_id"] for n in top[0]["neighbours"]]
    assert 0 not in [n["row_id"] for n in top[1]["neighbours"]]
    found = pairs(s, 0.3)
    assert (0, 1) in [(p["a"]["row_id"], p["b"]["row_id"]) for p in found["pairs"]]
    assert next(p for p in found["pairs"] if p["a"]["row_id"] == 0 and p["b"]["row_id"] == 1)[
        "similarity"
    ] == pytest.approx(1 / 3)


def reference(bit_sets, t):
    out = {}
    for i in range(len(bit_sets)):
        for j in range(i + 1, len(bit_sets)):
            sim = Fraction(len(bit_sets[i] & bit_sets[j]), len(bit_sets[i] | bit_sets[j]))
            if sim >= Fraction(t).limit_denominator(1000):
                out[(i, j)] = float(sim)
    return out


def test_the_pair_query_agrees_with_a_brute_force_count():
    bit_sets = [set(range(i % 7, i % 7 + 3 + i % 4)) | {40 + i % 5} for i in range(40)]
    s = made(*bit_sets)
    for t in (0.2, 0.5, 0.75):
        want = reference(bit_sets, t)
        got = pairs(s, t, max_results=LIMITS["max_results"])
        assert got["total"] == len(want) and not got["incomplete"] and not got["truncated"]
        assert {(p["a"]["row_id"], p["b"]["row_id"]): p["similarity"] for p in got["pairs"]} == want


def test_limits_apply_after_ranking_and_the_total_is_reported():
    s = made({1, 2, 3, 4}, {1, 2, 3, 4}, {1, 2, 3, 5}, {1, 2, 6, 7}, {8})
    found = pairs(s, 0.0, max_results=2)
    assert found["total"] == 10 and found["returned"] == 2 and found["truncated"]
    sims = [p["similarity"] for p in found["pairs"]]
    assert sims == [1.0, 3 / 5]  # the two best, not the first two found
    assert (found["pairs"][0]["a"]["row_id"], found["pairs"][0]["b"]["row_id"]) == (0, 1)


def test_a_work_limit_says_incomplete_with_the_part_examined():
    s = made(*[{i, i + 1} for i in range(10)])  # 45 pairs
    found = pairs(s, 0.0, work_limit=20)
    assert found["incomplete"] and "at_least" in found["total_is"]
    assert found["examined"] == {
        "structures_searched": 2,  # 9 + 8 comparisons; a third would make 24 > 20
        "pairs_examined": 17,
        "pairs_total": 45,
        "work_limit": 20,
    }
    assert found["total"] == 17
    whole = pairs(s, 0.0)
    assert not whole["incomplete"] and whole["total"] == 45 and whole["total_is"] == "exact"


def test_the_work_limit_never_exceeds_the_declared_one(monkeypatch):
    monkeypatch.setitem(LIMITS, "pair_work", 5)
    s = made(*[{i} for i in range(6)])
    assert pairs(s, 0.0, work_limit=10**9)["examined"]["work_limit"] == 5


def test_above_the_size_limit_the_pairwise_queries_refuse(monkeypatch):
    monkeypatch.setitem(LIMITS, "max_structures", 3)
    s = made(A, B, C, D)
    with pytest.raises(BadInput, match="above the 3"):
        pairs(s, 0.5)
    with pytest.raises(BadInput):
        neighbours(s, [0])


@pytest.mark.parametrize("t", [-0.1, 1.1, "0.5", True, None])
def test_a_threshold_outside_zero_to_one_is_refused(t):
    with pytest.raises(BadInput):
        pairs(made(A, B), t)


@pytest.mark.parametrize("k", [0, 101, 2.5, "3", True])
def test_k_must_be_a_whole_number_in_range(k):
    with pytest.raises(BadInput):
        neighbours(made(A, B), [0], k=k)


def test_similarity_one_between_different_structures_is_not_a_duplicate():
    s = made({1, 2, 3}, {1, 2, 3}, {7}, keys={0: "CCO", 1: "OCC-different"})
    found = pairs(s, 1.0)
    assert found["total"] == 1
    assert found["pairs"][0]["identity"] == "indistinguishable_by_ecfp4"
    near = neighbours(s, [0])["results"][0]["nearest"]
    assert near["similarity"] == 1.0 and near["identity"] == "indistinguishable_by_ecfp4"
    # Equal canonical keys are the same structure and are never reported as a pair.
    assert similarity._identity({"key": "X"}, {"key": "X"}, 1.0) == "same_structure"
    assert similarity._identity({"key": "X"}, {"key": "Y"}, 0.99) is None


def test_an_unknown_row_is_refused_and_a_structureless_one_has_its_reason():
    s = made(A, B)
    s.skipped[9] = "not a valid SMILES"
    with pytest.raises(BadInput, match="no row 5"):
        neighbours(s, [5])
    e = neighbours(s, [9])["results"][0]
    assert e["status"] == "no_structure" and e["reason"] == "not a valid SMILES"


# -- from a real dataset -------------------------------------------------------------

CFG = {
    "structure_column": "smiles",
    "target": {
        "column": "y",
        "kind": "regression",
        "qualifier_column": "qual",
        "transform": "identity",
        "source_units": "nM",
    },
}
CSV = (
    b"smiles,y,qual,assay\n"
    b"CCO,1,,A\n"
    b"OCC,3,,A\n"  # the same molecule as row 0, written differently: a replicate in A
    b"CCO,9,,B\n"  # and in another assay: not aggregated with row 0
    b"CCO,5,>,A\n"  # a bound: counted, never averaged
    b"c1ccccc1,2,,\n"  # a blank assay
    b"not a smiles,4,,A\n"
    b"CCN,7,,A\n"
)


def dataset(assay):
    cfg = dict(CFG)
    if assay is not None:
        cfg["assay"] = assay
    return resolve(CSV, cfg)


def test_replicates_in_one_assay_are_one_compound_with_provenance():
    meta, rows = dataset({"kind": "column", "column": "assay"})
    prepared = prepare(meta, rows)
    assert prepared["n_rows"] == 7 and prepared["n_structures"] == 3  # CCO, benzene, CCN
    assert prepared["n_replicated_structures"] == 1
    assert prepared["skipped"] == [{"row_id": 5, "reason": "not a valid SMILES"}]
    ethanol = prepared["structures"][0]
    assert ethanol["row_ids"] == [0, 1, 2, 3]
    by_assay = {a["assay"]: a for a in ethanol["activity"]["assays"]}
    assert by_assay["A"]["n"] == 2 and by_assay["A"]["median"] == 2.0  # median of 1 and 3
    assert by_assay["A"]["spread"] == {"min": 1.0, "max": 3.0}
    assert by_assay["A"]["row_ids"] == [0, 1, 3] and by_assay["A"]["exact_row_ids"] == [0, 1]
    assert by_assay["A"]["n_censored"] == 1
    assert by_assay["B"]["n"] == 1 and by_assay["B"]["median"] == 9.0
    benzene = prepared["structures"][1]
    assert benzene["activity"]["assays"] == [] and benzene["activity"]["unassigned_row_ids"] == [4]
    assert prepared["n_blank_assay_rows"] == 1


def test_a_single_assay_pools_every_row_of_a_structure():
    meta, rows = dataset({"kind": "single"})
    ethanol = prepare(meta, rows)["structures"][0]["activity"]
    (only,) = ethanol["assays"]
    assert only["assay"] is None and only["n"] == 3 and only["median"] == 3.0


def test_an_undeclared_assay_aggregates_nothing_and_says_why():
    meta, rows = dataset(None)
    prepared = prepare(meta, rows)
    assert prepared["assay"]["kind"] == "undeclared" and prepared["n_blank_assay_rows"] is None
    act = prepared["structures"][0]["activity"]
    assert act["available"] is False and "undeclared" in act["reason"]
    assert prepared["n_structures"] == 3  # structural eligibility does not depend on the assay


def test_the_set_records_its_settings_versions_and_dataset():
    meta, rows = dataset({"kind": "single"})
    p = prepare(meta, rows)
    assert p["settings"]["radius"] == 2 and p["settings"]["n_bits"] == 2048
    assert p["settings"]["fingerprint"] == "ECFP4" and not p["settings"]["counts"]
    assert p["rdkit"] and p["version"] == similarity.SIMILARITY_VERSION
    assert p["dataset_hash"] == meta["content_hash"] and p["assay"]["kind"] == "single"
    assert json.loads(json.dumps(p)) == p


def test_the_morgan_fingerprint_is_a_binary_radius_two_2048_bit_vector():
    from rdkit import Chem
    from rdkit.Chem import AllChem

    meta, rows = dataset({"kind": "single"})
    p = prepare(meta, rows)
    got = DataStructs.CreateFromFPSText(p["structures"][2]["fp"])  # CCN
    want = AllChem.GetMorganFingerprintAsBitVect(Chem.MolFromSmiles("CCN"), 2, nBits=2048)
    assert got.GetNumBits() == 2048 and list(got.GetOnBits()) == list(want.GetOnBits())


def test_real_molecules_agree_with_their_set_arithmetic():
    meta, rows = resolve(
        b"smiles,y\nCCO,1\nCCCO,2\nc1ccccc1,3\nCCN,4\n",
        {
            "structure_column": "smiles",
            "target": {
                "column": "y",
                "kind": "regression",
                "qualifier_column": None,
                "transform": "identity",
                "source_units": "",
            },
        },
    )
    s = Set(prepare(meta, rows))
    bits = [set(fp.GetOnBits()) for fp in s.fps]
    for p in pairs(s, 0.0)["pairs"]:
        i, j = p["a"]["row_id"], p["b"]["row_id"]
        assert p["similarity"] == pytest.approx(len(bits[i] & bits[j]) / len(bits[i] | bits[j]))
