"""Summarise the combined catalogues and check Diffsky's raw depth and filters.

Run python scripts/catalogue/validate.py with the built HDF5 catalogues and, for Diffsky, the raw manifests and the filter curves of the configured patches. It first checks that each catalogue matches its manifest record and was built from the present raw files with the present settings. It writes the validation summary and plots with their manifests under tables/ and figures/data_validation/ in outputs/ or the folder named by --outputs, and only after every result is computed, every figure is rendered and the depth check has passed. A command for one catalogue or with a data root other than the one in the settings requires --outputs, and a command for one catalogue refuses a folder that holds a validation of both.
"""

import argparse
import json
from collections.abc import Mapping, Sequence
from contextlib import ExitStack
from copy import deepcopy
from math import isfinite
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import h5py
import numpy as np
import pandas as pd
from matplotlib.figure import Figure
from numpy.typing import ArrayLike, NDArray
from scipy.integrate import quad
from scipy.optimize import brentq
from speclite.filters import load_filter

from manifoldcloud.acquisition.diffsky import curves_location
from manifoldcloud.acquisition.fetch_diffsky import diffsky_folder, references_apply
from manifoldcloud.acquisition.fetch_flagship import check_footprint
from manifoldcloud.catalogue.build import check_catalogue, read_catalogue
from manifoldcloud.catalogue.harmonise import BANDS, CATALOGUES, MAG_COLUMNS
from manifoldcloud.catalogue.selection import (
    INTRINSIC_SHAPE_NOISE,
    LENSING_COLUMNS,
    effective_density,
    select,
    selection_steps,
    shear_check,
)
from manifoldcloud.core.comparison import (
    COLOURS,
    LABELS,
    PHOTOMETRY,
    STRUCTURE,
    Tables,
    comparison_table,
    cuts_label,
    mismatch,
    passes_cuts,
    plot_corner,
    plot_mismatch,
    plot_numbers,
    quantities,
)
from manifoldcloud.core.config import (
    DEFAULT_DATA_ROOT,
    OUTPUTS,
    load,
    resolve_data_root,
)
from manifoldcloud.core.plotting import (
    CATALOGUE_COLOURS,
    CATALOGUE_LABELS,
    figure_size,
    plot_style,
    save_pdf,
)
from manifoldcloud.core.provenance import (
    atomic_path,
    command_line,
    load_manifest,
    record_file,
    write_json,
)

PROGRAM = "scripts/catalogue/validate.py"
# Three shells per patch of the build named by MEASURED_ON of the Diffsky fetch: redshift range, magnitude bin with the most galaxies, and the share in per cent of the galaxies in haloes at the mass floor that are brighter than the depth cut.
DEPTH_REFERENCE = {
    14: {
        442: ((0.10, 0.13), (22.5, 23.0), 71.2),
        392: ((0.24, 0.27), (24.5, 25.0), 2.9),
        300: ((0.62, 0.66), (26.5, 27.0), 0.1),
    },
    13: {
        442: ((0.10, 0.13), (22.0, 22.5), 72.1),
        392: ((0.24, 0.27), (24.5, 25.0), 3.1),
        300: ((0.62, 0.66), (26.5, 27.0), 0.1),
    },
}
DEPTH_TOLERANCE_PP = 2.0
# The LSST DESC Science Requirements Document's Rubin Year 1 source sample.
SRD_YEAR1 = {"n_eff": 10.0, "z0": 0.13, "alpha": 0.78}


def _bins(values: np.ndarray, scale: int) -> np.ndarray:
    """Find the lower bin edge for each value.

    Arguments
    ---------
    values : np.ndarray
        Magnitudes in mag or dimensionless redshifts, shape (rows,).
    scale : int
        Number of equal bins per unit of the input.

    Returns
    -------
    np.ndarray
        Bin edges in the input units, shape (rows,).
    """
    # Floor at the stored precision, then use float64 for the bin edges.
    return np.floor(values * scale).astype(np.float64) / scale


def _counts(bins: np.ndarray, key: str) -> list[dict[str, float | int]]:
    """Count the number of rows assigned to each distinct bin.

    Arguments
    ---------
    bins : np.ndarray
        Lower bin edges in mag or dimensionless redshift, shape (rows,).
    key : str
        Name to use for the bin edge in each output record.

    Returns
    -------
    list[dict[str, float | int]]
        The lower edge and count for each occupied bin, sorted by edge.
    """
    edges, counts = np.unique(bins, return_counts=True)
    return [
        {key: float(edge), "count": int(count)} for edge, count in zip(edges, counts)
    ]


def _median(values: np.ndarray) -> float | None:
    """Take the median over finite entries.

    Arguments
    ---------
    values : np.ndarray
        Magnitude errors in mag or dimensionless selected quantities, shape (rows,).

    Returns
    -------
    float | None
        Median in the input units, or None when there are no finite entries.
    """
    finite = values[np.isfinite(values)]
    return float(np.median(finite)) if len(finite) else None


def _colour_medians(
    table: pd.DataFrame,
    z_bins: np.ndarray,
    finite_z: np.ndarray,
) -> list[dict[str, float | None]]:
    """Measure median original colours in each redshift bin.

    Arguments
    ---------
    table : pd.DataFrame
        One row per galaxy with six original AB magnitude columns, in mag.
    z_bins : np.ndarray
        Lower redshift bin edge for each row, dimensionless, shape (rows,).
    finite_z : np.ndarray
        Boolean mask of rows with finite redshift, shape (rows,).

    Returns
    -------
    list[dict[str, float | None]]
        Records keyed by the lower redshift edge and the five colours in mag, with None for unavailable medians.
    """
    bins = z_bins[finite_z]
    result = pd.DataFrame(index=np.unique(bins))
    for colour in COLOURS:
        blue, red = [
            table[f"mag_{band}"].to_numpy()[finite_z] for band in colour.split("-")
        ]
        with np.errstate(invalid="ignore"):
            difference = blue.astype(np.float64) - red
        difference[~np.isfinite(difference)] = np.nan
        result[colour] = pd.Series(difference).groupby(bins).median()
    return (
        result.rename_axis("z_lo")
        .reset_index()
        .astype(object)
        .fillna(None)
        .to_dict("records")
    )


def _lensing_histogram(
    values: np.ndarray,
    *,
    logarithmic: bool,
) -> dict[str, list[float] | list[int]]:
    """Bin a lensing quantity for the gold sample.

    Arguments
    ---------
    values : np.ndarray
        Dimensionless lensing measurements, shape (gold rows,).
    logarithmic : bool
        Use bins of width 0.1 in base-ten log space for positive values when true, or bins of width 0.01 in linear space otherwise.

    Returns
    -------
    dict[str, list[float] | list[int]]
        Bin edges in the original scale and integer bin counts. Both lists are empty when there are no usable values.
    """
    values = values[np.isfinite(values)].astype(np.float64, copy=False)
    if logarithmic:
        values = np.log10(values[values > 0])
    if not len(values):
        return {"edges": [], "counts": []}
    scale = 10 if logarithmic else 100
    lo = int(np.floor(values.min() * scale))
    hi = int(np.floor(values.max() * scale)) + 1
    edges = np.arange(lo, hi + 1, dtype=np.float64) / scale
    counts, _ = np.histogram(values, bins=edges)
    if logarithmic:
        edges = 10 ** edges
    return {"edges": edges.tolist(), "counts": counts.tolist()}


def summarise_catalogue(
    path: Path | str,
    area_deg2: float,
    config: SimpleNamespace,
) -> dict[str, Any]:
    """Return validation counts and medians from the needed HDF5 columns.

    Arguments
    ---------
    path : Path | str
        Combined HDF5 catalogue containing original magnitudes, sizes, redshifts, lensing quantities and the gold flag.
    area_deg2 : float
        Catalogue area in square degrees.
    config : SimpleNamespace
        Loaded Year 1 magnitude limit in mag, gold cuts and shear-noise limit.

    Returns
    -------
    dict[str, Any]
        Counts, distributions, median sizes in arcsec, colours and i-band errors in mag, and statistics for the gold sample and the shear check with densities per square arcminute. The count i_lt_L of totals, L being the faint limit cuts.year1_i, holds every row with a finite original i magnitude below the limit, with no bright limit and no redshift range. The median i-band error is measured in a window of 0.1 mag on either side of the limit, on the rows whose original i magnitude lies strictly inside it.

    Raises
    ------
    ValueError
        The area is nonpositive, the area or magnitude limit is not finite, or the stored gold flag of a row differs from the cuts of the present settings.

    Notes
    -----
    The gold counts come from the stored flag and the cut flow from the settings. The stored flag is therefore compared, row by row, with the flag that select gives for the same rows under the present settings, so that the two cannot contradict each other.
    """
    i_limit = config.cuts.year1_i
    if not isfinite(area_deg2) or area_deg2 <= 0 or not isfinite(i_limit):
        raise ValueError(
            "The catalogue area must be positive and the magnitude limit finite"
        )
    table = read_catalogue(
        path,
        [
            *MAG_COLUMNS,
            "a_hl",
            "z_true",
            "mag_i_obs",
            "mag_i_err",
            *LENSING_COLUMNS,
            "gold",
        ],
    )
    
    # Measure the counts and sizes in bins of original magnitude.
    magnitude = table["mag_i"].to_numpy()
    redshift = table["z_true"].to_numpy()
    finite_mag = np.isfinite(magnitude)
    finite_z = np.isfinite(redshift)
    mag_bins = _bins(magnitude, 2)
    z_bins = _bins(redshift, 10)
    year1 = finite_mag & (magnitude < i_limit)
    number_counts = _counts(mag_bins[finite_mag], "mag_lo")
    for row in number_counts:
        row["per_deg2"] = row["count"] / area_deg2
    size = table["a_hl"].to_numpy()
    finite_size = finite_mag & np.isfinite(size)
    sizes = pd.Series(size[finite_size]).groupby(mag_bins[finite_size]).median()
    
    # Require the stored gold flag to be the one that the present cuts give.
    gold = table["gold"].to_numpy(dtype=bool)
    present = select(table, config)["gold"].to_numpy(dtype=bool)
    differing = int(np.count_nonzero(gold != present))
    if differing:
        raise ValueError(
            f"The stored gold flag differs from the cuts of the present settings in {differing:,} rows: {path}. Run python scripts/catalogue/build.py."
        )
    
    # Measure lensing quantities and redshifts for the gold galaxies.
    selected = {
        column: table[column].to_numpy()[gold]
        for column in ("z_true", *LENSING_COLUMNS)
    }
    gold_rows = int(gold.sum())
    shear_noise = table["shape_noise"].to_numpy()[shear_check(table, config)]
    shear_rows = len(shear_noise)
    area_arcmin2 = area_deg2 * 3600
    i_label = str(float(i_limit)).replace(".", "_")
    
    # Measure the error in a window around the faint limit, 24.0 to 24.2 at the default 24.1.
    low, high = round(i_limit - 0.1, 6), round(i_limit + 0.1, 6)
    window = (magnitude > low) & (magnitude < high)
    return {
        "rows": len(table),
        "totals": {
            f"i_lt_{i_label}": int(year1.sum()),
            "i_lt_25_3": int(np.count_nonzero(finite_mag & (magnitude < 25.3))),
        },
        "number_counts": number_counts,
        "redshift_distribution": _counts(z_bins[year1 & finite_z], "z_lo"),
        "colours": _colour_medians(table, z_bins, finite_z),
        "sizes": [
            {"mag_lo": float(edge), "median_a_hl": float(value)}
            for edge, value in sizes.items()
        ],
        "median_i_error": _median(table["mag_i_err"].to_numpy()[window]),
        "selection_steps": selection_steps(table, config),
        "density": gold_rows / area_arcmin2,
        "shear": {
            "rows": shear_rows,
            "density": shear_rows / area_arcmin2,
            "effective_density": effective_density(shear_noise, area_arcmin2),
        },
        "gold": {
            "rows": gold_rows,
            "redshift_distribution": _counts(z_bins[gold & finite_z], "z_lo"),
            "medians": {column: _median(values) for column, values in selected.items()},
            "histograms": {
                column: _lensing_histogram(
                    selected[column],
                    logarithmic=column != "shape_noise",
                )
                for column in LENSING_COLUMNS
            },
        },
    }


def diffsky_depth(
    manifest: dict[str, Any],
    patch: int,
) -> dict[str, bool | list[dict[str, Any]]]:
    """Compare pre-cut Diffsky measurements with the patch's three reference shells.

    Arguments
    ---------
    manifest : dict[str, Any]
        Raw Diffsky manifest with per-shell magnitude peak bins in mag and counts of floor-halo rows before the cut.
    patch : int
        Diffsky patch with measured depth references.

    Returns
    -------
    dict[str, bool | list[dict[str, Any]]]
        Overall pass flag and per-shell evidence, with patch number, dimensionless redshift ranges, peak bin edges in mag and differences in percentage points when available.

    Raises
    ------
    ValueError
        No depth references were measured for this patch.
    """
    reference = DEPTH_REFERENCE.get(patch)
    if reference is None:
        raise ValueError(f"No depth references for Diffsky patch {patch}.")
    files = manifest.get("files", {})
    rows = []
    for step, (
        reference_z,
        reference_peak,
        reference_percent,
    ) in reference.items():
        details = files.get(f"shell_{step}.parquet", {}).get("details", {})
        depth = details.get("depth")
        row = {
            "patch": patch,
            "step": step,
            "status": "missing",
            "reference_z_range": list(reference_z),
            "expected_mag_bin_peak": list(reference_peak),
            "expected_floor_halo_bright_percent": reference_percent,
        }
        if depth:
            floor, bright = (
                depth.get("floor_halo_rows"),
                depth.get("floor_halo_bright_rows"),
            )
            percent = (
                100.0 * bright / floor
                if floor and bright is not None and 0 <= bright <= floor
                else None
            )
            delta = abs(percent - reference_percent) if percent is not None else None
            peak = depth.get("mag_bin_peak")
            passed = (
                peak == list(reference_peak)
                and delta is not None
                and delta <= DEPTH_TOLERANCE_PP
            )
            row.update(
                {
                    "status": "passed" if passed else "failed",
                    "z_range": details.get("z_range"),
                    "mag_bin_peak": peak,
                    "floor_halo_rows": floor,
                    "floor_halo_bright_rows": bright,
                    "floor_halo_bright_percent": percent,
                    "difference_percentage_points": delta,
                }
            )
        rows.append(row)
    return {"passed": all(row["status"] == "passed" for row in rows), "rows": rows}


def compare_filter_curves(path: Path | str) -> dict[str, dict[str, int | float | bool]]:
    """Compare all six Diffsky throughput grids against the matching lsst2023 curves.

    Arguments
    ---------
    path : Path | str
        HDF5 filter curves, with wavelength in Ångströms and dimensionless throughput in arrays of shape (wavelength samples,) per band.

    Returns
    -------
    dict[str, dict[str, int | float | bool]]
        Sample count, maximum absolute throughput difference and match flag for each band.

    Raises
    ------
    ValueError
        A filter lacks data, its wavelength grid is incompatible or its transmission differs from the reference beyond the tolerance.
    """
    results = {}
    with h5py.File(path, "r") as file:
        for band in "ugrizy":
            try:
                group = file[f"lsst_{band}"]
                wave, throughput = group["wave"][:], group["transmission"][:]
            except KeyError as error:
                raise ValueError(
                    f"Diffsky {band} filter is missing its wavelength or transmission"
                ) from error
            reference = load_filter(f"lsst2023-{band}")
            if (
                wave.ndim != 1
                or wave.shape != throughput.shape
                or len(wave) < 2
                or not np.isfinite(wave).all()
                or not np.isfinite(throughput).all()
                or not np.allclose(np.diff(wave), 1.0, rtol=0, atol=1e-7)
                or wave[0] > reference.wavelength[0] + 1e-7
                or wave[-1] < reference.wavelength[-1] - 1e-7
            ):
                raise ValueError(
                    f"Diffsky {band} filter has an incompatible wavelength grid"
                )
            
            # The source grids have floating-point wavelength offsets and different zero-padding.
            expected = np.interp(
                wave,
                reference.wavelength,
                reference.response,
                left=0.0,
                right=0.0,
            )
            deviation = float(np.max(np.abs(throughput - expected)))
            if deviation > 1e-12:
                raise ValueError(
                    f"Diffsky {band} filter differs from lsst2023 (max difference {deviation:.3g})"
                )
            results[band] = {
                "samples": len(wave),
                "max_absolute_difference": deviation,
                "match": True,
            }
    return results


def _stage_masks(
    table: pd.DataFrame,
    config: SimpleNamespace,
) -> dict[str, NDArray[np.bool_]]:
    """Select the galaxies compared at each stage.

    Arguments
    ---------
    table : pandas.DataFrame
        Rows with true redshift, original and observed i and the stored gold flag.
    config : types.SimpleNamespace
        Magnitude and redshift limits of the comparison cuts.

    Returns
    -------
    dict[str, numpy.typing.NDArray[numpy.bool_]]
        Masks keyed by stage in reading order, each of shape (rows,).
    """
    redshift = table["z_true"]
    return {
        "original": passes_cuts(table["mag_i"], redshift, config),
        "observed": passes_cuts(table["mag_i_obs"], redshift, config),
        "gold": table["gold"].to_numpy(dtype=bool),
    }


def stage_tables(
    paths: Mapping[str, str | Path],
    config: SimpleNamespace,
) -> dict[str, dict[str, pd.DataFrame]]:
    """Read the photometry and structure once and assemble the three comparisons.

    Arguments
    ---------
    paths : collections.abc.Mapping[str, str | Path]
        Combined HDF5 paths keyed by catalogue name.
    config : types.SimpleNamespace
        Magnitude and redshift limits of the comparison cuts.

    Returns
    -------
    dict[str, dict[str, pandas.DataFrame]]
        A table of all nine quantities for each stage and catalogue. The gold sample uses the observed magnitudes.
    """
    columns = [
        "z_true",
        *MAG_COLUMNS,
        *(f"{column}_obs" for column in MAG_COLUMNS),
        "a_hl",
        "b_hl",
        "gold",
    ]
    stages = {"original": {}, "observed": {}, "gold": {}}
    for name, path in paths.items():
        table = read_catalogue(path, columns)
        for stage, keep in _stage_masks(table, config).items():
            suffix = "" if stage == "original" else "_obs"
            magnitudes = {
                band: table[f"mag_{band}{suffix}"].to_numpy()[keep]
                for band in BANDS
            }
            stages[stage][name] = comparison_table(
                table["z_true"].to_numpy()[keep],
                magnitudes,
                table["a_hl"].to_numpy()[keep],
                table["b_hl"].to_numpy()[keep],
            )
    return stages


def compare_stages(
    stages: Mapping[str, Tables],
    config: SimpleNamespace,
) -> dict[str, dict[str, Any]]:
    """Measure the size, mean redshift and mismatch of every stage.

    Arguments
    ---------
    stages : collections.abc.Mapping[str, Tables]
        Comparison tables keyed by stage and catalogue.
    config : types.SimpleNamespace
        Settings with the shared catalogue area in square degrees.

    Returns
    -------
    dict[str, dict[str, Any]]
        Per-catalogue row counts, densities per square arcminute and mean redshifts, with mismatch values keyed by quantity for each stage. Missing measurements are None.
    """
    area_arcmin2 = config.diffsky.area_deg2 * 3600
    results = {}
    for stage, tables in stages.items():
        catalogues = {
            name: {
                "rows": len(table),
                "density": len(table) / area_arcmin2,
                "mean_redshift": _mean_redshift(table["z_true"].to_numpy()),
            }
            for name, table in tables.items()
        }
        distances = mismatch(tables)
        results[stage] = {
            "catalogues": catalogues,
            "mismatch": distances.astype(object).where(distances.notna(), None).to_dict(
                orient="index",
            ),
        }
    return results


def composition(
    paths: Mapping[str, str | Path],
    config: SimpleNamespace,
) -> dict[str, dict[str, dict[str, int | float | None]]]:
    """Count central, satellite and synthetic galaxies in each comparison stage.

    Arguments
    ---------
    paths : collections.abc.Mapping[str, str | Path]
        Combined HDF5 paths keyed by catalogue name.
    config : types.SimpleNamespace
        Magnitude and redshift limits of the comparison cuts.

    Returns
    -------
    dict[str, dict[str, dict[str, int | float | None]]]
        Counts by catalogue and stage, including all rows, with the largest finite p_merge for Diffsky. The maximum is None for Flagship 2 or when unavailable.
    """
    columns = ["z_true", "mag_i", "mag_i_obs", "gold", "is_central", "is_synthetic"]
    results = {}
    for name, path in paths.items():
        projection = [*columns, "p_merge"] if name == "diffsky" else columns
        table = read_catalogue(path, projection)
        centrals = table["is_central"].to_numpy(dtype=bool)
        synthetic = table["is_synthetic"].to_numpy(dtype=bool)
        counts = {}
        for stage, keep in {"all": slice(None), **_stage_masks(table, config)}.items():
            central = centrals[keep]
            central_count = int(np.count_nonzero(central))
            maximum = None
            if name == "diffsky":
                mergers = table["p_merge"].to_numpy()[keep]
                finite = mergers[np.isfinite(mergers)]
                if finite.size:
                    maximum = float(finite.max())
            counts[stage] = {
                "centrals": central_count,
                "satellites": int(central.size) - central_count,
                "synthetic": int(np.count_nonzero(synthetic[keep])),
                "max_p_merge": maximum,
            }
        results[name] = counts
    return results


def _mean_redshift(redshift: np.ndarray) -> float | None:
    """Return a finite average redshift as a JSON-compatible number.

    Arguments
    ---------
    redshift : numpy.ndarray
        Selected true redshifts, shape (rows,).

    Returns
    -------
    float | None
        Mean true redshift over the rows, or None for an empty sample.
    """
    return float(redshift.mean(dtype=np.float64)) if redshift.size else None


def summarise_patches(
    path: str | Path,
    config: SimpleNamespace,
) -> dict[str, dict[str, int | float | None]]:
    """Measure rows, gold density and gold redshifts in each configured patch.

    Arguments
    ---------
    path : str | Path
        Combined HDF5 catalogue containing patch numbers, gold flags and redshifts.
    config : types.SimpleNamespace
        Settings with the patch numbers and their total area in square degrees.

    Returns
    -------
    dict[str, dict[str, int | float | None]]
        Total and gold row counts, gold density per square arcminute, mean true redshift and gold rows below true redshift 0.3, keyed by patch number as text.
    """
    table = read_catalogue(path, ("patch", "gold", "z_true"))
    patches = config.diffsky.patches
    area_arcmin2 = (config.diffsky.area_deg2 / len(patches)) * 3600
    numbers = table["patch"].to_numpy()
    gold = table["gold"].to_numpy(dtype=bool)
    redshift = table["z_true"].to_numpy()
    results = {}
    for patch in patches:
        inside = numbers == patch
        gold_redshift = redshift[inside & gold]
        results[str(patch)] = {
            "rows": int(np.count_nonzero(inside)),
            "gold_rows": len(gold_redshift),
            "gold_density": len(gold_redshift) / area_arcmin2,
            "gold_mean_redshift": _mean_redshift(gold_redshift),
            "gold_rows_below_0_3": int(np.count_nonzero(gold_redshift < 0.3)),
        }
    return results


def _selection_statistics(
    table: pd.DataFrame,
    keep: NDArray[np.bool_],
    area_arcmin2: float,
) -> dict[str, int | float | None]:
    """Measure the gold sample for the given selection mask.

    Arguments
    ---------
    table : pandas.DataFrame
        Candidate rows with true redshifts.
    keep : numpy.typing.NDArray[numpy.bool_]
        Gold sample membership, shape (rows,).
    area_arcmin2 : float
        Catalogue sky area in square arcminutes.

    Returns
    -------
    dict[str, int | float | None]
        Row count, density per square arcminute, and mean and median true redshift.
    """
    redshift = table["z_true"].to_numpy()[keep]
    return {
        "rows": len(redshift),
        "density": len(redshift) / area_arcmin2,
        "mean_redshift": _mean_redshift(redshift),
        "median_redshift": float(np.median(redshift)) if redshift.size else None,
    }


def sensitivity(
    paths: Mapping[str, str | Path],
    config: SimpleNamespace,
    limits: Sequence[float] = (0.1, 0.5, 1.0),
) -> dict[str, Any]:
    """Measure how the size-ratio limit and synthetic galaxies affect the gold samples.

    Arguments
    ---------
    paths : collections.abc.Mapping[str, str | Path]
        Combined HDF5 paths keyed by catalogue name.
    config : types.SimpleNamespace
        Sky area and selection settings, which remain unchanged.
    limits : collections.abc.Sequence[float], default (0.1, 0.5, 1.0)
        Minimum squared size ratios to use, with the other settings held fixed.

    Returns
    -------
    dict[str, Any]
        Per-catalogue gold-sample statistics keyed by size-ratio limit under limits, plus the same statistics for Diffsky without its synthetic galaxies at the configured limit.
    """
    area_arcmin2 = config.diffsky.area_deg2 * 3600
    current = float(config.selection.resolution_min)
    trial_limits = tuple(float(limit) for limit in limits)
    trial_configs = {}
    for value in dict.fromkeys((*trial_limits, current)):
        trial = deepcopy(config)
        trial.selection.resolution_min = value
        trial_configs[value] = trial
    
    by_limit = {str(limit): {} for limit in trial_limits}
    without_synthetic = None
    for name, path in paths.items():
        columns = ["z_true", "mag_i_obs", "snr", "resolution"]
        if name == "diffsky":
            columns.append("is_synthetic")
        table = read_catalogue(path, columns)
        for value, trial in trial_configs.items():
            keep = select(table, trial)["gold"].to_numpy()
            key = str(value)
            if key in by_limit:
                by_limit[key][name] = _selection_statistics(table, keep, area_arcmin2)
            if name == "diffsky" and value == current:
                ordinary = keep & ~table["is_synthetic"].to_numpy(dtype=bool)
                without_synthetic = _selection_statistics(table, ordinary, area_arcmin2)
    return {"limits": by_limit, "diffsky_without_synthetic": without_synthetic}


def _reference_profile(
    redshift: ArrayLike,
    reference: Mapping[str, float],
) -> np.ndarray:
    """Evaluate the unnormalised reference curve.

    Arguments
    ---------
    redshift : numpy.typing.ArrayLike
        Non-negative true redshifts, dimensionless.
    reference : Mapping[str, float]
        Reference parameters containing the redshift scale z0 and exponent alpha.

    Returns
    -------
    numpy.ndarray
        Unnormalised profile values at the input redshifts.
    """
    z = np.asarray(redshift, dtype=np.float64)
    return z**2 * np.exp(-((z / reference["z0"]) ** reference["alpha"]))


def _reference_integral(
    reference: Mapping[str, float],
    z_min: float,
    z_max: float,
) -> float:
    """Integrate the reference profile over a redshift interval.

    Arguments
    ---------
    reference : Mapping[str, float]
        Reference parameters containing the redshift scale z0 and exponent alpha.
    z_min : float
        Lower true redshift, dimensionless.
    z_max : float
        Upper true redshift, dimensionless.

    Returns
    -------
    float
        Integral of the unnormalised profile.
    """
    return quad(_reference_profile, z_min, z_max, args=(reference,))[0]


def reference_redshift_distribution(
    redshift: ArrayLike,
    reference: Mapping[str, float] = SRD_YEAR1,
    *,
    z_min: float = 0.0,
    z_max: float = 3.0,
) -> np.ndarray:
    """Evaluate the effective number density of the Rubin Year 1 reference.

    Arguments
    ---------
    redshift : numpy.typing.ArrayLike
        True redshifts where the reference is evaluated, dimensionless.
    reference : Mapping[str, float], default SRD_YEAR1
        Effective number per square arcminute n_eff, redshift scale z0 and exponent alpha.
    z_min : float, default 0.0
        Lower true redshift of the reference sample, dimensionless.
    z_max : float, default 3.0
        Upper true redshift of the reference sample, dimensionless.

    Returns
    -------
    numpy.ndarray
        Galaxies per square arcminute per unit redshift at the input redshifts, zero outside the limits.
    """
    z = np.asarray(redshift, dtype=np.float64)
    inside = (z >= z_min) & (z <= z_max)
    density = np.zeros_like(z)
    normalisation = _reference_integral(reference, z_min, z_max)
    density[inside] = (
        reference["n_eff"] * _reference_profile(z[inside], reference) / normalisation
    )
    return density


def _weighted_sample(
    path: str | Path,
    config: SimpleNamespace,
) -> tuple[np.ndarray, np.ndarray]:
    """Read and weight true redshifts of gold galaxies below the shear-noise limit.

    Arguments
    ---------
    path : str | Path
        Combined HDF5 catalogue with the gold flag and shape noise columns.
    config : types.SimpleNamespace
        Settings with the shear-noise limit.

    Returns
    -------
    tuple[numpy.ndarray, numpy.ndarray]
        True redshifts and dimensionless Chang et al. (2013) equation 9 weights, in corresponding row order.
    """
    table = read_catalogue(path, ("z_true", "shape_noise", "gold"))
    selected = shear_check(table, config)
    redshift = table["z_true"].to_numpy()[selected]
    shape_noise = table["shape_noise"].to_numpy()[selected].astype(np.float64)
    intrinsic_variance = INTRINSIC_SHAPE_NOISE**2
    weights = intrinsic_variance / (intrinsic_variance + shape_noise**2)
    return redshift, weights


def reference_summary(
    paths: Mapping[str, str | Path],
    config: SimpleNamespace,
) -> dict[str, Any]:
    """Summarise the weighted gold galaxies below the shear-noise limit and the Rubin Year 1 reference.

    Arguments
    ---------
    paths : Mapping[str, str | Path]
        Combined HDF5 catalogue paths by catalogue name.
    config : types.SimpleNamespace
        Settings with the catalogue area and the redshift and shear-noise limits.

    Returns
    -------
    dict[str, Any]
        Reference parameters and reference mean and median true redshift, with effective density and weighted redshift statistics for each catalogue.
    """
    z_min = config.selection.z_min
    z_max = config.selection.z_max
    area_arcmin2 = config.diffsky.area_deg2 * 3600
    integral = _reference_integral(SRD_YEAR1, z_min, z_max)
    weighted_integral = quad(
        lambda z: z * _reference_profile(z, SRD_YEAR1), z_min, z_max,
    )[0]
    median = brentq(
        lambda z: _reference_integral(SRD_YEAR1, z_min, z) - integral / 2,
        z_min,
        z_max,
    )
    
    catalogues = {}
    for name, path in paths.items():
        redshift, weights = _weighted_sample(path, config)
        mean_redshift = median_redshift = None
        if redshift.size:
            mean_redshift = float(np.average(redshift, weights=weights))
            order = np.argsort(redshift)
            cumulative = np.cumsum(weights[order])
            middle = np.searchsorted(cumulative, cumulative[-1] / 2)
            median_redshift = float(redshift[order[middle]])
        catalogues[name] = {
            "effective_density": float(weights.sum() / area_arcmin2),
            "mean_redshift": mean_redshift,
            "median_redshift": median_redshift,
        }
    return {
        **SRD_YEAR1,
        "mean_redshift": float(weighted_integral / integral),
        "median_redshift": float(median),
        "catalogues": catalogues,
    }


def plot_redshift_reference(
    paths: Mapping[str, str | Path],
    config: SimpleNamespace,
) -> Figure:
    """Compare the weighted redshifts of gold galaxies below the shear-noise limit with Rubin Year 1.

    Arguments
    ---------
    paths : Mapping[str, str | Path]
        Combined HDF5 catalogue paths by catalogue name.
    config : types.SimpleNamespace
        Settings with the catalogue area and the redshift and shear-noise limits.

    Returns
    -------
    matplotlib.figure.Figure
        Effective galaxy densities per square arcminute per unit redshift.
    """
    z_min = config.selection.z_min
    z_max = config.selection.z_max
    area_arcmin2 = config.diffsky.area_deg2 * 3600
    edges = np.arange(z_min, z_max, 0.05)
    edges = np.append(edges[edges < z_max], z_max)
    figure = Figure(figsize=figure_size(), layout="constrained")
    axis = figure.subplots()
    for name, colour in CATALOGUE_COLOURS.items():
        redshift, weights = _weighted_sample(paths[name], config)
        counts, _ = np.histogram(redshift, bins=edges, weights=weights)
        axis.stairs(
            counts / (area_arcmin2 * np.diff(edges)),
            edges,
            baseline=None,
            color=colour,
            label=CATALOGUE_LABELS[name],
        )
    
    redshift = np.linspace(z_min, z_max, 600)
    reference = reference_redshift_distribution(redshift, z_min=z_min, z_max=z_max)
    axis.plot(redshift, reference, color="black", label="Rubin Year 1")
    axis.set(
        xlabel=LABELS["z_true"],
        ylabel="Galaxies per square arcminute\nper unit redshift",
        xlim=(z_min, z_max),
    )
    axis.legend()
    figure.suptitle("Gold galaxies below the shear-noise limit and Rubin Year 1")
    return figure


def plot_comparison(
    stages: Mapping[str, Mapping[str, pd.DataFrame]],
    config: SimpleNamespace,
) -> dict[str, Figure]:
    """Draw the shared comparisons for the three stages of the catalogue build.

    Arguments
    ---------
    stages : Mapping[str, Mapping[str, pandas.DataFrame]]
        Comparison tables keyed by stage and catalogue name.
    config : types.SimpleNamespace
        Settings with the area and comparison limits.

    Returns
    -------
    dict[str, matplotlib.figure.Figure]
        The standard count and corner figures, with the distances by stage.
    """
    rule = cuts_label(config)
    titles = {
        "original": f"Original ({rule})",
        "observed": f"Observed ({rule})",
        "gold": "Gold sample",
    }
    photometry = quantities(config, PHOTOMETRY)
    structure = quantities(config, ("z_true", "i", *STRUCTURE))
    figures = {}
    for stage, title in titles.items():
        tables = stages[stage]
        figures[f"{stage}_numbers"] = plot_numbers(tables, config, title)
        figures[f"{stage}_corner"] = plot_corner(tables, photometry, title)
        if stage != "observed":
            figures[f"{stage}_structure"] = plot_corner(tables, structure, title)
    distances = {stage: mismatch(tables) for stage, tables in stages.items()}
    figures["mismatch"] = plot_mismatch(distances)
    return figures


def _render_pdf(figure: Figure, part: Path) -> None:
    """Render a PDF into a temporary file that the caller publishes later.

    Arguments
    ---------
    figure : matplotlib.figure.Figure
        Figure drawn inside plot_style.
    part : pathlib.Path
        Temporary file beside the final PDF destination, from atomic_path.

    Notes
    -----
    The destination is replaced when the caller leaves atomic_path without an error, so a figure can be rendered long before it is published.
    """
    # Keep the temporary file on the same filesystem and give it a PDF suffix for save_pdf.
    temporary = part.with_suffix(".pdf")
    part.rename(temporary)
    try:
        save_pdf(figure, temporary)
        temporary.replace(part)
    finally:
        temporary.unlink(missing_ok=True)


def _holds_comparison(folder: Path) -> bool:
    """Tell whether an output folder holds a validation of both catalogues.

    Arguments
    ---------
    folder : pathlib.Path
        Root for the figures, tables and their manifests.

    Returns
    -------
    bool
        True when the folder holds a figure of the comparison, or a summary with a comparison key. A summary that cannot be read as JSON counts as none.
    """
    if any((folder / "figures" / "data_validation").glob("*.pdf")):
        return True
    report = folder / "tables" / "data_validation_summary.json"
    try:
        return "comparison" in json.loads(report.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return False


def main(argv: Sequence[str] | None = None, outputs: Path | str | None = None) -> None:
    """Validate the combined catalogues and write summaries and figures.

    Arguments
    ---------
    argv : Sequence[str] | None, default None
        Command arguments without the script name. None reads the process arguments.
    outputs : Path | str | None, default None
        Root for the figures, tables and their manifests. --outputs takes precedence. If neither names a folder, the command writes to outputs/ in the repository and requires both catalogues and the data root of the settings.

    Raises
    ------
    SystemExit
        The arguments are invalid, validation fails or argparse displays help.

    Notes
    -----
    The depth check is judged as soon as its rows are known and printed, before the transmission curves are compared and before any figure is drawn. A failed check therefore costs no drawing and writes nothing. The command writes no file until every result is computed and every figure is rendered to a temporary file beside its destination, and an error before that point removes the temporary files. Then the figures and then the summary replace the earlier files, and the records are written.
    Without --curve-file the transmission curves of every configured patch are compared with the reference, each from the folder of its own patch. The summary keeps the result of the first patch.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--data-root",
        type=Path,
        help="Folder for catalogue data (default: outputs/data)",
    )
    parser.add_argument(
        "--outputs",
        type=Path,
        metavar="FOLDER",
        help="Folder for the summary and figures (default: outputs/ in the repository)",
    )
    parser.add_argument("--catalogue", choices=(*CATALOGUES, "both"), default="both")
    parser.add_argument(
        "--curve-file",
        type=Path,
        help="Local Diffsky transmission-curves HDF5 file",
    )
    args = parser.parse_args(argv)
    destination = args.outputs if args.outputs is not None else outputs
    if destination is None and args.catalogue != "both":
        parser.error(
            "A validation of one catalogue has no comparison and no figures, "
            "so --outputs must name the folder for its summary."
        )
    if args.catalogue != "both" and _holds_comparison(Path(destination)):
        parser.error(
            f"The folder {destination} holds a validation of both catalogues. A validation of one catalogue would replace its summary and leave its figures: name another folder with --outputs."
        )
    
    # Check that each requested combined catalogue belongs to the present settings, then measure it.
    try:
        config = load()
        root = resolve_data_root(args.data_root, config)
        if destination is None:
            configured_root = getattr(config, "data_root", None) or DEFAULT_DATA_ROOT
            configured_root = Path(configured_root).expanduser().resolve()
            if root.expanduser().resolve() != configured_root:
                parser.error(
                    f"The data root {root} is not the one of the settings, "
                    "so --outputs must name the folder for the summary and the figures."
                )
            destination = OUTPUTS
        
        check_footprint(config)
        command = command_line(PROGRAM, argv)
        names = CATALOGUES if args.catalogue == "both" else (args.catalogue,)
        summary = {"catalogues": {}, "patches": {}, "year1_i": config.cuts.year1_i}
        combined = {name: check_catalogue(name, root, config) for name in names}
        inputs = list(combined.values())
        for name, path in combined.items():
            result = summarise_catalogue(path, config.diffsky.area_deg2, config)
            summary["catalogues"][name] = result
            summary["patches"][name] = summarise_patches(path, config)
            print(
                f"{CATALOGUE_LABELS[name]}: {result['rows']:,} rows; "
                f"{result['totals']}; {result['gold']['rows']:,} gold",
                flush=True,
            )
        
        # Compare Diffsky's raw depth and transmission curves with the references.
        if "diffsky" in names:
            patches = config.diffsky.patches
            manifests = [
                diffsky_folder(root, config, patch) / "manifest.json"
                for patch in patches
            ]
            if references_apply(config):
                depth = [
                    diffsky_depth(load_manifest(manifest), patch)
                    for patch, manifest in zip(patches, manifests, strict=True)
                ]
                summary["diffsky_depth"] = {
                    "passed": all(result["passed"] for result in depth),
                    "rows": [row for result in depth for row in result["rows"]],
                }
                
                # Judge the depth check at once, so that a failure costs no further reading and no drawing.
                for row in summary["diffsky_depth"]["rows"]:
                    print(f"Diffsky depth: {row}")
                if not summary["diffsky_depth"]["passed"]:
                    raise ValueError(
                        "Diffsky depth evidence did not meet the reference checks"
                    )
            else:
                summary["diffsky_depth"] = {"passed": True, "rows": []}
                print(
                    f"No reference values were measured for the Diffsky build {config.diffsky.catalogue}; the depth check is left out."
                )
            curve_files = [args.curve_file] if args.curve_file else [
                curves_location(manifest.parent, config.diffsky.catalogue)
                for manifest in manifests
            ]
            inputs.extend((*manifests, *curve_files))
            curves = [compare_filter_curves(curve_file) for curve_file in curve_files]
            summary["diffsky_filter_curves"] = curves[0]
            for band, metrics in summary["diffsky_filter_curves"].items():
                print(
                    f"Diffsky {band} vs speclite lsst2023: maximum difference {metrics['max_absolute_difference']:.3g} ({metrics['samples']:,} samples)"
                )
        
        # Add the cross-catalogue results only when both inputs are requested.
        stages = None
        if args.catalogue == "both":
            stages = stage_tables(combined, config)
            summary["comparison"] = compare_stages(stages, config)
            summary["composition"] = composition(combined, config)
            summary["sensitivity"] = sensitivity(combined, config)
            summary["reference"] = reference_summary(combined, config)
        else:
            print("A comparison needs both catalogues.")
        
        # Prepare the summary and every figure in temporary files beside their destinations. An error removes every temporary file, and a normal end replaces the figures and then the summary.
        outputs = Path(destination)
        report = outputs / "tables" / "data_validation_summary.json"
        folder = outputs / "figures" / "data_validation"
        paths = [report]
        with ExitStack() as pending:
            write_json(pending.enter_context(atomic_path(report)), summary)
            if stages is not None:
                with plot_style():
                    figures = plot_comparison(stages, config)
                    figures["gold_shear_reference"] = plot_redshift_reference(
                        combined, config,
                    )
                    for name, figure in figures.items():
                        path = folder / f"{name}.pdf"
                        part = pending.enter_context(atomic_path(path))
                        _render_pdf(figure, part)
                        paths.append(path)
        
        # Record each published file.
        row_count = sum(
            catalogue["rows"] for catalogue in summary["catalogues"].values()
        )
        for output in paths:
            record_file(
                output.parent / "manifest.json",
                output,
                source=inputs,
                command=command,
                row_count=row_count,
            )
            print(output)
    except (OSError, ValueError) as error:
        parser.exit(1, f"{' '.join(str(error).splitlines())}\n")
