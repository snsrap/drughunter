"""The assay configuration (contract C2): which rows may be compared with which."""

import pytest

pytest.importorskip("rdkit")

from ligandbench.errors import BadInput  # noqa: E402
from ligandbench.resolve import assay_configuration, assay_key, resolve  # noqa: E402

DATA = b"smiles,y,q\nCCO,1,A\nCCN,2,A\nCCC,3,\nCCCl,4,B\nCCBr,5,  \n"


def config(assay=None):
    cfg = {
        "structure_column": "smiles",
        "target": {
            "column": "y",
            "kind": "regression",
            "qualifier_column": None,
            "transform": "identity",
            "source_units": "",
        },
    }
    if assay is not None:
        cfg["assay"] = assay
    return cfg


def test_a_dataset_without_an_assay_choice_is_undeclared():
    meta, rows = resolve(DATA, config())
    assert meta["assay"] == {"kind": "undeclared", "column": None, "n_blank": None}
    assert all("assay" not in r for r in rows)


def test_one_assay_declared_for_every_row():
    meta, rows = resolve(DATA, config({"kind": "single"}))
    assert meta["assay"] == {"kind": "single", "column": None, "n_blank": None}
    assert all("assay" not in r for r in rows)


def test_an_assay_column_is_kept_per_row_and_blanks_are_counted():
    meta, rows = resolve(DATA, config({"kind": "column", "column": "q"}))
    a = meta["assay"]
    assert (a["kind"], a["column"], a["n_blank"], a["n_assays"]) == ("column", "q", 2, 2)
    assert a["assays"] == [["A", 2], ["B", 1]]
    assert [r["assay"] for r in rows] == ["A", "A", None, "B", None]


def test_blank_assay_rows_stay_structurally_eligible():
    _, rows = resolve(DATA, config({"kind": "column", "column": "q"}))
    assert all(r["prediction_eligible"] and r["training_eligible"] for r in rows)


def test_the_assay_is_part_of_the_dataset_identity():
    undeclared = resolve(DATA, config())[0]["content_hash"]
    single = resolve(DATA, config({"kind": "single"}))[0]["content_hash"]
    column = resolve(DATA, config({"kind": "column", "column": "q"}))[0]["content_hash"]
    assert len({undeclared, single, column}) == 3


def test_an_explicit_undeclared_is_the_same_as_none():
    a = resolve(DATA, config())[0]["content_hash"]
    b = resolve(DATA, config({"kind": "undeclared"}))[0]["content_hash"]
    assert a == b


@pytest.mark.parametrize(
    "assay",
    [
        {"kind": "column", "column": "nope"},
        {"kind": "column", "column": "smiles"},
        {"kind": "column", "column": "y"},
        {"kind": "column"},
        {"kind": "everything"},
        "single",
    ],
)
def test_an_assay_that_cannot_be_used_says_what_to_change(assay):
    with pytest.raises(BadInput):
        resolve(DATA, config(assay))


def test_a_dataset_resolved_before_assays_existed_reads_as_undeclared():
    old = {"format": 1, "content_hash": "abc"}  # no "assay" entry at all
    assert assay_configuration(old) == {"kind": "undeclared", "column": None, "n_blank": None}
    assert assay_key(old) == "undeclared"
    assert assay_key({"assay": {"kind": "column", "column": "Assay ID"}}) == "column:Assay ID"
    assert assay_key({"assay": {"kind": "single"}}) == "single"
    assert assay_configuration({"assay": {"kind": "bogus"}})["kind"] == "undeclared"
