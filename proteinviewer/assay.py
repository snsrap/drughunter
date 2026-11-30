"""A dataset's assay configuration (contract C2): the one place the server reads it.

Which rows share an assay is a choice made when the dataset is resolved: a column
that names the assay, or the declaration that every row is one assay. Without
either the dataset is ``undeclared`` and activity is not assumed comparable
across rows. Anything that needs the choice -- a cache key, an export, a view that
compares measurements -- asks :func:`assay_configuration` and nothing else, so a
dataset resolved before assays existed (its ``dataset.json`` has no ``assay``) reads
as ``undeclared`` in one place and nothing is migrated.

Standard library only; it reads a metadata dict and knows no molecule.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

__all__ = ["assay_configuration", "assay_key", "ASSAY_KINDS"]

#: ``column``: ``column`` names the assay column. ``single``: every row is one assay.
#: ``undeclared``: neither was said.
ASSAY_KINDS = ("undeclared", "single", "column")


def assay_configuration(meta: Mapping[str, Any]) -> dict:
    """``{"kind", "column", "n_blank"}`` of a resolved dataset's metadata.

    ``kind`` is one of :data:`ASSAY_KINDS`; ``column`` is the assay column's name when
    ``kind`` is ``column`` and None otherwise; ``n_blank`` is how many rows have a
    blank value under that column (not activity-comparable with anything), and None
    when there is no column. A missing or unreadable entry is ``undeclared``.
    """
    found = meta.get("assay") if isinstance(meta, Mapping) else None
    if not isinstance(found, Mapping) or found.get("kind") not in ASSAY_KINDS:
        return {"kind": "undeclared", "column": None, "n_blank": None}
    column = found["kind"] == "column"
    return {
        "kind": found["kind"],
        "column": found.get("column") if column else None,
        "n_blank": found.get("n_blank") if column else None,
    }


def assay_key(meta: Mapping[str, Any]) -> str:
    """The configuration as one string for a cache key: ``undeclared``, ``single`` or
    ``column:<name>``. The blank count follows from the data and is not part of it.
    """
    a = assay_configuration(meta)
    return "column:%s" % a["column"] if a["kind"] == "column" else a["kind"]
