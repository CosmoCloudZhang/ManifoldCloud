"""Check the comparison tables and figures on made-up catalogues."""

from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from matplotlib.collections import PathCollection
from matplotlib.colors import to_rgb
from matplotlib.contour import ContourSet
from matplotlib.figure import Figure
from matplotlib.patches import StepPatch
from scipy.ndimage import gaussian_filter

from manifoldcloud.core.comparison import (
    COLOURS,
    PHOTOMETRY,
    STRUCTURE,
    comparison_table,
    enclosing_levels,
    in_window,
    mismatch,
    plot_change,
    plot_corner,
    plot_kept_share,
    plot_mismatch,
    plot_numbers,
    quantities,
)
from manifoldcloud.core.plotting import CATALOGUE_COLOURS


@pytest.fixture
def comparison_config() -> SimpleNamespace:
    """Supply fixed comparison limits and a shared sky area."""
    return SimpleNamespace(
        cuts=SimpleNamespace(year1_i=24.1),
        selection=SimpleNamespace(i_min=16.0, z_min=0.0, z_max=3.0),
        diffsky=SimpleNamespace(area_deg2=2.0),
    )


@pytest.fixture
def corner_tables(comparison_config: SimpleNamespace) -> dict[str, pd.DataFrame]:
    """Supply two compact clouds with tails in every comparison range.

    Arguments
    ---------
    comparison_config : SimpleNamespace
        Settings for the ranges of the comparison quantities.
    """
    ranges = quantities(comparison_config)
    generator = np.random.default_rng(42)
    tables = {}
    for name, centre in (("flagship", 0.4), ("diffsky", 0.55)):
        columns = {}
        for quantity, (_, (low, high)) in ranges.items():
            fraction = np.clip(generator.normal(centre, 0.14, 2_000), 0.001, 0.999)
            columns[quantity] = low + (high - low) * fraction
        tables[name] = pd.DataFrame(columns)
    return tables


def test_comparison_table_builds_colours_and_structure() -> None:
    """The columns contain colours and shape quantities in 64-bit precision."""
    magnitudes = {
        band: np.array([value, value + 1.0], dtype=np.float32)
        for band, value in zip("ugrizy", (25.0, 22.0, 23.0, 21.0, 20.0, 24.0))
    }
    redshift = np.array([0.3, 0.4], dtype=np.float32)
    photometry = comparison_table(redshift, magnitudes)
    table = comparison_table(redshift, magnitudes, [0.1, 10.0], [0.02, 5.0])
    
    assert COLOURS == ("u-g", "g-r", "r-i", "i-z", "z-y")
    assert tuple(photometry.columns) == PHOTOMETRY
    assert tuple(table.columns) == (*PHOTOMETRY, *STRUCTURE)
    assert all(dtype == np.dtype("float64") for dtype in table.dtypes)
    np.testing.assert_array_equal(table["z"], redshift)
    np.testing.assert_array_equal(table["i"], magnitudes["i"])
    for colour, difference in zip(COLOURS, (3.0, -1.0, 2.0, 1.0, -4.0)):
        np.testing.assert_array_equal(table[colour], [difference, difference])
    np.testing.assert_allclose(table["log_a_hl"], [-1.0, 1.0])
    np.testing.assert_allclose(table["axis_ratio"], [0.2, 0.5])


def test_window_has_four_strict_bounds(comparison_config: SimpleNamespace) -> None:
    """Each limit excludes rows at and beyond its boundary.

    Arguments
    ---------
    comparison_config : SimpleNamespace
        The window limits used to construct the boundary examples.
    """
    magnitude = np.array([20.0, 15.0, 25.0, 20.0, 20.0, 16.0, 24.1, 20.0, 20.0])
    redshift = np.array([1.0, 1.0, 1.0, -0.1, 3.1, 1.0, 1.0, 0.0, 3.0])
    expected = [True, False, False, False, False, False, False, False, False]
    measured = in_window(magnitude, redshift, comparison_config)
    np.testing.assert_array_equal(measured, expected)


def test_mismatch_compares_medians_and_cumulative_distributions() -> None:
    """Equal, disjoint and half-overlapping samples yield the expected distances."""
    uniform = np.linspace(0.0, 1.0, 1_000, endpoint=False) + 0.0005
    flagship = pd.DataFrame({"z": uniform, "i": uniform, "g-r": uniform})
    diffsky = pd.DataFrame({"z": uniform, "i": uniform + 2.0, "g-r": uniform + 0.5})
    measured = mismatch({"flagship": flagship, "diffsky": diffsky})
    
    np.testing.assert_allclose(measured["flagship_median"], [0.5, 0.5, 0.5])
    np.testing.assert_allclose(measured["diffsky_median"], [0.5, 2.5, 1.0])
    np.testing.assert_allclose(measured["median_difference"], [0.0, -2.0, -0.5])
    assert measured.loc["z", "ks_distance"] == 0.0
    assert measured.loc["i", "ks_distance"] == 1.0
    assert measured.loc["g-r", "ks_distance"] == pytest.approx(0.5, abs=0.02)


def test_enclosing_levels_follow_cumulative_counts() -> None:
    """The levels include enough cells to meet each share of the total."""
    counts = np.array([[0, 5, 1], [3, 8, 3]])
    levels = enclosing_levels(counts, (0.25, 0.5, 0.75))
    np.testing.assert_array_equal(levels, [8, 5, 3])


def test_plot_numbers_draws_two_step_lines_per_panel(
    comparison_config: SimpleNamespace,
) -> None:
    """The counts figure draws both catalogues in each of its two panels.

    Arguments
    ---------
    comparison_config : SimpleNamespace
        The limits and sky area for the histograms.
    """
    tables = {
        "flagship": pd.DataFrame({"z": [0.1, 0.3], "i": [18.0, 20.0]}),
        "diffsky": pd.DataFrame({"z": [0.2, 0.4], "i": [19.0, 21.0]}),
    }
    figure = plot_numbers(tables, comparison_config, "Noiseless")
    
    assert isinstance(figure, Figure)
    assert len(figure.axes) == 2
    for axis in figure.axes:
        assert len(axis.patches) == 2
        assert all(isinstance(patch, StepPatch) for patch in axis.patches)
    assert figure.axes[1].get_yscale() == "log"


def test_plot_corner_draws_the_two_lower_triangles(
    comparison_config: SimpleNamespace,
    corner_tables: dict[str, pd.DataFrame],
) -> None:
    """The photometry and structure corners have a visible lower triangle.

    Arguments
    ---------
    comparison_config : SimpleNamespace
        Settings for the ranges of the comparison quantities.
    corner_tables : dict[str, pandas.DataFrame]
        The two mock catalogues with all nine quantities.
    """
    groups = ((PHOTOMETRY, 28), (("z", "i", *STRUCTURE), 10))
    for group, panels in groups:
        figure = plot_corner(
            corner_tables, quantities(comparison_config, group), "Noiseless", points=80,
        )
        assert sum(axis.get_visible() and axis.axison for axis in figure.axes) == panels


def test_corner_points_are_outside_their_own_contours_and_repeat(
    comparison_config: SimpleNamespace,
    corner_tables: dict[str, pd.DataFrame],
) -> None:
    """Each contour has three levels and the seeded points belong to its own tail.

    Arguments
    ---------
    comparison_config : SimpleNamespace
        Settings for the redshift and magnitude ranges.
    corner_tables : dict[str, pandas.DataFrame]
        The two mock catalogues with all nine quantities.
    """
    ranges = quantities(comparison_config, ("z", "i"))
    figures = [
        plot_corner(corner_tables, ranges, "Noiseless", points=500, seed=7)
        for _ in range(2)
    ]
    scatters = []
    for figure in figures:
        axis = next(axis for axis in figure.axes if axis.collections)
        contours = [
            artist for artist in axis.collections if isinstance(artist, ContourSet)
        ]
        assert len(contours) == 2
        assert all(len(contour.levels) == 3 for contour in contours)
        scatter, = [
            artist for artist in axis.collections if isinstance(artist, PathCollection)
        ]
        scatters.append(scatter)
    
    np.testing.assert_array_equal(scatters[0].get_offsets(), scatters[1].get_offsets())
    np.testing.assert_array_equal(
        scatters[0].get_facecolors(), scatters[1].get_facecolors(),
    )
    
    offsets = np.asarray(scatters[0].get_offsets())
    colours = scatters[0].get_facecolors()[:, :3]
    for name, table in corner_tables.items():
        colour = to_rgb(CATALOGUE_COLOURS[name])
        tail = np.all(np.isclose(colours, colour), axis=1)
        assert 0 < tail.sum() <= 500
        x_range, y_range = (ranges[quantity][1] for quantity in ("z", "i"))
        counts, x_edges, y_edges = np.histogram2d(
            table["z"], table["i"], bins=60, range=[x_range, y_range],
        )
        smoothed = gaussian_filter(counts, sigma=1.0)
        outer = min(
            contour.levels[0]
            for contour in contours
            if np.allclose(contour.get_edgecolor()[0, :3], colour)
        )
        assert outer == pytest.approx(enclosing_levels(smoothed, (0.75,))[0])
        x, y = offsets[tail].T
        x_indices = np.searchsorted(x_edges, x, side="right") - 1
        y_indices = np.searchsorted(y_edges, y, side="right") - 1
        assert np.all(smoothed[x_indices, y_indices] < outer)


@pytest.mark.parametrize("rows", [0, 1])
def test_plot_corner_accepts_small_catalogues(
    comparison_config: SimpleNamespace,
    corner_tables: dict[str, pd.DataFrame],
    rows: int,
) -> None:
    """Corner plots accept empty tables and smaller tables than the point draw.

    Arguments
    ---------
    comparison_config : SimpleNamespace
        Settings for the redshift and magnitude ranges.
    corner_tables : dict[str, pandas.DataFrame]
        The two mock catalogues with all nine quantities.
    rows : int
        Number of rows left in one of the catalogues.
    """
    tables = dict(corner_tables, diffsky=corner_tables["diffsky"].iloc[:rows])
    figure = plot_corner(tables, quantities(comparison_config, ("z", "i")), "Small")
    assert sum(axis.get_visible() and axis.axison for axis in figure.axes) == 3


def test_plot_change_draws_each_catalogue_before_and_after(
    comparison_config: SimpleNamespace,
) -> None:
    """The change panel draws four distributions with the two line styles.

    Arguments
    ---------
    comparison_config : SimpleNamespace
        Settings for the redshift range.
    """
    before = {
        "flagship": pd.DataFrame({"z": [0.2, 0.4]}),
        "diffsky": pd.DataFrame({"z": [0.3, 0.5]}),
    }
    after = {name: table.iloc[:1] for name, table in before.items()}
    figure = plot_change(before, after, quantities(comparison_config, ("z",)), "Change")
    
    axis, = figure.axes
    assert len(axis.patches) == 4
    for style in (":", "-"):
        assert sum(patch.get_linestyle() == style for patch in axis.patches) == 2


def test_kept_share_divides_counts_and_skips_sparse_bins(
    comparison_config: SimpleNamespace,
) -> None:
    """The share is one half in a populated bin and absent in a sparse bin.

    Arguments
    ---------
    comparison_config : SimpleNamespace
        Settings for the axis-ratio range.
    """
    before = pd.DataFrame({"axis_ratio": np.repeat([0.01, 0.04, 0.07], [100, 49, 50])})
    after = pd.DataFrame({"axis_ratio": np.repeat([0.01, 0.04], [50, 20])})
    ranges = quantities(comparison_config, ("axis_ratio",))
    figure = plot_kept_share(
        {"flagship": before, "diffsky": before},
        {"flagship": after, "diffsky": after},
        ranges,
        "Kept",
    )
    
    axis, = figure.axes
    assert len(axis.patches) == 2
    for patch in axis.patches:
        values = patch.get_data().values
        assert values[0] == 0.5
        assert np.isnan(values[1])
        assert values[2] == 0.0


def test_plot_mismatch_draws_one_bar_per_quantity_and_stage() -> None:
    """The nine quantities have three unfilled distance bars each."""
    distances = pd.DataFrame(
        {"ks_distance": np.linspace(0.1, 0.9, 9)},
        index=[*PHOTOMETRY, *STRUCTURE],
    )
    stages = {"noiseless": distances, "observed": distances, "sample": distances}
    figure = plot_mismatch(stages)
    
    axis, = figure.axes
    assert len(axis.patches) == 27
    assert all(bar.get_facecolor()[3] == 0.0 for bar in axis.patches)
