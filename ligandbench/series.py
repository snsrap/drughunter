"""Series: molecules grouped by Bemis-Murcko scaffold, per-series statistics and an
R-group table (issue #34; contracts C1-C3 of the SAR analysis milestone).

Two entry points, both pure functions of a resolved dataset's metadata and rows:

* :func:`build` groups the structurally eligible molecules (C1: every valid structure,
  whatever its target state) by ``scaffold.murcko_scaffold`` -- the dashboard's own
  policy, so the counts reconcile with its scaffold concentration. It returns, for
  each group, its size and statistics over the *activity-comparable* members only.
* :func:`rgroups` decomposes one series against its scaffold with RDKit's
  ``rdRGroupDecomposition`` and returns one row per compound.

Rules that the answer states rather than assumes:

* A *compound* is one canonical structure (C3); rows with the same structure are its
  replicates. Sizes are given both ways (``n_rows``, ``n_compounds``); a group is a
  "series" by its compound count.
* The empty scaffold (no ring) is a group like any other for counting and statistics,
  labelled "no ring scaffold"; it is not decomposed (there is no core to decompose
  against). Groups with fewer than ``min_size`` compounds are gathered into one
  container that is *not* a series: counts only, no statistics, no decomposition.
* Statistics use exact (``=``) measurements of the confirmed regression target, in one
  assay (C2). A compound's value is the median of its exact replicates in that assay.
  Bounds are counted and never averaged. With the assay undeclared there are no
  statistics, only the reason. Classification gives class counts and the majority class.
* "Best compound" needs a recorded direction. The dataset resolution records none; the
  one direction that the resolution does fix is the ``pki`` transform (pKi, higher is
  more potent), so that is the only case with a best compound.
* Work is bounded: at most :data:`MAX_SERIES` series are listed (the rest are counted
  as ``omitted``) and at most :data:`MAX_RGROUP_COMPOUNDS` compounds are decomposed.

Bump :data:`SERIES_VERSION` when anything here would answer differently for the same
dataset, so a stored result says which definition made it.
"""

from __future__ import annotations

import statistics
from collections import Counter
from typing import Any

from rdkit import Chem
from rdkit.Chem import rdRGroupDecomposition

from .depict import depict
from .errors import BadInput
from .resolve import assay_configuration
from .scaffold import SCAFFOLD_POLICY, murcko_scaffold

__all__ = [
    "SERIES_VERSION",
    "DEFAULT_MIN_SIZE",
    "MIN_RGROUP_COMPOUNDS",
    "MAX_SERIES",
    "MAX_RGROUP_COMPOUNDS",
    "LIMITS",
    "build",
    "rgroups",
    "target_direction",
]

SERIES_VERSION = "1"

DEFAULT_MIN_SIZE = 3
#: An R-group table needs at least this many compounds (issue #34).
MIN_RGROUP_COMPOUNDS = 3
MAX_SERIES = 200
MAX_RGROUP_COMPOUNDS = 500
#: The container lists at most this many of its scaffolds (the count is always complete).
MAX_OTHER_SCAFFOLDS = 25
#: Distinct substituents drawn in one table; beyond it a cell is text only, and says so.
MAX_DRAWN_SUBSTITUENTS = 600

LIMITS = {
    "max_series": MAX_SERIES,
    "max_rgroup_compounds": MAX_RGROUP_COMPOUNDS,
    "max_drawn_substituents": MAX_DRAWN_SUBSTITUENTS,
    "min_rgroup_compounds": MIN_RGROUP_COMPOUNDS,
}

IQR_RULE = (
    "interquartile range: Q3 - Q1, quartiles by linear interpolation between order "
    "statistics (the inclusive method); with one compound all three quartiles are its value"
)

NO_RING = "no ring scaffold"


def target_direction(meta: dict) -> tuple[str | None, str | None]:
    """``(direction, why)``: ``"higher"`` when a larger value is better, else None.

    The resolution records no direction of its own; only the ``pki`` transform implies
    one (pKi = 9 - log10(Ki nM): higher is more potent). Anything else is unknown.
    """
    t = meta.get("target") or {}
    if t.get("kind") != "regression":
        return None, "the target is not a measurement"
    if t.get("transform") == "pki":
        return "higher", "pKi: a higher value is a more potent compound"
    return None, "no direction is recorded for %s" % (t.get("column") or "the target")


# -- grouping ---------------------------------------------------------------------


def _compounds(rows: list[dict]) -> list[dict]:
    """The structurally eligible compounds (C1, C3): one per canonical key, with its rows."""
    by_key: dict[str, list[dict]] = {}
    for r in rows:
        if r.get("smiles") is not None:
            by_key.setdefault(r["smiles"], []).append(r)
    return [
        {"key": k, "rows": rs, "row_id": rs[0]["row_id"]}
        for k, rs in sorted(by_key.items(), key=lambda kv: kv[1][0]["row_id"])
    ]


def _grouped(rows: list[dict]) -> tuple[dict[str, list[dict]], list[dict], int]:
    """``(scaffold -> compounds, unscaffolded compounds, n_valid_rows)``."""
    groups: dict[str, list[dict]] = {}
    failed = []
    for c in _compounds(rows):
        try:
            groups.setdefault(murcko_scaffold(c["key"]), []).append(c)
        except BadInput:
            failed.append(c)
    return groups, failed, sum(1 for r in rows if r.get("smiles") is not None)


def _n_rows(compounds: list[dict]) -> int:
    return sum(len(c["rows"]) for c in compounds)


def build(meta: dict, rows: list[dict], min_size: int = DEFAULT_MIN_SIZE) -> dict:
    """Series of a resolved dataset: ``meta`` and ``rows`` are ``dataset.json`` and
    ``rows.json``. Plain JSON-able; nothing in it grows with a group's size beyond
    the declared limits.
    """
    if not isinstance(min_size, int) or isinstance(min_size, bool) or min_size < 2:
        raise BadInput("the minimum series size must be a whole number of at least 2")
    assay = assay_configuration(meta)
    groups, failed, n_valid = _grouped(rows)

    sizes = sorted((_n_rows(g) for g in groups.values()), reverse=True)
    reconcile = {
        "policy": SCAFFOLD_POLICY,
        "population": "valid_structures",
        "n_structures": n_valid,
        "n_distinct": len(groups),
        "largest_group_size": sizes[0] if sizes else 0,
        "acyclic_rows": _n_rows(groups.get("", [])),
        "n_unscaffolded": _n_rows(failed),
    }

    series, small, empty = [], [], None
    for scaffold, members in groups.items():
        if scaffold == "":
            empty = members
        elif len(members) >= min_size:
            series.append((scaffold, members))
        else:
            small.append((scaffold, members))
    series.sort(key=lambda sg: (-len(sg[1]), -_n_rows(sg[1]), sg[0]))
    listed, omitted = series[:MAX_SERIES], series[MAX_SERIES:]

    out_groups = [_group(s, m, meta, assay, min_size, True) for s, m in listed]
    if empty is not None:
        out_groups.append(_group("", empty, meta, assay, min_size, False))
    small.sort(key=lambda sg: (-len(sg[1]), sg[0]))
    other_compounds = [c for _, m in small for c in m]
    return {
        "version": SERIES_VERSION,
        "scaffold_policy": SCAFFOLD_POLICY,
        "min_size": min_size,
        "assay": assay,
        "target": _target_info(meta),
        "iqr_rule": IQR_RULE,
        "limits": LIMITS,
        "reconcile": reconcile,
        "n_series": len(series),
        "groups": out_groups,
        "omitted": {
            "n_series": len(omitted),
            "n_compounds": sum(len(m) for _, m in omitted),
            "n_rows": sum(_n_rows(m) for _, m in omitted),
            "reason": "only the %d largest series are listed" % MAX_SERIES if omitted else None,
        },
        "other": {
            "label": "other small groups",
            "is_series": False,
            "note": (
                "scaffolds with fewer than %d compounds, gathered for counting only: not a "
                "chemical series, so no statistics and no R-group table" % min_size
            ),
            "n_scaffolds": len(small),
            "n_compounds": len(other_compounds),
            "n_rows": _n_rows(other_compounds),
            "scaffolds": [
                {"scaffold": s, "n_compounds": len(m), "n_rows": _n_rows(m)}
                for s, m in small[:MAX_OTHER_SCAFFOLDS]
            ],
            "scaffolds_truncated": len(small) > MAX_OTHER_SCAFFOLDS,
        },
        "unscaffolded": {"n_compounds": len(failed), "n_rows": _n_rows(failed)},
    }


def _target_info(meta: dict) -> dict | None:
    t = meta.get("target")
    if not t:
        return None
    direction, why = target_direction(meta)
    return {
        "column": t.get("column"),
        "kind": t.get("kind"),
        "units": t.get("output_units"),
        "transform": t.get("transform"),
        "positive_class": t.get("positive_class"),
        "direction": direction,
        "direction_note": why,
    }


def _group(
    scaffold: str, members: list[dict], meta: dict, assay: dict, min_size: int, is_series: bool
) -> dict:
    decomposable = bool(scaffold) and len(members) >= max(min_size, MIN_RGROUP_COMPOUNDS)
    if not scaffold:
        why = "no ring scaffold: there is no core to decompose against"
    elif not decomposable:
        why = "fewer than %d compounds" % MIN_RGROUP_COMPOUNDS
    else:
        why = None
    return {
        "scaffold": scaffold,
        "label": scaffold or NO_RING,
        "empty_scaffold": not scaffold,
        "svg": depict(scaffold, 200, 140) if scaffold else "",
        "is_series": is_series and bool(scaffold),
        "n_compounds": len(members),
        "n_rows": _n_rows(members),
        "decomposable": decomposable,
        "decomposable_reason": why,
        "stats": _stats(members, meta, assay),
    }


# -- statistics -------------------------------------------------------------------


def _quartiles(values: list[float]) -> tuple[float, float, float]:
    if len(values) == 1:
        return values[0], values[0], values[0]
    q1, med, q3 = statistics.quantiles(values, n=4, method="inclusive")
    return q1, med, q3


def _stats(members: list[dict], meta: dict, assay: dict) -> dict:
    """The group's activity summary over comparable members only (C1, C2)."""
    target = meta.get("target")
    if target is None:
        return {"state": "no_target", "reason": "the dataset has no target"}
    if assay["kind"] == "undeclared":
        return {
            "state": "assay_undeclared",
            "reason": "the assay is undeclared, so rows are not assumed comparable: "
            "declare the assay column, or that every row is one assay, to see statistics",
        }
    regression = target.get("kind") == "regression"
    direction, direction_note = target_direction(meta)
    by_assay: dict[str | None, dict[str, dict]] = {}
    unassigned = 0
    for c in members:
        placed = False
        per: dict[str, list[dict]] = {}
        for r in c["rows"]:
            name = r.get("assay") if assay["kind"] == "column" else ""
            if name is None:
                continue
            per.setdefault(name, []).append(r)
            placed = True
        unassigned += 0 if placed else 1
        for name, rs in per.items():
            by_assay.setdefault(name, {})[c["key"]] = {"rows": rs, "row_id": c["row_id"]}

    entries = []
    for name in sorted(by_assay):
        compounds = by_assay[name]
        entry: dict[str, Any] = {"assay": name or None, "n_in_assay": len(compounds)}
        if regression:
            entry.update(_regression_entry(compounds, direction))
        else:
            entry.update(_class_entry(compounds))
        entries.append(entry)
    return {
        "state": "regression" if regression else "classification",
        "n_unassigned": unassigned if assay["kind"] == "column" else None,
        "unassigned_note": "no row has an assay value: compared with nothing"
        if assay["kind"] == "column"
        else None,
        "units": target.get("output_units") if regression else None,
        "direction": direction if regression else None,
        "direction_note": direction_note if regression else None,
        "assays": entries,
    }


def _regression_entry(compounds: dict[str, dict], direction: str | None) -> dict:
    values: dict[str, float] = {}
    censored = missing = 0
    for key, c in compounds.items():
        exact = [r["target"] for r in c["rows"] if r.get("target") is not None]
        if exact:
            values[key] = statistics.median(exact)
        elif any(r.get("censored") for r in c["rows"]):
            censored += 1
        else:
            missing += 1
    out: dict[str, Any] = {"n": len(values), "n_censored": censored, "n_missing": missing}
    if not values:
        return out
    ordered = sorted(values.values())
    q1, med, q3 = _quartiles(ordered)
    out.update(min=ordered[0], q1=q1, median=med, q3=q3, max=ordered[-1], iqr=q3 - q1)
    if direction == "higher":
        best_key = max(values, key=lambda k: (values[k], -compounds[k]["row_id"]))
        out["best"] = {
            "smiles": best_key,
            "row_id": compounds[best_key]["row_id"],
            "value": values[best_key],
        }
    return out


def _class_entry(compounds: dict[str, dict]) -> dict:
    counts: Counter[str] = Counter()
    conflicting = missing = 0
    for c in compounds.values():
        labels = {r["target"] for r in c["rows"] if r.get("target") is not None}
        if not labels:
            missing += 1
        elif len(labels) > 1:
            conflicting += 1  # replicates that disagree: counted, not resolved
        else:
            counts[labels.pop()] += 1
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    top = [k for k, n in ranked if ranked and n == ranked[0][1]]
    return {
        "n": sum(counts.values()),
        "n_missing": missing,
        "n_conflicting": conflicting,
        "classes": [{"label": k, "n": n} for k, n in ranked],
        "majority": top[0] if len(top) == 1 else None,
        "majority_tie": top if len(top) > 1 else None,
    }


# -- R-group decomposition ----------------------------------------------------------

NO_MATCH = "does not contain the series scaffold as a substructure, so it cannot be decomposed"


def _is_hydrogen(smiles: str) -> bool:
    return smiles.startswith("[H][*:") and smiles.count("*") == 1 and "." not in smiles


def rgroups(
    meta: dict,
    rows: list[dict],
    scaffold: str,
    min_size: int = DEFAULT_MIN_SIZE,
    assay_name: str | None = None,
) -> dict:
    """The R-group table of the series whose Murcko scaffold is ``scaffold``.

    One row per compound (replicates aggregated, C3). ``assay_name`` picks the assay of
    the value column when the dataset has several (default: the first by name).
    """
    if not scaffold:
        raise BadInput("no ring scaffold: R-group decomposition is disabled for acyclic molecules")
    assay = assay_configuration(meta)
    groups, _failed, _n = _grouped(rows)
    members = groups.get(scaffold)
    if not members:
        raise BadInput("no compound of this dataset has the scaffold %r" % scaffold[:80])
    need = max(min_size, MIN_RGROUP_COMPOUNDS)
    if len(members) < need:
        raise BadInput(
            "this scaffold has %d compounds; a series needs at least %d, so it is part of "
            "'other small groups' and has no R-group table" % (len(members), need)
        )
    core = Chem.MolFromSmiles(scaffold)
    if core is None:
        raise BadInput("the scaffold %r is not a structure" % scaffold[:80])

    attempted = members[:MAX_RGROUP_COMPOUNDS]
    mols = [Chem.MolFromSmiles(c["key"]) for c in attempted]
    usable = [(c, m) for c, m in zip(attempted, mols, strict=True) if m is not None]
    params = rdRGroupDecomposition.RGroupDecompositionParameters()
    params.removeAllHydrogenRGroups = True
    try:
        decomposed, unmatched = rdRGroupDecomposition.RGroupDecompose(
            [core], [m for _, m in usable], asSmiles=True, asRows=True, options=params
        )
    except Exception as exc:  # RDKit can fail on a molecule it parsed
        raise BadInput("RDKit could not decompose this series: %s" % exc) from None
    gone = set(unmatched)
    matched = [c for i, (c, _) in enumerate(usable) if i not in gone]
    if len(matched) != len(decomposed):
        raise BadInput("RDKit returned %d rows for %d molecules" % (len(decomposed), len(matched)))

    labels = sorted({k for d in decomposed for k in d if k != "Core"}, key=lambda k: (len(k), k))
    out_rows = []
    substituents: dict[str, str] = {}
    for c, d in zip(matched, decomposed, strict=True):
        cells = {}
        for lab in labels:
            smi = d.get(lab)
            if smi is None or _is_hydrogen(smi):
                cells[lab] = None if smi is None else "H"
            else:
                cells[lab] = smi
                substituents.setdefault(smi, "")
        out_rows.append(
            {"smiles": c["key"], "row_ids": [r["row_id"] for r in c["rows"]], **{"cells": cells}}
        )
    for smi in list(substituents)[:MAX_DRAWN_SUBSTITUENTS]:
        substituents[smi] = depict(smi, 110, 80)

    names = sorted(
        {r.get("assay") for c in matched for r in c["rows"] if r.get("assay") is not None}
    )
    chosen = assay_name if assay_name in names else (names[0] if names else None)
    target = meta.get("target")
    comparable = target is not None and assay["kind"] != "undeclared"
    for row, c in zip(out_rows, matched, strict=True):
        row["measurement"] = _measurement(c["rows"], assay, chosen, target) if comparable else None
    out_rows.sort(key=lambda r: r["row_ids"][0])

    unmatched_rows = [
        {
            "smiles": c["key"],
            "row_ids": [r["row_id"] for r in c["rows"]],
            "reason": NO_MATCH,
        }
        for i, (c, _) in enumerate(usable)
        if i in gone
    ]
    unmatched_rows += [
        {
            "smiles": c["key"],
            "row_ids": [r["row_id"] for r in c["rows"]],
            "reason": "the canonical structure did not parse again",
        }
        for c, m in zip(attempted, mols, strict=True)
        if m is None
    ]
    state = "no_target"
    reason = "the dataset has no target"
    if target is not None and not comparable:
        state = "assay_undeclared"
        reason = "the assay is undeclared: declare it to see activity beside the table"
    elif target is not None:
        state, reason = target["kind"], None
    return {
        "version": SERIES_VERSION,
        "scaffold": scaffold,
        "core_svg": depict(scaffold, 200, 140),
        "assay": assay,
        "assay_shown": chosen,
        "assay_choices": names,
        "target": _target_info(meta),
        "state": state,
        "state_reason": reason,
        "n_compounds": len(members),
        "n_attempted": len(attempted),
        "bounded": len(members) > len(attempted),
        "bound_note": (
            "only the first %d of %d compounds (lowest row ids) were decomposed"
            % (len(attempted), len(members))
            if len(members) > len(attempted)
            else None
        ),
        "attachment_points": labels,
        "rows": out_rows,
        "undecomposed": unmatched_rows,
        "substituents": {k: v for k, v in substituents.items() if v},
        "substituents_undrawn": sum(1 for v in substituents.values() if not v),
    }


def _measurement(rs: list[dict], assay: dict, name: str | None, target: dict) -> dict:
    """What the compound's rows say in the chosen assay, for the table's value column."""
    if assay["kind"] == "column":
        rs = [r for r in rs if r.get("assay") == name]
        if not rs:
            return {"state": "other_assay", "n": 0}
    classification = target.get("kind") == "classification"
    labelled = [r["target"] for r in rs if r.get("target") is not None]
    if classification:
        if not labelled:
            return {"state": "missing", "n": 0}
        if len(set(labelled)) > 1:
            return {"state": "conflicting", "n": len(labelled), "labels": sorted(set(labelled))}
        return {"state": "class", "label": labelled[0], "n": len(labelled)}
    if labelled:
        out = {
            "state": "exact",
            "n": len(labelled),
            "value": statistics.median(labelled),
            "min": min(labelled),
            "max": max(labelled),
        }
        return out
    bound = [r for r in rs if r.get("censored")]
    if bound:
        return {"state": "censored", "n": len(bound), "qualifier": bound[0].get("qualifier")}
    return {"state": "missing", "n": 0}
