"""A two-dimensional layout of a prepared fingerprint set: the chemical-space map.

It reads what :func:`ligandbench.similarity.prepare` wrote (one ECFP4 bit vector per
distinct structure) and nothing pairwise, so it works for datasets far above the size
a neighbour or threshold-pair query is run for (contracts C1 and C4).

* **PCA, by default and only.** The bit vectors are centred and the two leading
  principal components of their covariance are the axes. It is exact and has no random
  start, so the same set and settings give the same layout. The sign of a component is
  fixed (its largest loading is positive) because an eigenvector's sign is arbitrary.
* **Fitting population.** Every structure up to ``max_fit``. Above it the components
  are fitted on a seeded sample (``random.Random(seed)``; the seed and the structures
  chosen are part of the answer) and every other structure is projected onto them.
* **Degenerate sets** (fewer than 3 structures, or a component with no variance) get
  no coordinates and a message, not a plot that means nothing.

Colour is not here: it is data about rows, made apart from the layout by the server.

Bump :data:`SPACE_VERSION` when anything here would answer differently for the same
fingerprints and settings.
"""

from __future__ import annotations

import random
from typing import Any

import numpy as np

from .errors import BadInput

__all__ = ["SPACE_VERSION", "SETTINGS", "LIMITS", "DEFAULT_SEED", "layout"]

SPACE_VERSION = "1"
SCHEMA = "space-layout-v1"

SETTINGS = {
    "method": "PCA",
    "components": 2,
    "features": "ECFP4 bit vector, centred",
    "decimals": 5,
}

#: ``max_fit`` is the most structures the components are fitted on.
LIMITS = {"max_fit": 10_000}

DEFAULT_SEED = 0
MIN_POINTS = 3
#: An eigenvalue at or below this is a component with no variance.
FLAT = 1e-12
CHUNK = 2000


def _bits(structures: list[dict]) -> np.ndarray:
    """The bit vectors as a (n, n_bits) float32 matrix. An FPS text is hex bytes with
    bit 0 the lowest bit of the first byte.
    """
    rows = [np.frombuffer(bytes.fromhex(s["fp"]), dtype=np.uint8) for s in structures]
    packed = np.vstack(rows)
    return np.unpackbits(packed, axis=1, bitorder="little").astype(np.float32)


def layout(prepared: dict, seed: int = DEFAULT_SEED, max_fit: int = LIMITS["max_fit"]) -> dict:
    """The map of a fingerprint set (``similarity-fingerprints-v1``): see the module doc."""
    structures = prepared.get("structures")
    if not isinstance(structures, list):
        raise BadInput("not a fingerprint set this build can read")
    if max_fit < MIN_POINTS:
        raise BadInput("max_fit must be at least %d" % MIN_POINTS)
    n = len(structures)
    out: dict[str, Any] = {
        "schema": SCHEMA,
        "version": SPACE_VERSION,
        "settings": dict(SETTINGS),
        "seed": int(seed),
        "max_fit": int(max_fit),
        "dataset_hash": prepared.get("dataset_hash"),
        "n_structures": n,
        "n_skipped_rows": len(prepared.get("skipped") or []),
    }
    if n < MIN_POINTS:
        return {
            **out,
            "status": "degenerate",
            "message": "%d distinct structure%s: a map needs at least %d."
            % (n, "" if n == 1 else "s", MIN_POINTS),
            "n_fitted": 0,
            "n_projected": 0,
            "sampled": False,
            "fitted_row_ids": None,
        }

    sampled = n > max_fit
    fit_idx = sorted(random.Random(int(seed)).sample(range(n), max_fit)) if sampled else None
    x = _bits(structures)
    fit = x if fit_idx is None else x[fit_idx]
    n_fit = fit.shape[0]
    mean = fit.mean(axis=0, dtype=np.float64)

    centred = fit.astype(np.float64) - mean if n_fit <= x.shape[1] else None
    if centred is not None:
        # Fewer fitted structures than bits: the eigenvectors of the small Gram matrix
        # give the same axes (X' u / sqrt(lambda)) for a fraction of the work.
        gram = centred @ centred.T / max(1, n_fit - 1)
        values, vecs = np.linalg.eigh(gram)
        total = float(np.trace(gram))
        order = [int(i) for i in np.argsort(values)[::-1][:2]]
        top = [float(values[i]) for i in order]
        vectors = np.zeros((x.shape[1], 2))
        for col, i in enumerate(order):
            if top[col] > FLAT:
                v = centred.T @ vecs[:, i]
                vectors[:, col] = v / np.linalg.norm(v)
        order = [0, 1]
    else:
        cov = np.zeros((x.shape[1], x.shape[1]), dtype=np.float64)
        for i in range(0, n_fit, CHUNK):
            block = fit[i : i + CHUNK].astype(np.float64) - mean
            cov += block.T @ block
        cov /= max(1, n_fit - 1)
        values, vectors = np.linalg.eigh(cov)  # ascending
        total = float(np.trace(cov))
        order = [int(i) for i in np.argsort(values)[::-1][:2]]
        top = [float(values[i]) for i in order]
    base = {
        **out,
        "n_fitted": n_fit,
        "n_projected": n - n_fit,
        "sampled": sampled,
        "fitted_row_ids": [structures[i]["row_id"] for i in fit_idx] if sampled else None,
    }
    if total <= FLAT or top[1] <= FLAT:
        which = "first" if total <= FLAT or top[0] <= FLAT else "second"
        return {
            **base,
            "status": "degenerate",
            "message": "the fitted structures have zero variance along the %s axis, "
            "so there is no layout to show." % which,
        }

    comps = []
    for i in order:
        v = vectors[:, i].copy()
        v *= 1.0 if v[int(np.argmax(np.abs(v)))] >= 0 else -1.0  # the arbitrary sign, fixed
        comps.append(v)
    axes = np.stack(comps, axis=1)  # (n_bits, 2)
    coords = np.empty((n, 2), dtype=np.float64)
    for i in range(0, n, CHUNK):
        coords[i : i + CHUNK] = (x[i : i + CHUNK].astype(np.float64) - mean) @ axes
    d = SETTINGS["decimals"]
    return {
        **base,
        "status": "ok",
        "message": "",
        "method": SETTINGS["method"],
        "variance_explained": [round(v / total, 6) for v in top],
        "row_id": [s["row_id"] for s in structures],
        "row_ids": [s["row_ids"] for s in structures],
        "x": [round(float(v), d) + 0.0 for v in coords[:, 0]],
        "y": [round(float(v), d) + 0.0 for v in coords[:, 1]],
    }
