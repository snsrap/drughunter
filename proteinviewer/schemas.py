"""The API's requests: parsed and checked once, at the edge.

Each request type turns an untrusted JSON payload into typed fields, filling
in defaults and raising :class:`~proteinviewer.errors.BadRequest` for anything
unusable. The service below only ever sees these, never raw dicts.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from . import validate
from .errors import BadRequest

__all__ = [
    "BufferRequest",
    "PocketRequest",
    "SuperposeRequest",
    "PrepRequest",
    "GenerateRequest",
    "JobQuery",
    "ScoreRequest",
    "ScoreQuery",
    "ProjectRequest",
    "ProjectSaveRequest",
    "DatasetUploadRequest",
    "DatasetResolveRequest",
    "DatasetIdRequest",
    "DatasetRowsRequest",
    "DatasetSplitRequest",
    "DatasetSummaryRequest",
    "TrainingStartRequest",
    "TrainingQuery",
    "ExperimentRegisterRequest",
    "ExperimentQuery",
    "ExperimentIdRequest",
    "ExplainRequest",
    "ExperimentUpdateRequest",
    "ExperimentHealthQuery",
    "SimilarityNeighboursRequest",
    "SimilarityPairsRequest",
    "SimilarityJobQuery",
    "DEFAULT_CUTOFF",
    "DEFAULT_PAGE",
    "MAX_PAGE",
]

#: Residues within this of a site point make the pocket, Å. pocketbench's
#: default too; sent with every run, so the two never have to agree silently.
DEFAULT_CUTOFF = 6.0

#: Rows of a dataset sent at once, by default and at most. A page is what the
#: browser mounts and what gets drawn, so the ceiling is the server's.
DEFAULT_PAGE = 50
MAX_PAGE = 100

TARGET_KINDS = ("regression", "classification")
TRANSFORMS = ("identity", "pki")
SPLIT_STRATEGIES = ("random", "scaffold")
#: ``tiny`` is the small search CI runs; ``full`` is the real one.
TRAINING_PROFILES = ("full", "tiny")
#: Seeds are whole numbers from 0 to this: ligandbench's own limit, and what a
#: browser and a command line both carry without loss.
MAX_SEED = 2**32 - 1


def _seed(p: Mapping[str, Any]) -> int:
    """A whole number from 0 to ``MAX_SEED``; 0 when left out."""
    seed = validate.integer(p, "seed", 0, lo=0)
    if seed > MAX_SEED:  # not validate's own hi=, which prints it as 4.29497e+09
        raise BadRequest("seed must be at most %d" % MAX_SEED)
    return seed


@dataclass(frozen=True)
class BufferRequest:
    """``POST /api/structure``: hold this structure for later runs."""

    token: str
    data: str
    fmt: str | None

    @classmethod
    def parse(cls, p: Mapping[str, Any]) -> BufferRequest:
        data = validate.text(p, "data")
        if not data.strip():
            raise BadRequest("no structure data supplied")
        token = validate.text(p, "id") or validate.text(p, "token") or "structure"
        return cls(token, data, validate.text(p, "fmt") or None)


@dataclass(frozen=True)
class PocketRequest:
    """``POST /api/pockets``: detect pockets in a buffered structure.

    ``raw`` is the whole payload, read-only: the chosen detector takes its
    own options from it (see ``PocketDetector.options``).
    """

    token: str
    method: str
    cutoff: float
    ligands: frozenset[str]
    raw: Mapping[str, Any] = field(compare=False, repr=False)
    # The session's output directory, if it has one: every request that
    # produces a file may name it, and the artifacts are written there.
    project: str = ""

    @classmethod
    def parse(cls, p: Mapping[str, Any]) -> PocketRequest:
        return cls(
            token=validate.text(p, "token"),
            method=validate.text(p, "method", "fpocket").strip().lower(),
            cutoff=validate.number(p, "cutoff", DEFAULT_CUTOFF, lo=1.0, hi=20.0),
            ligands=validate.names(p, "ligand"),
            raw=MappingProxyType(dict(p)),
            project=validate.text(p, "project"),
        )


def _residues(p: Mapping[str, Any], key: str) -> tuple[tuple[str, int, str], ...]:
    """[[chain, number, insertion code], ...] -- the code may be left off."""
    raw = p.get(key) or []
    if not isinstance(raw, (list, tuple)):
        raise BadRequest("%s must be a list of [chain, number] residues" % key)
    out = []
    for r in raw:
        if not isinstance(r, (list, tuple)) or len(r) not in (2, 3):
            raise BadRequest("%s must be a list of [chain, number] residues" % key)
        chain, num, icode = str(r[0]), r[1], str(r[2]) if len(r) == 3 else ""
        if isinstance(num, bool):
            raise BadRequest("%s residue numbers must be integers" % key)
        try:
            num = int(num)
        except (TypeError, ValueError):
            raise BadRequest("%s residue numbers must be integers" % key) from None
        # These end up in a residue spec on pocketbench's command line:
        # nothing that would end or change one may get through.
        if (
            not chain
            or len(chain) > 4
            or not chain.isalnum()
            or not (icode == "" or icode.isalpha())
            or len(icode) > 1
        ):
            raise BadRequest("%s has an invalid residue %r" % (key, list(r)))
        out.append((chain, num, icode))
    return tuple(out)


@dataclass(frozen=True)
class SuperposeRequest:
    """``POST /api/superpose``: move one buffered structure onto another.

    ``on`` and ``mobileOn`` restrict the fit to residues of the reference and
    of the structure being moved, as ``[chain, number, insertion code]``;
    empty means the whole structure.
    """

    token: str
    reference: str
    on: tuple[tuple[str, int, str], ...]
    mobile_on: tuple[tuple[str, int, str], ...]

    @classmethod
    def parse(cls, p: Mapping[str, Any]) -> SuperposeRequest:
        token, reference = validate.text(p, "token"), validate.text(p, "reference")
        if not token or not reference:
            raise BadRequest("name the structure to move and the reference")
        return cls(token, reference, _residues(p, "on"), _residues(p, "mobileOn"))


@dataclass(frozen=True)
class PrepRequest:
    """``POST /api/prep``: prepare a buffered structure with quickprep."""

    token: str
    ph: float
    # Residues per chain that must not be rebuilt as loops -- see prep.py.
    no_rebuild: Mapping[str, tuple[int, ...]]
    project: str = ""

    @classmethod
    def parse(cls, p: Mapping[str, Any]) -> PrepRequest:
        raw = p.get("noRebuild") or {}
        if not isinstance(raw, Mapping):
            raise BadRequest("noRebuild must map chain ids to residue numbers")
        no_rebuild = {}
        for chain, nums in raw.items():
            if isinstance(nums, (str, bytes)) or not isinstance(nums, (list, tuple)):
                raise BadRequest("noRebuild must map chain ids to residue numbers")
            try:
                no_rebuild[str(chain)] = tuple(int(n) for n in nums)
            except (TypeError, ValueError):
                raise BadRequest("noRebuild residue numbers must be integers") from None
        return cls(
            validate.text(p, "token"),
            validate.number(p, "ph", 7.0, lo=0.0, hi=14.0),
            MappingProxyType(no_rebuild),
            validate.text(p, "project"),
        )


@dataclass(frozen=True)
class GenerateRequest:
    """``POST /api/generate``: start NEAT-POCKET on pockets of the last run."""

    token: str
    ranks: frozenset[int]
    n: int
    cfg: float
    batch_size: int
    project: str = ""

    @classmethod
    def parse(cls, p: Mapping[str, Any]) -> GenerateRequest:
        raw = p.get("ranks") or []
        if not isinstance(raw, (list, tuple)):
            raise BadRequest("ranks must be a list of pocket ranks")
        try:
            ranks = frozenset(int(r) for r in raw)
        except (TypeError, ValueError):
            raise BadRequest("ranks must be a list of pocket ranks") from None
        if not ranks:
            raise BadRequest("no pockets selected")
        return cls(
            validate.text(p, "token"),
            ranks,
            validate.integer(p, "n", 50, lo=1, hi=500),
            validate.number(p, "cfg", 0.5),
            validate.integer(p, "batch_size", 50, lo=1, hi=500),
            validate.text(p, "project"),
        )


@dataclass(frozen=True)
class ScoreQuery:
    """``GET /api/score-job?id=…``."""

    job_id: str

    @classmethod
    def parse(cls, q: Mapping[str, str]) -> ScoreQuery:
        return cls(q.get("id", ""))


@dataclass(frozen=True)
class JobQuery:
    """``GET /api/job?id=…[&mols=1][&table=1]``."""

    job_id: str
    molecules: bool
    table: bool

    @classmethod
    def parse(cls, q: Mapping[str, str]) -> JobQuery:
        return cls(q.get("id", ""), q.get("mols") == "1", q.get("table") == "1")


@dataclass(frozen=True)
class ScoreRequest:
    """``POST /api/score-poses``: score a finished job's poses in their pocket.

    ``token`` names the structure whose pocket run the poses were generated
    for: its points set each box. The scorer's own options (the mode, the room
    around the points) are checked against what pocketbench publishes, not
    here.
    """

    job: str
    token: str
    scorer: str
    raw: Mapping[str, Any]
    ranks: frozenset[int] = frozenset()
    project: str = ""

    @classmethod
    def parse(cls, p: Mapping[str, Any]) -> ScoreRequest:
        raw = p.get("ranks") or []
        if not isinstance(raw, (list, tuple)):
            raise BadRequest("ranks must be a list of pocket ranks")
        try:
            ranks = frozenset(int(r) for r in raw)
        except (TypeError, ValueError):
            raise BadRequest("ranks must be a list of pocket ranks") from None
        return cls(
            validate.text(p, "job"),
            validate.text(p, "token"),
            validate.text(p, "scorer"),
            p,
            ranks,
            validate.text(p, "project"),
        )


@dataclass(frozen=True)
class ProjectRequest:
    """``POST /api/project``: start an output directory for this session."""

    name: str

    @classmethod
    def parse(cls, p: Mapping[str, Any]) -> ProjectRequest:
        return cls(validate.text(p, "name"))


@dataclass(frozen=True)
class ProjectSaveRequest:
    """``POST /api/project/save``: copy the project to a path the user gave.

    ``session`` is the viewer's own reopenable state, which only the page
    has; it is written into the project before the copy, so what lands on
    disk includes it.
    """

    project: str
    path: str
    session: Mapping[str, Any] | None
    overwrite: bool

    @classmethod
    def parse(cls, p: Mapping[str, Any]) -> ProjectSaveRequest:
        project = validate.text(p, "project")
        if not project:
            raise BadRequest("no project to save")
        session = p.get("session")
        if session is not None and not isinstance(session, Mapping):
            raise BadRequest("session must be the viewer's state object")
        return cls(
            project,
            validate.text(p, "path"),
            MappingProxyType(dict(session)) if session is not None else None,
            bool(p.get("overwrite")),
        )


@dataclass(frozen=True)
class DatasetUploadRequest:
    """``POST /api/dataset/upload``: keep a CSV, staged until its columns are
    chosen. ``name`` is the file's own name, shown back to the user.
    """

    name: str
    data: str

    @classmethod
    def parse(cls, p: Mapping[str, Any]) -> DatasetUploadRequest:
        data = validate.text(p, "data")
        if not data.strip():
            raise BadRequest("the file is empty")
        name = validate.text(p, "name", "dataset.csv").replace("\\", "/").rsplit("/", 1)[-1]
        return cls(name.strip()[:200] or "dataset.csv", data)


def _assay_choice(p: Mapping[str, Any]) -> dict:
    """The assay choice of a resolve request (contract C2): ``assay_column`` names a column,
    ``assay_single: true`` says every row is one assay, neither leaves it undeclared.
    """
    column = p.get("assay_column")
    single = p.get("assay_single")
    if column is not None and (not isinstance(column, str) or not column):
        raise BadRequest("assay_column must be a column name or null")
    if single is not None and not isinstance(single, bool):
        raise BadRequest("assay_single must be true or false")
    if column is not None and single:
        raise BadRequest("choose an assay column or say every row is one assay, not both")
    if column is not None:
        return {"assay": {"kind": "column", "column": column}}
    if single:
        return {"assay": {"kind": "single"}}
    return {}


@dataclass(frozen=True)
class DatasetResolveRequest:
    """``POST /api/dataset/resolve``: the choices that turn a staged CSV (or a
    ready dataset, afresh) into a dataset.

    ``config`` is what ligandbench takes: the structure column, and a target --
    or None, for a dataset used only for prediction. Which task a column is for
    and what its qualifier column and units are cannot be inferred, so the
    request says: ``qualifier_column`` must be present, null meaning none.
    """

    dataset_id: str
    config: Mapping[str, Any]

    @classmethod
    def parse(cls, p: Mapping[str, Any]) -> DatasetResolveRequest:
        dataset_id = validate.text(p, "dataset_id")
        structure = validate.text(p, "structure_column")
        if not dataset_id or not structure:
            raise BadRequest("name the dataset and its structure column")
        assay = _assay_choice(p)
        column = validate.text(p, "target_column")
        if not column:
            return cls(dataset_id, {"structure_column": structure, "target": None, **assay})
        kind = validate.text(p, "target_kind")
        if kind not in TARGET_KINDS:
            raise BadRequest("say whether %r is %s" % (column, " or ".join(TARGET_KINDS)))
        if "qualifier_column" not in p:
            raise BadRequest("confirm the qualifier column for %r, or send null for none" % column)
        qualifier = p["qualifier_column"]
        if qualifier is not None and (not isinstance(qualifier, str) or not qualifier):
            raise BadRequest("qualifier_column must be a column name or null")
        target: dict[str, Any] = {
            "column": column,
            "kind": kind,
            "qualifier_column": qualifier,
            "positive_class": validate.text(p, "positive_class") or None,
        }
        if kind == "regression":
            if not isinstance(p.get("source_units"), str):
                raise BadRequest("confirm the units of %r (an empty string for none)" % column)
            transform = validate.choice(p, "transform", TRANSFORMS, "identity")
            target.update(transform=transform, source_units=p["source_units"])
        return cls(
            dataset_id,
            MappingProxyType({"structure_column": structure, "target": target, **assay}),
        )


@dataclass(frozen=True)
class DatasetIdRequest:
    """``POST /api/dataset/cancel`` and ``GET /api/dataset?id=...``."""

    dataset_id: str

    @classmethod
    def parse(cls, p: Mapping[str, Any]) -> DatasetIdRequest:
        dataset_id = validate.text(p, "dataset_id") or validate.text(p, "id")
        if not dataset_id:
            raise BadRequest("name the dataset")
        return cls(dataset_id)


@dataclass(frozen=True)
class DatasetRowsRequest:
    """``POST /api/dataset/rows``: one page of a dataset, sorted and filtered.

    ``sort`` is ``{key, dir}`` and ``filters`` a list of ``{key, op, value}``;
    both are checked against the dataset's columns where those are known
    (see ``rowquery``). ``depict`` asks for each row's drawing too.
    """

    dataset_id: str
    offset: int
    limit: int
    sort: Mapping[str, Any] | None
    filters: tuple[Mapping[str, Any], ...]
    depict: bool

    @classmethod
    def parse(cls, p: Mapping[str, Any]) -> DatasetRowsRequest:
        dataset_id = validate.text(p, "dataset_id")
        if not dataset_id:
            raise BadRequest("name the dataset")
        sort = p.get("sort")
        if sort is not None and not isinstance(sort, Mapping):
            raise BadRequest("sort must be {key, dir}")
        filters = p.get("filters") or []
        if not isinstance(filters, (list, tuple)) or not all(
            isinstance(f, Mapping) for f in filters
        ):
            raise BadRequest("filters must be a list of {key, op, value}")
        return cls(
            dataset_id,
            validate.integer(p, "offset", 0, lo=0),
            validate.integer(p, "limit", DEFAULT_PAGE, lo=1, hi=MAX_PAGE),
            MappingProxyType(dict(sort)) if sort is not None else None,
            tuple(MappingProxyType(dict(f)) for f in filters),
            p.get("depict", True) is not False,
        )


@dataclass(frozen=True)
class DatasetSplitRequest:
    """``POST /api/dataset/splits``: five repeated holdouts of a ready dataset by
    one strategy. ``strategy`` must be named; ``seed`` is a whole number from 0
    (0 when left out) and is echoed back, since it is what makes the split repeatable.
    """

    dataset_id: str
    strategy: str
    seed: int

    @classmethod
    def parse(cls, p: Mapping[str, Any]) -> DatasetSplitRequest:
        dataset_id = validate.text(p, "dataset_id")
        if not dataset_id:
            raise BadRequest("name the dataset")
        if not validate.text(p, "strategy"):
            raise BadRequest("say which strategy: %s" % " or ".join(SPLIT_STRATEGIES))
        strategy = validate.choice(p, "strategy", SPLIT_STRATEGIES, "")
        return cls(dataset_id, strategy, _seed(p))


@dataclass(frozen=True)
class DatasetSummaryRequest:
    """``GET /api/dataset/summary?id=...``: the statistics of a ready dataset."""

    dataset_id: str

    @classmethod
    def parse(cls, p: Mapping[str, Any]) -> DatasetSummaryRequest:
        dataset_id = validate.text(p, "dataset_id") or validate.text(p, "id")
        if not dataset_id:
            raise BadRequest("name the dataset")
        return cls(dataset_id)


@dataclass(frozen=True)
class TrainingStartRequest:
    """``POST /api/training``: train a model on a ready dataset.

    ``seed`` is a whole number from 0 (0 when left out), as for a split.
    ``production_strategy`` names the split whose validation scores choose the
    model that is refitted on every eligible row; it is fixed before any test
    score exists and defaults to ``scaffold``. ``profile`` is the search: ``full``
    unless a test asks for ``tiny``.
    """

    dataset_id: str
    seed: int
    production_strategy: str
    profile: str

    @classmethod
    def parse(cls, p: Mapping[str, Any]) -> TrainingStartRequest:
        dataset_id = validate.text(p, "dataset_id")
        if not dataset_id:
            raise BadRequest("name the dataset")
        return cls(
            dataset_id,
            _seed(p),
            validate.choice(p, "production_strategy", SPLIT_STRATEGIES, "scaffold"),
            validate.choice(p, "profile", TRAINING_PROFILES, "full"),
        )


@dataclass(frozen=True)
class TrainingQuery:
    """``GET /api/training?id=...``, ``GET /api/training/run?id=...`` and
    ``POST /api/training/cancel`` (the id in the body, as ``id``).
    """

    run_id: str

    @classmethod
    def parse(cls, p: Mapping[str, Any]) -> TrainingQuery:
        run_id = validate.text(p, "id") or validate.text(p, "run_id")
        if not run_id:
            raise BadRequest("name the training run")
        return cls(run_id)


# -- applying a registered model to a dataset -----------------------------------
_PREDICTION_KEY = re.compile(r"^pred_[0-9a-f]{32}_[0-9a-f]{12}$")


@dataclass(frozen=True)
class PredictionStartRequest:
    """``POST /api/dataset/predict``: apply a registered experiment's model to every row
    of a ready dataset. There is nothing else to choose: the whole dataset, whatever the
    page is filtered to, and the model exactly as it was trained.
    """

    dataset_id: str
    experiment_id: str

    @classmethod
    def parse(cls, p: Mapping[str, Any]) -> PredictionStartRequest:
        dataset_id = validate.text(p, "dataset_id")
        if not dataset_id:
            raise BadRequest("name the dataset")
        return cls(dataset_id, _experiment_id({"id": p.get("experiment_id")}, required=True))


@dataclass(frozen=True)
class ExplainRequest:
    """``POST /api/dataset/explain``: the attributions of one registered model for one row."""

    dataset_id: str
    row_id: int
    experiment_id: str

    @classmethod
    def parse(cls, p: Mapping[str, Any]) -> ExplainRequest:
        dataset_id = validate.text(p, "dataset_id")
        if not dataset_id:
            raise BadRequest("name the dataset")
        if p.get("row_id") is None or p.get("row_id") == "":
            raise BadRequest("name the row (row_id)")
        row_id = validate.integer(p, "row_id", 0, lo=0)
        return cls(
            dataset_id, row_id, _experiment_id({"id": p.get("experiment_id")}, required=True)
        )


@dataclass(frozen=True)
class PredictionQuery:
    """``GET /api/dataset/predict?id=...`` and ``POST /api/dataset/predict/cancel``."""

    job_id: str

    @classmethod
    def parse(cls, p: Mapping[str, Any]) -> PredictionQuery:
        job_id = validate.text(p, "id") or validate.text(p, "job_id")
        if not job_id:
            raise BadRequest("name the prediction job")
        return cls(job_id)


@dataclass(frozen=True)
class PredictionSetRequest:
    """``POST /api/dataset/predictions/delete``: one kept set of predictions."""

    dataset_id: str
    key: str

    @classmethod
    def parse(cls, p: Mapping[str, Any]) -> PredictionSetRequest:
        dataset_id = validate.text(p, "dataset_id")
        if not dataset_id:
            raise BadRequest("name the dataset")
        key = validate.text(p, "key")
        if not key or not _PREDICTION_KEY.match(key):
            raise BadRequest("name the set of predictions by its key")
        return cls(dataset_id, key)


# -- the experiment registry --------------------------------------------------
#: What a training run id looks like (``run-`` and twelve hex digits today); the
#: shape is checked loosely so a change in how runs are named does not break it.
_RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
#: The shape of an experiment id, a uuid. The registry checks the rest (version
#: and variant) and answers 404 for a well-formed id it never made.
_EXPERIMENT_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
#: Facts of a run. They cannot be edited; a request that tries says so by name
#: rather than silently ignoring them. (The registry's database refuses them too.)
IMMUTABLE_FIELDS = frozenset(
    {
        "source_run_id",
        "run_id",
        "model_family",
        "initiator",
        "created_utc",
        "updated_utc",
        "run_created_utc",
        "dataset_id",
        "dataset_hash",
        "task",
        "target_column",
        "target",
        "production_strategy",
        "production",
        "artifact_path",
        "splits",
        "repeat_configs",
        "feature_schema",
        "metrics",
        "validation_trace",
        "versions",
        "checksums",
        "run",
        "state",
        "state_detail",
    }
)
NAME_MAX = 200
ANNOTATIONS_MAX = 32
ANNOTATION_KEY_MAX = 64
ANNOTATION_VALUE_MAX = 2000
_TRUE = ("1", "true", "yes", "on")
_FALSE = ("0", "false", "no", "off")


def _experiment_id(p: Mapping[str, Any], *, required: bool) -> str:
    v = validate.text(p, "id").strip().lower()
    if not v:
        if required:
            raise BadRequest("name the experiment (its id)")
        return ""
    if not _EXPERIMENT_ID.match(v):
        raise BadRequest("an experiment id is a uuid, like 123e4567-e89b-42d3-a456-426614174000")
    return v


def _name(p: Mapping[str, Any]) -> str:
    v = validate.text(p, "name").strip()
    if not v:
        raise BadRequest("name the experiment: the name must be some text")
    if len(v) > NAME_MAX or any(ord(c) < 32 or ord(c) == 127 for c in v):
        raise BadRequest("the name must be at most %d characters on one line" % NAME_MAX)
    return v


def _annotations(value: Any) -> Mapping[str, str]:
    if not isinstance(value, Mapping):
        raise BadRequest("annotations must be an object of text notes")
    if len(value) > ANNOTATIONS_MAX:
        raise BadRequest("annotations are at most %d notes" % ANNOTATIONS_MAX)
    for k, v in value.items():
        if not isinstance(k, str) or not isinstance(v, str):
            raise BadRequest("annotations are text keys with text values")
        if not k.strip() or len(k) > ANNOTATION_KEY_MAX or len(v) > ANNOTATION_VALUE_MAX:
            raise BadRequest(
                "an annotation key is 1-%d characters and its value at most %d"
                % (ANNOTATION_KEY_MAX, ANNOTATION_VALUE_MAX)
            )
    return MappingProxyType(dict(value))


def _flag(p: Mapping[str, Any], key: str, default: bool) -> bool:
    v = p.get(key)
    if v is None or v == "":
        return default
    if isinstance(v, bool):
        return v
    word = str(v).strip().lower()
    if word in _TRUE:
        return True
    if word in _FALSE:
        return False
    raise BadRequest("%s must be true or false" % key)


@dataclass(frozen=True)
class ExperimentRegisterRequest:
    """``POST /api/experiments``: keep a completed training run, under a name."""

    run_id: str
    name: str

    @classmethod
    def parse(cls, p: Mapping[str, Any]) -> ExperimentRegisterRequest:
        run_id = validate.text(p, "run_id").strip()
        if not run_id:
            raise BadRequest("name the training run to register (run_id)")
        if not _RUN_ID.match(run_id):
            raise BadRequest("%r is not a training run id" % run_id[:80])
        return cls(run_id, _name(p))


@dataclass(frozen=True)
class ExperimentQuery:
    """``GET /api/experiments``: every selectable experiment, or with ``id`` one
    experiment in any state. ``all=true`` lists every record, whatever its state
    (what a registry page shows beside the failures).
    """

    experiment_id: str  # "" for the list
    everything: bool

    @classmethod
    def parse(cls, p: Mapping[str, Any]) -> ExperimentQuery:
        return cls(_experiment_id(p, required=False), _flag(p, "all", False))


@dataclass(frozen=True)
class ExperimentIdRequest:
    """``POST /api/experiments/delete``: the experiment, by id."""

    experiment_id: str

    @classmethod
    def parse(cls, p: Mapping[str, Any]) -> ExperimentIdRequest:
        return cls(_experiment_id(p, required=True))


@dataclass(frozen=True)
class ExperimentUpdateRequest:
    """``POST /api/experiments/update``: ``name`` and/or ``annotations`` of one
    experiment. A field that is left out is left alone; ``annotations`` replaces
    the whole set of notes. Nothing else can be changed: the model, target,
    splits and metrics are facts of the run, and asking for one is refused by name.
    """

    experiment_id: str
    name: str | None
    annotations: Mapping[str, str] | None

    @classmethod
    def parse(cls, p: Mapping[str, Any]) -> ExperimentUpdateRequest:
        for key in p:
            if key in IMMUTABLE_FIELDS:
                raise BadRequest(
                    "%r is a fact of the training run and cannot be changed; register a new "
                    "run to get a different one (only name and annotations can be edited)" % key
                )
            if key not in ("id", "name", "annotations"):
                raise BadRequest("unknown field %r (only name and annotations can be edited)" % key)
        experiment_id = _experiment_id(p, required=True)
        name = _name(p) if p.get("name") is not None else None
        notes = _annotations(p["annotations"]) if p.get("annotations") is not None else None
        if name is None and notes is None:
            raise BadRequest("say what to change: name and/or annotations")
        return cls(experiment_id, name, notes)


@dataclass(frozen=True)
class ExperimentHealthQuery:
    """``GET /api/experiments/health``: ``deep=false`` skips re-hashing every file."""

    deep: bool

    @classmethod
    def parse(cls, p: Mapping[str, Any]) -> ExperimentHealthQuery:
        return cls(_flag(p, "deep", True))


# -- export of the filtered table (export.py) ---------------------------------------------
@dataclass(frozen=True)
class DatasetExportRequest:
    """``GET /api/dataset/export``: every row matching the filter, in the sort, as a CSV
    (``part=csv``, the default) or the sidecar that describes it (``part=sidecar``).
    ``sort`` and ``filters`` are the JSON of what ``/api/dataset/rows`` takes, in the query.
    """

    dataset_id: str
    sort: Mapping[str, Any] | None
    filters: tuple[Mapping[str, Any], ...]
    part: str

    @classmethod
    def parse(cls, p: Mapping[str, Any]) -> DatasetExportRequest:
        dataset_id = validate.text(p, "dataset_id")
        if not dataset_id:
            raise BadRequest("name the dataset")
        part = validate.text(p, "part", "csv")
        if part not in ("csv", "sidecar"):
            raise BadRequest("part must be csv or sidecar")
        decoded: dict[str, Any] = {}
        for key in ("sort", "filters"):
            raw = validate.text(p, key)
            try:
                decoded[key] = json.loads(raw) if raw else None
            except ValueError:
                raise BadRequest("%s must be JSON" % key) from None
        sort, filters = decoded["sort"], decoded["filters"] or []
        if sort is not None and not isinstance(sort, Mapping):
            raise BadRequest("sort must be {key, dir}")
        if not isinstance(filters, list) or not all(isinstance(f, Mapping) for f in filters):
            raise BadRequest("filters must be a list of {key, op, value}")
        return cls(
            dataset_id,
            MappingProxyType(dict(sort)) if sort is not None else None,
            tuple(MappingProxyType(dict(f)) for f in filters),
            part,
        )


__all__ += ["DatasetExportRequest"]


# -- similarity (the SAR analysis service; routes under /api/dataset/similarity) ---------


@dataclass(frozen=True)
class SimilarityNeighboursRequest:
    """``POST /api/dataset/similarity/neighbours``: each named row's own ranked top-k."""

    dataset_id: str
    row_ids: tuple[int, ...]
    k: int

    @classmethod
    def parse(cls, p: Mapping[str, Any]) -> SimilarityNeighboursRequest:
        dataset_id = validate.text(p, "dataset_id")
        if not dataset_id:
            raise BadRequest("name the dataset")
        raw = p.get("row_ids", p.get("row_id"))
        if isinstance(raw, int) and not isinstance(raw, bool):
            raw = [raw]
        if (
            not isinstance(raw, list)
            or not raw
            or any(not isinstance(r, int) or isinstance(r, bool) or r < 0 for r in raw)
        ):
            raise BadRequest("row_ids must be a list of row ids (whole numbers, 0 or more)")
        k = validate.integer(p, "k", 10, lo=1, hi=100)
        return cls(dataset_id, tuple(dict.fromkeys(raw)), k)


@dataclass(frozen=True)
class SimilarityPairsRequest:
    """``POST /api/dataset/similarity/pairs``: every pair with similarity >= ``threshold``.
    A different threshold is a different request with its own answer.
    """

    dataset_id: str
    threshold: float
    max_results: int | None

    @classmethod
    def parse(cls, p: Mapping[str, Any]) -> SimilarityPairsRequest:
        dataset_id = validate.text(p, "dataset_id")
        if not dataset_id:
            raise BadRequest("name the dataset")
        if p.get("threshold") in (None, ""):
            raise BadRequest("say the similarity threshold (0 to 1)")
        threshold = validate.number(p, "threshold", 0.0, lo=0.0, hi=1.0)
        has_limit = p.get("max_results") not in (None, "")
        max_results = validate.integer(p, "max_results", 0, lo=1) if has_limit else None
        return cls(dataset_id, threshold, max_results)


@dataclass(frozen=True)
class SimilarityJobQuery:
    """``GET /api/dataset/similarity/job?id=...`` and ``POST .../cancel``."""

    job_id: str

    @classmethod
    def parse(cls, p: Mapping[str, Any]) -> SimilarityJobQuery:
        job_id = validate.text(p, "job_id") or validate.text(p, "id")
        if not job_id:
            raise BadRequest("name the similarity job")
        return cls(job_id)


@dataclass(frozen=True)
class SimilarMoleculesRequest:
    """``POST /api/dataset/similarity/molecule``: one row's nearest neighbours with what was
    measured and predicted for them (needs the dataset's fingerprints, as neighbours does).
    """

    dataset_id: str
    row_id: int
    k: int

    @classmethod
    def parse(cls, p: Mapping[str, Any]) -> SimilarMoleculesRequest:
        dataset_id = validate.text(p, "dataset_id")
        if not dataset_id:
            raise BadRequest("name the dataset")
        if p.get("row_id") is None or p.get("row_id") == "":
            raise BadRequest("name the row (row_id)")
        return cls(
            dataset_id,
            validate.integer(p, "row_id", 0, lo=0),
            validate.integer(p, "k", 10, lo=1, hi=100),
        )


@dataclass(frozen=True)
class SeriesRequest:
    """``GET /api/dataset/series?id=...&min_size=...``: the dataset's scaffold series."""

    dataset_id: str
    min_size: int

    @classmethod
    def parse(cls, p: Mapping[str, Any]) -> SeriesRequest:
        dataset_id = validate.text(p, "dataset_id") or validate.text(p, "id")
        if not dataset_id:
            raise BadRequest("name the dataset")
        return cls(dataset_id, _series_min_size(p))


@dataclass(frozen=True)
class SeriesRgroupsRequest:
    """``POST /api/dataset/series/rgroups``: the R-group table of one series, named by its
    scaffold as the series list gave it (never the empty scaffold: it has no core).
    """

    dataset_id: str
    scaffold: str
    min_size: int
    assay: str | None

    @classmethod
    def parse(cls, p: Mapping[str, Any]) -> SeriesRgroupsRequest:
        dataset_id = validate.text(p, "dataset_id") or validate.text(p, "id")
        if not dataset_id:
            raise BadRequest("name the dataset")
        scaffold = validate.text(p, "scaffold")
        if not scaffold.strip():
            raise BadRequest("name the series by its scaffold; acyclic molecules have none")
        if len(scaffold) > 2000:
            raise BadRequest("the scaffold is too long")
        assay = p.get("assay")
        if assay is not None and not isinstance(assay, str):
            raise BadRequest("assay must be a string")
        return cls(dataset_id, scaffold, _series_min_size(p), assay or None)


def _series_min_size(p: Mapping[str, Any]) -> int:
    return validate.integer(p, "min_size", 3, lo=2, hi=1000)


# -- the chemical-space map (space.py; routes under /api/dataset/space) ---------------------


@dataclass(frozen=True)
class SpaceLayoutRequest:
    """``POST /api/dataset/space``: the layout of a dataset's prepared fingerprints.

    ``seed`` (0 when left out) chooses the sample the axes are fitted on above the fit
    bound; ``max_fit`` may lower that bound, never raise it.
    """

    dataset_id: str
    seed: int
    max_fit: int | None

    @classmethod
    def parse(cls, p: Mapping[str, Any]) -> SpaceLayoutRequest:
        dataset_id = validate.text(p, "dataset_id")
        if not dataset_id:
            raise BadRequest("name the dataset")
        has_fit = p.get("max_fit") not in (None, "")
        return cls(
            dataset_id,
            _seed(p),
            validate.integer(p, "max_fit", 3, lo=3) if has_fit else None,
        )


SPACE_MODES = ("target", "prediction", "residual")


@dataclass(frozen=True)
class SpaceColourRequest:
    """``POST /api/dataset/space/colour``: the colours of a layout's points, by the target,
    a model's prediction or its residual. A prediction or residual names the set of
    predictions (which names the model); it is its own answer with its own scale.
    """

    dataset_id: str
    layout: str
    mode: str
    prediction_set: str

    @classmethod
    def parse(cls, p: Mapping[str, Any]) -> SpaceColourRequest:
        dataset_id = validate.text(p, "dataset_id")
        layout = validate.text(p, "layout")
        if not dataset_id or not layout:
            raise BadRequest("name the dataset and the layout")
        return cls(
            dataset_id,
            layout,
            validate.choice(p, "mode", SPACE_MODES, "target"),
            validate.text(p, "prediction_set"),
        )


@dataclass(frozen=True)
class SpaceMatchRequest:
    """``POST /api/dataset/space/match``: which points of a layout hold a row the grid's
    filter keeps (``filters`` as ``/api/dataset/rows`` takes them).
    """

    dataset_id: str
    layout: str
    filters: tuple[Mapping[str, Any], ...]

    @classmethod
    def parse(cls, p: Mapping[str, Any]) -> SpaceMatchRequest:
        dataset_id = validate.text(p, "dataset_id")
        layout = validate.text(p, "layout")
        if not dataset_id or not layout:
            raise BadRequest("name the dataset and the layout")
        filters = p.get("filters") or []
        if not isinstance(filters, (list, tuple)) or not all(
            isinstance(f, Mapping) for f in filters
        ):
            raise BadRequest("filters must be a list of {key, op, value}")
        return cls(dataset_id, layout, tuple(MappingProxyType(dict(f)) for f in filters))


__all__ += ["SpaceLayoutRequest", "SpaceColourRequest", "SpaceMatchRequest", "SPACE_MODES"]


# -- activity cliffs (routes under /api/dataset/cliffs) -----------------------------------


@dataclass(frozen=True)
class CliffsRequest:
    """``POST /api/dataset/cliffs``: the ranked cliff list. Lowering ``min_similarity`` is a
    new threshold-pair query; ``limit`` is applied after ranking.
    """

    dataset_id: str
    min_similarity: float | None
    min_delta: float | None
    limit: int | None

    @classmethod
    def parse(cls, p: Mapping[str, Any]) -> CliffsRequest:
        dataset_id = validate.text(p, "dataset_id")
        if not dataset_id:
            raise BadRequest("name the dataset")

        def given(key: str) -> bool:
            return p.get(key) not in (None, "")

        return cls(
            dataset_id,
            validate.number(p, "min_similarity", 0.0, lo=0.0, hi=1.0)
            if given("min_similarity")
            else None,
            validate.number(p, "min_delta", 0.0, lo=0.0) if given("min_delta") else None,
            validate.integer(p, "limit", 50, lo=1, hi=500) if given("limit") else None,
        )


@dataclass(frozen=True)
class CliffPairRequest:
    """``POST /api/dataset/cliffs/compare`` (and ``GET .../models``): two rows of a dataset."""

    dataset_id: str
    row_a: int
    row_b: int
    timeout: float | None

    @classmethod
    def parse(cls, p: Mapping[str, Any]) -> CliffPairRequest:
        dataset_id = validate.text(p, "dataset_id")
        if not dataset_id:
            raise BadRequest("name the dataset")
        if p.get("row_a") in (None, "") or p.get("row_b") in (None, ""):
            raise BadRequest("name the two rows (row_a, row_b)")
        a = validate.integer(p, "row_a", 0, lo=0)
        b = validate.integer(p, "row_b", 0, lo=0)
        if a == b:
            raise BadRequest("a pair is two different rows")
        timeout = (
            validate.number(p, "timeout", 5.0, lo=0.001, hi=60.0)
            if p.get("timeout") not in (None, "")
            else None
        )
        return cls(dataset_id, a, b, timeout)


__all__ += ["CliffsRequest", "CliffPairRequest"]
