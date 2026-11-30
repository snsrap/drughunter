"""Ligand datasets, by the ligandbench package that ships beside this one in
drughunter.

ligandbench reads a CSV of molecules with RDKit: it lists the columns, resolves
the user's choices into rows with a verdict on each, and draws structures. It
is run as a command, ``python -m ligandbench``, and never imported: in the
server's own interpreter, unless LIGANDBENCH_PYTHON names another. This module
only knows which interpreter that is, how to call it, and how to read its
answers back -- including whose problem a failure was, which ligandbench says
with its exit code (2 a file or choice that cannot be used, 3 RDKit missing).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Mapping, Sequence
from typing import Any

from .errors import BadRequest, Incompatible, ToolFailed, ToolUnavailable
from .process import Once, first_executable, output_tail, probe, run

__all__ = ["Ligandbench"]


class Ligandbench:
    """Runs the ligandbench package in the interpreter it is installed in."""

    name = "ligandbench"

    def __init__(self, python: str | None = None, *, timeout: float = 600.0):
        # drughunter installs ligandbench beside the server, so the interpreter
        # running the server is the one that has it.
        self.python = first_executable(python, sys.executable)
        self.timeout = timeout
        self._info = Once(self._probe)

    def _cmd(self, *args: str) -> list[str]:
        return [self.python or "python", "-m", "ligandbench", *args]

    def _probe(self) -> dict:
        """What this installation can do. Importing RDKit takes a second, so
        this is asked once.
        """
        if not self.python:
            return {}
        out = probe(self._cmd("info"), 120)
        try:
            return json.loads(out) if out else {}
        except ValueError:
            return {}

    # -- what this installation can do -------------------------------------
    @property
    def info(self) -> dict:
        return self._info.get()

    @property
    def available(self) -> bool:
        return bool(self.info)

    def describe(self) -> dict:
        return {
            "available": self.available,
            "version": self.info.get("version", ""),
            "rdkit": self.info.get("rdkit", ""),
            "depiction": self.info.get("depiction", ""),
            "summary": self.info.get("summary", ""),
            "xgboost": self.info.get("xgboost", ""),
            # What a cached explanation is made under: a bump of either is a new entry.
            "featuriser": self.info.get("featuriser", ""),
            "explain": self.info.get("explain", ""),
            "similarity": self.info.get("similarity", ""),
            "series": self.info.get("series", ""),
            "python": self.python or "",
        }

    def status_line(self) -> str:
        if not self.available:
            return (
                "ligandbench: NOT FOUND - ligand datasets disabled (%s cannot run it with "
                "RDKit: start the server from the environment drughunter is installed in, "
                "or set LIGANDBENCH_PYTHON)" % (self.python or "no python")
            )
        return "ligandbench: %s  (RDKit %s, %s)" % (
            self.info.get("version"),
            self.info.get("rdkit"),
            self.python,
        )

    # -- datasets ----------------------------------------------------------
    def inspect(self, csv_path: str) -> dict:
        """The CSV's columns, their types and its structure candidates."""
        return self._call(self._cmd("inspect", csv_path))

    def resolve(self, csv_path: str, config: Mapping[str, Any], out_dir: str) -> dict:
        """Resolve the CSV under the user's choices, writing ``rows.json`` and
        ``dataset.json`` into ``out_dir``. Returns the metadata.
        """
        with tempfile.TemporaryDirectory(prefix="ligandbench-") as tmp:
            cfg = os.path.join(tmp, "config.json")
            with open(cfg, "w", encoding="utf-8") as fh:
                json.dump(config, fh, default=dict)  # a request's choices are read-only mappings
            return self._call(self._cmd("resolve", csv_path, "--config", cfg, "--out", out_dir))

    def split(self, dataset_dir: str, strategy: str, seed: int) -> dict:
        """Five repeated holdouts of the ready dataset ``resolve`` wrote into
        ``dataset_dir`` (its ``rows.json`` and ``dataset.json``), by ``random`` or
        ``scaffold`` groups. Returns ligandbench's result: ``status`` is ``ok``
        with the five repeats, or ``split_unavailable`` with why -- both answers.
        """
        return self._call(
            self._cmd("split", dataset_dir, "--strategy", strategy, "--seed", str(seed))
        )

    def depict(self, smiles: Sequence[str]) -> dict:
        """``{version, svgs}``: a drawing per SMILES, in order; an empty string
        for one that will not draw.
        """
        with tempfile.TemporaryDirectory(prefix="ligandbench-") as tmp:
            req = os.path.join(tmp, "request.json")
            with open(req, "w", encoding="utf-8") as fh:
                json.dump({"smiles": list(smiles)}, fh)
            return self._call(self._cmd("depict", req))

    def summarize(self, dataset_dir: str) -> dict:
        """The dashboard's statistics for the resolved dataset whose
        ``dataset.json`` and ``rows.json`` are in ``dataset_dir``: one JSON
        object, no per-row data.
        """
        return self._call(self._cmd("summarize", dataset_dir))

    def series(self, dataset_dir: str, min_size: int) -> dict:
        """Scaffold series of the resolved dataset in ``dataset_dir`` with their statistics."""
        return self._call(self._cmd("series", dataset_dir, "--min-size", str(min_size)))

    def rgroups(
        self, dataset_dir: str, scaffold: str, min_size: int, assay: str | None = None
    ) -> dict:
        """The R-group table of the series whose scaffold is ``scaffold``."""
        cmd = ["rgroups", dataset_dir, "--scaffold", scaffold, "--min-size", str(min_size)]
        if assay is not None:
            cmd += ["--assay", assay]
        return self._call(self._cmd(*cmd))

    # -- training ----------------------------------------------------------
    def training_unavailable(self) -> str | None:
        """Why this installation cannot train, or None when it can.

        ``ligandbench info`` reports the XGBoost it found beside RDKit's version;
        an older ligandbench says nothing about it, which is "unknown" and not
        "missing" -- so only a key that is there and empty counts against it.
        Tighten this one function once every ligandbench reports it.
        """
        if not self.available:
            return "ligandbench does not run in %s (it needs RDKit)" % (
                self.python or "this Python"
            )
        if "xgboost" in self.info and not self.info["xgboost"]:
            return "XGBoost is not installed in %s" % self.python
        return None

    def start_training(
        self, dataset_dir: str, run_dir: str, seed: int, strategy: str, profile: str
    ) -> subprocess.Popen:
        """Start ``ligandbench train`` and return the running process; the caller
        waits for it (``communicate``) and hands what it printed to
        :meth:`training_outcome`.

        The child leads its own process group, so cancelling it can end whatever it
        started too, and it is held to one thread: the search is seeded and
        single-threaded by contract, and BLAS pools would only add load beyond
        what the server's limits count.
        """
        self._require()
        env = dict(os.environ)
        for var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
            env[var] = "1"
        cmd = self._cmd(
            "train",
            dataset_dir,
            "--out",
            run_dir,
            "--seed",
            str(seed),
            "--production-strategy",
            strategy,
            "--profile",
            profile,
        )
        try:
            return subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
                start_new_session=True,
            )
        except OSError as exc:
            raise ToolFailed("ligandbench could not be started: %s" % exc, self.name) from exc

    def training_outcome(self, returncode: int | None, stdout: str, stderr: str) -> dict:
        """What a finished ``ligandbench train`` said: its JSON line, as a dict
        whose ``status`` is ``completed`` or ``production_strategy_unavailable``.

        Anything else raises, in the words of ``_call``: exit 2 is the user's
        problem (:class:`BadRequest`), 3 a missing tool (:class:`ToolUnavailable`),
        and a crash, a signal or output that is not JSON a failure of the tool's.
        """
        out = _last_json_object(stdout)
        tail = output_tail(subprocess.CompletedProcess([], returncode or 0, stdout, stderr))
        if returncode is not None and returncode < 0:
            raise ToolFailed(
                "ligandbench train was killed by signal %d. %s" % (-returncode, tail), self.name
            )
        if out is None:
            raise ToolFailed(
                "ligandbench train printed no result (exit %s): %s" % (returncode, tail), self.name
            )
        if returncode == 0:
            return out
        message = out.get("error") or tail
        if returncode == 2:
            raise BadRequest(message)
        if returncode == 3:
            raise ToolUnavailable(message, self.name)
        raise ToolFailed(message, self.name)

    # -- prediction --------------------------------------------------------
    def prediction_unavailable(self) -> str | None:
        """Why this installation cannot apply a saved model, or None when it can."""
        if not self.available:
            return "ligandbench does not run in %s (it needs RDKit)" % (
                self.python or "this Python"
            )
        if not self.info.get("xgboost"):
            return "XGBoost is not installed in %s" % self.python
        if "predicts" not in self.info:
            return "this ligandbench cannot apply a saved model (it predates prediction)"
        return None

    def model_compatibility(
        self, versions: Mapping[str, Any] | None, schema: str | None
    ) -> str | None:
        """Why a model trained with ``versions`` cannot be applied by this installation,
        or None. A first look from what the registry recorded, for the selector: the
        command itself checks again, against the files, before it predicts.
        """
        reason = self.prediction_unavailable()
        if reason:
            return reason
        if schema is not None and schema not in (self.info.get("predicts") or []):
            return "its run is %r, which this build cannot apply" % (schema,)
        versions = versions or {}
        for name in ("rdkit", "xgboost"):
            if versions.get(name) != self.info.get(name):
                return "trained with %s %s; this server runs %s %s" % (
                    name,
                    versions.get(name) or "(unrecorded)",
                    name,
                    self.info.get(name),
                )
        if versions.get("featuriser") != self.info.get("featuriser"):
            return "its features come from featuriser %s; this build implements %s" % (
                versions.get("featuriser") or "(unrecorded)",
                self.info.get("featuriser"),
            )
        return None

    def start_prediction(self, run_dir: str, dataset_dir: str, out_dir: str) -> subprocess.Popen:
        """Start ``ligandbench predict`` (the saved model in ``run_dir`` on every row of the
        dataset in ``dataset_dir``, into the existing ``out_dir``) and return the process;
        the caller waits for it and hands what it printed to :meth:`prediction_outcome`.
        Held to one thread and a group of its own, like training.
        """
        self._require()
        env = dict(os.environ)
        for var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
            env[var] = "1"
        cmd = self._cmd("predict", run_dir, dataset_dir, "--out", out_dir)
        try:
            return subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
                start_new_session=True,
            )
        except OSError as exc:
            raise ToolFailed("ligandbench could not be started: %s" % exc, self.name) from exc

    def prediction_outcome(self, returncode: int | None, stdout: str, stderr: str) -> dict:
        """What a finished ``ligandbench predict`` said: its JSON line (``status``
        ``completed``). A model that cannot be applied is :class:`Incompatible`; anything
        else raises as :meth:`training_outcome` does.
        """
        out = _last_json_object(stdout)
        tail = output_tail(subprocess.CompletedProcess([], returncode or 0, stdout, stderr))
        if returncode is not None and returncode < 0:
            raise ToolFailed(
                "ligandbench predict was killed by signal %d. %s" % (-returncode, tail), self.name
            )
        if out is None:
            raise ToolFailed(
                "ligandbench predict printed no result (exit %s): %s" % (returncode, tail),
                self.name,
            )
        if returncode == 0:
            return out
        message = out.get("error") or tail
        if returncode == 2:
            raise (Incompatible if out.get("code") == "incompatible" else BadRequest)(message)
        if returncode == 3:
            raise ToolUnavailable(message, self.name)
        raise ToolFailed(message, self.name)

    # -- explanation -------------------------------------------------------
    def explanation_unavailable(self) -> str | None:
        """Why this installation cannot explain a prediction, or None when it can."""
        reason = self.prediction_unavailable()
        if reason:
            return reason
        if "explain" not in self.info:
            return "this ligandbench cannot explain a prediction (it predates attribution)"
        return None

    def explain(self, run_dir: str, smiles: str) -> dict:
        """The attributions of the saved model in ``run_dir`` for one structure."""
        with tempfile.TemporaryDirectory(prefix="ligandbench-") as out:
            self._call(self._cmd("explain", run_dir, "--out", out, "--", smiles))
            try:
                with open(os.path.join(out, "explanation.json"), encoding="utf-8") as fh:
                    return json.load(fh)
            except (OSError, ValueError) as exc:
                raise ToolFailed("ligandbench wrote no explanation: %s" % exc, self.name) from exc

    # -- similarity --------------------------------------------------------
    def similarity_unavailable(self) -> str | None:
        """Why this installation cannot prepare fingerprints, or None when it can."""
        if not self.available:
            return "ligandbench does not run in %s (it needs RDKit)" % (
                self.python or "this Python"
            )
        if "similarity" not in self.info:
            return "this ligandbench cannot compare molecules (it predates the similarity service)"
        return None

    def similarity_versions(self) -> dict:
        """What a similarity result is made under: ligandbench, RDKit, the service's own
        version, the fingerprint settings and its declared limits. Part of every cache key.
        """
        info = self.info
        return {
            "ligandbench": info.get("version", ""),
            "rdkit": info.get("rdkit", ""),
            "similarity": info.get("similarity", ""),
            "settings": info.get("similarity_settings", {}),
            "limits": info.get("similarity_limits", {}),
        }

    def start_fingerprints(self, dataset_dir: str, out_dir: str) -> subprocess.Popen:
        """Start ``ligandbench fingerprints`` for the ready dataset in ``dataset_dir``,
        writing ``fingerprints.json`` into the existing ``out_dir``. The caller waits for
        it and hands what it printed to :meth:`similarity_outcome`.
        """
        return self._start(self._cmd("fingerprints", dataset_dir, "--out", out_dir))

    def start_pairs(
        self, fingerprints: str, threshold: float, max_results: int, work_limit: int
    ) -> subprocess.Popen:
        """Start ``ligandbench pairs`` over a prepared ``fingerprints.json``."""
        return self._start(
            self._cmd(
                "pairs",
                fingerprints,
                "--threshold",
                repr(float(threshold)),
                "--max-results",
                str(int(max_results)),
                "--work-limit",
                str(int(work_limit)),
            )
        )

    def neighbours(self, fingerprints: str, row_ids: Sequence[int], k: int) -> dict:
        """The ranked neighbours of rows of a prepared set (one short command)."""
        args: list[str] = []
        for rid in row_ids:
            args += ["--row-id", str(int(rid))]
        return self._call(self._cmd("neighbours", fingerprints, "--k", str(int(k)), *args))

    def similarity_outcome(
        self, command: str, returncode: int | None, stdout: str, stderr: str
    ) -> dict:
        """What a finished similarity command printed, as a dict. Anything else raises in
        the words of ``_call``: exit 2 is the user's problem, 3 a missing tool, and a
        crash, a signal or output that is not JSON a failure of the tool's.
        """
        out = _last_json_object(stdout)
        tail = output_tail(subprocess.CompletedProcess([], returncode or 0, stdout, stderr))
        if returncode is not None and returncode < 0:
            raise ToolFailed(
                "ligandbench %s was killed by signal %d. %s" % (command, -returncode, tail),
                self.name,
            )
        if out is None:
            raise ToolFailed(
                "ligandbench %s printed no result (exit %s): %s" % (command, returncode, tail),
                self.name,
            )
        if returncode == 0:
            return out
        message = out.get("error") or tail
        if returncode == 2:
            raise BadRequest(message)
        if returncode == 3:
            raise ToolUnavailable(message, self.name)
        raise ToolFailed(message, self.name)

    # -- activity cliffs ----------------------------------------------------
    def cliffs_unavailable(self) -> str | None:
        """Why this installation cannot rank cliffs or compare a pair, or None."""
        if not self.available:
            return "ligandbench does not run in %s (it needs RDKit)" % (
                self.python or "this Python"
            )
        if "cliffs" not in self.info:
            return "this ligandbench predates the activity-cliff definition"
        return None

    def cliffs_versions(self) -> dict:
        """What a cliff list and a comparison are made under: the definition's and the MCS
        version, its fixed settings, RDKit and ligandbench.
        """
        info = self.info
        return {
            "ligandbench": info.get("version", ""),
            "rdkit": info.get("rdkit", ""),
            "cliffs": info.get("cliffs", ""),
            "mcs": info.get("mcs", ""),
            "mcs_settings": info.get("mcs_settings", {}),
        }

    def cliffs(
        self,
        dataset_dir: str,
        *,
        fingerprints: str | None = None,
        pairs: str | None = None,
        min_similarity: float | None = None,
        min_delta: float | None = None,
        limit: int | None = None,
    ) -> dict:
        """The cliff definition applied to a dataset (one short command). Without
        ``fingerprints`` and ``pairs`` it says only whether the view is refused.
        """
        args = ["cliffs", dataset_dir]
        if fingerprints:
            args += ["--fingerprints", fingerprints]
        if pairs:
            args += ["--pairs", pairs]
        if min_similarity is not None:
            args += ["--min-similarity", repr(float(min_similarity))]
        if min_delta is not None:
            args += ["--min-delta", repr(float(min_delta))]
        if limit is not None:
            args += ["--limit", str(int(limit))]
        return self._call(self._cmd(*args))

    def start_mcs(
        self, smiles_a: str, smiles_b: str, timeout: float, out_dir: str
    ) -> subprocess.Popen:
        """Start ``ligandbench mcs`` for one pair; it writes ``plain.json`` into the existing
        ``out_dir`` first. The caller waits for it and hands what it printed to
        :meth:`similarity_outcome`.
        """
        return self._start(
            self._cmd(
                "mcs", "--timeout", repr(float(timeout)), "--out", out_dir, "--", smiles_a, smiles_b
            )
        )

    def _start(self, cmd: list[str]) -> subprocess.Popen:
        """A child in a group of its own, held to one thread, for a job that can be cancelled."""
        self._require()
        env = dict(os.environ)
        for var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
            env[var] = "1"
        try:
            return subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
                start_new_session=True,
            )
        except OSError as exc:
            raise ToolFailed("ligandbench could not be started: %s" % exc, self.name) from exc

    # -- the chemical-space map ---------------------------------------------
    def space_unavailable(self) -> str | None:
        """Why this installation cannot lay out a fingerprint set, or None when it can."""
        reason = self.similarity_unavailable()
        if reason:
            return reason
        if "space" not in self.info:
            return "this ligandbench cannot draw a chemical-space map (it predates it)"
        return None

    def space_versions(self) -> dict:
        """What a layout is made under: the versions of ligandbench, RDKit and the layout
        itself, its settings and its declared limits. Part of every layout's cache key.
        """
        info = self.info
        return {
            "ligandbench": info.get("version", ""),
            "rdkit": info.get("rdkit", ""),
            "space": info.get("space", ""),
            "settings": info.get("space_settings", {}),
            "limits": info.get("space_limits", {}),
        }

    def space(self, fingerprints: str, seed: int, max_fit: int) -> dict:
        """The 2D layout of a prepared ``fingerprints.json`` (one short command)."""
        return self._call(
            self._cmd(
                "space", fingerprints, "--seed", str(int(seed)), "--max-fit", str(int(max_fit))
            )
        )

    # -- plumbing ----------------------------------------------------------
    def _require(self) -> None:
        if not self.available:
            raise ToolUnavailable(
                "ligandbench does not run in %s (it needs RDKit). Start the server from the "
                "environment drughunter is installed in, or set LIGANDBENCH_PYTHON."
                % (self.python or "this Python"),
                self.name,
            )

    def _call(self, cmd: list[str]) -> dict:
        self._require()
        proc = run(cmd, tool=self.name, timeout=self.timeout)
        try:
            out = json.loads(proc.stdout)
        except ValueError:
            raise ToolFailed(
                "ligandbench failed (exit %s): %s" % (proc.returncode, output_tail(proc)), self.name
            ) from None
        if proc.returncode == 0:
            return out
        message = out.get("error") or output_tail(proc)
        if proc.returncode == 2:
            raise BadRequest(message)
        if proc.returncode == 3:
            raise ToolUnavailable(message, self.name)
        raise ToolFailed(message, self.name)


def _last_json_object(stdout: str) -> dict | None:
    """The last line of ``stdout`` that is a JSON object: what a command prints
    last is its answer, whatever a library wrote before it.
    """
    for line in reversed((stdout or "").strip().splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                out = json.loads(line)
            except ValueError:
                continue
            if isinstance(out, dict):
                return out
    return None
