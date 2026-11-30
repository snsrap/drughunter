"""The chemical-space map: a layout of the prepared fingerprints and, apart from it, the
colours of its points.

Two kept things, never one:

* **The layout** is ligandbench's (``space``): a PCA of the fingerprint bits, fitted on
  every structurally eligible molecule up to a bound and on a seeded sample above it
  (the rest projected). It is named by a hash of the fingerprints it was made from
  (dataset hash, assay configuration, fingerprint settings, versions), the seed, the fit
  bound and the layout's own versions, and kept beside them. It needs the prepared
  fingerprints and nothing pairwise, so it is available above the size a neighbour or
  threshold-pair query is refused at (contracts C1 and C4).
* **The colours** are about rows, not geometry: the target, a model's prediction or the
  residual, joined to the layout's points by row id. They are named by the layout, the
  mode and, for a prediction or residual, the prediction set (which names the model and
  its checksum), and each carries its own scale. Switching model reads or makes another
  kept answer; nothing of one model's colours or range is reused for another (C5).

This module reads files and rows; it knows no molecule and never imports RDKit.
"""

from __future__ import annotations

import hashlib
import json
import os
import statistics
import threading
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from . import export
from .assay import assay_configuration
from .errors import BadRequest, Conflict, NotFound, ToolUnavailable

__all__ = ["SpaceMap", "layout_key", "colour_key"]

COLOUR_VERSION = "1"
#: The production model is refitted on every eligible row of its training data (C5).
HELD_OUT = "Predictions are not held-out unless the model's training data excludes the molecule."
MODES = ("target", "prediction", "residual")
#: The states of a point's colour: a value, a censored bound, no value, not comparable.
VALUE, CENSORED, MISSING, UNAVAILABLE = "v", "c", "m", "x"


def _digest(*parts: Any) -> str:
    return hashlib.sha256(
        json.dumps(parts, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def layout_key(fp_key: str, seed: int, max_fit: int, versions: Mapping[str, Any]) -> str:
    """The name of a layout: its fingerprints (dataset hash, assay, settings, versions),
    its seed and fit bound, and the layout's own versions and settings.
    """
    return _digest(
        "space-layout",
        fp_key,
        int(seed),
        int(max_fit),
        versions.get("space"),
        versions.get("settings"),
        versions.get("ligandbench"),
        versions.get("rdkit"),
    )[:24]


def colour_key(layout: str, mode: str, prediction: Mapping[str, Any] | None) -> str:
    """The name of a colouring: the layout, the mode and, for a model, the prediction set
    (its key holds the experiment id and model checksum) and when it was made.
    """
    who = (
        None
        if prediction is None
        else (
            prediction.get("key"),
            (prediction.get("experiment") or {}).get("id"),
            (prediction.get("experiment") or {}).get("checksum"),
            (prediction.get("experiment") or {}).get("target"),
            prediction.get("created_utc"),
        )
    )
    return _digest("space-colour", layout, mode, who, COLOUR_VERSION)[:24]


class SpaceMap:
    """Lays out and colours a dataset's prepared fingerprints.

    ``tool`` is the ``Ligandbench`` adapter (``space_unavailable``, ``space_versions``,
    ``space``); ``datasets`` the dataset store; ``similarity`` the fingerprint service
    that owns the prepared set (``fingerprints_ready``).
    """

    name = "space"

    def __init__(self, tool, datasets, similarity):
        self.tool, self.datasets, self.similarity = tool, datasets, similarity
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    # -- what this server can do ------------------------------------------------
    def describe(self) -> dict:
        reason = self.tool.space_unavailable()
        versions = self.tool.space_versions() if reason is None else {}
        return {
            "available": reason is None,
            "reason": reason or "",
            "settings": versions.get("settings"),
            "limits": versions.get("limits"),
        }

    def _versions(self) -> dict:
        reason = self.tool.space_unavailable()
        if reason:
            raise ToolUnavailable("the map is not available: %s" % reason, "ligandbench")
        versions = self.tool.space_versions()
        if not all(versions.get(k) for k in ("ligandbench", "rdkit", "space", "settings")):
            raise ToolUnavailable(
                "ligandbench did not report the versions a layout is made under", "ligandbench"
            )
        return versions

    def _lock(self, key: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(key, threading.Lock())

    # -- files ----------------------------------------------------------------------
    @staticmethod
    def _read(path: Path) -> dict | None:
        try:
            out = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return out if isinstance(out, dict) else None

    @staticmethod
    def _write(path: Path, payload: Mapping[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + "." + uuid.uuid4().hex[:6] + ".tmp")
        tmp.write_text(json.dumps(payload, allow_nan=False), encoding="utf-8")
        os.replace(tmp, path)

    def _base(self, dataset_id: str) -> tuple[str, dict, Path]:
        """The prepared fingerprints' key, summary and the directory the map lives in."""
        key, summary, directory = self.similarity.fingerprints_ready(dataset_id)
        return key, summary, directory / "space"

    # -- the layout ----------------------------------------------------------------------
    def layout(self, dataset_id: str, seed: int | None = None, max_fit: int | None = None) -> dict:
        """The kept layout for these settings, made if there is none. Needs the prepared
        fingerprints (they are not started here); not bounded by the pairwise size limit.
        """
        versions = self._versions()
        limits = versions.get("limits") or {}
        top = int(limits.get("max_fit", 0))
        if not top:
            raise ToolUnavailable("ligandbench declares no fit bound for the map", "ligandbench")
        seed = 0 if seed is None else seed
        max_fit = top if max_fit is None else min(max_fit, top)
        if max_fit < 3:
            raise BadRequest("max_fit must be at least 3")
        meta = self.datasets.get(dataset_id)
        fp_key, _summary, base = self._base(dataset_id)
        key = layout_key(fp_key, seed, max_fit, versions)
        path = base / ("layout-%s.json" % key)
        with self._lock(key):
            found = self._read(path)
            cache = "hit"
            if found is None or found.get("key") != key:
                cache = "miss"
                fp_path = base.parent / "fingerprints.json"
                made = self.tool.space(str(fp_path), seed, max_fit)
                if made.get("dataset_hash") != meta.get("content_hash"):
                    raise Conflict("the layout is of another dataset than the one asked for")
                found = {
                    **made,
                    "key": key,
                    "fingerprints": fp_key,
                    "assay": assay_configuration(meta),
                    "versions": {k: versions.get(k) for k in ("ligandbench", "rdkit", "space")},
                }
                self._write(path, found)
        return {**found, "cache": cache}

    def _kept_layout(self, dataset_id: str, key: str) -> dict:
        if not isinstance(key, str) or not key.isalnum():
            raise BadRequest("name a layout by its key")
        _fp, _summary, base = self._base(dataset_id)
        found = self._read(base / ("layout-%s.json" % key))
        if found is None or found.get("key") != key:
            raise NotFound("no layout %s is kept for this dataset; ask for the layout first" % key)
        return found

    def structures_matching(
        self, dataset_id: str, layout: str, matched_rows: Sequence[int] | None
    ) -> dict:
        """Which of a layout's points hold a row among ``matched_rows`` (None: every row).
        The grid's filter dims the others; it removes nothing from the map.
        """
        found = self._kept_layout(dataset_id, layout)
        if found.get("status") != "ok":
            return {"layout": layout, "all": True, "matched": [], "n_points": 0}
        n = len(found["row_ids"])
        if matched_rows is None:
            return {"layout": layout, "all": True, "matched": [], "n_points": n}
        wanted = set(matched_rows)
        hit = [i for i, rids in enumerate(found["row_ids"]) if wanted.intersection(rids)]
        return {"layout": layout, "all": len(hit) == n, "matched": hit, "n_points": n}

    # -- the colours -------------------------------------------------------------------------
    def colour(
        self, dataset_id: str, layout: str, mode: str, prediction_set: str | None = None
    ) -> dict:
        """The colouring of a layout's points by target, a model's prediction or its residual.

        Its own kept answer, named by the layout, the mode and the prediction set; it
        carries its own scale. Where a colouring cannot be made (no target, a residual
        that is not comparable) the answer is ``available: false`` with the reason.
        """
        if mode not in MODES:
            raise BadRequest("mode must be one of %s" % ", ".join(MODES))
        lay = self._kept_layout(dataset_id, layout)
        meta = self.datasets.get(dataset_id)
        if lay.get("status") != "ok":
            return self._no(layout, mode, lay.get("message") or "there is no layout")
        target = meta.get("target")
        if target is None:
            return self._no(layout, mode, "the dataset has no target: the map shows layout only")
        kept = None
        if mode != "target":
            if not prediction_set:
                raise BadRequest("name the prediction set (a model's predictions) to colour by")
            kept = self.datasets.prediction(dataset_id, prediction_set)
            if kept is None:
                raise NotFound("no such set of predictions %r on this dataset" % prediction_set)
        key = colour_key(layout, mode, kept)
        _fp, _summary, base = self._base(dataset_id)
        path = base / ("colour-%s.json" % key)
        found = self._read(path)
        if found is not None and found.get("key") == key:
            return {**found, "cache": "hit"}
        out = self._make_colour(meta, lay, mode, kept)
        out = {**out, "key": key, "layout": layout, "mode": mode}
        if out["available"]:
            self._write(path, out)
        return {**out, "cache": "miss"}

    @staticmethod
    def _no(layout: str, mode: str, reason: str) -> dict:
        return {
            "schema": "space-colour-v1",
            "key": None,
            "layout": layout,
            "mode": mode,
            "available": False,
            "reason": reason,
            "cache": "none",
        }

    def _make_colour(self, meta: dict, lay: dict, mode: str, kept: dict | None) -> dict:
        rows = {r["row_id"]: r for r in self.datasets.rows(meta["dataset_id"])}
        groups = [[rows[i] for i in rids if i in rows] for rids in lay["row_ids"]]
        assay = assay_configuration(meta)
        target = meta["target"]
        if target.get("kind") != "regression":
            return self._classes(meta, groups, mode, kept)
        units = target.get("output_units") or ""
        measured = [_measurement(g, assay) for g in groups]
        if mode == "target":
            return _regression(
                measured,
                label="%s%s" % (target.get("column"), " (%s)" % units if units else ""),
                units=units,
                caveat=_caveat(assay, groups),
                model=None,
            )
        exp = kept["experiment"]
        model = {
            "experiment_id": exp["id"],
            "name": exp.get("name"),
            "checksum": exp.get("checksum"),
            "prediction_set": kept["key"],
        }
        outputs = {o["name"]: o for o in kept["outputs"]}
        if mode == "prediction" and "value" not in outputs:
            return self._classes(meta, groups, mode, kept)
        if "value" not in outputs:
            return self._no_residual("a classification model predicts a class: no subtraction")
        out = outputs["value"]
        punits = out.get("units") or ""
        predicted = [_prediction(g, kept, out["key"]) for g in groups]
        if mode == "prediction":
            return _regression(
                predicted,
                label="predicted %s by %s%s"
                % (
                    (exp.get("target") or {}).get("column") or "target",
                    exp.get("name"),
                    " (%s)" % punits if punits else "",
                ),
                units=punits,
                caveat="Predictions, not measurements. Not a statement about held-out data.",
                model=model,
            )
        why = export.residual_unavailable(meta, exp, punits)
        if why:
            return self._no_residual(why)
        return _residual(
            predicted,
            measured,
            units=punits,
            label="prediction − measurement (%s)" % (punits or "no units"),
            caveat=(_caveat(assay, groups) + " " + HELD_OUT).strip(),
            model=model,
        )

    @staticmethod
    def _no_residual(reason: str) -> dict:
        return {
            "schema": "space-colour-v1",
            "available": False,
            "reason": "no residual: " + reason,
        }

    def _classes(self, meta: dict, groups: list[list[dict]], mode: str, kept: dict | None) -> dict:
        target = meta["target"]
        if mode == "residual":
            return self._no_residual(
                "the target is a class: predicted and measured classes are not subtracted"
            )
        if mode == "target":
            classes = [str(c) for c in meta.get("classes") or []]
            index = {c: i for i, c in enumerate(classes)}
            cells = []
            for g in groups:
                labels = {str(r["target"]) for r in g if r.get("target") is not None}
                if not labels:
                    cells.append((MISSING, None, "no class given"))
                elif len(labels) > 1:
                    cells.append(
                        (
                            UNAVAILABLE,
                            None,
                            "rows of this structure disagree: " + ", ".join(sorted(labels)),
                        )
                    )
                else:
                    cells.append((VALUE, index[labels.pop()], None))
            return _categorical(cells, classes, "%s (class)" % target.get("column"), "", None)
        exp = kept["experiment"]
        model = {
            "experiment_id": exp["id"],
            "name": exp.get("name"),
            "checksum": exp.get("checksum"),
            "prediction_set": kept["key"],
        }
        klass = next((o for o in kept["outputs"] if o["name"] == "class"), None)
        if klass is None:
            return {
                "schema": "space-colour-v1",
                "available": False,
                "reason": "the model predicts a number, the dataset's target is a class",
            }
        probs = [o["class"] for o in kept["outputs"] if "class" in o]
        classes = [str(c) for c in probs]
        index = {c: i for i, c in enumerate(classes)}
        cells = []
        for g in groups:
            got = next(
                (
                    kept["values"][str(r["row_id"])][klass["key"]]
                    for r in g
                    if str(r["row_id"]) in kept["values"]
                ),
                None,
            )
            if got is None:
                why = next(
                    (
                        kept["errors"][str(r["row_id"])]
                        for r in g
                        if str(r["row_id"]) in kept["errors"]
                    ),
                    "no prediction",
                )
                cells.append((MISSING, None, "no prediction: %s" % why))
            else:
                cells.append((VALUE, index.get(str(got)), None))
        return _categorical(
            cells,
            classes,
            "predicted class by %s" % exp.get("name"),
            "Predictions, not measurements.",
            model,
        )


# -- what a point's rows say -----------------------------------------------------------------
def _measurement(rows: list[dict], assay: dict) -> tuple[str, float | None, str | None]:
    """``(state, value, note)`` of one structure's measurements: the median of its exact
    values when they are one assay's (contract C3), else why there is no single value.
    """
    exact = [r for r in rows if r.get("target") is not None and not r.get("censored")]
    if exact:
        if len(exact) == 1:
            return VALUE, float(exact[0]["target"]), None
        if assay["kind"] == "undeclared":
            return (
                UNAVAILABLE,
                None,
                "%d measurements and the assay is undeclared: not aggregated" % len(exact),
            )
        if assay["kind"] == "column":
            names = {r.get("assay") for r in exact}
            if None in names or len(names) > 1:
                return (
                    UNAVAILABLE,
                    None,
                    "%d measurements from different or unnamed assays: not aggregated" % len(exact),
                )
        return VALUE, float(statistics.median(float(r["target"]) for r in exact)), None
    bounds = [r for r in rows if r.get("censored")]
    if bounds:
        shown = sorted(
            {str(r.get("target_source") or r.get("qualifier") or "bound") for r in bounds}
        )
        return CENSORED, None, "bound " + ", ".join(shown) + ": not exact"
    return MISSING, None, "no measurement"


def _prediction(rows: list[dict], kept: dict, key: str) -> tuple[str, float | None, str | None]:
    got = [
        kept["values"][str(r["row_id"])][key] for r in rows if str(r["row_id"]) in kept["values"]
    ]
    if got:
        return VALUE, float(statistics.median(got)), None
    why = next(
        (kept["errors"][str(r["row_id"])] for r in rows if str(r["row_id"]) in kept["errors"]), None
    )
    return MISSING, None, "no prediction: %s" % (why or "the model made none")


def _caveat(assay: dict, groups: list[list[dict]]) -> str:
    if assay["kind"] == "undeclared":
        return "The assay is undeclared: values of different rows are not assumed comparable."
    if assay["kind"] == "column":
        names = {r.get("assay") for g in groups for r in g if r.get("assay")}
        if len(names) > 1:
            return (
                "Values come from %d assays; colours are comparable only within one assay."
                % len(names)
            )
    return ""


def _counts(states: list[str]) -> dict:
    return {
        "value": states.count(VALUE),
        "censored": states.count(CENSORED),
        "missing": states.count(MISSING),
        "unavailable": states.count(UNAVAILABLE),
    }


def _pack(cells: list[tuple[str, Any, str | None]]) -> dict:
    states = [c[0] for c in cells]
    return {
        "state": "".join(states),
        "value": [None if c[1] is None else round(float(c[1]), 6) for c in cells],
        "notes": {str(i): c[2] for i, c in enumerate(cells) if c[2]},
        "n_points": _counts(states),
    }


def _regression(cells, *, label, units, caveat, model) -> dict:
    """A continuous colouring. Its range is that of the values it colours: censored
    points (a distinct marker) and missing ones (grey) take no part in it.
    """
    values = [c[1] for c in cells if c[0] == VALUE]
    out = {
        "schema": "space-colour-v1",
        "available": True,
        "kind": "regression",
        "label": label,
        "units": units,
        "caveat": caveat,
        "model": model,
        "scale": {"min": min(values), "max": max(values), "diverging": False} if values else None,
        **_pack(cells),
    }
    if not values:
        out["reason"] = "no point has an exact value to colour by"
    return out


def _residual(predicted, measured, *, units, label, caveat, model) -> dict:
    """Prediction minus measurement per point, on a scale symmetric about zero that
    belongs to this model alone.
    """
    cells: list[tuple[str, Any, str | None]] = []
    for p, m in zip(predicted, measured, strict=True):
        if p[0] == VALUE and m[0] == VALUE:
            cells.append((VALUE, p[1] - m[1], None))
        elif p[0] != VALUE:
            cells.append((MISSING, None, p[2]))
        elif m[0] == CENSORED:
            cells.append((CENSORED, None, "residual unavailable: the measurement is a bound"))
        else:
            cells.append((m[0], None, "residual unavailable: " + (m[2] or "no exact measurement")))
    values = [c[1] for c in cells if c[0] == VALUE]
    reach = max((abs(v) for v in values), default=0.0)
    return {
        "schema": "space-colour-v1",
        "available": True,
        "kind": "regression",
        "label": label,
        "units": units,
        "caveat": caveat,
        "model": model,
        "scale": {"min": -reach, "max": reach, "diverging": True} if values else None,
        **_pack(cells),
    }


def _categorical(cells, classes, label, caveat, model) -> dict:
    return {
        "schema": "space-colour-v1",
        "available": True,
        "kind": "classification",
        "label": label,
        "units": "",
        "caveat": caveat,
        "model": model,
        "classes": classes,
        "scale": None,
        **_pack(cells),
    }
