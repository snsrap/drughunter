"""The fingerprint activity-cliff definition, in one importable place (contract C7).

A cliff is a pair of structures that ECFP4 calls similar and whose measured activity is
very different. This module owns the definition and nothing else: the SALI score, the
thresholds with their defaults, the rules that say which pairs may be compared at all
(contracts C1-C3), and :func:`assess`, which applies them to a prepared fingerprint set
(:mod:`ligandbench.similarity`) and the threshold-pair query's answer.

It is plain Python: no RDKit, no file or process. The fingerprint set and the pair list are
dicts, so a caller that has pairs from another source (the matched-molecular-pair work of
issue #5 will have them) imports :func:`sali`, :class:`Thresholds` and the eligibility
rules from here rather than restating them. When MMP-based cliffs become the primary
definition, this module stays as the shared SALI and threshold code.

The definition (regression):

* similarity: Tanimoto on ECFP4 (the fingerprint set says so, and its settings are recorded);
* activity difference: ``delta`` in the dataset's confirmed scale, between *exact*
  measurements of two different structures in the *same assay*, in the same units;
* ``SALI = |delta| / (1 - similarity)``, ranked high to low. A pair at similarity 1 has no
  finite SALI: it is listed apart, never ranked among cliffs;
* a cliff has ``similarity >= min_similarity`` and ``|delta| >= min_delta``.

Bump :data:`CLIFF_VERSION` when anything here would answer differently for the same input,
so a stored result says which definition made it.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any

__all__ = [
    "CLIFF_VERSION",
    "DEFINITION",
    "DEFAULT_MIN_SIMILARITY",
    "DEFAULT_MIN_DELTA",
    "DEFAULT_LIMIT",
    "MAX_LIMIT",
    "Thresholds",
    "is_pactivity",
    "default_thresholds",
    "sali",
    "assess",
    "REASONS",
]

CLIFF_VERSION = "1"

DEFINITION = {
    "kind": "fingerprint",
    "label": "fingerprint cliff (Tanimoto on ECFP4); not a matched-molecular-pair cliff",
    "similarity": "Tanimoto, ECFP4",
    "score": "SALI = |delta| / (1 - similarity)",
    "delta": "difference of the median exact measurement of each structure, in one assay",
    "version": CLIFF_VERSION,
}

#: Chosen by measurement; the measurement is in docs/ligandbench.md ("Activity cliffs").
DEFAULT_MIN_SIMILARITY = 0.55
#: Log units, for a pActivity target (pKi, pIC50, ...): a hundredfold difference.
DEFAULT_MIN_DELTA = 2.0
DEFAULT_LIMIT = 50
MAX_LIMIT = 500

#: Why a pair is left out of the comparison, in the words shown to the user.
REASONS = {
    "censored": "one measurement is a bound (< or >), not an exact value",
    "no_measurement": "one structure has no measurement in the shared assay",
    "blank_assay": "one structure has no assay value, so it is comparable with nothing",
    "different_assay": "the two structures were not measured in the same assay",
    "different_units": "the two measurements are in different units",
    "no_activity": "one structure has no activity values to compare",
    "inconsistent_label": "the replicates of one structure disagree on the class",
}

_PACTIVITY = re.compile(r"^p[A-Za-z][A-Za-z0-9]*$")


@dataclass(frozen=True)
class Thresholds:
    """The thresholds a result was made under; recorded with it."""

    min_similarity: float
    min_delta: float | None
    min_similarity_default: float = DEFAULT_MIN_SIMILARITY
    min_delta_default: float | None = None

    def as_dict(self) -> dict:
        return asdict(self)


def is_pactivity(target: dict | None) -> bool:
    """Whether the regression target is on a -log10 activity scale (pKi, pIC50, pEC50...),
    where a difference of 1 is tenfold. True for the ``pki`` transform and for a target whose
    confirmed units read ``p<Name>``.
    """
    if not target or target.get("kind") != "regression":
        return False
    if target.get("transform") == "pki":
        return True
    return bool(_PACTIVITY.match(str(target.get("output_units") or "")))


def default_thresholds(target: dict | None) -> Thresholds:
    """The defaults for a target: 2 log units for a pActivity target; for any other scale
    there is no honest default difference, so ``min_delta`` is None and must be said.
    """
    delta = DEFAULT_MIN_DELTA if is_pactivity(target) else None
    return Thresholds(DEFAULT_MIN_SIMILARITY, delta, DEFAULT_MIN_SIMILARITY, delta)


def sali(delta: float, similarity: float) -> float:
    """Structure-activity landscape index, ``|delta| / (1 - similarity)``. There is none at
    similarity 1 (and none above it): the caller lists such pairs apart.
    """
    if not similarity < 1.0:
        raise ValueError("SALI is undefined at similarity 1 (or above)")
    return abs(delta) / (1.0 - similarity)


# -- eligibility (contracts C1-C3) -------------------------------------------------------


def _assays(activity: dict) -> dict:
    return {e["assay"]: e for e in activity.get("assays", [])}


def _regression_candidates(a: dict, b: dict) -> tuple[list[dict], str | None]:
    """The comparable measurements of two structures, one per shared assay, or the reason
    there is none. Only exact measurements in one assay and one scale are comparable.
    """
    if not a.get("available") or not b.get("available"):
        return [], "no_activity"
    if a.get("units") != b.get("units"):
        return [], "different_units"
    ea, eb = _assays(a), _assays(b)
    shared = [k for k in ea if k in eb]
    if not shared:
        if not ea or not eb:
            return [], "blank_assay"
        return [], "different_assay"
    usable, reasons = [], []
    for name in shared:
        x, y = ea[name], eb[name]
        if x["median"] is None or y["median"] is None:
            censored = (x["n"] == 0 and x["n_censored"]) or (y["n"] == 0 and y["n_censored"])
            reasons.append("censored" if censored else "no_measurement")
            continue
        usable.append({"assay": name, "a": x, "b": y})
    if usable:
        return usable, None
    return [], "censored" if "censored" in reasons else "no_measurement"


def _side(entry: dict, row_id: int) -> dict:
    return {
        "row_id": row_id,
        "value": entry["median"],
        "n": entry["n"],
        "spread": entry["spread"],
        "row_ids": entry["exact_row_ids"],
    }


def _label_candidates(
    sa: dict, sb: dict, rows: dict[int, dict], assay_kind: str
) -> tuple[list[dict], str | None]:
    """The class labels of two structures, one per shared assay."""

    def labels(structure: dict) -> dict:
        out: dict[Any, set] = {}
        blank = False
        for rid in structure["row_ids"]:
            r = rows.get(rid)
            if r is None or r.get("target") is None:
                continue
            name = r.get("assay") if assay_kind == "column" else ""
            if assay_kind == "column" and name is None:
                blank = True
                continue
            out.setdefault(name, set()).add(r["target"])
        return {"labels": out, "blank": blank}

    la, lb = labels(sa), labels(sb)
    shared = [k for k in la["labels"] if k in lb["labels"]]
    if not shared:
        if (not la["labels"] and la["blank"]) or (not lb["labels"] and lb["blank"]):
            return [], "blank_assay"
        if not la["labels"] or not lb["labels"]:
            return [], "no_measurement"
        return [], "different_assay"
    out, bad = [], False
    for name in shared:
        x, y = la["labels"][name], lb["labels"][name]
        if len(x) > 1 or len(y) > 1:
            bad = True
            continue
        out.append(
            {
                "assay": name if assay_kind == "column" else None,
                "a": next(iter(x)),
                "b": next(iter(y)),
            }
        )
    if out:
        return out, None
    return [], "inconsistent_label" if bad else "no_measurement"


# -- the assessment ---------------------------------------------------------------------


def _replicated(structures: list[dict], limit: int) -> list[dict]:
    out = []
    for s in structures:
        if len(s["row_ids"]) < 2:
            continue
        act = s.get("activity") or {}
        out.append(
            {
                "row_id": s["row_id"],
                "row_ids": s["row_ids"],
                "assays": [
                    {"assay": e["assay"], "n": e["n"], "median": e["median"], "spread": e["spread"]}
                    for e in act.get("assays", [])
                ],
            }
        )
    return out[:limit]


def _meta_assay(meta: dict) -> dict:
    found = meta.get("assay")
    if isinstance(found, dict) and found.get("kind") in ("single", "column"):
        return {
            "kind": found["kind"],
            "column": found.get("column"),
            "n_blank": found.get("n_blank"),
        }
    return {"kind": "undeclared", "column": None, "n_blank": None}


def _prompt(status: str, reason: str, th: Thresholds, assay: dict) -> dict:
    return {
        "status": status,
        "reason": reason,
        "definition": DEFINITION,
        "thresholds": th.as_dict(),
        "assay": assay,
    }


def assess(
    prepared: dict | None,
    found: dict | None,
    meta: dict,
    *,
    rows: list[dict] | None = None,
    min_similarity: float | None = None,
    min_delta: float | None = None,
    limit: int = DEFAULT_LIMIT,
) -> dict:
    """Apply the definition to a prepared fingerprint set and a threshold-pair answer.

    ``prepared`` is ``fingerprints.json``; ``found`` the ``pairs`` answer for
    ``min_similarity``. Both may be None to ask only whether the view is refused: the answer is
    then one of the refusals below, or ``needs_pairs`` (nothing refuses it: ask for the pairs);
    ``meta`` the dataset's ``dataset.json``; ``rows`` its rows (needed for a classification
    target's labels). The result always carries the definition, the thresholds, the assay
    configuration and the counts, so it says what it is of.

    ``status`` is one of ``no_target`` (no cliff view), ``assay_undeclared`` (the declaration
    prompt), ``needs_threshold`` (a regression scale with no default difference),
    ``needs_pairs``, ``ready`` (regression) or ``ready_labels`` (classification flips).
    """
    target = meta.get("target")
    assay = (prepared or {}).get("assay") or _meta_assay(meta)
    th = default_thresholds(target)
    sim_min = th.min_similarity if min_similarity is None else float(min_similarity)
    if not 0.0 <= sim_min <= 1.0:
        raise ValueError("the minimum similarity must be between 0 and 1")
    delta_min = th.min_delta if min_delta is None else float(min_delta)
    if delta_min is not None and delta_min < 0:
        raise ValueError("the minimum difference cannot be negative")
    th = Thresholds(sim_min, delta_min, th.min_similarity_default, th.min_delta_default)
    limit = max(1, min(int(limit), MAX_LIMIT))

    if target is None:
        return _prompt(
            "no_target", "the dataset has no target, so there is no activity to compare", th, assay
        )
    if assay["kind"] == "undeclared":
        return _prompt(
            "assay_undeclared",
            "the assay is undeclared: rows are not assumed to be comparable. Declare an assay "
            "column, or that every row is one assay, when the dataset is resolved",
            th,
            assay,
        )
    classification = target.get("kind") != "regression"
    if not classification and delta_min is None:
        return _prompt(
            "needs_threshold",
            "the target (%s) is not a pActivity scale, so there is no default minimum difference; "
            "say one in the target's own units" % (target.get("output_units") or "no units"),
            th,
            assay,
        )
    if found is None or prepared is None:
        return _prompt("needs_pairs", "the threshold pairs are needed", th, assay)

    structures = {s["row_id"]: s for s in prepared["structures"]}
    by_row = {r["row_id"]: r for r in (rows or [])}
    if classification and rows is None:
        raise ValueError("the rows are needed for class labels")

    excluded: dict[str, int] = {}
    cliffs: list[dict] = []
    indistinct: list[dict] = []
    same_structure: list[dict] = []
    below = 0
    compared = 0
    for p in found["pairs"]:
        ra, rb = p["a"]["row_id"], p["b"]["row_id"]
        sa, sb = structures.get(ra), structures.get(rb)
        sim = p["similarity"]
        if p.get("identity") == "same_structure":
            # Should not occur (equal structures are one structure), but never rank it.
            same_structure.append({"a": ra, "b": rb, "similarity": sim})
            continue
        if sa is None or sb is None:
            excluded["no_activity"] = excluded.get("no_activity", 0) + 1
            continue
        if classification:
            cands, why = _label_candidates(sa, sb, by_row, assay["kind"])
        else:
            cands, why = _regression_candidates(sa.get("activity") or {}, sb.get("activity") or {})
        if why:
            excluded[why] = excluded.get(why, 0) + 1
            continue
        for c in cands:
            compared += 1
            if classification:
                entry = {
                    "a": {"row_id": ra, "label": c["a"]},
                    "b": {"row_id": rb, "label": c["b"]},
                    "assay": c["assay"],
                    "similarity": sim,
                    "flip": c["a"] != c["b"],
                }
                if not entry["flip"]:
                    below += 1
                elif sim >= 1.0:
                    indistinct.append(entry)
                else:
                    cliffs.append(entry)
                continue
            xa, xb = _side(c["a"], ra), _side(c["b"], rb)
            hi, lo = (xb, xa) if xb["value"] > xa["value"] else (xa, xb)
            delta = hi["value"] - lo["value"]
            entry = {
                "high": hi,
                "low": lo,
                "assay": c["assay"],
                "similarity": sim,
                "delta": delta,
            }
            if sim >= 1.0:
                entry["identity"] = p.get("identity")
                indistinct.append(entry)
            elif delta >= delta_min:
                entry["sali"] = sali(delta, sim)
                cliffs.append(entry)
            else:
                below += 1

    if classification:
        cliffs.sort(key=lambda e: (-e["similarity"], e["a"]["row_id"], e["b"]["row_id"]))
        indistinct.sort(key=lambda e: (e["a"]["row_id"], e["b"]["row_id"]))
    else:
        cliffs.sort(key=lambda e: (-e["sali"], e["low"]["row_id"], e["high"]["row_id"]))
        indistinct.sort(key=lambda e: (-e["delta"], e["low"]["row_id"], e["high"]["row_id"]))

    n_in = len(found["pairs"])
    truncated = bool(found.get("truncated"))
    incomplete = bool(found.get("incomplete"))
    return {
        "status": "ready_labels" if classification else "ready",
        "definition": DEFINITION,
        "thresholds": th.as_dict(),
        "assay": assay,
        "units": None if classification else target.get("output_units"),
        "target": {"column": target.get("column"), "kind": target.get("kind")},
        "settings": prepared.get("settings"),
        # The part of the threshold-pair answer this is made from. Pairs come ranked by
        # similarity, so a truncated answer leaves out the lowest-similarity qualifying pairs.
        "candidates": {
            "total_qualifying": found.get("total"),
            "total_is": found.get("total_is"),
            "examined": n_in,
            "truncated": truncated,
            "incomplete": incomplete,
            "complete": not (truncated or incomplete),
            "work": found.get("examined"),
        },
        "counts": {
            "pairs_compared": compared,
            "cliffs": len(cliffs),
            "not_a_cliff": below,
            "indistinguishable": len(indistinct),
            "excluded": dict(sorted(excluded.items())),
            "excluded_total": sum(excluded.values()),
            "same_structure": len(same_structure),
            "replicated_structures": sum(
                1 for s in prepared["structures"] if len(s["row_ids"]) > 1
            ),
        },
        "reasons": {k: REASONS[k] for k in sorted(excluded)},
        "limit": limit,
        "shown": min(limit, len(cliffs)),
        "cliffs": cliffs[:limit],
        "indistinguishable": indistinct[:limit],
        "same_structure": {
            "pairs": same_structure[:limit],
            "replicated": _replicated(prepared["structures"], limit),
        },
    }
