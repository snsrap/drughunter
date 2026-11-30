# SAR analysis: shared contracts and issue map

_Reproduced from GitHub issue #30. The contracts C1-C7 below are normative for drafts #31-#37._

Follow-on to **QSAR panel MVP** (closed once #21 is closed). The MVP treats each
molecule alone, or the dataset as a flat list. This milestone relates molecules
to each other on the ligands page: neighbours, cliffs, series, transformations.

Numeric dependencies are GitHub issue numbers.

| Draft | Scope | Depends on |
| --- | --- | --- |
| #31 | Assay column/declaration in the resolver, fingerprint preparation, neighbour and threshold-pair queries | MVP |
| #32 | "Similar molecules" in the molecule detail view | #31 |
| #33 | Activity-cliff list and side-by-side atom diff | #31 |
| #34 | Scaffold/series grouping, per-series statistics, R-group table | #31 (assay contract) |
| #35 | Matched-pair transformations for the open dataset | #31, #33, #5 |
| #36 | 2D chemical-space map linked to the grid | #31 (fingerprints only) |
| #37 | CSV export of the filtered table with predictions | MVP |

Suggested order: #31 → #32/#33 → #34 → #35 → #36. #37 is independent of the rest except for C5 and can go first. #31 contains a resolver change (C2) that blocks every delta-based view.

## Relation to #5

[#5](https://github.com/snsrap/drughunter/issues/5) is the **ChEMBL ingest and
CLI/library** foundation: it curates public activity data and derives MMPs and
cliffs, and states "Viewer or API changes" and "R-group decomposition" are out of
scope. These drafts are the **viewer side for a user's own uploaded dataset**.
Rules to keep them from colliding:

- Pair and cliff *definitions* (MMP via `mmpdb`, SALI, activity threshold in log
  units, assay-grouping rule) are owned by #5. Drafts #33 and #35 reuse them and
  must not fork the definitions. Until #5 lands, #33 ships the fingerprint
  cliff (Tanimoto on ECFP4) that #5 itself calls a later addition, labelled as such.
- #5's acceptance text still says "a sibling ligand package exists"; `ligandbench`
  has existed since the MVP. Update #5 to say "extend `ligandbench`" before work starts.
- #5 has no milestone. Suggest assigning it to **SAR analysis**.
- R-group decomposition (#34) is new scope that #5 excludes.

## Shared contracts

These are defined once here; each draft refers to them by name and must not restate
a weaker version.

### C1. Structural eligibility vs activity comparability

Two separate gates, never conflated.

- **Structural eligibility.** A row with a valid parsed structure takes part in
  fingerprints, similarity, neighbour lists, scaffold grouping and embeddings,
  whatever its target state (exact, censored `<`/`>`, missing, or no target at all).
  Rows with no valid structure are listed with a reason and take part in nothing.
- **Activity comparability.** Only exact (`=`) measurements, with the same units and
  transform, in the same assay (C2), enter numerical activity summaries, deltas,
  SALI, matched-pair statistics and series statistics. A censored value is shown
  with its qualifier and counted separately; it is never averaged or subtracted.
- **Target kinds.** Regression: all of the above. Binary/multiclass classification:
  no deltas or SALI; neighbour and series views show class labels and class
  composition (counts, majority class), the cliff view is replaced by "label
  flips between near neighbours" (same definition of similarity, label differs).
  No target: structural features only; activity columns, cliffs and residuals are
  absent with a stated reason, not empty.

### C2. Assay comparability (upload contract)

The resolver today has no assay column. The MVP's resolution dialog gains, in a
prerequisite change tracked by #31:

- an optional **assay/group column** mapping, confirmed like the target column, or
- an explicit **"all rows are one assay"** declaration.

With neither, the dataset is `assay: undeclared`: activity comparability across rows
is **not assumed**; delta-based views (cliffs, pairs, series statistics) show the
declaration prompt instead of results. Rows with a blank assay value under a mapped
column are structurally eligible but not activity-comparable with anything, and are
counted. The assay configuration (column name or single-assay declaration) is part
of every result's identity/cache key and is recorded with it. Neighbour and series
summaries apply the same rule as cliffs and pairs.

### C3. Structure identity

- **Canonical identity** = the canonical structure key (stereo, charge, salts and
  tautomer as stored, without silent normalisation, as in the MVP). Two rows are
  "the same structure" only if their canonical keys are equal. Row ids are
  dataset-local and say nothing about identity across uploads.
- **Fingerprint equality** (Tanimoto = 1.0) is reported separately and is not called
  a duplicate: different structures can share a fingerprint. Such pairs are listed as
  "indistinguishable by ECFP4" and handled explicitly in SALI (below), not by
  canonical-duplicate logic.
- **Replicates.** Several rows with the same canonical key in the same assay are one
  compound for analysis: aggregated to the median with n and spread, and the
  contributing source row ids retained. Counts of "pairs" and "molecules" always mean
  distinct compounds, never measurement combinations.

### C4. Pair query over shared fingerprints

One server-side service owns pairwise similarity. It exposes two operations over the
same fingerprint set (prepared once, independently of any pairwise job):

1. **Neighbour query:** ranked top-k for a row (see #31).
2. **Threshold-pair query:** all pairs with similarity >= t, bounded by a declared
   work limit. If the limit prevents a complete answer the result says "incomplete",
   with the part examined, instead of dropping pairs silently. Result limits are
   applied **after** ranking, and the response reports total qualifying pairs.

Lowering a threshold is a new query; it does not reuse a result that had already
discarded pairs.

### C5. Prediction comparability

A prediction is compared with a measurement (residual, "model misses", residual
colouring or columns) only if all hold: the model's target equals the dataset's
confirmed target; units and transform match (or the model's recorded conversion is
exact); the measurement is exact; the prediction succeeded for that row. Otherwise
the prediction is shown with its own target label, and the residual is **unavailable**
with the reason. Classification shows predicted class and per-class probabilities
(each labelled with its class); no subtraction.

Predictions never imply held-out status. The production model is refitted on all
eligible rows of its training dataset, so original test-split membership does not make
a prediction held out. A "not in the model's training data" statement requires model
provenance (the training dataset hash and its row structure keys) and matching by
canonical identity (C3), and is worded "not found in the training data of this model",
never "held-out performance".

### C6. Common architecture and UI rules

- Backend stays stdlib in `proteinviewer/`; science lives in `ligandbench`, run
  through the subprocess adapter. `proteinviewer` must not import RDKit.
- Results are keyed by dataset hash, assay configuration (C2), settings and
  versions, joined on row id, cached like predictions and explanations.
- Every statistic names its population (n compounds, n pairs, thresholds, direction).
- Frontend: vanilla JS under `proteinviewer/app/js/`; server text through `esc()`,
  drawings through `safeSvg()`; the narrow layout (`max-width: 900px`) keeps working.
- Bounded work everywhere; limits are declared, measured, and reported, never silent.
- Labels: `enhancement`; milestone: `SAR analysis`.

### C7. Ownership of cliff and pair definitions

Until #5 lands, **#33 owns** the fingerprint cliff definition (#33) and the
`cliff_definition` module in `ligandbench`. When #5 lands, MMP-based cliffs become the
primary definition and #5 owns it; #33's module is then reduced to the shared
SALI and thresholds code, which #5 imports rather than reimplements. Draft #35 depends
on #5 for MMP and must not ship its own engine.

## What this milestone does not include

Suggested-edit hints from attributions (needs #35 first), SDF input, 3D or
pocket-aware SAR, free-energy or docking tie-ins, and predictive use of pairs.
