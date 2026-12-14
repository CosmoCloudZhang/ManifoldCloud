"""Check the comparison tables and figures on made-up catalogues."""

from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from matplotlib.colors import to_rgb, to_rgba
from matplotlib.contour import ContourSet
from matplotlib.figure import Figure
from matplotlib.patches import StepPatch
from scipy.ndimage import gaussian_filter

from manifoldcloud.core.comparison import (
    COLOURS,
    LABELS,
    MISMATCH_LABELS,
    PHOTOMETRY,
    STRUCTURE,
    binned_percentiles,
    blend_counts,
    change_table,
    comparison_table,
    contour_layers,
    cuts_label,
    cuts_text,
    enclosing_levels,
    mismatch,
    outside_ranges,
    passes_cuts,
    plot_change,
    plot_corner,
    plot_kept_share,
    plot_mismatch,
    plot_numbers,
    quantities,
    stage_summary,
)
from manifoldcloud.core.plotting import CATALOGUE_COLOURS, figure_size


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
    ranges = quantities(comparison_config, (*PHOTOMETRY, *STRUCTURE))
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
    np.testing.assert_array_equal(table["z_true"], redshift)
    np.testing.assert_array_equal(table["i"], magnitudes["i"])
    for colour, difference in zip(COLOURS, (3.0, -1.0, 2.0, 1.0, -4.0)):
        np.testing.assert_array_equal(table[colour], [difference, difference])
    np.testing.assert_allclose(table["log_a_hl"], [-1.0, 1.0])
    np.testing.assert_allclose(table["axis_ratio"], [0.2, 0.5])


def test_cuts_have_four_strict_bounds(comparison_config: SimpleNamespace) -> None:
    """Each limit excludes rows at and beyond its boundary.

    Arguments
    ---------
    comparison_config : SimpleNamespace
        The limits used to construct the boundary examples.
    """
    magnitude = np.array([20.0, 15.0, 25.0, 20.0, 20.0, 16.0, 24.1, 20.0, 20.0])
    redshift = np.array([1.0, 1.0, 1.0, -0.1, 3.1, 1.0, 1.0, 0.0, 3.0])
    expected = [True, False, False, False, False, False, False, False, False]
    measured = passes_cuts(magnitude, redshift, comparison_config)
    np.testing.assert_array_equal(measured, expected)


def test_redshift_labels_name_the_true_redshift(
    comparison_config: SimpleNamespace,
) -> None:
    """Redshift carries a subscript, so a bare z is always the z band.

    Arguments
    ---------
    comparison_config : SimpleNamespace
        The limits written into the title.
    """
    assert LABELS["z_true"] == r"$z_\mathrm{true}$"
    assert "$z$" not in LABELS.values()
    title = cuts_label(comparison_config)
    assert title == r"$16 < i < 24.1$, $0 < z_\mathrm{true} < 3$"
    assert cuts_text(comparison_config) == "16 < i < 24.1, 0 < z_true < 3"


def test_lensing_labels_use_the_symbols_of_the_paper() -> None:
    """The three lensing quantities are labelled mu, eta and sigma_gamma."""
    assert LABELS["snr"] == r"Signal-to-noise ratio $\mu$"
    assert LABELS["resolution"] == r"Squared size ratio $\eta$"
    assert LABELS["shape_noise"] == r"Shear noise $\sigma_\gamma$"


def test_mismatch_compares_medians_and_cumulative_distributions() -> None:
    """Equal, disjoint and half-overlapping samples yield the expected distances."""
    uniform = np.linspace(0.0, 1.0, 1_000, endpoint=False) + 0.0005
    flagship = pd.DataFrame({"z_true": uniform, "i": uniform, "g-r": uniform})
    diffsky = pd.DataFrame(
        {"z_true": uniform, "i": uniform + 2.0, "g-r": uniform + 0.5},
    )
    measured = mismatch({"flagship": flagship, "diffsky": diffsky})
    
    assert tuple(measured.columns) == tuple(MISMATCH_LABELS)
    assert list(measured.rename(columns=MISMATCH_LABELS).columns) == [
        "Flagship 2 median",
        "Diffsky median",
        "Median difference",
        "KS distance",
    ]
    np.testing.assert_allclose(measured["flagship_median"], [0.5, 0.5, 0.5])
    np.testing.assert_allclose(measured["diffsky_median"], [0.5, 2.5, 1.0])
    np.testing.assert_allclose(measured["median_difference"], [0.0, -2.0, -0.5])
    assert measured.loc["z_true", "ks_distance"] == 0.0
    assert measured.loc["i", "ks_distance"] == 1.0
    assert measured.loc["g-r", "ks_distance"] == pytest.approx(0.5, abs=0.02)


def test_stage_summary_gives_rows_density_and_mean_redshift(
    comparison_config: SimpleNamespace,
) -> None:
    """The summary has one labelled row for each catalogue, with whole row counts.

    Arguments
    ---------
    comparison_config : SimpleNamespace
        Settings with a shared area of two square degrees.
    """
    tables = {
        "flagship": pd.DataFrame({"z_true": [0.25, 0.5, 0.75]}),
        "diffsky": pd.DataFrame({"z_true": [1.0]}),
    }
    summary = stage_summary(tables, comparison_config)
    
    assert list(summary.index) == ["Flagship 2", "Diffsky"]
    assert list(summary.columns) == ["Rows", "Per square arcminute", "Mean redshift"]
    assert summary["Rows"].dtype == np.dtype("int64")
    assert summary["Rows"].tolist() == [3, 1]
    assert summary["Per square arcminute"].tolist() == [3 / 7200, 1 / 7200]
    assert summary["Mean redshift"].tolist() == [0.5, 1.0]
    printed = summary.to_string(float_format="{:.6f}".format).splitlines()
    assert printed[1].split() == ["Flagship", "2", "3", "0.000417", "0.500000"]


def test_binned_percentiles_use_half_open_bins_and_leave_empty_bins_missing() -> None:
    """A value on an upper edge belongs to the next bin, and a bin without values gives NaN."""
    x = np.array([0.0, 0.5, 1.0, 1.5, 3.0])
    values = np.array([1.0, 3.0, 10.0, 20.0, 7.0])
    edges = np.array([0.0, 1.0, 2.0, 3.0])
    profiles = binned_percentiles(x, values, edges, (0, 50, 100))
    
    assert profiles.shape == (3, 3)
    np.testing.assert_array_equal(profiles[:, 0], [1.0, 2.0, 3.0])
    np.testing.assert_array_equal(profiles[:, 1], [10.0, 15.0, 20.0])
    assert np.isnan(profiles[:, 2]).all()
    median = binned_percentiles(x, values, edges, (50,))
    np.testing.assert_array_equal(median[0, :2], [2.0, 15.0])


def test_comparison_tables_report_changes_and_rows_outside_ranges(
    comparison_config: SimpleNamespace,
) -> None:
    """Stage tables measure counts, median shifts and out-of-range shares.

    Arguments
    ---------
    comparison_config : SimpleNamespace
        Settings that put the redshift plot range between 0 and 3.
    """
    before = {
        "flagship": pd.DataFrame({"z_true": [-1.0, 0.0, 2.0, 3.0]}),
        "diffsky": pd.DataFrame({"z_true": [0.5, 1.5]}),
    }
    after = {
        "flagship": before["flagship"].iloc[1:],
        "diffsky": before["diffsky"].iloc[:0],
    }
    ranges = quantities(comparison_config, ("z_true",))
    
    changes = change_table(before, after, ranges)
    expected = pd.DataFrame(
        {
            "rows_before": [4, 2],
            "rows_after": [3, 0],
            "median_before": [1.0, 1.0],
            "median_after": [2.0, np.nan],
            "median_change": [1.0, np.nan],
        },
        index=pd.MultiIndex.from_tuples(
            [("flagship", "z_true"), ("diffsky", "z_true")],
            names=["catalogue", "quantity"],
        ),
    )
    pd.testing.assert_frame_equal(changes, expected)
    
    assert outside_ranges(before, ranges).loc["z_true"].to_dict() == {
        "flagship": 25.0,
        "diffsky": 0.0,
    }
    remaining = outside_ranges(after, ranges).loc["z_true"]
    assert remaining["flagship"] == 0.0
    assert np.isnan(remaining["diffsky"])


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
        "flagship": pd.DataFrame({"z_true": [0.1, 0.3], "i": [18.0, 20.0]}),
        "diffsky": pd.DataFrame({"z_true": [0.2, 0.4], "i": [19.0, 21.0]}),
    }
    figure = plot_numbers(tables, comparison_config, "Original")
    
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
    groups = ((PHOTOMETRY, 28), (("z_true", "i", *STRUCTURE), 10))
    for group, panels in groups:
        figure = plot_corner(
            corner_tables, quantities(comparison_config, group), "Original",
        )
        assert sum(axis.get_visible() and axis.axison for axis in figure.axes) == panels


def test_corner_draws_one_blended_layer_and_three_line_styles(
    comparison_config: SimpleNamespace,
    corner_tables: dict[str, pd.DataFrame],
) -> None:
    """Each panel has one layer of outer galaxies and three contours per catalogue.

    Arguments
    ---------
    comparison_config : SimpleNamespace
        Settings for the redshift and magnitude ranges.
    corner_tables : dict[str, pandas.DataFrame]
        The two mock catalogues with all nine quantities.
    """
    ranges = quantities(comparison_config, ("z_true", "i"))
    layers = []
    for _ in range(2):
        figure = plot_corner(corner_tables, ranges, "Original")
        axis = next(axis for axis in figure.axes if axis.images)
        image, = axis.images
        layers.append(np.asarray(image.get_array()))
    
    # No random draw is involved, so two figures hold the same layer.
    np.testing.assert_array_equal(layers[0], layers[1])
    assert layers[0].shape == (240, 240, 4)
    assert layers[0][..., 3].max() <= 1.0
    assert (layers[0][..., 3] == 0).any()
    
    contours = [
        artist for artist in axis.collections if isinstance(artist, ContourSet)
    ]
    assert len(contours) == 6
    assert all(len(contour.levels) == 1 for contour in contours)
    for name in corner_tables:
        colour = to_rgb(CATALOGUE_COLOURS[name])
        own = [
            contour
            for contour in contours
            if np.allclose(contour.get_edgecolor()[0, :3], colour)
        ]
        # The contours are drawn from the inside outwards: 25%, 50% and 75%.
        dotted, dashed, solid = own
        assert dotted.levels[0] > dashed.levels[0] > solid.levels[0]
        assert [contour.get_capstyle() for contour in own] == ["round", "butt", "butt"]
        widths = [contour.get_linewidths()[0] for contour in own]
        assert widths == pytest.approx([1.6, 1.1, 1.1])
        patterns = [contour.get_linestyle()[0][1] for contour in own]
        assert patterns[2] is None
        assert len(patterns[0]) == len(patterns[1]) == 2
        # A dot is a dash of almost no length that the round cap turns into a disc.
        assert patterns[0][0] < 0.1 < patterns[1][0]


def test_corner_text_grows_with_the_number_of_quantities(
    comparison_config: SimpleNamespace,
    corner_tables: dict[str, pd.DataFrame],
) -> None:
    """The seven-quantity corner has text and lines half as large again.

    Arguments
    ---------
    comparison_config : SimpleNamespace
        Settings for the ranges of the comparison quantities.
    corner_tables : dict[str, pandas.DataFrame]
        The two mock catalogues with all nine quantities.
    """
    expected = (
        (("z_true", "i"), 14.0, 12.0, 16.0, 1.1),
        (PHOTOMETRY, 21.0, 18.0, 24.0, 1.65),
    )
    for group, label, tick, title, width in expected:
        ranges = quantities(comparison_config, group)
        figure = plot_corner(corner_tables, ranges, "Original")
        corner = figure.axes[len(group) * (len(group) - 1)]
        assert corner.xaxis.label.get_size() == pytest.approx(label)
        assert corner.yaxis.label.get_size() == pytest.approx(label)
        assert corner.xaxis.get_tick_params()["labelsize"] == pytest.approx(tick)
        heading, = figure.texts
        assert heading.get_text() == "Original"
        assert heading.get_size() == pytest.approx(title)
        solid = [
            artist
            for artist in corner.collections
            if isinstance(artist, ContourSet) and artist.get_linestyle()[0][1] is None
        ]
        assert len(solid) == 2
        assert solid[0].get_linewidths()[0] == pytest.approx(width)


def test_contour_layers_keep_only_the_galaxies_outside_three_quarters() -> None:
    """A round cloud keeps its outer quarter and the three thresholds nest."""
    # A Gaussian cloud eight density cells wide has its 75% contour at 1.665 widths.
    centres = (np.arange(240) + 0.5) / 4 - 30
    radius = np.hypot(*np.meshgrid(centres, centres, indexing="ij")) / 8
    counts = np.rint(4_000 * np.exp(-0.5 * radius**2)).astype(np.int64)
    densities, levels, outer = contour_layers(counts)
    
    assert densities.shape == (60, 60)
    assert densities.sum() == pytest.approx(counts.sum())
    assert levels[0] < levels[1] < levels[2]
    coarse = counts.reshape(60, 4, 60, 4).sum(axis=(1, 3))
    expected = enclosing_levels(gaussian_filter(coarse.astype(float), 1.0), (0.75,))
    assert levels[0] == pytest.approx(expected[0])
    assert outer.sum() / counts.sum() == pytest.approx(0.25, abs=0.02)
    assert not outer[radius < 1.5].any()
    np.testing.assert_array_equal(outer[radius > 1.85], counts[radius > 1.85])


def test_blend_counts_mixes_the_colours_by_number() -> None:
    """A cell takes the count-weighted colour and the opacity of stacked points."""
    flagship, diffsky = (
        np.array(to_rgb(CATALOGUE_COLOURS[name])) for name in ("flagship", "diffsky")
    )
    blended = blend_counts({"flagship": [[0, 1, 3, 0]], "diffsky": [[0, 0, 1, 2]]})
    
    assert blended.shape == (1, 4, 4)
    assert blended[0, 0, 3] == 0.0
    np.testing.assert_allclose(blended[0, 1], [*flagship, 0.3])
    np.testing.assert_allclose(blended[0, 2, :3], (3 * flagship + diffsky) / 4)
    assert blended[0, 2, 3] == pytest.approx(1 - 0.7**4)
    np.testing.assert_allclose(blended[0, 3], [*diffsky, 1 - 0.7**2])


@pytest.mark.parametrize("rows", [0, 1])
def test_plot_corner_accepts_small_catalogues(
    comparison_config: SimpleNamespace,
    corner_tables: dict[str, pd.DataFrame],
    rows: int,
) -> None:
    """Corner plots accept an empty table and a table of a single galaxy.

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
    ranges = quantities(comparison_config, ("z_true", "i"))
    figure = plot_corner(tables, ranges, "Small")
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
        "flagship": pd.DataFrame({"z_true": [0.2, 0.4]}),
        "diffsky": pd.DataFrame({"z_true": [0.3, 0.5]}),
    }
    after = {name: table.iloc[:1] for name, table in before.items()}
    ranges = quantities(comparison_config, ("z_true",))
    figure = plot_change(before, after, ranges, "Change")
    
    axis, = figure.axes
    assert len(axis.patches) == 4
    for style in (":", "-"):
        assert sum(patch.get_linestyle() == style for patch in axis.patches) == 2


def test_change_figures_wrap_into_rows_of_three(
    comparison_config: SimpleNamespace,
    corner_tables: dict[str, pd.DataFrame],
) -> None:
    """Five quantities fill two rows at the width of two standard panels.

    Arguments
    ---------
    comparison_config : SimpleNamespace
        Settings for the redshift and magnitude ranges.
    corner_tables : dict[str, pandas.DataFrame]
        The two mock catalogues with all nine quantities.
    """
    ranges = quantities(comparison_config, ("z_true", "i", *STRUCTURE, "g-r"))
    for draw, label in (
        (plot_change, "Probability density"),
        (plot_kept_share, "Share kept"),
    ):
        figure = draw(corner_tables, corner_tables, ranges, "Change")
        assert figure.get_size_inches() == pytest.approx(figure_size(2, 3))
        assert figure.get_size_inches()[0] == pytest.approx(11.2)
        assert [axis.get_visible() for axis in figure.axes] == [True] * 5 + [False]
        labels = [axis.get_ylabel() for axis in figure.axes]
        assert labels == [label, "", "", label, "", ""]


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
    stages = {"original": distances, "observed": distances, "gold": distances}
    figure = plot_mismatch(stages)
    
    axis, = figure.axes
    assert len(axis.patches) == 27
    assert all(bar.get_facecolor()[3] == 0.0 for bar in axis.patches)
    # The bars of a stage share its colour, and the stages come in pipeline order.
    for index, colour in enumerate(("darkblue", "olive", "darkred")):
        for bar in axis.patches[9 * index:9 * (index + 1)]:
            assert bar.get_edgecolor() == pytest.approx(to_rgba(colour))
    legend, = figure.legends
    labels = [text.get_text() for text in legend.get_texts()]
    assert labels == ["Original", "Observed", "Gold"]
    # The legend lies above the panel, clear of the tallest bar.
    assert axis.get_legend() is None
    figure.canvas.draw()
    assert legend.get_window_extent().y0 >= axis.get_window_extent().y1
    # Each tick label is level and centred under the three bars of its quantity.
    centres = np.reshape([bar.get_center()[0] for bar in axis.patches], (3, 9))
    assert axis.get_xticks() == pytest.approx(centres.mean(axis=0))
    for label in axis.get_xticklabels():
        assert label.get_rotation() == 0.0
        assert label.get_horizontalalignment() == "center"
