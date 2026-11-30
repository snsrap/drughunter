"""The filtered table with its predictions as a CSV, and the sidecar that says what it is.

Pure and stdlib-only: this module is handed the dataset's metadata, the rows already
filtered and sorted, and the kept sets of predictions, and writes text. It never reads
a molecule and knows nothing of HTTP.

Columns, in order: the source columns exactly as uploaded (header text and cells
verbatim); then ``dh_``-prefixed generated columns (row id, training and prediction
eligibility with their reasons); then one block per kept set of predictions, labelled
by the model's registry id and display name. A generated header that equals another
header gets a numeric suffix, and the sidecar records what each one became.

Residuals follow contract C5: only where the model's target is the dataset's target
in the same units and transform, the measurement is exact and the prediction
succeeded; otherwise the cell is empty and ``status`` says why. Classification never
subtracts; each class has its own probability column, named by the class.

Formula injection: see :func:`escape_cell`. The CSV carries no comment lines.
"""

from __future__ import annotations

import csv
import io
import json
import re
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

__all__ = [
    "PREFIX",
    "Column",
    "Download",
    "Tally",
    "RULE",
    "assay_configuration",
    "build_columns",
    "dumps",
    "escape_cell",
    "is_risky",
    "sidecar",
    "stream_csv",
]

PREFIX = "dh_"
SCHEMA = "dh-export-v1"
RULE = (
    "A cell is a risk if, after stripping leading whitespace and control characters, it "
    "starts with =, +, - or @, or if it starts with a tab or carriage return. In a column "
    "resolved as numeric, a cell that parses fully as a number is written verbatim "
    "(so -3.2 stays -3.2); every other risky cell is prefixed with a single quote. "
    "A leading ' was added by the export and can be stripped."
)
_NUMBER = re.compile(r"^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


# -- escaping ---------------------------------------------------------------------------
def _strip_lead(text: str) -> str:
    i = 0
    while i < len(text) and (text[i].isspace() or ord(text[i]) < 32 or ord(text[i]) == 127):
        i += 1
    return text[i:]


def is_risky(text: str) -> bool:
    """True when a spreadsheet could read the cell as a formula."""
    if text[:1] in ("\t", "\r"):
        return True
    return _strip_lead(text)[:1] in ("=", "+", "-", "@")


def escape_cell(text: str, numeric: bool) -> tuple[str, bool]:
    """``(what to write, whether a quote was added)``."""
    if not is_risky(text):
        return text, False
    if numeric and _NUMBER.match(text):
        return text, False
    return "'" + text, True


# -- the plan ---------------------------------------------------------------------------
@dataclass
class Column:
    role: str  # "source" | "generated" | "model"
    canonical: str  # the header the export would like to write
    header: str  # the header it writes
    numeric: bool
    value: Callable[[dict], str]
    model: str | None = None  # the set key of a model block


@dataclass
class Tally:
    escaped_cells: int = 0
    rows: int = 0


@dataclass
class Download:
    """A streamed file: the name to save it as and its bytes, a chunk at a time."""

    filename: str
    content_type: str
    chunks: Iterable[bytes]


def assay_configuration(meta: Mapping[str, Any]) -> str:
    """How rows of the dataset are grouped into assays: ``column``, ``single-assay`` or
    ``undeclared``. The resolver has no such setting yet, so every dataset is undeclared;
    this is the one place the export asks (swap in the resolver's accessor when it lands).
    """
    return "undeclared"


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", _CONTROL.sub(" ", str(text))).strip()


def _fmt(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "yes" if v else "no"
    return repr(v) if isinstance(v, float) else str(v)


def _unique(wanted: str, taken: set[str]) -> str:
    """``wanted``, or ``wanted_2``, ``wanted_3``... the first not taken (case-insensitively)."""
    out, n = wanted, 1
    while out.casefold() in taken:
        n += 1
        out = "%s_%d" % (wanted, n)
    taken.add(out.casefold())
    return out


def model_labels(sets: Sequence[Mapping[str, Any]]) -> list[str]:
    """One label per set: the registry id (first eight) and the display name. Sets that
    would read the same (one model applied twice) are told apart by the set's checksum.
    """
    labels, seen = [], set()
    for s in sets:
        exp = s["experiment"]
        base = "[%s] %s" % (str(exp["id"])[:8], _clean(exp.get("name") or "model") or "model")
        label = base
        if label.casefold() in seen:
            label = "%s [%s]" % (base, str(exp.get("checksum", ""))[:6])
        label = _unique(label, seen)
        labels.append(label)
    return labels


def residual_unavailable(meta: Mapping[str, Any], experiment: Mapping[str, Any], units: str) -> str:
    """Why no residual can be made for this model on this dataset at all (C5), or ''."""
    target = meta.get("target")
    if not target:
        return "the dataset has no target"
    if target.get("kind") != "regression":
        return "the dataset's target is a classification"
    mt = experiment.get("target") or {}
    if mt.get("column") != target.get("column"):
        return "the model's target (%s) is not the dataset's target (%s)" % (
            mt.get("column"),
            target.get("column"),
        )
    if (mt.get("transform") or "identity") != (target.get("transform") or "identity"):
        return "the model's transform differs from the dataset's"
    if units != (target.get("output_units") or ""):
        return "the model predicts in %s, the dataset's target is in %s" % (
            units or "no units",
            target.get("output_units") or "no units",
        )
    return ""


def _model_columns(
    meta: Mapping[str, Any], kept: Mapping[str, Any]
) -> list[tuple[str, bool, Callable[[dict], str]]]:
    """``(field header, numeric, value)`` of one set's block."""
    exp, values, errors = kept["experiment"], kept["values"], kept["errors"]
    outputs = {o["name"]: o for o in kept["outputs"]}
    regression = "value" in outputs

    def got(row: dict) -> dict | None:
        return values.get(str(row["row_id"]))

    def failure(row: dict) -> str:
        if got(row) is not None:
            return ""
        return "no prediction: " + str(errors.get(str(row["row_id"]), "the model made none"))

    out: list[tuple[str, bool, Callable[[dict], str]]] = []
    if regression:
        o = outputs["value"]
        units = o.get("units") or ""
        why_model = residual_unavailable(meta, exp, units)

        def prediction(row: dict) -> str:
            v = got(row)
            return _fmt(v[o["key"]]) if v is not None else ""

        def residual_reason(row: dict) -> str:
            if why_model:
                return why_model
            if row.get("target") is None:
                if row.get("censored"):
                    return "the measurement is a bound (%s), not exact" % (
                        row.get("qualifier") or ""
                    )
                return "the row has no exact measurement"
            return ""

        def residual(row: dict) -> str:
            v = got(row)
            if v is None or residual_reason(row):
                return ""
            return _fmt(v[o["key"]] - row["target"])

        def status(row: dict) -> str:
            if got(row) is None:
                return failure(row)
            why = residual_reason(row)
            return "ok; residual unavailable: " + why if why else "ok"

        out.append(("prediction" + (" (%s)" % units if units else ""), True, prediction))
        out.append(("status", False, status))
        out.append(("residual (prediction - measurement)", True, residual))
    else:
        cls = outputs["class"]

        def klass(row: dict) -> str:
            v = got(row)
            return _fmt(v[cls["key"]]) if v is not None else ""

        def status(row: dict) -> str:
            return failure(row) or "ok"

        out.append(("predicted class", False, klass))
        out.append(("status", False, status))
        for o in kept["outputs"]:
            if "class" not in o:
                continue

            def prob(row: dict, key: str = o["key"]) -> str:
                v = got(row)
                return _fmt(v[key]) if v is not None else ""

            out.append(("P(%s)" % _clean(o["class"]), True, prob))
    return out


def build_columns(meta: Mapping[str, Any], sets: Sequence[Mapping[str, Any]] = ()) -> list[Column]:
    """Every column of the export, headers made collision-safe."""
    cols: list[Column] = []
    taken: set[str] = set()
    for c in sorted(meta["columns"], key=lambda c: c["index"]):
        taken.add(c["name"].casefold())
        idx = c["index"]
        cols.append(
            Column(
                "source",
                c["name"],
                c["name"],
                c["type"] == "number",
                lambda r, i=idx: r["cells"][i],
            )
        )

    generated: list[tuple[str, bool, Callable[[dict], str], str | None]] = [
        (PREFIX + "row_id", True, lambda r: _fmt(r["row_id"]), None),
        (PREFIX + "training_eligible", False, lambda r: _fmt(bool(r["training_eligible"])), None),
        (PREFIX + "training_reason", False, lambda r: ";".join(r.get("exclusions") or []), None),
        (
            PREFIX + "prediction_eligible",
            False,
            lambda r: _fmt(bool(r["prediction_eligible"])),
            None,
        ),
        (
            PREFIX + "prediction_reason",
            False,
            lambda r: "" if r["prediction_eligible"] else str(r.get("structure_error") or ""),
            None,
        ),
    ]
    for s, label in zip(sets, model_labels(sets), strict=True):
        for name, numeric, fn in _model_columns(meta, s):
            generated.append(("%s%s: %s" % (PREFIX, label, name), numeric, fn, s["key"]))
    for wanted, numeric, fn, key in generated:
        header = _unique(wanted, taken)
        cols.append(Column("model" if key else "generated", wanted, header, numeric, fn, key))
    return cols


# -- writing ---------------------------------------------------------------------------
def stream_csv(
    columns: Sequence[Column], rows: Iterable[dict], tally: Tally, *, batch: int = 500
) -> Iterator[bytes]:
    """The CSV as UTF-8, a batch of rows at a time. Standard quoting; CRLF line ends."""
    buf = io.StringIO(newline="")
    out = csv.writer(buf, lineterminator="\r\n")

    def flush() -> bytes:
        data = buf.getvalue().encode("utf-8")
        buf.seek(0)
        buf.truncate()
        return data

    out.writerow([written_header(c) for c in columns])  # escaped headers: see the sidecar
    yield flush()
    for row in rows:
        cells = []
        for c in columns:
            text, hit = escape_cell(c.value(row), c.numeric)
            tally.escaped_cells += hit
            cells.append(text)
        out.writerow(cells)
        tally.rows += 1
        if tally.rows % batch == 0:
            yield flush()
    tail = flush()
    if tail:
        yield tail


def written_header(c: Column) -> str:
    return escape_cell(c.header, False)[0]


def sidecar(
    *,
    meta: Mapping[str, Any],
    columns: Sequence[Column],
    sets: Sequence[Mapping[str, Any]],
    deleted: Mapping[str, bool],
    tally: Tally,
    filters: Sequence[Mapping[str, Any]],
    sort: Mapping[str, Any],
    total_rows: int,
    csv_name: str,
    exported_utc: str,
) -> dict:
    """What the CSV is: its dataset, query, models, header mapping and escaping rule."""
    labels = model_labels(sets)
    mapping = [
        {
            "role": c.role,
            "wanted": c.canonical,
            "written": written_header(c),
            "suffixed": c.role != "source" and c.header != c.canonical,
            "escaped": written_header(c) != c.header,
            "model": c.model,
        }
        for c in columns
    ]
    return {
        "schema": SCHEMA,
        "csv": csv_name,
        "exported_utc": exported_utc,
        "dataset": {
            "id": meta.get("dataset_id"),
            "name": meta.get("name"),
            "content_hash": meta.get("content_hash"),
            "n_rows": meta.get("n_rows"),
            "target": meta.get("target"),
        },
        "assay_configuration": assay_configuration(meta),
        "filter": [dict(f) for f in filters],
        "sort": dict(sort),
        "rows_exported": tally.rows,
        "rows_in_dataset": total_rows,
        "models": [
            {
                "label": label,
                "set": s["key"],
                "id": s["experiment"]["id"],
                "name": s["experiment"].get("name"),
                "checksum": s["experiment"].get("checksum"),
                "target": s["experiment"].get("target"),
                "predicted_utc": s.get("created_utc"),
                "dataset_hash": (s.get("dataset") or {}).get("hash"),
                "source_deleted": bool(deleted.get(s["key"])),
            }
            for s, label in zip(sets, labels, strict=True)
        ],
        "header_mapping": mapping,
        "escaping": {
            "rule": RULE,
            "numeric_columns": [written_header(c) for c in columns if c.numeric],
            "escaped_cells": tally.escaped_cells,
            "escaped_headers": [m["written"] for m in mapping if m["escaped"]],
            "added_prefix": "'",
        },
    }


def dumps(payload: Mapping[str, Any]) -> bytes:
    return (json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()
