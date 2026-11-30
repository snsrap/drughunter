"""Attributions for one inspected molecule, on demand, and what is kept of them.

The science is ``ligandbench explain``. This module is the cache around it: one file per
``(experiment, model checksum, explainer version, featuriser, canonical structure)``,
under ``<root>/<experiment id>/``. Nothing here runs for a bulk prediction; a request
names one dataset row and one experiment.

* The structure is the row's ``smiles``, which is already the canonical identity, so
  equivalent SMILES of one molecule share a cache entry, and the cached atom ids are
  those of that identity (the explanation carries it; the page draws that SMILES).
* The experiment's lease is held while the child reads its files and the entry is
  written, so a deletion waits for it. ``invalidate`` removes an experiment's entries
  after the experiment is gone; the checksum in the key keeps a stale one from being
  served meanwhile.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import threading
import uuid
from pathlib import Path
from typing import Any, Protocol

from .errors import BadRequest, Conflict, Incompatible, ToolFailed, ToolUnavailable
from .predictions import model_checksum

_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def entry_key(checksum: str, explain_version: str, featuriser: str, smiles: str) -> str:
    text = "|".join((checksum, explain_version, featuriser, smiles))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class ExplanationTools(Protocol):
    """What this module asks of ligandbench's adapter: exactly what it calls."""

    def describe(self) -> dict: ...

    def explanation_unavailable(self) -> str | None: ...

    def model_compatibility(self, versions: Any, schema: str | None) -> str | None: ...

    def explain(self, run_dir: str, smiles: str) -> dict: ...


class Explanations:
    def __init__(
        self, tool: ExplanationTools, experiments, datasets, root: os.PathLike | str
    ) -> None:
        self.tool, self.experiments, self.datasets = tool, experiments, datasets
        self.root = Path(root)
        self._lock = threading.Lock()
        self.computed = 0  # how many times the tool ran: a test reads it

    def explain(self, dataset_id: str, row_id: int, experiment_id: str) -> dict:
        reason = self.tool.explanation_unavailable()
        if reason:
            raise ToolUnavailable("explanation is not available: %s" % reason, "ligandbench")
        row = next((r for r in self.datasets.rows(dataset_id) if r["row_id"] == row_id), None)
        if row is None:
            raise BadRequest("dataset %s has no row %s" % (dataset_id, row_id))
        smiles = row.get("smiles")
        if not smiles:
            raise BadRequest("row %s has no structure to explain" % row_id)
        record = self.experiments.get(experiment_id)
        if record["state"] != "ready":
            raise Conflict("experiment %s is %s, not ready" % (experiment_id, record["state"]))
        why = self.tool.model_compatibility(
            record.get("versions"), (record.get("run") or {}).get("schema")
        )
        if why:
            raise Incompatible("this model cannot be explained here: %s" % why)
        checksum = model_checksum(record)
        info = self.tool.describe()
        explain_version, featuriser = info.get("explain"), info.get("featuriser")
        if not explain_version or not featuriser:  # never key on a missing version
            raise ToolUnavailable(
                "ligandbench did not report its explainer and featuriser versions", "ligandbench"
            )
        key = entry_key(checksum, explain_version, featuriser, smiles)
        with self.experiments.lease(experiment_id) as run_dir:
            path = self._path(experiment_id, key)
            cached = self._read(path)
            if cached is not None and self._usable(cached):
                return {**cached, "cache": "hit", "key": key}
            result = self.tool.explain(str(run_dir), smiles)
            if not isinstance(result, dict) or "classes" not in result:
                raise ToolFailed("ligandbench explained nothing usable", "ligandbench")
            with self._lock:
                self.computed += 1
            # A drawing that failed is empty; keeping it would serve the failure until the
            # experiment is deleted, so such a result is returned but not kept.
            drawn = all(c.get("svg") for c in result["classes"])
            if drawn:
                self._write(path, result)
        return {**result, "cache": "miss" if drawn else "uncached", "key": key}

    def invalidate(self, experiment_id: str) -> None:
        """Forget every explanation of an experiment (it was deleted)."""
        if not isinstance(experiment_id, str) or not _UUID.match(experiment_id):
            return
        shutil.rmtree(self.root / experiment_id, ignore_errors=True)

    def count(self, experiment_id: str) -> int:
        folder = self.root / experiment_id
        return len(list(folder.glob("*.json"))) if folder.is_dir() else 0

    def _path(self, experiment_id: str, key: str) -> Path:
        return self.root / experiment_id / (key + ".json")

    @staticmethod
    def _read(path: Path) -> dict | None:
        try:
            out = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None  # absent or damaged: made again
        return out if isinstance(out, dict) else None

    @staticmethod
    def _usable(entry: dict) -> bool:
        """A kept entry is served only if it is whole: a damaged one is made again."""
        classes = entry.get("classes")
        return (
            isinstance(classes, list)
            and bool(classes)
            and all(isinstance(c, dict) and c.get("svg") for c in classes)
        )

    @staticmethod
    def _write(path: Path, result: dict) -> None:
        # A cache that cannot be written is a miss next time, not a failed request.
        with contextlib.suppress(OSError, ValueError, TypeError):
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
            tmp.write_text(json.dumps(result, allow_nan=False), encoding="utf-8")
            os.replace(tmp, path)
