"""Select the fixed pilot samples with every array aligned to its provider IDs."""

from dataclasses import dataclass
from pathlib import Path

import h5py
import numpy as np
from numpy.typing import NDArray

from manifoldcloud.analysis.features import (
    ERROR_COLUMNS,
    MAGNITUDE_COLUMNS,
    build_features,
)

ORDER_SEEDS = {"calibration": 2026121501, "validation": 2026121502, "query": 2026121503}
READ_COLUMNS = (
    "gal_id", "gold", "patch", "random_index", "z_true",
    *MAGNITUDE_COLUMNS, *ERROR_COLUMNS,
)
# Keep the target projection independent of the reference schema.
FLAGSHIP_COLUMNS = (
    "halo_id", "galaxy_id", "gold", "patch", "random_index",
    "mag_u_obs", "mag_g_obs", "mag_r_obs", "mag_i_obs", "mag_z_obs", "mag_y_obs",
    "mag_u_err", "mag_g_err", "mag_r_err", "mag_i_err", "mag_z_err", "mag_y_err",
)
_FLAGSHIP_GOLD = 4_270_875
_FLAGSHIP_DEVELOPMENT = 42_815


@dataclass(frozen=True)
class _Counts:
    """Expected membership and fixed positions in the ordered fit pool."""
    
    gold: int = 4_334_772
    calibration: int = 34_639
    validation: int = 8_698
    first_fit: int = 20_000
    fit: int = 50_000
    reserve: int = 200_000
    query: int = 50_000


_COUNTS = _Counts()


def _check_patches(name: str, patches: NDArray) -> None:
    """Require both sky patches in a sample.

    Arguments
    ---------
    name : str
        Sample name for the error message.
    patches : numpy.ndarray
        Stored patch number for each selected galaxy.

    Raises
    ------
    ValueError
        The set of patch numbers differs from 13 and 14.
    """
    if not np.array_equal(np.unique(patches), [13, 14]):
        raise ValueError(f"{name} must contain both patches 13 and 14.")


def _split(ids: NDArray, r: NDArray, counts: _Counts) -> dict[str, NDArray]:
    """Select positions within gold, breaking ties by the signed integer gal_id.

    Arguments
    ---------
    ids : numpy.ndarray
        Diffsky provider IDs in gold catalogue order.
    r : numpy.ndarray
        Stored sampling indices in the same order as ids.
    counts : _Counts
        Expected sample sizes and the number of rows reserved for a larger fit.

    Returns
    -------
    dict[str, numpy.ndarray]
        Positions in ids for fitting, calibration, validation and the separate query sample.
    """
    if not np.all((r >= 0) & (r < 1)):
        raise ValueError("Diffsky random_index must be finite and in [0, 1).")
    
    def ordered(mask: NDArray) -> NDArray:
        """Order selected positions by sampling index and then by provider ID.

        Arguments
        ---------
        mask : numpy.ndarray
            Boolean selection in gold catalogue order.

        Returns
        -------
        numpy.ndarray
            Selected positions in ascending order of (random_index, gal_id).
        """
        rows = np.flatnonzero(mask)
        return rows[np.lexsort((ids[rows], r[rows]))]
    
    pool = ordered((r >= 0.01) & (r < 0.80))
    if pool.size < counts.reserve + counts.query:
        raise ValueError("Too few Diffsky rows for the reserved fit pool and queries.")
    rows = {
        "fit": pool[:counts.fit].copy(),
        "calibration": ordered(r < 0.008),
        "validation": ordered((r >= 0.008) & (r < 0.01)),
        "query": pool[counts.reserve:counts.reserve + counts.query],
    }
    for name, seed in ORDER_SEEDS.items():
        expected = getattr(counts, name)
        if rows[name].size != expected:
            raise ValueError(
                f"Expected {expected} {name} rows, found {rows[name].size}."
            )
        rows[name] = np.random.default_rng(seed).permutation(rows[name])
    
    # Include the potential larger fit in the overlap check, even for the 20k run.
    combined = np.concatenate([pool[:counts.reserve], *(rows[k] for k in ORDER_SEEDS)])
    if np.unique(ids[combined]).size != combined.size:
        raise ValueError(
            "The Diffsky fit, calibration, validation and query IDs overlap."
        )
    return rows


def select_samples(path: str | Path) -> dict[str, NDArray]:
    """Read the combined Diffsky file already verified by check_catalogue.

    Arguments
    ---------
    path : str or pathlib.Path
        Combined HDF5 catalogue returned by check_catalogue for Diffsky.

    Returns
    -------
    dict[str, numpy.ndarray]
        Full gold control and pilot samples, with each array named by its sample and quantity.

    Notes
    -----
    fit, calibration, validation and query each supply aligned _id, _patch, _r
    and _x arrays. The fit is ordered by (random_index, gal_id) for nested
    prefixes. Each other pool is permuted from that same ordering with its own
    seed. The query slice starts after the largest potential fit. Features are
    unscaled float64. Only calibration and validation have a separate _z.
    gold_id, gold_patch and gold_z retain catalogue order for the full control.
    """
    counts = _COUNTS
    with h5py.File(path, "r") as file:
        if file.attrs.get("catalogue") != "diffsky":
            raise ValueError(
                "Sample selection requires the verified Diffsky catalogue."
            )
        if file["gold"].dtype.kind != "b" or file["gold"].ndim != 1:
            raise ValueError("The gold mask must be a boolean vector.")
        shape = file["gold"].shape
        if any(file[name].shape != shape for name in READ_COLUMNS):
            raise ValueError("The Diffsky columns must have the same number of rows.")
        gold = np.flatnonzero(file["gold"][:])
        if gold.size != counts.gold:
            raise ValueError(f"Expected {counts.gold} gold rows, found {gold.size}.")
        all_ids = file["gal_id"][:]
        if all_ids.dtype.kind != "i" or np.unique(all_ids).size != all_ids.size:
            raise ValueError("Diffsky gal_id must contain unique signed integers.")
        ids = all_ids[gold]
        del all_ids
        patch = file["patch"][:][gold]
        _check_patches("gold", patch)
        r = file["random_index"][:][gold].astype(np.float64)
        rows = _split(ids, r, counts)
        _check_patches("first fit", patch[rows["fit"][:counts.first_fit]])
        z = file["z_true"][:][gold].astype(np.float64)
        if not np.all((z > 0) & (z < 3)):
            raise ValueError("Diffsky gold z_true must be finite and in (0, 3).")
        
        # Read each compressed photometric column once. Gather in the exact
        # same order as the IDs, including the fit prefix and all permutations.
        selected = gold[np.concatenate(list(rows.values()))]
        photometry = np.column_stack([
            file[name][:][selected] for name in (*MAGNITUDE_COLUMNS, *ERROR_COLUMNS)
        ])
    features, _ = build_features(photometry[:, :6], photometry[:, 6:])
    if not np.isfinite(features).all():
        raise ValueError("Diffsky features must be finite.")
    result = {"gold_id": ids, "gold_patch": patch, "gold_z": z}
    start = 0
    for name, indices in rows.items():
        _check_patches(name, patch[indices])
        stop = start + indices.size
        result[f"{name}_id"] = ids[indices]
        result[f"{name}_patch"] = patch[indices]
        result[f"{name}_r"] = r[indices]
        result[f"{name}_x"] = features[start:stop]
        if name in ("calibration", "validation"):
            result[f"{name}_z"] = z[indices]
        start = stop
    return result


def select_flagship(path: str | Path) -> dict[str, NDArray | int]:
    """Check all Flagship provider keys and gather the gold development photometry.

    Arguments
    ---------
    path : str or pathlib.Path
        Combined HDF5 catalogue returned by check_catalogue for Flagship.

    Returns
    -------
    dict[str, numpy.ndarray or int]
        Full gold count and four aligned development arrays. The two ID columns are halo_id and galaxy_id.

    Notes
    -----
    Pass a Flagship file verified by check_catalogue. Return the full gold count
    and the paired IDs, patches, sampling indices and raw features of the
    development sample in (random_index, halo_id, galaxy_id) order.
    """
    with h5py.File(path, "r") as file:
        if file.attrs.get("catalogue") != "flagship":
            raise ValueError("This check requires the verified Flagship catalogue.")
        columns = {name: file[name] for name in FLAGSHIP_COLUMNS}
        mask = columns["gold"]
        if mask.dtype.kind != "b" or mask.ndim != 1:
            raise ValueError("The gold mask must be a boolean vector.")
        if any(column.shape != mask.shape for column in columns.values()):
            raise ValueError("The Flagship columns must have the same number of rows.")
        halo = columns["halo_id"][:]
        galaxy = columns["galaxy_id"][:]
        if halo.dtype.kind != "i" or galaxy.dtype.kind != "i":
            raise ValueError("Flagship provider IDs must be signed integers.")
        order = np.lexsort((galaxy, halo))
        same_halo = halo[order[1:]] == halo[order[:-1]]
        if np.any(same_halo & (galaxy[order[1:]] == galaxy[order[:-1]])):
            raise ValueError("Flagship (halo_id, galaxy_id) pairs must be unique.")
        del order, same_halo
        
        gold = np.flatnonzero(mask[:])
        if gold.size != _FLAGSHIP_GOLD:
            raise ValueError(
                f"Expected {_FLAGSHIP_GOLD} Flagship gold rows, found {gold.size}."
            )
        patch = columns["patch"][:]
        _check_patches("Flagship gold", patch[gold])
        r = columns["random_index"][:][gold].astype(np.float64)
        if not np.all((r >= 0) & (r <= 1)):
            raise ValueError("Flagship random_index must be finite and in [0, 1].")
        selected = np.flatnonzero(r < 0.01)
        if selected.size != _FLAGSHIP_DEVELOPMENT:
            raise ValueError(
                f"Expected {_FLAGSHIP_DEVELOPMENT} Flagship development rows, "
                f"found {selected.size}."
            )
        rows = gold[selected]
        index = r[selected]
        order = np.lexsort((galaxy[rows], halo[rows], index))
        rows = rows[order]
        _check_patches("Flagship development", patch[rows])
        identifiers = np.column_stack((halo[rows], galaxy[rows]))
        del halo, galaxy, r
        photometry = np.column_stack(
            [columns[name][:][rows] for name in FLAGSHIP_COLUMNS[5:]]
        )
    features, _ = build_features(photometry[:, :6], photometry[:, 6:])
    if not np.isfinite(features).all():
        raise ValueError("Flagship features must be finite.")
    return {
        "flagship_id": identifiers,
        "flagship_patch": patch[rows],
        "flagship_r": index[order],
        "flagship_x": features,
        "flagship_gold_count": int(gold.size),
    }
