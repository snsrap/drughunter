"""The maximum common substructure of a pair: fixed settings, a timeout with a partial
answer, deterministic atom correspondence, drawings the page's sanitiser accepts.
"""

import json
import re
import subprocess
import sys

import pytest

pytest.importorskip("rdkit")

from ligandbench import mcs  # noqa: E402
from ligandbench.errors import BadInput  # noqa: E402

# Two polynorbornanes: rings that match only ring atoms under the recorded settings, and a
# search space too large to finish in a second.
SLOW_A = "C1CC2CCC1C2C1CC2CCC1C2C1CC2CCC1C2C1CC2CCC1C2C1CC2CCC1C2"
SLOW_B = "C1CC2CCC1C2C1CC2CCC1C2C1CC2CCC1C2C1CC2CCC1C2CC1CC2CCC1C2"


def test_the_differing_atoms_are_those_outside_the_common_substructure():
    out = mcs.compare("CCOc1ccccc1", "CCNc1ccccc1")
    assert out["status"] == "complete" and not out["timed_out"]
    assert out["mcs"]["n_atoms"] == 6
    assert out["a"]["differing"] == [0, 1, 2] and out["b"]["differing"] == [0, 1, 2]
    assert out["correspondence"] == [[i, i] for i in range(3, 9)]


def test_the_settings_are_recorded_with_the_answer():
    out = mcs.compare("CCO", "CCN", timeout=3)
    s = out["settings"]
    assert s["atom_compare"] == "elements" and s["bond_compare"] == "order"
    assert s["ring_matches_ring_only"] and s["complete_rings_only"] and s["timeout_s"] == 3
    assert out["version"] == mcs.MCS_VERSION


def test_the_same_pair_gives_the_same_correspondence_every_time():
    # A symmetric core: the benzene ring maps onto itself six ways; one is always chosen.
    runs = [mcs.compare("Cc1ccccc1C", "Cc1ccccc1N")["correspondence"] for _ in range(3)]
    assert runs[0] == runs[1] == runs[2]
    # And the choice is the lexicographically smallest, not RDKit's incidental first.
    same = mcs.compare("c1ccccc1C", "c1ccccc1C")
    assert same["correspondence"] == [[i, i] for i in range(7)]
    assert same["a"]["differing"] == []


def test_a_pair_that_exceeds_the_timeout_gives_the_best_so_far_marked_partial():
    out = mcs.compare(SLOW_A, SLOW_B, timeout=1)
    assert out["timed_out"] and out["status"] == "partial"
    assert out["mcs"]["n_atoms"] > 0 and out["correspondence"]  # a real, if not maximal, answer
    assert out["elapsed_s"] < 20
    assert out["svg_a"].startswith("<svg") and out["svg_b"].startswith("<svg")


def test_nothing_in_common_is_none_and_nothing_is_highlighted():
    out = mcs.compare("[Na+]", "C")
    assert out["status"] == "none" and out["correspondence"] == []
    assert out["a"]["differing"] == [0] and out["mcs"]["n_atoms"] == 0


@pytest.mark.parametrize("t", [0, -1, 61, True, "5", None])
def test_a_bad_timeout_is_refused(t):
    with pytest.raises(BadInput):
        mcs.compare("CCO", "CCN", timeout=t)


def test_a_structure_that_does_not_parse_is_refused():
    with pytest.raises(BadInput):
        mcs.compare("not a smiles", "CCN")


def test_the_drawings_pass_the_pages_svg_rules():
    out = mcs.compare("CCOc1ccccc1", "CCNc1ccccc1")
    for svg in (out["svg_a"], out["svg_b"]):
        assert svg.startswith("<svg") and "<!--" not in svg and "xlink:href" not in svg
        assert not re.search(r"\son[a-z]+\s*=|javascript:", svg)


def test_the_cli_writes_plain_drawings_first_and_prints_the_answer(tmp_path):
    done = subprocess.run(
        [
            sys.executable,
            "-m",
            "ligandbench",
            "mcs",
            "--out",
            str(tmp_path),
            "--",
            "CCOc1ccccc1",
            "CCNc1ccccc1",
        ],
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)["status"] == "complete"
    plain = json.loads((tmp_path / "plain.json").read_text())
    assert plain["svg_a"].startswith("<svg")
    assert plain["svg_a"] != mcs.compare("CCOc1ccccc1", "CCNc1ccccc1")["svg_a"]  # highlighting drew
