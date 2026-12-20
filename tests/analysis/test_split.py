"""Check the 25/25/50 split, its folds and the training-only scaling on a fabricated catalogue."""

from pathlib import Path

import h5py
import numpy as np
import pytest

from manifoldcloud.analysis.features import fit_scaler
from manifoldcloud.analysis.split import load_split, split_rows

ROWS = 103


def write_catalogue(path: Path, order: np.ndarray) -> Path:
    """Write fabricated galaxies in the given file order, with tied sampling indices and one row outside the gold sample."""
    rng = np.random.default_rng(5)
    magnitudes = rng.uniform(19, 28, (ROWS, 6))
    errors = rng.uniform(0.01, 0.8, (ROWS, 6))
    with h5py.File(path, "w") as file:
        file.attrs["catalogue"] = "diffsky"
        file["gold"] = order != 0
        file["gal_id"] = 2**59 + order
        file["random_index"] = (order // 2) / ROWS
        file["z_true"] = (order / ROWS).astype(np.float32)
        for j, band in enumerate("ugrizy"):
            file[f"mag_{band}_obs"] = magnitudes[order, j]
            file[f"mag_{band}_err"] = errors[order, j]
    return path


@pytest.fixture
def catalogue(tmp_path: Path) -> Path:
    """Write the galaxies in a scrambled order."""
    order = np.random.default_rng(1).permutation(ROWS)
    return write_catalogue(tmp_path / "diffsky.hdf5", order)


def test_parts_are_disjoint_and_complete() -> None:
    """Every galaxy falls in exactly one part, with a quarter, a quarter and the rest."""
    rng = np.random.default_rng(2)
    parts = split_rows(rng.permutation(1003), rng.integers(0, 50, 1003) / 50)
    assert [len(part) for part in parts] == [250, 250, 503]
    np.testing.assert_array_equal(np.sort(np.concatenate(parts)), np.arange(1003))


def test_split_follows_the_sampling_index_and_not_the_file_order(
    catalogue: Path, tmp_path: Path
) -> None:
    """The sampling index decides the part, the identifier breaks ties and the file order has no effect."""
    split = load_split(catalogue, training_size=None, validation_size=None)
    np.testing.assert_array_equal(split.training_id, 2**59 + np.arange(1, 26))
    np.testing.assert_array_equal(split.validation_id, 2**59 + np.arange(26, 51))
    np.testing.assert_allclose(split.validation_z, np.arange(26, 51) / ROWS, rtol=1e-6)
    other = load_split(
        write_catalogue(tmp_path / "other.hdf5", np.arange(ROWS)),
        training_size=None, validation_size=None,
    )
    np.testing.assert_array_equal(split.training_x, other.training_x)
    np.testing.assert_array_equal(split.validation_x, other.validation_x)


def test_a_trial_takes_the_first_galaxies_with_the_same_folds(catalogue: Path) -> None:
    """A smaller request is a prefix of the larger one, and each galaxy keeps its fold."""
    full = load_split(catalogue, training_size=None, validation_size=None)
    trial = load_split(catalogue, training_size=10, validation_size=12)
    np.testing.assert_array_equal(trial.training_id, full.training_id[:10])
    np.testing.assert_array_equal(trial.validation_id, full.validation_id[:12])
    np.testing.assert_array_equal(trial.fold, full.fold[:12])
    np.testing.assert_array_equal(np.bincount(full.fold), [5] * 5)


def test_scaling_uses_the_training_galaxies_only(catalogue: Path) -> None:
    """The training features have mean zero and standard deviation one, and the validation features reuse those constants."""
    split = load_split(catalogue, training_size=20, validation_size=25)
    np.testing.assert_allclose(split.training_x.mean(axis=0), 0, atol=1e-6)
    np.testing.assert_allclose(split.training_x.std(axis=0), 1, rtol=1e-5)
    raw = split.training_x * split.std + split.mean
    np.testing.assert_allclose(fit_scaler(raw)[0], split.mean, rtol=1e-5)
    assert np.abs(split.validation_x.mean(axis=0)).max() > 0.01


def test_wrong_requests_are_refused(catalogue: Path) -> None:
    """A part that is too small and a catalogue other than Diffsky are errors."""
    with pytest.raises(ValueError, match="training part holds 25 galaxies"):
        load_split(catalogue, training_size=26, validation_size=5)
    with h5py.File(catalogue, "a") as file:
        file.attrs["catalogue"] = "flagship"
    with pytest.raises(ValueError, match="Diffsky"):
        load_split(catalogue, training_size=5, validation_size=5)
