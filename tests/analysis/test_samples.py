"""Verify sample membership, column access and row alignment on fabricated files."""

from pathlib import Path
from typing import Any

import h5py
import numpy as np
import pytest

from manifoldcloud.analysis import samples

COUNTS = samples._Counts(
    gold=18, calibration=4, validation=3, first_fit=2, fit=4, reserve=6, query=4,
)
BASE = 2**59  # Adjacent provider IDs here would coincide if converted to float64.


@pytest.fixture
def catalogue(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Write a scrambled catalogue including non-gold, boundary and tied rows."""
    monkeypatch.setattr(samples, "_COUNTS", COUNTS)
    path = tmp_path / "diffsky.hdf5"
    row = np.arange(19)
    order = np.random.default_rng(92).permutation(row)
    # Row 0 is excluded by gold, 12 and 13 are reserved, 18 is held out.
    # Rows 13 and 14 tie across the query boundary.
    index = np.array([
        0.001, 0.0, 0.002, 0.003, 0.0079, 0.008, 0.0085, 0.0099,
        0.01, 0.011, 0.011, 0.012, 0.013, 0.014, 0.014, 0.016, 0.017, 0.799, 0.80,
    ])
    with h5py.File(path, "w") as file:
        file.attrs["catalogue"] = "diffsky"
        file["gal_id"] = BASE + order
        file["gold"] = order != 0
        file["random_index"] = index[order]
        file["patch"] = (13 + order % 2).astype(np.int16)
        file["z_true"] = (order / 10).astype(np.float32)
        file["z_obs"] = np.full(order.size, np.nan)
        for i, band in enumerate("ugrizy"):
            file[f"mag_{band}_obs"] = (20 + order / 8 - i).astype(np.float32)
            file[f"mag_{band}_err"] = ((order + i) / 128).astype(np.float32)
    return path


def test_nested_fit_permutations_and_aligned_quantities(catalogue: Path) -> None:
    """Keep the nested fit and seeded draws aligned when catalogue order changes."""
    data = samples.select_samples(catalogue)
    expected = {
        "fit": np.arange(8, 12),
        "calibration": np.random.default_rng(2026121501).permutation(np.arange(1, 5)),
        "validation": np.random.default_rng(2026121502).permutation(np.arange(5, 8)),
        "query": np.random.default_rng(2026121503).permutation(np.arange(14, 18)),
    }
    with h5py.File(catalogue, "r") as file:
        gold = file["gold"][:]
        np.testing.assert_array_equal(data["gold_id"], file["gal_id"][:][gold])
        np.testing.assert_array_equal(data["gold_patch"], file["patch"][:][gold])
        np.testing.assert_array_equal(data["gold_z"], file["z_true"][:][gold])
        index = file["random_index"][:][np.argsort(file["gal_id"][:])]
    np.testing.assert_array_equal(data["fit_id"][:2], BASE + np.array([8, 9]))
    for name, row in expected.items():
        np.testing.assert_array_equal(data[f"{name}_id"], BASE + row)
        np.testing.assert_array_equal(data[f"{name}_patch"], 13 + row % 2)
        np.testing.assert_array_equal(data[f"{name}_r"], index[row])
        features = data[f"{name}_x"]
        assert features.dtype == np.float64 and features.shape == (len(row), 27)
        np.testing.assert_array_equal(features[:, 0], 20 + row / 8)
        np.testing.assert_array_equal(features[:, 11], (row + 5) / 128)
        np.testing.assert_array_equal(features[:, 16], np.full(len(row), 5))
        if name in ("calibration", "validation"):
            np.testing.assert_array_equal(
                data[f"{name}_z"], (row / 10).astype(np.float32)
            )
        else:
            assert f"{name}_z" not in data
    with h5py.File(catalogue, "r+") as file:
        for column in file.values():
            column[:] = column[:][::-1]
    reordered = samples.select_samples(catalogue)
    for key, values in data.items():
        expected_values = values[::-1] if key.startswith("gold_") else values
        np.testing.assert_array_equal(reordered[key], expected_values)


def test_only_allowed_datasets_are_read(
    catalogue: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Read each permitted Diffsky column once and reject a different catalogue."""
    allowed = {
        "gal_id", "patch", "gold", "random_index", "z_true",
        *(f"mag_{band}_{kind}" for band in "ugrizy" for kind in ("obs", "err")),
    }
    original = h5py.Dataset.__getitem__
    reads = []
    
    def guard(
        dataset: h5py.Dataset, key: Any, *args: Any, **kwargs: Any,
    ) -> Any:
        """Record the column and reject any read outside the Diffsky projection."""
        name = dataset.name.removeprefix("/")
        assert name in allowed
        reads.append(name)
        return original(dataset, key, *args, **kwargs)
    
    monkeypatch.setattr(h5py.Dataset, "__getitem__", guard)
    samples.select_samples(catalogue)
    assert sorted(reads) == sorted(allowed)
    reads.clear()
    with h5py.File(catalogue, "r+") as file:
        file.attrs["catalogue"] = "flagship"
    with pytest.raises(ValueError, match="verified Diffsky"):
        samples.select_samples(catalogue)
    assert not reads


@pytest.mark.parametrize(
    ("name", "row", "value", "message"),
    [
        ("gold", 1, False, "gold rows"),
        ("gal_id", 5, BASE + 1, "unique signed integers"),
        ("patch", 6, 14, "validation must contain both"),
        ("patch", 8, 14, "first fit must contain both"),
        ("random_index", 5, 0.007, "calibration rows"),
        ("random_index", 17, 0.80, "Too few Diffsky rows"),
        ("random_index", 7, np.nan, "random_index"),
        ("mag_i_obs", 14, np.inf, "not finite"),
        ("z_true", 18, np.nan, "gold z_true"),
    ],
)
def test_invalid_samples_fail(
    catalogue: Path, name: str, row: int, value: bool | int | float, message: str,
) -> None:
    """Detect invalid membership, IDs, patch coverage and non-finite quantities."""
    with h5py.File(catalogue, "r+") as file:
        position = np.flatnonzero(file["gal_id"][:] == BASE + row)[0]
        file[name][position] = value
    with pytest.raises(ValueError, match=message):
        samples.select_samples(catalogue)


@pytest.fixture
def flagship(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Include repeated ID components, a three-way tie and unused truth datasets."""
    monkeypatch.setattr(samples, "_FLAGSHIP_GOLD", 6)
    monkeypatch.setattr(samples, "_FLAGSHIP_DEVELOPMENT", 4)
    path = tmp_path / "flagship.hdf5"
    row = np.arange(7)
    with h5py.File(path, "w") as file:
        file.attrs["catalogue"] = "flagship"
        file["halo_id"] = BASE + np.array([2, 1, 1, 3, 4, 0, 1])
        file["galaxy_id"] = [1, 2, 1, 1, 1, 2, 0]
        file["gold"] = row != 5
        file["patch"] = [14, 13, 14, 13, 14, 13, 13]
        file["random_index"] = [0.004, 0.004, 0.004, 0.001, 0.01, 0.0001, 0.02]
        for i, band in enumerate("ugrizy"):
            file[f"mag_{band}_obs"] = (21 + row / 8 - i).astype(np.float32)
            file[f"mag_{band}_err"] = ((row + i) / 128).astype(np.float32)
        file["z_obs"] = file["z_true"] = np.full(row.size, np.nan)
    return path


def test_flagship_photometry_and_read_guard(
    flagship: Path, catalogue: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Check the target row order and reject access to either target redshift."""
    allowed = {
        "halo_id", "galaxy_id", "patch", "gold", "random_index",
        *(f"mag_{band}_{kind}" for band in "ugrizy" for kind in ("obs", "err")),
    }
    assert set(samples.FLAGSHIP_COLUMNS) == allowed
    reads = []
    original = h5py.Dataset.__getitem__
    
    def guard(
        dataset: h5py.Dataset, key: Any, *args: Any, **kwargs: Any,
    ) -> Any:
        """Record only allowed reads from the fabricated Flagship file."""
        assert Path(dataset.file.filename) == flagship
        name = dataset.name.removeprefix("/")
        assert name in allowed
        reads.append(name)
        return original(dataset, key, *args, **kwargs)
    
    monkeypatch.setattr(h5py.Dataset, "__getitem__", guard)
    with pytest.raises(ValueError, match="verified Flagship"):
        samples.select_flagship(catalogue)
    with pytest.raises(ValueError, match="verified Diffsky"):
        samples.select_samples(flagship)
    assert not reads
    result = samples.select_flagship(flagship)
    assert sorted(reads) == sorted(allowed)
    assert set(result) == {
        "flagship_id", "flagship_patch", "flagship_r", "flagship_x",
        "flagship_gold_count",
    }
    assert (
        type(result["flagship_gold_count"]) is int
        and result["flagship_gold_count"] == 6
    )
    np.testing.assert_array_equal(
        result["flagship_id"],
        [[BASE + 3, 1], [BASE + 1, 1], [BASE + 1, 2], [BASE + 2, 1]],
    )
    np.testing.assert_array_equal(result["flagship_patch"], [13, 14, 13, 14])
    np.testing.assert_array_equal(result["flagship_r"], [0.001, 0.004, 0.004, 0.004])
    x = result["flagship_x"]
    assert x.shape == (4, 27) and x.dtype == np.float64
    rows = np.array([3, 2, 1, 0])
    np.testing.assert_array_equal(x[:, 0], 21 + rows / 8)
    np.testing.assert_array_equal(x[:, 11], (rows + 5) / 128)
    np.testing.assert_array_equal(x[:, 16], np.full(4, 5))


@pytest.mark.parametrize(
    ("name", "row", "value", "message"),
    [
        ("halo_id", 5, BASE + 1, "pairs must be unique"),  # Duplicate outside gold.
        ("gold", 1, False, "Flagship gold rows"),
        ("random_index", 4, 0.009, "Flagship development rows"),
        ("random_index", 3, np.nan, "random_index"),
        ("mag_y_err", 1, np.inf, "not finite"),
    ],
)
def test_invalid_flagship_fails(
    flagship: Path, name: str, row: int, value: bool | int | float, message: str,
) -> None:
    """Reject duplicate provider pairs, incorrect counts and non-finite inputs."""
    with h5py.File(flagship, "r+") as file:
        file[name][row] = value
    with pytest.raises(ValueError, match=message):
        samples.select_flagship(flagship)


def test_flagship_development_needs_both_patches(flagship: Path) -> None:
    """Require both patches in development even when the full gold sample has both."""
    with h5py.File(flagship, "r+") as file:
        file["patch"][:4] = 13
    with pytest.raises(ValueError, match="Flagship development must contain both"):
        samples.select_flagship(flagship)
