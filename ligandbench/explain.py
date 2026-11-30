"""Model attributions for one molecule: what the registered model used, per feature,
per atom and per fragment.

These are *model attributions*, not mechanism and not an SAR claim.

Feature terms are XGBoost's native exact tree contributions
(``pred_contribs=True, approx_contribs=False``: path-dependent TreeSHAP). They are
in the model's raw margin, and base + sum(feature terms) is that margin. The margin
is regression units, binary log odds of the positive class, or one score per class
(multiclass); the link (identity / sigmoid / softmax) is applied to the whole margin
and never to a single term.

Fingerprint bits become atoms by a visualisation convention, not a unique chemical
explanation: a present bit's value is split equally among its recorded
(center, radius) occurrences, and each share equally among that environment's atoms
(radius 0: the center). The split conserves the bit's value. A bit set by more than
one environment is marked ``repeated`` (same environment structure) or ``collision``
(different structures hashed together). An absent bit can have a nonzero value and
no environment here; it goes to ``absent`` and is never dropped or given atoms.
Descriptor terms stay whole-molecule terms.

The identity, for each explained class::

    base + sum(atoms) + sum(descriptors) + sum(absent) == raw_margin   (within TOLERANCE)
    link(raw_margin) == prediction
"""

from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np
from rdkit import Chem
from rdkit.Chem import rdFingerprintGenerator as _fpgen
from rdkit.Chem.Scaffolds import MurckoScaffold

from .chem import canonical_smiles
from .depict import DIVERGING, depict_attribution
from .errors import BadInput, Internal
from .features import (
    _FINGERPRINT,
    DESCRIPTOR_NAMES,
    FEATURISER_VERSION,
    N_BITS,
    N_FEATURES,
    Featuriser,
)
from .scaffold import SCAFFOLD_POLICY, murcko_scaffold

__all__ = [
    "EXPLAIN_VERSION",
    "TOLERANCE",
    "tolerance_for",
    "Explanation",
    "explain",
    "fragment_partition",
    "scaffold_status",
]

# Part of every cache key (with the model checksum and the featuriser version):
# bump it when the same model and molecule would be explained differently.
EXPLAIN_VERSION = "xgb-treeshap-exact-v1"

# Tolerance for the identity above. XGBoost sums contributions in float32, so the error grows
# with the size of the margin: TOLERANCE is absolute up to |margin| = 1 and relative beyond it
# (see ``tolerance_for``), so a target on a large scale is not refused for rounding.
TOLERANCE = 1e-4


def tolerance_for(margin: float) -> float:
    return TOLERANCE * max(1.0, abs(float(margin)))


_PROP = "_lb_orig_idx"


class ExplainError(BadInput):
    """The molecule cannot be explained: its structure does not featurise."""


class ExplainInvariant(Internal):
    """A consistency check failed on a fine input: a fault here, not a bad request."""


def _bit_environments(mol) -> dict:
    """``{bit: [(center, radius), ...]}`` for the bits of the exact Morgan fingerprint."""
    generator = _fpgen.GetMorganGenerator(
        radius=_FINGERPRINT["radius"],
        fpSize=_FINGERPRINT["fpSize"],
        includeChirality=_FINGERPRINT["includeChirality"],
        countSimulation=_FINGERPRINT["countSimulation"],
        useBondTypes=_FINGERPRINT["useBondTypes"],
        onlyNonzeroInvariants=_FINGERPRINT["onlyNonzeroInvariants"],
        includeRingMembership=_FINGERPRINT["includeRingMembership"],
        includeRedundantEnvironments=_FINGERPRINT["includeRedundantEnvironments"],
    )
    output = _fpgen.AdditionalOutput()
    output.AllocateBitInfoMap()
    generator.GetFingerprintAsNumPy(mol, additionalOutput=output)
    return {int(b): [(int(c), int(r)) for c, r in occ] for b, occ in output.GetBitInfoMap().items()}


def _environment(mol, center: int, radius: int) -> tuple[list[int], str]:
    """The atoms of the environment and a structure signature (its SMILES fragment)."""
    if radius == 0:
        atoms = [center]
        bonds: list[int] = []
    else:
        bonds = list(Chem.FindAtomEnvironmentOfRadiusN(mol, radius, center))
        if not bonds:
            raise ExplainInvariant(
                "atom %d has no environment of radius %d although a bit records one"
                % (center, radius)
            )
        found = {center}
        for b in bonds:
            bond = mol.GetBondWithIdx(b)
            found.update((bond.GetBeginAtomIdx(), bond.GetEndAtomIdx()))
        atoms = sorted(found)
    # Not rooted: RDKit refuses a root in a molecule with several components (a salt).
    signature = Chem.MolFragmentToSmiles(mol, atomsToUse=atoms, bondsToUse=bonds or None)
    return atoms, signature


def _allocate(mol, bit_values: dict, vector: np.ndarray, environments: dict):
    """Split the value of every present bit among atoms.

    Returns ``(atom_terms, bit_records, absent)``; ``atom_terms[i]`` is atom ``i``'s
    sum; ``absent`` lists the nonzero terms of bits that are 0 in this molecule.
    """
    atom_terms = [0.0] * mol.GetNumAtoms()
    bits = []
    absent = []
    for bit in sorted(bit_values):
        value = bit_values[bit]
        if vector[bit] == 0:
            absent.append({"bit": bit, "value": value})
            continue
        occurrences = environments.get(bit)
        if not occurrences:
            raise ExplainInvariant(
                "bit %d is set but the fingerprint recorded no environment for it" % bit
            )
        envs = [(c, r) + _environment(mol, c, r) for c, r in occurrences]
        share = value / len(envs)
        for _, _, atoms, _ in envs:
            for a in atoms:
                atom_terms[a] += share / len(atoms)
        signatures = {s for _, _, _, s in envs}
        flags = []
        if len(envs) > 1:
            flags.append("collision" if len(signatures) > 1 else "repeated")
        bits.append(
            {
                "bit": bit,
                "value": value,
                "flags": flags,
                "occurrences": [
                    {"center": c, "radius": r, "atoms": atoms} for c, r, atoms, _ in envs
                ],
            }
        )
    return atom_terms, bits, absent


# -- fragments --------------------------------------------------------------------------


def _components(mol, atoms: Sequence[int]) -> list[list[int]]:
    """Connected components of ``atoms`` using only bonds between them, each sorted, in
    order of their smallest atom id.
    """
    remaining = set(atoms)
    out = []
    for start in sorted(remaining):
        if start not in remaining:
            continue
        stack, comp = [start], []
        remaining.discard(start)
        while stack:
            a = stack.pop()
            comp.append(a)
            for n in mol.GetAtomWithIdx(a).GetNeighbors():
                i = n.GetIdx()
                if i in remaining:
                    remaining.discard(i)
                    stack.append(i)
        out.append(sorted(comp))
    return out


def fragment_partition(mol) -> dict:
    """The disjoint Murcko scaffold / sidechain partition of ``mol`` (original atom ids).

    The scaffold atoms are found by tagging every atom with its id before RDKit strips
    the sidechains, so no substructure embedding is chosen and none can be ambiguous.
    The scaffold is one fragment even if it is several pieces; the sidechains are the
    connected components of the other atoms. An empty scaffold gives the connected
    components of the whole molecule.
    """
    tagged = Chem.Mol(mol)
    for atom in tagged.GetAtoms():
        atom.SetIntProp(_PROP, atom.GetIdx())
    try:
        core = MurckoScaffold.GetScaffoldForMol(tagged)
        scaffold_atoms = sorted(a.GetIntProp(_PROP) for a in core.GetAtoms())
    except Exception as exc:  # RDKit can fail on a molecule it parsed
        raise ExplainInvariant("RDKit has no scaffold for this molecule: %s" % exc) from None
    everything = list(range(mol.GetNumAtoms()))
    fragments = []
    if scaffold_atoms:
        fragments.append({"kind": "scaffold", "atoms": scaffold_atoms})
        rest = sorted(set(everything) - set(scaffold_atoms))
        fragments += [{"kind": "sidechain", "atoms": c} for c in _components(mol, rest)]
        policy = "murcko-tagged-atoms"
    else:
        fragments = [{"kind": "component", "atoms": c} for c in _components(mol, everything)]
        policy = "no-scaffold-connected-components"
    for i, f in enumerate(fragments):
        f["id"] = i
        f["smiles"] = Chem.MolFragmentToSmiles(mol, atomsToUse=f["atoms"])
    covered = sorted(a for f in fragments for a in f["atoms"])
    if covered != everything:  # an invariant, not an input
        raise ExplainInvariant("the fragments are not a disjoint, complete partition of the atoms")
    return {
        "scheme": "murcko-scaffold-vs-sidechains",
        "embedding_policy": policy,
        "scaffold_policy": SCAFFOLD_POLICY,
        "scaffold_atoms": scaffold_atoms,
        "fragments": fragments,
    }


def scaffold_status(smiles: str, training: dict | None) -> dict:
    """Whether ``smiles``'s scaffold is in the stored training scaffold set. A match is
    not an applicability domain and says nothing about reliability.
    """
    scaffold = murcko_scaffold(smiles)
    note = (
        "Scaffold membership is not a validated applicability domain and does not imply "
        "the prediction is reliable."
    )
    if not training or not isinstance(training.get("scaffolds"), list):
        return {
            "scaffold": scaffold,
            "in_training": None,
            "note": note,
            "message": "no training scaffold set is stored for this model",
        }
    if training.get("scaffold_policy") != SCAFFOLD_POLICY:
        return {
            "scaffold": scaffold,
            "in_training": None,
            "note": note,
            "message": "the stored scaffolds use another scaffold policy",
        }
    present = scaffold in set(training["scaffolds"])
    return {
        "scaffold": scaffold,
        "in_training": present,
        "message": None if present else "scaffold not represented in training",
        "note": note,
    }


# -- margins and links ------------------------------------------------------------------


def _feature_name(i: int) -> str:
    return "morgan_%04d" % i if i < N_BITS else DESCRIPTOR_NAMES[i - N_BITS]


def _link(kind: str, margins: np.ndarray):
    if kind == "regression":
        return float(margins[0])
    if kind == "binary":
        return float(1.0 / (1.0 + math.exp(-float(margins[0]))))
    shifted = margins - np.max(margins)
    exp = np.exp(shifted)
    return (exp / exp.sum()).astype(np.float64)


class Explanation(dict):
    """The explanation as a plain, JSON-serialisable dict."""


def explain(model, smiles: str, *, training_scaffolds: dict | None = None) -> Explanation:
    """Explain ``model``'s prediction for one molecule, for every class when classifying.

    ``ExplainError`` (a ``BadInput``) for a structure that does not featurise;
    ``ExplainInvariant`` (``Internal``) for a missing environment for a present bit, or an
    accounting identity that fails: those are faults, not bad requests.
    """
    from .train import require_xgboost

    lib = require_xgboost()
    identity, why = canonical_smiles(smiles if isinstance(smiles, str) else "")
    if identity is None:
        raise ExplainError("cannot explain %r: %s" % (str(smiles)[:60], why))
    # Atom ids are those of the canonical identity, so every equivalent SMILES gives the
    # same ids, the same cached values and the same depiction.
    mol = Chem.MolFromSmiles(identity)
    result = Featuriser.from_schema(model.features["feature_schema"]).featurise([(0, identity)])
    if not result.row_ids:
        raise ExplainError("cannot explain %r: %s" % (identity[:60], result.failures[0]["reason"]))
    vector = result.matrix[0]
    target = model.target
    matrix = lib.DMatrix(result.matrix, nthread=1)
    contribs = np.asarray(
        model.booster.predict(matrix, pred_contribs=True, approx_contribs=False), dtype=np.float64
    )
    margin = np.asarray(model.booster.predict(matrix, output_margin=True), dtype=np.float64)
    if target.kind == "multiclass":
        per_class = contribs[0]  # [K, F+1]
        margins = margin[0]
    else:
        per_class = contribs[0][None, :]
        margins = margin.reshape(-1)[:1]
    if per_class.shape[-1] != N_FEATURES + 1:
        raise ExplainInvariant(
            "the model has %d features, not %d" % (per_class.shape[-1] - 1, N_FEATURES)
        )

    environments = _bit_environments(mol)
    if {b for b in range(N_BITS) if vector[b] != 0} != set(environments):
        raise ExplainInvariant(
            "the fingerprint's bit environments disagree with the feature vector"
        )
    partition = fragment_partition(mol)
    prediction = _link(target.kind, margins)

    labels = list(target.classes) if target.kind == "multiclass" else [None]
    classes = []
    for k, label in enumerate(labels):
        row = per_class[k]
        bit_values = {b: float(row[b]) for b in range(N_BITS) if row[b] != 0.0}
        atoms, bits, absent = _allocate(mol, bit_values, vector, environments)
        descriptors = [
            {"name": n, "value": float(vector[N_BITS + i]), "contribution": float(row[N_BITS + i])}
            for i, n in enumerate(DESCRIPTOR_NAMES)
        ]
        base = float(row[N_FEATURES])
        atom_total = float(sum(atoms))
        descriptor_total = float(sum(d["contribution"] for d in descriptors))
        absent_total = float(sum(a["value"] for a in absent))
        raw_feature_terms = [
            {
                "index": int(i),
                "name": ("morgan_%04d" % i) if i < N_BITS else DESCRIPTOR_NAMES[i - N_BITS],
                "contribution": float(row[i]),
            }
            for i in np.flatnonzero(row[:N_FEATURES])
        ]
        total = base + atom_total + descriptor_total + absent_total
        raw_total = base + float(sum(t["contribution"] for t in raw_feature_terms))
        tol = tolerance_for(margins[k])
        if abs(total - margins[k]) > tol or abs(raw_total - margins[k]) > tol:
            raise ExplainInvariant(
                "the contributions do not sum to the model margin (%r vs %r)"
                % (total, float(margins[k]))
            )
        fragments = [
            {**f, "total": float(sum(atoms[a] for a in f["atoms"]))} for f in partition["fragments"]
        ]
        if abs(sum(f["total"] for f in fragments) - atom_total) > tol:
            raise ExplainInvariant("the fragment totals do not sum to the atom total")
        max_abs = max([abs(v) for v in atoms] + [1e-12])
        classes.append(
            {
                "class": label,
                "svg": depict_attribution(mol, atoms, max_abs),
                "atom_scale": {
                    "max_abs": max_abs,
                    "midpoint": 0.0,
                    "colors": dict(DIVERGING),
                },
                "base": base,
                "raw_margin": float(margins[k]),
                "tolerance": tol,
                "atoms": [{"atom": i, "contribution": v} for i, v in enumerate(atoms)],
                "atom_total": atom_total,
                "fragments": fragments,
                "descriptors": descriptors,
                "descriptor_total": descriptor_total,
                "absent": {"total": absent_total, "terms": absent},
                "bits": bits,
                "raw_feature_terms": raw_feature_terms,
            }
        )

    if target.kind == "regression":
        scale = {
            "output_scale": "regression value",
            "units": model.features["target"].get("units"),
            "link": "identity",
        }
        shown: object = prediction
    elif target.kind == "binary":
        scale = {
            "output_scale": "log odds",
            "units": "log odds of %s" % target.positive_class,
            "link": "sigmoid",
            "positive_class": target.positive_class,
        }
        classes[0]["class"] = target.positive_class
        shown = {"probability": prediction, "class": target.positive_class}
    else:
        scale = {
            "output_scale": "class scores (margins)",
            "units": "log-sum-exp scale",
            "link": "softmax",
        }
        shown = {"probabilities": {c: float(p) for c, p in zip(target.classes, prediction)}}
    return Explanation(
        {
            "version": EXPLAIN_VERSION,
            "featuriser": FEATURISER_VERSION,
            "explainer": {
                "name": "xgboost pred_contribs",
                "xgboost": lib.__version__,
                "approx_contribs": False,
                "semantics": "path-dependent tree SHAP, exact; contributions sum to the raw margin",
            },
            "smiles": identity,
            "n_atoms": mol.GetNumAtoms(),
            "kind": target.kind,
            **scale,
            "prediction": shown,
            "tolerance": max(c["tolerance"] for c in classes),  # per class: see each class
            "tolerance_rule": "absolute up to |margin| = 1, relative to |margin| beyond",
            "fragment_scheme": {k: v for k, v in partition.items() if k != "fragments"},
            "classes": classes,
            "scaffold": scaffold_status(identity, training_scaffolds),
            "bit_allocation": (
                "A present bit's value is split equally among its (center, radius) "
                "occurrences, then among each environment's atoms. This is a visualisation "
                "convention, not a unique chemical explanation."
            ),
            "disclaimer": ("These are model attributions, not a mechanism or an SAR claim."),
        }
    )
