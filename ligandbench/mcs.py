"""The atoms two structures share and the atoms that differ, by maximum common substructure.

Run on demand for one selected pair, never for a list: RDKit's ``rdFMCS`` can take
exponential time on large or highly symmetric molecules, so every call is bounded.

* **Fixed settings**, recorded with every answer (:data:`SETTINGS`) and part of its cache key.
* **A timeout** (``timeout`` seconds, default 5, whole seconds as RDKit counts them). When it
  expires RDKit returns the best common substructure found so far; the answer is then
  ``status: "partial"`` and says so. With nothing found it is ``"none"``.
* **Deterministic correspondence.** The molecules are read from the canonical SMILES they are
  stored as, the lower row id first, so atom indices are those of that string. The common
  substructure's matches in each molecule are listed with ``uniquify=False`` and the
  lexicographically smallest index tuple is taken, so the same two strings always give the same
  atom pairs, whatever the platform's hash order.
* **Cancellation** is the caller's: this runs as a child process in a group of its own and is
  killed on request (see ``proteinviewer/cliffs.py``).

``MCS_VERSION`` is part of every cache key; bump it when an answer would differ.
"""

from __future__ import annotations

import math
import time

from rdkit import Chem
from rdkit.Chem import rdDepictor, rdFMCS
from rdkit.Chem.Draw import rdMolDraw2D

from .depict import _clean
from .errors import BadInput

__all__ = ["MCS_VERSION", "SETTINGS", "DEFAULT_TIMEOUT", "MAX_TIMEOUT", "compare", "plain"]

MCS_VERSION = "1"
DEFAULT_TIMEOUT = 5.0
MAX_TIMEOUT = 60.0

#: How atoms and bonds match, fixed so the same pair always gives the same answer.
SETTINGS = {
    "algorithm": "rdFMCS.FindMCS",
    "atom_compare": "elements",
    "bond_compare": "order",
    "ring_matches_ring_only": True,
    "complete_rings_only": True,
    "match_valences": False,
    "match_chiral_tag": False,
    "maximize_bonds": True,
    "correspondence": "lexicographically smallest index tuple of each molecule's matches",
}

#: Highlight colour of an atom that is not in the common substructure.
DIFF_COLOUR = (0.9, 0.38, 0.0)
MAX_MATCHES = 2000


def _mol(smiles: str):
    mol = Chem.MolFromSmiles(smiles)
    if mol is None or mol.GetNumAtoms() == 0:
        raise BadInput("the structure %r does not parse" % smiles)
    return mol


def _draw(mol, atoms: list[int], bonds: list[int], width: int, height: int) -> str:
    try:
        mol = Chem.Mol(mol)
        rdDepictor.Compute2DCoords(mol)
        d = rdMolDraw2D.MolDraw2DSVG(width, height)
        opts = d.drawOptions()
        opts.setBackgroundColour((1, 1, 1, 0))
        opts.bondLineWidth = 1
        d.DrawMolecule(
            mol,
            highlightAtoms=atoms,
            highlightAtomColors={i: DIFF_COLOUR for i in atoms},
            highlightBonds=bonds,
            highlightBondColors={i: DIFF_COLOUR for i in bonds},
        )
        d.FinishDrawing()
        return _clean(d.GetDrawingText())
    except Exception:
        return ""


def plain(smiles_a: str, smiles_b: str, width: int = 320, height: int = 240) -> dict:
    """The two structures drawn with nothing highlighted: what a pair shows when no common
    substructure is known.
    """
    a, b = _mol(smiles_a), _mol(smiles_b)
    return {"svg_a": _draw(a, [], [], width, height), "svg_b": _draw(b, [], [], width, height)}


def _parameters(timeout: int):
    p = rdFMCS.MCSParameters()
    p.Timeout = timeout
    p.AtomTyper = rdFMCS.AtomCompare.CompareElements
    p.BondTyper = rdFMCS.BondCompare.CompareOrder
    p.BondCompareParameters.RingMatchesRingOnly = SETTINGS["ring_matches_ring_only"]
    p.BondCompareParameters.CompleteRingsOnly = SETTINGS["complete_rings_only"]
    p.AtomCompareParameters.MatchValences = SETTINGS["match_valences"]
    p.AtomCompareParameters.MatchChiralTag = SETTINGS["match_chiral_tag"]
    p.MaximizeBonds = SETTINGS["maximize_bonds"]
    return p


def _match(query, mol) -> tuple[int, ...]:
    found = mol.GetSubstructMatches(query, uniquify=False, maxMatches=MAX_MATCHES)
    return min(found) if found else ()


def _outside_bonds(mol, inside: set[int]) -> list[int]:
    return [
        x.GetIdx()
        for x in mol.GetBonds()
        if x.GetBeginAtomIdx() not in inside or x.GetEndAtomIdx() not in inside
    ]


def compare(
    smiles_a: str,
    smiles_b: str,
    timeout: float = DEFAULT_TIMEOUT,
    width: int = 320,
    height: int = 240,
) -> dict:
    """The common substructure of two structures and both drawn with the atoms outside it
    highlighted. ``a`` is the first argument; atom indices are those of its SMILES.
    """
    if (
        isinstance(timeout, bool)
        or not isinstance(timeout, (int, float))
        or not 0 < timeout <= MAX_TIMEOUT
    ):
        raise BadInput("the timeout must be more than 0 and at most %g seconds" % MAX_TIMEOUT)
    seconds = max(1, math.ceil(timeout))
    a, b = _mol(smiles_a), _mol(smiles_b)
    started = time.monotonic()
    res = rdFMCS.FindMCS([a, b], _parameters(seconds))
    elapsed = time.monotonic() - started
    query = Chem.MolFromSmarts(res.smartsString) if res.numAtoms else None
    ma = _match(query, a) if query is not None else ()
    mb = _match(query, b) if query is not None else ()
    if len(ma) != res.numAtoms or len(mb) != res.numAtoms:
        ma = mb = ()  # the substructure is not found back: show nothing rather than guess
    status = "none" if not ma else ("partial" if res.canceled else "complete")
    sa, sb = set(ma), set(mb)
    diff_a = [i for i in range(a.GetNumAtoms()) if i not in sa]
    diff_b = [i for i in range(b.GetNumAtoms()) if i not in sb]
    lit = status != "none"
    return {
        "status": status,
        "settings": dict(SETTINGS, timeout_s=seconds),
        "version": MCS_VERSION,
        "elapsed_s": round(elapsed, 2),
        "timed_out": bool(res.canceled),
        "mcs": {
            "smarts": res.smartsString if lit else "",
            "n_atoms": len(ma),
            "n_bonds": res.numBonds if lit else 0,
        },
        "a": {"smiles": smiles_a, "n_atoms": a.GetNumAtoms(), "differing": diff_a},
        "b": {"smiles": smiles_b, "n_atoms": b.GetNumAtoms(), "differing": diff_b},
        "correspondence": [[i, j] for i, j in zip(ma, mb)],
        "svg_a": _draw(
            a, diff_a if lit else [], _outside_bonds(a, sa) if lit else [], width, height
        ),
        "svg_b": _draw(
            b, diff_b if lit else [], _outside_bonds(b, sb) if lit else [], width, height
        ),
    }
