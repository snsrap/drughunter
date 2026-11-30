"""Activity cliffs for a dataset: the ranked list, and one pair compared on demand.

The definition and the chemistry are ``ligandbench`` (``cliff_definition``, ``mcs``); this
module never imports them. What it adds is what belongs to a server:

* **The list** is a thin orchestration of the similarity service (``similarity.py``): the
  dataset's fingerprints are prepared, the *threshold-pair query* is asked for the minimum
  similarity (a cliff outside both molecules' top-k lists is still a pair at that threshold),
  and the answer is handed, with the dataset, to ``ligandbench cliffs``. A request answers
  ``preparing`` or ``searching`` with the similarity job while that runs, and the page asks
  again; the pair query is cached, so asking again is cheap. When the dataset refuses the
  view (no target, an undeclared assay, no default difference) no pair query is started.
* **The comparison** of one selected pair (maximum common substructure) is a child process in
  a group of its own, so it can be **cancelled**, and it has a **hard time limit** beyond
  RDKit's own timeout. RDKit's timeout gives the best common substructure found so far, which
  is shown as ``partial``; if the child has to be killed the pair is still shown, drawn
  without highlighting (``status: "no_highlight"``). Nothing here runs for a whole list.
* **The model overlay** (contract C5) is made when a comparison is read, from the dataset's
  kept predictions: each model's prediction for both molecules, the predicted difference, and
  a "model misses this cliff" flag only when both predictions are comparable with the
  measurements. A statement about the training data is made only from the model's recorded
  provenance, by canonical structure.

Standard library only. Nothing here knows a molecule: it moves files, states and numbers.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import statistics
import subprocess
import tempfile
import threading
import time
import uuid
from collections import OrderedDict
from pathlib import Path
from typing import Any

from .assay import assay_configuration
from .errors import BadRequest, Conflict, NotFound, ToolUnavailable, ViewerError
from .export import residual_unavailable
from .training import FINISHED, REAP_TIMEOUT, _kill

__all__ = ["Cliffs", "overlay", "TRAINING_UNAVAILABLE"]

DEFAULT_TIMEOUT = 5.0
#: Seconds beyond RDKit's own timeout before the child is killed, for work RDKit does not count.
GRACE = 10.0
MAX_TIMEOUT = 60.0
#: Pair queries return at most this many pairs; the cliff list is made from them.
FALLBACK_RESULTS = 5000

TRAINING_UNAVAILABLE = (
    "this model's record keeps the hash of its training dataset but not that dataset's "
    "structure keys, so structures cannot be matched to it by canonical identity"
)


def _digest(*parts: Any) -> str:
    return hashlib.sha256(
        json.dumps(parts, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


# -- the model overlay (contract C5) ---------------------------------------------------


def _median_exact(rows: list[dict], smiles: str, assay: dict, assay_name: str | None):
    """The median exact measurement of one structure in one assay, from the dataset's rows."""
    values = [
        r["target"]
        for r in rows
        if r.get("smiles") == smiles
        and r.get("target") is not None
        and not r.get("censored")
        and (assay["kind"] != "column" or r.get("assay") == assay_name)
    ]
    return statistics.median(values) if values else None


def _training_statement(record: dict | None, dataset_hash: str | None, smiles: list[str]) -> dict:
    """What can be said about whether structures are in a model's training data. Only a record
    that carries the training dataset's structure keys can say anything; the matching is by
    canonical structure, and the wording never claims a held-out status.
    """
    if record is None:
        return {"available": False, "reason": "the model's record is no longer in the registry"}
    keys = record.get("training_structure_keys")
    if not isinstance(keys, list) or not record.get("dataset_hash"):
        return {"available": False, "reason": TRAINING_UNAVAILABLE}
    known = set(keys)
    return {
        "available": True,
        "basis": "canonical structure match against the training dataset %s"
        % str(record["dataset_hash"])[:12],
        "found": [s in known for s in smiles],
        "wording": [
            "found in the training data of this model",
            "not found in the training data of this model",
        ],
    }


def overlay(
    meta: dict,
    kept_sets: list[dict],
    records: dict[str, dict | None],
    measured: dict,
) -> list[dict]:
    """Each kept model's reading of a regression pair, beside the measurements.

    ``measured`` is ``{"high": {row_id, smiles, value}, "low": {...}}`` (high measured higher).
    A prediction is compared with a measurement only if the model's target, units and
    transform equal the dataset's, the measurements are exact (they are: they are medians of
    exact values) and both predictions succeeded (C5). Otherwise the prediction is shown with
    its own label and the comparison is *unavailable*, with the reason. The flag is
    agreement with the data, not performance.
    """
    out = []
    hi, lo = measured["high"], measured["low"]
    for kept in kept_sets:
        exp = kept["experiment"]
        outputs = {o["name"]: o for o in kept["outputs"]}
        values, errors = kept["values"], kept["errors"]

        def read(row_id: int, key: str, values=values, errors=errors):
            got = values.get(str(row_id))
            if got is None:
                return None, "no prediction: %s" % errors.get(str(row_id), "the model made none")
            return got.get(key), ""

        entry: dict[str, Any] = {
            "key": kept["key"],
            "experiment": {"id": exp["id"], "name": exp["name"]},
            "kind": "regression" if "value" in outputs else "classification",
        }
        sides = {"high": hi["row_id"], "low": lo["row_id"]}
        if "value" in outputs:
            o = outputs["value"]
            units = o.get("units") or ""
            entry["label"] = "%s%s" % (
                o.get("label") or "prediction",
                " (%s)" % units if units else "",
            )
            entry["units"] = units
            preds = {}
            problems = []
            for side, rid in sides.items():
                v, why = read(rid, o["key"])
                preds[side] = {"row_id": rid, "prediction": v, "error": why}
                if why:
                    problems.append(why)
            entry["predictions"] = preds
            why_not = residual_unavailable(meta, exp, units) or "; ".join(dict.fromkeys(problems))
            if why_not:
                entry["comparable"] = False
                entry["reason"] = why_not
                entry["misses"] = None
            else:
                entry["comparable"] = True
                measured_delta = hi["value"] - lo["value"]
                predicted = preds["high"]["prediction"] - preds["low"]["prediction"]
                entry.update(
                    measured_delta=measured_delta,
                    predicted_delta=predicted,
                    misses=predicted < 0.5 * measured_delta,
                    misses_reason=(
                        "the predicted difference has the wrong sign"
                        if predicted <= 0
                        else "the predicted difference is under half the measured one"
                        if predicted < 0.5 * measured_delta
                        else ""
                    ),
                    wording=(
                        "The model's predictions disagree with the data for this pair: "
                        if predicted < 0.5 * measured_delta
                        else "The model's predictions agree with the data for this pair: "
                    )
                    + "this describes agreement with these measurements, "
                    "not the model's performance.",
                )
        else:
            cls = outputs["class"]
            entry["label"] = cls.get("label") or "predicted class"
            entry["comparable"] = False
            entry["reason"] = "a classifier's class is not subtracted from a measured value"
            entry["misses"] = None
            entry["predictions"] = {}
            for side, rid in sides.items():
                v, why = read(rid, cls["key"])
                probs = []
                for p in kept["outputs"]:
                    if "class" in p and p["name"] != "class":
                        pv, _ = read(rid, p["key"])
                        probs.append({"class": p["class"], "probability": pv})
                entry["predictions"][side] = {
                    "row_id": rid,
                    "prediction": v,
                    "error": why,
                    "probabilities": probs,
                }
        entry["training_data"] = _training_statement(
            records.get(exp["id"]), meta.get("content_hash"), [hi["smiles"], lo["smiles"]]
        )
        out.append(entry)
    return out


# -- comparison jobs ---------------------------------------------------------------------


class Comparison:
    """One pair's MCS job."""

    def __init__(self, job_id: str, directory: Path, spec: dict):
        self.id, self.dir, self.spec = job_id, directory, spec
        self.state = "running"
        self.error: str | None = None
        self.result: dict | None = None
        self.started = time.time()
        self.finished: float | None = None
        self.proc: subprocess.Popen | None = None
        self.proc_done = False
        self.cancel_requested = False
        self._lock = threading.Lock()

    @property
    def done(self) -> bool:
        return self.state in FINISHED

    def finish(self, state: str, *, error: str | None = None, result: dict | None = None) -> bool:
        with self._lock:
            if self.state in FINISHED:
                return False
            self.state, self.error, self.result = state, error, result
            self.finished = time.time()
            return True

    def progress(self) -> dict:
        with self._lock:
            state, error, result, finished = self.state, self.error, self.result, self.finished
        info: dict[str, Any] = {
            "id": self.id,
            "state": state,
            "elapsed": round((finished or time.time()) - self.started, 1),
            "dataset_id": self.spec["dataset_id"],
            "rows": self.spec["rows"],
            "timeout": self.spec["timeout"],
            "key": self.spec["key"],
        }
        if error:
            info["error"] = error
        if result is not None:
            info["result"] = result
        return info


class Cliffs:
    """The cliff list and the pair comparison.

    ``tool`` is the ``Ligandbench`` adapter (``cliffs_unavailable``, ``cliffs_versions``,
    ``cliffs``, ``start_mcs``, ``similarity_outcome``); ``datasets`` the dataset store;
    ``similarity`` the similarity service; ``experiments`` the registry (or None), for a
    model's provenance. Job directories live under ``root`` and are removed when a job ends.
    """

    name = "cliffs"

    def __init__(
        self,
        tool,
        datasets,
        similarity,
        root: str | os.PathLike,
        *,
        experiments=None,
        limit: int = 32,
        concurrency: int = 2,
        grace: float = GRACE,
    ):
        self.tool, self.datasets, self.similarity, self.experiments = (
            tool,
            datasets,
            similarity,
            experiments,
        )
        self.root = Path(root)
        self.limit = max(1, limit)
        self.concurrency = max(1, concurrency)
        self.grace = grace
        self._jobs: OrderedDict[str, Comparison] = OrderedDict()
        self._threads: list[threading.Thread] = []
        self._closed = False
        self._lock = threading.Lock()

    def describe(self) -> dict:
        reason = self.tool.cliffs_unavailable()
        return {
            "available": reason is None,
            "reason": reason or "",
            "mcs_timeout": DEFAULT_TIMEOUT,
            "mcs_settings": self.tool.cliffs_versions().get("mcs_settings") if not reason else None,
        }

    def _check(self) -> dict:
        reason = self.tool.cliffs_unavailable()
        if reason:
            raise ToolUnavailable("activity cliffs are not available: %s" % reason, "ligandbench")
        return self.tool.cliffs_versions()

    # -- the list -------------------------------------------------------------------------
    def view(
        self,
        dataset_id: str,
        min_similarity: float | None = None,
        min_delta: float | None = None,
        limit: int | None = None,
    ) -> dict:
        """The ranked cliff list, or what it is waiting for.

        ``state`` is ``done`` (with ``result``), ``preparing`` or ``searching`` (with the
        similarity ``job``: ask again when it is done), or ``error``.
        """
        versions = self._check()
        meta = self.datasets.get(dataset_id)
        directory = str(self.datasets.directory(dataset_id))
        settings = {"min_similarity": min_similarity, "min_delta": min_delta, "limit": limit}
        first = self.tool.cliffs(directory, **settings)
        if first["status"] != "needs_pairs":
            return {"state": "done", "result": self._recorded(first, meta, versions, None)}
        sim = self.similarity
        thresholds = first["thresholds"]
        prep = sim.prepare(dataset_id)
        if prep.get("state") != "done":
            return self._waiting("preparing", prep)
        found = self._pairs(dataset_id, thresholds["min_similarity"])
        if found.get("state") != "done" or "result" not in found:
            return self._waiting("searching", found)
        with tempfile.TemporaryDirectory(prefix="cliffs-") as tmp:
            pairs_file = Path(tmp) / "pairs.json"
            pairs_file.write_text(json.dumps(found["result"]), encoding="utf-8")
            result = self.tool.cliffs(
                directory,
                fingerprints=sim.fingerprints_path(dataset_id),
                pairs=str(pairs_file),
                **settings,
            )
        return {
            "state": "done",
            "result": self._recorded(
                result, meta, versions, {"pairs": found.get("key"), "fingerprints": prep.get("key")}
            ),
        }

    def _pairs(self, dataset_id: str, threshold: float) -> dict:
        limits = self.similarity.describe().get("limits") or {}
        found = self.similarity.pairs(
            dataset_id, threshold, int(limits.get("max_results", FALLBACK_RESULTS))
        )
        if found.get("state") == "done" and "result" not in found:  # finished just now: kept
            found = self.similarity.pairs(
                dataset_id, threshold, int(limits.get("max_results", FALLBACK_RESULTS))
            )
        return found

    @staticmethod
    def _waiting(state: str, job: dict) -> dict:
        if job.get("state") in ("error", "cancelled"):
            return {
                "state": "error",
                "error": job.get("error") or job.get("message") or "stopped",
                "job": job,
            }
        return {"state": state, "job": job}

    @staticmethod
    def _recorded(result: dict, meta: dict, versions: dict, keys: dict | None) -> dict:
        """The result with what it was made under: dataset, assay configuration, versions."""
        result = dict(result)
        result["identity"] = {
            "dataset_hash": meta.get("content_hash"),
            "assay": assay_configuration(meta),
            "versions": versions,
            "keys": keys,
        }
        return result

    # -- one pair ---------------------------------------------------------------------------
    def compare(
        self,
        dataset_id: str,
        row_a: int,
        row_b: int,
        timeout: float | None = None,
    ) -> dict:
        """Start (or answer from the kept result) the comparison of two rows' structures."""
        versions = self._check()
        timeout = DEFAULT_TIMEOUT if timeout is None else float(timeout)
        if not 0 < timeout <= MAX_TIMEOUT:
            raise BadRequest("timeout must be more than 0 and at most %g seconds" % MAX_TIMEOUT)
        self.datasets.get(dataset_id)
        by_id = {r["row_id"]: r for r in self.datasets.rows(dataset_id)}
        for rid in (row_a, row_b):
            if rid not in by_id:
                raise NotFound("the dataset has no row %s" % rid)
            if by_id[rid].get("smiles") is None:
                raise BadRequest("row %s has no valid structure" % rid)
        first, second = sorted((row_a, row_b))
        smiles = (by_id[first]["smiles"], by_id[second]["smiles"])
        if smiles[0] == smiles[1]:
            raise BadRequest(
                "rows %s and %s are the same structure: nothing differs" % (first, second)
            )
        key = _digest(
            "mcs", smiles, versions["mcs"], versions["mcs_settings"], versions["rdkit"], timeout
        )[:24]
        kept = self._kept(dataset_id, key)
        spec = {
            "dataset_id": dataset_id,
            "rows": [first, second],
            "smiles": list(smiles),
            "timeout": timeout,
            "key": key,
        }
        if kept is not None:
            return {
                "id": None,
                "state": "done",
                "cache": "hit",
                **{k: spec[k] for k in ("dataset_id", "rows", "timeout", "key")},
                "result": kept,
            }
        with self._lock:
            if self._closed:
                raise Conflict("the server is shutting down")
            for job in self._jobs.values():
                if not job.done and job.spec["key"] == key and job.spec["dataset_id"] == dataset_id:
                    return job.progress()  # the same pair, already being compared
            running = sum(1 for j in self._jobs.values() if not j.done)
            if running >= self.concurrency:
                raise Conflict("%d comparisons are running; try again shortly" % running)
            job = Comparison(uuid.uuid4().hex[:12], self.root / uuid.uuid4().hex[:12], spec)
            self._jobs[job.id] = job
            thread = threading.Thread(
                target=self._work, args=(job,), daemon=True, name="mcs-" + job.id
            )
            self._threads.append(thread)
            self._prune()
        thread.start()
        return job.progress()

    def _kept_path(self, dataset_id: str, key: str) -> Path:
        return self.datasets.directory(dataset_id) / "cliffs" / "mcs" / (key + ".json")

    def _kept(self, dataset_id: str, key: str) -> dict | None:
        try:
            out = json.loads(self._kept_path(dataset_id, key).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return out if isinstance(out, dict) and out.get("status") in ("complete", "none") else None

    def progress(self, job_id: str) -> dict:
        return self._get(job_id).progress()

    def cancel(self, job_id: str) -> dict:
        job = self._get(job_id)
        with job._lock:
            if job.state not in FINISHED:
                job.cancel_requested = True
                if job.proc is not None and not job.proc_done:
                    _kill(job.proc)
        job.finish("cancelled")
        return job.progress()

    def shutdown(self, wait: float = 10.0) -> None:
        with self._lock:
            self._closed = True
            jobs, threads = list(self._jobs.values()), list(self._threads)
        for job in jobs:
            if not job.done:
                with job._lock:
                    job.cancel_requested = True
                    if job.proc is not None and not job.proc_done:
                        _kill(job.proc)
        deadline = time.time() + wait
        for t in threads:
            t.join(max(0.0, deadline - time.time()))

    def _get(self, job_id: str) -> Comparison:
        with self._lock:
            job = self._jobs.get(job_id) if isinstance(job_id, str) else None
        if job is None:
            raise NotFound("no such comparison %r (it may have been forgotten)" % (job_id,))
        return job

    def _prune(self) -> None:
        excess = len(self._jobs) - self.limit
        for job in list(self._jobs.values()):
            if excess <= 0:
                break
            if job.done:
                del self._jobs[job.id]
                excess -= 1

    def _work(self, job: Comparison) -> None:
        try:
            job.dir.mkdir(parents=True, exist_ok=True)
            self._execute(job)
        except ViewerError as exc:
            job.finish("error", error=str(exc))
        except BaseException as exc:  # a bug here must not leave the job "running"
            with job._lock:
                if job.proc is not None and not job.proc_done:
                    _kill(job.proc)
            job.finish(
                "error",
                error="the comparison failed unexpectedly: %s: %s" % (type(exc).__name__, exc),
            )
        finally:
            job.finish("error", error="the comparison ended without a result")  # no-op if finished
            shutil.rmtree(job.dir, ignore_errors=True)

    def _execute(self, job: Comparison) -> None:
        spec = job.spec
        a, b = spec["smiles"]
        proc = self.tool.start_mcs(a, b, spec["timeout"], str(job.dir))
        with job._lock:
            job.proc = proc
            cancelled = job.cancel_requested
        if cancelled:
            _kill(proc)
        hard = spec["timeout"] + self.grace
        killed = False
        try:
            stdout, stderr = proc.communicate(timeout=hard)
        except subprocess.TimeoutExpired:
            killed = True
            _kill(proc)
            stdout, stderr = self._reap(proc)
        with job._lock:
            job.proc_done = True
            cancelled = job.cancel_requested
        if cancelled:
            job.finish("cancelled")
            return
        if killed:
            # The pair is still shown: the drawings the child wrote before it began are kept.
            job.finish("done", result=self._unhighlighted(job, hard))
            return
        result = self.tool.similarity_outcome("mcs", proc.returncode, stdout, stderr)
        if job.cancel_requested:
            job.finish("cancelled")
            return
        if result.get("status") in ("complete", "none"):
            self._keep(spec, result)
        job.finish("done", result=result)

    @staticmethod
    def _unhighlighted(job: Comparison, seconds: float) -> dict:
        plain: dict = {}
        with contextlib.suppress(OSError, ValueError):
            plain = json.loads((job.dir / "plain.json").read_text(encoding="utf-8"))
        a, b = job.spec["smiles"]
        return {
            "status": "no_highlight",
            "reason": "the comparison did not finish in %g seconds and was stopped; "
            "the structures are shown without highlighting" % seconds,
            "timed_out": True,
            "a": {"smiles": a},
            "b": {"smiles": b},
            "correspondence": [],
            "svg_a": plain.get("svg_a", ""),
            "svg_b": plain.get("svg_b", ""),
        }

    def _keep(self, spec: dict, result: dict) -> None:
        """Keep a finished answer. A partial one depends on the time it had and is not kept."""
        try:
            path = self._kept_path(spec["dataset_id"], spec["key"])
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + "." + uuid.uuid4().hex[:6] + ".tmp")
            tmp.write_text(json.dumps(result, allow_nan=False), encoding="utf-8")
            os.replace(tmp, path)
        except (OSError, ValueError):
            pass  # a result that is not kept is made again

    @staticmethod
    def _reap(proc: subprocess.Popen) -> tuple[str, str]:
        try:
            return proc.communicate(timeout=REAP_TIMEOUT)
        except subprocess.TimeoutExpired:
            for pipe in (proc.stdout, proc.stderr):
                with contextlib.suppress(OSError, ValueError):
                    if pipe:
                        pipe.close()
            with contextlib.suppress(OSError, subprocess.TimeoutExpired):
                proc.wait(timeout=REAP_TIMEOUT)
            return "", ""

    # -- the model overlay -------------------------------------------------------------------
    def models(self, dataset_id: str, row_a: int, row_b: int) -> dict:
        """Each kept model's predictions for a pair, beside the measurements (contract C5).

        Regression datasets only, and only for a pair whose two structures have an exact
        measurement in one assay; otherwise the answer says why there is no overlay.
        """
        meta = self.datasets.get(dataset_id)
        target = meta.get("target") or {}
        if target.get("kind") != "regression":
            return {
                "available": False,
                "reason": "the dataset's target is not a measured number",
                "models": [],
            }
        assay = assay_configuration(meta)
        if assay["kind"] == "undeclared":
            return {"available": False, "reason": "the assay is undeclared", "models": []}
        rows = self.datasets.rows(dataset_id)
        by_id = {r["row_id"]: r for r in rows}
        for rid in (row_a, row_b):
            if rid not in by_id:
                raise NotFound("the dataset has no row %s" % rid)
        sides = []
        for rid in (row_a, row_b):
            r = by_id[rid]
            name = r.get("assay") if assay["kind"] == "column" else None
            value = None
            if r.get("smiles") is not None and not (assay["kind"] == "column" and name is None):
                value = _median_exact(rows, r["smiles"], assay, name)
            sides.append({"row_id": rid, "smiles": r.get("smiles"), "value": value, "assay": name})
        if any(s["value"] is None for s in sides):
            return {
                "available": False,
                "reason": "a model's prediction is compared only with an exact measurement; "
                "this pair has none for one of its structures",
                "models": [],
            }
        if sides[0]["assay"] != sides[1]["assay"]:
            return {
                "available": False,
                "reason": "the two structures were not measured in the same assay",
                "models": [],
            }
        hi, lo = (
            (sides[1], sides[0]) if sides[1]["value"] > sides[0]["value"] else (sides[0], sides[1])
        )
        kept = [
            k
            for key in self.datasets.prediction_keys(dataset_id)
            if (k := self.datasets.prediction(dataset_id, key))
        ]
        records: dict[str, dict | None] = {}
        for k in kept:
            eid = k["experiment"]["id"]
            records[eid] = self._record(eid)
        return {
            "available": True,
            "reason": "",
            "measured": {"high": hi, "low": lo},
            "models": overlay(meta, kept, records, {"high": hi, "low": lo}),
        }

    def _record(self, experiment_id: str) -> dict | None:
        if self.experiments is None:
            return None
        try:
            return self.experiments.get(experiment_id)
        except Exception:
            return None
