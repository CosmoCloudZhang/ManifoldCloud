"""Prepare disjoint Diffsky gold samples for the development notebooks."""

from dataclasses import dataclass
from pathlib import Path

import h5py
import numpy as np
from numpy.typing import NDArray

from manifoldcloud.analysis.features import (
    ERROR_COLUMNS,
    FEATURE_NAMES,
    MAGNITUDE_COLUMNS,
    apply_scaler,
    build_features,
    fit_scaler,
)

ORDER_SEEDS = {"calibration": 2026121501, "validation": 2026121502}
_ADJACENT = ("u-g", "g-r", "r-i", "i-z", "z-y")
_FEATURES = {
    "all": FEATURE_NAMES,
    "adjacent": _ADJACENT,
    "i+adjacent": ("mag_i_obs", *_ADJACENT),
    "i+relative": ("mag_i_obs", "u-i", "g-i", "r-i", "z-i", "y-i"),
}


def _count(name: str, value: int, minimum: int = 1) -> int:
    """Check a requested row count before using it as a slice boundary."""
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, np.integer))
        or value < minimum
    ):
        raise ValueError(f"{name} must be an integer of at least {minimum}.")
    return int(value)


@dataclass(frozen=True)
class DevelopmentSample:
    """Keep the photometry, IDs, two labelled samples and fit-only scaling together.

    The loader returns read-only arrays so editing a notebook cell cannot accidentally change the inputs of a completed comparison. Use subset_fit to rescale a block.
    """

    fit_x: NDArray[np.float64]
    calibration_x: NDArray[np.float64]
    validation_x: NDArray[np.float64]
    fit_id: NDArray[np.int64]
    calibration_id: NDArray[np.int64]
    validation_id: NDArray[np.int64]
    calibration_z: NDArray[np.float64]
    validation_z: NDArray[np.float64]
    mean: NDArray[np.float64]
    std: NDArray[np.float64]
    feature_names: tuple[str, ...]
    standardize: bool = True

    def subset_fit(
        self,
        fit_size: int,
        *,
        fit_offset: int = 0,
        standardize: bool | None = None,
    ) -> "DevelopmentSample":
        """Take a block of the loaded fit rows and recompute the scaling for all three samples.

        Arguments
        ---------
        fit_size : int
            Number of consecutive fit rows to keep.
        fit_offset : int
            Starting position within this sample's fit rows, default 0.
        standardize : bool or None
            Use the block's mean and population standard deviation. None preserves the current choice.

        Returns
        -------
        DevelopmentSample
            New feature matrices with unchanged calibration and validation membership. The original arrays remain intact.

        Notes
        -----
        Reversing a previous standardisation incurs floating-point rounding. To reproduce a fresh load exactly, load the largest sample with standardize=False and pass standardize=True here.
        """
        start = _count("fit_offset", fit_offset, 0)
        stop = start + _count("fit_size", fit_size, 2)
        if stop > len(self.fit_id):
            raise ValueError("The requested fit block exceeds the loaded sample.")
        x = np.concatenate(
            (self.fit_x[start:stop], self.calibration_x, self.validation_x)
        )
        if self.standardize:
            x *= self.std
            x += self.mean
        return _prepare(
            x,
            self.fit_id[start:stop],
            self.calibration_id,
            self.validation_id,
            self.calibration_z,
            self.validation_z,
            self.feature_names,
            self.standardize if standardize is None else standardize,
        )


def _prepare(
    x: NDArray[np.float64],
    fit_id: NDArray[np.int64],
    calibration_id: NDArray[np.int64],
    validation_id: NDArray[np.int64],
    calibration_z: NDArray[np.float64],
    validation_z: NDArray[np.float64],
    names: tuple[str, ...],
    standardize: bool,
) -> DevelopmentSample:
    """Scale a fresh matrix in fit, calibration and validation order using only its fit rows."""
    fit_end = len(fit_id)
    calibration_end = fit_end + len(calibration_id)
    if standardize:
        mean, std = fit_scaler(x[:fit_end])
        # Bound temporary storage even when students use millions of fit rows.
        for start in range(0, len(x), 100_000):
            rows = slice(start, start + 100_000)
            x[rows] = apply_scaler(x[rows], mean, std)
    else:
        mean, std = np.zeros(len(names)), np.ones(len(names))
    for array in (
        x, fit_id, calibration_id, validation_id, calibration_z, validation_z, mean, std,
    ):
        array.setflags(write=False)
    return DevelopmentSample(
        fit_x=x[:fit_end],
        calibration_x=x[fit_end:calibration_end],
        validation_x=x[calibration_end:],
        fit_id=fit_id,
        calibration_id=calibration_id,
        validation_id=validation_id,
        calibration_z=calibration_z,
        validation_z=validation_z,
        mean=mean,
        std=std,
        feature_names=names,
        standardize=standardize,
    )


def _select(
    file: h5py.File,
    fit_size: int,
    calibration_size: int,
    validation_size: int,
    fit_offset: int,
) -> tuple[NDArray[np.int64], NDArray[np.int64]]:
    """Return file positions and provider IDs in fit, calibration and validation order."""
    gold = np.flatnonzero(file["gold"][:])
    ids = file["gal_id"][:][gold].astype(np.int64, copy=False)
    if np.unique(ids).size != len(ids):
        raise ValueError("Diffsky gold gal_id values must be unique.")
    r = file["random_index"][:][gold].astype(np.float64, copy=False)
    if not np.all((r >= 0) & (r < 1)):
        raise ValueError("Gold random_index must be finite and in [0, 1).")

    def ordered(mask: NDArray[np.bool_]) -> NDArray[np.int64]:
        """Break sampling-index ties by signed galaxy ID."""
        rows = np.flatnonzero(mask)
        return rows[np.lexsort((ids[rows], r[rows]))]

    pool = ordered((r >= 0.01) & (r < 0.80))
    end = fit_offset + fit_size
    if end > len(pool):
        raise ValueError("The requested fit block exceeds the development pool.")
    fit = pool[fit_offset:end]

    def labelled(
        name: str,
        mask: NDArray[np.bool_],
        size: int,
        extra: NDArray[np.int64],
    ) -> NDArray[np.int64]:
        """Preserve the seeded permutation at every size and append only unused rows."""
        rng = np.random.default_rng(ORDER_SEEDS[name])
        base = rng.permutation(ordered(mask))
        if size <= len(base):
            return base[:size]
        needed = size - len(base)
        if needed > len(extra):
            raise ValueError(f"Too few disjoint development rows for {name}.")
        return np.concatenate((base, extra[:needed]))

    # Alternate from the high end so changing one sample size leaves the other IDs fixed.
    remaining = pool[end:][::-1]
    calibration = labelled("calibration", r < 0.008, calibration_size, remaining[::2])
    validation = labelled(
        "validation", (r >= 0.008) & (r < 0.01), validation_size, remaining[1::2]
    )
    selected = np.concatenate((fit, calibration, validation))
    return gold[selected], ids[selected]


def load_development(
    path: str | Path,
    *,
    fit_size: int = 50_000,
    calibration_size: int = 34_639,
    validation_size: int = 8_698,
    features: str = "all",
    standardize: bool = True,
    fit_offset: int = 0,
) -> DevelopmentSample:
    """Read three disjoint samples from a prepared Diffsky catalogue for a notebook.

    Arguments
    ---------
    path : str or pathlib.Path
        Combined Diffsky HDF5 file.
    fit_size : int
        Number of rows for the map and scaler, default 50,000.
    calibration_size : int
        Number of rows with reference redshifts, default 34,639.
    validation_size : int
        Number of rows for evaluating predictions, default 8,698.
    features : str
        Choose "all" for the 27 features, "adjacent" for five adjacent colours, "i+adjacent" to prepend the observed i magnitude or "i+relative" for i followed by u-i, g-i, r-i, z-i and y-i.
    standardize : bool
        By default, subtract the fit means and divide by the fit population standard deviations. False returns raw features and identity scaling constants.
    fit_offset : int
        Rows to skip at the start of the ordered fit pool, default 0. Use offsets 0, 50,000 and 100,000 for three disjoint fits of 50,000 rows.

    Returns
    -------
    DevelopmentSample
        Three contiguous float64 matrices, aligned IDs, calibration and validation redshifts, column names and the constants applied to each column.

    Raises
    ------
    ValueError
        The catalogue, features, sample sizes or scaling are invalid.

    Notes
    -----
    Sort gold galaxies by (random_index, gal_id) within each selection. Fit rows start at 0.01 and stop before 0.80. Leave random_index >= 0.80 for a later test. The original calibration and validation samples below 0.008 and in [0.008, 0.01) retain their separate seeded permutations. Take a prefix for smaller requests. For larger requests append alternating rows from the high end of the unused fit pool, starting with calibration.
    """
    fit_size = _count("fit_size", fit_size, 2)
    fit_offset = _count("fit_offset", fit_offset, 0)
    calibration_size = _count("calibration_size", calibration_size)
    validation_size = _count("validation_size", validation_size)
    if features not in _FEATURES:
        raise ValueError(f"Choose features from {tuple(_FEATURES)}.")
    columns = [*MAGNITUDE_COLUMNS]
    if features == "all":
        columns.extend(ERROR_COLUMNS)
    with h5py.File(path, "r") as file:
        if file.attrs.get("catalogue") != "diffsky":
            raise ValueError("Development samples require the Diffsky catalogue.")
        gold = file["gold"]
        if gold.ndim != 1 or gold.dtype.kind != "b":
            raise ValueError("The gold mask must be a boolean vector.")
        if file["gal_id"].dtype.kind != "i":
            raise ValueError("Diffsky gal_id must contain signed integers.")
        required = ("gal_id", "random_index", "z_true", *columns)
        if any(file[name].shape != gold.shape for name in required):
            raise ValueError("All Diffsky columns must have the same number of rows.")
        rows, ids = _select(
            file, fit_size, calibration_size, validation_size, fit_offset
        )

        # A boolean HDF5 selection reads only the two labelled samples, in file order.
        labelled = rows[fit_size:]
        mask = np.zeros(gold.shape, dtype=bool)
        mask[labelled] = True
        z = np.empty(len(labelled), dtype=np.float64)
        z[np.argsort(labelled)] = file["z_true"][mask]
        if not np.all((z > 0) & (z < 3)):
            raise ValueError("Selected Diffsky z_true must be finite and in (0, 3).")

        # Gather one compressed column at a time, keeping only the selected photometry.
        photometry = np.empty((len(rows), len(columns)), dtype=np.float64)
        for j, name in enumerate(columns):
            photometry[:, j] = file[name][:][rows]
    if features == "all":
        x, _ = build_features(photometry[:, :6], photometry[:, 6:])
    elif features == "i+relative":
        i = photometry[:, 3]
        x = np.empty_like(photometry)
        x[:, 0] = i
        x[:, 1:4] = photometry[:, :3] - i[:, None]
        x[:, 4:] = photometry[:, 4:] - i[:, None]
    else:
        x = photometry[:, :-1] - photometry[:, 1:]
        if features == "i+adjacent":
            x = np.column_stack((photometry[:, 3], x))
    del photometry
    if not np.isfinite(x).all():
        raise ValueError("Selected Diffsky features must be finite.")
    return _prepare(
        x,
        ids[:fit_size],
        ids[fit_size:fit_size + calibration_size],
        ids[fit_size + calibration_size:],
        z[:calibration_size],
        z[calibration_size:],
        _FEATURES[features],
        standardize,
    )
