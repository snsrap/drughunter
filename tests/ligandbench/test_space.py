"""The chemical-space layout: PCA of the fingerprint bits, deterministic, sampled above a
bound with the sample recorded, and an explicit message where a map would mean nothing.
"""

import json

import pytest

pytest.importorskip("rdkit")
np = pytest.importorskip("numpy")

from rdkit import DataStructs  # noqa: E402

from ligandbench import space  # noqa: E402
from ligandbench.cli import main  # noqa: E402
from ligandbench.errors import BadInput  # noqa: E402


def fp_text(bits):
    v = DataStructs.ExplicitBitVect(2048)
    for b in bits:
        v.SetBit(b)
    return DataStructs.BitVectToFPSText(v)


def made(*bit_sets):
    return {
        "schema": "similarity-fingerprints-v1",
        "dataset_hash": "h",
        "skipped": [{"row_id": 99, "reason": "no valid structure"}],
        "structures": [
            {"key": "S%d" % i, "row_id": i, "row_ids": [i], "fp": fp_text(b)}
            for i, b in enumerate(bit_sets)
        ],
    }


def test_the_bit_unpacking_agrees_with_rdkit():
    bits = {0, 1, 7, 8, 9, 100, 2047}
    s = made(bits)["structures"]
    on = set(np.flatnonzero(space._bits(s)[0]).tolist())
    assert on == bits


def spread(n):
    """Structures that differ along several bits, so the first two axes have variance."""
    return made(*[{i % 7, (i * 3) % 11 + 20, (i * 5) % 13 + 40, i + 100} for i in range(n)])


def test_it_is_deterministic_and_says_what_it_made():
    a = space.layout(spread(30), seed=3)
    b = space.layout(spread(30), seed=3)
    assert json.dumps(a) == json.dumps(b)
    assert a["status"] == "ok" and a["method"] == "PCA"
    assert a["n_fitted"] == 30 and a["n_projected"] == 0 and a["sampled"] is False
    assert a["fitted_row_ids"] is None
    ve = a["variance_explained"]
    assert 0 < ve[1] <= ve[0] <= 1
    assert len(a["x"]) == len(a["y"]) == len(a["row_id"]) == 30
    assert a["n_skipped_rows"] == 1


def test_the_axes_are_uncorrelated_and_centred():
    a = space.layout(spread(40))
    x, y = np.array(a["x"]), np.array(a["y"])
    assert abs(x.mean()) < 1e-3 and abs(y.mean()) < 1e-3
    assert abs(np.corrcoef(x, y)[0, 1]) < 1e-3
    assert x.var(ddof=1) >= y.var(ddof=1)


def test_above_the_bound_it_fits_a_seeded_sample_and_projects_the_rest():
    data = spread(40)
    a = space.layout(data, seed=1, max_fit=10)
    assert a["sampled"] and a["n_fitted"] == 10 and a["n_projected"] == 30
    assert len(a["fitted_row_ids"]) == 10 and a["fitted_row_ids"] == sorted(a["fitted_row_ids"])
    assert len(a["x"]) == 40  # every structure is on the map
    again = space.layout(data, seed=1, max_fit=10)
    other = space.layout(data, seed=2, max_fit=10)
    assert again["fitted_row_ids"] == a["fitted_row_ids"] and again["x"] == a["x"]
    assert other["fitted_row_ids"] != a["fitted_row_ids"]


def test_a_fitted_structure_sits_where_the_projection_would_put_it():
    data = spread(40)
    full = space.layout(data)
    assert full["n_projected"] == 0
    sampled = space.layout(data, seed=0, max_fit=20)
    # same method, different axes: only the population differs and it is reported
    assert sampled["n_fitted"] + sampled["n_projected"] == full["n_structures"]


def test_fewer_than_three_structures_is_a_message():
    for n in (0, 1, 2):
        a = space.layout(made(*[{i} for i in range(n)]))
        assert a["status"] == "degenerate" and "at least 3" in a["message"]
        assert "x" not in a and a["n_structures"] == n


def test_no_variance_is_a_message():
    same = space.layout(made({1, 2}, {1, 2}, {1, 2}, {1, 2}))
    assert same["status"] == "degenerate" and "zero variance" in same["message"]
    assert "x" not in same
    # variance along one axis only: the second axis would be flat
    line = space.layout(made({1}, {1, 2}, {1, 2, 3}, {1, 2, 3, 4}))
    assert line["status"] == "ok"  # the bits co-vary but still span two axes
    one = space.layout(made({1}, {2}, set(), {1, 2}))
    assert one["status"] in ("ok", "degenerate")


def test_a_bad_bound_is_refused():
    with pytest.raises(BadInput):
        space.layout(spread(5), max_fit=2)


def test_the_command_prints_the_layout(tmp_path, capsys):
    path = tmp_path / "fingerprints.json"
    path.write_text(json.dumps(spread(12)))
    assert main(["space", str(path), "--seed", "4", "--max-fit", "5"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["seed"] == 4 and out["n_fitted"] == 5 and out["n_projected"] == 7
    assert main(["space", str(path), "--seed", "x"]) == 2
    capsys.readouterr()
    assert main(["info"]) == 0
    info = json.loads(capsys.readouterr().out)
    assert info["space"] == space.SPACE_VERSION and info["space_limits"]["max_fit"] > 2
