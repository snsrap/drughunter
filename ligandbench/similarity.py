"""Pairwise similarity over one set of fingerprints: the service behind neighbours,
cliffs, series and the map (contracts C1-C4 of the SAR analysis milestone).

Three things, in the order they depend on each other:

1. :func:`prepare` -- ECFP4 (binary Morgan, radius 2, 2048 bits) for every row with a
   structure, from the canonical SMILES the dataset already holds. Rows with the same
   canonical key are **one structure** (contract C3): its ``row_ids`` list every
   source row, and its ``activity`` aggregates the replicates *within one assay*
   (median, n, spread, and the contributing row ids). Rows with no structure get no
   entry and a reason. Nothing here is pairwise, so the map can use it alone.
2. :func:`neighbours` -- the ranked top-k of a molecule: its own, directional list,
   self excluded, ties broken by row id. The nearest neighbour is always the first
   entry whatever its score; with no other structure the answer says so.
3. :func:`pairs` -- every pair with similarity >= t, each unordered pair once,
   ranked before it is limited, with the total qualifying and an explicit
   ``incomplete`` when the work limit stopped the search.

Similarity is the Tanimoto coefficient of two bit sets, c / (a + b - c). It is
symmetric, so a pair is stored once with the lower row id first. A pair scoring 1.0
is two *different* structures (equal ones were merged above), so it is reported as
``indistinguishable_by_ecfp4``, never as a duplicate; true duplicates are the
structures with several ``row_ids``.

Bump :data:`SIMILARITY_VERSION` when anything here would answer differently for the
same dataset, so a stored result says which definition made it.
"""

from __future__ import annotations

import heapq
import statistics
from typing import Any

from rdkit import Chem, DataStructs, rdBase
from rdkit.Chem import rdFingerprintGenerator

from .errors import BadInput
from .resolve import assay_configuration

__all__ = [
    "SIMILARITY_VERSION",
    "SETTINGS",
    "LIMITS",
    "DEFAULT_K",
    "prepare",
    "neighbours",
    "pairs",
    "tanimoto",
    "check_size",
]

SIMILARITY_VERSION = "1"
SCHEMA = "similarity-fingerprints-v1"

#: The fingerprint, recorded with every prepared set and part of its cache key.
SETTINGS = {
    "fingerprint": "ECFP4",
    "algorithm": "Morgan",
    "radius": 2,
    "n_bits": 2048,
    "counts": False,
    "chirality": False,
    "similarity": "Tanimoto",
}

DEFAULT_K = 10
MAX_K = 100

#: Declared work limits, chosen by measurement (see the pull request). ``max_structures``
#: refuses a pairwise query above it; ``pair_work`` is the most pair comparisons one query
#: examines before it answers ``incomplete``; ``max_results`` caps the pairs returned.
LIMITS = {
    "max_structures": 40_000,
    "pair_work": 200_000_000,
    "max_results": 5_000,
    "default_results": 500,
    "max_k": MAX_K,
}

SAME_STRUCTURE = "same_structure"
FP_EQUAL = "indistinguishable_by_ecfp4"

NO_STRUCTURE = "no valid structure"


def tanimoto(a: Any, b: Any) -> float:
    """The Tanimoto coefficient of two RDKit bit vectors."""
    return DataStructs.TanimotoSimilarity(a, b)


def _generator():
    return rdFingerprintGenerator.GetMorganGenerator(
        radius=SETTINGS["radius"], fpSize=SETTINGS["n_bits"]
    )


# -- preparation ---------------------------------------------------------------


def prepare(meta: dict, rows: list[dict]) -> dict:
    """The fingerprint set of a resolved dataset (its ``dataset.json`` and rows).

    A plain JSON-able dict (``schema`` ``similarity-fingerprints-v1``): the settings and
    versions it was made under, the dataset hash and assay configuration it belongs to,
    ``structures`` in order of their lowest row id, and ``skipped`` rows with a reason.
    """
    assay = assay_configuration(meta)
    gen = _generator()
    by_key: dict[str, list[dict]] = {}
    skipped = []
    for r in rows:
        if r.get("smiles") is None:
            skipped.append(
                {"row_id": r["row_id"], "reason": r.get("structure_error") or NO_STRUCTURE}
            )
        else:
            by_key.setdefault(r["smiles"], []).append(r)

    structures = []
    failed = []
    for key, group in sorted(by_key.items(), key=lambda kv: kv[1][0]["row_id"]):
        mol = Chem.MolFromSmiles(key)
        if mol is None:  # canonical SMILES that RDKit will not read back
            for r in group:
                failed.append(
                    {"row_id": r["row_id"], "reason": "the canonical structure did not parse"}
                )
            continue
        fp = gen.GetFingerprint(mol)
        structures.append(
            {
                "key": key,
                "row_id": group[0]["row_id"],
                "row_ids": [r["row_id"] for r in group],
                "n_bits_on": fp.GetNumOnBits(),
                "fp": DataStructs.BitVectToFPSText(fp),
                "activity": _activity(group, meta, assay),
            }
        )
    skipped.extend(failed)
    skipped.sort(key=lambda s: s["row_id"])
    n_valid_rows = sum(len(s["row_ids"]) for s in structures)
    return {
        "schema": SCHEMA,
        "version": SIMILARITY_VERSION,
        "settings": dict(SETTINGS),
        "rdkit": rdBase.rdkitVersion,
        "dataset_hash": meta.get("content_hash"),
        "assay": assay,
        "n_rows": len(rows),
        "n_rows_with_structure": n_valid_rows,
        "n_structures": len(structures),
        "n_replicated_structures": sum(len(s["row_ids"]) > 1 for s in structures),
        "n_blank_assay_rows": _blank_assay_rows(rows, assay),
        "skipped": skipped,
        "structures": structures,
    }


def _blank_assay_rows(rows: list[dict], assay: dict) -> int | None:
    if assay["kind"] != "column":
        return None
    return sum(1 for r in rows if r.get("smiles") is not None and r.get("assay") is None)


def _activity(group: list[dict], meta: dict, assay: dict) -> dict:
    """What the rows of one structure say about activity, aggregated per assay.

    Only exact measurements of one regression target in one assay are aggregated
    (contract C1/C2); censored values are counted and never averaged. With the assay
    undeclared, or no regression target, there is nothing to aggregate and the reason
    is given instead.
    """
    target = meta.get("target")
    if target is None:
        return {"available": False, "reason": "the dataset has no target"}
    if target.get("kind") != "regression":
        return {"available": False, "reason": "the target is a class, not a measurement"}
    if assay["kind"] == "undeclared":
        return {
            "available": False,
            "reason": "the assay is undeclared, so rows are not assumed comparable",
        }
    groups: dict[str | None, list[dict]] = {}
    for r in group:
        groups.setdefault(r.get("assay") if assay["kind"] == "column" else "", []).append(r)
    out = []
    unassigned = []
    for name, rs in groups.items():
        if assay["kind"] == "column" and name is None:
            unassigned = [r["row_id"] for r in rs]
            continue
        exact = [r for r in rs if r.get("target") is not None and not r.get("censored")]
        values = [r["target"] for r in exact]
        entry: dict[str, Any] = {
            "assay": name if assay["kind"] == "column" else None,
            "n": len(values),
            "n_censored": sum(1 for r in rs if r.get("censored")),
            "row_ids": [r["row_id"] for r in rs],
            "exact_row_ids": [r["row_id"] for r in exact],
            "median": statistics.median(values) if values else None,
            "spread": {"min": min(values), "max": max(values)} if values else None,
        }
        out.append(entry)
    out.sort(key=lambda e: (e["assay"] is None, e["assay"] or ""))
    return {
        "available": True,
        "units": target.get("output_units"),
        "assays": out,
        "unassigned_row_ids": unassigned,
    }


# -- loading -------------------------------------------------------------------


class Set:
    """A prepared set, read back: the structures and their bit vectors."""

    def __init__(self, data: dict):
        if not isinstance(data, dict) or data.get("schema") != SCHEMA:
            raise BadInput("not a fingerprint set this build can read")
        self.data = data
        self.structures: list[dict] = data["structures"]
        self.fps = [DataStructs.CreateFromFPSText(s["fp"]) for s in self.structures]
        self.index_of_row: dict[int, int] = {}
        for i, s in enumerate(self.structures):
            for rid in s["row_ids"]:
                self.index_of_row[rid] = i
        self.skipped = {s["row_id"]: s["reason"] for s in data["skipped"]}

    def __len__(self) -> int:
        return len(self.structures)


def check_size(n_structures: int) -> str | None:
    """Why a pairwise query is refused for this many structures, or None."""
    if n_structures > LIMITS["max_structures"]:
        return (
            "%d distinct structures is above the %d a pairwise query is run for; "
            "fingerprints are still prepared" % (n_structures, LIMITS["max_structures"])
        )
    return None


def _identity(a: dict, b: dict, score: float) -> str | None:
    if score < 1.0:
        return None
    return SAME_STRUCTURE if a["key"] == b["key"] else FP_EQUAL


# -- neighbours ----------------------------------------------------------------


def neighbours(prepared: dict | Set, row_ids: list[int], k: int = DEFAULT_K) -> dict:
    """The ranked neighbours of each row in ``row_ids``.

    One entry per row: its own top-``k`` (at most ``k``), best first, ties broken by
    the other structure's lowest row id; self is never in it, and incoming edges (a
    molecule that lists this one, but is not among its own top-k) are not merged in.
    The first entry is the unconditional nearest neighbour, kept however low its
    score; if there is no other structure the entry is ``nearest: None`` with
    ``empty_reason``. A row with no valid structure has no neighbours and its reason.
    """
    if not isinstance(k, int) or isinstance(k, bool) or not 1 <= k <= MAX_K:
        raise BadInput("k must be a whole number from 1 to %d" % MAX_K)
    s = prepared if isinstance(prepared, Set) else Set(prepared)
    refused = check_size(len(s))
    if refused:
        raise BadInput(refused)
    out = []
    for rid in row_ids:
        i = s.index_of_row.get(rid)
        if i is None:
            if rid not in s.skipped:
                raise BadInput("the dataset has no row %s" % rid)
            out.append(
                {
                    "row_id": rid,
                    "status": "no_structure",
                    "reason": s.skipped[rid],
                    "neighbours": [],
                    "nearest": None,
                }
            )
            continue
        me = s.structures[i]
        found = _top_k(s, i, k)
        entry = {
            "row_id": rid,
            "status": "ok",
            "structure_row_id": me["row_id"],
            "same_structure_row_ids": [r for r in me["row_ids"] if r != rid],
            "neighbours": found,
            "nearest": found[0] if found else None,
            "k": k,
        }
        if not found:
            entry["empty_reason"] = "no other valid structure in this dataset"
        out.append(entry)
    return {
        "settings": s.data["settings"],
        "n_structures": len(s),
        "k": k,
        "results": out,
    }


def _top_k(s: Set, i: int, k: int) -> list[dict]:
    sims = DataStructs.BulkTanimotoSimilarity(s.fps[i], s.fps)
    best = heapq.nsmallest(
        k,
        ((-v, s.structures[j]["row_id"], j) for j, v in enumerate(sims) if j != i),
    )
    me = s.structures[i]
    result = []
    for neg, _, j in best:
        other = s.structures[j]
        item = {
            "row_id": other["row_id"],
            "row_ids": other["row_ids"],
            "similarity": -neg,
        }
        flag = _identity(me, other, -neg)
        if flag:
            item["identity"] = flag
        result.append(item)
    return result


# -- threshold pairs -------------------------------------------------------------


def pairs(
    prepared: dict | Set,
    threshold: float,
    *,
    max_results: int | None = None,
    work_limit: int | None = None,
) -> dict:
    """Every pair of structures with similarity >= ``threshold``.

    Pairs are ranked (highest similarity first, then the two row ids) *before* the
    ``max_results`` limit is applied, and ``total`` counts all that qualify in the part
    examined. The search goes structure by structure in row-id order, each against the
    ones after it; when ``work_limit`` pair comparisons would be exceeded it stops
    between structures and says ``incomplete`` with how far it got, never silently.
    A lower threshold is a new query: nothing here reuses a result that discarded pairs.
    """
    if isinstance(threshold, bool) or not isinstance(threshold, (int, float)):
        raise BadInput("the threshold must be a number")
    if not 0.0 <= threshold <= 1.0:
        raise BadInput("the threshold must be between 0 and 1")
    max_results = LIMITS["default_results"] if max_results is None else max_results
    if not isinstance(max_results, int) or not 1 <= max_results <= LIMITS["max_results"]:
        raise BadInput("max_results must be a whole number from 1 to %d" % LIMITS["max_results"])
    work_limit = LIMITS["pair_work"] if work_limit is None else min(work_limit, LIMITS["pair_work"])
    s = prepared if isinstance(prepared, Set) else Set(prepared)
    refused = check_size(len(s))
    if refused:
        raise BadInput(refused)

    n = len(s)
    total_pairs = n * (n - 1) // 2
    kept: list[tuple[float, int, int, int, int]] = []  # (-sim, row_a, row_b, i, j)
    total = 0
    work = 0
    done = 0
    cap = max_results * 4 + 64
    for i in range(n - 1):
        step = n - 1 - i
        if work + step > work_limit:
            break
        sims = DataStructs.BulkTanimotoSimilarity(s.fps[i], s.fps[i + 1 :])
        a = s.structures[i]["row_id"]
        hits = [
            (-v, a, s.structures[i + 1 + off]["row_id"], i, i + 1 + off)
            for off, v in enumerate(sims)
            if v >= threshold
        ]
        total += len(hits)
        kept.extend(hits)
        if len(kept) > cap:
            kept = heapq.nsmallest(max_results, kept)
        work += step
        done = i + 1
    else:
        done = max(n - 1, 0)
    complete = work == total_pairs
    ranked = heapq.nsmallest(max_results, kept)  # sorted, ties by lower row ids first
    result = []
    for neg, ra, rb, i, j in ranked:
        item = {
            "a": {"row_id": ra, "row_ids": s.structures[i]["row_ids"]},
            "b": {"row_id": rb, "row_ids": s.structures[j]["row_ids"]},
            "similarity": -neg,
        }
        flag = _identity(s.structures[i], s.structures[j], -neg)
        if flag:
            item["identity"] = flag
        result.append(item)
    return {
        "settings": s.data["settings"],
        "threshold": threshold,
        "n_structures": n,
        "incomplete": not complete,
        "total": total,
        "total_is": "exact" if complete else "at_least (only the examined part was searched)",
        "returned": len(result),
        "truncated": total > len(result),
        "max_results": max_results,
        "examined": {
            "structures_searched": done,
            "pairs_examined": work,
            "pairs_total": total_pairs,
            "work_limit": work_limit,
        },
        "pairs": result,
    }
