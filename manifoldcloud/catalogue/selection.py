"""Compute lensing quantities and select the Rubin Year 1 gold sample."""

from collections.abc import Iterator
from types import SimpleNamespace

import numpy as np
import pandas as pd
from numpy.typing import ArrayLike, NDArray
from photerr import LsstErrorModel

from manifoldcloud.catalogue.noise import make_noise_model

# Radial second moments of exponential and de Vaucouleurs profiles, respectively.
DISK_RADIUS_FACTOR = 1.46
BULGE_RADIUS_FACTOR = 4.66
# The coefficients a, b and c of equation 13 of Chang et al. (2013), and the intrinsic shape noise σ_ε of their equation 9.
SHAPE_COEFFICIENTS = (1.58, 5.03, 0.39)
INTRINSIC_SHAPE_NOISE = 0.26
LENSING_BANDS = ("r", "i")
LENSING_COLUMNS = ("snr", "resolution", "shape_noise")


def second_moment_radius(table: pd.DataFrame) -> NDArray[np.float64]:
    """Return the flux-weighted second-moment radius in arcseconds.

    Arguments
    ---------
    table : pandas.DataFrame
        Galaxy rows with disk and bulge major and minor half-light axes in arcseconds and a dimensionless bulge flux fraction.

    Returns
    -------
    numpy.typing.NDArray[numpy.float64]
        Second-moment radius in arcseconds for each galaxy, shape (rows,).

    Notes
    -----
    The disk and bulge factors follow the radial second moments of exponential and de Vaucouleurs profiles, respectively.
    """
    fraction = table["bulge_frac"].to_numpy(dtype=np.float64)
    variance = np.zeros(len(table), dtype=np.float64)
    for component, weight, factor in (
        ("disk", 1 - fraction, DISK_RADIUS_FACTOR),
        ("bulge", fraction, BULGE_RADIUS_FACTOR),
    ):
        major = table[f"a_{component}"].to_numpy(dtype=np.float64)
        minor = table[f"b_{component}"].to_numpy(dtype=np.float64)
        active = weight > 0
        variance[active] += factor**2 * weight[active] * major[active] * minor[active]
    return np.sqrt(variance)


def signal_to_noise(magnitude_error: ArrayLike) -> NDArray[np.float64] | np.float64:
    """Invert photerr's magnitude-error relation for a single band.

    Arguments
    ---------
    magnitude_error : numpy.typing.ArrayLike
        Magnitude uncertainty in mag, supplied as a scalar or an array of any shape.

    Returns
    -------
    numpy.typing.NDArray[numpy.float64] | numpy.float64
        Dimensionless flux signal-to-noise ratio with the input shape.
    """
    error = np.asarray(magnitude_error, dtype=np.float64)
    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
        return 1 / (10 ** (0.4 * error) - 1)


def seeing(model: LsstErrorModel | SimpleNamespace) -> dict[str, float]:
    """Return the model's r and i full widths at half maximum in arcseconds.

    Arguments
    ---------
    model : photerr.LsstErrorModel | types.SimpleNamespace
        Model or fixture exposing the band-dependent seeing in params.theta.

    Returns
    -------
    dict[str, float]
        Seeing full width at half maximum in arcseconds, keyed by band.
    """
    return {band: model.params.theta[f"mag_{band}"] for band in LENSING_BANDS}


def lensing_quantities(
    table: pd.DataFrame,
    model: LsstErrorModel | SimpleNamespace | None = None,
) -> pd.DataFrame:
    """Add the combined signal-to-noise ratio, squared size ratio and shear noise.

    Arguments
    ---------
    table : pandas.DataFrame
        Galaxy rows with r and i observed magnitudes and errors in mag, component axes in arcseconds and dimensionless bulge flux fractions.
    model : photerr.LsstErrorModel | types.SimpleNamespace | None, default None
        Photometry model or fixture supplying r and i seeing. None creates the Rubin Year 1 model.

    Returns
    -------
    pandas.DataFrame
        Original rows with dimensionless float32 snr, resolution and shape_noise columns.

    Notes
    -----
    The two-band combination follows SOMZCloud/DATASET/Y1/OBSERVE.py with co-added photometry. The shear noise uses equation 13 of Chang et al. (2013). In the notation of Zhang et al. (2026) the three quantities are μ, η and σ_γ. They are stored in the columns snr, resolution and shape_noise.
    """
    model = make_noise_model() if model is None else model
    radius_squared = second_moment_radius(table)**2
    flux_weighted = np.zeros(len(table), dtype=np.float64)
    weights = np.zeros_like(flux_weighted)
    psf_weighted = np.zeros_like(flux_weighted)
    shape_signal_squared = np.zeros_like(flux_weighted)
    a, b, c = SHAPE_COEFFICIENTS
    
    # Weight band flux and seeing by inverse flux variance, and sum the squared shape signals.
    with np.errstate(divide="ignore", invalid="ignore", over="ignore", under="ignore"):
        for band, fwhm in seeing(model).items():
            psf_squared = (fwhm / (2 * np.sqrt(np.log(2))))**2
            snr = signal_to_noise(table[f"mag_{band}_err"])
            flux = 10 ** (-0.4 * table[f"mag_{band}_obs"].to_numpy(dtype=np.float64))
            error = flux / snr
            weight = np.divide(1, error**2, out=np.zeros_like(error), where=flux != 0)
            flux_weighted += flux * weight
            weights += weight
            psf_weighted += psf_squared * weight
            shape_signal = snr / (1 + (b * psf_squared / radius_squared)**c)
            shape_signal_squared += np.where(flux > 0, shape_signal**2, 0)
        
        # Form the combined measurements and flag undefined shape noise.
        snr = np.divide(
            flux_weighted,
            np.sqrt(weights),
            out=np.zeros_like(weights),
            where=weights != 0,
        )
        resolution = np.divide(
            radius_squared * weights,
            psf_weighted,
            out=np.zeros_like(weights),
            where=psf_weighted != 0,
        )
        shape_noise = a / np.sqrt(shape_signal_squared)
        shape_noise[(radius_squared == 0) | (weights == 0)] = np.inf
        return table.assign(
            snr=snr.astype(np.float32),
            resolution=resolution.astype(np.float32),
            shape_noise=shape_noise.astype(np.float32),
        )


def _remaining(
    table: pd.DataFrame,
    config: SimpleNamespace,
) -> Iterator[tuple[str, NDArray[np.bool_]]]:
    """Apply the strict cuts in order and yield the cumulative mask after each one.

    Arguments
    ---------
    table : pandas.DataFrame
        Galaxy rows with observed i magnitude in mag, true redshift and dimensionless lensing measurements.
    config : types.SimpleNamespace
        Selection thresholds and Rubin Year 1 faint limit.

    Yields
    ------
    tuple[str, numpy.typing.NDArray[numpy.bool_]]
        Criterion name and mask of shape (rows,). The same mask is updated in place at each step.
    """
    limits = config.selection
    keep = table["mag_i_obs"].between(
        limits.i_min,
        config.cuts.year1_i,
        inclusive="neither",
    ).to_numpy(copy=True)
    yield "mag_i_obs", keep
    keep &= table["z_true"].between(
        limits.z_min,
        limits.z_max,
        inclusive="neither",
    ).to_numpy()
    yield "z_true", keep
    for column, limit in (
        ("snr", limits.snr_min),
        ("resolution", limits.resolution_min),
    ):
        values = table[column].to_numpy()
        keep &= np.isfinite(values) & (values > limit)
        yield column, keep


def select(table: pd.DataFrame, config: SimpleNamespace) -> pd.DataFrame:
    """Add a flag for galaxies passing the four gold-sample cuts.

    Arguments
    ---------
    table : pandas.DataFrame
        Galaxy rows with observed i magnitude, true redshift and lensing measurements.
    config : types.SimpleNamespace
        Selection thresholds and Rubin Year 1 faint limit.

    Returns
    -------
    pandas.DataFrame
        Original rows with a Boolean gold column.
    """
    for _, keep in _remaining(table, config):
        pass
    return table.assign(gold=keep)


def selection_steps(table: pd.DataFrame, config: SimpleNamespace) -> dict[str, int]:
    """Return the cumulative count after each gold-sample cut.

    Arguments
    ---------
    table : pandas.DataFrame
        Galaxy rows with observed i magnitude, true redshift and lensing measurements.
    config : types.SimpleNamespace
        Selection thresholds and Rubin Year 1 faint limit.

    Returns
    -------
    dict[str, int]
        Number of retained rows at each named cut.
    """
    return {
        column: int(np.count_nonzero(keep))
        for column, keep in _remaining(table, config)
    }


def shear_check(table: pd.DataFrame, config: SimpleNamespace) -> NDArray[np.bool_]:
    """Find gold galaxies with finite shear noise below the source limit.

    Arguments
    ---------
    table : pandas.DataFrame
        Galaxy rows with gold membership and dimensionless shear noise.
    config : types.SimpleNamespace
        Source settings containing the shear-noise limit.

    Returns
    -------
    numpy.typing.NDArray[numpy.bool_]
        Mask of shape (rows,) for the shear-noise check.
    """
    noise = table["shape_noise"].to_numpy()
    gold = table["gold"].to_numpy(dtype=bool)
    return gold & np.isfinite(noise) & (noise < config.source.shape_noise_max)


def effective_density(shape_noise: ArrayLike, area_arcmin2: float) -> float:
    """Return the effective number of galaxies per square arcminute.

    Arguments
    ---------
    shape_noise : numpy.typing.ArrayLike
        Dimensionless shear noise σ_γ for each selected galaxy, shape (rows,).
    area_arcmin2 : float
        Sky area in square arcminutes.

    Returns
    -------
    float
        Sum of the weights divided by the sky area, in galaxies per square arcminute.

    Notes
    -----
    Equation 9 of Chang et al. (2013) weights each galaxy by the intrinsic shape variance divided by the sum of the intrinsic and measured shape variances.
    """
    intrinsic_variance = INTRINSIC_SHAPE_NOISE**2
    variance = np.asarray(shape_noise, dtype=np.float64)**2
    return float(
        np.sum(intrinsic_variance / (intrinsic_variance + variance)) / area_arcmin2
    )
