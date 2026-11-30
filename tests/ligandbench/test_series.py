"""Series: scaffold groups, per-series statistics and the R-group table (issue #34).

A hand-made dataset small enough to count: a benzene series, a naphthalene series, two
single-member scaffolds that fall into "other small groups", and acyclic molecules.
"""

import json
import statistics
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("rdkit")

import ligandbench.series as series  # noqa: E402
from ligandbench.errors import BadInput  # noqa: E402
from ligandbench.resolve import resolve  # noqa: E402
from ligandbench.series import (  # noqa: E402
    MAX_RGROUP_COMPOUNDS,
    SERIES_VERSION,
    build,
    rgroups,
    target_direction,
)
from ligandbench.summary import summarize  # noqa: E402

# name, smiles, ki, qualifier, assay
TABLE = [
    ("a", "Cc1ccccc1", "10", "", "A"),
    ("b", "Clc1ccccc1", "20", "", "A"),
    ("c", "Oc1ccc(C)cc1", "40", "", "A"),
    ("d", "c1ccccc1C(=O)N", "100", "", "A"),
    ("e", "OCc1ccccc1", "5", "<", "A"),  # a bound: counted, never averaged
    ("f", "Cc1ccc2ccccc2c1", "1", "", "A"),
    ("g", "Clc1ccc2ccccc2c1", "2", "", "A"),
    ("h", "Brc1ccc2ccccc2c1", "3", "", "A"),
    ("i", "c1ccncc1", "7", "", "A"),  # a scaffold of one compound
    ("j", "C1CCOC1", "8", "", "A"),  # another
    ("k", "CCO", "9", "", "A"),  # acyclic
    ("l", "CCCN", "11", "", "A"),  # acyclic
    ("m", "OCC", "12", "", "A"),  # CCO again: a replicate of k
    ("n", "not a molecule", "13", "", "A"),
]


def csv(table=TABLE):
    lines = ["name,smiles,ki,qual,assay"]
    lines += [",".join(r) for r in table]
    return "\n".join(lines).encode()


def config(transform="identity", assay=None, target="regression"):
    t = {
        "column": "ki",
        "kind": target,
        "qualifier_column": "qual" if target == "regression" else None,
    }
    if target == "regression":
        t.update(transform=transform, source_units="nM")
    else:
        t["positive_class"] = "hi"
    return {"structure_column": "smiles", "target": t, "assay": assay}


SINGLE = {"kind": "single"}


def read(table=TABLE, **kw):
    return resolve(csv(table), config(**kw))


def by_scaffold(result):
    return {g["scaffold"]: g for g in result["groups"]}


def test_groups_reconcile_with_the_dashboard_including_the_empty_scaffold():
    meta, rows = read(assay=SINGLE)
    s = summarize(meta, rows)["scaffolds"]
    out = build(meta, rows)
    r = out["reconcile"]
    for key in ("n_structures", "n_distinct", "largest_group_size", "acyclic_rows"):
        assert r[key] == s[key], key
    assert r["n_unscaffolded"] == s["n_unscaffolded"]
    # Every valid row is in exactly one of the groups, the container or the unscaffolded.
    listed = sum(g["n_rows"] for g in out["groups"])
    assert listed + out["other"]["n_rows"] + out["unscaffolded"]["n_rows"] == r["n_structures"]
    empty = by_scaffold(out)[""]
    assert empty["n_rows"] == s["acyclic_rows"] == 3
    assert empty["n_compounds"] == 2  # CCO and OCC are one compound (C3)
    assert empty["label"] == "no ring scaffold"
    assert empty["decomposable"] is False and "no core" in empty["decomposable_reason"]
    assert empty["is_series"] is False


def test_other_small_groups_is_a_container_without_statistics():
    meta, rows = read(assay=SINGLE)
    out = build(meta, rows)
    other = out["other"]
    assert other["is_series"] is False
    assert other["n_scaffolds"] == 2 and other["n_compounds"] == 2 and other["n_rows"] == 2
    assert "stats" not in other and "decomposable" not in other
    assert "not a chemical series" in other["note"]
    assert {g["scaffold"] for g in out["groups"]} == {"c1ccccc1", "c1ccc2ccccc2c1", ""}


def test_min_size_moves_a_scaffold_into_the_container():
    meta, rows = read(assay=SINGLE)
    out = build(meta, rows, min_size=4)
    assert [g["scaffold"] for g in out["groups"] if g["is_series"]] == ["c1ccccc1"]
    assert out["other"]["n_scaffolds"] == 3  # naphthalene (3 compounds) joined the two
    with pytest.raises(BadInput):
        build(meta, rows, min_size=1)


def test_statistics_are_comparable_exact_members_only():
    meta, rows = read(assay=SINGLE)
    g = by_scaffold(build(meta, rows))["c1ccccc1"]
    assert g["n_compounds"] == 5
    st = g["stats"]
    assert st["state"] == "regression" and st["units"] == "nM"
    (a,) = st["assays"]
    assert (a["n"], a["n_censored"], a["n_missing"]) == (4, 1, 0)
    assert (a["min"], a["max"], a["median"]) == (10.0, 100.0, 30.0)
    q = statistics.quantiles([10.0, 20.0, 40.0, 100.0], n=4, method="inclusive")
    assert (a["q1"], a["q3"]) == (q[0], q[2]) and a["iqr"] == q[2] - q[0]
    assert "best" not in a and st["direction"] is None  # no recorded direction


def test_best_compound_only_with_a_recorded_direction():
    meta, rows = read(assay=SINGLE, transform="pki")
    assert target_direction(meta)[0] == "higher"
    (a,) = by_scaffold(build(meta, rows))["c1ccc2ccccc2c1"]["stats"]["assays"]
    assert a["best"]["value"] == a["max"] and a["best"]["smiles"] == "Cc1ccc2ccccc2c1"
    meta, rows = read(assay=SINGLE)
    assert target_direction(meta)[0] is None


def test_replicates_are_one_compound_with_the_median():
    table = [*TABLE, ("o", "Cc1ccccc1", "30", "", "A")]  # a replicate of a
    meta, rows = resolve(csv(table), config(assay=SINGLE))
    g = by_scaffold(build(meta, rows))["c1ccccc1"]
    assert g["n_compounds"] == 5 and g["n_rows"] == 6
    (a,) = g["stats"]["assays"]
    assert a["n"] == 4 and a["median"] == statistics.median([20.0, 20.0, 40.0, 100.0])


def test_an_undeclared_assay_shows_counts_and_a_prompt_not_statistics():
    meta, rows = read()
    g = by_scaffold(build(meta, rows))["c1ccccc1"]
    assert g["n_compounds"] == 5
    assert g["stats"]["state"] == "assay_undeclared" and "declare" in g["stats"]["reason"]


def test_a_column_assay_gives_statistics_per_assay_and_counts_blanks():
    table = [(*r[:4], "A" if r[0] in "abf" else "B" if r[0] in "cd" else "") for r in TABLE]
    meta, rows = resolve(csv(table), config(assay={"kind": "column", "column": "assay"}))
    st = by_scaffold(build(meta, rows))["c1ccccc1"]["stats"]
    assert [(a["assay"], a["n"]) for a in st["assays"]] == [("A", 2), ("B", 2)]
    assert st["n_unassigned"] == 1  # e has a bound but no assay


def test_classification_gives_class_counts_and_no_mean():
    table = [(n, s, "hi" if i % 2 else "lo", "", "A") for i, (n, s, *_r) in enumerate(TABLE)]
    meta, rows = resolve(csv(table), config(assay=SINGLE, target="classification"))
    st = by_scaffold(build(meta, rows))["c1ccccc1"]["stats"]
    assert st["state"] == "classification"
    (a,) = st["assays"]
    assert sum(c["n"] for c in a["classes"]) == a["n"] == 5
    assert "median" not in a and "mean" not in a
    assert a["majority"] in ("hi", "lo") or a["majority_tie"]


def test_no_target_has_size_and_scaffold_only():
    meta, rows = resolve(csv(), {"structure_column": "smiles", "target": None})
    g = by_scaffold(build(meta, rows))["c1ccccc1"]
    assert g["stats"]["state"] == "no_target" and g["n_compounds"] == 5


def test_series_beyond_the_listing_limit_are_counted_not_dropped(monkeypatch):
    monkeypatch.setattr(series, "MAX_SERIES", 1)
    meta, rows = read(assay=SINGLE)
    out = series.build(meta, rows)
    assert out["omitted"]["n_series"] == 1 and out["omitted"]["n_compounds"] == 3
    assert "only the 1 largest" in out["omitted"]["reason"]


# -- the R-group table -------------------------------------------------------------------


def test_rgroups_decompose_a_hand_made_series():
    meta, rows = read(assay=SINGLE)
    t = rgroups(meta, rows, "c1ccccc1")
    assert t["n_compounds"] == t["n_attempted"] == 5 and not t["bounded"]
    cells = {r["smiles"]: r["cells"] for r in t["rows"]}
    assert set(cells) == {
        "Cc1ccccc1",
        "Clc1ccccc1",
        "Cc1ccc(O)cc1",
        "NC(=O)c1ccccc1",
        "OCc1ccccc1",
    }
    assert t["attachment_points"] == ["R1", "R2"]
    assert set(cells["Cc1ccc(O)cc1"].values()) == {"O[*:1]", "C[*:2]"}
    assert "H" in cells["Cc1ccccc1"].values()  # one attachment point is bare
    assert t["undecomposed"] == []
    assert "C[*:2]" in t["substituents"] and "Cl[*:2]" in t["substituents"]
    # the value column: exact median, and the bound is labelled, not averaged
    m = {r["smiles"]: r["measurement"] for r in t["rows"]}
    assert m["Cc1ccccc1"]["state"] == "exact" and m["Cc1ccccc1"]["value"] == 10.0
    assert m["OCc1ccccc1"]["state"] == "censored" and m["OCc1ccccc1"]["qualifier"] == "<"


def test_a_molecule_that_does_not_decompose_is_listed_with_its_reason(monkeypatch):
    meta, rows = read(assay=SINGLE)
    real = series._grouped

    def with_a_stray(rows):
        groups, failed, n = real(rows)
        stray = {"key": "CCO", "rows": [{"row_id": 99}], "row_id": 99}
        groups["c1ccccc1"] = [*groups["c1ccccc1"], stray]  # filed under a core it lacks
        return groups, failed, n

    monkeypatch.setattr(series, "_grouped", with_a_stray)
    t = series.rgroups(meta, rows, "c1ccccc1")
    assert [(u["smiles"], u["row_ids"]) for u in t["undecomposed"]] == [("CCO", [99])]
    assert "does not contain the series scaffold" in t["undecomposed"][0]["reason"]
    assert len(t["rows"]) == 5


def test_acyclic_molecules_cannot_be_decomposed():
    meta, rows = read(assay=SINGLE)
    with pytest.raises(BadInput, match="no ring scaffold"):
        rgroups(meta, rows, "")


def test_a_small_group_has_no_table():
    meta, rows = read(assay=SINGLE)
    with pytest.raises(BadInput, match="other small groups"):
        rgroups(meta, rows, "c1ccncc1")
    with pytest.raises(BadInput, match="no compound"):
        rgroups(meta, rows, "c1ccc2ccc3ccccc3c2c1")
    with pytest.raises(BadInput, match="at least 5"):
        rgroups(meta, rows, "c1ccc2ccccc2c1", min_size=5)


def test_rgroups_are_bounded_and_say_so(monkeypatch):
    monkeypatch.setattr(series, "MAX_RGROUP_COMPOUNDS", 3)
    meta, rows = read(assay=SINGLE)
    t = series.rgroups(meta, rows, "c1ccccc1")
    assert t["bounded"] and t["n_attempted"] == 3 and len(t["rows"]) <= 3
    assert "first 3 of 5" in t["bound_note"]
    assert MAX_RGROUP_COMPOUNDS == 300


def test_the_table_without_an_assay_or_target_has_no_measurement():
    meta, rows = read()
    t = rgroups(meta, rows, "c1ccccc1")
    assert t["state"] == "assay_undeclared" and t["rows"][0]["measurement"] is None
    meta, rows = resolve(csv(), {"structure_column": "smiles", "target": None})
    assert rgroups(meta, rows, "c1ccccc1")["state"] == "no_target"


def test_the_cli_commands_print_json(tmp_path):
    meta, rows = read(assay=SINGLE)
    (tmp_path / "dataset.json").write_text(json.dumps(meta))
    (tmp_path / "rows.json").write_text(json.dumps({"rows": rows}))
    root = Path(__file__).resolve().parents[2]

    def run(*args):
        p = subprocess.run(
            [sys.executable, "-m", "ligandbench", *args],
            capture_output=True,
            text=True,
            cwd=root,
            check=False,
        )
        return p.returncode, json.loads(p.stdout)

    code, out = run("series", str(tmp_path), "--min-size", "3")
    assert code == 0 and out["version"] == SERIES_VERSION and out["n_series"] == 2
    code, out = run("rgroups", str(tmp_path), "--scaffold", "c1ccccc1")
    assert code == 0 and len(out["rows"]) == 5
    code, out = run("rgroups", str(tmp_path), "--scaffold", "x", "--min-size", "9")
    assert code == 2
    code, out = run("series", str(tmp_path), "--min-size", "x")
    assert code == 2
