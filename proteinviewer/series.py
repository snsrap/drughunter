"""Series view support: what a kept result is keyed by, where it is kept, and how kept
predictions are joined to an R-group table (issue #34; contracts C2, C5, C6).

The science (grouping by scaffold, statistics, the R-group decomposition) is
``ligandbench series`` and ``ligandbench rgroups``; this module never imports it or RDKit.
What it owns:

* :func:`cache_key` -- a result is identified by the dataset's content hash, its assay
  configuration (C2), the series version, the minimum size and, for one series, its core
  (and the assay shown). Anything that changes one of these is a new file.
* :class:`SeriesCache` -- one JSON file per key beside the dataset, written whole.
* :func:`prediction_columns` -- kept predictions as columns of an R-group table, joined at
  request time (predictions change; the cached decomposition does not). A residual is
  made only where C5 allows it, otherwise the reason is given.

Standard library only; it reads dicts and writes files.
"""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from . import export
from .assay import assay_key

__all__ = ["cache_key", "SeriesCache", "prediction_columns"]


def cache_key(
    meta: Mapping[str, Any],
    version: str,
    min_size: int,
    scaffold: str | None = None,
    assay: str | None = None,
) -> str:
    """A short, stable name for one result: of what dataset, under which assay
    configuration and definition, for which core.
    """
    text = json.dumps(
        [
            str(meta.get("content_hash", "")),
            assay_key(meta),
            str(version),
            int(min_size),
            scaffold,
            assay,
        ],
        ensure_ascii=False,
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:24]


class SeriesCache:
    """Results kept at ``<dataset directory>/series/<key>.json``. A dataset never changes,
    so what is kept for a key stays true; a file that cannot be read is made again.
    """

    def __init__(self, store: Any):
        self.store = store

    def _path(self, dataset_id: str, key: str) -> Path:
        return self.store.directory(dataset_id) / "series" / (key + ".json")

    def get(self, dataset_id: str, key: str) -> dict | None:
        try:
            out = json.loads(self._path(dataset_id, key).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return out if isinstance(out, dict) else None

    def put(self, dataset_id: str, key: str, result: Mapping[str, Any]) -> None:
        path = self._path(dataset_id, key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".%s.tmp" % uuid.uuid4().hex[:6])
        tmp.write_text(json.dumps(result, ensure_ascii=False, allow_nan=False), encoding="utf-8")
        os.replace(tmp, path)


def prediction_columns(
    meta: Mapping[str, Any], sets: Sequence[Mapping[str, Any]], rows: list[dict]
) -> list[dict]:
    """One block per kept set: its output columns and, per table row (by position), the
    prediction. ``rows`` are the table's rows (``row_ids`` and ``measurement``).

    A regression prediction carries its own target label and units. The residual
    (prediction minus the compound's median exact measurement) is present only when the
    model's target, transform and units equal the dataset's and the measurement is exact
    (C5); otherwise ``residual`` is None with ``residual_reason``. A classification set
    gives the predicted class and each class's probability, labelled; nothing is subtracted.
    """
    out = []
    for kept, label in zip(sets, export.model_labels(sets), strict=True):
        outputs = {o["name"]: o for o in kept["outputs"]}
        values, errors = kept["values"], kept["errors"]
        block: dict[str, Any] = {
            "set": kept["key"],
            "label": label,
            "experiment_id": kept["experiment"]["id"],
            "kind": "regression" if "value" in outputs else "classification",
            "values": [],
        }
        if "value" in outputs:
            o = outputs["value"]
            units = o.get("units") or ""
            block["units"] = units
            block["target"] = (kept["experiment"].get("target") or {}).get("column")
            block["residual_model_reason"] = export.residual_unavailable(
                meta, kept["experiment"], units
            )
            for row in rows:
                block["values"].append(_regression_cell(row, o, values, errors, block))
        else:
            block["classes"] = [o["class"] for o in kept["outputs"] if "class" in o]
            for row in rows:
                block["values"].append(_class_cell(row, outputs, kept, values, errors))
        out.append(block)
    return out


def _got(row: Mapping[str, Any], values: Mapping, errors: Mapping) -> tuple[dict | None, str]:
    rid = str(row["row_ids"][0])
    found = values.get(rid)
    return found, "" if found is not None else str(errors.get(rid, "the model made none"))


def _regression_cell(row, output, values, errors, block) -> dict:
    found, failed = _got(row, values, errors)
    if found is None:
        return {"value": None, "error": failed, "residual": None, "residual_reason": failed}
    value = found[output["key"]]
    m = row.get("measurement") or {}
    reason = block["residual_model_reason"]
    if not reason and m.get("state") != "exact":
        reason = {
            "censored": "the measurement is a bound, not exact",
        }.get(m.get("state"), "the compound has no exact measurement in the assay shown")
    return {
        "value": value,
        "error": None,
        "residual": None if reason else value - m["value"],
        "residual_reason": reason or None,
    }


def _class_cell(row, outputs, kept, values, errors) -> dict:
    found, failed = _got(row, values, errors)
    if found is None:
        return {"predicted": None, "error": failed, "probabilities": []}
    cls = outputs["class"]
    return {
        "predicted": found[cls["key"]],
        "error": None,
        "probabilities": [
            {"class": o["class"], "p": found[o["key"]]}
            for o in kept["outputs"]
            if "class" in o and o["key"] in found
        ],
    }
