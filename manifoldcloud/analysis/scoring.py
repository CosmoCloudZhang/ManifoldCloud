"""Predict the redshift of each galaxy from its group and score the predictions.

A galaxy takes the redshifts of the labelled galaxies in its group. They form its p(z), their median is its point estimate, and the average of all p(z) is the predicted n(z) of the sample. The guide documents/comparison.md defines every metric.
"""

from dataclasses import dataclass, fields

import numpy as np
from numpy.typing import NDArray
from qp.metrics.point_estimate_metric_classes import PointBias, PointSigmaMAD

OUTLIER_CUT = 0.15
BIN_WIDTH = 0.05
BINS = 60


@dataclass(frozen=True)
class Prediction:
    """Prediction and losses of each scored galaxy, in the order in which the galaxies were given.

    point is the median of p(z) and mean its mean. crps and cde_loss are the terms that are averaged over galaxies. pit is the share of p(z) below the true redshift. labels counts the labelled galaxies behind p(z), with zero where the whole labelled sample stood in for an empty group. histogram holds p(z) in 60 redshift bins of width 0.05, as a share of one.
    """
    
    point: NDArray[np.float64]
    mean: NDArray[np.float64]
    crps: NDArray[np.float64]
    cde_loss: NDArray[np.float64]
    pit: NDArray[np.float64]
    labels: NDArray[np.int64]
    histogram: NDArray[np.float32]


def _bins(redshifts: NDArray[np.float64]) -> NDArray[np.int64]:
    """Return the histogram bin of each redshift, with the upper limit 3 in the last bin.

    Arguments
    ---------
    redshifts : numpy.ndarray
        Redshifts from 0 to 3.

    Returns
    -------
    numpy.ndarray
        Bin numbers from 0 to 59.
    """
    return np.minimum((redshifts / BIN_WIDTH).astype(np.int64), BINS - 1)


def predict(
    label_groups: NDArray[np.int64],
    label_redshifts: NDArray[np.float64],
    groups: NDArray[np.int64],
    redshifts: NDArray[np.float64],
    seed: int = 1,
) -> Prediction:
    """Give each galaxy the redshifts of the labelled galaxies in its group.

    Arguments
    ---------
    label_groups : numpy.ndarray
        Group number of each labelled galaxy, starting at zero.
    label_redshifts : numpy.ndarray
        Redshifts of the labelled galaxies, from 0 to 3.
    groups : numpy.ndarray
        Group number of each galaxy to score. None of these galaxies may be among the labelled ones.
    redshifts : numpy.ndarray
        True redshifts of the galaxies to score, from 0 to 3. They enter the losses and the PIT, never the predictions.
    seed : int, default 1
        Seed of the random part of the PIT.

    Returns
    -------
    Prediction
        Point estimates, losses and p(z) of the scored galaxies.

    Notes
    -----
    A galaxy whose group holds no labelled galaxy takes the redshifts of the whole labelled sample, so that every configuration is scored on the same galaxies.

    With r of the n labels at or below the true redshift, the PIT is (r + u) / (n + 1) with u uniform between 0 and 1. If the labels and the scored galaxies come from the same population, it is exactly uniform for any n.
    """
    count = int(max(label_groups.max(), groups.max())) + 1
    order = np.lexsort((label_redshifts, label_groups))
    z, group = label_redshifts[order], label_groups[order]
    size = np.bincount(group, minlength=count)
    empty = size[groups] == 0
    if empty.any():
        # One more group, which holds every labelled galaxy.
        z = np.concatenate((z, np.sort(label_redshifts)))
        group = np.concatenate((group, np.full(len(label_redshifts), count)))
        size = np.append(size, len(label_redshifts))
        groups = np.where(empty, count, groups)
    start = np.concatenate(([0], np.cumsum(size)[:-1]))
    n, first = size[groups], start[groups]
    
    # Redshifts stay below 4, so group and redshift together give one sorted key.
    rank = np.searchsorted(4.0 * group + z, 4.0 * groups + redshifts, side="right")
    below = rank - first
    total = np.concatenate(([0.0], np.cumsum(z)))
    lower = total[rank] - total[first]
    full = total[first + n] - total[first]
    distance = (redshifts * (2 * below - n) + full - 2 * lower) / n
    
    # Half the mean distance between two labels of a group, from their ranks.
    position = np.arange(len(z)) - start[group]
    spread = np.bincount(
        group, weights=(2 * position + 1 - size[group]) * z, minlength=len(size)
    )
    spread /= np.maximum(size, 1).astype(np.float64) ** 2
    
    shares = np.bincount(group * BINS + _bins(z), minlength=len(size) * BINS)
    shares = shares.reshape(-1, BINS) / np.maximum(size, 1)[:, None]
    at_truth = shares[groups, _bins(redshifts)]
    uniform = np.random.default_rng(seed).random(len(groups))
    return Prediction(
        point=(z[first + (n - 1) // 2] + z[first + n // 2]) / 2,
        mean=full / n,
        crps=distance - spread[groups],
        cde_loss=(np.square(shares).sum(axis=1)[groups] - 2 * at_truth) / BIN_WIDTH,
        pit=(below + uniform) / (n + 1),
        labels=np.where(empty, 0, n),
        histogram=shares[groups].astype(np.float32),
    )


def cross_predict(
    groups: NDArray[np.int64],
    redshifts: NDArray[np.float64],
    fold: NDArray[np.int64],
) -> Prediction:
    """Predict the galaxies of each fold from the labelled galaxies of the other folds.

    Arguments
    ---------
    groups : numpy.ndarray
        Group number of each validation galaxy, starting at zero.
    redshifts : numpy.ndarray
        True redshifts of the same galaxies.
    fold : numpy.ndarray
        Fold of each galaxy, from zero.

    Returns
    -------
    Prediction
        One prediction per galaxy, in the input order. No galaxy contributes to its own.
    """
    result: dict[str, NDArray] = {}
    for number in np.unique(fold):
        scored = fold == number
        part = predict(
            groups[~scored], redshifts[~scored], groups[scored], redshifts[scored],
            seed=int(number) + 1,
        )
        for field in fields(Prediction):
            values = getattr(part, field.name)
            if field.name not in result:
                result[field.name] = np.empty(
                    (len(fold), *values.shape[1:]), dtype=values.dtype
                )
            result[field.name][scored] = values
    return Prediction(**result)


def score(prediction: Prediction, redshifts: NDArray[np.float64]) -> dict[str, float]:
    """Summarise the predictions of one configuration in the metrics of the comparison.

    Arguments
    ---------
    prediction : Prediction
        Output of predict or cross_predict.
    redshifts : numpy.ndarray
        True redshifts in the same order.

    Returns
    -------
    dict[str, float]
        Median and mean bias, σ_NMAD and outlier fraction of the point estimates, mean CRPS and CDE loss, PIT distance and share of PIT values between 0.16 and 0.84, difference in mean redshift and largest CDF gap of the predicted n(z), and the median number of labels behind a p(z).

    Notes
    -----
    The median bias and σ_NMAD are RAIL's own, from its library qp. RAIL's outlier rate uses another cut, the larger of 0.06 and three times its quartile scatter, so the fraction beyond 0.15 is computed here. The CDF gap of n(z) is taken at the bin edges of the histograms.
    """
    delta = (prediction.point - redshifts) / (1 + redshifts)
    pit = np.sort(prediction.pit)
    steps = np.arange(len(pit) + 1) / len(pit)
    truth = np.bincount(_bins(redshifts), minlength=BINS) / len(redshifts)
    gap = np.cumsum(prediction.histogram.mean(axis=0, dtype=np.float64) - truth)
    return {
        "bias_median": float(PointBias().evaluate(prediction.point, redshifts)),
        "bias_mean": float(delta.mean()),
        "sigma_nmad": float(PointSigmaMAD().evaluate(prediction.point, redshifts)),
        "outliers": float(np.mean(np.abs(delta) > OUTLIER_CUT)),
        "crps": float(prediction.crps.mean()),
        "cde_loss": float(prediction.cde_loss.mean()),
        "pit_distance": float(max((steps[1:] - pit).max(), (pit - steps[:-1]).max())),
        "inside_68": float(np.mean((pit > 0.16) & (pit < 0.84))),
        "nz_mean": float(prediction.mean.mean() - redshifts.mean()),
        "nz_gap": float(np.abs(gap).max()),
        "labels": float(np.median(prediction.labels)),
    }
