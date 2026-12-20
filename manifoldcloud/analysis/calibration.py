"""Weight reference galaxies by cell so that their redshifts predict the redshift distribution of a target sample."""

import operator

import numpy as np
from numpy.typing import ArrayLike, NDArray


def _cell_counts(
    labels: ArrayLike,
    cells: int,
    sample: str,
) -> tuple[NDArray[np.int64], NDArray[np.int64]]:
    """Check the cell labels of one sample and count its galaxies in every cell.

    Arguments
    ---------
    labels : numpy.typing.ArrayLike
        Cell label of each galaxy, shape (galaxies,).
    cells : int
        Number of cells, so that valid labels run from 0 to cells - 1.
    sample : str
        Name of the sample for error messages, reference or target.

    Returns
    -------
    tuple[numpy.typing.NDArray[numpy.int64], numpy.typing.NDArray[numpy.int64]]
        The labels as 64-bit integers, shape (galaxies,), and the number of galaxies in each cell, shape (cells,).

    Raises
    ------
    ValueError
        The labels are not a one-dimensional array of integers, or a label lies outside 0 to cells - 1.
    """
    labels = np.asarray(labels)
    if labels.ndim != 1 or labels.dtype.kind not in "iu":
        raise ValueError(
            f"The {sample} labels must be a one-dimensional array of integers, "
            f"not {labels.dtype} values of shape {labels.shape}."
        )
    if labels.size and not (0 <= labels.min() and labels.max() < cells):
        raise ValueError(
            f"The {sample} labels must lie between 0 and {cells - 1}, "
            f"not between {labels.min()} and {labels.max()}."
        )
    labels = labels.astype(np.int64, copy=False)
    return labels, np.bincount(labels, minlength=cells)


def calibration_weights(
    reference_labels: ArrayLike,
    target_labels: ArrayLike,
    cells: int,
) -> tuple[NDArray[np.float64], NDArray[np.int64], NDArray[np.int64], float]:
    """Give each reference galaxy the weight that makes its cell count as much as the cell's share of the target.

    Arguments
    ---------
    reference_labels : numpy.typing.ArrayLike
        Cell label of each reference galaxy, integers from 0 to cells - 1, shape (reference galaxies,).
    target_labels : numpy.typing.ArrayLike
        Cell label of each target galaxy, integers from 0 to cells - 1, shape (target galaxies,).
    cells : int
        Number of cells.

    Returns
    -------
    tuple[numpy.typing.NDArray[numpy.float64], numpy.typing.NDArray[numpy.int64], numpy.typing.NDArray[numpy.int64], float]
        The weight of each reference galaxy, shape (reference galaxies,). The number of reference galaxies in each cell, shape (cells,). The number of target galaxies in each cell, shape (cells,). The uncovered mass, which is the fraction of target galaxies in cells without a reference galaxy.

    Raises
    ------
    TypeError
        The number of cells is not an integer.
    ValueError
        The number of cells is below one, the target sample is empty, or the labels of either sample are not one-dimensional integers from 0 to cells - 1.

    Notes
    -----
    With D_c reference and T_c target galaxies in cell c and N_T target galaxies in all, a reference galaxy of cell c has the weight w = T_c / (N_T D_c). The weights of a cell then sum to its target share T_c / N_T whatever its reference count, so a cell with one reference galaxy gives that galaxy the whole share and a cell without target galaxies gives its reference galaxies zero. No cell is dropped for a low count. The weights sum to one minus the uncovered mass and are not rescaled to one. The function takes labels only, so no redshift of either sample can change the weights.
    """
    cells = operator.index(cells)
    if cells < 1:
        raise ValueError(f"There must be at least one cell, not {cells}.")
    if np.size(target_labels) == 0:
        raise ValueError(
            "The target sample is empty, so its cell shares are undefined."
        )
    reference_labels, reference_counts = _cell_counts(
        reference_labels, cells, "reference"
    )
    _, target_counts = _cell_counts(target_labels, cells, "target")
    
    # The product of two counts is exact in integers, which leaves one rounding in the division.
    total = target_counts.sum()
    covered = reference_counts > 0
    cell_weights = np.zeros(cells, dtype=np.float64)
    cell_weights[covered] = target_counts[covered] / (total * reference_counts[covered])
    uncovered = float(target_counts[~covered].sum() / total)
    return cell_weights[reference_labels], reference_counts, target_counts, uncovered


def _weighted(
    redshifts: ArrayLike,
    weights: ArrayLike,
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Check the reference redshifts and their weights and return both as float64.

    Arguments
    ---------
    redshifts : numpy.typing.ArrayLike
        Redshift of each reference galaxy, shape (reference galaxies,).
    weights : numpy.typing.ArrayLike
        Weight of each reference galaxy from calibration_weights, with the same shape.

    Returns
    -------
    tuple[numpy.typing.NDArray[numpy.float64], numpy.typing.NDArray[numpy.float64]]
        The redshifts and the weights, each of shape (reference galaxies,).

    Raises
    ------
    ValueError
        The two inputs are not one-dimensional with one shape, a redshift is not finite, or a weight is negative or not finite.
    """
    redshifts = np.asarray(redshifts, dtype=np.float64)
    weights = np.asarray(weights, dtype=np.float64)
    if redshifts.ndim != 1 or redshifts.shape != weights.shape:
        raise ValueError(
            "The redshifts and the weights need one value for each reference "
            f"galaxy, not shapes {redshifts.shape} and {weights.shape}."
        )
    if not np.isfinite(redshifts).all():
        raise ValueError("A reference redshift is not finite.")
    if not (np.isfinite(weights).all() and (weights >= 0).all()):
        raise ValueError("A weight is negative or not finite.")
    return redshifts, weights


def predicted_mean(redshifts: ArrayLike, weights: ArrayLike) -> float:
    """Sum the weighted reference redshifts.

    Arguments
    ---------
    redshifts : numpy.typing.ArrayLike
        Redshift of each reference galaxy, shape (reference galaxies,).
    weights : numpy.typing.ArrayLike
        Weight of each reference galaxy from calibration_weights, with the same shape.

    Returns
    -------
    float
        The sum of weight times redshift over the reference galaxies.

    Raises
    ------
    ValueError
        The two inputs are not one-dimensional with one shape, a redshift is not finite, or a weight is negative or not finite.

    Notes
    -----
    The weights sum to one minus the uncovered mass and the sum is not divided by their total. Without uncovered mass it is the predicted mean redshift of the target. With uncovered mass it is the part of that mean which the covered cells supply, and mean_bounds gives the range of the full mean.
    """
    redshifts, weights = _weighted(redshifts, weights)
    return float(np.sum(weights * redshifts))


def mean_bounds(
    covered_mean: float,
    uncovered: float,
    lower: float,
    upper: float,
) -> tuple[float, float]:
    """Bound the mean redshift of the target when some of its mass has no reference galaxy.

    Arguments
    ---------
    covered_mean : float
        Weighted redshift sum from predicted_mean.
    uncovered : float
        Uncovered mass from calibration_weights, between 0 and 1.
    lower : float
        Lowest redshift a target galaxy can have, selection.z_min for the gold sample.
    upper : float
        Highest redshift a target galaxy can have, selection.z_max for the gold sample.

    Returns
    -------
    tuple[float, float]
        The lowest and the highest mean redshift that the target can have.

    Raises
    ------
    ValueError
        An input or bound is non-finite, the uncovered mass lies outside 0 to 1,
        or the lower limit exceeds the upper limit.

    Notes
    -----
    The uncovered galaxies can lie anywhere between the two limits, so they add between lower times uncovered and upper times uncovered to the weighted sum. With the gold limits 0 and 3 the bounds are the sum itself and the sum plus three times the uncovered mass. The two bounds coincide when nothing is uncovered.
    """
    if not np.isfinite([covered_mean, uncovered, lower, upper]).all():
        raise ValueError(
            "The covered contribution, uncovered mass and limits must be finite."
        )
    if not 0 <= uncovered <= 1:
        raise ValueError(
            f"The uncovered mass must lie between 0 and 1, not {uncovered}."
        )
    if not lower <= upper:
        raise ValueError(f"The lower limit {lower} exceeds the upper limit {upper}.")
    bounds = covered_mean + lower * uncovered, covered_mean + upper * uncovered
    if not np.isfinite(bounds).all():
        raise ValueError("The mean bounds must be finite.")
    return bounds


def predicted_cdf(
    redshifts: ArrayLike,
    weights: ArrayLike,
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Return the steps of the predicted cumulative redshift distribution.

    Arguments
    ---------
    redshifts : numpy.typing.ArrayLike
        Redshift of each reference galaxy, shape (reference galaxies,).
    weights : numpy.typing.ArrayLike
        Weight of each reference galaxy from calibration_weights, with the same shape.

    Returns
    -------
    tuple[numpy.typing.NDArray[numpy.float64], numpy.typing.NDArray[numpy.float64]]
        The distinct redshifts that carry weight in increasing order, and the cumulative weight at and below each of them, both of shape (steps,).

    Raises
    ------
    ValueError
        The two inputs are not one-dimensional with one shape, a redshift is not finite, or a weight is negative or not finite.

    Notes
    -----
    Galaxies with equal redshifts make one step with their combined weight, and galaxies of zero weight make no step. The last cumulative weight is one minus the uncovered mass and is not rescaled to one. At a redshift inside the limits of the target the full distribution then lies between the cumulative weight and that weight plus the uncovered mass. Both arrays are empty when every target galaxy is uncovered. The cumulative weights are a running sum in float64, whose rounding error grows with the number of steps: it reached 5e-11 at the last step for the 4,334,772 gold galaxies of Diffsky in one cell.
    """
    redshifts, weights = _weighted(redshifts, weights)
    carries = weights > 0
    steps, step_of_galaxy = np.unique(redshifts[carries], return_inverse=True)
    mass = np.bincount(step_of_galaxy, weights=weights[carries], minlength=steps.size)
    # Empty weighted bincounts may be integer arrays when no mass is covered.
    return steps, np.cumsum(mass, dtype=np.float64)


def predicted_histogram(
    redshifts: ArrayLike,
    weights: ArrayLike,
    edges: ArrayLike,
) -> NDArray[np.float64]:
    """Sum the weights of the reference galaxies in each redshift interval, for plots.

    Arguments
    ---------
    redshifts : numpy.typing.ArrayLike
        Redshift of each reference galaxy, shape (reference galaxies,).
    weights : numpy.typing.ArrayLike
        Weight of each reference galaxy from calibration_weights, with the same shape.
    edges : numpy.typing.ArrayLike
        Increasing interval edges in redshift, shape (intervals + 1,).

    Returns
    -------
    numpy.typing.NDArray[numpy.float64]
        Predicted probability mass in each interval, shape (intervals,).

    Raises
    ------
    ValueError
        The redshifts and weights are not one-dimensional with one shape, a redshift is not finite, a weight is negative or not finite, or the edges are not at least two increasing values.

    Notes
    -----
    Each interval includes its lower edge and the last interval includes its upper edge as well. A galaxy outside the edges is not counted, so the masses sum to one minus the uncovered mass only if the edges span every weighted redshift. The masses are not divided by the interval widths. Take means and cumulative distributions from predicted_mean and predicted_cdf, which use the individual redshifts.
    """
    redshifts, weights = _weighted(redshifts, weights)
    edges = np.asarray(edges, dtype=np.float64)
    if edges.ndim != 1 or edges.size < 2 or not np.all(np.diff(edges) > 0):
        raise ValueError("The edges must be at least two increasing redshifts.")
    mass, _ = np.histogram(redshifts, bins=edges, weights=weights)
    return mass
