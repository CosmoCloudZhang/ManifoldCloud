"""Save experiment arrays and learn k-means cells on calibration positions."""

from pathlib import Path

import numpy as np
from sklearn.cluster import KMeans
from threadpoolctl import threadpool_limits

from manifoldcloud.core.provenance import atomic_path

KMEANS = dict(init="k-means++", algorithm="lloyd", n_init=3, random_state=42)


def save_arrays(path: Path, **arrays: np.ndarray) -> None:
    """Keep row order and precision, without pickled array contents.

    Arguments
    ---------
    path : pathlib.Path
        Destination of the NumPy archive, published after the write succeeds.
    **arrays : numpy.ndarray
        Named arrays to store. An array containing Python objects is rejected.
    """
    if any(np.asarray(a).dtype.hasobject for a in arrays.values()):
        raise ValueError("Object arrays cannot be saved as experiment data.")
    with atomic_path(path) as part, part.open("wb") as stream:
        np.savez(stream, **arrays)


def partition(points: np.ndarray, cells: int) -> KMeans:
    """Learn cells on calibration positions only.

    Arguments
    ---------
    points : numpy.ndarray
        Scaled photometry or projected coordinates, one row per calibration galaxy.
    cells : int
        Number of centres to fit. Every fitted cell must have a calibration row.

    Returns
    -------
    sklearn.cluster.KMeans
        Fitted centres and calibration labels for assigning subsequent samples.
    """
    with threadpool_limits(limits=1):
        model = KMeans(n_clusters=cells, **KMEANS).fit(
            np.asarray(points, dtype=np.float64)
        )
    if np.unique(model.labels_).size != cells:
        raise ValueError("K-means produced fewer populated cells than requested.")
    return model
