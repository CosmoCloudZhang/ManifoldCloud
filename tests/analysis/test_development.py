"""Check notebook sample membership and fit-only scaling on a synthetic catalogue."""

from pathlib import Path

import h5py
import numpy as np
import pytest

from manifoldcloud.analysis import samples
from manifoldcloud.analysis.development import load_development
from manifoldcloud.analysis.features import FEATURE_NAMES, apply_scaler, fit_scaler

BASE = 2**59
SIZES = dict(fit_size=4, calibration_size=4, validation_size=3)


@pytest.fixture
def catalogue(tmp_path: Path) -> Path:
    """Write a scrambled catalogue with a non-gold row, tied indices and an untouched holdout."""
    path = tmp_path / "diffsky.hdf5"
    r = np.array([
        0.001, 0.0, 0.002, 0.003, 0.0079, 0.008, 0.0085, 0.0099,
        0.01, 0.011, 0.011, 0.012, 0.013, 0.014, 0.014, 0.016, 0.017, 0.799, 0.80,
    ])
    rng = np.random.default_rng(92)
    order = rng.permutation(len(r))
    with h5py.File(path, "w") as file:
        file.attrs["catalogue"] = "diffsky"
        file["gold"] = order != 0
        file["patch"] = 13 + order % 2
        file["gal_id"] = BASE + order
        file["random_index"] = r[order]
        file["z_true"] = (order / 10).astype(np.float32)
        for band in "ugrizy":
            file[f"mag_{band}_obs"] = rng.uniform(19, 28, len(r)).astype(np.float32)
            file[f"mag_{band}_err"] = rng.uniform(0.01, 0.8, len(r)).astype(np.float32)
    return path


def test_pilot_membership_and_scaling(
    catalogue: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The notebook reproduces pilot order, features and fitted constants exactly."""
    counts = samples._Counts(
        gold=18, calibration=4, validation=3, first_fit=2, fit=4, reserve=6, query=4
    )
    monkeypatch.setattr(samples, "_COUNTS", counts)
    pilot = samples.select_samples(catalogue)
    sample = load_development(catalogue, **SIZES)
    assert sample.feature_names == FEATURE_NAMES
    mean, std = fit_scaler(pilot["fit_x"])
    np.testing.assert_array_equal(sample.mean, mean)
    np.testing.assert_array_equal(sample.std, std)
    for role in ("fit", "calibration", "validation"):
        ids = getattr(sample, f"{role}_id")
        x = getattr(sample, f"{role}_x")
        assert x.flags.c_contiguous and x.dtype == np.float64
        np.testing.assert_array_equal(ids, pilot[f"{role}_id"])
        expected = apply_scaler(pilot[f"{role}_x"], mean, std)
        np.testing.assert_array_equal(x, expected)
        if role != "fit":
            np.testing.assert_array_equal(
                getattr(sample, f"{role}_z"), pilot[f"{role}_z"]
            )


def test_default_order(tmp_path: Path) -> None:
    """The full default counts preserve both seeded pilot permutations on scrambled rows."""
    path = tmp_path / "pilot.hdf5"
    r = np.concatenate((
        np.linspace(0, 0.008, 34_639, endpoint=False),
        np.linspace(0.008, 0.01, 8_698, endpoint=False),
        np.linspace(0.01, 0.80, 50_001),
    ))
    rng = np.random.default_rng(16)
    order = rng.permutation(len(r))
    with h5py.File(path, "w") as file:
        file.attrs["catalogue"] = "diffsky"
        file["gold"] = np.ones(len(r), dtype=bool)
        file["gal_id"] = BASE + order
        file["random_index"] = r[order]
        file["z_true"] = 1.0 + r[order]
        for band in "ugrizy":
            file[f"mag_{band}_obs"] = rng.uniform(19, 28, len(r)).astype(np.float32)
            file[f"mag_{band}_err"] = rng.uniform(0.01, 0.8, len(r)).astype(np.float32)
    sample = load_development(path)
    calibration = np.random.default_rng(2026121501).permutation(np.arange(34_639))
    validation = np.random.default_rng(2026121502).permutation(
        np.arange(34_639, 43_337)
    )
    np.testing.assert_array_equal(sample.calibration_id, BASE + calibration)
    np.testing.assert_array_equal(sample.validation_id, BASE + validation)
    np.testing.assert_array_equal(sample.fit_id, BASE + np.arange(43_337, 93_337))
    np.testing.assert_array_equal(sample.calibration_z, 1.0 + r[calibration])
    np.testing.assert_array_equal(sample.validation_z, 1.0 + r[validation])


def test_extended_samples_are_nested_and_disjoint(catalogue: Path) -> None:
    """Growing both labelled samples uses alternating high ranks and leaves r >= 0.8 out."""
    small = load_development(catalogue, **SIZES)
    large = load_development(
        catalogue, fit_size=4, calibration_size=7, validation_size=6
    )
    np.testing.assert_array_equal(large.fit_id, small.fit_id)
    np.testing.assert_array_equal(large.calibration_id[:4], small.calibration_id)
    np.testing.assert_array_equal(large.validation_id[:3], small.validation_id)
    np.testing.assert_array_equal(large.calibration_id[4:] - BASE, [17, 15, 13])
    np.testing.assert_array_equal(large.validation_id[3:] - BASE, [16, 14, 12])
    ids = np.concatenate((large.fit_id, large.calibration_id, large.validation_id))
    np.testing.assert_array_equal(np.sort(ids), BASE + np.arange(1, 18))
    np.testing.assert_array_equal(
        large.validation_z, ((large.validation_id - BASE) / 10).astype("f4")
    )
    np.testing.assert_array_equal(
        large.calibration_z, ((large.calibration_id - BASE) / 10).astype("f4")
    )
    tiny = load_development(
        catalogue, fit_size=4, calibration_size=1, validation_size=2
    )
    np.testing.assert_array_equal(tiny.calibration_id, small.calibration_id[:1])
    np.testing.assert_array_equal(tiny.validation_id, small.validation_id[:2])


@pytest.mark.parametrize("offset", [0, 4])
def test_subset_refits_its_own_scaler(catalogue: Path, offset: int) -> None:
    """Selecting a loaded block agrees with reading it alone and keeps all labels fixed."""
    whole = load_development(
        catalogue, fit_size=8, calibration_size=4, validation_size=3
    )
    raw = load_development(
        catalogue, fit_size=8, calibration_size=4, validation_size=3, standardize=False
    )
    expected = load_development(catalogue, **SIZES, fit_offset=offset)
    scaled = raw.subset_fit(4, fit_offset=offset, standardize=True)
    subset = whole.subset_fit(4, fit_offset=offset)
    for field in ("fit_x", "calibration_x", "validation_x", "mean", "std"):
        np.testing.assert_array_equal(getattr(scaled, field), getattr(expected, field))
        np.testing.assert_allclose(
            getattr(subset, field), getattr(expected, field), atol=1e-12
        )
    np.testing.assert_array_equal(subset.fit_id, expected.fit_id)
    np.testing.assert_array_equal(subset.calibration_id, whole.calibration_id)
    np.testing.assert_array_equal(subset.validation_id, whole.validation_id)
    np.testing.assert_array_equal(
        whole.fit_x, apply_scaler(raw.fit_x, whole.mean, whole.std)
    )
    with pytest.raises(ValueError, match="loaded sample"):
        whole.subset_fit(4, fit_offset=5)


@pytest.mark.parametrize("features", ["adjacent", "i+adjacent"])
def test_raw_colour_choices(catalogue: Path, features: str) -> None:
    """The reduced inputs use earlier-minus-later colours and need no error columns."""
    full = load_development(catalogue, **SIZES, standardize=False)
    with h5py.File(catalogue, "r+") as file:
        for band in "ugrizy":
            del file[f"mag_{band}_err"]
    reduced = load_development(catalogue, **SIZES, features=features, standardize=False)
    names = ("u-g", "g-r", "r-i", "i-z", "z-y")
    if features == "i+adjacent":
        names = ("mag_i_obs", *names)
    assert reduced.feature_names == names
    indices = [FEATURE_NAMES.index(name) for name in names]
    np.testing.assert_array_equal(reduced.fit_x, full.fit_x[:, indices])
    np.testing.assert_array_equal(reduced.calibration_x, full.calibration_x[:, indices])
    np.testing.assert_array_equal(reduced.validation_x, full.validation_x[:, indices])
    np.testing.assert_array_equal(reduced.mean, np.zeros(len(names)))
    np.testing.assert_array_equal(reduced.std, np.ones(len(names)))


def test_relative_colours(catalogue: Path) -> None:
    """Every relative colour subtracts i including the two bands redder than i."""
    full = load_development(catalogue, **SIZES, standardize=False)
    raw = load_development(catalogue, **SIZES, features="i+relative", standardize=False)
    assert raw.feature_names == ("mag_i_obs", "u-i", "g-i", "r-i", "z-i", "y-i")
    scaled = load_development(catalogue, **SIZES, features="i+relative")
    mean, std = fit_scaler(raw.fit_x)
    for field in ("fit_x", "calibration_x", "validation_x"):
        x = getattr(full, field)
        expected = np.column_stack((x[:, 3], x[:, [0, 1, 2, 4, 5]] - x[:, 3:4]))
        np.testing.assert_array_equal(getattr(raw, field), expected)
        np.testing.assert_array_equal(
            getattr(scaled, field), apply_scaler(expected, mean, std)
        )


def test_only_selected_truth_is_used(catalogue: Path) -> None:
    """Only labelled Diffsky rows supply redshifts and no fit label is exposed."""
    with h5py.File(catalogue, "r+") as file:
        file["z_true"][file["random_index"][:] >= 0.01] = np.nan
    sample = load_development(catalogue, **SIZES)
    assert not hasattr(sample, "fit_z")
    with h5py.File(catalogue, "r+") as file:
        file["z_true"][:] = np.nan
    with pytest.raises(ValueError, match="z_true"):
        load_development(catalogue, **SIZES)
    with h5py.File(catalogue, "r+") as file:
        file.attrs["catalogue"] = "flagship"
        del file["z_true"]
    with pytest.raises(ValueError, match="Diffsky"):
        load_development(catalogue, **SIZES)


@pytest.mark.parametrize(
    ("name", "value", "message"),
    [
        ("fit_size", 11, "development pool"),
        ("fit_size", 1, "fit_size"),
        ("fit_offset", -1, "fit_offset"),
        ("fit_offset", 7, "development pool"),
        ("calibration_size", 8, "disjoint"),
        ("validation_size", 7, "disjoint"),
        ("validation_size", 0, "validation_size"),
    ],
)
def test_reject_invalid_sizes(
    catalogue: Path,
    name: str,
    value: int,
    message: str,
) -> None:
    """An invalid block or a request that would reuse a galaxy fails early."""
    with pytest.raises(ValueError, match=message):
        load_development(catalogue, **(SIZES | {name: value}))


def test_reject_duplicate_ids(catalogue: Path) -> None:
    """Duplicate provider IDs cannot alias rows across samples."""
    with h5py.File(catalogue, "r+") as file:
        file["gal_id"][file["gal_id"][:] == BASE + 8] = BASE + 1
    with pytest.raises(ValueError, match="unique"):
        load_development(catalogue, **SIZES)
