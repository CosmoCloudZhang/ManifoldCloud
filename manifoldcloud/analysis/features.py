"""Build the 27 photometric features of each galaxy and scale them with one set of constants."""

from itertools import combinations

import numpy as np
from numpy.typing import ArrayLike, NDArray

from manifoldcloud.catalogue.harmonise import BANDS, MAG_COLUMNS

# Catalogue columns of the observed magnitudes and of their errors in ugrizy order. noise.OBSERVED_COLUMNS holds the same names with magnitude and error alternating.
MAGNITUDE_COLUMNS = [f"{column}_obs" for column in MAG_COLUMNS]
ERROR_COLUMNS = [f"{column}_err" for column in MAG_COLUMNS]
# Every pair of bands with the earlier band first: u-g, u-r, u-i, u-z, u-y, g-r and so on to z-y.
COLOUR_PAIRS = tuple(combinations(BANDS, 2))
FEATURE_NAMES = (
    *MAGNITUDE_COLUMNS,
    *ERROR_COLUMNS,
    *(f"{first}-{second}" for first, second in COLOUR_PAIRS),
)


def build_features(
    magnitudes: ArrayLike,
    errors: ArrayLike,
) -> tuple[NDArray[np.float64], tuple[str, ...]]:
    """Join six magnitudes, six errors and all fifteen colours into one feature matrix.

    Arguments
    ---------
    magnitudes : numpy.typing.ArrayLike
        Observed magnitudes in mag in ugrizy order, shape (rows, 6).
    errors : numpy.typing.ArrayLike
        Magnitude errors in mag in the same order, shape (rows, 6).

    Returns
    -------
    tuple[numpy.typing.NDArray[numpy.float64], tuple[str, ...]]
        The feature matrix, shape (rows, 27), and the names of its columns, which are FEATURE_NAMES.

    Raises
    ------
    ValueError
        An input does not have shape (rows, 6), the two inputs differ in rows, or a value is not finite.

    Notes
    -----
    Columns 0 to 5 are the magnitudes, 6 to 11 the errors and 12 to 26 the colours, each the earlier band minus the later band. The inputs enter unchanged, so a magnitude stored at its detection limit keeps that value and its error. The colours are differences of float64 values, which makes a sum such as (u-g) + (g-r) agree with u-r to rounding. Every colour is a combination of magnitude columns, so the matrix has rank at most 12.
    """
    magnitudes = np.asarray(magnitudes, dtype=np.float64)
    errors = np.asarray(errors, dtype=np.float64)
    bands = len(BANDS)
    for name, values in (("magnitudes", magnitudes), ("errors", errors)):
        if values.ndim != 2 or values.shape[1] != bands:
            raise ValueError(
                f"The {name} need shape (rows, {bands}) in the order "
                f"{''.join(BANDS)}, not {values.shape}."
            )
        if not np.isfinite(values).all():
            raise ValueError(f"The {name} hold values that are not finite.")
    if len(magnitudes) != len(errors):
        raise ValueError(
            f"There are {len(magnitudes)} rows of magnitudes and "
            f"{len(errors)} rows of errors."
        )
    
    features = np.empty((len(magnitudes), len(FEATURE_NAMES)), dtype=np.float64)
    features[:, :bands] = magnitudes
    features[:, bands:2 * bands] = errors
    for column, (first, second) in enumerate(COLOUR_PAIRS, start=2 * bands):
        features[:, column] = (
            magnitudes[:, BANDS.index(first)] - magnitudes[:, BANDS.index(second)]
        )
    return features, FEATURE_NAMES


def fit_scaler(features: ArrayLike) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Measure the mean and the standard deviation of every feature of the fit sample.

    Arguments
    ---------
    features : numpy.typing.ArrayLike
        Features of the fit sample, shape (rows, columns).

    Returns
    -------
    tuple[numpy.typing.NDArray[numpy.float64], numpy.typing.NDArray[numpy.float64]]
        The mean and the standard deviation of each column, each of shape (columns,).

    Raises
    ------
    ValueError
        The input is not a nonempty matrix, a column is constant, or the fitted statistics are non-finite or have a zero scale.

    Notes
    -----
    The standard deviation divides by the number of rows, not by one less. Both statistics are summed in float64 whatever the type of the input. Fit once, on the Diffsky fit sample, and pass the same two arrays to apply_scaler for every other sample of either catalogue.
    """
    features = np.asarray(features, dtype=np.float64)
    if features.ndim != 2 or features.size == 0:
        raise ValueError(
            "The fit sample needs shape (rows, columns) with at least one row "
            "and column, "
            f"not {features.shape}."
        )
    # Even a constant column can have a tiny positive std if its mean rounds.
    constant = features.min(axis=0) == features.max(axis=0)
    with np.errstate(over="ignore", invalid="ignore"):
        mean = features.mean(axis=0)
        std = features.std(axis=0)
    usable = ~constant & np.isfinite(mean) & np.isfinite(std) & (std > 0)
    unusable = np.flatnonzero(~usable)
    if unusable.size:
        raise ValueError(
            "Constant values, zero scale or non-finite statistics in columns "
            f"{unusable.tolist()} of the fit sample."
        )
    return mean, std


def apply_scaler(
    features: ArrayLike,
    mean: ArrayLike,
    std: ArrayLike,
) -> NDArray[np.float64]:
    """Subtract the fitted means and divide by the fitted standard deviations.

    Arguments
    ---------
    features : numpy.typing.ArrayLike
        Features of any sample, shape (rows, columns).
    mean : numpy.typing.ArrayLike
        Mean of each column from fit_scaler, shape (columns,).
    std : numpy.typing.ArrayLike
        Standard deviation of each column from fit_scaler, shape (columns,).

    Returns
    -------
    numpy.typing.NDArray[numpy.float64]
        Scaled features with the shape of the input.

    Raises
    ------
    ValueError
        The feature matrix and constants have incompatible shapes, a scale is
        non-positive, or a feature, constant or scaled result is non-finite.

    Notes
    -----
    Nothing is measured on the sample given here, so a sample other than the fit sample keeps its own offsets and spreads after scaling. The result is float64 and can be stored as float32 afterwards.
    """
    features = np.asarray(features, dtype=np.float64)
    mean = np.asarray(mean, dtype=np.float64)
    std = np.asarray(std, dtype=np.float64)
    if (
        features.ndim != 2
        or mean.shape != features.shape[1:]
        or std.shape != mean.shape
    ):
        raise ValueError(
            f"Features of shape {features.shape} need a mean and a standard "
            f"deviation for each column, not shapes {mean.shape} and {std.shape}."
        )
    if not np.isfinite(features).all():
        raise ValueError("The features must be finite.")
    if not np.isfinite(mean).all():
        raise ValueError("The fitted means must be finite.")
    if not (np.isfinite(std).all() and (std > 0).all()):
        raise ValueError("The fitted standard deviations must be finite and positive.")
    with np.errstate(over="ignore"):
        scaled = (features - mean) / std
    if not np.isfinite(scaled).all():
        raise ValueError("The scaled features must be finite.")
    return scaled
