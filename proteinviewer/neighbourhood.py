"""A molecule's nearest neighbours, joined to what was measured and predicted for them.

Pure and stdlib-only: this module is handed the dataset's metadata, the stored rows, one
neighbour entry from the similarity service and the kept sets of predictions, and returns the
view the molecule detail shows. It computes no similarity (that is ``ligandbench``, through
``similarity.py``), draws nothing and knows no HTTP.

What it decides is the two gates of contract C1, kept apart:

* **Structural eligibility** is the neighbour list itself: a neighbour is listed whatever its
  target state (exact, censored, missing, or no target at all).
* **Activity comparability** is marked on each measurement (``comparable`` and, when false,
  ``why``): exact, and in the same assay (C2) as the molecule asked about. Only comparable
  measurements may enter a summary; the page does the arithmetic and names n and the
  exclusions.

Predictions follow C5: each is labelled with the model's own output, and a residual is given
only where the model's target is the dataset's, the measurement is exact and the prediction
succeeded; otherwise it says it is unavailable and why.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from .assay import assay_configuration
from .export import residual_unavailable

__all__ = ["DISPLAY_THRESHOLD", "build"]

#: Tanimoto (ECFP4) below which a neighbour is not listed, unless none reaches it: then the
#: unconditional nearest neighbour is listed alone and labelled as below it.
DISPLAY_THRESHOLD = 0.3

_MEMBER_FIELDS = ("row_id", "target", "target_source", "qualifier", "censored")


def _target_kind(meta: Mapping[str, Any]) -> str:
    target = meta.get("target")
    return target.get("kind", "none") if isinstance(target, Mapping) else "none"


def _assay_values(meta: Mapping[str, Any]) -> tuple[dict, int | None]:
    """The assay configuration and the index of its column's cells (None unless a column)."""
    config = assay_configuration(meta)
    if config["kind"] != "column":
        return config, None
    for c in meta.get("columns", ()):
        if c.get("name") == config["column"]:
            return config, c["index"]
    return config, None


def _state(row: Mapping[str, Any], kind: str) -> str:
    if kind == "none":
        return "none"
    if row.get("censored"):
        return "censored"
    return "exact" if row.get("target") is not None else "missing"


def _assay_of(row: Mapping[str, Any], index: int | None) -> str:
    if index is None:
        return ""
    cells = row.get("cells") or ()
    return str(cells[index]).strip() if index < len(cells) else ""


def _member(
    row: Mapping[str, Any],
    kind: str,
    config: Mapping[str, Any],
    index: int | None,
    query_assay: str,
) -> dict:
    """One source row of a structure: its measurement, whether it may be summarised (C1/C2),
    and if not, why.
    """
    state = _state(row, kind)
    out = {k: row.get(k) for k in _MEMBER_FIELDS}
    out["state"] = state
    if config["kind"] == "column":
        out["assay"] = _assay_of(row, index)
    why = ""
    if state == "none":
        why = "the dataset has no target"
    elif config["kind"] == "undeclared":
        why = "the assay is not declared"
    elif state == "censored":
        why = "the value is a bound (%s), not an exact measurement" % (row.get("qualifier") or "")
    elif state == "missing":
        why = "no measurement"
    elif config["kind"] == "column":
        if not query_assay:
            why = "this molecule has no assay value"
        elif not out["assay"]:
            why = "no assay value"
        elif out["assay"] != query_assay:
            why = "a different assay (%s)" % out["assay"]
    out["comparable"] = not why
    out["why"] = why
    return out


def _predictions(
    meta: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
    sets: Sequence[Mapping[str, Any]],
    kind: str,
) -> list[dict]:
    """What each kept set of predictions says about one structure, from its first row."""
    if not rows or not sets:
        return []
    row = rows[0]
    rid = str(row["row_id"])
    found = []
    for kept in sets:
        view = kept["view"]
        exp = view["experiment"]
        item: dict[str, Any] = {
            "set": kept["key"],
            "experiment": {"id": exp.get("id"), "name": exp.get("name")},
            "source_deleted": bool(view.get("source_deleted")),
        }
        values = kept["values"].get(rid)
        if values is None:
            item["error"] = kept["errors"].get(rid, "the model made no prediction")
            found.append(item)
            continue
        outputs = []
        for out in view["outputs"]:
            outputs.append(
                {
                    "key": out["key"],
                    "name": out["name"],
                    "label": out["label"],
                    "type": out["type"],
                    "units": out.get("units", ""),
                    "class": out.get("class"),
                    "value": values.get(out["key"]),
                }
            )
        item["outputs"] = outputs
        value = next((o for o in outputs if o["name"] == "value" and o["type"] == "number"), None)
        if value is not None:
            item["residual"] = _residual(meta, exp, value, rows, kind)
        found.append(item)
    return found


def _residual(
    meta: Mapping[str, Any],
    experiment: Mapping[str, Any],
    value: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
    kind: str,
) -> dict:
    """Prediction minus measurement under C5, or why it is unavailable."""
    why = residual_unavailable(meta, experiment, value.get("units") or "")
    row = rows[0]
    if not why and len(rows) > 1:
        why = "the structure has %d measurements; compare with each of its rows" % len(rows)
    if not why and row.get("censored"):
        why = "the measurement is a bound (%s), not exact" % (row.get("qualifier") or "")
    if not why and row.get("target") is None:
        why = "the row has no exact measurement"
    predicted = value.get("value")
    if not why and (not isinstance(predicted, (int, float)) or isinstance(predicted, bool)):
        why = "the prediction failed for this row"
    if why:
        return {"available": False, "reason": why}
    return {"available": True, "value": predicted - row["target"], "units": value.get("units", "")}


def _structure(
    rows_by_id: Mapping[int, Mapping[str, Any]],
    row_ids: Sequence[int],
    meta: Mapping[str, Any],
    sets: Sequence[Mapping[str, Any]],
    kind: str,
    config: Mapping[str, Any],
    index: int | None,
    query_assay: str,
) -> dict:
    rows = [rows_by_id[r] for r in row_ids if r in rows_by_id]
    return {
        "row_id": row_ids[0],
        "row_ids": list(row_ids),
        "members": [_member(r, kind, config, index, query_assay) for r in rows],
        "predictions": _predictions(meta, rows, sets, kind),
    }


def build(
    meta: Mapping[str, Any],
    rows_by_id: Mapping[int, Mapping[str, Any]],
    row_id: int,
    answer: Mapping[str, Any],
    entry: Mapping[str, Any],
    sets: Sequence[Mapping[str, Any]] = (),
) -> dict:
    """The neighbourhood of ``row_id``.

    ``answer`` is the similarity service's neighbour answer (``key``, ``assay``,
    ``n_structures``, ``settings``) and ``entry`` its result for this row. The neighbours kept
    for display are those at or above :data:`DISPLAY_THRESHOLD`; when none is, the nearest
    alone, with ``below_threshold`` set. A row with no valid structure, or with no other
    structure to be near, says why instead.
    """
    kind = _target_kind(meta)
    config, index = _assay_values(meta)
    target = meta.get("target") or {}
    own = rows_by_id.get(row_id) or {}
    query_assay = _assay_of(own, index)
    out: dict[str, Any] = {
        "dataset_id": meta.get("dataset_id"),
        "row_id": row_id,
        "key": answer.get("key"),
        "target_kind": kind,
        "units": target.get("output_units") or "" if kind == "regression" else "",
        "assay": config,
        "assay_value": query_assay if config["kind"] == "column" else None,
        "settings": answer.get("settings"),
        "n_structures": answer.get("n_structures"),
        "k": entry.get("k", answer.get("k")),
        "threshold": DISPLAY_THRESHOLD,
        "status": entry.get("status", "ok"),
    }
    if out["status"] != "ok":
        out["reason"] = entry.get("reason") or "this row has no valid structure"
        out["neighbours"] = []
        return out
    same = [row_id] + [r for r in entry.get("same_structure_row_ids", ()) if r != row_id]
    out["self"] = _structure(
        rows_by_id, sorted(set(same)), meta, sets, kind, config, index, query_assay
    )
    found = list(entry.get("neighbours") or ())
    kept = [n for n in found if n["similarity"] >= DISPLAY_THRESHOLD]
    out["n_found"] = len(found)
    out["below_threshold"] = False
    if not found:
        out["empty_reason"] = entry.get("empty_reason") or "no other valid structure in the dataset"
    elif not kept:
        kept = found[:1]
        out["below_threshold"] = True
    out["neighbours"] = []
    for n in kept:
        item = _structure(rows_by_id, n["row_ids"], meta, sets, kind, config, index, query_assay)
        item["similarity"] = n["similarity"]
        if n.get("identity"):
            item["identity"] = n["identity"]
        out["neighbours"].append(item)
    return out
