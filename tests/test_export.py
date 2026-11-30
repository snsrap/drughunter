"""The CSV export of the filtered table with its predictions (#37).

No chemistry here: a ready dataset and its prediction sets are written as ligandbench
and the prediction job write them, so the export is tested on the real stores, the real
service and, for the download, a real socket.
"""

import csv
import functools
import io
import json
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from proteinviewer import export
from proteinviewer.dataset import DatasetStore
from proteinviewer.errors import BadRequest
from proteinviewer.predictions import build_set, set_key
from proteinviewer.schemas import DatasetExportRequest
from proteinviewer.service import ViewerService
from proteinviewer.web import Api, Handler

SOURCE = ["Name", "SMILES", "Ki (nM)", "Delta", "dh_row_id", "Note", "=Weird header"]
TARGET = {
    "column": "Ki (nM)",
    "kind": "regression",
    "positive_class": None,
    "qualifier_column": None,
    "transform": "pki",
    "source_units": "nM",
    "output_units": "pKi",
}


def row(rid, name, ki, delta, note, *, smiles="C", target=None, qualifier=None, censored=False):
    ok = smiles is not None
    return {
        "row_id": rid,
        "record": rid + 1,
        "cells": [name, smiles or "bad", ki, delta, "keep-%d" % rid, note, "w"],
        "smiles": smiles,
        "structure_error": None if ok else "the structure did not parse",
        "target": target,
        "target_source": ki or None,
        "qualifier": qualifier,
        "censored": censored,
        "prediction_eligible": ok,
        "training_eligible": ok and target is not None,
        "exclusions": []
        if target is not None
        else (["censored"] if censored else ["missing_target"]),
    }


ROWS = [
    row(0, "a", "10", "-3.2", "plain", target=8.0),
    row(1, "b", "<5", "4", 'has, comma and "quotes"', censored=True, qualifier="<"),
    row(2, "c", "20", "-abc", "line one\nline two", target=7.7),
    row(3, "d", "30", "=1+1", '  =HYPERLINK("x")', smiles=None),
    row(4, "e", "40", "-inf", "\t=tab", target=7.4),
    row(5, "f", "50", " -7", "+1", target=7.3),
    row(6, "g", "60", "1e-3", "@SUM(A1)", target=7.2),
]


def columns(types=None):
    types = types or {"Delta": "number", "Ki (nM)": "text"}
    return [
        {"index": i, "key": "c%d" % i, "name": n, "type": types.get(n, "text"), "n_filled": 7}
        for i, n in enumerate(SOURCE)
    ]


def make_meta(target=TARGET, **extra):
    return {
        "format": 1,
        "n_rows": len(ROWS),
        "columns": columns(),
        "structure_column": "SMILES",
        "id_column": "Name",
        "target": target,
        "target_column": target["column"] if target else None,
        "target_kind": target["kind"] if target else None,
        "classes": [],
        "trainable": target is not None,
        "content_hash": "f" * 64,
        **extra,
    }


EXP = {
    "id": "aaaaaaaa-1111-2222-3333-444444444444",
    "name": "Same name",
    "checksum": "0123456789abcdef" * 4,
    "target": {"column": "Ki (nM)", "transform": "pki", "units": "nM"},
}


def regression_set(experiment, values, *, dataset_id, key=None):
    key = key or set_key(experiment["id"], experiment["checksum"])
    answers = [
        {
            "row_id": r["row_id"],
            **(
                {"value": values[r["row_id"]]}
                if r["row_id"] in values
                else {"error": "the structure did not parse"}
            ),
        }
        for r in ROWS
    ]
    return build_set(
        key=key,
        dataset={"dataset_id": dataset_id, "content_hash": "f" * 64},
        experiment=experiment,
        result={"rows": answers, "target": {"kind": "regression"}},
        rows=ROWS,
    )


def class_set(experiment, *, dataset_id):
    key = set_key(experiment["id"], experiment["checksum"])
    answers = [
        {
            "row_id": r["row_id"],
            "predicted_class": "act",
            "probabilities": {"act": 0.75, "inact, x": 0.25},
        }
        if r["smiles"]
        else {"row_id": r["row_id"], "error": "the structure did not parse"}
        for r in ROWS
    ]
    return build_set(
        key=key,
        dataset={"dataset_id": dataset_id, "content_hash": "f" * 64},
        experiment=experiment,
        result={"rows": answers, "target": {"kind": "binary", "classes": ["act", "inact, x"]}},
        rows=ROWS,
    )


class Rig:
    def __init__(self, tmp_path: Path, meta=None):
        self.store = DatasetStore(tmp_path / "datasets")
        work = self.store.workdir()
        meta = meta or make_meta()
        (work / "dataset.json").write_text(json.dumps(meta))
        (work / "rows.json").write_text(json.dumps({"rows": ROWS}))
        source = tmp_path / "source.csv"
        source.write_text("x")
        self.meta = self.store.commit(work, name="My Set.csv", source=source)
        self.id = self.meta["dataset_id"]
        self.service = ViewerService(None, None, None, None, ligands=object(), datasets=self.store)

    def keep(self, kept):
        self.store.put_prediction(self.id, kept["key"], kept)

    def fetch(self, part="csv", sort=None, filters=()):
        q = {"dataset_id": self.id, "part": part}
        if sort:
            q["sort"] = json.dumps(sort)
        if filters:
            q["filters"] = json.dumps(list(filters))
        out = self.service.export_dataset(DatasetExportRequest.parse(q))
        return b"".join(out.chunks).decode("utf-8")

    def table(self, **kw):
        text = self.fetch(**kw)
        parsed = list(csv.reader(io.StringIO(text, newline="")))
        return parsed[0], parsed[1:]

    def sidecar(self, **kw):
        return json.loads(self.fetch(part="sidecar", **kw))


@pytest.fixture
def rig(tmp_path):
    return Rig(tmp_path)


def test_headers_source_first_then_dh_columns_with_a_suffix_where_one_collides(rig):
    head, rows = rig.table()
    assert head[:6] == SOURCE[:6]
    assert head[6] == "'=Weird header"  # a risky source header is quoted, and recorded
    assert head[7:] == [
        "dh_row_id_2",  # the source has a column named dh_row_id
        "dh_training_eligible",
        "dh_training_reason",
        "dh_prediction_eligible",
        "dh_prediction_reason",
    ]
    assert len(rows) == len(ROWS)
    side = rig.sidecar()
    mapped = {m["wanted"]: m for m in side["header_mapping"]}
    assert mapped["dh_row_id"]["written"] == "dh_row_id_2" and mapped["dh_row_id"]["suffixed"]
    assert mapped["=Weird header"]["escaped"] and side["escaping"]["escaped_headers"] == [
        "'=Weird header"
    ]
    assert not mapped["dh_training_reason"]["suffixed"]


def test_training_and_prediction_eligibility_are_separate_columns_with_their_reasons(rig):
    head, rows = rig.table()
    col = {h: i for i, h in enumerate(head)}
    by_id = {r[col["dh_row_id_2"]]: r for r in rows}
    bound = by_id["1"]
    assert (
        bound[col["dh_prediction_eligible"]] == "yes" and bound[col["dh_training_eligible"]] == "no"
    )
    assert (
        bound[col["dh_training_reason"]] == "censored" and bound[col["dh_prediction_reason"]] == ""
    )
    bad = by_id["3"]
    assert bad[col["dh_prediction_eligible"]] == "no"
    assert bad[col["dh_prediction_reason"]] == "the structure did not parse"


def test_quoted_and_multiline_fields_come_back_whole(rig):
    _, rows = rig.table()
    notes = {r[0]: r[5] for r in rows}
    assert notes["b"] == 'has, comma and "quotes"'
    assert notes["c"] == "line one\nline two"
    assert "\r\n" in rig.fetch()  # standard record separators; the embedded newline is quoted
    assert not rig.fetch().startswith("#")  # no comment lines


def test_negative_numbers_survive_in_numeric_columns_and_risky_text_is_quoted(rig):
    _, rows = rig.table()
    delta = {r[0]: r[3] for r in rows}
    assert delta["a"] == "-3.2"  # numeric column, parses fully: verbatim
    assert delta["g"] == "1e-3"
    assert delta["c"] == "'-abc"  # not a number: a risk
    assert delta["d"] == "'=1+1"
    assert delta["e"] == "'-inf"
    assert delta["f"] == "' -7"  # whitespace first: not parsed as a number, so quoted
    # the same text in a text column is quoted, a negative number or not
    note = {r[0]: r[5] for r in rows}
    assert note["d"] == '\'  =HYPERLINK("x")'  # whitespace-prefixed formula
    assert note["e"] == "'\t=tab"
    assert note["f"] == "'+1" and note["g"] == "'@SUM(A1)"
    assert note["a"] == "plain"
    # the ordinary text column holding a number-looking negative is quoted, not trusted
    side = rig.sidecar()
    assert "Delta" in side["escaping"]["numeric_columns"]
    assert "Note" not in side["escaping"]["numeric_columns"]
    assert "leading '" in side["escaping"]["rule"] and "stripped" in side["escaping"]["rule"]


def test_the_sidecar_counts_exactly_the_cells_it_quoted(rig):
    head, rows = rig.table()
    source = {r["row_id"]: r["cells"] for r in ROWS}
    quoted = 0
    for r in rows:
        original = source[int(r[head.index("dh_row_id_2")])]
        quoted += sum(1 for i, o in enumerate(original) if r[i] != o)
    assert quoted == rig.sidecar()["escaping"]["escaped_cells"] > 0


def test_escape_cell_rules():
    assert export.escape_cell("-3.2", True) == ("-3.2", False)
    assert export.escape_cell("+5", True) == ("+5", False)
    assert export.escape_cell("-3.2", False) == ("'-3.2", True)
    assert export.escape_cell("\r=1", True) == ("'\r=1", True)
    assert export.escape_cell("\x01 @x", False) == ("'\x01 @x", True)
    assert export.escape_cell("a=b", False) == ("a=b", False)
    assert export.escape_cell("<0.5", True) == ("<0.5", False)  # qualifiers are written as stored
    assert export.escape_cell("", True) == ("", False)
    assert export.escape_cell("-nan", True)[1] and export.escape_cell("-1e", True)[1]


def test_every_matching_row_is_exported_in_the_sort_whatever_the_paging(rig):
    _, rows = rig.table(sort={"key": "row_id", "dir": "desc"})
    assert [r[0] for r in rows] == list("gfedcba")
    side = rig.sidecar(
        sort={"key": "row_id", "dir": "desc"},
        filters=[{"key": "row_id", "op": "gte", "value": 2}],
    )
    assert side["rows_exported"] == 5 and side["rows_in_dataset"] == 7
    assert side["sort"] == {"key": "row_id", "dir": "desc"}
    assert side["filter"] == [{"key": "row_id", "op": "gte", "value": 2}]
    assert side["dataset"]["content_hash"] == "f" * 64
    assert side["assay_configuration"] == {"kind": "undeclared", "column": None, "n_blank": None}
    _, kept = rig.table(filters=[{"key": "row_id", "op": "gte", "value": 2}])
    assert [r[0] for r in kept] == list("cdefg")


def test_a_bad_filter_is_refused_not_ignored(rig):
    with pytest.raises(BadRequest):
        rig.fetch(filters=[{"key": "nope", "op": "eq", "value": "x"}])
    with pytest.raises(BadRequest):
        DatasetExportRequest.parse({"dataset_id": rig.id, "filters": "not json"})


def test_a_regression_block_has_prediction_status_and_a_residual_only_where_c5_allows(rig):
    values = {0: 7.5, 1: 7.0, 2: 7.9, 4: 7.0, 5: 7.0, 6: 7.0}
    rig.keep(regression_set(EXP, values, dataset_id=rig.id))
    head, rows = rig.table()
    block = head[12:]
    label = "dh_[aaaaaaaa] Same name: "
    assert block == [
        label + "prediction (pKi)",
        label + "status",
        label + "residual (prediction - measurement)",
    ]
    by = {r[0]: dict(zip(block, r[12:], strict=True)) for r in rows}
    assert by["a"][label + "prediction (pKi)"] == "7.5"
    assert float(by["a"][label + "residual (prediction - measurement)"]) == pytest.approx(-0.5)
    assert by["a"][label + "status"] == "ok"
    # a bound is not a measurement: shown, no residual, the reason in status
    assert by["b"][label + "prediction (pKi)"] == "7.0"
    assert by["b"][label + "residual (prediction - measurement)"] == ""
    assert "bound (<)" in by["b"][label + "status"]
    # the row the model could not predict says why
    assert by["d"][label + "prediction (pKi)"] == ""
    assert by["d"][label + "status"] == "no prediction: the structure did not parse"
    side = rig.sidecar()
    assert side["models"][0]["id"] == EXP["id"] and side["models"][0]["name"] == "Same name"
    assert side["models"][0]["label"] == "[aaaaaaaa] Same name"


def test_no_residual_when_the_model_is_for_another_target_or_units(rig):
    other = {**EXP, "target": {"column": "Other (nM)", "transform": "pki", "units": "nM"}}
    rig.keep(regression_set(other, {0: 7.5, 2: 7.0}, dataset_id=rig.id))
    head, rows = rig.table()
    res = [i for i, h in enumerate(head) if h.endswith("residual (prediction - measurement)")][0]
    stat = [i for i, h in enumerate(head) if h.endswith(": status")][0]
    assert all(r[res] == "" for r in rows)
    assert "not the dataset's target" in rows[0][stat]
    # the same column in other units
    ms = {**EXP, "id": "bbbbbbbb-1111-2222-3333-444444444444", "target": {"column": "Ki (nM)"}}
    rig.keep(regression_set(ms, {0: 7.5}, dataset_id=rig.id))
    head, rows = rig.table()
    texts = [
        r[i]
        for r in rows
        for i, h in enumerate(head)
        if h.startswith("dh_[bbbbbbbb]") and h.endswith(": status")
    ]
    assert any("transform differs" in t for t in texts)


def test_a_dataset_without_a_target_has_no_residual_and_says_so(tmp_path):
    rig = Rig(tmp_path, make_meta(target=None))
    rig.keep(regression_set(EXP, {0: 7.5}, dataset_id=rig.id))
    head, rows = rig.table()
    stat = [i for i, h in enumerate(head) if h.endswith(": status")][0]
    assert rows[0][stat] == "ok; residual unavailable: the dataset has no target"


def test_repeated_model_names_stay_distinct_by_registry_id(rig):
    other = {**EXP, "id": "bbbbbbbb-1111-2222-3333-444444444444", "checksum": "ab" * 32}
    third = {**EXP, "checksum": "cd" * 32}  # the same model, another artifact
    for e in (EXP, other, third):
        rig.keep(regression_set(e, {0: 7.5}, dataset_id=rig.id))
    head, _ = rig.table()
    assert len(set(h.casefold() for h in head)) == len(head)
    preds = [h for h in head if "prediction (pKi)" in h]
    assert len(preds) == 3
    assert sum("[aaaaaaaa]" in h for h in preds) == 2 and sum("[bbbbbbbb]" in h for h in preds) == 1
    labels = [m["label"] for m in rig.sidecar()["models"]]
    assert len(set(labels)) == 3 and all("Same name" in label for label in labels)


def test_a_model_name_that_looks_like_a_header_cannot_collide(rig):
    # a model whose name makes its header equal a source header's text
    hostile = {**EXP, "name": "x"}
    rig.keep(regression_set(hostile, {0: 7.5}, dataset_id=rig.id))
    head, _ = rig.table()
    assert len(set(h.casefold() for h in head)) == len(head)
    assert all(h.startswith("dh_") or h in SOURCE or h == "'=Weird header" for h in head)


def test_classification_probabilities_are_one_column_per_class_named_by_the_class(rig):
    rig.keep(class_set(EXP, dataset_id=rig.id))
    head, rows = rig.table()
    label = "dh_[aaaaaaaa] Same name: "
    assert head[12:] == [
        label + "predicted class",
        label + "status",
        label + "P(act)",
        label + "P(inact, x)",
    ]
    by = {r[0]: dict(zip(head[12:], r[12:], strict=True)) for r in rows}
    assert by["a"][label + "P(inact, x)"] == "0.25" and by["a"][label + "predicted class"] == "act"
    assert by["d"][label + "status"] == "no prediction: the structure did not parse"
    assert not any("residual" in h for h in head)


# -- the download, over a socket --------------------------------------------------------
def test_the_download_streams_over_http_and_the_sidecar_describes_it(rig, tmp_path):
    rig.keep(regression_set(EXP, {0: 7.5, 2: 7.9}, dataset_id=rig.id))
    app = tmp_path / "app"
    app.mkdir()
    handler = functools.partial(Handler, directory=str(app), api=Api(rig.service), max_body=1000)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d/api/dataset/export" % httpd.server_address[1]
    try:
        sort = json.dumps({"key": "row_id", "dir": "desc"})
        q = urllib.parse.urlencode({"dataset_id": rig.id, "sort": sort})
        with urllib.request.urlopen(base + "?" + q) as r:
            assert r.headers["Content-Type"].startswith("text/csv")
            assert "attachment" in r.headers["Content-Disposition"]
            text = r.read().decode("utf-8")
        with urllib.request.urlopen(base + "?" + q + "&part=sidecar") as r:
            side = json.loads(r.read())
        rows = list(csv.reader(io.StringIO(text, newline="")))
        assert len(rows) - 1 == side["rows_exported"] == 7
        assert [h["written"] for h in side["header_mapping"]] == rows[0]
        assert side["csv"] in r.headers["Content-Disposition"] or side["csv"].endswith(".csv")
        with pytest.raises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(base + "?dataset_id=ds-000000000000")
        assert err.value.code == 404
    finally:
        httpd.shutdown()
        httpd.server_close()
