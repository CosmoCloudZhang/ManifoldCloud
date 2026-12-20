"""Inspect Diffsky calibration coverage, map geometry and paired holdout errors."""

from itertools import combinations
from math import ceil

import numpy as np
from matplotlib.axes import Axes
from matplotlib.collections import PolyCollection
from matplotlib.colors import LogNorm, Normalize
from matplotlib.figure import Figure
from matplotlib.ticker import MaxNLocator
from matplotlib.transforms import AffineDeltaTransform
from numpy.typing import NDArray
from scipy.spatial import cKDTree
from scipy.spatial.distance import cdist

from manifoldcloud.analysis.development import DevelopmentSample
from manifoldcloud.analysis.experiments import Projection, Trial, compare
from manifoldcloud.core.comparison import LABELS
from manifoldcloud.core.plotting import figure_size, plot_style

_DISPLAY_ROWS = 50_000


def sparse_mask(
    sample: DevelopmentSample,
    *,
    fraction: float = 0.10,
    neighbours: int = 10,
    pool_size: int = 10_000,
) -> NDArray[np.bool_]:
    """Select validation galaxies with the most distant calibration neighbours.

    Arguments
    ---------
    sample : DevelopmentSample
        Use the feature space of this sample, before projection. Keep the returned mask fixed when comparing methods.
    fraction : float
        Fraction of validation rows to select, rounded up to a whole galaxy. The default is 0.10.
    neighbours : int
        Rank of the neighbour that sets the Euclidean distance, default 10.
    pool_size : int
        Use the first 10,000 calibration rows by default, or all rows if fewer are available.

    Returns
    -------
    numpy.ndarray
        Boolean mask in validation order. Equal distances favour the smaller signed galaxy ID. Redshifts play no part in the selection.
    """
    if isinstance(fraction, bool) or not 0 < fraction <= 1:
        raise ValueError("Choose a fraction in (0, 1].")
    if type(pool_size) is not int or pool_size < 1:
        raise ValueError("pool_size must be a positive integer.")
    pool = sample.calibration_x[:pool_size]
    if type(neighbours) is not int or not 1 <= neighbours <= len(pool):
        raise ValueError("Choose neighbours between 1 and the calibration pool size.")
    distances, _ = cKDTree(pool).query(sample.validation_x, k=[neighbours])
    order = np.lexsort((sample.validation_id, -distances[:, 0]))
    selected = np.zeros(len(order), dtype=bool)
    selected[order[:ceil(len(order) * fraction)]] = True
    return selected


def som_geometry(
    projection: Projection,
) -> tuple[NDArray[np.float64], NDArray[np.bool_]]:
    """Measure prototype distances and topographic errors on the validation rows.

    Arguments
    ---------
    projection : Projection
        Rectangular Somoclu map with its fitted prototypes in row-major order.

    Returns
    -------
    tuple[numpy.ndarray, numpy.ndarray]
        Euclidean distance to the winning prototype and a flag for a non-adjacent second winner, both in validation ID order. Their means give the quantisation and topographic errors.

    Notes
    -----
    Count horizontal, vertical and diagonal neighbours, wrapping both axes for a toroid. Somoclu's hexagonal training distances differ from the staggered layout in the plot, so this diagnostic requires a rectangular grid. Neither calculation uses redshift.
    """
    if projection.settings["method"] != "somoclu" or projection.codebook is None:
        raise ValueError("Supply a SOM projection with its fitted codebook.")
    config = projection.settings["config"]
    if config["gridtype"] != "rectangular":
        raise ValueError("The topographic error requires a rectangular SOM grid.")
    topology = config["maptype"]
    if topology not in ("planar", "toroid"):
        raise ValueError("Choose a planar or toroid map.")
    side = config["side"]
    x = projection.sample.validation_x
    labels = projection.validation
    codebook = np.asarray(projection.codebook, dtype=np.float32)
    if (
        x.ndim != 2 or not x.size or projection.sample.validation_id.shape != (len(x),)
        or labels.shape != (len(x),) or labels.dtype.kind not in "iu"
    ):
        raise ValueError("Align validation features, IDs and integer winner labels.")
    if (
        side < 2 or codebook.shape != (side**2, x.shape[1])
        or not np.isfinite(codebook).all()
    ):
        raise ValueError("Check the SOM codebook against the grid and feature count.")

    # Match the float32 inputs and float64 squared distances used in maps._winners. Limit the distance matrix to 16 MiB per batch.
    distances = np.empty(len(x), dtype=np.float64)
    errors = np.empty(len(x), dtype=bool)
    rows = max(1, (16 * 1024**2) // (8 * len(codebook)))
    for start in range(0, len(x), rows):
        batch = slice(start, start + rows)
        data = np.asarray(x[batch], dtype=np.float32)
        if not np.isfinite(data).all():
            raise ValueError("Validation features must be finite in float32.")
        squared = cdist(data, codebook, metric="sqeuclidean")
        first = squared.argmin(axis=1)
        if not np.array_equal(first, labels[batch]):
            raise ValueError("Stored validation winners disagree with the SOM codebook.")

        # Two argmins favour the first row-major index at each rank, even with exact ties.
        index = np.arange(len(data))
        distances[batch] = np.sqrt(squared[index, first])
        squared[index, first] = np.inf
        second = squared.argmin(axis=1)
        dr = np.abs(first // side - second // side)
        dc = np.abs(first % side - second % side)
        if topology == "toroid":
            dr = np.minimum(dr, side - dr)
            dc = np.minimum(dc, side - dc)
        errors[batch] = (dr > 1) | (dc > 1)
    return distances, errors


def _hexagons(
    axis: Axes,
    side: int,
    values: NDArray,
    norm: Normalize,
) -> PolyCollection:
    """Draw a regular hexagon per Somoclu unit, shifting even rows right by half a cell."""
    row, col = np.divmod(np.arange(side**2), side)
    height = np.sqrt(3) / 2
    centres = np.column_stack((col + 0.5 * (row % 2 == 0), row * height))
    angle = np.deg2rad(np.arange(30, 390, 60))
    radius = 1 / np.sqrt(3)
    polygon = np.column_stack((np.cos(angle), np.sin(angle))) * radius
    # Share a single path across the map. Only the centre coordinates need translation.
    tiles = PolyCollection(
        [polygon],
        offsets=centres,
        offset_transform=axis.transData,
        transform=AffineDeltaTransform(axis.transData),
        array=values,
        norm=norm,
        cmap="viridis",
        edgecolors="none",
        antialiased=False,
    )
    axis.add_collection(tiles, autolim=False)
    axis.set_xlim(-0.5, side)
    axis.set_ylim((side - 1) * height + radius, -radius)
    axis.set_aspect("equal")
    return tiles


def _plot_som(projection: Projection) -> Figure:
    """Show the calibration count and mean true redshift of each native unit."""
    config = projection.settings["config"]
    side = config["side"]
    grid = config["gridtype"]
    labels = projection.calibration
    counts = np.bincount(labels, minlength=side**2)
    totals = np.bincount(
        labels, weights=projection.sample.calibration_z, minlength=side**2
    )
    occupied = counts > 0
    means = np.divide(totals, counts, out=np.zeros_like(totals), where=occupied)
    panels = [
        (counts, LogNorm(vmin=1, vmax=max(2, counts.max())), "Galaxies per cell"),
        (means, Normalize(0, 3), f"Mean {LABELS['z_true']} per cell"),
    ]
    figure = Figure(figsize=figure_size(columns=2), layout="constrained")
    figure.suptitle(f"Diffsky calibration on a {side} × {side} {grid} SOM")
    axes = figure.subplots(1, 2)
    for axis, (values, norm, title) in zip(axes, panels, strict=True):
        masked = np.ma.masked_where(~occupied, values)
        if grid == "hexagonal":
            image = _hexagons(axis, side, masked, norm)
        else:
            image = axis.imshow(
                masked.reshape(side, side),
                interpolation="nearest",
                origin="upper",
                cmap="viridis",
                norm=norm,
            )
        axis.set(title=title, xticks=[], yticks=[])
        bar = figure.colorbar(image, ax=axis, shrink=0.8)
        if isinstance(norm, LogNorm) and counts.max() < 10:
            ticks = np.arange(1, counts.max() + 1)
            bar.set_ticks(ticks, labels=[str(v) for v in ticks])
            bar.minorticks_off()
    return figure


def plot_projection(projection: Projection) -> Figure:
    """Plot native SOM cells or all coordinate pairs of a 2D or 3D embedding.

    Arguments
    ---------
    projection : Projection
        Result of project for Somoclu, UMAP or openTSNE.

    Returns
    -------
    matplotlib.figure.Figure
        SOM panels include every calibration row and leave empty cells white. Continuous maps show up to 50,000 calibration galaxies sampled reproducibly from sorted IDs with seed 42. Every panel uses the same rows.
    """
    method = projection.settings["method"]
    with plot_style():
        if method == "somoclu":
            return _plot_som(projection)
        coordinates = projection.calibration
        names = {"umap": "UMAP", "opentsne": "t-SNE"}
        if method not in names or coordinates.shape[1] not in (2, 3):
            raise ValueError("Choose a native SOM or a 2D or 3D embedding.")
        pairs = list(combinations(range(coordinates.shape[1]), 2))
        count = min(len(coordinates), _DISPLAY_ROWS)
        draw = np.random.default_rng(42).choice(len(coordinates), count, replace=False)
        rows = np.argsort(projection.sample.calibration_id)[draw]
        figure = Figure(
            figsize=figure_size(columns=min(2, len(pairs))), layout="constrained"
        )
        figure.suptitle(
            f"{names[method]} placement of {count:,} Diffsky calibration galaxies"
        )
        axes = figure.subplots(1, len(pairs), squeeze=False)[0]
        # Give each coordinate the same display scale in every view.
        points = coordinates[rows]
        low, high = points.min(axis=0), points.max(axis=0)
        centre = (low + high) / 2
        radius = 0.53 * float((high - low).max()) or 1.0
        for axis, (i, j) in zip(axes, pairs, strict=True):
            dots = axis.scatter(
                points[:, i],
                points[:, j],
                c=projection.sample.calibration_z[rows],
                cmap="viridis",
                norm=Normalize(0, 3),
                s=3 if count > 10_000 else 8,
                linewidths=0,
                rasterized=True,
            )
            axis.set(
                xlabel=f"Component {i + 1}",
                ylabel=f"Component {j + 1}",
                xlim=(centre[i] - radius, centre[i] + radius),
                ylim=(centre[j] - radius, centre[j] + radius),
            )
            axis.set_aspect("equal")
            axis.xaxis.set_major_locator(MaxNLocator(4))
            axis.yaxis.set_major_locator(MaxNLocator(4))
        figure.colorbar(dots, ax=axes, label=LABELS["z_true"], shrink=0.8)
    return figure


def plot_umap(
    projection: Projection,
    *,
    population: str = "fit",
    colour: str = "density",
    axes: tuple[int, int] = (0, 1),
) -> Figure:
    """Draw a pair of components from a fitted UMAP or its saved placements.

    Arguments
    ---------
    projection : Projection
        UMAP result with two or three components.
    population : str
        Choose "fit" for the learned coordinates or "calibration" or "validation" for projected galaxies.
    colour : str
        Choose "density" for logarithmic counts, a name from sample.feature_names for the mean in original units, or "z_true" for a labelled population.
    axes : tuple[int, int]
        Zero-based component indices in horizontal and vertical order.

    Returns
    -------
    matplotlib.figure.Figure
        A 240 by 240 histogram including all rows in the selected population. Empty bins are white.
    """
    if projection.settings["method"] != "umap":
        raise ValueError("Choose a UMAP projection.")
    if population not in ("fit", "calibration", "validation"):
        raise ValueError("Choose fit, calibration or validation as the population.")
    sample = projection.sample
    points = (
        projection.fit_coordinates if population == "fit"
        else getattr(projection, population)
    )
    if (
        points is None or points.ndim != 2 or points.shape[1] not in (2, 3)
        or not len(points) or len(points) != len(getattr(sample, f"{population}_id"))
        or not np.isfinite(points).all()
    ):
        raise ValueError("Supply finite 2D or 3D UMAP coordinates aligned to the selected IDs.")
    if (
        len(axes) != 2 or axes[0] == axes[1]
        or any(type(i) is not int or not 0 <= i < points.shape[1] for i in axes)
    ):
        raise ValueError("Choose two distinct, zero-based UMAP axes.")

    i, j = axes
    x, y = points[:, i], points[:, j]
    cx, cy = (x.min() + x.max()) / 2, (y.min() + y.max()) / 2
    radius = 0.53 * max(np.ptp(x), np.ptp(y)) or 1.0
    limits = ((cx - radius, cx + radius), (cy - radius, cy + radius))
    counts, x_edges, y_edges = np.histogram2d(x, y, bins=240, range=limits)
    if colour == "density":
        values = counts
        norm = LogNorm(1, max(2, counts.max()))
        label = "Galaxies per bin"
    else:
        if colour == "z_true":
            if population == "fit":
                raise ValueError("Only calibration and validation have z_true labels.")
            weights = getattr(sample, f"{population}_z")
            label = f"Mean {LABELS['z_true']}"
            norm = Normalize(0, 3)
        elif colour in sample.feature_names:
            column = sample.feature_names.index(colour)
            weights = getattr(sample, f"{population}_x")[:, column]
            if sample.standardize:
                weights = weights * sample.std[column] + sample.mean[column]
            name = f"${colour}$"
            if colour.startswith("mag_"):
                _, band, quantity = colour.split("_")
                name = f"${band}$ magnitude" if quantity == "obs" else f"${band}$ error"
            label = f"Mean {name} (mag)"
            norm = Normalize()
        else:
            raise ValueError("Choose density, a named feature or z_true as the colour.")
        if weights.shape != (len(points),) or not np.isfinite(weights).all():
            raise ValueError("Supply a finite colour value for every galaxy.")
        totals, _, _ = np.histogram2d(x, y, bins=(x_edges, y_edges), weights=weights)
        values = np.divide(totals, counts, out=totals, where=counts > 0)

    with plot_style():
        figure = Figure(figsize=figure_size(), layout="constrained")
        axis = figure.subplots()
        image = axis.imshow(
            np.ma.masked_where(counts == 0, values).T,
            extent=(*limits[0], *limits[1]), origin="lower", interpolation="nearest",
            cmap="viridis", norm=norm, aspect="equal",
        )
        axis.set(
            title=f"Diffsky UMAP · {population} ({len(points):,} galaxies)",
            xlabel=f"Component {i + 1}", ylabel=f"Component {j + 1}",
        )
        axis.xaxis.set_major_locator(MaxNLocator(4))
        axis.yaxis.set_major_locator(MaxNLocator(4))
        bar = figure.colorbar(image, ax=axis, label=label, shrink=0.8)
        if colour == "density" and counts.max() < 10:
            ticks = np.arange(1, counts.max() + 1)
            bar.set_ticks(ticks, labels=[str(v) for v in ticks])
            bar.minorticks_off()
    return figure


def plot_comparison(
    trials: dict[str, Trial],
    *,
    baseline: str,
    mask: NDArray[np.bool_] | None = None,
) -> Figure:
    """Show paired conditional score differences and calibration support.

    Arguments
    ---------
    trials : dict of str to Trial
        Named results with the same calibration and validation rows.
    baseline : str
        Name of the trial whose per-galaxy losses are subtracted.
    mask : numpy.ndarray or None
        Boolean mask in validation order, or None to include every validation galaxy.

    Returns
    -------
    matplotlib.figure.Figure
        Lower differences favour the named trial. Error bars show one paired standard error conditional on the fitted maps and calibration. Missing scores remain unranked. The support panel shows the fractions with zero or one reference galaxy, or median support if every trial has at least two references per target.
    """
    table = compare(trials, baseline=baseline, mask=mask)
    n = int(table["n"].iloc[0])
    values = table["difference"].to_numpy(dtype=float, na_value=np.nan)
    errors = table["paired_se"].to_numpy(dtype=float, na_value=np.nan)
    available = np.isfinite(values)
    rows = np.arange(len(table))
    width, height = figure_size(columns=2)
    with plot_style():
        figure = Figure(
            figsize=(width, max(height, 1.8 + 0.45 * len(rows))),
            layout="constrained",
        )
        left, right = figure.subplots(1, 2, sharey=True)
        figure.suptitle(f"Diffsky validation sample ({n:,})   ·   Baseline {baseline}")
        left.set_yticks(rows, labels=table.index)
        left.set_ylim(len(rows) - 0.5, -0.5)
        left.axvline(0, color="0.5", linestyle="--", linewidth=1)
        if available.any():
            left.errorbar(
                values[available],
                rows[available],
                xerr=errors[available] if n > 1 else None,
                fmt="o",
                capsize=3,
                color="#235774",
            )
        for row in rows[~available]:
            left.text(
                0.5, row, "No paired score", transform=left.get_yaxis_transform(),
                ha="center", va="center", color="0.35", backgroundcolor="white",
            )
        left.set_title(
            "Score difference ± 1 paired SE" if n > 1 else "Score difference"
        )
        left.set_xlabel("Trial minus baseline (lower is better)")
        left.xaxis.set_major_locator(MaxNLocator(4))

        # Include every selected target, even those without a score.
        if table[["uncovered", "singleton"]].to_numpy().max() == 0:
            right.set_title("At least two references per target")
            right.set_xlabel("Median calibration galaxies per target")
            right.barh(rows, table["median_support"], color="#408277", height=0.5)
        else:
            right.set_title("Calibration support")
            right.set_xlabel("Share of validation galaxies (%)")
            for column, label, colour, offset in (
                ("uncovered", "No reference", "#b44c29", -0.16),
                ("singleton", "One reference", "#408277", 0.16),
            ):
                right.barh(
                    rows + offset,
                    100 * table[column],
                    height=0.29,
                    color=colour,
                    label=label,
                )
            right.legend(loc="upper center", bbox_to_anchor=(0.5, -0.17), ncol=2)
        right.set_xlim(left=0)
        right.xaxis.set_major_locator(MaxNLocator(5))
    return figure
