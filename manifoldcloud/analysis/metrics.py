"""Summarise a population prediction and optionally score a Diffsky holdout."""

import numpy as np
from numpy.typing import ArrayLike, NDArray

from manifoldcloud.analysis.calibration import (
    calibration_weights,
    mean_bounds,
    predicted_cdf,
    predicted_histogram,
    predicted_mean,
)

_EDGES = np.arange(61, dtype=np.float64) / 20
# Allow the accumulated float64 rounding in a CDF with millions of steps.
_MASS_TOLERANCE = 1e-9


def _checked_cdf(
    steps: ArrayLike, cumulative: ArrayLike
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Validate a full empirical CDF without rescaling its weights.

    Arguments
    ---------
    steps : numpy.typing.ArrayLike
        Ordered redshifts in the gold range from 0 to 3.
    cumulative : numpy.typing.ArrayLike
        Cumulative probability at each step, ending at one to rounding precision.

    Returns
    -------
    tuple[numpy.ndarray, numpy.ndarray]
        Checked steps and cumulative probabilities as float64 vectors.
    """
    x = np.asarray(steps, dtype=np.float64)
    y = np.asarray(cumulative, dtype=np.float64)
    if x.ndim != 1 or x.shape != y.shape or not x.size:
        raise ValueError(
            "A full CDF needs paired, nonempty vectors of steps and masses."
        )
    if not (np.isfinite(x).all() and np.isfinite(y).all()):
        raise ValueError("CDF steps and masses must be finite.")
    if x[0] < 0 or x[-1] > 3 or (np.diff(x) < 0).any():
        raise ValueError("CDF steps must be ordered in [0, 3].")
    if y[0] < 0 or (np.diff(y) < 0).any() or abs(y[-1] - 1) > _MASS_TOLERANCE:
        raise ValueError("Cumulative masses must rise from zero to one.")
    return x, y


def cdf_gaps(
    steps_a: ArrayLike,
    cumulative_a: ArrayLike,
    steps_b: ArrayLike,
    cumulative_b: ArrayLike,
) -> tuple[float, float]:
    """Return the largest and integrated absolute gaps between two full CDFs.

    Arguments
    ---------
    steps_a : numpy.typing.ArrayLike
        Ordered redshifts of the first distribution.
    cumulative_a : numpy.typing.ArrayLike
        Cumulative probabilities at the first distribution's steps.
    steps_b : numpy.typing.ArrayLike
        Ordered redshifts of the second distribution.
    cumulative_b : numpy.typing.ArrayLike
        Cumulative probabilities at the second distribution's steps.

    Returns
    -------
    tuple[float, float]
        Maximum absolute difference and integral of the absolute difference over the gold redshift range.

    Notes
    -----
    At each distinct redshift, include every jump there in both CDFs. The
    resulting gap is constant up to the next redshift, including across ties.
    """
    a, fa = _checked_cdf(steps_a, cumulative_a)
    b, fb = _checked_cdf(steps_b, cumulative_b)
    points = np.union1d(a, b)
    left = np.r_[0.0, fa][np.searchsorted(a, points, side="right")]
    right = np.r_[0.0, fb][np.searchsorted(b, points, side="right")]
    gap = np.abs(left - right)
    return float(gap.max()), float(np.sum(gap * np.diff(points, append=3.0)))


def _effective(counts: NDArray[np.int64]) -> float:
    """Return the reciprocal sum of squared cell shares, or zero for no rows.

    Arguments
    ---------
    counts : numpy.ndarray
        Number of galaxies assigned to each cell in one sample.

    Returns
    -------
    float
        Effective number of occupied cells.
    """
    total = counts.sum()
    if not total:
        return 0.0
    return float(1 / np.sum((counts / total) ** 2))


def _cell_cumulative(
    labels: NDArray[np.int64], redshifts: NDArray[np.float64], cells: int
) -> NDArray[np.int64]:
    """Count rows at or below each of the 59 interior edges, by cell.

    Arguments
    ---------
    labels : numpy.ndarray
        Integer cell number of each galaxy, starting at zero.
    redshifts : numpy.ndarray
        Redshifts in label order.
    cells : int
        Total number of cells, including empty cells.

    Returns
    -------
    numpy.ndarray
        Cumulative counts with shape (cells, 59), at redshifts 0.05 to 2.95 in steps of 0.05.
    """
    edges = _EDGES[1:-1]
    width = edges.size + 1
    # A row first contributes at the edge equal to or above its redshift.
    first = np.searchsorted(edges, redshifts, side="left")
    bins = np.bincount(labels * width + first, minlength=cells * width)
    return np.cumsum(bins.reshape(cells, width)[:, :-1], axis=1)


def _grid_score(
    reference_labels: NDArray[np.int64],
    redshifts: NDArray[np.float64],
    target_labels: NDArray[np.int64],
    truth: NDArray[np.float64],
    reference_counts: NDArray[np.int64],
    target_counts: NDArray[np.int64],
) -> float:
    """Mean squared error of the cell CDF over held-out rows and interior edges.

    Arguments
    ---------
    reference_labels : numpy.ndarray
        Cell assignments of the Diffsky calibration sample.
    redshifts : numpy.ndarray
        Reference redshifts in calibration order.
    target_labels : numpy.ndarray
        Cell assignments of held-out Diffsky galaxies, each in a populated reference cell.
    truth : numpy.ndarray
        Held-out redshifts in target order.
    reference_counts : numpy.ndarray
        Number of calibration galaxies in each cell.
    target_counts : numpy.ndarray
        Number of held-out galaxies in each cell.

    Returns
    -------
    float
        Squared difference between each cell forecast and the observed indicator, averaged over galaxies and 59 edges.
    """
    cells = reference_counts.size
    used = target_counts > 0
    reference = _cell_cumulative(reference_labels, redshifts, cells)
    observed = _cell_cumulative(target_labels, truth, cells)[used]
    forecast = reference[used] / reference_counts[used, None]
    # At each edge the indicator is one for 'observed' rows in this cell.
    # Summing the two possible squared errors avoids an N_target × 59 array.
    error = observed * (1 - forecast) ** 2
    error += (target_counts[used, None] - observed) * forecast**2
    return float(error.sum() / (truth.size * forecast.shape[1]))


def evaluate(
    reference_labels: ArrayLike,
    redshifts: ArrayLike,
    target_labels: ArrayLike,
    cells: int,
    truth: ArrayLike | None = None,
) -> tuple[dict[str, int | float | list[float] | None], dict[str, NDArray]]:
    """Predict from reference redshifts and cell assignments on gold rows.

    Arguments
    ---------
    reference_labels : numpy.typing.ArrayLike
        Integer cell assigned to each reference galaxy.
    redshifts : numpy.typing.ArrayLike
        Diffsky calibration redshifts in reference label order.
    target_labels : numpy.typing.ArrayLike
        Integer cell assigned to each target galaxy.
    cells : int
        Total number of cells, including any with no assignments.
    truth : numpy.typing.ArrayLike or None, default None
        Optional validation redshifts for the Diffsky rehearsal.

    Returns
    -------
    tuple[dict, dict]
        Population diagnostics and scores, followed by cell counts, weights, empirical CDF, histogram and unsupported row positions.

    Notes
    -----
    Return a JSON-compatible summary and arrays for reconstructing the exact
    prediction. Unsupported indices refer to the supplied target row order.
    Singleton mass is the target fraction in cells with one reference row.

    Supply truth only for a Diffsky holdout, in target row order. The population
    errors and conditional grid score require complete coverage. With missing
    mass, retain the covered contribution, mean bounds and unscaled CDF.
    """
    weights, ref, target, uncovered = calibration_weights(
        reference_labels, target_labels, cells
    )
    targets = np.asarray(target_labels, dtype=np.int64)
    z = np.asarray(redshifts, dtype=np.float64)
    contribution = predicted_mean(z, weights)
    if (z < 0).any() or (z > 3).any():
        raise ValueError("Gold reference redshifts must lie in [0, 3].")
    steps, cumulative = predicted_cdf(z, weights)
    histogram = predicted_histogram(z, weights, _EDGES)
    unsupported = np.flatnonzero(ref[targets] == 0)
    mass = float(weights.sum())
    totals = [mass, histogram.sum(), cumulative[-1] if cumulative.size else 0.0]
    if not np.allclose(totals, 1 - uncovered, rtol=0, atol=_MASS_TOLERANCE):
        raise ValueError("Weights, histogram and CDF must preserve the covered mass.")
    
    arrays = {
        "reference_counts": ref,
        "target_counts": target,
        "weights": weights,
        "steps": steps,
        "cumulative": cumulative,
        "histogram": histogram,
        "unsupported_indices": unsupported,
    }
    summary: dict[str, int | float | list[float] | None] = {
        "reference_rows": int(z.size),
        "target_rows": int(targets.size),
        "cells": int(ref.size),
        "occupied_reference": int(np.count_nonzero(ref)),
        "occupied_target": int(np.count_nonzero(target)),
        "effective_reference": _effective(ref),
        "effective_target": _effective(target),
        "singleton_mass": float(target[ref == 1].sum() / targets.size),
        "uncovered": uncovered,
        "covered_mass": mass,
        "mean_contribution": contribution,
        "mean_bounds": list(mean_bounds(contribution, uncovered, 0.0, 3.0)),
        "predicted_mean": None if uncovered else contribution,
        "truth_mean": None,
        "signed_bias": None,
        "absolute_bias": None,
        "max_cdf_gap": None,
        "integrated_cdf_gap": None,
        "grid_score": None,
    }
    if truth is None:
        return summary, arrays
    
    held_out = np.asarray(truth, dtype=np.float64)
    if held_out.shape != targets.shape:
        raise ValueError("Supply one Diffsky holdout redshift per target label.")
    if not (
        np.isfinite(held_out).all() and (held_out >= 0).all() and (held_out <= 3).all()
    ):
        raise ValueError("Diffsky holdout redshifts must be finite and in [0, 3].")
    if uncovered:
        return summary, arrays
    
    truth_mean = float(held_out.mean())
    values, counts = np.unique(held_out, return_counts=True)
    maximum, integral = cdf_gaps(
        steps, cumulative, values, counts.cumsum() / held_out.size
    )
    summary.update(
        truth_mean=truth_mean,
        signed_bias=contribution - truth_mean,
        absolute_bias=abs(contribution - truth_mean),
        max_cdf_gap=maximum,
        integrated_cdf_gap=integral,
        grid_score=_grid_score(
            np.asarray(reference_labels, dtype=np.int64),
            z, targets, held_out, ref, target,
        ),
    )
    return summary, arrays
