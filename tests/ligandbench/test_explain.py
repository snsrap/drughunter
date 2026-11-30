"""Attribution: the accounting identity, bit-to-atom allocation, fragments and links."""

import math

import numpy as np
import pytest

pytest.importorskip("rdkit")
pytest.importorskip("xgboost")

from rdkit import Chem  # noqa: E402
from test_train_data import dataset  # noqa: E402

from ligandbench import explain as E  # noqa: E402
from ligandbench import model as M  # noqa: E402
from ligandbench import train as T  # noqa: E402
from ligandbench.errors import BadInput, Internal  # noqa: E402

KINDS = ("regression", "binary", "multiclass")


def trained(kind, tmp_path):
    meta, rows = dataset(kind)
    run = T.train(meta, rows, seed=1, production_strategy="scaffold", profile="tiny")
    M.save(tmp_path, run.booster, run.features)
    return M.load_model(tmp_path), run, rows


@pytest.mark.parametrize("kind", KINDS)
def test_the_accounting_identities_hold_for_every_class(tmp_path, kind):
    model, run, rows = trained(kind, tmp_path)
    for row in rows[:12]:
        ex = E.explain(model, row["smiles"], training_scaffolds=run.scaffolds)
        for c in ex["classes"]:
            total = (
                c["base"]
                + sum(a["contribution"] for a in c["atoms"])
                + sum(d["contribution"] for d in c["descriptors"])
                + c["absent"]["total"]
            )
            assert total == pytest.approx(c["raw_margin"], abs=c["tolerance"])
            raw = c["base"] + sum(t["contribution"] for t in c["raw_feature_terms"])
            assert raw == pytest.approx(c["raw_margin"], abs=c["tolerance"])
        expected = model.predict([(0, row["smiles"])])[0]
        if kind == "regression":
            assert ex["prediction"] == pytest.approx(expected["value"], abs=1e-4)
            assert ex["link"] == "identity"
        elif kind == "binary":
            p = expected["probabilities"][model.target.positive_class]
            assert ex["prediction"]["probability"] == pytest.approx(p, abs=1e-5)
            assert ex["link"] == "sigmoid" and len(ex["classes"]) == 1
        else:
            for label, p in expected["probabilities"].items():
                assert ex["prediction"]["probabilities"][label] == pytest.approx(p, abs=1e-5)
            assert ex["link"] == "softmax" and len(ex["classes"]) == 3
            assert sum(ex["prediction"]["probabilities"].values()) == pytest.approx(1.0)


def test_fragments_are_a_disjoint_complete_partition_and_sum_to_the_atoms(tmp_path):
    model, run, rows = trained("regression", tmp_path)
    ex = E.explain(model, "CCCc1ccccc1C(=O)O.[Na+]")
    c = ex["classes"][0]
    ids = [a for f in c["fragments"] for a in f["atoms"]]
    assert sorted(ids) == list(range(ex["n_atoms"])) and len(ids) == len(set(ids))
    assert sum(f["total"] for f in c["fragments"]) == pytest.approx(c["atom_total"], abs=1e-6)
    assert c["fragments"][0]["kind"] == "scaffold"


def test_an_acyclic_molecule_is_partitioned_into_connected_components():
    p = E.fragment_partition(Chem.MolFromSmiles("CCO.CC"))
    assert p["embedding_policy"] == "no-scaffold-connected-components"
    assert [f["atoms"] for f in p["fragments"]] == [[0, 1, 2], [3, 4]]


def test_absent_bits_keep_their_value_and_get_no_atoms(tmp_path):
    model, run, rows = trained("regression", tmp_path)
    ex = E.explain(model, rows[0]["smiles"])
    absent = ex["classes"][0]["absent"]
    assert absent["terms"], "a tiny model has nonzero values on bits this molecule lacks"
    assert any(t["value"] != 0 for t in absent["terms"])
    mapped = {b["bit"] for b in ex["classes"][0]["bits"]}
    assert not mapped & {t["bit"] for t in absent["terms"]}


def test_allocation_splits_a_bit_among_occurrences_then_atoms():
    mol = Chem.MolFromSmiles("CC")  # one bit is set by both methyl carbons (radius 0)
    envs = E._bit_environments(mol)
    repeated = [b for b, o in envs.items() if len(o) == 2]
    assert repeated, "ethane's two carbons share a radius-0 bit"
    vector = np.zeros(2055, dtype=np.float32)
    for b in envs:
        vector[b] = 1
    values = {b: 1.0 for b in envs}
    atoms, bits, absent = E._allocate(mol, values, vector, envs)
    assert sum(atoms) == pytest.approx(len(envs)) and not absent
    flagged = {b["bit"]: b["flags"] for b in bits}
    assert flagged[repeated[0]] == ["repeated"]
    assert all(a > 0 for a in atoms)


def test_radius_zero_gives_the_whole_value_to_the_center():
    mol = Chem.MolFromSmiles("CO")
    atoms, signature = E._environment(mol, 1, 0)
    assert atoms == [1]


def test_a_collision_is_flagged_when_environments_differ():
    mol = Chem.MolFromSmiles("CCO")
    envs = {7: [(0, 0), (2, 0)]}  # two different atoms hashed to one bit
    vector = np.zeros(2055, dtype=np.float32)
    vector[7] = 1
    atoms, bits, _ = E._allocate(mol, {7: 4.0}, vector, envs)
    assert bits[0]["flags"] == ["collision"]
    assert atoms == [2.0, 0.0, 2.0]


def test_a_present_bit_without_an_environment_is_an_error():
    mol = Chem.MolFromSmiles("CC")
    vector = np.zeros(2055, dtype=np.float32)
    vector[9] = 1
    with pytest.raises(Internal):  # a fault of ours, not a bad request
        E._allocate(mol, {9: 1.0}, vector, {})


def test_equivalent_smiles_give_identical_explanations(tmp_path):
    model, run, rows = trained("regression", tmp_path)
    a = E.explain(model, "OC(=O)c1ccccc1CCC")
    b = E.explain(model, "CCCc1ccccc1C(O)=O")
    assert a["smiles"] == b["smiles"]
    assert a["classes"][0]["atoms"] == b["classes"][0]["atoms"]
    assert a["classes"][0]["fragments"] == b["classes"][0]["fragments"]


def test_scaffold_novelty_never_claims_an_applicability_domain():
    s = E.scaffold_status("CCc1ccccc1", {"scaffold_policy": "murcko-v1", "scaffolds": ["c1ccccc1"]})
    assert s["in_training"] is True and s["message"] is None and "not a validated" in s["note"]
    s = E.scaffold_status("CCC1CCCC1", {"scaffold_policy": "murcko-v1", "scaffolds": ["c1ccccc1"]})
    assert s["in_training"] is False and s["message"] == "scaffold not represented in training"
    assert E.scaffold_status("CC", None)["in_training"] is None


def test_a_bad_structure_is_refused(tmp_path):
    model, run, rows = trained("binary", tmp_path)
    with pytest.raises(BadInput):
        E.explain(model, "not a smiles")
    assert not math.isnan(E.explain(model, rows[0]["smiles"])["classes"][0]["base"])


def test_the_cli_explains_a_registered_run_and_reports_scaffold_novelty(tmp_path):
    from test_train_cli import make_dataset, run_cli, train

    directory, meta, rows = make_dataset(tmp_path)
    run, code, out, err = train(tmp_path, directory)
    assert code == 0, err
    where = tmp_path / "out"
    where.mkdir()
    code, answer, err = run_cli("explain", run, "CCCc1ccccc1", "--out", where)
    assert code == 0, err
    import json

    doc = json.loads((where / "explanation.json").read_text())
    assert doc["classes"][0]["atoms"] and doc["scaffold"]["in_training"] is True
    code, answer, err = run_cli("explain", run, "CCC1CCCCC1CC(=O)NC", "--out", where)
    assert code == 0, err
    doc = json.loads((where / "explanation.json").read_text())
    assert doc["scaffold"]["scaffold"] == "C1CCCCC1"
    code, answer, err = run_cli("explain", run, "nope", "--out", where)
    assert code == 2


def test_the_atom_map_is_a_zero_centred_blue_orange_scale_on_the_canonical_atoms(tmp_path):
    from ligandbench.depict import DIVERGING, attribution_color

    assert attribution_color(0.0, 1.0) == pytest.approx((0xF7 / 255,) * 3)
    blue, orange = attribution_color(-1.0, 1.0), attribution_color(1.0, 1.0)
    assert blue[2] > blue[0] and orange[0] > orange[2]  # blue lowers, orange raises
    assert DIVERGING["negative"] != DIVERGING["positive"]
    model, run, rows = trained("regression", tmp_path)
    a = E.explain(model, "OC(=O)c1ccccc1CCC")["classes"][0]
    b = E.explain(model, "CCCc1ccccc1C(O)=O")["classes"][0]
    assert a["svg"] == b["svg"] and a["svg"].startswith("<svg")  # same atoms, same picture
    assert a["atom_scale"]["midpoint"] == 0.0
    assert a["atom_scale"]["max_abs"] == pytest.approx(
        max(abs(t["contribution"]) for t in a["atoms"])
    )


def test_the_tolerance_grows_with_the_margin_so_a_large_target_is_not_refused():
    assert E.tolerance_for(0.3) == E.TOLERANCE
    assert E.tolerance_for(-5e4) == pytest.approx(E.TOLERANCE * 5e4)


def test_a_failed_invariant_is_exit_4_and_a_bad_structure_exit_2(tmp_path, monkeypatch):
    from ligandbench import cli

    def broken(*a, **k):
        raise E.ExplainInvariant("the contributions do not sum to the model margin")

    monkeypatch.setattr(cli, "_rdkit", lambda: None)
    monkeypatch.setattr(E, "explain", broken)
    monkeypatch.setattr("ligandbench.predict.check", lambda d: {})
    monkeypatch.setattr("ligandbench.model.load_model", lambda d: None)
    monkeypatch.setattr("ligandbench.train.require_xgboost", lambda: None)
    assert cli.main(["explain", str(tmp_path), "CC", "--out", str(tmp_path)]) == 4
