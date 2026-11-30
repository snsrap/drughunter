"""Pairwise similarity of a dataset's molecules, as cached background jobs.

The science is ``ligandbench`` (``fingerprints``, ``neighbours``, ``pairs``); it runs as a
subprocess and this module never imports it. What this module adds is the part that
belongs to a server:

* **Fingerprint preparation is its own job**, and the only one a dataset needs before any
  question can be asked. Its result is kept beside the dataset and used by every
  pairwise query, by the neighbour lookup and, later, by the space map, which needs
  nothing else.
* **Cached by identity.** A kept result is named by a hash of the dataset's content hash,
  its assay configuration (contract C2), the fingerprint settings and the versions of
  ligandbench, RDKit and the service. A threshold-pair result adds its own parameters
  (the threshold, the result limit, the work limit): lowering the threshold is a new
  query and reuses nothing that had discarded pairs.
* **Background and cancellable.** A job is a child process in a group of its own; a
  cancel kills the group. At most ``concurrency`` children run and ``queue`` more wait;
  an identical request joins the job already running rather than starting another.
* **Bounded.** Above the declared structure count the pairwise queries refuse before any
  process starts; between the work limit's reach and that count they answer
  ``incomplete`` with the part examined. Preparation continues to work at any size.

Nothing here knows a molecule: it moves files and states.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import subprocess
import threading
import time
import uuid
from collections import OrderedDict, deque
from pathlib import Path
from typing import Any

from .assay import assay_configuration, assay_key
from .errors import BadRequest, Conflict, NotFound, ToolFailed, ToolUnavailable, ViewerError
from .training import FINISHED, REAP_TIMEOUT, _kill

__all__ = ["Similarity", "fingerprint_key", "pairs_key"]

FINGERPRINTS, PAIRS = "fingerprints", "pairs"
DEFAULT_K = 10
#: Rows one neighbour request may name (each costs one pass over the structures).
MAX_ROWS_PER_REQUEST = 50


def _digest(*parts: Any) -> str:
    return hashlib.sha256(
        json.dumps(parts, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def fingerprint_key(meta: dict, versions: dict) -> str:
    """The name of a dataset's prepared fingerprints: its content hash, its assay
    configuration, the fingerprint settings and every version that makes them.
    """
    return _digest(
        "fingerprints",
        meta.get("content_hash"),
        assay_key(meta),
        versions.get("settings"),
        versions.get("ligandbench"),
        versions.get("rdkit"),
        versions.get("similarity"),
    )[:24]


def pairs_key(fp_key: str, threshold: float, max_results: int, work_limit: int) -> str:
    return _digest("pairs", fp_key, float(threshold), int(max_results), int(work_limit))[:24]


class Job:
    def __init__(self, job_id: str, kind: str, directory: Path, spec: dict):
        self.id, self.kind, self.dir, self.spec = job_id, kind, directory, spec
        self.state = "queued"
        self.error: str | None = None
        self.message: str | None = None
        self.started = time.time()
        self.finished: float | None = None
        self.proc: subprocess.Popen | None = None
        self.proc_done = False
        self.cancel_requested = False
        self._lock = threading.Lock()

    @property
    def done(self) -> bool:
        return self.state in FINISHED

    def finish(self, state: str, *, error: str | None = None, message: str | None = None) -> bool:
        """Move to a terminal state; the first ending wins."""
        with self._lock:
            if self.state in FINISHED:
                return False
            self.state, self.error, self.message = state, error, message
            self.finished = time.time()
            return True

    def progress(self) -> dict:
        with self._lock:
            state, finished, error, message = self.state, self.finished, self.error, self.message
        info: dict[str, Any] = {
            "id": self.id,
            "kind": self.kind,
            "state": state,
            "elapsed": round((finished or time.time()) - self.started, 1),
            "dataset_id": self.spec["dataset_id"],
            "dataset_hash": self.spec["dataset_hash"],
            "assay": self.spec["assay"],
            "key": self.spec["key"],
            "params": self.spec.get("params"),
        }
        if error:
            info["error"] = error
        if message:
            info["message"] = message
        return info


class Similarity:
    """Prepares fingerprints and answers neighbour and threshold-pair queries.

    ``tool`` is the ``Ligandbench`` adapter (``similarity_unavailable``,
    ``similarity_versions``, ``start_fingerprints``, ``start_pairs``, ``neighbours``,
    ``similarity_outcome``); ``datasets`` the dataset store. Job directories live under
    ``root`` and are removed when a job ends; results live beside the dataset.
    """

    name = "similarity"

    def __init__(
        self,
        tool,
        datasets,
        root: str | os.PathLike,
        *,
        limit: int = 64,
        concurrency: int = 2,
        queue: int = 8,
        timeout: float = 1800.0,
    ):
        self.tool, self.datasets = tool, datasets
        self.root = Path(root)
        self.limit = max(1, limit)
        self.concurrency = max(1, concurrency)
        self.queue_limit = max(0, queue)
        self.timeout = timeout
        self._jobs: OrderedDict[str, Job] = OrderedDict()
        self._queue: deque[Job] = deque()
        self._running = 0
        self._threads: list[threading.Thread] = []
        self._closed = False
        self._cv = threading.Condition()

    # -- what this server can do ---------------------------------------------
    def describe(self) -> dict:
        reason = self.tool.similarity_unavailable()
        versions = self.tool.similarity_versions() if reason is None else {}
        with self._cv:
            running, queued = self._running, len(self._queue)
        return {
            "available": reason is None,
            "reason": reason or "",
            "settings": versions.get("settings"),
            "limits": versions.get("limits"),
            "concurrency": self.concurrency,
            "running": running,
            "queued": queued,
        }

    def _versions(self) -> dict:
        reason = self.tool.similarity_unavailable()
        if reason:
            raise ToolUnavailable("similarity is not available: %s" % reason, "ligandbench")
        versions = self.tool.similarity_versions()
        if not all(versions.get(k) for k in ("ligandbench", "rdkit", "similarity", "settings")):
            raise ToolUnavailable(  # never key on a missing version
                "ligandbench did not report the versions a similarity result is made under",
                "ligandbench",
            )
        return versions

    # -- where results live -----------------------------------------------------
    def _dir(self, dataset_id: str, fp_key: str) -> Path:
        return self.datasets.directory(dataset_id) / "similarity" / fp_key

    @staticmethod
    def _read(path: Path) -> dict | None:
        try:
            out = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None  # absent or damaged: made again
        return out if isinstance(out, dict) else None

    def _kept_fingerprints(self, dataset_id: str, fp_key: str) -> dict | None:
        """The summary of prepared fingerprints, if both its files are there and say
        they are the ones asked for.
        """
        base = self._dir(dataset_id, fp_key)
        summary = self._read(base / "summary.json")
        if (
            not summary
            or summary.get("key") != fp_key
            or not (base / "fingerprints.json").is_file()
        ):
            return None
        return summary

    # -- views ---------------------------------------------------------------------
    def status(self, dataset_id: str) -> dict:
        """What is prepared for a dataset, the jobs of it that have not been forgotten,
        and the limits a pairwise query is held to.
        """
        meta = self.datasets.get(dataset_id)
        info: dict[str, Any] = {
            "dataset_id": dataset_id,
            "dataset_hash": meta.get("content_hash"),
            "assay": assay_configuration(meta),
            "similarity": self.describe(),
        }
        if not info["similarity"]["available"]:
            info["fingerprints"] = {"state": "unavailable", "reason": info["similarity"]["reason"]}
        else:
            key = fingerprint_key(meta, self._versions())
            kept = self._kept_fingerprints(dataset_id, key)
            info["fingerprints"] = (
                {"state": "ready", "key": key, "summary": kept}
                if kept
                else {"state": "absent", "key": key}
            )
        with self._cv:
            jobs = [j for j in self._jobs.values() if j.spec["dataset_id"] == dataset_id]
        info["jobs"] = [j.progress() for j in reversed(jobs)]
        return info

    def progress(self, job_id: str) -> dict:
        """One job's state; a finished threshold-pair job carries its result."""
        job = self._get(job_id)
        info = job.progress()
        if job.kind == PAIRS and info["state"] == "done":
            found = self._read(self._pairs_path(job.spec))
            if found is None:
                raise NotFound("the result of job %s is no longer kept; ask again" % job_id)
            info["result"] = found
        return info

    # -- fingerprints -----------------------------------------------------------------
    def prepare(self, dataset_id: str) -> dict:
        """Prepare the dataset's fingerprints, or say they already are. Independent of any
        pairwise job, and not bounded by the pairwise size limit.
        """
        versions = self._versions()
        meta = self.datasets.get(dataset_id)
        key = fingerprint_key(meta, versions)
        kept = self._kept_fingerprints(dataset_id, key)
        if kept:
            return {"state": "done", "cache": "hit", "key": key, "summary": kept}
        spec = self._spec(dataset_id, meta, key, None)
        return self._start(FINGERPRINTS, spec)

    def neighbours(self, dataset_id: str, row_ids: list[int], k: int = DEFAULT_K) -> dict:
        """Each named row's own ranked top-k. Needs the fingerprints; it does not start them."""
        if not row_ids or len(row_ids) > MAX_ROWS_PER_REQUEST:
            raise BadRequest("name between 1 and %d rows" % MAX_ROWS_PER_REQUEST)
        fp_key, summary = self._need_fingerprints(dataset_id)
        self._check_size(summary)
        path = self._dir(dataset_id, fp_key) / "fingerprints.json"
        answer = self.tool.neighbours(str(path), row_ids, k)
        return {"dataset_id": dataset_id, "key": fp_key, "assay": summary["assay"], **answer}

    def pairs(
        self,
        dataset_id: str,
        threshold: float,
        max_results: int | None = None,
        work_limit: int | None = None,
    ) -> dict:
        """Every pair at or above ``threshold``: the kept answer, or a job to make it."""
        fp_key, summary = self._need_fingerprints(dataset_id)
        self._check_size(summary)
        limits = self._versions().get("limits") or {}
        max_results = (
            int(limits.get("default_results", 500)) if max_results is None else max_results
        )
        work_limit = (
            int(limits["pair_work"])
            if work_limit is None
            else min(work_limit, int(limits["pair_work"]))
        )
        if not 1 <= max_results <= int(limits.get("max_results", 5000)):
            raise BadRequest("max_results must be from 1 to %s" % limits.get("max_results"))
        key = pairs_key(fp_key, threshold, max_results, work_limit)
        meta = self.datasets.get(dataset_id)
        spec = self._spec(
            dataset_id,
            meta,
            key,
            {
                "threshold": float(threshold),
                "max_results": max_results,
                "work_limit": work_limit,
                "fingerprints": fp_key,
            },
        )
        found = self._read(self._pairs_path(spec))
        if found is not None:
            return {"state": "done", "cache": "hit", "key": key, "result": found}
        return self._start(PAIRS, spec)

    def fingerprints_path(self, dataset_id: str) -> str:
        """Where a dataset's prepared fingerprints are, for a tool that reads them itself."""
        key, _ = self._need_fingerprints(dataset_id)
        return str(self._dir(dataset_id, key) / "fingerprints.json")

    def _need_fingerprints(self, dataset_id: str) -> tuple[str, dict]:
        versions = self._versions()
        meta = self.datasets.get(dataset_id)
        key = fingerprint_key(meta, versions)
        kept = self._kept_fingerprints(dataset_id, key)
        if kept is None:
            raise Conflict(
                "the fingerprints of dataset %s are not prepared; prepare them first" % dataset_id
            )
        return key, kept

    def _check_size(self, summary: dict) -> None:
        limit = int((self.tool.similarity_versions().get("limits") or {}).get("max_structures", 0))
        n = summary.get("n_structures", 0)
        if limit and n > limit:
            raise Conflict(
                "%d distinct structures is above the %d a pairwise query is run for; "
                "the fingerprints are still prepared" % (n, limit)
            )

    def _spec(self, dataset_id: str, meta: dict, key: str, params: dict | None) -> dict:
        return {
            "dataset_id": dataset_id,
            "dataset_hash": meta.get("content_hash"),
            "assay": assay_configuration(meta),
            "key": key,
            "params": params,
        }

    def _pairs_path(self, spec: dict) -> Path:
        base = self._dir(spec["dataset_id"], spec["params"]["fingerprints"])
        return base / "pairs" / (spec["key"] + ".json")

    # -- jobs ---------------------------------------------------------------------------
    def _start(self, kind: str, spec: dict) -> dict:
        with self._cv:
            if self._closed:
                raise Conflict("the server is shutting down")
            for job in self._jobs.values():  # the same question, already being answered
                if not job.done and job.kind == kind and job.spec["key"] == spec["key"]:
                    return job.progress()
            if len(self._queue) >= self.queue_limit and self._running >= self.concurrency:
                raise Conflict(
                    "%d similarity jobs are running and %d waiting; try again shortly"
                    % (self._running, len(self._queue))
                )
            job = Job(uuid.uuid4().hex[:12], kind, self.root / uuid.uuid4().hex[:12], spec)
            self._jobs[job.id] = job
            self._queue.append(job)
            thread = threading.Thread(
                target=self._work, args=(job,), daemon=True, name="sim-" + job.id
            )
            self._threads.append(thread)
            self._prune()
        thread.start()
        return job.progress()

    def cancel(self, job_id: str) -> dict:
        job = self._get(job_id)
        with self._cv:
            if job in self._queue:
                self._queue.remove(job)
                job.finish("cancelled", message="cancelled before it started")
                self._cv.notify_all()
                return job.progress()
        with job._lock:
            if job.state not in FINISHED:
                job.cancel_requested = True
                job.message = "cancelled"
                if job.proc is not None and not job.proc_done:
                    _kill(job.proc)
        return job.progress()

    def shutdown(self, wait: float = 10.0) -> None:
        with self._cv:
            self._closed = True
            for job in self._queue:
                job.finish("cancelled", message="the server stopped before it started")
            self._queue.clear()
            jobs, threads = list(self._jobs.values()), list(self._threads)
            self._cv.notify_all()
        for job in jobs:
            if not job.done:
                with job._lock:
                    job.cancel_requested = True
                    if job.proc is not None and not job.proc_done:
                        _kill(job.proc)
        deadline = time.time() + wait
        for t in threads:
            t.join(max(0.0, deadline - time.time()))

    def _get(self, job_id: str) -> Job:
        with self._cv:
            job = self._jobs.get(job_id) if isinstance(job_id, str) else None
        if job is None:
            raise NotFound("no such similarity job %r (it may have been forgotten)" % (job_id,))
        return job

    def fingerprints_ready(self, dataset_id: str) -> tuple[str, dict, Path]:
        """``(key, summary, directory)`` of a dataset's prepared fingerprints, for what is
        built on them (the space map). ``Conflict`` while they are not prepared.
        """
        key, summary = self._need_fingerprints(dataset_id)
        return key, summary, self._dir(dataset_id, key)

    def _prune(self) -> None:
        excess = len(self._jobs) - self.limit
        for job in list(self._jobs.values()):
            if excess <= 0:
                break
            if job.done:
                del self._jobs[job.id]
                excess -= 1

    def _work(self, job: Job) -> None:
        slot = False
        try:
            slot = self._wait_turn(job)
            if slot:
                job.dir.mkdir(parents=True, exist_ok=True)
                (job.dir / "out").mkdir(exist_ok=True)
                self._execute(job)
        except ViewerError as exc:
            job.finish("error", error=str(exc))
        except BaseException as exc:  # a bug here must not leave the job "running"
            with job._lock:
                if job.proc is not None and not job.proc_done:
                    _kill(job.proc)
            job.finish(
                "error", error="similarity failed unexpectedly: %s: %s" % (type(exc).__name__, exc)
            )
        finally:
            if slot:
                with self._cv:
                    self._running -= 1
                    self._cv.notify_all()
            job.finish("error", error="the job ended without a result")  # a no-op when finished
            shutil.rmtree(job.dir, ignore_errors=True)

    def _wait_turn(self, job: Job) -> bool:
        with self._cv:
            while True:
                if job not in self._queue:  # cancelled, or the server stopped
                    return False
                if self._running < self.concurrency and self._queue[0] is job:
                    self._queue.popleft()
                    self._running += 1
                    job.state = "running"
                    return True
                self._cv.wait(0.5)

    def _execute(self, job: Job) -> None:
        spec = job.spec
        meta = self.datasets.get(spec["dataset_id"])
        if meta.get("content_hash") != spec["dataset_hash"]:
            raise Conflict("the dataset is not the one this job was started with")
        if job.kind == FINGERPRINTS:
            proc = self.tool.start_fingerprints(
                str(self.datasets.directory(spec["dataset_id"])), str(job.dir / "out")
            )
            command = "fingerprints"
        else:
            p = spec["params"]
            path = self._dir(spec["dataset_id"], p["fingerprints"]) / "fingerprints.json"
            proc = self.tool.start_pairs(
                str(path), p["threshold"], p["max_results"], p["work_limit"]
            )
            command = "pairs"
        with job._lock:
            job.proc = proc
            cancelled = job.cancel_requested
        if cancelled:
            _kill(proc)
        timed_out = False
        try:
            stdout, stderr = proc.communicate(timeout=self.timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            _kill(proc)
            stdout, stderr = self._reap(proc)
        with job._lock:
            job.proc_done = True
            cancelled = job.cancel_requested
        if cancelled:
            job.finish("cancelled", message=job.message or "cancelled")
            return
        if timed_out:
            job.finish(
                "error", error="similarity timed out after %gs and was stopped" % self.timeout
            )
            return
        outcome = self.tool.similarity_outcome(command, proc.returncode, stdout, stderr)
        if job.cancel_requested:
            job.finish("cancelled", message=job.message or "cancelled")
            return
        if job.kind == FINGERPRINTS:
            self._keep_fingerprints(job, outcome)
        else:
            self._keep_pairs(job, outcome)
        job.finish("done")

    def _keep_fingerprints(self, job: Job, outcome: dict) -> None:
        spec = job.spec
        produced = job.dir / "out" / "fingerprints.json"
        if outcome.get("status") != "completed" or not produced.is_file():
            raise ToolFailed("ligandbench fingerprints left no fingerprint set", "ligandbench")
        if outcome.get("dataset_hash") != spec["dataset_hash"]:
            raise ToolFailed("the fingerprints are of another dataset", "ligandbench")
        summary = {**outcome, "key": spec["key"], "versions": self.tool.similarity_versions()}
        (job.dir / "out" / "summary.json").write_text(
            json.dumps(summary, allow_nan=False), encoding="utf-8"
        )
        final = self._dir(spec["dataset_id"], spec["key"])
        final.parent.mkdir(parents=True, exist_ok=True)
        # The whole directory is moved into place, so a reader sees all of it or none.
        if final.exists():
            shutil.rmtree(final, ignore_errors=True)
        os.replace(job.dir / "out", final)

    def _keep_pairs(self, job: Job, outcome: dict) -> None:
        if "pairs" not in outcome or "incomplete" not in outcome:
            raise ToolFailed("ligandbench pairs answered no pairs", "ligandbench")
        path = self._pairs_path(job.spec)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + "." + uuid.uuid4().hex[:6] + ".tmp")
        result = {**outcome, "key": job.spec["key"], "assay": job.spec["assay"]}
        tmp.write_text(json.dumps(result, allow_nan=False), encoding="utf-8")
        os.replace(tmp, path)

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
