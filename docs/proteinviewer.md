# ProteinViewer

A browser-based protein structure viewer. Fetch entries from the PDB — several
at once if you like — or open structures of your own from disk, browse their
chains, residues, ligands and waters in a structure tree, select any part of
one, and prepare it, find pockets in it, or generate binders for the pockets
you pick. A session saves to a file and opens again as it was.

It began as the PaIspD Pocket Bench viewer, a browser for one NEAT-POCKET
validation run. That bundled dataset (9GC8, six generation arms, ~5 800
molecules) has been removed; it is in git history at `e38e6d2` if it is needed.

## Run

```sh
proteinviewer
```

That is the command drughunter installs (the [README](../README.md) says how
to install it); from a checkout, `./serve.py` is the same. `./start.sh` takes
the same arguments but first stops a viewer already running on that port, so
it doubles as a restart. `python -m proteinviewer` is the same server.

Serves the page in `proteinviewer/app/` on <http://127.0.0.1:8000/> and opens
a browser. Open the page
through the server, not as a file: pockets, preparation and generation all go
through its API. 3Dmol.js and the fonts come from CDNs, so the first load needs
network access.

It takes a port, `--no-open`, and `--projects DIR` for where session output
directories are collected (see *The project directory*); at startup it prints
that path, its temporary work directory, and what each tool's install can do.
Ligand datasets are kept under `~/.local/share/proteinviewer/datasets` (or
`PV_DATASET_DIR`); ligandbench runs in the server's interpreter unless
`LIGANDBENCH_PYTHON` names another. Registered experiments are kept under
`~/.local/share/proteinviewer/experiments` (or `PV_EXPERIMENT_DIR`; see
*The experiment registry*).

## Fetching other structures

The box at the top of the control rail, under **Load a structure**, takes a
four-character PDB ID (e.g. `1HSG`), downloads the entry from RCSB (`.pdb`, falling back to
`.cif` for large entries with no legacy file) plus its title, method and
resolution, and adds it to the **Receptor** panel. It is drawn as a cartoon
with hetero groups as sticks and waters hidden.

Nothing is bundled: the viewer opens empty. Every structure you fetch is added
to the view rather than replacing what is there, each in its own cartoon colour
and its own deposited frame until **Superpose** moves it (see *Superposing
structures*). Fetching an entry that is already loaded shows it again instead
of adding a copy.

## Opening your own files

**Open file…** takes a `.pdb` or `.cif` file from disk — gzipped or not — and
adds it exactly as a fetched entry is added: a predicted model, a docked pose,
a frame out of a trajectory, a structure prepared in an earlier session.
Dropping files anywhere on the page does the same, several at once. Nothing
about the pipeline is tied to the PDB: the server takes coordinates as text
rather than an ID, so Prepare, Find pockets and Generate work the same on a
file of your own.

It is named after the file (`AF-P12345-F1-model_v4.cif` becomes
`AF-P12345-F1-model_v4`), reduced to the characters a buffer name keeps so two
files cannot be rewritten into one another's server-side copy, and its title
comes from the file's own `TITLE` records or `_struct.title`.

**Only the first model is read**, and the structure row says so (*20 models ·
first only*). That is what the server's parser reads too, so an NMR ensemble
or a trajectory would otherwise show dozens of models on screen while Prepare
and the detectors worked on one. A file with no `ATOM`/`HETATM` records, or no
`_atom_site` loop, is refused with a line saying as much rather than appearing
as an empty structure in the tree.

## Getting results out

Every result can leave the viewer, one file at a time or all at once.

| where | what it writes |
| --- | --- |
| **Download** in *Receptor* | the scoped structure as it stands — `1HSG.pdb`, `1HSG-prep.pdb`, or the selection cut from its own text as `1HSG.sel-yluki0.pdb` |
| **Download** in *Pockets* | the ticked pockets' residues, cut from the structure the same way: `1HSG.pocket1+2.pdb` |
| **SDF** under the molecule table | the generated molecules themselves — the poses, each record carrying its properties as SD tags |
| **CSV** under the molecule table | the properties of the rows listed, without coordinates |
| **Save project** | the whole session's artifacts as a directory (below) |
| **Session file** | the session's state as one JSON file, straight from the browser (below) |

The two table downloads follow the table: **Visible groups only** and the
current sort apply to both, so what you get is what you are looking at. A
structure or pocket download is cut from the original file rather than
re-written from 3Dmol's atoms, so the header records survive (see *What the
operations run on*).

## The project directory

Every run that produces a file writes it into one directory per session, and
**Save project** copies that directory wherever you ask:

```
~/work/1HSG-run1/
  manifest.json                     every artifact, with the command that made it
  session.json                      the viewer's own state: open it here to come back
  structures/1HSG.pdb               what the runs ran on, verbatim
  structures/1HSG-prep.pdb          quickprep's output
  structures/1HSG-prep.report.json  and its report, plus .report.txt
  pockets/1HSG.fpocket.json         the pockets as the API returned them, with the meta
  pockets/1HSG.fpocket.residues.txt the same, as text to read or grep
  pockets/1HSG.fpocket.spheres.pdb  the site points as STP pseudo-atoms, radius in the B-factor
  molecules/<job>/pocket-1.sdf      the generated poses, per pocket
  molecules/<job>/molecules.json    properties and 2D depictions, RDKit's
  molecules/<job>/molecules.csv     the same properties as a table
  molecules/<job>/scores.json       each pose's score, and the scorer, mode and command
  molecules/<job>/pocket-1.min.sdf  the poses after minimization, if they were minimized
```

The score columns are in `molecules.csv` whether or not anything was scored;
an unscored run leaves them empty, so a scored and an unscored run have the
same shape. Scoring never writes over `pocket-1.sdf`: the poses as generated
and the poses after relaxing are both kept, and `manifest.json` records the
exact command behind each.

The live directory is made on demand — a session that only looks at structures
never leaves one behind — and lives under
`~/.local/share/proteinviewer/projects/<date>-<structure>`, or wherever
`--projects DIR` (`PV_PROJECT_DIR`) says. It is not temporary: results outlive
the job directories, which are pruned to the last 32, and the work tree, which
goes when the server stops. `serve.py` prints both paths at startup.

**Save a copy to** takes any path you type, with four guards: `~` expands, the
parent must already exist (a typo should not create a tree of directories), the
server's own work tree is refused, and a directory with something else in it is
never written into — the copy goes to `1HSG-run1-2` instead, and the panel says
so. Nothing is ever deleted.

Reopening a saved `session.json` picks the same project directory back up, so a
session that is stopped and resumed goes on filling one directory rather than
scattering several. If that directory is not on this server — another machine,
or a projects root that has moved — the page says so and starts a new one with
the next run.

## Saving a session

**Session file** writes everything on screen to one JSON file: each structure's
own text and what was done to it (removals, preparation, what is folded, hidden
and selected), the live pocket run with its residues and alpha spheres, and the
generated molecules with their depictions and properties. Opening that file —
through **Open file…** or by dropping it — puts it all back. The same state is
written into a saved project as `session.json`, so a project directory is both
the files other programs read and the session this page reopens.

The file holds the coordinates themselves, so a restored session needs nothing
from the server: pockets stay listed and drawn, and the molecule table is as it
was. Two things do not come back. The undo history is not in the file, since
putting back atoms this session never had would be a lie. And generating *more*
molecules needs the server's buffered copy of the structure, which went when
the server did — so a restored run says `restored from a session`, and
**Generate binders** asks for **Find pockets** to be pressed again first. That
is cheap: the structure and the selection are unchanged, so the same run
usually comes straight back out of the server's cache.

A session is a document like any other, which means one can arrive from
somewhere else. Opening it coerces every value to the type the page expects,
and cuts the three fields the page renders as markup — the preparation line,
the generation line and the molecule depictions — back to what the page itself
writes: `<b>` and a plain `<svg>` drawing. Anything else is escaped or
dropped, so a session cannot run script against the viewer's own API.

## Structure tree

The **Receptor** panel lists every loaded structure as a collapsible tree: the
entry at the root (with its colour swatch), then one folder per chain holding
its residues, then **Ligands** and **Water**. A new structure opens one level
deep; everything below starts folded. The caret, or the right and left arrow
keys, unfold and fold a row; up and down move between rows.

### Showing, hiding and removing

Every row has an eye and a ×, not only the structure: on the structure row
they are always there, below it they appear on hover or focus (an eye that is
switched off stays in view). From the keyboard, **H** does the eye and
**Delete** the × for the focused row.

- **Hiding is inherited.** Hiding a structure, a chain or a folder hides
  everything under it; those rows dim and their eye says what hides them
  ("Hidden with Chain B"). A row hidden that way waits for its parent — its own
  eye does nothing until the parent is shown again. Hiding is display only:
  Prepare and Find pockets still see hidden parts.
- **Waters start hidden**, as deposited files are full of them; the eye on
  **Water** shows them as spheres.
- **Removing is real.** × on a residue, ligand, water, chain or folder cuts
  those atoms out of the structure's own text (the same cut as a selection, see
  below) and parses it again, so Prepare, Find pockets and everything after work
  on what is left. Folding, hiding and picks carry over wherever their node still
  exists; pocket results for that structure are cleared, since they described
  the atoms as they were. The structure row then says *edited*, and fetching the
  same ID again adds a fresh copy (`1HSG-2`) instead of showing the edited one.
- **Undo** in the panel header, or Ctrl/⌘-Z in the tree, puts back the last
  removal — a part or a whole structure — up to twenty steps back.
- Chain-end caps (ACE, NME, NH2), which Prepare puts at gaps it does not build,
  are listed in their chain rather than under Ligands.

Selection works as in a file manager:

| action | effect |
| --- | --- |
| click | select that row (clicking the only selected row again clears it) |
| Ctrl/⌘-click | add the row to the selection, or drop it |
| Shift-click | select every row between the last pick and this one |
| Esc, or **Clear selection** | clear the selection |

Any row can be selected — a whole structure, a chain, a residue, a ligand, the
Ligands or Water folder, a single water. The 3D view frames the selection; a
selected chain or structure is recoloured, residues and ligands turn to orange
sticks (labelled, up to a dozen at a time), and waters show as spheres.

The tree is read from the model 3Dmol parsed, so each row selects exactly what
is drawn. A `HETATM` residue with a peptide backbone (N, CA, C) or a nucleotide
one (P, C1′) is listed in its chain as a modified residue (MSE, SEP, …) rather
than as a ligand.

### What the operations run on

**Prepare** and **Find pockets** run on the selection, and the line above the
Prepare button says exactly what that is — e.g. *1HSG · chain A, MK1 902*. With
nothing selected they run on the whole structure, if only one is loaded or only
one is shown; otherwise the panel asks you to pick one. A selection that spans
two structures is refused, since there is no single structure to run on.

A selection is cut from the original file, not re-written from 3Dmol's atoms,
so nothing the file says about those atoms is lost. From a PDB file the header
records are kept (SEQRES is what lets Prepare rebuild missing loops) along with
the selected atom lines verbatim. From an mmCIF file every category is kept and
only the `_atom_site` rows of the selected atoms remain, with their
`_atom_site_anisotrop` rows. 3Dmol numbers mmCIF atoms by position rather than
by `_atom_site.id`, so rows are matched on the coordinates 3Dmol read from them.
The cut is posted as its own structure (`<id>.sel-<hash>`), so pocket results
and server-side caching stay separate per selection.

SEQRES still lists the residues a cut lacks, and PDBFixer builds any gap of up
to ten residues from it — so residues you removed, or did not select, would come
back as built loops. Prepare therefore passes them to quickprep as
`--no-rebuild` (the polymer residues the structure had when it was loaded,
minus the ones being prepared, for each chain still present), and quickprep caps
those gaps instead; its report marks them `[left out]`. Loops that were never
in the deposited coordinates are still built as before.

Generated binders come from the pockets of the last pocket run, so they follow
the same scope.

## Superposing structures

With two or more structures loaded, the **Superpose** panel under *Receptor*
moves them into one frame. Choose the reference under **Onto** — it stays where
it is — and tick the structures to move; every structure not already in the
reference's frame starts ticked. Each is fitted on its own by
[pocketbench](pocketbench.md), which the server runs (see *Finding pockets* for
installing it), the way PyMOL's `align` does it:

- **Pairing.** Each structure's protein chains are read as sequences and
  aligned to the reference's chains: BLOSUM62, a gap costing 10 to open and 0.5
  per residue more, end gaps free, so a longer construct or a missing tail costs
  nothing. Chains pair up best alignment first, so chain ids and their order do
  not matter, and a chain that aligns less than half as well per residue as the
  best pair is left out rather than forced onto an unrelated one. Every pair of
  aligned residues gives a pair of Cα atoms.
- **Fitting.** The rotation and translation with the least RMSD over those
  pairs (Horn's quaternion method: always a rotation, never a mirror image),
  refined up to five times by dropping the pairs more than twice the RMSD
  apart, so a loop that moved or a domain that hinged does not pull the core
  out of register.
- **Moving.** The transform is written into the structure's own text: the
  coordinates and ANISOU tensors of a PDB file, `Cartn_x/y/z` and the
  `_atom_site_anisotrop` tensors of an mmCIF. Every other record is kept
  verbatim, so CRYST1, SCALE and the assembly records still describe the
  deposited frame, as in a file PyMOL saves after `align`.

The panel says what each fit rests on — *RMSD 0.40 Å over 182 of 198 Cα, 98 %
identical* — and the row of every structure in the reference's frame keeps its
numbers. A fit of two unrelated proteins still returns an RMSD, so the identity
is checked against Rost's twilight-zone curve, which asks for more identity the
shorter the alignment (about 47 % over 40 residues, 29 % over 100, 20 % from 500
on); below it the panel says the residue pairing may be chance.

**A selection narrows the fit.** Picks in the reference — a chain, the residues
lining a site — fit on those residues only, and picks in a structure being
moved restrict its side the same way. The alignment still runs over the whole
chains, so which residue pairs with which does not change.

**Superposing is an edit**, like a removal: what is drawn, downloaded, prepared
and searched for pockets from then on is the superposed structure, and its row
says *superposed*. **Undo** puts every structure moved together back where it
was. Pocket results on a structure that moves are cleared, since they were
found in its old frame; the panel says so before the button is pressed, and
the reference defaults to the structure the live pocket run is on so that it
does not happen by accident.

Frames are tracked, not assumed. A prepared copy starts in its original's
frame; a structure superposed onto one that later moves is no longer counted as
in its frame; the overlay says *3 structures in 1HSG's frame*, or how many
frames there are. A session file keeps each structure's frame and its last fit.
Only protein Cα atoms are fitted, so a structure with no protein chain cannot be
superposed, and the panel says so.

## Finding pockets

**Find pockets** runs [fpocket](https://github.com/Discngine/fpocket) on the
current selection (see *What the operations run on*) and lights up the residues
of whichever pocket you pick.

Detection is [pocketbench](pocketbench.md)'s, the package beside this one in
drughunter that drives the detectors, turns what they find into residues, and
also does the superposing above. The server runs it as a command, `python -m
pocketbench`, as it runs quickprep: in the server's own interpreter, so a
drughunter install needs nothing more, or in the one `POCKETBENCH_PYTHON`
names. fpocket itself needs its binary on `PATH` (or
`FPOCKET_BIN` set, which is passed on to pocketbench). `serve.py` prints what
each tool's install can do at startup, and the panel says so when something is
missing.

The detector dropdown also offers [lacuna](https://github.com/mooreneural/lacuna),
which detects over a conformational ensemble it generates rather than over the
structure as deposited — which is what it takes to see a pocket that is closed
in the unbound form. Setup, backends and measured apo/holo results are in
[lacuna-integration.md](lacuna-integration.md).

fpocket is a command line program, so the browser cannot run it. The structure
being displayed is posted to the server once and buffered in a temp directory;
each pocket run reads it from that copy. The buffer holds the last 12
structures and is deleted when the server exits.

Pockets are turned into residues the way NEAT-POCKET's own `cut_pocket` does —
every whole standard amino-acid residue with an atom within 6 Å — except that
fpocket's alpha-sphere centres stand in for the ligand that would normally
define the site. On 3R8G this reproduces `cut_pocket` exactly, residue for
residue, at the same protonation state.

Two details that are easy to get wrong, both handled in pocketbench
(`pocketbench/detectors/__init__.py` and `pocketbench/pockets.py`):

- fpocket **silently ignores `HETATM`**. A cofactor left as hetero is invisible
  to it, so its volume is detected as empty cavity and merged into the
  neighbouring pocket. Every receptor atom is written as `ATOM` before the run.
- A pocket can **span chains**, so residues are returned grouped by chain and
  selected with 3Dmol's `{or:[…]}`. A flat list of residue numbers would light
  that number up on every chain.

Residue numbering follows the author numbering (`auth_seq_id`), which is what
3Dmol displays, so the highlight lands where the labels say it should.

### What you see

The **Pockets** panel sits directly under **Receptor** and runs on what is
selected there. One pocket run is live at a time; its results stay listed while
you go on selecting, and are drawn whenever their structure is shown. After a
run it shows:

- one row per pocket — residues, chains, alpha-sphere count, fpocket score, and
  volume as the tag — in fpocket's own ranking;
- a line naming what was executed: receptor atom count after preparation, how
  many pockets came back, how long it took, and the literal command;
- an **Alpha spheres** toggle that draws the selected pockets' alpha-sphere
  centres, plus each centroid. The highlighted residues are exactly those within
  6 Å of those points, so the toggle shows why the selection is what it is.

Rows are multi-select: tick as many pockets as you want. Each gets its own
colour, reused for the molecules generated for it. Ticking a row highlights its
residues and zooms to the selection.

### Bound ligands

A bound ligand fills its own site, so a detector reads that volume as wall and
ranks the site low or misses it altogether. When the structure (or the selected
part of it) has one, the panel offers **Delete MK1 first**, naming what it
would delete; ticking it sends `{"ligand": ["MK1"]}` with the run and the
residues go server-side before the detector sees the file. The run line then
says `ligand MK1 deleted`, and the atom count drops with it.

The names come from the structure tree, which has already decided what is a
ligand and what is a modified residue of a chain, minus the solvent and
crystallisation additives every detector drops on its own (pocketbench's
`ADDITIVES`, which the page reads from `/api/status` rather than keeping a copy
of). It is off by default — deleting part of the structure is the user's
decision, not the viewer's — and it is part of a run's identity, so the results
on screen keep saying which ligands they were found without.

## Generating binders

Tick one or more pockets, set **Molecules per pocket**, and press **Generate
binders**. Results appear in a **Generated** section, one group per pocket,
drawn in that pocket's colour; each group can be shown or hidden, and a slider
caps how many are drawn at once.

NEAT-POCKET needs torch and its own environment, so `serve.py` does not import
it — it runs `pocketgen/neat_pocket.py` in NEAT-POCKET's interpreter as a subprocess.
Locations are discovered and can be overridden with `NEAT_POCKET_DIR` and
`NEAT_PYTHON`; `serve.py` prints what it found at startup. A run takes tens of
seconds per pocket, so it is a background job the page polls.

### No reference ligand is needed

`generation_from_pdb.py` requires a bound ligand: it cuts the pocket around it,
and the ligand's centre of mass sets the model's input frame. That is the wrong
shape for a pocket that was found rather than observed, so
`pocketgen/neat_pocket.py` takes the residue selection directly and builds the
pocket tensors itself.

No stand-in ligand is required, and none is fabricated. During sampling the
system is recentred on the growing ligand's COM at every step, and
`NEAT.generate` returns coordinates relative to the *pocket* COM (`neat.py`,
steps 4.11 and 5), so any constant offset applied to `pocket_pos` cancels.
Only the pocket's own geometry matters; output is mapped back by adding the
pocket centroid in the target frame.

Checked on 3R8G: generated molecules land 0.8–2.6 Å from the crystallographic
ibuprofen's centroid, with closest atoms 0.2–0.5 Å from its atoms.

Two things are done differently from `dataset_spindr`, on purpose:

- residues are keyed on `(chain, res_id)`. Keying on `res_id` alone merges
  residues sharing a number across chains into one embedding — on the 1HVR
  pocket that collapses 41 residues into 21.
- `pocket_batch` is built explicitly rather than inferred from where the residue
  id decreases, which reads a two-chain pocket as two samples.

### The molecule table

Beneath the 3D stage, every generated molecule gets a row: a 2D depiction, the
pocket it came from (with that pocket's colour), formula, MW, heavy-atom count,
logP, TPSA, QED, rings, rotatable bonds, SMILES — and, once the poses have been
scored, Score, LE and RMSD. Any column header sorts;
clicking a row selects that molecule, thickens it in the 3D view and centres on
it. **Visible groups only** ties the table to the group toggles, and **CSV**
downloads what is currently listed.

Depictions and properties are RDKit's, computed by `pocketgen/neat_pocket.py`
while it still has the molecules in hand — that avoids a second subprocess and a
second model load — and written to `molecules.json` beside the SDFs. `#000000`
is rewritten to `currentColor` in each SVG so the drawings follow the page's
text colour and stay legible in both themes; heteroatom colours are untouched.

Each row's `i` is the molecule's index in that pocket's SDF, which is how a row
maps back to the model drawn in the stage — and how a score finds its row.

### Scoring the poses

**Score poses**, in the table's header, scores each pose in the pocket it was
generated for. It appears with the table and is disabled, with the reason in
its tooltip, when the server found no scorer.

It opens a window of options, each with an **i** beside it that opens a note
saying what to pick and why. The notes open on click or keyboard, never on
hover alone, so they can be reached on a touch screen and by a screen reader.

| option | default | note |
| --- | --- | --- |
| Mode | Minimize in pocket | the pose relaxes but stays in a box around its pocket. *Rescore* leaves it exactly as generated, and generated poses often clash slightly — then the number measures the clash. *Minimize freely* uses no box, so a pose can drift out of the pocket |
| Box padding | 4 Å | room around the pocket's own alpha spheres, which the pocket run already wrote |
| Pockets | all generated | scoring runs over whole pockets, so this picks pockets, not rows; *visible groups only* matches the group toggles |
| Flag poses moved more than | 2 Å | marks a pose in the RMSD column as strained. A display threshold: it changes nothing about the run |

Scoring is its own run, not a stage of generation: a run hands over its
molecules whether or not anything can score them, so a missing or broken
scorer costs nothing but the three columns. The page starts the job, polls it,
and merges each score onto its row by `(rank, i)`. One scoring run owns those
columns — a row the latest run did not cover goes back to unscored rather than
keeping a number from a run that may have used another mode.

A score is a scoring function's value in kcal/mol, not a measured affinity; a
large positive value means the pose clashes with the receptor. The window says
so, and so does the column's tooltip. Which pocket detection ran, which scorer
and which mode are all recorded in the project (see *The project directory*).

### Endpoints

| route | purpose |
| --- | --- |
| `GET /api/status` | `{api, detectors: {fpocket, lacuna}, additives, superpose, prep, neat, scoring, projects}`: what each tool's install can do, what every detector drops on its own, and where projects go |
| `POST /api/structure` | buffer `{id, fmt, data}` → `{token, fmt, path}`; refused if the text holds no atom records |
| `POST /api/superpose` | `{token, reference, on, mobileOn}` → `{data, fit}`: the first structure moved onto the second, in its own format; `on` and `mobileOn` are the residues to fit on, as `[chain, number, insertion code]` |
| `POST /api/pockets` | `{token, method, cutoff, ligand, …}` → ranked pockets, cached per structure; lacuna also takes `backend`, `detector`, `conformers` |
| `POST /api/generate` | `{token, ranks, n}` → starts a job, returns `{job}` |
| `GET /api/job?id=` | job progress; `&mols=1` adds the SDF per pocket, `&table=1` the rows |
| `POST /api/score-poses` | `{job, token, mode, padding, ranks}` → starts a scoring job for a finished generation job's poses, returns `{job, ranks, mode}` |
| `GET /api/score-job?id=` | scoring progress; once done, `{scores, scorers}` — a record per pose by pocket rank, and what produced each |
| `POST /api/prep` | `{token, ph, noRebuild}` → `{data, report, summary}`: the prepared PDB, from the quickprep package |
| `POST /api/project` | `{name}` → `{id, path, files, bytes}`: start this session's output directory |
| `GET /api/project?id=` | what is in it now |
| `POST /api/dataset/upload` | `{name, data}` → `{dataset_id, state: "staged", n_rows, columns, structure_candidates}`: keep a CSV, staged; it cannot train, and expires after 24 hours if never resolved |
| `POST /api/dataset/resolve` | `{dataset_id, structure_column, target_column, target_kind, qualifier_column, source_units, transform, positive_class, assay_column \| assay_single}` (the assay: a column name, `assay_single: true` for "all rows are one assay", or neither for `undeclared`) → the ready dataset (`state: "ready"`, counts, `exclusions`, `content_hash`, `schema`). A staged dataset keeps its id; resolving a ready one makes a new dataset |
| `POST /api/dataset/cancel` | `{dataset_id}`: delete a staged upload |
| `GET /api/dataset?id=` | a dataset by id; a ready one is reopened from disk after a restart, a staged one comes back with its columns |
| `POST /api/dataset/rows` | `{dataset_id, offset, limit, sort: {key, dir}, filters: [{key, op, value}]}` → `{total, rows}`: one page (default 50, at most 100), sorted and filtered before it is cut, with only that page's depictions |
| `POST /api/dataset/splits` | `{dataset_id, strategy: "random"\|"scaffold", seed}` → five repeated 80/10/10 holdouts of a ready dataset with a target (`status: "ok"`, `repeats`), or `status: "split_unavailable"` with why (an answer, not an error), plus `dataset_id`. A staged dataset is 409, a target-free one 400. Nothing is stored; the result's fields are in [ligandbench.md](ligandbench.md#splits) |
| `GET /api/dataset/summary?id=` | the dashboard's statistics for a ready dataset, in one answer with no rows (`populations`, `exclusions`, `duplicates`, `target`, `scaffolds`, `missing`: see [ligandbench](ligandbench.md#dataset-summary)). Computed once by ligandbench and kept beside the dataset under its content hash and the summary version; a staged or unknown id is a 404 |
| `POST /api/training` | `{dataset_id, seed = 0, production_strategy = "scaffold", profile = "full"}` → the run's progress, with its `id`. A staged dataset or a full queue is 409, an unknown dataset 404, a target-free dataset, a bad seed, strategy or profile 400, ligandbench or XGBoost missing 503. See [Training](#training) |
| `GET /api/training?id=` | the run's progress: `state`, `stage`, `completed`, `total`, `elapsed`, and `error`, `error_code`, `unavailable` or `message` when they apply; 404 for a run that is unknown or has been evicted |
| `GET /api/training/run?id=` | the completed run's `run.json`: metadata only, never the model. 409 until the run is `done`, 404 if unknown |
| `POST /api/training/cancel` | `{id}` → the run's progress: a queued or running run is cancelled; one that has ended is left as it is |
| `POST /api/project/save` | `{project, path, session, overwrite}` → `{path, files, bytes}`: write `session.json` into it, then copy it to `path` |

`/api/pockets`, `/api/prep`, `/api/generate` and `/api/score-poses` each also take `project`: the
id of the directory that run's artifacts are written into. It is optional —
without it a run leaves nothing on disk but the server's own scratch files.

Errors come back as `{"error": "…"}` with a status that says whose problem it
is: 400 a bad request (413 too large), 404 an unknown structure, job or route,
409 a request out of order (generation before any pocket run), 503 a tool that
is not installed, 502 a tool that ran and failed, 500 a bug in the server.
`api` goes up when a response changes shape; the page compares it with its own
and asks for a restart when the running server is older.

The API answers only the page itself. It writes into a temp tree on behalf of
whoever asks, so a page on another site must not be able to ask: POSTs must be
`application/json` (which a cross-site form or "simple" request cannot send
without the browser asking first), must not name another `Origin`, and the
`Host` must be a loopback name, which defeats DNS rebinding.

Detection and superposition are pocketbench's own commands too:

```sh
pocketbench detect fpocket structure.cif --ligand IZP --top 5
pocketbench detect lacuna structure.cif --backend nma --conformers 20
pocketbench superpose mobile.pdb reference.pdb -o moved.pdb
```

## Ligand datasets

Ligand datasets have a page of their own, **Ligands**, at `/ligands` (the link
beside the title). Opened with nothing loaded it asks you to load a dataset:
choose a `.csv` (`.gz` too), or drop one anywhere on the page. Each dataset lives
at its own address, `/ligands/<dataset id>`, so one can be linked to, bookmarked,
reopened after a reload and returned to with Back -- even an upload still
waiting for its columns to be chosen is picked up where it was left. A `.csv`
dropped on the 3D viewer is sent to this page, not opened over the stage: the
viewer leaves what it has loaded alone and links to the upload.

Upload is two stages: the file is sent as it is and the server answers with its
columns, then a dialog asks what is in it and the answers are sent back to be
resolved. Cancel (or Esc) deletes the staged upload; a refusal -- a column that
holds no SMILES, a pKi from the wrong units -- leaves the dialog open to change
the answer.

The dialog asks for the **structure column** (chosen for you only when exactly
one header looks like one), the **target** or "No target — prediction only", the
**task** (a numeric column is suggested as regression, never assumed: 0 and 1
can be classes), for regression the **qualifier column** (or none) and the
**units**, and a **transform** (pKi is offered only for nM). Nothing is
guessed; see [ligandbench](ligandbench.md) for what each answer means.

Once resolved, the rail shows what was read (file, rows, columns chosen, parse
failures by record number, rows that can train and why the rest cannot) and the
**Ligands** panel shows the molecules: a page of depictions at a time, each with
its name (the first text column, else the record number) and the target the model
would see. A structure that did not parse stays as a placeholder with its record
number and reason. Click a card for every original column, the target beside the
value it came from, and why a row cannot train.

Sorting and filtering are the server's, applied before the page is cut, so a
10,000-row dataset is only ever shown 50 (at most 100) at a time and only that
page is drawn. Missing values sort last either way; ties go to the lower row id.
Number columns filter with `=`, `<`, `≤`, `>`, `≥`; text columns with
`contains` (any case) and `=` (exact); every column with `is missing`. Filters
combine with AND. Depictions are cached beside the dataset by content hash, row
id and depiction version. The pure parts -- the dialog's rules, the query, the
paging arithmetic, ignoring a stale answer -- are `proteinviewer/app/js/model/dataset.js`
and tested with `npm test`.

Above the ligands sits the **Dataset summary** panel: source rows, valid
structures, parse failures and training-eligible rows each shown with the
population it is a share of; why rows were left out (reasons overlap, and the
panel says so); duplicates and conflicting labels; the target's distribution
over the training-eligible rows -- a histogram in the units the model sees for
regression (pKi, not nM), class counts for classification, "No target" for a
prediction-only dataset, an empty state when no row can train; scaffold
concentration; and the missing cells of every source column. It is one request,
`GET /api/dataset/summary`, made as soon as a dataset is open and answered from
what the server kept after the first time (a ready dataset never changes; a new
summary version computes again). It does not wait for the ligand panel, shows a
loading line while a large dataset is computed, shows an error with *Try again*
if it fails, and draws one bar per bin or per class, never one element per row.
Its wording and chart geometry are `proteinviewer/app/js/model/summary.js`,
tested with `npm test`.

## Training

A ready dataset with a target is trained on by `ligandbench train` (see
[ligandbench](ligandbench.md)): tuning, evaluation and the production refit,
written into a run directory. It takes minutes, so it is a background job, as
generation is: `POST /api/training` returns at once with a run `id`, and the page
polls `GET /api/training?id=`. The server runs it as a subprocess through the same
adapter as the other ligandbench commands and imports neither it nor XGBoost.
Nothing but status and metadata crosses HTTP; the model stays on disk.

States, in order: `queued` (waiting for a turn), `running` (with the child's
`stage` text and `completed` of `total` fits), `finishing` (the child has said it
is done and its `run.json` is being read), then one of `done`, `error` or
`cancelled`. Every way a run can end is one of those three with a message: the
child crashing, being killed, exiting non-zero, timing out (6 hours), printing
nothing usable, or leaving no readable `run.json`; the server stopping; a bug in
the job's own thread. An `error` carries `error`; a `cancelled` run carries
`message`. When the production strategy cannot be split for this dataset the run
ends `error` with `error_code: "production_strategy_unavailable"` and the
reason in `unavailable`; the server never switches strategy by itself, so the
caller offers a new run with the other one.

At most one training runs at a time and at most eight wait (`Settings.training_limit`,
`training_queue`); a start beyond that is a 409, not an unbounded backlog. Cancelling
kills the child and everything it started, not only the child. Each run's directory is
`<work root>/training/<run id>/`, the work root being the temporary directory the
server removes on exit, so the child never outlives the server either.

**A completed run is temporary until it is registered.** Finished runs are kept up to
`Settings.job_limit` (32) and the oldest are then forgotten and their directories
removed; a restart forgets all of them (a lookup is then a 404). Registering a run
makes it durable. The registration service *pins* the run while it copies it
(`Training.pin(run_id)`, a context manager that yields the directory): while any pin is
held eviction skips the run, pins are counted, and the pin is released on leaving
the block, also by an exception. Only a `done` run can be pinned: a run that is
unknown or gone is `NotFound`, one that is running, failed or cancelled `Conflict`.
The page should say that a completed run is not saved until it is registered, and
treat a 404 on a run it was showing as "expired".

`profile` is `full` (the 12-candidate search) or `tiny`, the small search the tests
use; the page sends `full` unless it was opened with `?profile=tiny`. The server
tests run the training job against a stand-in for `ligandbench train`
(`tests/training_standin.py`), which writes the progress and files the command's
contract describes.

## The experiment registry

A training run lives in a temporary job directory. Registering it copies the
run somewhere that outlives the server, and records what the run says about
itself, so the experiment can be reopened after a restart without the job (or
the dataset id it trained on) still existing. This is `proteinviewer/experiments.py`
(`ExperimentStore`): standard library `sqlite3` and the filesystem, no HTTP, no
jobs, and it never loads a model -- it keeps bytes and metadata.

```
~/.local/share/proteinviewer/experiments/        PV_EXPERIMENT_DIR; never the temporary work root
  registry.sqlite3                               metadata only: no weights, no pickles, no blobs
  artifacts/<uuid>/                              one registered run, as `ligandbench train` wrote it:
    run.json  model.json  features.json  splits.json  validation_trace.json  scaffolds.json
    dataset/source.csv  dataset/dataset.json  dataset/rows.json     the snapshot it trained on
  staging/<uuid>/                                a run being copied in, or one that could not finish
```

**One experiment is one completed run**: both strategies' evaluation (or why one
was unavailable) and one production model. The row holds the facts pulled out of
`run.json` (model family, dataset id and hash, target/task/units/transform,
class order and positive class, production strategy and config, split
algorithm and per-repeat seeds and configs, feature schema, metrics, validation
trace, dependency and code versions, per-file checksums) and the whole parsed
`run.json` for a lossless fetch. Only the **name** and the **annotations** (up
to 32 short `text: text` notes, replaced as a whole) can be edited; the database
itself refuses an update to anything else, so changing a model, target, split or
metric means registering a new run. The initiator is the server's OS username,
or `"local"` when there is none: provenance, not identity.

**States.** `pending` (copy done and verified, not yet in place), `ready`,
`deleting` (deletion authorised, not finished) and `failed` (a registration
stopped part way and is waiting to be recovered or discarded; `state_detail`
says why). `list()` returns only `ready` experiments whose directory is present
with every file at its recorded size; `list(selectable_only=False)` returns
everything.

**Registering** (`register(run_dir, run_id, name)`; the caller has pinned
`run_dir`): the run must be `qsar-run-v1` with `status: "completed"`, every file
in the directory must be in `run.json`'s `files` map and the reverse (except the
trainer's transient `progress.json`, which is neither copied nor an error), every
sha256 and size must match, and a symlink anywhere in the source is refused, not
followed. Then: copy into `staging/<uuid>/`, verify the copy, insert the
`pending` row, rename the directory to `artifacts/<uuid>/` (atomic, same
filesystem), mark `ready`. The source run id is an idempotency key: a repeat
returns the same record, whatever name it brings. A failure before the row
exists removes the partial copy and registers nothing; after it, the row is
`failed` (or still `pending` if the process died) and the files are wherever the
step left them, never half-registered as `ready`.

**Concurrency.** Mutations take one lock per registry root (the copy, rename and
commit are a sequence that needs a single owner, which SQLite cannot give), and
each write is a `BEGIN IMMEDIATE` transaction on its own connection, so a second
process waits instead of interleaving. Reads use their own connection and take no
lock. `lease(id)` is a context manager that yields a ready experiment's artifact
directory and holds a counted lease (in this process) so a delete waits for it.

**Deleting** (`delete(id)`) marks the record `deleting` (it is no longer
selectable and no new lease starts), waits up to `lease_timeout` seconds
(default 30) for leases, removes only `artifacts/<id>` and `staging/<id>` --
paths re-derived from the uuid, never read from the database, refused if they are
a symlink or resolve outside the root -- and then the row. The report keeps the
outcomes apart (`artifact_dir`, `staging_dir`, `row`: removed, already absent,
failed or skipped); anything short of `complete` leaves a `deleting` record and
the call can simply be repeated.

**Health and recovery.** `ExperimentStore.open(root)` takes `health()` once at
startup and keeps it as `startup_health`; nothing is repaired or removed.
`health()` reports registrations and deletions that did not finish, `ready` rows
whose files are missing or fail their checksums (or have unexpected files or
symlinks), and unreferenced directories in `artifacts/` and `staging/`.
Orphans are reported and **never** deleted automatically. `recover()` finishes
only what it can prove: a `pending` or `failed` registration whose files (in
`staging/` or already renamed) verify against the recorded checksums becomes
`ready`, and a `deleting` experiment nobody holds a lease on finishes deleting.
Everything else stays as it is, flagged.

*Manual recovery* (stop the server first; the database is a plain SQLite file):

- A `failed` record whose files do not verify, or whose files are gone: delete
  it (`delete(id)` removes its `staging/<id>` too) and register the run again,
  if the job still exists.
- A corrupt or missing `ready` experiment: restore `artifacts/<id>` from a
  backup, or delete the record. Do not edit files in place; the checksums are
  the record.
- Orphans: look first (they may be a half-copied run worth keeping), then remove
  the directory by hand. The registry does not.
- A database from a newer proteinviewer is refused untouched; open it with that
  version, or use another registry directory.

*Backup*: copy `registry.sqlite3` and the whole `artifacts/` directory together
while the server is stopped (or take the database with
`sqlite3 registry.sqlite3 ".backup copy.sqlite3"` and then copy `artifacts/`;
copy the database *first*, so every row in the backup has its files). Restore
both, start the server and read the startup health. `staging/` need not be
backed up.

### The experiment routes

The server opens the registry at startup (`PV_EXPERIMENT_DIR`, else
`~/.local/share/proteinviewer/experiments`), prints its health in the startup
lines -- `experiments: <root>  (N ready; P pending, D deleting, X problem, O orphan items)` --
and changes nothing it finds: it deletes no orphan and finishes no registration. A
registry that cannot open (a database from a newer version, an unwritable
directory) does **not** stop the viewer: every `/api/experiments*` route answers
**503** with the reason, `GET /api/status` says `experiments.available: false`, and
everything else works. All routes are JSON; the Ligands page reads them (see
[The registry panel](#the-registry-panel)).

| Route | Does |
| --- | --- |
| `POST /api/experiments` `{run_id, name}` | Register a completed training run; returns the record. |
| `GET /api/experiments` | `{experiments: [...]}`, the selectable ones, newest first. `?all=true` lists every record, whatever its state. |
| `GET /api/experiments?id=<uuid>` | One experiment, in any state, with both strategies' reports and the production model's facts. |
| `POST /api/experiments/update` `{id, name?, annotations?}` | Rename and/or replace the annotations; returns the record. |
| `POST /api/experiments/delete` `{id}` | Delete for good; returns the per-part report. |
| `GET /api/experiments/health` | What is wrong, changing nothing. `?deep=false` skips re-hashing the files. |
| `POST /api/experiments/recover` | Finish what can be finished provably (see above). Only ever by request. |

**Registering.** The service pins the run (`Training.pin`), has the store copy it,
and releases the pin on success and on failure alike, so a failed copy leaves the run
still in the job list and still registrable. The request is idempotent on `run_id`: a
repeat returns the same record with a **200** (the first call is a 200 too; there is no
201, and a second name does not rename), also after the job itself has been evicted.
`initiator` is the store's default (the server's OS user, or `local`). `name` is 1-200
characters on one line; `run_id` is the id `POST /api/training` returned.

**Records.** What the store returns (see the registry section): the row's facts,
`splits`, `metrics` (both strategies, each with its status, `unavailable` reason,
aggregate and per-repeat test scores), `production` (the chosen config and its
selection), `target`, `feature_schema`, `versions`, `checksums`, the whole `run.json`
as `run`, and `artifact_path` -- the experiment's own path *relative to the registry*
(`artifacts/<uuid>`). The list carries the summary (no `run`, `metrics` or `splits`), a
`selectable` flag and a `headline` (below). A single record has no `selectable` flag: only the
listing checks that the files are in place. Nothing in a response names an absolute directory of the server:
the registry root and the run's directory are replaced by `<registry>` and `<run>` in
messages and in a record's `state_detail`. (`GET /api/status` is the exception: it
reports the registry root, as it does for projects and datasets.)

**Updating.** `annotations` replaces the whole set (up to 32 notes, keys 1-64
characters, values up to 2000); a field left out is left alone, and at least one must be
given. Any other field is a **400** naming it: the model, target, splits, metrics, run
id and the rest are facts of the run (register a new run to change them). An experiment
that is `deleting` or `failed` cannot be edited (409).

**Deleting.** The response is the store's per-part report: `artifact_dir` and
`staging_dir` (`removed`, `already_absent`, `failed`, `skipped`), `row` (`removed`,
`retained`, `failed`), `leases`, `errors` and `complete`. A deletion that completes is a
200. One still waiting on an active use after `lease_timeout` is a **409** whose body is
`{"error": ..., "report": {...}}`: the record stays `deleting`, not selectable, and the
request can be repeated once the use ends. One that could not remove a file or the row
is a **500** with the same shape (and the record still `deleting`).

**Statuses.**

| Status | Meaning |
| --- | --- |
| 400 | Malformed request: bad `run_id`, `name`, `id` (not a uuid), annotations, an immutable field, nothing to change. |
| 404 | No such training run (unknown, evicted, gone with a restart, and not registered before) or no such experiment. |
| 409 | The run is not completed (queued, running, failed, cancelled) or its directory does not match its `run.json` / is not a completed `qsar-run-v1` run; the experiment is `deleting` or `failed` and cannot be edited; a delete waiting on a lease. |
| 500 | The registry's own trouble, with a message and no stack trace: a copy or rename that failed (the message says what was kept, and `recover` finishes a verified one), a deletion that could not remove something, an unreadable or corrupt database (`GET /api/experiments/health` says more). |
| 503 | The registry did not open at startup; the reason is in the body. |

`GET /api/status` carries `experiments`: `{available, reason, root, counts (per state),
selectable, problems (ready rows whose files are not in place), healthy, startup}`.
`healthy` is the cheap check (no unfinished registration or deletion, every ready
experiment's files present at their recorded size); checksums and orphans are
`GET /api/experiments/health`.

### The registry panel

On `/ligands`, `js/features/registry.js` (logic in `js/model/registry.js`, tested by `npm test`).
It does not follow the open dataset: records outlive it.

- **Register.** Under a completed run in the training panel: a name (suggested from the target,
  1-200 characters, one line) and **Register**, which submits the run id. The server supplies the
  initiator and the UTC time. A repeat shows "already registered as ..." (the first name is kept);
  an expired run (404) says to train again; a refused run (409), an unavailable registry (503) and a
  failed copy are worded apart, and a failed copy can be retried.
- **Table.** Name, model, initiator, created, dataset, target/task/units, production strategy, the
  headline metric and a status. Ordinary columns sort with the experiment id as the tie-break.
  The **headline** is computed by the server (`headline` on each list entry): scaffold test RMSE
  (regression) or balanced accuracy (classification), else the random strategy's and labelled as a
  fallback; it carries the repeats defined (`n_defined` of `n_total`) and says `undefined` or
  `unavailable` instead of inventing a number. Its `group` (task, target, units, strategy, metric) is
  the rule for sorting: the metric column sorts only when every row shown has the same group, and is
  otherwise disabled with the reason. No score is ever ranked against an unlike one.
- **Status.** Only a `ready` record whose files are present is healthy. Missing or changed files,
  an unfinished registration, a failed one and a pending deletion are each shown, with why.
- **Detail.** Both strategies' reports, the selected production configuration, each repeat's chosen
  configuration, target and feature schema, provenance (versions, dataset, registry-relative artifact
  path) and the state. Repeat metrics are labelled as evaluating the tuning procedure, not an
  independent test of the final refit.
- **Edit.** The name and up to 32 notes are the only editable parts; the request carries only what
  changed. Everything else is read-only.
- **Delete.** A dialog names the experiment and says its metadata, model and preserved dataset
  snapshot are removed for good. Only a `complete` report is success; a delete that waits on a use
  (409) or could not remove something (500) is shown with its parts and the record stays, as
  *Deletion unfinished*, until it is repeated.

`npm run e2e:registry` walks train -> register -> inspect -> rename and a note -> restart -> confirmed
delete against the real backend (`?profile=tiny`).

## Predicting with a registered model

On `/ligands`, the ligand panel has a **Registered model** selector and **Predict entire
dataset** (`js/features/predict.js`, logic in `js/model/prediction.js`, tested by `npm test`). The
server side is `proteinviewer/predictions.py`; the science is
[`ligandbench predict`](ligandbench.md#predicting-with-a-run).

**Scope.** Always the whole dataset: the request is `{dataset_id, experiment_id}` and carries
nothing of the page's filter, sort or page. When the job starts it captures the dataset's id and
content hash and the experiment's id and model checksum (the sha256 the registry recorded), so a
later filter, a dataset switch or a re-registration cannot change its input or attach its result
to another dataset. The result is written under the dataset it was started for, keyed by row id.

**The selector.** Lists the selectable experiments (`GET /api/experiments`, whose entries now carry
`usable: {ok, reason}` and `versions`) with name, short id, model family, target/task/units and the
labelled held-out metric from the registry (never prediction-vs-target agreement: the dataset may
overlap training). A model whose files are missing, or that was trained with an RDKit, XGBoost or
featuriser this server does not run, is disabled with the reason beside it. Nothing is chosen for
the user.

**Compatibility.** Starting a job checks the registry's record first (`409 Incompatible` before any
job exists); the job then holds the experiment's lease, re-checks that the model file is the one
captured, and `ligandbench predict` checks the artifacts themselves (checksums, schemas, versions,
feature order and count) before it predicts anything. A failure ends the job with a message
(`error_code`: `incompatible`, `experiment_unavailable` or `dataset_or_model_changed`) and writes
nothing.

**Jobs.** Background, bounded: the settings `prediction_limit` (2 running), `prediction_queue`
(8 waiting). A second job for the same dataset and model is refused while one waits or runs. The
experiment lease means a deletion waits (409, retryable) while a job is using the model; a model
deleted before a queued job gets its turn ends that job with `experiment_unavailable`.

| Route | Does |
| --- | --- |
| `POST /api/dataset/predict` `{dataset_id, experiment_id}` | Start a job; answers its progress (`id`, `state`, `completed`/`total` rows, `dataset_id`, `dataset_hash`, `experiment_id`, `checksum`, `key`). |
| `GET /api/dataset/predict?id=<job>` | The job's progress; 404 when the server no longer knows it. |
| `POST /api/dataset/predict/cancel` `{id}` | Stop a queued or running job. Nothing is written. |
| `GET /api/dataset/predictions?dataset_id=` | The dataset's columns (with the predictions'), the sets kept for it and its jobs. |
| `POST /api/dataset/predictions/delete` `{dataset_id, key}` | Remove one kept set. |
| `GET /api/dataset/export?dataset_id=&sort=&filters=&part=` | Every row matching the filter (JSON, as for `rows`), in the sort, as a streamed CSV; `part=sidecar` is the JSON that describes it. |

**Results.** Kept with the dataset, one file per model and artifact
(`ready/<dataset>/predictions/pred_<experiment>_<checksum12>.json`), replaced whole: a rerun of the
same model swaps its own columns in one rename, different models coexist, and a failed, cancelled
or timed-out job writes nothing, so the last good columns stay. Every source row has an output by
`row_id`: an unreadable structure or a feature failure has no number and its reason
(`prediction_errors` on the row), and no prediction moves onto another row. Regression predicts in
the model's target units (`pKi` stays `pKi`; nothing is inverse-transformed). Classification gives
the predicted class and one numeric column per class, `p0`, `p1`, ... in the stored class order
(each column's `meta.class` names its class). Column keys are `pred_<experiment uuid>_<checksum12>_<output>`;
labels carry the experiment's name, short id and units.

The columns are part of the dataset's query schema (`schema` entries of `kind: "prediction"`, with
a `meta` of `set`, `output`, `units`, `experiment_name`, `source_deleted`), so sorting and filtering
by one is the ordinary server-side sort and filter over all rows, before a page is cut. A
set whose experiment was deleted stays, labelled *source model deleted*: it is what that model said
at the time. Polling after a dataset switch is ignored by the page (a job names its dataset), and when
a job ends the page reads back that dataset's columns, not whatever is open now.

`npm run e2e:predict` walks train -> register -> a target-free dataset -> predict -> sort, filter
and inspect by the prediction, a dataset opened while a job is being polled, and a deleted model,
against the real backend.

### Exporting the filtered table

The Export button downloads a CSV of every row matching the active filter and sort, whatever
page is shown, and a sidecar JSON beside it. Columns: the source columns as uploaded, then
`dh_row_id`, `dh_training_eligible`, `dh_training_reason`, `dh_prediction_eligible`,
`dh_prediction_reason`, then one block per kept set of predictions, headed
`dh_[<registry id, 8>] <model name>: ...` (prediction with units, `status`, and for regression a
residual only where contract C5 allows it; for classification the predicted class and `P(<class>)`
per class). A generated header equal to any other gets a numeric suffix (`dh_row_id_2`); the
sidecar's `header_mapping` records it. Cells are written as stored. A cell that a spreadsheet
could read as a formula (leading `=`, `+`, `-`, `@`, tab or CR, after whitespace and control
characters) gets a leading `'`, except a cell that parses fully as a number in a column resolved
as numeric. The sidecar lists the rule, the numeric columns and the count of quoted cells.
The sidecar's assay configuration is `undeclared` until the resolver records one (`export.assay_configuration`).

`npm run e2e:export` trains and registers a model, predicts, filters, sorts and pages, presses
Export and parses both downloads (needs `npm install` and a Chrome: set `CHROME_BIN`).

## Series: scaffolds, statistics, R-group tables

The Series panel on the Ligands page groups the open dataset's molecules by Murcko scaffold, the
dashboard's own policy, so the counts reconcile with its scaffold concentration (the panel says so
and the response carries the same numbers under `reconcile`). The science is
`ligandbench series | rgroups` (see [ligandbench.md](ligandbench.md#series)); the server
(`proteinviewer/series.py`, `ViewerService.dataset_series*`) runs it, keeps the answer and joins
the kept predictions on.

| Route | What |
| --- | --- |
| `GET /api/dataset/series?id=&min_size=` | The groups (default smallest series 3, 2 to 1000), per-group size and statistics, the container "other small groups", the reconciliation with the dashboard, the limits. |
| `POST /api/dataset/series/rgroups` `{dataset_id, scaffold, min_size, assay}` | The R-group table of the series whose scaffold the list gave: rows (one per compound), attachment points, substituent drawings, undecomposed molecules with reasons, and one block per kept set of predictions. 400 for the empty scaffold, a scaffold with no compounds, or a group below the minimum. |

Both answers carry `cache: "hit" | "miss"` and `cache_key`. A result is kept at
`<dataset>/series/<key>.json` where the key hashes the dataset content hash, its assay
configuration (C2), the series version, the minimum size and, for a table, the core and assay
shown; any change is a new result. Predictions are not in the kept file: they are joined at each
request. A residual is shown only when C5 allows it (same target, transform and units, an exact
measurement); otherwise the prediction is shown on its own with the reason. Classification sets
show the predicted class and each class's probability.

What the panel does and does not say:

- Acyclic molecules are the **empty-scaffold group**, labelled "no ring scaffold", counted like
  any group, and never decomposed. Scaffolds with fewer compounds than the minimum are gathered
  into "other small groups", marked "not a chemical series", with counts only.
- Statistics are over activity-comparable members: exact measurements in one assay, one value per
  compound (replicates take their median), each naming n. Bounds and missing values are counted
  beside, never averaged. "Spread" is the interquartile range and the legend says so. An
  undeclared assay shows counts and the declaration prompt; classification shows class counts and
  the majority class; no target shows size and scaffold only.
- "Best compound" appears only when a direction is recorded. The resolution has no direction
  field; the one direction it fixes is the `pki` transform (higher is more potent), so only that
  case has a best compound and every other says so.
- Table cells are shaded by a single-hue sequential ramp (measurement; legend with units and
  range) or by the Okabe-Ito palette with the class name always written (classification); a bound
  is shown as a bound and not shaded; no target means no shading.

Bounds: at most 200 series are listed (the rest are counted under `omitted`), at most 300
compounds of one series are decomposed (the table says "only the first N of M"), and at most 600
distinct substituents are drawn (the rest are text). `npm`-less browser check:
`node tests/e2e/series_smoke.mjs` (needs `npm install`, `CHROME_BIN`).

## Preparing structures

`Prepare` is backed by [quickprep](quickprep.md), the package beside this one
for QuickPrep-style structure preparation (gemmi, PDBFixer, PDB2PQR + PROPKA,
OpenMM); its page covers what it does and how. It needs OpenMM, which the
server does not, so the server runs it as a command, `python -m quickprep`, in
its own interpreter or the one `QUICKPREP_PYTHON` names, and prints the
version it found at startup.

In the GUI, **Prepare** under **Receptor** runs it on the current selection —
a whole structure or any part of one. The result is added as a new structure,
`<id>-prep`, in the original's frame; the original is hidden rather than
removed, so its eye brings it back for comparison. Selecting the prepared
structure shows the summary line of what changed under the button; **Full
report** has the rest.
Missing chain ends are left off (quickprep's default).
Hydrogens are hidden in the 3D view.

## Layout

```
serve.py                     entry point (start.sh looks for it): runs proteinviewer.server
proteinviewer/               the server: Python standard library only
  errors.py  validate.py       what can go wrong, and checking request values
  config.py                    every setting and environment variable, in one place
  process.py                   subprocess plumbing shared by the tool adapters
  pocketbench.py               adapter: detection and superposition (pocketbench/)
  ligandbench.py               adapter: ligand datasets, read with RDKit (ligandbench/)
  prep.py  generation.py       adapters: quickprep and NEAT-POCKET
  buffer.py                    structures held on disk, per-structure locks, LRU eviction
  project.py  pockets.py       a session's artifacts on disk, and pocket results as files
  dataset.py  rowquery.py      ligand datasets on disk, and sorting/filtering/paging their rows
  experiments.py               the experiment registry: SQLite metadata plus artifacts on disk
  predictions.py               jobs that apply a registered model to a whole dataset
  schemas.py  service.py       parsed requests, and the use cases over them
  web.py                       HTTP: routing, status codes, the cross-site checks
  server.py                    composition root: picks the tools, wires, serves, cleans up
  app/                         the pages: no build step, no install; shipped as package data
    index.html                   the viewer, at /
    ligands.html                 the ligand datasets, at /ligands and /ligands/<id>
    css/tokens.css  css/app.css  theme colours, then components and layout
    js/main.js  js/ligands.js    boot of each page: registers the views, binds the features, probes the server
    js/core/                     state store, API client, RCSB fetch, files in and out,
                                   colours, DOM helpers
    js/model/                    pure: tree building, cutting a selection out of its file,
                                   scope, reading a structure file, the session snapshot,
                                   a ligand dataset's dialog and queries, safe SVG
    js/scene.js                  the 3D stage (3Dmol), drawn in keyed layers
    js/features/                 one module per panel (registry.js: the experiment registry): its view, its controls, its actions
tests/                       the server's tests; tests/js via npm test; tests/e2e walkthrough
```

### How the pieces fit

**Server.** Each layer imports only from the ones below it, and
`tests/test_architecture.py` fails the build when one does not: the adapters
know their tool and nothing of HTTP; the stores (`buffer`, `project`) know the
filesystem and neither of those; `service.py` holds the use cases and sees
tools only through small protocols; `web.py` turns requests into calls on the
service and errors into statuses; `server.py` is the one place that names
concrete tools.

The server holds no science of its own. Reading structures, the pocket model,
the detectors and superposition are [pocketbench](pocketbench.md); reading
ligand datasets is [ligandbench](ligandbench.md); preparation is
[quickprep](quickprep.md); generation is NEAT-POCKET. Each is run as a
command and never imported (pocketbench, ligandbench and quickprep ship beside
the server in drughunter, NEAT-POCKET has an environment of its own), so the server never
parses a structure: it
buffers text, passes it on, and keeps what comes back. What used to be the
domain layer here left as pocketbench, as quickprep had before it.

Requests on different structures run in parallel. Each buffered structure has
one lock per kind of work, so two pocket runs on the same structure take turns
(they share its scratch directory) while a preparation on it does not wait.
Each generation job runs in its own directory with its own copy of the
structure, so evicting a structure cannot pull files out from under a job, and
only the last 32 finished jobs are kept. Training jobs (`training.py`) run through the
ligandbench adapter the same way, with a bounded queue and pinning (see [Training](#training)).

**Page.** All state lives in one object (`js/core/state.js`). A feature's action
changes it and calls `commit()`, and every view re-renders from it in a fixed
order, so no action decides what else needs repainting. Views skip DOM work
when their markup has not changed, which keeps keyboard focus where it was; the
molecule table rebuilds only when its rows change, and the 3D scene touches
only the layers whose inputs changed.

### Adding a pocket detector

Detectors live in pocketbench: subclass `PocketDetector` in
`pocketbench/detectors/<tool>.py` and add it to `default_detectors` (its README
says what to give it). `pocketbench detectors --json` then lists it with its
options, and the server passes both on, so status, option checking, caching and
the API need no change here. In the page, add an `<option>` to the detector
menu and, if it reports new numbers, show them in `js/features/pockets.js`.

### Tests

```sh
python3 -m unittest discover -s tests -t .   # server: about a second, no tools needed
npm test                                     # the page's pure modules, Node 18+
npm install && npm run e2e -- http://127.0.0.1:8000 /tmp/pv-ui --slow   # the whole UI
npm run e2e:predict                          # a registered model on a dataset, real backend
npm run e2e:registry                         # train -> register -> inspect -> rename -> delete, real backend
npm run e2e:dataset                          # upload -> inspect -> summarise -> sort/filter a ligand CSV; starts its own server
```

The server tests use fake tools, so they pass with nothing installed; real
fpocket and lacuna are exercised in pocketbench's own tests. The end-to-end walkthrough drives a
real browser through every panel and writes what each one said, plus a
screenshot of the stage, at every step. Run it against the old and the new
server and diff the two to check that a refactor kept behaviour.

## Similarity: fingerprints, neighbours, threshold pairs

One server-side service owns pairwise similarity (`proteinviewer/similarity.py`; the science is
`ligandbench fingerprints | neighbours | pairs`, see [ligandbench.md](ligandbench.md#similarity)).
Every result is named by the dataset's content hash, its assay configuration, the fingerprint
settings and the versions of ligandbench, RDKit and the service, and kept beside the dataset
(`ready/<dataset>/similarity/<key>/`). Jobs run as cancellable child processes (at most 2 at once, 8
waiting; an identical request joins the job already running).

| Route | Does |
| --- | --- |
| `GET /api/dataset/similarity?id=` | What is prepared (`fingerprints.state`: `ready`, `absent`, `unavailable`), the assay configuration, the dataset's jobs and the limits. |
| `POST /api/dataset/similarity/prepare` `{dataset_id}` | Prepare the fingerprints: the kept summary (`state: "done"`, `cache: "hit"`) or a job. Independent of any pairwise job and not bounded by the pairwise size limit. |
| `POST /api/dataset/similarity/neighbours` `{dataset_id, row_id \| row_ids, k}` | Each row's own ranked top-k (default 10, at most 100; at most 50 rows per request). Needs the fingerprints (409 otherwise). |
| `POST /api/dataset/similarity/pairs` `{dataset_id, threshold, max_results}` | Every pair with similarity >= threshold: the kept answer (`cache: "hit"`, `result`) or a job. A different threshold is a different request. |
| `GET /api/dataset/similarity/job?id=` | The job's progress; a finished pairs job carries its `result`. |
| `POST /api/dataset/similarity/cancel` `{id}` | Stop a queued or running job; nothing is kept. |
| `POST /api/dataset/similarity/molecule` `{dataset_id, row_id, k}` | One row's neighbours joined to the dataset's rows: for each structure its source rows (`members`: target, qualifier, `state` exact / censored / missing / none, `comparable`, and `why` when not), its drawing and label, and the kept predictions with their residual or the reason there is none. Needs the fingerprints (409 otherwise). Used by "Similar molecules". |

### Similar molecules (molecule detail)

`proteinviewer/neighbourhood.py` (pure) builds the `molecule` answer; the page is
`app/js/features/similar.js` with its tested wording in `app/js/model/similar.js`. Selecting a
ligand starts the dataset's fingerprint job if none is kept (a computing state with Cancel), then
asks for ten neighbours. Rules, from the contracts in [sar-contracts.md](sar-contracts.md):

- Every neighbour with a valid structure is listed, whatever its target state (C1). Neighbours
  below a Tanimoto of `DISPLAY_THRESHOLD` (0.30) are not listed; if none reaches it the
  unconditional nearest is shown alone, labelled; with no other structure the empty state says so.
- A measurement is `comparable` only if it is exact and in the molecule's own assay (C2): with the
  assay `undeclared` none is, with `single` every exact one is, with a column it needs the same
  non-blank value as the molecule. The summary (n, mean, SD, range; or class counts and majority)
  counts only those, several rows of one structure once (their median), and names the assay and
  every exclusion; undeclared replaces it with the declaration prompt.
- A prediction is shown under the model's own output label. Its residual is given only under C5
  (`export.residual_unavailable` plus an exact measurement and a successful prediction); otherwise
  it says "unavailable" and why. Classification shows the class and per-class probabilities.
- A neighbour is opened by its row id (an ordinary rows request with a `row_id` filter), so it
  opens whatever page and filter the table shows. The arrow keys step through the current page;
  from a neighbour that is not on it they do nothing.

The assay configuration of a dataset is read in one place, `proteinviewer.assay.assay_configuration(meta)`
(`ViewerService.dataset_assay(dataset_id)` for a dataset id): `{kind: "column" | "single" |
"undeclared", column, n_blank}`. A dataset resolved before assays existed has no entry in its
`dataset.json` and reads as `undeclared`; nothing rewrites it.

## Activity cliffs

`proteinviewer/cliffs.py` serves the cliff list and one pair's comparison; the definition and the chemistry are
`ligandbench` ([ligandbench.md](ligandbench.md#activity-cliffs)), run as commands. The list is made from the
similarity service's threshold-pair query, asked for the minimum similarity (so a cliff outside both molecules'
top-k lists is not lost), and handed to `ligandbench cliffs`; every result carries `identity` (dataset hash,
assay configuration, versions, the fingerprint and pair keys). Asking again is cheap: the pair query is cached.

| Route | Does |
| --- | --- |
| `POST /api/dataset/cliffs` `{dataset_id, min_similarity?, min_delta?, limit?}` | `state: "done"` with `result`, or `preparing` / `searching` with the similarity `job` (ask again), or `error`. A refusal (`no_target`, `assay_undeclared`, `needs_threshold`) is a `done` result with `status` and `reason` and starts no query. Lowering `min_similarity` is a new pair query. |
| `POST /api/dataset/cliffs/compare` `{dataset_id, row_a, row_b, timeout?}` | Start the common-substructure comparison of two rows (a cancellable job; at most 2 at once; the same pair joins the running job; a finished `complete` or `none` answer is kept, `cache: "hit"`). `timeout` is RDKit's, default 5 s, at most 60. |
| `GET /api/dataset/cliffs/compare?id=` | The job's progress; a finished one carries `result` (`status`: `complete`, `partial`, `none`, or `no_highlight`). |
| `POST /api/dataset/cliffs/compare/cancel` `{id}` | Kill the job's process group. |
| `GET /api/dataset/cliffs/models?dataset_id=&row_a=&row_b=` | Each kept model's predictions for the pair beside the measurements (contract C5). |

A comparison that RDKit's timeout stops returns its best result so far as `partial`. One that does not stop at
all is killed after `timeout` plus 10 s and answers `no_highlight` with the undecorated drawings. The model
overlay compares a prediction with the pair's measurements only if the model's target, units and transform
match, the measurements are exact and both predictions succeeded; then `misses` is true when the predicted
difference is less than half the measured one or has the wrong sign. The wording is agreement with the data,
not performance. The model's registry record keeps only the hash of its training dataset, not its structure
keys, so `training_data` says it cannot be stated (it never says "held out"); a record that gains
`training_structure_keys` is matched by canonical structure.

## Chemical-space map

`proteinviewer/space.py` keeps two separate answers beside the prepared fingerprints
(`similarity/<fingerprint key>/space/`): the **layout** (`layout-<key>.json`: ligandbench's PCA, see
[ligandbench.md](ligandbench.md#chemical-space-layout)) and, apart from it, the **colours**
(`colour-<key>.json`). The layout key is a hash of the fingerprint key (dataset hash, assay
configuration, fingerprint settings and versions), the seed, the fit bound and the layout's own
versions; the colour key adds the layout, the mode and, for a prediction or residual, the prediction
set (its key names the experiment and model checksum), its creation time and the model's target. A
colouring carries its own scale and legend data, so switching model never reuses another model's
colours or residual range. The map needs only the prepared fingerprints (409 until they are), not a
pairwise job, so it works above the pairwise size limit.

| Route | Answer |
| --- | --- |
| `POST /api/dataset/space` `{dataset_id, seed?, max_fit?}` | The layout (kept; `cache: "hit"` or `"miss"`): `status` `ok` or `degenerate` (with `message`), `x`/`y`/`row_id`/`row_ids`, `variance_explained`, `n_fitted`, `n_projected`, `sampled`, `seed`, `fitted_row_ids`. `max_fit` may lower the declared bound, never raise it. |
| `POST /api/dataset/space/colour` `{dataset_id, layout, mode, prediction_set?}` | `mode` is `target`, `prediction` or `residual` (the last two name a set kept for the dataset). `state` is one letter per point (`v` value, `c` censored bound, `m` missing, `x` not comparable), `value`, `notes`, `scale` (`min`, `max`, `diverging`) computed from exact values only, `classes` for a classification, `n_points`, `caveat`. `available: false` with a `reason` for no target or a residual that is not comparable (C5). |
| `POST /api/dataset/space/match` `{dataset_id, layout, filters}` | Which points hold a row the grid's filter keeps (`matched` point indices, or `all`); the page dims the rest and removes none. |

Replicates of one structure are one point (C3): their exact values are aggregated to the median only
within one declared assay; otherwise the point is `x`, not comparable, and says why. A bound never
enters the scale. The page (`features/space.js`, logic in `model/space.js`) opens closed, so nothing
is prepared for a map nobody looks at. Hover draws the structure and lists every molecule at an
overlapping position; a click, or Enter on the keyboard-focused point (arrow keys), opens the row the
grid's own card opens (a structure of several rows opens its lowest row id). The palettes are
viridis (continuous), blue-white-orange (residual) and Okabe-Ito (classes). The browser check is
`npm run e2e:space`.
