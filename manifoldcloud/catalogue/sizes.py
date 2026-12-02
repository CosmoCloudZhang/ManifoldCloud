"""Convert and combine projected galaxy half-light axes for photometric noise."""

import numpy as np
from astropy.cosmology import FLRW
from numpy.typing import ArrayLike, NDArray

ARCSEC_PER_RADIAN = 206264.806
SIZE_RULE = "flux_weighted_quadrature"


def to_arcsec(
    kpc: ArrayLike,
    redshift: ArrayLike,
    cosmology: FLRW,
) -> NDArray[np.float64] | np.float64:
    """Convert physical kpc to arcsec at positive, finite true redshift.

    Arguments
    ---------
    kpc : numpy.typing.ArrayLike
        Nonnegative physical radii in kpc, supplied as a scalar or an array.
    redshift : numpy.typing.ArrayLike
        Positive dimensionless true redshift, with shape broadcastable to the radii.
    cosmology : astropy.cosmology.FLRW
        Cosmology supplying angular-diameter distances in kpc.

    Returns
    -------
    numpy.typing.NDArray[numpy.float64] | numpy.float64
        Angular radii in arcseconds with the broadcast shape.

    Raises
    ------
    ValueError
        A radius is negative or nonfinite, or a redshift is nonpositive or nonfinite.
    """
    size = np.asarray(kpc, dtype=float)
    z = np.asarray(redshift, dtype=float)
    if np.any(~np.isfinite(size) | (size < 0)):
        raise ValueError("Physical sizes must be finite and nonnegative")
    if np.any(~np.isfinite(z) | (z <= 0)):
        raise ValueError("Angular sizes require a positive finite true redshift")
    distance = cosmology.angular_diameter_distance(z).to_value("kpc")
    return ARCSEC_PER_RADIAN * size / distance


def diffsky_axes(
    r50: ArrayLike,
    alpha: ArrayLike,
    beta: ArrayLike,
    redshift: ArrayLike,
    cosmology: FLRW,
) -> tuple[NDArray[np.float64] | np.float64, NDArray[np.float64] | np.float64]:
    """Convert Diffsky r50 and beta/alpha to half-light major and minor axes.

    Arguments
    ---------
    r50 : numpy.typing.ArrayLike
        Projected component half-light radius in kpc, supplied as a scalar or an array.
    alpha : numpy.typing.ArrayLike
        Diffsky major-axis shape parameter, broadcastable to r50.
    beta : numpy.typing.ArrayLike
        Diffsky minor-axis shape parameter in the same units as alpha and broadcastable to r50.
    redshift : numpy.typing.ArrayLike
        Positive dimensionless true redshift, broadcastable to r50.
    cosmology : astropy.cosmology.FLRW
        Cosmology for the angular-diameter distance conversion.

    Returns
    -------
    tuple
        Major and minor half-light axes in arcseconds, in that order, with the broadcast shape. A missing component has two zero axes.

    Raises
    ------
    ValueError
        A projected axis or a radius is invalid, or the true redshift is nonpositive or nonfinite.
    """
    r50, alpha, beta = np.broadcast_arrays(*(
        np.asarray(value, dtype=float)
        for value in (r50, alpha, beta)
    ))
    absent = (r50 == 0) & (alpha == 0) & (beta == 0)
    valid = (
        np.isfinite(alpha)
        & np.isfinite(beta)
        & (alpha > 0)
        & (beta >= 0)
        & (beta <= alpha)
    )
    if np.any(~(absent | valid)):
        raise ValueError(
            "Diffsky axes require 0 <= beta <= alpha and positive alpha for a present component"
        )
    ratio = np.divide(beta, alpha, out=np.zeros_like(alpha), where=~absent)
    major = to_arcsec(r50, redshift, cosmology)
    return major, major * ratio


def combine_axes(
    a_disk: ArrayLike,
    b_disk: ArrayLike,
    a_bulge: ArrayLike,
    b_bulge: ArrayLike,
    bulge_frac: ArrayLike,
    *,
    bulge_only: ArrayLike | None = None,
) -> tuple[NDArray[np.float64] | np.float64, NDArray[np.float64] | np.float64]:
    """Combine half-light axes in quadrature using their component flux shares.

    Arguments
    ---------
    a_disk : numpy.typing.ArrayLike
        Disk major half-light axis in arcseconds, as a scalar or an array.
    b_disk : numpy.typing.ArrayLike
        Disk minor half-light axis in arcseconds, broadcastable to a_disk.
    a_bulge : numpy.typing.ArrayLike
        Bulge major half-light axis in arcseconds, broadcastable to a_disk.
    b_bulge : numpy.typing.ArrayLike
        Bulge minor half-light axis in arcseconds, broadcastable to a_disk.
    bulge_frac : numpy.typing.ArrayLike
        Dimensionless bulge flux share, broadcastable to the axes.
    bulge_only : numpy.typing.ArrayLike | None, default None
        Boolean mask, broadcastable to the axes, that assigns unit bulge weight to the marked rows. None uses the supplied fractions throughout.

    Returns
    -------
    tuple
        Combined major and minor half-light axes in arcseconds, with the broadcast shape.

    Raises
    ------
    ValueError
        A flux share is nonfinite or outside [0, 1], or a contributing component has invalid axes.
    """
    fraction = np.asarray(bulge_frac, dtype=float)
    if bulge_only is not None:
        fraction = np.where(bulge_only, 1.0, fraction)
    if np.any(~np.isfinite(fraction) | (fraction < 0) | (fraction > 1)):
        raise ValueError("Bulge flux fractions must be between zero and one")
    
    disk = _weighted_axes(a_disk, b_disk, 1 - fraction)
    bulge = _weighted_axes(a_bulge, b_bulge, fraction)
    return np.hypot(disk[0], bulge[0]), np.hypot(disk[1], bulge[1])


def _weighted_axes(
    major: ArrayLike,
    minor: ArrayLike,
    weight: NDArray[np.float64] | np.float64,
) -> tuple[NDArray[np.float64] | np.float64, NDArray[np.float64] | np.float64]:
    """Scale contributing component axes by the square root of the flux share.

    Arguments
    ---------
    major : numpy.typing.ArrayLike
        Major half-light axis in arcseconds, as a scalar or an array.
    minor : numpy.typing.ArrayLike
        Minor half-light axis in arcseconds, broadcastable to the major axis.
    weight : numpy.typing.NDArray[numpy.float64] | numpy.float64
        Dimensionless component flux share, broadcastable to the axes.

    Returns
    -------
    tuple
        Weighted major and minor axes in arcseconds, with the broadcast shape.

    Raises
    ------
    ValueError
        A contributing axis is nonfinite or the contributing axes fail 0 <= minor <= major.
    """
    # A sentinel for an unused component contributes zero regardless of its value.
    major = np.where(weight > 0, np.asarray(major, dtype=float), 0)
    minor = np.where(weight > 0, np.asarray(minor, dtype=float), 0)
    if np.any(
        ~np.isfinite(major) | ~np.isfinite(minor) | (minor < 0) | (minor > major)
    ):
        raise ValueError(
            "Contributing component axes must be finite with 0 <= minor <= major"
        )
    scale = np.sqrt(weight)
    return scale * major, scale * minor


def bulge_flux_fraction(
    mag_bulge: ArrayLike,
    mag_disk: ArrayLike,
    mag_knots: ArrayLike,
) -> NDArray[np.float64] | np.float64:
    """Return the i-band bulge flux share, with knots counted as disk flux.

    Arguments
    ---------
    mag_bulge : numpy.typing.ArrayLike
        Bulge i-band magnitude in mag, as a scalar or an array.
    mag_disk : numpy.typing.ArrayLike
        Disk i-band magnitude in mag, broadcastable to the bulge magnitudes.
    mag_knots : numpy.typing.ArrayLike
        Star-forming knots' i-band magnitude in mag, broadcastable to the bulge magnitudes. Positive infinity marks an absent component in any input.

    Returns
    -------
    numpy.typing.NDArray[numpy.float64] | numpy.float64
        Dimensionless fraction of the total flux from the bulge, with the broadcast shape.

    Raises
    ------
    ValueError
        The brightest component magnitude in a row is nonfinite.
    """
    components = np.broadcast_arrays(*(
        np.asarray(magnitude, dtype=float)
        for magnitude in (mag_bulge, mag_disk, mag_knots)
    ))
    brightest = np.minimum.reduce(components)
    if np.any(~np.isfinite(brightest)):
        raise ValueError(
            "Component magnitudes require finite total flux and no NaN or -inf"
        )
    # Normalize by the brightest component, so a common zero-point cancels.
    bulge, disk, knots = (
        10 ** (-0.4 * (magnitude - brightest))
        for magnitude in components
    )
    return bulge / (bulge + disk + knots)
