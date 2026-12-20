"""Divide the Diffsky gold galaxies into a training, a validation and a held-out part."""

from dataclasses import dataclass
from pathlib import Path

import h5py
import numpy as np
from numpy.typing import NDArray

from manifoldcloud.analysis.features import (
    ERROR_COLUMNS,
    MAGNITUDE_COLUMNS,
    apply_scaler,
    build_features,
    fit_scaler,
)

FOLDS = 5


@dataclass(frozen=True)
class Split:
    """Training and validation galaxies of one comparison, in the 27 scaled features.

    An algorithm is fitted on the training galaxies. The validation galaxies are then used twice, fold by fold: the galaxies of one fold are scored with the redshifts of the other folds.
    """
    
    training_id: NDArray[np.int64]
    training_x: NDArray[np.float32]
    training_z: NDArray[np.float64]
    validation_id: NDArray[np.int64]
    validation_x: NDArray[np.float32]
    validation_z: NDArray[np.float64]
    fold: NDArray[np.int64]
    mean: NDArray[np.float64]
    std: NDArray[np.float64]


def split_rows(
    ids: NDArray[np.int64], sampling: NDArray[np.floating]
) -> tuple[NDArray[np.int64], NDArray[np.int64], NDArray[np.int64]]:
    """Rank the galaxies by sampling index and cut the ranking at 25% and 50%.

    Arguments
    ---------
    ids : numpy.ndarray
        Unique galaxy identifiers, which break ties in the sampling index.
    sampling : numpy.ndarray
        Random sampling index of each galaxy, stored in the catalogue.

    Returns
    -------
    tuple[numpy.ndarray, numpy.ndarray, numpy.ndarray]
        Row positions of the training (25%), validation (25%) and held-out (50%) parts, each in rank order.
    """
    order = np.lexsort((ids, sampling))
    quarter = len(order) // 4
    return order[:quarter], order[quarter:2 * quarter], order[2 * quarter:]


def load_split(
    path: str | Path,
    *,
    training_size: int | None = 100_000,
    validation_size: int | None = 300_000,
) -> Split:
    """Read the first galaxies of the training and validation parts of Diffsky.

    Arguments
    ---------
    path : str or pathlib.Path
        Combined Diffsky HDF5 catalogue.
    training_size : int or None, default 100_000
        Number of training galaxies. None takes the whole training part.
    validation_size : int or None, default 300_000
        Number of validation galaxies. None takes the whole validation part.

    Returns
    -------
    Split
        Features, redshifts and identifiers of the two parts, with the fold of each validation galaxy.

    Raises
    ------
    ValueError
        The file is not the Diffsky catalogue, or a part holds fewer galaxies than requested.

    Notes
    -----
    The features are scaled with the means and standard deviations of the selected training galaxies. The fold is the rank in the validation part modulo five, so a galaxy keeps its fold when more galaxies are requested. The held-out part is not read here.
    """
    with h5py.File(path, "r") as file:
        if file.attrs["catalogue"] != "diffsky":
            raise ValueError("The split is defined on the Diffsky catalogue.")
        gold = np.flatnonzero(file["gold"][:])
        ids = file["gal_id"][:][gold]
        parts = split_rows(ids, file["random_index"][:][gold])[:2]
        chosen = []
        for name, part, size in zip(
            ("training", "validation"), parts, (training_size, validation_size)
        ):
            if size is not None and not 0 < size <= len(part):
                raise ValueError(f"The {name} part holds {len(part):,} galaxies.")
            chosen.append(part[:size])
        rows = np.concatenate(chosen)
        redshifts = file["z_true"][:][gold[rows]].astype(np.float64)
        photometry = np.column_stack([
            file[name][:][gold[rows]] for name in (*MAGNITUDE_COLUMNS, *ERROR_COLUMNS)
        ]).astype(np.float64)
    
    end = len(chosen[0])
    features, _ = build_features(photometry[:, :6], photometry[:, 6:])
    mean, std = fit_scaler(features[:end])
    scaled = apply_scaler(features, mean, std).astype(np.float32)
    return Split(
        training_id=ids[rows[:end]],
        training_x=scaled[:end],
        training_z=redshifts[:end],
        validation_id=ids[rows[end:]],
        validation_x=scaled[end:],
        validation_z=redshifts[end:],
        fold=np.arange(len(rows) - end) % FOLDS,
        mean=mean,
        std=std,
    )
