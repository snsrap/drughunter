# ligandbench

Reads a ligand dataset: a CSV of molecules, perhaps with a measured target.
It turns the file a chemist exports (a CDD vault, a spreadsheet) into rows with
a stable identity -- every source cell kept, every structure parsed and
canonicalised by RDKit, each row marked as fit or unfit to train on and why.

ProteinViewer's server runs it as a command and never imports it
(`python -m ligandbench`, in the server's own interpreter unless
`LIGANDBENCH_PYTHON` names another), so RDKit stays out of the server. It does
not need the viewer either; it is a command-line tool and a Python library.

```sh
ligandbench info                                    # RDKit, XGBoost, depiction and summary versions
ligandbench inspect export.csv                      # columns, types, structure candidates
ligandbench resolve export.csv --config c.json --out DIR   # rows.json + dataset.json
ligandbench split DIR --strategy scaffold --seed 7  # five repeated holdouts of a resolved dataset
ligandbench depict request.json                     # {"smiles": [...]} -> SVGs
ligandbench summarize DIR                           # the dashboard's numbers for the dataset in DIR
ligandbench train DIR --out RUN --seed 0 --production-strategy scaffold   # a QSAR run directory
ligandbench predict RUN DIR --out OUT               # a run's model on every row of a dataset
```

Every command prints one JSON object. The exit code says whose problem a
failure is -- 2 a file or choice that cannot be used, 3 RDKit missing (for
`train`, XGBoost too) -- and the error is `{"error", "kind"}`.

## What it decides, and what it asks

Nothing about a column is guessed. A column's numbers do not say which task is
meant (0 and 1 may be classes), and its name does not say what its units are.
`resolve` takes these choices:

```json
{"structure_column": "SMILES",
 "target": {"column": "HIV-1 PR FRET (Q7K): Ki (nM)", "kind": "regression",
            "qualifier_column": "HIV-1 PR FRET (Q7K): Ki Qualifier",
            "transform": "pki", "source_units": "nM"}}
```

- `target` may be `null`: the dataset is for prediction only and cannot train.
- `kind` is `regression` or `classification`. For two classes, `positive_class`
  says which is positive. Labels are kept as strings.
- `qualifier_column` must be present, `null` meaning none. Blank or `=` is exact;
  `<`, `>`, `<=`, `>=` make the value a bound. A bound written in the value
  (`>10000`) counts the same. A bound is kept and shown, never turned into an
  exact value.
- `source_units` must be stated for a regression target. `transform` is
  `identity` or `pki` (`pKi = 9 - log10(Ki)`), and `pki` is refused unless the
  units are `nM`.

## Rows

Every source row is kept, in source order, with an immutable zero-based
`row_id`. Messages count data records from one, after the header, which is what
a person counting rows would say. Each row carries its source `cells`, its
canonical `smiles`, the `target` the model would see, the `target_source` text
it came from, and:

- `prediction_eligible` -- a structure parsed.
- `training_eligible` -- a structure parsed *and* the target is present, valid
  and exact.
- `exclusions` -- every reason a row cannot train (they overlap): `no_target`,
  `invalid_structure`, `missing_target`, `invalid_target`, `censored`,
  `unknown_qualifier`, `conflicting_qualifiers`, `nonpositive_for_pki`.

Duplicate molecules stay separate observations but share a structure identity
(`smiles`), so a split can keep them together; conflicting class labels among
them are reported.

## Structure identity

RDKit's canonical isomeric SMILES, with stereochemistry, charges and
disconnected components kept. There is no automatic salt stripping, tautomer
normalisation or neutralisation. The policy and the RDKit version are recorded
in `dataset.json` (`identity`), so everything downstream uses the same one.
Structure columns are those whose header is, case-insensitively with spaces as
underscores, `smiles`, `canonical_smiles`, `isomeric_smiles`, `mol`, `molecule`,
`romol`, or ends in `_smiles`; `Molecule Name` is not one. Whatever column is
chosen, its cells are parsed as SMILES.

`dataset.json` also holds the counts the page shows -- rows, parse failures
with example record numbers, training- and prediction-eligible rows, exclusion
counts, duplicates -- and a `content_hash`: SHA-256 of the source bytes and the
resolved choices.

## Scaffolds

`ligandbench.scaffold.murcko_scaffold(smiles)` is the one definition of a
scaffold, shared by the dashboard's counts and the scaffold split. It is the
Bemis-Murcko scaffold of the whole molecule as given -- ring systems and the
linkers between them, side chains removed -- as RDKit canonical SMILES.
Stereochemistry is not part of it (`includeChirality=False`), so stereoisomers
share a scaffold and a split cannot separate them. A molecule with no ring has
the scaffold `""`, and every empty scaffold is one group. The input is not
normalised (no salt stripping, largest fragment or neutralisation): fragments
with no ring add nothing, and if none has a ring the scaffold is `""`. A string
that is not a structure raises `BadInput`. `SCAFFOLD_POLICY` (`murcko-v1`) names
this definition and is recorded beside anything derived from a scaffold; it
changes whenever the answer for a molecule would.

## Splits

`ligandbench split DIR --strategy random|scaffold --seed N` makes five repeated
holdouts of the dataset `resolve` wrote into `DIR`, each aimed at 80% train, 10%
validation and 10% test. They are not five-fold cross-validation: the test sets
of different repeats may overlap and a row need not be tested at all. Within one
repeat every eligible row is in exactly one subset. The function behind it,
`ligandbench.split.split(meta, rows, strategy=, seed=)`, takes the resolved
metadata and rows, not a dataset id, and writes nothing; whoever calls it keeps
the result.

**Rows.** Only `training_eligible` rows are split. Every other row is listed in
`excluded` with the `exclusions` it carried and never appears in a subset. A
dataset without a target (`trainable` false) is refused (exit 2).

**Groups.** A split moves whole groups and never takes a row out of one.
Rows with the same structure identity (`smiles`) are always one group, so a
duplicate never reaches the other side of its twin, and conflicting labels
among duplicates do not separate them. The `random` strategy moves structure
groups. The `scaffold` strategy moves groups of structure groups that share a
`murcko_scaffold`, so a scaffold is on one side only; every acyclic molecule
(scaffold `""`) is one group. A group is never broken to improve a proportion.

**Valid.** A repeat is valid when every subset has at least two rows, each
subset is within five percentage points of its target share (the ends included:
for 100 rows train holds 75 to 85, validation and test 5 to 15), and, for
classification, every class is in every subset. Group integrity comes first: a
split that cannot meet these with whole groups is not made.

**Allocator** (`ALGORITHM_VERSION` `group-greedy-v1`). For each repeat it builds
up to 256 candidate allocations, larger groups first, and keeps the valid one
with the smallest objective: the sum of squared deviations of each subset's row
count from its target count, plus, for classification, the same for each class's
count in each subset. Ties go to the lowest candidate number. A candidate that
reaches the least objective any allocation could have ends the search at once,
which cannot change the answer. Candidate 0 puts each group where it adds least
to the objective (never past a subset's upper limit if another subset has room);
later candidates sometimes take the second or third choice, with a chance that
rises with the candidate number, and odd ones also prefer a subset still lacking
a class the group holds, so a rare class can reach every subset. The result
reports `candidates_tried` and the chosen `candidate`.

**When no candidate is valid** the answer for that strategy is
`status: "split_unavailable"` with no repeats and the reasons (below). It is an
answer, not an error: exit 0, HTTP 200. The allocator found no valid split; that
is not a proof that none exists. Constraints are never relaxed, and a random split
is never substituted for a scaffold split. Either all five repeats come back or
none do, and the first repeat that fails ends the search.

**What is kept about eligibility.** The record does not restate the rules in
words; it keeps what they were applied to. A row trains when its structure parses
and its target is present, valid and exact, so the result holds the structure
column and the target exactly as it was confirmed (`dataset.target`: column,
kind, qualifier column, units, transform, positive class), the dataset's layout
`format`, the structure identity policy and the `content_hash` of the source and
choices, with `row_ids` for the rows used and `excluded` for the rest with their
reasons. ligandbench's own package version is not recorded: `algorithm.version`
and `rdkit` are what an assignment depends on.

**Reproducibility.** Nothing depends on Python's `hash()`, an unseeded generator
or set order. `repeat_seed(seed, r)` is the first six bytes (big-endian) of
SHA-256 over the text `drughunter-split|<seed>|<r>`, so a repeat seed fits a JSON
number. In candidate `i` of a repeat, each group (named by its lowest row id `g`)
draws from SHA-256 over `<repeat seed>|<i>|<g>`: bytes 0-7 order groups of equal
size, byte 8 (modulo 100) below the candidate's noise percent (0 for candidate 0,
otherwise `5 + 45*i//255`) makes it take another choice and byte 9 picks which,
byte 16 breaks ties between subsets. The same dataset (`content_hash`), strategy,
seed, RDKit and `ALGORITHM_VERSION` give the same result in any process, and
the command prints it in canonical form: sorted keys, no spaces, ASCII only. Equal
results are equal bytes. A different seed may give different assignments; it is
not guaranteed to. The stored assignments, not a rerun, are the record of a split
across software upgrades.

### The result

One JSON object. Counts and seeds are whole numbers (there are no floats), so
re-serialising it with `json.dumps(result, sort_keys=True, separators=(",", ":"),
ensure_ascii=True, allow_nan=False)` gives the same bytes `ligandbench split` printed.

```text
format             1; bumped when this layout changes
status             "ok" | "split_unavailable"
strategy           "random" | "scaffold"
seed               the seed asked for (0 to 4294967295)
repeat_seeds       the five repeat seeds, in repeat order
algorithm          {version, candidates: 256, repeats: 5, target_percent: {train: 80,
                    validation: 10, test: 10}, tolerance_points: 5, min_rows: 2}
rdkit              RDKit's version
scaffold_policy    SCAFFOLD_POLICY ("murcko-v1"); only "scaffold" depends on it
dataset            what the rows came from and which rules decided eligibility:
                    {content_hash, identity (the structure identity policy), format (dataset.json's
                    layout), structure_column, target (as dataset.json confirmed it: column, kind,
                    positive_class, qualifier_column, transform, source_units, output_units),
                    task, classes, n_rows}; n_rows counts every source row, excluded ones
                    included (n_eligible below counts the rows that are split)
n_eligible         training-eligible rows, which are the ones split
n_groups           groups of the strategy among them
row_ids            the eligible row ids, ascending: exactly the rows in every repeat
excluded           [{row_id, reasons: [...]}], ascending: never in a subset
repeats            five repeats when status is "ok", otherwise []
unavailable        null when status is "ok", otherwise the object below
```

A repeat:

```text
repeat             0 to 4
seed               this repeat's seed (= repeat_seeds[repeat])
candidate          the candidate chosen; candidates_tried how many were built
objective          100 x the sum of squared deviations (a whole number; 0 is perfect)
sizes              {train, validation, test}: rows in each
class_counts       {subset: {class: rows}} for classification, {} for regression
train, validation, test    the row ids in each subset, ascending
```

`unavailable`, for the first repeat that failed:

```text
repeat             the repeat that failed
message            what the allocator found, in words
candidates_tried   candidates built for it
n_rows, n_groups   the eligible rows and the groups they form; n_rows is n_eligible, not
                    dataset.n_rows (which counts every source row)
group_size_counts  [[group size, how many groups], ...], largest size first
largest_groups     up to ten, largest first: {key, n_rows, n_structures, class_counts};
                    key is the structure identity or the scaffold ("" is no ring)
class_counts       {class: rows} for classification, {} for regression
size_windows       {subset: {min, max}}: the rows each subset may have (min is at least 2;
                    min above max means no whole number of rows qualifies)
failed_constraints the rules the nearest candidate broke, each {constraint, subset,
                    candidates_violating, detail, ...}; constraint is "min_size"
                    (adds size, the rows the subset had, and required, the 2 it needs),
                    "size_tolerance" (adds size and allowed [fewest, most]) or
                    "class_coverage" (adds class and class_total)
nearest_candidate  {candidate, objective, sizes}: the candidate that broke fewest rules
```

`candidates_violating` counts, among the candidates of that repeat, how many broke
that rule: a rule every candidate broke is the one to look at first (a group larger
than any subset may hold; a class with fewer rows than subsets).

### Through the server

`POST /api/dataset/splits` takes `{"dataset_id", "strategy", "seed"}` -- `strategy`
is `random` or `scaffold` and must be named; `seed` is a whole number from 0 and
defaults to 0 -- and answers with the result above plus `"dataset_id"`, which the
server adds (it is not in the command's output and not part of the canonical bytes).
One strategy per request; ask twice for both. The server stores nothing: the caller
keeps what it is given. A staged dataset (409), a dataset that is unknown (404) or
has no target (400), a bad strategy or seed (400) and a ligandbench that is missing
(503) or fails (502) are errors; `split_unavailable` is not.

## Similarity

`ligandbench.similarity` (commands `fingerprints`, `neighbours`, `pairs`) is the one place pairwise
similarity is computed. It is built from the dataset's canonical SMILES and its assay configuration
(contract C2: `resolve` takes `"assay": {"kind": "single"}` or `{"kind": "column", "column": name}`;
absent is `undeclared`, which leaves the content hash of the same choices unchanged).

- **Fingerprints** (`ligandbench fingerprints DIR --out OUT`): binary Morgan, radius 2, 2048 bits
  (ECFP4), no chirality, with the settings and RDKit version recorded. Rows with the same canonical
  key are one structure; its `row_ids` keep every source row and `activity` aggregates the
  replicates of one assay (median, n, min/max spread, contributing row ids; bounds are counted and
  never averaged; nothing is aggregated while the assay is undeclared, and the reason says so).
  Rows with no valid structure get no entry and a reason (`skipped`).
- **Neighbours** (`neighbours FP --row-id N --k K`): each row's own ranked top-k, self excluded,
  ties by the other structure's lowest row id. The first entry is the unconditional nearest
  neighbour, kept at any score; with no other structure the entry says `empty_reason`.
- **Pairs** (`pairs FP --threshold T`): each unordered pair once (lower row id first), ranked
  (similarity descending, then row ids) before `max_results` cuts the list; `total` counts all that
  qualify in the part searched. The search goes structure by structure and stops between
  structures when `work_limit` comparisons would be exceeded, answering `incomplete: true` with
  `examined` (`structures_searched`, `pairs_examined`, `pairs_total`).
- A pair scoring 1.0 is two different structures (equal ones were merged), reported as
  `identity: "indistinguishable_by_ecfp4"`, never as a duplicate. True duplicates are structures
  with several `row_ids`.

Limits, measured on one core of the development laptop (random drug-like molecules, 2,000 to 50,000
structures): fingerprint preparation 0.08 ms per structure and 0.85 kB of JSON per structure;
pairwise scoring 13 to 15 million comparisons per second, independent of the threshold. The declared
limits (`ligandbench info` reports them): at most 40,000 structures for a pairwise query (above it
the neighbour and pair queries refuse; fingerprints are still prepared) and 200,000,000 comparisons
per pair query (about 14 s), which completes up to 20,000 structures and answers `incomplete`
between 20,000 and 40,000. At most 5,000 pairs are returned per query (default 500).

## Activity cliffs

`ligandbench.cliff_definition` owns the fingerprint cliff definition (contract C7 of the SAR analysis
milestone; issue #33). It is plain Python with no RDKit, so the matched-molecular-pair work of #5 imports
`sali`, `Thresholds` and the eligibility rules from it instead of restating them. A cliff is a pair of
different structures with ECFP4 Tanimoto similarity >= `min_similarity` and an activity difference
`|delta| >= min_delta` between **exact** measurements in the **same assay** and scale; the pair is ranked by
`SALI = |delta| / (1 - similarity)`. `ligandbench cliffs DIR [--fingerprints FP --pairs F]` applies it to a
fingerprint set and a threshold-pair answer (the pair query's output: candidate pairs are every pair at the
threshold, not the top-k lists) and prints the ranked list, the thresholds and the definition version.

- **Defaults, recorded with every result.** `min_delta` 2 log units for a pActivity target (the `pki`
  transform, or units that read `p<Name>`); a non-pActivity scale has no default and the answer is
  `needs_threshold`. `min_similarity` 0.55. Measured on the 106-compound HIV-1 protease test set
  (`tests/ligandbench/data`, pKi, one series, 5,565 pairs, median pair similarity 0.40): pairs below 0.55 are
  mostly series mates rather than near analogues; at 0.4 there are 2,796 pairs and 822 with |delta| >= 2, at
  0.55 1,151 and 207, at 0.7 362 and 31, at 0.8 134 and 7. One congeneric set is a weak basis, so the value is
  a default the page shows and lets you change, not a claim.
- **Eligibility (C1-C3).** Only exact measurements of one regression target, same units, same assay, of
  distinct canonical structures; replicates are one compound (their median). Excluded pairs are counted by
  reason: `censored`, `no_measurement`, `blank_assay`, `different_assay`, `different_units`, `no_activity`. An
  undeclared assay (`assay_undeclared`) and a dataset with no target (`no_target`) return the reason and no pairs.
- **Similarity-1 pairs (C3).** Different structures with the same fingerprint are `indistinguishable`: listed with
  their delta, ranked by |delta|, no SALI. Pairs of one canonical structure (`same_structure`, and the
  `replicated` structures with several rows) are excluded from cliffs and listed for data quality.
- **Classification** replaces the difference with "label flips between near neighbours" (same similarity, labels
  differ), ranked by similarity; `ready_labels`.
- **Limits are never silent.** The display `limit` (default 50, at most 500) applies after ranking and
  `counts.cliffs` is the total. `candidates` carries the pair query's `total_qualifying`, `truncated` (the query
  returns at most 5,000 pairs, most similar first, so lower-similarity qualifying pairs are not examined) and
  `incomplete` (the work limit stopped the search).

`ligandbench mcs [--out DIR] [--timeout S] -- SMILES SMILES` compares one pair with `rdFMCS` (`ligandbench.mcs`):
atoms by element, bonds by order, rings only to rings, complete rings only, no valence or chirality matching
(`settings` is recorded in the answer and in the cache key). The molecules are read from the stored canonical
SMILES, lower row id first; the substructure's matches are listed without uniquifying and the lexicographically
smallest index tuple is taken in each, so the atom correspondence is deterministic. RDKit's timeout (default
5 s, whole seconds, at most 60) returns the best common substructure so far: `status: "partial"`; nothing found
is `"none"`. It runs on demand for one pair, never for a list. Drawings highlight the atoms outside the common
substructure and use plain shapes (they pass the page's `safeSvg`). With `--out` the undecorated drawings are
written first (`plain.json`), so a pair whose child process had to be killed can still be shown.

### Chemical-space layout

`ligandbench space FP [--seed N] [--max-fit M]` (`ligandbench.space.layout`) lays a prepared
fingerprint set out in two dimensions for the map. It reads the fingerprints and nothing pairwise, so
it works above the pairwise size limit. The method is PCA of the centred ECFP4 bit vectors, exact and
without a random start; each axis's sign is fixed (its largest loading is positive). Up to
`max_fit` structures (10,000, `ligandbench info` reports it as `space_limits`) the axes are fitted on
every structure. Above it they are fitted on a sample drawn with `random.Random(seed)` and the rest
are projected onto them; the answer records the `seed`, `fitted_row_ids` (the lowest row id of each
fitted structure), `n_fitted` and `n_projected`. With fewer than 3 structures, or a component with
no variance, `status` is `degenerate`, there are no coordinates, and `message` says why. Otherwise
`row_id`/`row_ids` (each structure's rows) are parallel to `x`/`y`, with `variance_explained` for
the two axes. Bump `SPACE_VERSION` when an answer would change. Measured on one development laptop:
2,000 structures 1 s; 10,000 to 50,000 structures (10,000 fitted) about 17 s, dominated by the
2,048 x 2,048 eigendecomposition and covariance of the fitted set.

## Dataset summary

`ligandbench summarize DIR` reads the `dataset.json` and `rows.json` that
`resolve` wrote into `DIR` and prints the dashboard's statistics as one JSON
object (`ligandbench.summary.summarize(meta, rows)` is the same thing as a
function). It holds no row: a histogram is at most 50 bins and a classification
one count per class, so the answer is a few kilobytes at 10 rows or 10,000.
`ligandbench info` reports its `summary` version, `SUMMARY_VERSION`, which
changes whenever the answer for the same dataset would; a stored summary is
keyed by it. The server keeps each one beside its dataset (see
[proteinviewer](proteinviewer.md)).

Every count is a count *of* a named population, so no percentage is of an
unnamed whole. `populations` names them, each with the population it is a share
of (`of`):

| population | rows |
| --- | --- |
| `source_rows` | every row of the file |
| `valid_structures` | rows whose structure parsed (01's `n_prediction_eligible`) |
| `training_eligible` | rows that parsed and have a valid, exact target (01's `n_training_eligible`) |

Where `dataset.json` holds the same number, the summary equals it and the tests
assert so: `n_rows`, `n_parse_failures`, `n_training_eligible`, `exclusions`,
`duplicates.n_structures` / `n_rows` / `n_conflicting`, and every column's
`n_filled`.

```json
{
  "version": "1",
  "identity": {"structure": "RDKit canonical isomeric SMILES", "standardization": "none", "rdkit": "..."},
  "populations": {"source_rows": {"label": "source rows", "n": 106, "of": null},
                  "valid_structures": {"label": "valid structures", "n": 106, "of": "source_rows"},
                  "training_eligible": {"label": "training-eligible rows", "n": 102, "of": "source_rows"}},
  "parse_failures": {"population": "source_rows", "n": 0},
  "exclusions": {"population": "source_rows", "overlap": true, "n_rows": 4,
                 "by_reason": [{"code": "censored", "label": "the target is a bound (<, >), not a measurement", "n": 4}]},
  "duplicates": {"population": "valid_structures", "n_distinct": 106, "n_duplicate_rows": 0,
                 "n_groups": 0, "n_rows_in_groups": 0,
                 "n_conflicting": null, "conflicting_reason": "not defined for regression"},
  "target": {"state": "regression", "...": "see below"},
  "scaffolds": {"population": "valid_structures", "policy": "murcko-v1", "n_structures": 106,
                "n_distinct": 31, "largest_group_size": 19,
                "top10_groups": 10, "top10_rows": 77, "top10_share": 0.726,
                "acyclic_rows": 0, "n_unscaffolded": 0},
  "missing": {"population": "source_rows",
              "columns": [{"index": 0, "name": "Molecule Name", "n_missing": 0}, "..."]}
}
```

- **Exclusions overlap.** A row can have several reasons (no structure *and* no
  label), so the counts in `by_reason` can add up to more than `n_rows`, the
  number of rows with at least one. `by_reason` is largest first.
- **Duplicates.** `n_duplicate_rows` is valid rows minus distinct structure
  identities (`n_distinct`): of three rows that are one molecule, two are
  duplicates. `n_groups` is the identities that occur more than once, in
  `n_rows_in_groups` rows. `n_conflicting` is `resolve`'s own count, for a
  classification target: groups whose rows do not all carry the same label,
  comparing only labels that are present. For regression, and for a dataset with
  no target, it is `null` and `conflicting_reason` says why: a measured number has
  no definition of "disagree" without inventing a tolerance, and none is invented.
- **Target** is over the training-eligible rows only, in the values the model
  sees, and has one of four shapes, chosen by `state`:
  - `regression`: `column`, `transform`, `source_units`, `units` (`pKi` for a
    pKi, else the stated units), `n`, `n_binned`, `n_not_binned` (a value that
    is not finite cannot occur after `resolve`, and is left out and counted if it
    does), `min`, `max`, `mean`, `median` and `bins`: `{rule, n_bins, edges,
    counts}`. The rule is Rice's, `ceil(2 * n^(1/3))` equal-width bins between
    the smallest and largest value, at most 50, so `edges` has one more entry than
    `counts`. A bin includes its lower edge and the last one its upper edge; a
    value is counted by the published edges, so a picture and its numbers cannot
    disagree about a value on an edge. One distinct value is a single bin whose
    two edges are that value.
  - `classification`: `classes` in the dataset's own class order, each `{label,
    count, positive}`, and `positive_class`.
  - `no_target`: the dataset is for prediction only; there is nothing to draw.
  - `empty`: a target was chosen and no row can train on it, so there is nothing
    to draw either; the exclusions say why. (`resolve` refuses such a dataset, so
    it is for a caller that builds the rows itself.)
- **Scaffolds** are over the valid structures, grouped by
  [`murcko_scaffold`](#scaffolds); `policy` is its `SCAFFOLD_POLICY`. The empty
  scaffold (a molecule with no ring) is one group like any other: it counts once
  in `n_distinct`, can be the largest group or one of the ten, and its rows are
  also given on their own as `acyclic_rows`. `top10_share` is the rows in the ten
  largest groups over `n_structures`, every valid structure. A structure whose
  scaffold RDKit cannot make is in no group and is counted in `n_unscaffolded`;
  the denominator stays every valid structure, so it cannot be hidden.
- **Missing** is per source column, in the file's order. A cell that is blank or
  only whitespace is missing -- exactly the cells `inspect` does not count as
  `n_filled`. A value that is there but wrong for its column (`abc` where a
  number was meant) is *not* missing: it is filled, and is judged where it
  matters, as an `invalid_target` exclusion if it is the target.

## Series

`ligandbench.series` (commands `series DIR [--min-size N]` and `rgroups DIR --scaffold S
[--min-size N] [--assay A]`) groups a resolved dataset's molecules by `scaffold.murcko_scaffold`
(policy `murcko-v1`) and decomposes one series with RDKit's `rdRGroupDecomposition`. `info`
reports `series` (the version, part of every kept result's key) and `series_limits`.

- Structural eligibility (C1): every valid structure is in some group, whatever its target.
  A compound is one canonical structure (C3); `n_compounds` and `n_rows` are both given. A series
  is a scaffold with at least `min_size` compounds (default 3, at least 2). Scaffolds below it are
  one container, `other`, with counts and its largest scaffolds listed and no statistics. The empty
  scaffold is its own group (`empty_scaffold`), `decomposable: false`.
- `reconcile` repeats the dashboard's scaffold numbers (`n_distinct`, `largest_group_size`,
  `acyclic_rows`, `n_unscaffolded`, `n_structures`); the tests assert they equal `summarize`'s.
- Statistics (C1/C2) per group and assay: `n` exact compounds (a compound's value is the median
  of its exact replicates in that assay), `min`, `q1`, `median`, `q3`, `max`, `iqr` (inclusive
  quartiles), `n_censored` and `n_missing` as compounds. `best` only when the target's direction
  is known: the resolution records none, and the `pki` transform is the one implying it
  (`target_direction`). Classification: class counts, `majority` (or `majority_tie`),
  `n_conflicting` for replicates whose labels disagree. No target: `state: "no_target"`.
  Undeclared assay: `state: "assay_undeclared"` with the reason. Blank-assay compounds are counted
  in `n_unassigned`.
- `rgroups` answers one row per compound (`cells` R1..Rn as SMILES with attachment labels, `"H"`
  for no substituent, `null` for none), its `measurement` (exact median with n and range, a bound
  with its qualifier, a class, or missing), the `undecomposed` molecules with the reason, and
  drawings of the distinct substituents. It refuses (exit 2) the empty scaffold, a scaffold no
  compound has, and a group smaller than the minimum or than three compounds.
- Limits: 200 series listed (`omitted` counts the rest), 300 compounds decomposed (`bounded` and
  `bound_note` say so), 600 substituents drawn. Measured on one core of the development laptop
  (random substituted benzenes and pyridines, 5,000 distinct structures, one series of 2,536 with
  three attachment points): grouping 0.8 s; decomposition 29 to 38 ms per compound (50 compounds
  1.7 s, 100 in 3.6 s, 200 in 7.7 s, 500 in 14.3 s; the bound is 300, about 10 s, so that opening
  a series stays an interactive wait).

## Features

`ligandbench.features` turns a structure identity (a row's `smiles`) into the
vector the QSAR model sees. It is parsed exactly as `chem.py` and `scaffold.py`
parse it -- plain `Chem.MolFromSmiles`, no salt stripping, no neutralisation.
`FEATURISER_VERSION` (`morgan2048-desc7-v1`) names the definition and is bumped
whenever the same molecule would give a different vector.

A vector has 2055 float32 columns: 2048 binary Morgan bits (`morgan_0000` to
`morgan_2047`, exactly 0.0 or 1.0), then seven descriptors in this order:

| Column | RDKit function |
| --- | --- |
| `mol_wt` | `Descriptors.MolWt` |
| `log_p` | `Crippen.MolLogP` |
| `tpsa` | `rdMolDescriptors.CalcTPSA` |
| `hbd` | `rdMolDescriptors.CalcNumHBD` |
| `hba` | `rdMolDescriptors.CalcNumHBA` |
| `rotatable_bonds` | `rdMolDescriptors.CalcNumRotatableBonds` |
| `heavy_atoms` | `Mol.GetNumHeavyAtoms` |

The Morgan generator is radius 2, `fpSize` 2048, `includeChirality` true (so
enantiomers differ), `countSimulation` false, bit output, with RDKit's default
atom and bond invariants written out (`useBondTypes`, `includeRingMembership`,
`onlyNonzeroInvariants`, `numBitsPerFeature`) so a default that changes in a later
RDKit cannot change the vector unnoticed. Nothing is fitted: no scaling, no
imputation.

`feature_schema()` is a JSON object holding all of that -- generator options,
descriptor names and functions, dtype, the column names in order, the schema
version, and the RDKit and numpy versions -- and is what a training run stores
beside its model. `Featuriser.from_schema(schema)` rebuilds the featuriser and
raises `BadInput` when this build implements something else (another version, or
any parameter, descriptor, column or dtype differing). Dependency versions are
recorded but do not refuse a schema; `Featuriser.dependency_drift(schema)` says
which differ so a caller can warn.

`Featuriser().featurise([(row_id, smiles), ...])` returns a `FeatureResult`:
`matrix` (the rows that worked, in input order), `row_ids` (the same rows' ids)
and `failures` (`[{"row_id", "reason"}]`: a structure that does not parse, or a
descriptor that is not finite -- NaN, infinity, or too large for float32 -- named
in the reason). It never raises for a row and never reorders. `require_all(result)`
raises `BadInput` listing up to 20 failing row ids and "and N more"; training
uses it, so a nonfinite descriptor stops the run with row ids, and inference can
instead report failures per row.

## Metrics

`ligandbench.metrics` (numpy only) scores a set of predictions. Each function
returns `{"values": {name: float or null}, "undefined": {name: reason}}`: a
metric that cannot be computed is `null` with a reason, never NaN, infinity or a
quiet zero, so a result is canonical JSON. Inputs that are not finite, of unequal
length, or malformed (an unknown label, probabilities outside [0, 1] or rows that
do not sum to one) raise `BadInput`; that is a bug upstream, not an undefined
metric. Outputs are plain Python floats.

- `regression_metrics(y_true, y_pred)`: `rmse`, `mae`, `r2`, `spearman`.
- `classification_metrics(y_true, proba, classes, positive_class=None)`.
  `classes` is the stable class order and `y_true` holds those labels.
  Binary (two classes): `roc_auc`, `average_precision`, `balanced_accuracy`,
  `log_loss`; `proba` is the positive-class probability vector, or an `[n, 2]`
  matrix in `classes` order whose positive column is used; the positive class is
  `positive_class`, default `classes[1]`. Multiclass: `roc_auc_ovr_macro`,
  `average_precision_macro`, `balanced_accuracy`, `log_loss`; `proba` is `[n, k]`
  in `classes` order and `positive_class` must be `None`.
- `aggregate(values)`: `{"mean", "sd", "n_defined", "n_total"}` over the values
  that are not `null`.

`average_precision` is the metric called "PR-AUC" elsewhere; it is never labelled
that, because the trapezoid area under a precision-recall curve is a different
number.

| Convention | Rule |
| --- | --- |
| Class decision | binary: probability `>= 0.5` is positive (exactly 0.5 is positive); multiclass: argmax, the first class winning an exact tie. Thresholds are never tuned. |
| Log loss | natural log, mean over rows; each class probability (`p` and `1 - p` in the binary case) is clipped to `[1e-15, 1 - 1e-15]`, no renormalisation afterwards; at most 34.54 per row. Needs only one row. |
| ROC-AUC | rank-sum (Mann-Whitney) form with average ranks: a positive and a negative with equal scores count one half. Undefined with no positive rows or no negative rows. |
| Average precision | `sum (R_n - R_{n-1}) P_n` over distinct score thresholds, tied scores being one threshold (scikit-learn's step-wise definition, not the trapezoid). Undefined with no positive rows; with no negative rows it is defined (1.0). |
| Balanced accuracy | mean per-class recall over all of `classes`. Undefined, naming the class, if any class has no row in `y_true`: it is not averaged over the classes present. |
| Macro one-vs-rest (multiclass) | the plain mean over all classes of each class against the rest. Null, with a reason that names the first class that cannot contribute (no positive rows; for ROC-AUC also no negative rows), if any class cannot; never an average over a subset. |
| RMSE, MAE | undefined only with no rows. |
| R-squared | `1 - SS_res / SS_tot`; undefined when `y_true` is constant (`SS_tot` is 0), which includes one row. It can be negative. |
| Spearman | Pearson correlation of average ranks; undefined with fewer than two rows or when either input is constant. |
| No rows | every metric undefined, reason `no rows`. |
| `aggregate` | `mean` over defined values; `sd` is the sample SD (ddof 1), `null` with fewer than two defined values; `mean` and `sd` are `null` with none. `n_defined` and `n_total` report how many counted. A value that is NaN or infinite raises `BadInput`. |

## Training runs

`ligandbench train DIR --out RUN --seed N --production-strategy random|scaffold
[--profile full|tiny]` tunes, evaluates and refits an XGBoost model on a ready
dataset and writes everything into a run directory. `DIR` is a ready dataset's
directory as the server keeps it: `source.csv`, `dataset.json` and `rows.json`
(a directory without `source.csv` is refused: the run snapshots it). `RUN` must
be an existing, empty directory (exit 2 otherwise). stdout is one JSON line:
`{"status": "completed", "run": "run.json"}`, or `{"status":
"production_strategy_unavailable", "strategy", "unavailable"}` -- an answer, exit
0, with no `run.json` -- or, for input that cannot be used (a dataset without a
target, a structure whose descriptors are not finite, naming the row ids), exit
2; XGBoost missing is exit 3. The science is `ligandbench.train` (pure, over
rows) and `ligandbench.model` (save and load); the command only writes files.

### What is computed

1. **Splits.** Both strategies are requested from the split generator with the
   run's seed. The production strategy is frozen before anything is trained: if
   its split is unavailable the run stops and answers so (it never switches to
   the other strategy, and never because of how either looks on test). The other
   strategy being unavailable is recorded in the run (`status:
   "split_unavailable"` and the split's own `unavailable` object) and nothing
   replaces it.
2. **Features.** Every eligible row is featurised once (`Featuriser`, see
   Features), and every strategy and repeat indexes that matrix by row id.
3. **Tuning, per available strategy and repeat.** Every grid candidate is fitted
   on the repeat's train rows only and scored on its validation rows: RMSE for
   regression, log loss for classification. The lowest wins; exact ties go to
   fewer trees, then a shallower tree, then a lower learning rate. The winner --
   the booster fitted during tuning, not a refit -- is scored once on the test
   rows with the metrics above (per repeat: `test` values, `undefined` reasons;
   per strategy: `aggregate` over the five repeats, mean, sample SD, `n_defined`,
   `n_total`). Test scores are recorded and read by nothing.
4. **Production choice.** The candidate with the lowest *mean* validation loss over
   the production strategy's five repeats (same tie-break) is refitted on exactly
   all eligible rows (`splits.json[production].row_ids`; `n_refit_rows`) with a seed
   of its own. Test scores take no part. Its metrics are those of the per-repeat
   tuning procedure, not a fresh held-out test of this refit.

`ligandbench.train.tune` receives the train and validation matrices and labels and
no other rows, and `select` (the tie-break) sees validation losses only;
`evaluate_test` is a separate function applied to the booster `tune` returned. The
tests record what `tune` is given, replace every test score with an adversarial
value and require byte-identical validation traces and the same production config,
and recompute the production choice from the trace.

### The grid and the profiles

`full`, the fixed 12 candidates in this order (depth outermost, trees innermost):
`max_depth` in {3, 6} x `learning_rate` in {0.05, 0.1} x `n_estimators` in {100, 300,
600}. `tiny`, the search CI uses: two
candidates, `max_depth` 3, `learning_rate` 0.1, `n_estimators` 10 and 20 -- they differ
in trees so selection and the tie-break still run. The profile and the candidate list
actually searched are recorded in `run.json` (`profile`, `grid`).

Every candidate shares `subsample` 1, `colsample_bytree` 1, `tree_method` `hist`,
`device` `cpu`, `nthread` 1 and no early stopping (`fixed_params`). Objectives:
`reg:squarederror`, `binary:logistic`, `multi:softprob` (`num_class` = number of
classes). A binary label is encoded 1 for the positive class and 0 for the other, so
the model returns the positive-class probability; a multiclass label is its index in
the dataset's class order. Class decisions are probability `>= 0.5` (binary) or
argmax (multiclass); a threshold is never tuned. The seed of each fit is 31 bits of
`SHA-256("drughunter-train|seed|strategy|repeat-or-production|candidate")`.

### The run directory

```
RUN/
  run.json               written last, atomically; its existence is "a completed run"
  model.json             the production booster, XGBoost's native JSON
  features.json          {"feature_schema": <Features schema>, "target": {...}}
  splits.json            the split generator's result, verbatim: {"random": ..., "scaffold": ...}
  validation_trace.json  every candidate's validation loss, and the production choice
  scaffolds.json         {"scaffold_policy": "murcko-v1", "scaffolds": [sorted unique, "" included if present]}
  dataset/               byte-exact copies of source.csv, dataset.json, rows.json
  progress.json          transient; may remain, and is not in run.json["files"]
```

Every JSON file is canonical (sorted keys, compact, ASCII, no NaN) except
`progress.json`; `run.json` is strict JSON. A run that cannot finish writes no
`run.json`; one killed in the middle leaves whatever it had written and no
`run.json`.

`progress.json` is rewritten atomically: `{"state", "stage", "completed", "total"}`,
`state` one of `splitting`, `featurizing`, `tuning`, `refitting`, `writing`, `done`.
`completed` and `total` count fits (candidates x repeats x available strategies, plus
the refit); `done` is written just before exit, after `run.json`.

**`run.json`** (all keys; `S` is a strategy's record):

| Key | Value |
| --- | --- |
| `schema` | `"qsar-run-v1"` |
| `status` | `"completed"` |
| `model_family` | `"xgboost"` |
| `created_utc` | `"2026-01-31T12:00:00Z"`; the only field that differs between two identical runs |
| `seed` | the seed asked for |
| `profile` | `"full"` or `"tiny"` |
| `grid` | the candidates searched, `[{max_depth, learning_rate, n_estimators}]`, in candidate order |
| `fixed_params` | `{subsample, colsample_bytree, tree_method, device, nthread, early_stopping}` |
| `objective` | the XGBoost objective |
| `validation_loss` | `"rmse"` or `"log_loss"` |
| `dataset` | `{id, content_hash, n_rows, n_eligible}`; `id` is the dataset directory's name |
| `target` | `dataset.json`'s confirmed `target` (`column`, `kind`, `positive_class`, `qualifier_column`, `transform`, `source_units`, `output_units`) plus `task` (`regression` or `classification`), `units` (the output units), `classes` (list or `null`), `positive_class` (value or `null`) |
| `production` | `{strategy, config, mean_validation_loss, n_refit_rows, tie_break}`; `tie_break` is `["n_estimators", "max_depth", "learning_rate"]` |
| `strategies` | `{"random": S, "scaffold": S}` |
| `feature_schema` | the `feature_schema` object `features.json` holds |
| `versions` | `{ligandbench, rdkit, xgboost, numpy, python, scaffold_policy, split_algorithm, featuriser}` |
| `files` | `{relative path: {"sha256", "bytes"}}` for every file in `RUN/` except `run.json` and `progress.json`, `dataset/` files included |

`S` is `{status: "ok", unavailable: null, repeats: [...], aggregate: {...}}`, or
`{status: "split_unavailable", unavailable: {<the split's unavailable object>},
repeats: [], aggregate: {}}`. Each repeat is `{repeat, seed (the split's repeat seed),
candidate (the winner's index in grid), config (the winner), validation: [{candidate,
loss}] for every candidate, sizes: {train, validation, test}, test: {metric: value or
null}, undefined: {metric: reason}}`. `aggregate` is `{metric: {mean, sd, n_defined,
n_total}}` over the five repeats' defined values.

`features.json["target"]` is the `run.json` `target` plus `kind` replaced by the model's
reading (`regression`, `binary` or `multiclass`), `objective`, `num_class` (multiclass
only, else `null`) and `label_encoding`.

`validation_trace.json` is `{loss, profile, grid, tie_break, strategies, production}`.
`strategies[name]` is `{status, repeats: [{repeat, selected, candidates: [{candidate,
config, seed, loss}]}]}` (empty `repeats` when unavailable); `production` is `{strategy,
candidates: [{candidate, config, validation_losses, mean_validation_loss}], selected,
tie_break}`.

### Loading a model

`ligandbench.model.load_model(RUN)` returns a `Model`; `predict([(row_id, smiles), ...])`
returns one dict per pair in order: `{"row_id", "value"}` (regression), `{"row_id",
"probabilities": {class: p}, "predicted_class"}` (classification), or `{"row_id",
"error"}` for a structure that does not parse or whose descriptors are not finite --
never an exception for a row. It refuses a `features.json` whose featuriser this build
does not implement; a different RDKit or numpy is not refused but listed in
`Model.drift`.

### Predicting with a run

`ligandbench predict RUN DIR --out OUT` applies the model of a run directory to **every** row
of the dataset in `DIR` (its `rows.json`) and writes `OUT/predictions.json`
(`qsar-predictions-v1`: `target {kind, classes, positive_class}`, `n_rows`, `n_failed`, and
`rows`, one output per source row in the dataset's order, each as `Model.predict` returns it).
`OUT/progress.json` carries the row count while it works. A row whose structure did not parse
(`structure_error` in `rows.json`) or whose features cannot be built has `{"row_id", "error"}`
and no number; the others are unaffected. The dataset's own target, if it has one, plays no part.

Before any inference `ligandbench.predict.check` refuses, with exit 2 and
`{"error", "kind": "bad-input", "code": "incompatible"}` and nothing written:

- a `run.json` whose schema is not one of `RUN_SCHEMAS` (`qsar-run-v1`) or whose status is not
  `completed`;
- a `model.json` or `features.json` that is missing or whose sha256 is not the one `run.json`
  recorded;
- an RDKit or XGBoost that is not the one `versions` recorded (v1 does not assume another
  build computes the same numbers);
- a featuriser version, parameter, column order or column count this build does not implement
  exactly (`Featuriser.from_schema`), or a booster whose width is not the schema's.

There is no fallback: a model is never run with default features.

### What is promised, and what is not

The same dataset, seed, profile, `ligandbench`, RDKit, NumPy and XGBoost versions give
the same `run.json` (apart from `created_utc`) and bytes-identical `model.json`, in any
process and under any `PYTHONHASHSEED` (tested across two processes). Across XGBoost
versions the model file format is stable and reloadable, but nothing promises the same
trees or predictions: the booster is a library's output. `versions` records what made a
run.

The numbers describe what they measured and no more. Mean +- SD over five repeats is
variability across overlapping test sets, not independent replicates and not a
confidence interval. The scores describe the tuning procedure -- choose by validation,
test once -- not a new test of the refitted production model. The gap between random
and scaffold describes these partitions of this dataset, not performance on all novel
chemistry. A metric undefined on a small test subset is `null` with its reason, and is
left out of the aggregate (see `n_defined`).

## Layout

```
ligandbench/
  table.py      the CSV: quoted commas and newlines, BOM, duplicate/empty headers; standard library
  columns.py    what each column holds; structure candidates; qualifiers; standard library
  chem.py       structure identity (RDKit)
  scaffold.py   the Bemis-Murcko scaffold of an identity (RDKit)
  split.py      groups, the seeded allocator, five repeated holdouts (RDKit via scaffold)
  resolve.py    choices -> rows, verdicts, metadata, content hash (RDKit)
  depict.py     2D depictions as SVG, versioned for caching (RDKit)
  summary.py    the dashboard's statistics from the rows and metadata (RDKit, for scaffolds)
  features.py   the QSAR featuriser: Morgan bits and seven descriptors, its schema (RDKit, numpy)
  metrics.py    regression and classification metrics, aggregation (numpy)
  train.py      the tuning, evaluation and refit engine over rows (XGBoost, numpy)
  model.py      save and load a trained model and its feature/target record
  cli.py        the commands above, and the run directory `train` writes
```
