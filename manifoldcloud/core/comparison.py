"""Measure and draw comparisons of the two catalogues at each stage."""

from collections.abc import Mapping, Sequence
from types import SimpleNamespace

import numpy as np
import pandas as pd
from matplotlib.axes import Axes
from matplotlib.figure import Figure
from matplotlib.lines import Line2D
from matplotlib.ticker import MaxNLocator
from numpy.typing import ArrayLike, NDArray
from scipy.ndimage import gaussian_filter
from scipy.stats import ks_2samp

from manifoldcloud.core.plotting import (
    CATALOGUE_COLOURS,
    CATALOGUE_LABELS,
    STAGE_COLOURS,
    change_size,
    corner_size,
    figure_size,
)

COLOURS = ("u-g", "g-r", "r-i", "i-z", "z-y")
PHOTOMETRY = ("z", "i", *COLOURS)
STRUCTURE = ("log_a_hl", "axis_ratio")
_LABELS = {
    "z": r"$z$",
    "i": r"$i$",
    **{colour: f"${colour}$" for colour in COLOURS},
    "log_a_hl": r"$\log_{10}(a/\mathrm{arcsec})$",
    "axis_ratio": r"$b/a$",
}
_RANGES = {
    "u-g": (-1.5, 3.0),
    "g-r": (-0.5, 2.5),
    "r-i": (-0.5, 1.8),
    "i-z": (-0.5, 1.3),
    "z-y": (-1.0, 1.25),
    "log_a_hl": (-1.3, 0.6),
    "axis_ratio": (0.0, 1.0),
}

type Tables = Mapping[str, pd.DataFrame]
type Quantities = Mapping[str, tuple[str, tuple[float, float]]]


def quantities(
    config: SimpleNamespace,
    names: Sequence[str] | None = None,
) -> dict[str, tuple[str, tuple[float, float]]]:
    """Return labels and plotting ranges for the requested quantities.

    Arguments
    ---------
    config : types.SimpleNamespace
        Settings with the comparison limits in magnitude and redshift.
    names : collections.abc.Sequence[str] | None, default None
        Quantities in the desired order. None uses the photometry then the structure.

    Returns
    -------
    dict[str, tuple[str, tuple[float, float]]]
        Quantity names in the requested order, each with a mathematical label and its lower and upper plot limits.
    """
    ranges = {
        "z": (config.selection.z_min, config.selection.z_max),
        "i": (config.selection.i_min, config.cuts.year1_i),
        **_RANGES,
    }
    names = (*PHOTOMETRY, *STRUCTURE) if names is None else names
    return {name: (_LABELS[name], ranges[name]) for name in names}


def comparison_table(
    redshift: ArrayLike,
    magnitudes: Mapping[str, ArrayLike],
    major: ArrayLike | None = None,
    minor: ArrayLike | None = None,
) -> pd.DataFrame:
    """Build the comparison quantities at double precision.

    Arguments
    ---------
    redshift : numpy.typing.ArrayLike
        True redshifts, shape (rows,).
    magnitudes : collections.abc.Mapping[str, numpy.typing.ArrayLike]
        The six AB magnitude arrays keyed by band, each of shape (rows,).
    major : numpy.typing.ArrayLike | None, default None
        Major half-light axes in arcseconds, shape (rows,). None omits structure.
    minor : numpy.typing.ArrayLike | None, default None
        Minor half-light axes in arcseconds, shape (rows,). None omits structure.

    Returns
    -------
    pandas.DataFrame
        True redshift, i magnitude and five colours, with log size and axis ratio if axes are given.

    Raises
    ------
    ValueError
        Only one of the half-light axes is given.
    """
    if (major is None) != (minor is None):
        raise ValueError("Provide both half-light axes to compare structure")
    bands = {
        band: np.asarray(values, dtype=np.float64)
        for band, values in magnitudes.items()
    }
    columns = {"z": np.asarray(redshift, dtype=np.float64), "i": bands["i"]}
    with np.errstate(divide="ignore", invalid="ignore"):
        for colour in COLOURS:
            blue, red = colour.split("-")
            columns[colour] = bands[blue] - bands[red]
        if major is not None:
            major = np.asarray(major, dtype=np.float64)
            minor = np.asarray(minor, dtype=np.float64)
            columns["log_a_hl"] = np.log10(major)
            columns["axis_ratio"] = minor / major
    return pd.DataFrame(columns, copy=False)


def in_window(
    magnitude: ArrayLike,
    redshift: ArrayLike,
    config: SimpleNamespace,
) -> NDArray[np.bool_]:
    """Select the galaxies strictly inside the magnitude and redshift limits.

    Arguments
    ---------
    magnitude : numpy.typing.ArrayLike
        Noiseless or observed i magnitudes, shape (rows,).
    redshift : numpy.typing.ArrayLike
        True redshifts, shape (rows,).
    config : types.SimpleNamespace
        Settings with the bright, faint and redshift limits.

    Returns
    -------
    numpy.typing.NDArray[numpy.bool_]
        True for each galaxy inside the window, shape (rows,).
    """
    magnitude = np.asarray(magnitude)
    redshift = np.asarray(redshift)
    limits = config.selection
    return (
        (limits.i_min < magnitude)
        & (magnitude < config.cuts.year1_i)
        & (limits.z_min < redshift)
        & (redshift < limits.z_max)
    )


def mismatch(
    tables: Tables,
    names: Sequence[str] | None = None,
) -> pd.DataFrame:
    """Measure median differences and Kolmogorov–Smirnov distances.

    Arguments
    ---------
    tables : Tables
        Comparison table for each catalogue, keyed by catalogue name.
    names : collections.abc.Sequence[str] | None, default None
        Quantities in the desired order. None uses the columns of the Flagship 2 table.

    Returns
    -------
    pandas.DataFrame
        The two medians, their difference (Flagship 2 minus Diffsky), and the distance for each quantity. A missing distribution gives NaN for its median, difference and distance.
    """
    names = list(tables["flagship"]) if names is None else names
    records = []
    for name in names:
        flagship = tables["flagship"][name].to_numpy()
        diffsky = tables["diffsky"][name].to_numpy()
        flagship = flagship[np.isfinite(flagship)]
        diffsky = diffsky[np.isfinite(diffsky)]
        flagship_median = np.median(flagship) if flagship.size else np.nan
        diffsky_median = np.median(diffsky) if diffsky.size else np.nan
        distance = np.nan
        if flagship.size and diffsky.size:
            distance = ks_2samp(flagship, diffsky).statistic
        records.append((
            flagship_median, diffsky_median, flagship_median - diffsky_median,
            distance,
        ))
    return pd.DataFrame(
        records,
        index=pd.Index(names, name="quantity"),
        columns=("flagship_median", "diffsky_median", "median_difference", "ks_distance"),
    )


def _number_edges(lower: float, upper: float, step: float) -> NDArray[np.float64]:
    """Make fixed-width bins ending exactly at the comparison limit.

    Arguments
    ---------
    lower : float
        Lower comparison limit.
    upper : float
        Upper comparison limit.
    step : float
        Bin width in the units of the limits.

    Returns
    -------
    numpy.typing.NDArray[numpy.float64]
        Bin edges with a shorter final bin if the limits require it.
    """
    edges = lower + np.arange(int(np.ceil((upper - lower) / step))) * step
    return np.append(edges[edges < upper], upper)


def plot_numbers(tables: Tables, config: SimpleNamespace, title: str) -> Figure:
    """Draw redshift and magnitude number densities for the two catalogues.

    Arguments
    ---------
    tables : Tables
        Comparison table for each catalogue, keyed by catalogue name.
    config : types.SimpleNamespace
        Settings with the common area and the magnitude and redshift limits.
    title : str
        Stage and selection rule shown above the figure.

    Returns
    -------
    matplotlib.figure.Figure
        Two panels with redshift counts per square arcminute per unit redshift and i counts per square degree per magnitude.
    """
    limits = quantities(config, ("z", "i"))
    area = config.diffsky.area_deg2
    figure = Figure(figsize=figure_size(columns=2), layout="constrained")
    panels = figure.subplots(1, 2)
    for axis, (name, width, area_unit, ylabel) in zip(
        panels,
        (
            ("z", 0.05, area * 3600, "Galaxies per square arcminute per unit redshift"),
            ("i", 0.25, area, "Galaxies per square degree per magnitude"),
        ),
    ):
        label, (lower, upper) = limits[name]
        edges = _number_edges(lower, upper, width)
        for catalogue, colour in CATALOGUE_COLOURS.items():
            counts, _ = np.histogram(tables[catalogue][name], bins=edges)
            axis.stairs(
                counts / (area_unit * np.diff(edges)),
                edges,
                baseline=None,
                color=colour,
                label=CATALOGUE_LABELS[catalogue],
            )
        axis.set(xlabel=label, ylabel=ylabel, xlim=(lower, upper))
    panels[1].set_yscale("log")
    panels[0].legend()
    figure.suptitle(title)
    return figure


def enclosing_levels(
    counts: ArrayLike,
    fractions: ArrayLike,
) -> NDArray[np.float64]:
    """Return the density thresholds enclosing the given histogram fractions.

    Arguments
    ---------
    counts : numpy.typing.ArrayLike
        Two-dimensional histogram with non-negative cell counts.
    fractions : numpy.typing.ArrayLike
        Fractions between zero and one, in the requested order.

    Returns
    -------
    numpy.typing.NDArray[numpy.float64]
        The threshold for each fraction. Cells at or above the threshold contain at least that fraction of the total mass.
    """
    targets = np.asarray(fractions, dtype=np.float64)
    densities = np.sort(np.asarray(counts, dtype=np.float64).ravel())[::-1]
    if not densities.size:
        return np.zeros_like(targets)
    cumulative = densities.cumsum()
    if cumulative[-1] == 0:
        return np.zeros_like(targets)
    return densities[np.searchsorted(cumulative, targets * cumulative[-1])]


def _corner_panel(
    axis: Axes,
    tables: Tables,
    sampled: Tables,
    names: tuple[str, str],
    edges: tuple[NDArray[np.float64], NDArray[np.float64]],
    rng: np.random.Generator,
) -> None:
    """Draw the outer points and enclosing contours in one lower panel.

    Arguments
    ---------
    axis : matplotlib.axes.Axes
        Axis for the pair of quantities.
    tables : Mapping[str, pandas.DataFrame]
        Full comparison table for each catalogue.
    sampled : Mapping[str, pandas.DataFrame]
        The same random selection of rows for every panel.
    names : tuple[str, str]
        Column names for the horizontal and vertical quantities.
    edges : tuple of numpy.typing.NDArray[numpy.float64]
        Bin edges for the horizontal and vertical quantities.
    rng : numpy.random.Generator
        Generator for shuffling the two colours of points together.
    """
    x_name, y_name = names
    x_edges, y_edges = edges
    contours = {}
    point_groups = []
    point_colours = []
    for catalogue, colour in CATALOGUE_COLOURS.items():
        table = tables[catalogue]
        counts, _, _ = np.histogram2d(table[x_name], table[y_name], bins=edges)
        if not counts.any():
            continue
        densities = gaussian_filter(counts, 1.0)
        levels = enclosing_levels(densities, (0.25, 0.50, 0.75))
        contours[colour] = densities, levels
        
        drawn = sampled[catalogue]
        x = drawn[x_name].to_numpy()
        y = drawn[y_name].to_numpy()
        in_range = (
            (x >= x_edges[0]) & (x <= x_edges[-1])
            & (y >= y_edges[0]) & (y <= y_edges[-1])
        )
        x, y = x[in_range], y[in_range]
        x_cell = np.searchsorted(x_edges, x, side="right") - 1
        y_cell = np.searchsorted(y_edges, y, side="right") - 1
        x_cell = np.minimum(x_cell, len(x_edges) - 2)
        y_cell = np.minimum(y_cell, len(y_edges) - 2)
        outside = densities[x_cell, y_cell] < levels[-1]
        point_groups.append(np.column_stack((x[outside], y[outside])))
        point_colours.append(np.repeat(colour, np.count_nonzero(outside)))
    
    if point_groups:
        points = np.concatenate(point_groups)
        colours = np.concatenate(point_colours)
        order = rng.permutation(len(points))
        axis.scatter(
            points[order, 0],
            points[order, 1],
            c=colours[order],
            s=1.2,
            alpha=0.45,
            linewidths=0,
            edgecolors="none",
            rasterized=True,
            zorder=1,
        )
    
    centres = ((x_edges[:-1] + x_edges[1:]) / 2, (y_edges[:-1] + y_edges[1:]) / 2)
    widths = np.array([1.6, 1.1, 0.7])
    for colour, (densities, levels) in contours.items():
        # Coincident levels share a line and keep the width of the inner contour.
        unique_levels, first = np.unique(levels, return_index=True)
        axis.contour(
            *centres,
            densities.T,
            levels=unique_levels,
            colors=[colour],
            linewidths=widths[first],
            linestyles="solid",
            zorder=2,
        )


def plot_corner(
    tables: Tables,
    quantities: Quantities,
    title: str,
    points: int = 8000,
    seed: int = 0,
) -> Figure:
    """Draw the catalogue distributions and contours on the lower triangle.

    Arguments
    ---------
    tables : Mapping[str, pandas.DataFrame]
        Comparison tables keyed by catalogue name.
    quantities : Quantities
        Column names in display order, each with a mathematical label and range.
    title : str
        Stage and rule to put above the panels.
    points : int, default 8000
        Maximum number of galaxies drawn from each catalogue for the outer points.
    seed : int, default 0
        Random seed for selecting and shuffling the displayed galaxies.

    Returns
    -------
    matplotlib.figure.Figure
        Figure with the diagonal distributions and the two-dimensional comparisons.
    """
    names = tuple(quantities)
    width, height = corner_size(len(names))
    figure = Figure(figsize=(width, height))
    axes = figure.subplots(len(names), len(names), squeeze=False)
    edges = {
        name: np.linspace(*limits, 61)
        for name, (_, limits) in quantities.items()
    }
    rng = np.random.default_rng(seed)
    sampled = {
        catalogue: tables[catalogue].iloc[
            rng.choice(
                len(tables[catalogue]),
                min(points, len(tables[catalogue])),
                replace=False,
            )
        ]
        for catalogue in CATALOGUE_LABELS
    }
    
    for row, y_name in enumerate(names):
        y_label, y_limits = quantities[y_name]
        for column, x_name in enumerate(names):
            axis = axes[row, column]
            x_label, x_limits = quantities[x_name]
            if column > row:
                axis.set_visible(False)
                continue
            axis.set_xlim(x_limits)
            axis.xaxis.set_major_locator(MaxNLocator(nbins=4, prune="both"))
            axis.tick_params(labelbottom=row == len(names) - 1)
            if row == len(names) - 1:
                axis.set_xlabel(x_label)
            
            if row == column:
                for catalogue, colour in CATALOGUE_COLOURS.items():
                    counts, _ = np.histogram(tables[catalogue][x_name], edges[x_name])
                    total = counts.sum()
                    density = counts
                    if total:
                        density = counts / (total * np.diff(edges[x_name]))
                    axis.stairs(density, edges[x_name], color=colour)
                axis.tick_params(labelleft=False)
                continue
            
            _corner_panel(
                axis,
                tables,
                sampled,
                (x_name, y_name),
                (edges[x_name], edges[y_name]),
                rng,
            )
            axis.set_ylim(y_limits)
            axis.yaxis.set_major_locator(MaxNLocator(nbins=4, prune="both"))
            axis.tick_params(labelleft=column == 0)
            if column == 0:
                axis.set_ylabel(y_label)
    
    handles = [
        Line2D([], [], color=CATALOGUE_COLOURS[catalogue], label=label)
        for catalogue, label in CATALOGUE_LABELS.items()
    ]
    if len(names) > 1:
        handles.extend(
            Line2D([], [], color="black", linewidth=width, label=f"{fraction}%")
            for fraction, width in ((25, 1.6), (50, 1.1), (75, 0.7))
        )
        handles.append(
            Line2D(
                [],
                [],
                color="black",
                marker=".",
                markersize=4,
                alpha=0.45,
                linestyle="none",
                label=f"outside 75% (of {points:,} drawn)",
            )
        )
    legend_columns = len(handles) if len(names) >= 4 else 2
    top_margin = 0.9 if len(names) >= 4 or len(names) == 1 else 1.25
    figure.suptitle(title, y=1 - 0.12 / height)
    figure.legend(
        handles=handles,
        loc="upper center",
        bbox_to_anchor=(0.5, 1 - 0.42 / height),
        ncols=legend_columns,
        borderaxespad=0,
        columnspacing=1.1,
    )
    figure.subplots_adjust(
        left=0.75 / width,
        right=1 - 0.2 / width,
        bottom=0.65 / height,
        top=1 - top_margin / height,
        wspace=0.05,
        hspace=0.05,
    )
    return figure


def _change_panels(
    quantities: Quantities,
    title: str,
) -> tuple[Figure, NDArray]:
    """Set up the panels of a change or share-kept figure.

    Arguments
    ---------
    quantities : Quantities
        Quantity names with mathematical labels and plot ranges.
    title : str
        Figure title.

    Returns
    -------
    tuple[matplotlib.figure.Figure, numpy.typing.NDArray]
        Figure and one row of axes in quantity order.
    """
    figure = Figure(figsize=change_size(len(quantities)), layout="constrained")
    panels = figure.subplots(1, len(quantities), squeeze=False)[0]
    for axis, (label, limits) in zip(panels, quantities.values()):
        axis.set(xlabel=label, xlim=limits)
    figure.suptitle(title)
    return figure, panels


def plot_change(
    before: Tables,
    after: Tables,
    quantities: Quantities,
    title: str,
) -> Figure:
    """Draw how the distribution of each quantity changes across a stage.

    Arguments
    ---------
    before : Tables
        Comparison table for each catalogue before the stage.
    after : Tables
        Comparison table for each catalogue after the stage.
    quantities : Quantities
        Quantity names with mathematical labels and plot ranges.
    title : str
        Stage and selection rule shown above the figure.

    Returns
    -------
    matplotlib.figure.Figure
        Probability density before and after the stage in one panel per quantity.
    """
    figure, panels = _change_panels(quantities, title)
    for axis, (name, (_, limits)) in zip(panels, quantities.items()):
        edges = np.linspace(*limits, 41)
        for catalogue, colour in CATALOGUE_COLOURS.items():
            for tables, stage, linestyle, linewidth in (
                (before, "before", ":", 1.0),
                (after, "after", "-", 1.4),
            ):
                counts, _ = np.histogram(tables[catalogue][name], bins=edges)
                weight = counts.sum() * np.diff(edges)
                density = np.divide(counts, weight, out=np.zeros(40), where=weight > 0)
                axis.stairs(
                    density,
                    edges,
                    baseline=None,
                    color=colour,
                    linestyle=linestyle,
                    linewidth=linewidth,
                    label=f"{CATALOGUE_LABELS[catalogue]} {stage}",
                )
    panels[0].set_ylabel("Probability density")
    panels[0].legend()
    return figure


def plot_kept_share(
    before: Tables,
    after: Tables,
    quantities: Quantities,
    title: str,
) -> Figure:
    """Draw the fraction of galaxies kept in each bin across a selection.

    Arguments
    ---------
    before : Tables
        Comparison table for each catalogue before the selection.
    after : Tables
        Comparison table of the kept rows for each catalogue.
    quantities : Quantities
        Quantity names with mathematical labels and plot ranges.
    title : str
        Stage and selection rule shown above the figure.

    Returns
    -------
    matplotlib.figure.Figure
        Share kept for each catalogue, with bins of fewer than 50 galaxies left empty.
    """
    figure, panels = _change_panels(quantities, title)
    for axis, (name, (_, limits)) in zip(panels, quantities.items()):
        edges = np.linspace(*limits, 41)
        for catalogue, colour in CATALOGUE_COLOURS.items():
            total, _ = np.histogram(before[catalogue][name], bins=edges)
            kept, _ = np.histogram(after[catalogue][name], bins=edges)
            share = np.divide(kept, total, out=np.full(40, np.nan), where=total >= 50)
            axis.stairs(
                share,
                edges,
                baseline=None,
                color=colour,
                label=CATALOGUE_LABELS[catalogue],
            )
        axis.set_ylim(0, 1)
    panels[0].set_ylabel("Share kept")
    panels[0].legend()
    return figure


def change_table(
    before: Tables,
    after: Tables,
    quantities: Quantities,
) -> pd.DataFrame:
    """Measure how a stage changes the counts and medians of both catalogues.

    Arguments
    ---------
    before : Tables
        Comparison table for each catalogue before the stage.
    after : Tables
        Comparison table for each catalogue after the stage.
    quantities : Quantities
        Quantity names with mathematical labels and plot ranges.

    Returns
    -------
    pandas.DataFrame
        Counts and medians before and after the stage and median differences, indexed by catalogue and quantity.
    """
    records = []
    for catalogue in CATALOGUE_LABELS:
        original, changed = before[catalogue], after[catalogue]
        for name in quantities:
            old_median = original[name].median()
            new_median = changed[name].median()
            records.append((
                catalogue, name, len(original), len(changed),
                old_median, new_median, new_median - old_median,
            ))
    return pd.DataFrame.from_records(
        records,
        columns=(
            "catalogue", "quantity", "rows_before", "rows_after",
            "median_before", "median_after", "median_change",
        ),
    ).set_index(["catalogue", "quantity"])


def plot_mismatch(stages: Mapping[str, pd.DataFrame]) -> Figure:
    """Draw the Kolmogorov–Smirnov distances for all three stages.

    Arguments
    ---------
    stages : collections.abc.Mapping[str, pandas.DataFrame]
        Mismatch tables for the noiseless, observed and sample stages.

    Returns
    -------
    matplotlib.figure.Figure
        One panel of grouped bars showing nine distances per stage.
    """
    names = (*PHOTOMETRY, *STRUCTURE)
    x = np.arange(len(names))
    figure = Figure(figsize=figure_size(), layout="constrained")
    axis = figure.subplots()
    for offset, (stage, colour) in zip((-0.25, 0, 0.25), STAGE_COLOURS.items()):
        axis.bar(
            x + offset,
            stages[stage].loc[list(names), "ks_distance"],
            width=0.25,
            fill=False,
            edgecolor=colour,
            linewidth=1.4,
            label=stage.capitalize(),
        )
    axis.set_xticks(x, [_LABELS[name] for name in names], rotation=35, ha="right")
    axis.set_ylabel("Kolmogorov–Smirnov distance")
    axis.legend()
    return figure


def outside_ranges(tables: Tables, quantities: Quantities) -> pd.DataFrame:
    """Count the percentage of each catalogue left out of each plot range.

    Arguments
    ---------
    tables : Tables
        Comparison table for each catalogue.
    quantities : Quantities
        Quantity names with mathematical labels and plot ranges.

    Returns
    -------
    pandas.DataFrame
        Percentage outside each range, indexed by quantity with a column per catalogue. An empty catalogue gives NaN.
    """
    percentages = {}
    for catalogue, table in tables.items():
        percentages[catalogue] = [
            100 * (~table[name].between(lower, upper)).mean()
            for name, (_, (lower, upper)) in quantities.items()
        ]
    return pd.DataFrame(percentages, index=pd.Index(quantities, name="quantity"))
