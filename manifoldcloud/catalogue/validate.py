"""Summarise the combined catalogues and check Diffsky's raw depth and filters.

Run python scripts/catalogue/validate.py with the built HDF5 catalogues and, for Diffsky, the raw manifest and filter curves. It writes the validation summary and plots under outputs/tables and outputs/figures/data_validation with their manifests.
"""

import argparse
from collections.abc import Sequence
from math import isfinite
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import h5py
import numpy as np
import pandas as pd
from speclite.filters import load_filter

from manifoldcloud.acquisition.fetch_diffsky import diffsky_folder
from manifoldcloud.catalogue.build import catalogue_path, read_catalogue
from manifoldcloud.catalogue.harmonise import CATALOGUES, MAG_COLUMNS
from manifoldcloud.catalogue.selection import (
    LENSING_COLUMNS,
    effective_density,
    selection_steps,
)
from manifoldcloud.core.config import OUTPUTS, load, resolve_data_root
from manifoldcloud.core.provenance import (
    atomic_path,
    command_line,
    load_manifest,
    record_file,
    write_json,
)

PROGRAM = "scripts/catalogue/validate.py"
COLOURS = ("u-g", "g-r", "r-i", "i-z", "z-y")
DEPTH_REFERENCE = {
    442: ((0.10, 0.13), (22.0, 22.5), 63.0),
    392: ((0.24, 0.27), (24.5, 25.0), 1.4),
    300: ((0.62, 0.66), (26.5, 27.0), 0.0),
}
DEPTH_TOLERANCE_PP = 2.0
PALETTE = {"flagship": "#26669c", "diffsky": "#a6482d"}
LABELS = {"flagship": "Flagship 2", "diffsky": "Diffsky"}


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
    """Measure median noiseless colours in each redshift bin.

    Arguments
    ---------
    table : pd.DataFrame
        One row per galaxy with six noiseless AB magnitude columns, in mag.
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
    """Bin a lensing quantity for the selected sample.

    Arguments
    ---------
    values : np.ndarray
        Dimensionless lensing measurements, shape (selected rows,).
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
        Combined HDF5 catalogue containing noiseless magnitudes, sizes, redshifts, lensing quantities and selection flags.
    area_deg2 : float
        Catalogue area in square degrees.
    config : SimpleNamespace
        Loaded Year 1 magnitude limit in mag and lensing selection settings.

    Returns
    -------
    dict[str, Any]
        Counts, distributions, median sizes in arcsec, colours and i-band errors in mag, and selected-sample statistics including both densities per square arcminute.

    Raises
    ------
    ValueError
        The area is nonpositive or the area or magnitude limit is not finite.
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
            "sample",
        ],
    )
    
    # Measure the counts and sizes in bins of noiseless magnitude.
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
    
    # Extract the selected rows for lensing and redshift statistics.
    sample = table["sample"].to_numpy()
    selected = {
        column: table[column].to_numpy()[sample]
        for column in ("z_true", *LENSING_COLUMNS)
    }
    sample_rows = int(sample.sum())
    area_arcmin2 = area_deg2 * 3600
    i_label = str(float(i_limit)).replace(".", "_")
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
        "median_i_error": _median(
            table["mag_i_err"].to_numpy()[(magnitude > 24.0) & (magnitude < 24.2)]
        ),
        "selection_steps": selection_steps(table, config),
        "density": sample_rows / area_arcmin2,
        "effective_density": effective_density(selected["shape_noise"], area_arcmin2),
        "sample": {
            "rows": sample_rows,
            "redshift_distribution": _counts(z_bins[sample & finite_z], "z_lo"),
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


def diffsky_depth(manifest: dict[str, Any]) -> dict[str, bool | list[dict[str, Any]]]:
    """Compare pre-cut Diffsky measurements with the plan's three reference shells.

    Arguments
    ---------
    manifest : dict[str, Any]
        Raw Diffsky manifest with per-shell magnitude peak bins in mag and counts of floor-halo rows before the cut.

    Returns
    -------
    dict[str, bool | list[dict[str, Any]]]
        Overall pass flag and per-shell evidence, with dimensionless redshift ranges, peak bin edges in mag and differences in percentage points when available.
    """
    files = manifest.get("files", {})
    rows = []
    for step, (
        reference_z,
        reference_peak,
        reference_percent,
    ) in DEPTH_REFERENCE.items():
        details = files.get(f"shell_{step}.parquet", {}).get("details", {})
        depth = details.get("depth")
        row = {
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


def plot_summary(summary: dict[str, Any]) -> dict:
    """Return validation figures keyed by their output filename stem.

    Arguments
    ---------
    summary : dict[str, Any]
        Validation data with per-catalogue summaries under catalogues and the Year 1 magnitude limit in mag under year1_i.

    Returns
    -------
    dict[str, matplotlib.figure.Figure]
        Validation plots for the catalogue and selected-sample distributions.
    """
    import matplotlib.pyplot as plt
    
    # Draw the magnitude, redshift and size distributions.
    catalogues = summary["catalogues"]
    figures = {}
    for name, x_key, y_key, x_label, y_label, width in (
        (
            "number_counts",
            "mag_lo",
            "per_deg2",
            "Noiseless i magnitude (AB)",
            "Galaxies / deg² / 0.5 mag",
            0.5,
        ),
        (
            "redshift_distribution",
            "z_lo",
            "count",
            "True redshift",
            "Galaxies per Δz = 0.1",
            0.1,
        ),
        (
            "sizes",
            "mag_lo",
            "median_a_hl",
            "Noiseless i magnitude (AB)",
            "Median major half-light axis (arcsec)",
            0.5,
        ),
        (
            "sample_redshift_distribution",
            "z_lo",
            "count",
            "True redshift",
            "Selected galaxies per Δz = 0.1",
            0.1,
        ),
    ):
        figure, axis = plt.subplots(figsize=(8, 4.7), layout="constrained")
        for key, catalogue in catalogues.items():
            rows = (
                catalogue["sample"]["redshift_distribution"]
                if name == "sample_redshift_distribution"
                else catalogue[name]
            )
            x, y = [row[x_key] for row in rows], [row[y_key] for row in rows]
            if name == "sizes":
                axis.plot(
                    [value + width / 2 for value in x],
                    y,
                    color=PALETTE[key],
                    label=LABELS[key],
                    marker=".",
                )
            else:
                axis.bar(
                    x,
                    y,
                    width=width,
                    align="edge",
                    facecolor="none",
                    linewidth=1.1,
                    edgecolor=PALETTE[key],
                    label=LABELS[key],
                )
        if name == "number_counts":
            axis.set_yscale("log")
        if name == "redshift_distribution":
            axis.set_title(
                f"Noiseless i < {summary['year1_i']}",
                loc="left",
                fontsize=11,
            )
        axis.set(xlabel=x_label, ylabel=y_label)
        axis.legend()
        axis.grid(axis="y", alpha=0.22)
        figures[name] = figure
    
    # Draw one panel for each median colour versus redshift.
    figure, axes = plt.subplots(3, 2, figsize=(9, 8), sharex=True, layout="constrained")
    for axis, colour in zip(axes.flat, COLOURS):
        for key, catalogue in catalogues.items():
            rows = catalogue["colours"]
            y = [np.nan if row[colour] is None else row[colour] for row in rows]
            axis.plot(
                [row["z_lo"] + 0.05 for row in rows],
                y,
                color=PALETTE[key],
                marker="o",
                markersize=4,
                linestyle="none",
                label=LABELS[key],
            )
        axis.set(ylabel=f"Median {colour} (mag)")
        axis.grid(axis="y", alpha=0.22)
    axes.flat[0].legend()
    axes.flat[-1].set_visible(False)
    figure.supxlabel("True redshift")
    figures["colours"] = figure
    
    # Draw the histograms of the selected lensing quantities.
    for column, label in zip(
        LENSING_COLUMNS, ("Signal-to-noise", "Resolution", "Shape noise")
    ):
        figure, axis = plt.subplots(figsize=(8, 4.7), layout="constrained")
        for key, catalogue in catalogues.items():
            histogram = catalogue["sample"]["histograms"][column]
            if histogram["counts"]:
                axis.stairs(
                    histogram["counts"],
                    histogram["edges"],
                    color=PALETTE[key],
                    label=LABELS[key],
                )
            else:
                axis.plot([], [], color=PALETTE[key], label=LABELS[key])
        if column != "shape_noise":
            axis.set_xscale("log")
        axis.set(xlabel=label, ylabel="Selected galaxies per bin")
        axis.legend()
        axis.grid(axis="y", alpha=0.22)
        figures[f"sample_{column}"] = figure
    return figures


def main(argv: Sequence[str] | None = None, outputs: Path | str = OUTPUTS) -> None:
    """Validate the combined catalogues and write summaries and figures.

    Arguments
    ---------
    argv : Sequence[str] | None, default None
        Command arguments without the script name. None reads the process arguments.
    outputs : Path | str, default OUTPUTS
        Root for the figures, tables and their manifests.

    Raises
    ------
    SystemExit
        The arguments are invalid, validation fails or argparse displays help.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--data-root",
        type=Path,
        help="Folder for catalogue data (default: outputs/data)",
    )
    parser.add_argument("--catalogue", choices=(*CATALOGUES, "both"), default="both")
    parser.add_argument(
        "--curve-file",
        type=Path,
        help="Local Diffsky transmission-curves HDF5 file",
    )
    args = parser.parse_args(argv)
    
    # Measure each requested combined catalogue.
    try:
        config = load()
        root = resolve_data_root(args.data_root, config)
        command = command_line(PROGRAM, argv)
        names = CATALOGUES if args.catalogue == "both" else (args.catalogue,)
        summary = {"catalogues": {}, "year1_i": config.cuts.year1_i}
        inputs = []
        for name in names:
            path = catalogue_path(root, name)
            if not path.is_file():
                raise ValueError(
                    f"Missing combined catalogue: {path}. Run python scripts/catalogue/build.py."
                )
            inputs.append(path)
            result = summarise_catalogue(path, config.diffsky.area_deg2, config)
            summary["catalogues"][name] = result
            print(
                f"{LABELS[name]}: {result['rows']:,} rows; {result['totals']}; {result['sample']['rows']:,} selected",
                flush=True,
            )
        
        # Compare Diffsky's raw depth and transmission curves with the references.
        if "diffsky" in names:
            source = diffsky_folder(root, config)
            manifest = source / "manifest.json"
            curve_file = args.curve_file or (
                source
                / f"diffsky_{config.diffsky.catalogue}_transmission_curves.hdf5"
            )
            inputs.extend((manifest, curve_file))
            summary["diffsky_depth"] = diffsky_depth(load_manifest(manifest))
            summary["diffsky_filter_curves"] = compare_filter_curves(curve_file)
            for row in summary["diffsky_depth"]["rows"]:
                print(f"Diffsky depth: {row}")
            for band, metrics in summary["diffsky_filter_curves"].items():
                print(
                    f"Diffsky {band} vs speclite lsst2023: maximum difference {metrics['max_absolute_difference']:.3g} ({metrics['samples']:,} samples)"
                )
        
        # Publish the summary and figures using the noninteractive backend.
        import matplotlib.pyplot as plt
        
        plt.switch_backend("Agg")
        outputs = Path(outputs)
        report = outputs / "tables" / "data_validation_summary.json"
        write_json(report, summary)
        paths = [report]
        for name, figure in plot_summary(summary).items():
            path = outputs / "figures" / "data_validation" / f"{name}.png"
            try:
                with atomic_path(path) as part:
                    figure.savefig(part, format="png", dpi=160)
            finally:
                plt.close(figure)
            paths.append(path)
        
        # Record each published file and report whether the depth check passed.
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
        if "diffsky" in names and not summary["diffsky_depth"]["passed"]:
            raise ValueError(
                "Diffsky depth evidence did not meet the three-shell check"
            )
    except (OSError, ValueError) as error:
        parser.exit(1, f"{' '.join(str(error).splitlines())}\n")
