"""Check the order and arithmetic of the 27 features and the constants of the common scaler."""

from itertools import combinations

import numpy as np
import pytest
from numpy.typing import NDArray

from manifoldcloud.analysis.features import (
    ERROR_COLUMNS,
    FEATURE_NAMES,
    MAGNITUDE_COLUMNS,
    apply_scaler,
    build_features,
    fit_scaler,
)

# The artificial galaxy of the worksheet, one magnitude fainter in each bluer band.
MAGNITUDES = [[23.0, 22.0, 21.0, 20.0, 19.0, 18.0]]
ERRORS = [[0.10, 0.08, 0.06, 0.04, 0.05, 0.09]]
COLOURS = [1, 2, 3, 4, 5, 1, 2, 3, 4, 1, 2, 3, 1, 2, 1]


def _sample(rows: int, seed: int) -> tuple[NDArray[np.float32], NDArray[np.float32]]:
    """Draw fabricated magnitudes and errors as float32, the type the catalogues store."""
    generator = np.random.default_rng(seed)
    magnitudes = generator.uniform(18, 27, size=(rows, 6)).astype(np.float32)
    errors = generator.uniform(0.005, 0.75, size=(rows, 6)).astype(np.float32)
    return magnitudes, errors


def test_feature_names_follow_the_agreed_order() -> None:
    """Magnitudes come first, then errors, then colours with the first band advancing last."""
    assert MAGNITUDE_COLUMNS == [
        "mag_u_obs", "mag_g_obs", "mag_r_obs", "mag_i_obs", "mag_z_obs", "mag_y_obs",
    ]
    assert ERROR_COLUMNS == [
        "mag_u_err", "mag_g_err", "mag_r_err", "mag_i_err", "mag_z_err", "mag_y_err",
    ]
    assert FEATURE_NAMES == (
        *MAGNITUDE_COLUMNS,
        *ERROR_COLUMNS,
        "u-g", "u-r", "u-i", "u-z", "u-y",
        "g-r", "g-i", "g-z", "g-y",
        "r-i", "r-z", "r-y",
        "i-z", "i-y",
        "z-y",
    )
    assert len(FEATURE_NAMES) == len(set(FEATURE_NAMES)) == 27


def test_one_galaxy_gives_the_hand_colours() -> None:
    """Exercise 1A: the artificial galaxy keeps its inputs and gets the fifteen colours worked by hand."""
    features, names = build_features(MAGNITUDES, ERRORS)
    assert names is FEATURE_NAMES
    assert features.shape == (1, 27)
    assert features.dtype == np.float64
    np.testing.assert_array_equal(features[:, :6], MAGNITUDES)
    np.testing.assert_array_equal(features[:, 6:12], ERRORS)
    np.testing.assert_array_equal(features[0, 12:], COLOURS)


def test_brightness_shift_leaves_errors_and_colours() -> None:
    """Exercise 1B: one magnitude added in every band moves the magnitudes only."""
    features, _ = build_features(MAGNITUDES, ERRORS)
    shifted, _ = build_features(np.add(MAGNITUDES, 1.0), ERRORS)
    np.testing.assert_array_equal(shifted[:, :6], features[:, :6] + 1.0)
    np.testing.assert_array_equal(shifted[:, 6:], features[:, 6:])


def test_colours_obey_identities_and_rank_is_twelve() -> None:
    """Exercise 1C on fabricated rows: colours add up along any chain of bands and the matrix has rank 12."""
    features, names = build_features(*_sample(rows=500, seed=1))
    assert np.isfinite(features).all()
    column = {name: features[:, index] for index, name in enumerate(names)}
    for first, middle, last in combinations("ugrizy", 3):
        np.testing.assert_allclose(
            column[f"{first}-{middle}"] + column[f"{middle}-{last}"],
            column[f"{first}-{last}"],
            rtol=0,
            atol=1e-12,
        )
    
    # Singular values of the centred matrix, with those below 1e-10 of the largest counted as zero.
    singular = np.linalg.svd(features - features.mean(axis=0), compute_uv=False)
    assert np.count_nonzero(singular > 1e-10 * singular[0]) == 12


def test_float32_inputs_give_exact_float64_colours() -> None:
    """Stored float32 magnitudes and errors are converted without change and subtracted as float64."""
    magnitudes, errors = _sample(rows=200, seed=2)
    features, _ = build_features(magnitudes, errors)
    assert features.dtype == np.float64
    np.testing.assert_array_equal(features[:, :6], magnitudes)
    np.testing.assert_array_equal(features[:, 6:12], errors)
    exact = magnitudes.astype(np.float64)
    np.testing.assert_array_equal(features[:, 12], exact[:, 0] - exact[:, 1])
    np.testing.assert_array_equal(features[:, 26], exact[:, 4] - exact[:, 5])


@pytest.mark.parametrize(
    ("magnitudes", "errors", "message"),
    [
        (np.zeros((2, 5)), np.zeros((2, 6)), "magnitudes need shape"),
        (np.zeros((2, 6)), np.zeros(6), "errors need shape"),
        (
            np.zeros((2, 6)),
            np.zeros((3, 6)),
            "2 rows of magnitudes and 3 rows of errors",
        ),
        (np.full((2, 6), np.nan), np.zeros((2, 6)), "magnitudes hold values"),
        (np.zeros((2, 6)), np.full((2, 6), np.inf), "errors hold values"),
    ],
)
def test_build_features_rejects_bad_input(
    magnitudes: NDArray[np.float64],
    errors: NDArray[np.float64],
    message: str,
) -> None:
    """A wrong shape, unequal row counts and values that are not finite are errors."""
    with pytest.raises(ValueError, match=message):
        build_features(magnitudes, errors)


def test_scaler_matches_hand_statistics() -> None:
    """The scaler divides by the number of rows and leaves the fit sample with mean 0 and deviation 1."""
    fit = np.array([[1.0, 10.0], [2.0, 10.0], [3.0, 14.0], [4.0, 14.0]])
    mean, std = fit_scaler(fit)
    np.testing.assert_allclose(mean, [2.5, 12.0], rtol=0, atol=1e-15)
    np.testing.assert_allclose(std, [np.sqrt(1.25), 2.0], rtol=0, atol=1e-15)
    scaled = apply_scaler(fit, mean, std)
    np.testing.assert_allclose(scaled.mean(axis=0), 0, atol=1e-12)
    np.testing.assert_allclose(scaled.std(axis=0), 1, rtol=0, atol=1e-12)
    np.testing.assert_allclose(scaled[:, 1], [-1, -1, 1, 1], rtol=0, atol=1e-15)


def test_scaler_constants_stay_fixed_for_other_samples() -> None:
    """A second sample is scaled with the constants of the fit sample and keeps its own offset and spread."""
    fit, _ = build_features(*_sample(rows=400, seed=3))
    other = 2 * fit + 1
    mean, std = fit_scaler(fit)
    saved = other.copy(), mean.copy(), std.copy()
    scaled = apply_scaler(other, mean, std)
    np.testing.assert_array_equal(scaled, (other - mean) / std)
    np.testing.assert_allclose(scaled.mean(axis=0), (mean + 1) / std, rtol=1e-9)
    np.testing.assert_allclose(scaled.std(axis=0), 2, rtol=1e-9)
    for after, before in zip((other, mean, std), saved):
        np.testing.assert_array_equal(after, before)


def test_scaler_statistics_are_summed_in_float64() -> None:
    """Statistics of a float32 sample equal those of the same values held as float64."""
    generator = np.random.default_rng(4)
    fit = (25 + generator.normal(0, 0.01, size=(50_000, 3))).astype(np.float32)
    mean, std = fit_scaler(fit)
    assert mean.dtype == std.dtype == np.float64
    exact = fit.astype(np.float64)
    np.testing.assert_array_equal(mean, exact.mean(axis=0))
    np.testing.assert_array_equal(std, exact.std(axis=0))
    assert apply_scaler(fit, mean, std).dtype == np.float64


@pytest.mark.parametrize(
    ("fit", "message"),
    [
        (np.array([[1.0, 5.0], [2.0, 5.0]]), r"columns \[1\]"),
        (np.full((3, 1), 0.1), r"columns \[0\]"),
        (np.array([[1e308], [-1e308]]), r"columns \[0\]"),
        (np.empty((0, 3)), "at least one row"),
        (np.empty((3, 0)), "at least one row"),
        (np.array([1.0, 2.0, 3.0]), "at least one row"),
        (np.array([[1.0, np.nan], [2.0, 3.0]]), r"columns \[1\]"),
    ],
)
def test_fit_scaler_rejects_unusable_samples(
    fit: NDArray[np.float64], message: str
) -> None:
    """A constant or non-finite column, an empty sample and a vector cannot be fitted."""
    with pytest.raises(ValueError, match=message):
        fit_scaler(fit)


def test_apply_scaler_rejects_mismatched_constants() -> None:
    """The constants must hold one value for each column of the features."""
    features = np.ones((3, 4))
    with pytest.raises(ValueError, match="for each column"):
        apply_scaler(features, np.zeros(3), np.ones(3))
    with pytest.raises(ValueError, match="for each column"):
        apply_scaler(features, np.zeros(4), np.ones(3))
    with pytest.raises(ValueError, match="for each column"):
        apply_scaler(np.ones(4), np.zeros(4), np.ones(4))


@pytest.mark.parametrize(
    ("value", "mean", "std", "message"),
    [
        (np.nan, 0, 1, "features must be finite"),
        (1, np.inf, 1, "means must be finite"),
        (1, 0, np.inf, "finite and positive"),
        (1, 0, np.nan, "finite and positive"),
        (1, 0, 0, "finite and positive"),
        (1, 0, -1, "finite and positive"),
        (1e308, 0, 0.1, "scaled features must be finite"),
    ],
)
def test_apply_scaler_rejects_invalid_values(
    value: float, mean: float, std: float, message: str
) -> None:
    """Reject unusable inputs and arithmetic overflow before fitting or projection."""
    with pytest.raises(ValueError, match=message):
        apply_scaler([[value]], [mean], [std])
