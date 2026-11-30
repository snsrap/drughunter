"""2D depictions, as inline SVG.

Black is swapped for ``currentColor`` so a drawing follows the page's text
colour and stays legible in both themes; heteroatom colours are left alone.
The drawing is plain shapes and text, nothing the page's sanitizer would refuse
(proteinviewer/app/js/model/svg.js). ``DEPICTION_VERSION`` is part of every
cache key: change what a drawing looks like and change it, and the old drawings
are no longer found.
"""

from __future__ import annotations

import re

from rdkit import Chem
from rdkit.Chem import rdDepictor
from rdkit.Chem.Draw import rdMolDraw2D

__all__ = ["DEPICTION_VERSION", "depict", "depict_attribution", "DIVERGING"]

DEPICTION_VERSION = "1"


# Colour-blind-safe diverging scale for attributions: blue (negative) through white at
# zero to orange (positive). The same stops are sent to the page for its legend.
DIVERGING = {"negative": "#2166ac", "zero": "#f7f7f7", "positive": "#e66101"}


def _hex(color: str) -> tuple[float, float, float]:
    return tuple(int(color[i : i + 2], 16) / 255 for i in (1, 3, 5))  # type: ignore[return-value]


def attribution_color(value: float, max_abs: float) -> tuple[float, float, float]:
    """The scale's colour for ``value``, with zero at the midpoint and ``max_abs`` at an end."""
    t = 0.0 if max_abs <= 0 else min(1.0, abs(value) / max_abs)
    end = _hex(DIVERGING["positive" if value > 0 else "negative"])
    mid = _hex(DIVERGING["zero"])
    return tuple(m + (e - m) * t for m, e in zip(mid, end))  # type: ignore[return-value]


def depict_attribution(
    mol, values: list[float], max_abs: float, width: int = 360, height: int = 260
) -> str:
    """``mol`` with atom ``i`` coloured by ``values[i]``. ``mol`` is the molecule whose atom
    ids the values are for: nothing is reordered, so a colour is on the atom it belongs to.
    """
    try:
        mol = Chem.Mol(mol)
        rdDepictor.Compute2DCoords(mol)
        d = rdMolDraw2D.MolDraw2DSVG(width, height)
        opts = d.drawOptions()
        opts.setBackgroundColour((1, 1, 1, 0))
        opts.bondLineWidth = 1
        opts.addAtomIndices = True
        atoms = list(range(mol.GetNumAtoms()))
        colors = {i: attribution_color(values[i], max_abs) for i in atoms}
        d.DrawMolecule(
            mol,
            highlightAtoms=atoms,
            highlightAtomColors=colors,
            highlightAtomRadii={i: 0.45 for i in atoms},
            highlightBonds=[],
        )
        d.FinishDrawing()
        return _clean(d.GetDrawingText())
    except Exception:
        return ""


def _clean(svg: str) -> str:
    svg = svg.replace("<?xml version='1.0' encoding='iso-8859-1'?>", "")
    svg = re.sub(r"<!--.*?-->", "", svg, flags=re.S).strip()
    return svg.replace("#000000", "currentColor").replace("#000", "currentColor")


def depict(smiles: str, width: int = 180, height: int = 130) -> str:
    """The SVG of one structure, or an empty string when it will not draw."""
    try:
        mol = Chem.MolFromSmiles(smiles)
        if mol is None or mol.GetNumAtoms() == 0:
            return ""
        rdDepictor.Compute2DCoords(mol)
        d = rdMolDraw2D.MolDraw2DSVG(width, height)
        opts = d.drawOptions()
        opts.setBackgroundColour((1, 1, 1, 0))
        opts.bondLineWidth = 1
        rdMolDraw2D.PrepareAndDrawMolecule(d, mol)
        d.FinishDrawing()
        # RDKit's "END OF HEADER" comment says nothing, and the page refuses any
        # drawing with a comment in it (model/svg.js); _clean removes it.
        return _clean(d.GetDrawingText())
    except Exception:
        return ""
