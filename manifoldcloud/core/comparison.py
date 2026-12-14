"""Measure and draw comparisons of the two catalogues at each stage."""

from collections.abc import Mapping, Sequence
from types import SimpleNamespace

import numpy as np
import pandas as pd
from matplotlib.axes import Axes
from matplotlib.colors import to_rgb
from matplotlib.figure import Figure
from matplotlib.lines import Line2D
from matplotlib.ticker import MaxNLocator
from numpy.typing import ArrayLike, NDArray
from scipy.ndimage import gaussian_filter, map_coordinates
from scipy.stats import ks_2samp

from manifoldcloud.core.plotting import (
    CATALOGUE_COLOURS,
    CATALOGUE_LABELS,
    STAGE_COLOURS,
    corner_size,
    figure_size,
    text_scale,
    text_sizes,
)

COLOURS = ("u-g", "g-r", "r-i", "i-z", "z-y")
PHOTOMETRY = ("z_true", "i", *COLOURS)
STRUCTURE = ("log_a_hl", "axis_ratio")
LABELS = {
    "z_true": r"$z_\mathrm{true}$",
    "i": r"$i$",
    **{colour: f"${colour}$" for colour in COLOURS},
    "log_a_hl": r"$\log_{10}(a/\mathrm{arcsec})$",
    "axis_ratio": r"$b/a$",
    # The symbols of the lensing quantities follow Zhang et al. (2026).
    "snr": r"Signal-to-noise ratio $\mu$",
    "resolution": r"Squared size ratio $\eta$",
    "shape_noise": r"Shear noise $\sigma_\gamma$",
}
# A tick label has the width of one group of bars, so the size label takes two lines there.
_TICK_LABELS = {**LABELS, "log_a_hl": "$\\log_{10}$\n$(a/\\mathrm{arcsec})$"}
# The columns of a mismatch table, each with its heading in a printed table.
MISMATCH_LABELS = {
    "flagship_median": "Flagship 2 median",
    "diffsky_median": "Diffsky median",
    "median_difference": "Median difference",
    "ks_distance": "KS distance",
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
# A corner panel measures density in cells and colours the outer galaxies in finer cells.
_DENSITY_CELLS = 60
_COLOUR_CELLS = 4 * _DENSITY_CELLS
_GALAXY_OPACITY = 0.3
# A change or share-kept figure puts at most this many panels in a row.
_CHANGE_COLUMNS = 3
# Enclosed share, line style, width in points and dash cap of each contour, before text_scale.
_CONTOURS = (
    (0.75, "solid", 1.1, "butt"),
    (0.50, (0, (4.5, 2.0)), 1.1, "butt"),
    (0.25, (0, (0.01, 1.7)), 1.6, "round"),
)

type Tables = Mapping[str, pd.DataFrame]
type Quantities = Mapping[str, tuple[str, tuple[float, float]]]


def quantities(
    config: SimpleNamespace,
    names: Sequence[str],
) -> dict[str, tuple[str, tuple[float, float]]]:
    """Return labels and plotting ranges for the requested quantities.

    Arguments
    ---------
    config : types.SimpleNamespace
        Settings with the comparison limits in magnitude and redshift.
    names : collections.abc.Sequence[str]
        Quantities in the desired order.

    Returns
    -------
    dict[str, tuple[str, tuple[float, float]]]
        Quantity names in the requested order, each with a mathematical label and its lower and upper plot limits.
    """
    ranges = {
        "z_true": (config.selection.z_min, config.selection.z_max),
        "i": (config.selection.i_min, config.cuts.year1_i),
        **_RANGES,
    }
    return {name: (LABELS[name], ranges[name]) for name in names}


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
    columns = {"z_true": np.asarray(redshift, dtype=np.float64), "i": bands["i"]}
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


def cuts_label(config: SimpleNamespace) -> str:
    """Write the magnitude and redshift cuts in the notation of the figures.

    Arguments
    ---------
    config : types.SimpleNamespace
        Settings with the bright, faint and redshift limits.

    Returns
    -------
    str
        The two cuts as mathematical text, with the redshift written as the true redshift.
    """
    limits = config.selection
    return (
        f"${limits.i_min:g} < i < {config.cuts.year1_i:g}$, "
        rf"${limits.z_min:g} < z_\mathrm{{true}} < {limits.z_max:g}$"
    )


def cuts_text(config: SimpleNamespace) -> str:
    """Write the magnitude and redshift cuts as plain text for a printed line.

    Arguments
    ---------
    config : types.SimpleNamespace
        Settings with the bright, faint and redshift limits.

    Returns
    -------
    str
        The two cuts in one line, with the redshift written as z_true.
    """
    limits = config.selection
    return (
        f"{limits.i_min:g} < i < {config.cuts.year1_i:g}, "
        f"{limits.z_min:g} < z_true < {limits.z_max:g}"
    )


def passes_cuts(
    magnitude: ArrayLike,
    redshift: ArrayLike,
    config: SimpleNamespace,
) -> NDArray[np.bool_]:
    """Select the galaxies strictly inside the magnitude and redshift limits.

    Arguments
    ---------
    magnitude : numpy.typing.ArrayLike
        Original or observed i magnitudes, shape (rows,).
    redshift : numpy.typing.ArrayLike
        True redshifts, shape (rows,).
    config : types.SimpleNamespace
        Settings with the bright, faint and redshift limits.

    Returns
    -------
    numpy.typing.NDArray[numpy.bool_]
        True for each galaxy that passes all four cuts, shape (rows,).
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
        columns=tuple(MISMATCH_LABELS),
    )


def stage_summary(tables: Tables, config: SimpleNamespace) -> pd.DataFrame:
    """Count the galaxies of each catalogue and give their density and mean redshift.

    Arguments
    ---------
    tables : Tables
        Comparison table for each catalogue, keyed by catalogue name.
    config : types.SimpleNamespace
        Settings with the common area in square degrees.

    Returns
    -------
    pandas.DataFrame
        One row for each catalogue, named by its label, with the columns Rows, Per square arcminute and Mean redshift. The mean is that of the true redshift.
    """
    area_arcmin2 = config.diffsky.area_deg2 * 60**2
    summary = pd.DataFrame(
        {
            CATALOGUE_LABELS[name]: {
                "Rows": len(table),
                "Per square arcminute": len(table) / area_arcmin2,
                "Mean redshift": table["z_true"].mean(),
            }
            for name, table in tables.items()
        },
    ).T
    summary["Rows"] = summary["Rows"].astype(int)
    return summary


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
    limits = quantities(config, ("z_true", "i"))
    area = config.diffsky.area_deg2
    figure = Figure(figsize=figure_size(columns=2), layout="constrained")
    panels = figure.subplots(1, 2)
    for axis, (name, width, area_unit, ylabel) in zip(
        panels,
        (
            (
                "z_true", 0.05, area * 3600,
                "Galaxies per square arcminute per unit redshift",
            ),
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


def _cell_indices(
    values: ArrayLike,
    limits: tuple[float, float],
    cells: int,
) -> NDArray[np.int64]:
    """Find the cell that holds each value between two limits.

    Arguments
    ---------
    values : numpy.typing.ArrayLike
        Values of one quantity, shape (rows,).
    limits : tuple[float, float]
        Lower and upper limits of the range.
    cells : int
        Number of equal cells between the limits.

    Returns
    -------
    numpy.typing.NDArray[numpy.int64]
        Cell number of each value, shape (rows,). A value at the upper limit belongs to the last cell. A value outside the limits, or one that is not finite, gets -1.
    """
    values = np.asarray(values, dtype=np.float64)
    lower, upper = limits
    with np.errstate(invalid="ignore"):
        inside = (values >= lower) & (values <= upper)
        indices = np.floor((values - lower) / (upper - lower) * cells)
    indices = np.minimum(indices, cells - 1)
    return np.where(inside, indices, -1).astype(np.int64)


def _panel_counts(
    x_cells: NDArray[np.int64],
    y_cells: NDArray[np.int64],
) -> NDArray[np.int64]:
    """Count the galaxies of one catalogue in each colour cell of a panel.

    Arguments
    ---------
    x_cells : numpy.typing.NDArray[numpy.int64]
        Colour cell of each galaxy along the horizontal quantity, shape (rows,).
    y_cells : numpy.typing.NDArray[numpy.int64]
        Colour cell of each galaxy along the vertical quantity, shape (rows,).

    Returns
    -------
    numpy.typing.NDArray[numpy.int64]
        Counts with the horizontal quantity first, shape (_COLOUR_CELLS, _COLOUR_CELLS). A galaxy outside either range is left out.
    """
    inside = (x_cells >= 0) & (y_cells >= 0)
    flat = x_cells[inside] * _COLOUR_CELLS + y_cells[inside]
    counts = np.bincount(flat, minlength=_COLOUR_CELLS**2)
    return counts.reshape(_COLOUR_CELLS, _COLOUR_CELLS)


def contour_layers(
    counts: ArrayLike,
) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.int64]]:
    """Split one catalogue's panel into a contoured density and its outer galaxies.

    Arguments
    ---------
    counts : numpy.typing.ArrayLike
        Galaxies in each colour cell, shape (_COLOUR_CELLS, _COLOUR_CELLS).

    Returns
    -------
    tuple[numpy.typing.NDArray[numpy.float64], numpy.typing.NDArray[numpy.float64], numpy.typing.NDArray[numpy.int64]]
        The smoothed density in the density cells, shape (_DENSITY_CELLS, _DENSITY_CELLS). The density thresholds that enclose 75%, 50% and 25% of the galaxies, shape (3,). The counts of the galaxies outside the 75% contour in each colour cell, with the shape of the input.

    Notes
    -----
    The density is interpolated to the centres of the colour cells before it is compared with the 75% threshold. The outer galaxies therefore end at the drawn contour and not at the edges of the coarser density cells.
    """
    counts = np.asarray(counts, dtype=np.int64)
    factor = _COLOUR_CELLS // _DENSITY_CELLS
    coarse = counts.reshape(_DENSITY_CELLS, factor, _DENSITY_CELLS, factor)
    densities = gaussian_filter(coarse.sum(axis=(1, 3)).astype(np.float64), 1.0)
    levels = enclosing_levels(densities, [share for share, *_ in _CONTOURS])
    centres = (np.arange(_COLOUR_CELLS) + 0.5) / factor - 0.5
    fine = map_coordinates(
        densities,
        np.meshgrid(centres, centres, indexing="ij"),
        order=1,
        mode="nearest",
    )
    return densities, levels, np.where(fine < levels[0], counts, 0)


def blend_counts(counts: Mapping[str, ArrayLike]) -> NDArray[np.float64]:
    """Colour each cell by the galaxies that the catalogues put in it.

    Arguments
    ---------
    counts : collections.abc.Mapping[str, numpy.typing.ArrayLike]
        Galaxy counts keyed by catalogue name, all of one shape.

    Returns
    -------
    numpy.typing.NDArray[numpy.float64]
        Red, green, blue and opacity for each cell, with the shape of the counts and a last axis of four. An empty cell is transparent.

    Notes
    -----
    The result is the picture that overlapping points converge to when every galaxy is drawn as a point of opacity _GALAXY_OPACITY in random order. The colour is the mean of the catalogue colours weighted by the counts, and n galaxies give an opacity of 1 - (1 - _GALAXY_OPACITY)**n.
    """
    arrays = {
        name: np.asarray(values, dtype=np.float64) for name, values in counts.items()
    }
    total = sum(arrays.values())
    mixed = sum(
        values[..., np.newaxis] * np.array(to_rgb(CATALOGUE_COLOURS[name]))
        for name, values in arrays.items()
    )
    filled = total[..., np.newaxis] > 0
    colour = np.ones_like(mixed)
    np.divide(mixed, total[..., np.newaxis], out=colour, where=filled)
    opacity = 1.0 - (1.0 - _GALAXY_OPACITY) ** total
    return np.concatenate((colour, opacity[..., np.newaxis]), axis=-1)


def _corner_panel(
    axis: Axes,
    cells: Mapping[str, Mapping[str, NDArray[np.int64]]],
    names: tuple[str, str],
    limits: tuple[tuple[float, float], tuple[float, float]],
    scale: float,
) -> None:
    """Draw the outer galaxies and the enclosing contours in one lower panel.

    Arguments
    ---------
    axis : matplotlib.axes.Axes
        Axis for the pair of quantities.
    cells : collections.abc.Mapping[str, collections.abc.Mapping[str, numpy.typing.NDArray[numpy.int64]]]
        Colour cell of every galaxy, keyed by catalogue and then by quantity.
    names : tuple[str, str]
        Column names for the horizontal and vertical quantities.
    limits : tuple[tuple[float, float], tuple[float, float]]
        Plot range of the horizontal and then of the vertical quantity.
    scale : float
        Factor applied to the line widths of the contours.
    """
    x_name, y_name = names
    (x_lower, x_upper), (y_lower, y_upper) = limits
    outer = {}
    contours = {}
    for catalogue, colour in CATALOGUE_COLOURS.items():
        counts = _panel_counts(cells[catalogue][x_name], cells[catalogue][y_name])
        if not counts.any():
            continue
        densities, levels, outer[catalogue] = contour_layers(counts)
        contours[colour] = densities, levels
    
    if outer:
        # The image has one row per vertical cell, so the two cell axes swap.
        axis.imshow(
            blend_counts(outer).transpose(1, 0, 2),
            extent=(x_lower, x_upper, y_lower, y_upper),
            origin="lower",
            aspect="auto",
            interpolation="nearest",
            zorder=1,
        )
    
    centres = [
        lower + (np.arange(_DENSITY_CELLS) + 0.5) * (upper - lower) / _DENSITY_CELLS
        for lower, upper in limits
    ]
    for colour, (densities, levels) in contours.items():
        # Coincident levels share a line and keep the style of the inner contour.
        drawn = set()
        for level, (_, style, width, cap) in reversed(list(zip(levels, _CONTOURS))):
            if level in drawn:
                continue
            drawn.add(level)
            contour = axis.contour(
                *centres,
                densities.T,
                levels=[level],
                colors=[colour],
                linewidths=scale * width,
                linestyles=[style],
                zorder=2,
            )
            contour.set_capstyle(cap)


def plot_corner(tables: Tables, quantities: Quantities, title: str) -> Figure:
    """Draw the catalogue distributions and contours on the lower triangle.

    Arguments
    ---------
    tables : Mapping[str, pandas.DataFrame]
        Comparison tables keyed by catalogue name.
    quantities : Quantities
        At least two column names in display order, each with a mathematical label and range.
    title : str
        Stage and rule to put above the panels.

    Returns
    -------
    matplotlib.figure.Figure
        Figure with the diagonal distributions and the two-dimensional comparisons.

    Notes
    -----
    In each lower panel a solid, a dashed and a dotted line enclose 75%, 50% and 25% of each catalogue's galaxies inside the displayed ranges. Every galaxy outside its own catalogue's solid line is drawn, and where the two catalogues overlap their colours blend in proportion to their numbers. Text and line widths grow with the width of the figure.
    """
    names = tuple(quantities)
    width, height = corner_size(len(names))
    scale = text_scale(width)
    sizes = text_sizes(width)
    figure = Figure(figsize=(width, height))
    axes = figure.subplots(len(names), len(names))
    cells = {
        catalogue: {
            name: _cell_indices(tables[catalogue][name], limits, _COLOUR_CELLS)
            for name, (_, limits) in quantities.items()
        }
        for catalogue in CATALOGUE_LABELS
    }
    factor = _COLOUR_CELLS // _DENSITY_CELLS
    
    for row, y_name in enumerate(names):
        y_label, y_limits = quantities[y_name]
        for column, x_name in enumerate(names):
            axis = axes[row, column]
            x_label, x_limits = quantities[x_name]
            if column > row:
                axis.set_visible(False)
                continue
            if row == len(names) - 1:
                axis.set_xlabel(x_label, fontsize=sizes["label"])
            
            if row == column:
                edges = np.linspace(*x_limits, _DENSITY_CELLS + 1)
                for catalogue, colour in CATALOGUE_COLOURS.items():
                    inside = cells[catalogue][x_name]
                    inside = inside[inside >= 0] // factor
                    counts = np.bincount(inside, minlength=_DENSITY_CELLS)
                    total = counts.sum()
                    density = counts
                    if total:
                        density = counts / (total * np.diff(edges))
                    axis.stairs(density, edges, color=colour)
                axis.tick_params(labelleft=False)
            else:
                _corner_panel(
                    axis, cells, (x_name, y_name), (x_limits, y_limits), scale,
                )
                axis.set_ylim(y_limits)
                axis.yaxis.set_major_locator(MaxNLocator(nbins=4, prune="both"))
                axis.tick_params(labelleft=column == 0)
                if column == 0:
                    axis.set_ylabel(y_label, fontsize=sizes["label"])
            
            axis.set_xlim(x_limits)
            axis.xaxis.set_major_locator(MaxNLocator(nbins=4, prune="both"))
            axis.tick_params(
                labelbottom=row == len(names) - 1, labelsize=sizes["tick"],
            )
    
    handles = [
        Line2D(
            [], [], color=colour, linewidth=scale * 1.5, label=CATALOGUE_LABELS[name],
        )
        for name, colour in CATALOGUE_COLOURS.items()
    ]
    handles.extend(
        Line2D(
            [],
            [],
            color="black",
            linestyle=style,
            linewidth=scale * line_width,
            dash_capstyle=cap,
            label=f"{share:.0%}",
        )
        for share, style, line_width, cap in reversed(_CONTOURS)
    )
    handles.append(
        Line2D(
            [],
            [],
            color="0.35",
            marker="s",
            markersize=scale * 6,
            linestyle="none",
            label="all galaxies outside 75%",
        )
    )
    legend_columns = len(handles) if len(names) >= 4 else 2
    top_margin = 0.9 if len(names) >= 4 else 1.25
    figure.suptitle(title, y=1 - scale * 0.12 / height, fontsize=sizes["title"])
    figure.legend(
        handles=handles,
        loc="upper center",
        bbox_to_anchor=(0.5, 1 - scale * 0.42 / height),
        ncols=legend_columns,
        borderaxespad=0,
        columnspacing=1.1,
        handlelength=2.8,
        fontsize=sizes["legend"],
    )
    figure.subplots_adjust(
        left=scale * 0.75 / width,
        right=1 - 0.2 / width,
        bottom=scale * 0.65 / height,
        top=1 - scale * top_margin / height,
        wspace=0.05,
        hspace=0.05,
    )
    return figure


def _change_panels(
    quantities: Quantities,
    title: str,
    ylabel: str,
) -> tuple[Figure, NDArray]:
    """Set up the panels of a change or share-kept figure.

    Arguments
    ---------
    quantities : Quantities
        Quantity names with mathematical labels and plot ranges.
    title : str
        Figure title.
    ylabel : str
        Label of the vertical axis, written on the first panel of each row.

    Returns
    -------
    tuple[matplotlib.figure.Figure, numpy.typing.NDArray]
        Figure and its axes in quantity order, in rows of at most three panels.
    """
    columns = min(len(quantities), _CHANGE_COLUMNS)
    rows = -(-len(quantities) // columns)
    figure = Figure(figsize=figure_size(rows, columns), layout="constrained")
    panels = figure.subplots(rows, columns, squeeze=False).ravel()
    for axis in panels[len(quantities):]:
        axis.set_visible(False)
    panels = panels[:len(quantities)]
    for axis, (label, limits) in zip(panels, quantities.values()):
        axis.set(xlabel=label, xlim=limits)
    for axis in panels[::columns]:
        axis.set_ylabel(ylabel)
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
        Probability density before and after the stage in one panel per quantity, in rows of at most three panels.
    """
    figure, panels = _change_panels(quantities, title, "Probability density")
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
        Share kept for each catalogue in rows of at most three panels, with bins of fewer than 50 galaxies left empty.
    """
    figure, panels = _change_panels(quantities, title, "Share kept")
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
        Mismatch tables for the original, observed and gold stages.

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
    # A level label is centred under the three bars of its quantity.
    axis.set_xticks(x, [_TICK_LABELS[name] for name in names])
    axis.set_ylabel("Kolmogorov–Smirnov distance")
    # The legend sits above the panel, where no bar can reach it.
    figure.legend(loc="outside upper center", ncols=len(STAGE_COLOURS))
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


def binned_percentiles(
    x: NDArray,
    values: NDArray,
    edges: NDArray,
    percentiles: Sequence[float],
) -> NDArray[np.float64]:
    """Measure percentiles of one quantity in bins of another.

    Arguments
    ---------
    x : numpy.typing.NDArray
        Values that put each galaxy in a bin, shape (rows,).
    values : numpy.typing.NDArray
        Measurements whose percentiles are needed, in the same row order as x.
    edges : numpy.typing.NDArray
        Bin limits in the units of x, shape (bins + 1,). Each bin excludes its upper edge.
    percentiles : collections.abc.Sequence[float]
        Percentiles to return, in order.

    Returns
    -------
    numpy.typing.NDArray[numpy.float64]
        Percentiles by bin, shape (percentiles, bins). An empty bin gives NaN.
    """
    profiles = np.full((len(percentiles), len(edges) - 1), np.nan)
    for index, (lower, upper) in enumerate(zip(edges[:-1], edges[1:])):
        inside = (lower <= x) & (x < upper)
        if inside.any():
            profiles[:, index] = np.percentile(values[inside], percentiles)
    return profiles
