"""Verify sample selection, map measurements and paired error bars without training."""

from dataclasses import replace

import numpy as np
import pytest
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.colors import LogNorm
from numpy.typing import NDArray

from manifoldcloud.analysis import diagnostics
from manifoldcloud.analysis.development import DevelopmentSample
from manifoldcloud.analysis.diagnostics import (
    plot_comparison,
    plot_projection,
    plot_umap,
    som_geometry,
    sparse_mask,
)
from manifoldcloud.analysis.experiments import (
    Projection,
    project,
    score_cells,
    score_neighbours,
)


@pytest.fixture
def sample() -> DevelopmentSample:
    """Provide tied validation distances and signed IDs beyond float64 precision."""
    return DevelopmentSample(
        fit_x=np.array([[0.0], [1.0]]),
        calibration_x=np.array([[0.0], [2.0], [4.0], [8.0], [9.0]]),
        validation_x=np.array([[-1.0], [5.0], [2.0], [8.0]]),
        fit_id=np.arange(2),
        calibration_id=np.arange(5) + 2,
        validation_id=2**59 + np.array([4, 3, 2, 1]),
        calibration_z=np.array([0.5, 1.5, 2.0, 2.5, 1.0]),
        validation_z=np.array([0.35, 0.8, 1.1, 1.4]),
        mean=np.zeros(1),
        std=np.ones(1),
        feature_names=("u-g",),
    )


def _som(sample: DevelopmentSample, grid: str) -> Projection:
    """Make one unsupported target in a small native SOM."""
    return Projection(
        sample,
        np.array([0, 0, 1, 1, 2]),
        np.array([2, 0, 3, 1]),
        {"method": "somoclu", "config": {"side": 2, "gridtype": grid}},
        0,
        0,
    )


def test_sparse_mask_uses_only_photometry_and_id_ties(
    sample: DevelopmentSample,
) -> None:
    """Distances to the second of the first three calibration rows are 3, 3, 2 and 6."""
    options = dict(neighbours=2, pool_size=3)
    chosen = sparse_mask(sample, fraction=0.5, **options)
    assert chosen.dtype == bool
    np.testing.assert_array_equal(chosen, [False, True, False, True])
    reversed_z = replace(
        sample,
        calibration_z=sample.calibration_z[::-1],
        validation_z=sample.validation_z[::-1],
    )
    np.testing.assert_array_equal(
        sparse_mask(reversed_z, fraction=0.3, **options), chosen
    )
    # Using all five reference rows changes the last target's second distance to 1.
    np.testing.assert_array_equal(
        sparse_mask(sample, neighbours=2), [False, True, False, False]
    )
    assert sparse_mask(sample, neighbours=1, fraction=1).all()


def test_reject_undefined_sparse_selection(sample: DevelopmentSample) -> None:
    """The selected fraction and requested rank must be defined in the given pool."""
    for fraction in (0, 1.1, np.nan, True):
        with pytest.raises(ValueError, match="fraction"):
            sparse_mask(sample, fraction=fraction, neighbours=1)
    with pytest.raises(ValueError, match="neighbours"):
        sparse_mask(sample, pool_size=2, neighbours=3)
    with pytest.raises(ValueError, match="pool_size"):
        sparse_mask(sample, pool_size=0)


def _rectangular(
    sample: DevelopmentSample,
    codebook: NDArray,
    labels: list[int],
    topology: str = "planar",
) -> Projection:
    """Provide an explicit square SOM without fitting."""
    settings = dict(
        side=int(np.sqrt(len(codebook))), gridtype="rectangular", maptype=topology
    )
    return Projection(
        sample,
        np.zeros(len(sample.calibration_id), dtype=int),
        np.array(labels),
        {"method": "somoclu", "config": settings},
        0,
        0,
        codebook=codebook,
    )


def test_som_geometry_resolves_both_ties_in_row_order(sample: DevelopmentSample) -> None:
    """Round inputs before measuring distances and break ties at either rank by label."""
    codebook = np.full((16, 1), 30, dtype=np.float32)
    codebook[[0, 5, 3, 7, 9, 12], 0] = [0, 2, 4, 6, 8, 10]
    x = np.array([[-1.5], [5 + 1e-8], [2], [8]])
    som = _rectangular(replace(sample, validation_x=x), codebook, [0, 3, 5, 9])
    distances, errors = som_geometry(som)
    assert distances.dtype == np.float64 and errors.dtype == bool
    np.testing.assert_array_equal(distances, [1.5, 1, 0, 0])
    # Second winners 5, 7 and 0 touch the first three units. For unit 9, tied unit 7 precedes adjacent unit 12.
    np.testing.assert_array_equal(errors, [False, False, False, True])
    with pytest.raises(ValueError, match="winners"):
        som_geometry(replace(som, validation=np.array([0, 7, 5, 9])))


@pytest.mark.parametrize("second", [3, 12, 15, 2])
def test_som_geometry_wraps_each_axis(sample: DevelopmentSample, second: int) -> None:
    """Only border neighbours wrap around to the top left corner."""
    codebook = np.full((16, 1), 100, dtype=np.float32)
    codebook[[0, second], 0] = [0, 20]
    planar = _rectangular(sample, codebook, [0] * 4)
    toroid = _rectangular(sample, codebook, [0] * 4, "toroid")
    distances, errors = som_geometry(planar)
    wrapped_distances, wrapped = som_geometry(toroid)
    np.testing.assert_array_equal(distances, wrapped_distances)
    assert errors.all()
    np.testing.assert_array_equal(wrapped, [second == 2] * 4)


def test_som_geometry_checks_inputs(sample: DevelopmentSample) -> None:
    """Reject missing prototypes, nonrectangular grids and misaligned rows."""
    with pytest.raises(ValueError, match="codebook"):
        som_geometry(_som(sample, "rectangular"))
    book = np.zeros((4, 1), dtype=np.float32)
    with pytest.raises(ValueError, match="rectangular"):
        som_geometry(replace(_som(sample, "hexagonal"), codebook=book))
    with pytest.raises(ValueError, match="Align"):
        som_geometry(_rectangular(sample, book, [0, 0, 0]))
    with pytest.raises(ValueError, match="codebook"):
        som_geometry(_rectangular(sample, book + np.nan, [0] * 4))


def test_som_geometry_bounds_distance_batches(
    sample: DevelopmentSample,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A 64 by 64 map uses one full 512-row distance block and a short tail."""
    x = np.linspace(0, 1, 519)[:, None]
    sample = replace(
        sample, validation_x=x, validation_id=np.arange(len(x)),
        validation_z=np.zeros(len(x)),
    )
    codebook = np.zeros((4096, 1), dtype=np.float32)
    som = _rectangular(sample, codebook, [0] * len(x))
    calls = []
    original = diagnostics.cdist

    def measured(a: NDArray, b: NDArray, metric: str) -> NDArray:
        """Track the rows sent to each distance calculation."""
        calls.append(len(a))
        return original(a, b, metric=metric)

    monkeypatch.setattr(diagnostics, "cdist", measured)
    distances, errors = som_geometry(som)
    np.testing.assert_array_equal(distances, x[:, 0].astype(np.float32))
    assert not errors.any() and calls == [512, 7]


@pytest.mark.parametrize("grid", ["rectangular", "hexagonal"])
def test_som_geometry_counts_and_means(sample: DevelopmentSample, grid: str) -> None:
    """Native row-major labels give the same displayed cell statistics on both grids."""
    figure = plot_projection(_som(sample, grid))
    figure.set_dpi(72)
    FigureCanvasAgg(figure).draw()
    counts, means = figure.axes[:2]
    if grid == "rectangular":
        density, redshift = counts.images[0], means.images[0]
        assert density.origin == "upper"
    else:
        density, redshift = counts.collections[0], means.collections[0]
        h = np.sqrt(3) / 2
        expected = [[0.5, 0], [1.5, 0], [0, h], [1, h]]
        np.testing.assert_allclose(density.get_offsets(), expected)
        np.testing.assert_allclose(redshift.get_offsets(), expected)
    assert isinstance(density.norm, LogNorm)
    for image, values in ((density, [2, 2, 1]), (redshift, [1, 2.25, 1])):
        data = image.get_array().ravel()
        np.testing.assert_array_equal(data.mask, [False, False, False, True])
        np.testing.assert_allclose(data.compressed(), values)


@pytest.mark.parametrize("dimensions", [2, 3])
def test_embedding_uses_consistent_pairs_and_colours(
    sample: DevelopmentSample,
    dimensions: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """All pairs use the same subsample and colours even after reordering the inputs."""
    monkeypatch.setattr(diagnostics, "_DISPLAY_ROWS", 3)
    xyz = np.column_stack((sample.calibration_z, sample.calibration_x, np.arange(5)))
    projection = Projection(
        sample, xyz[:, :dimensions], np.zeros((4, dimensions)), {"method": "umap"}, 0, 0
    )
    first = plot_projection(projection)
    shuffled = replace(
        sample,
        calibration_x=sample.calibration_x[::-1],
        calibration_id=sample.calibration_id[::-1],
        calibration_z=sample.calibration_z[::-1],
    )
    other = plot_projection(
        replace(projection, sample=shuffled, calibration=projection.calibration[::-1])
    )
    pairs = [(0, 1)] if dimensions == 2 else [(0, 1), (0, 2), (1, 2)]
    assert len(first.axes) == len(pairs) + 1
    for index, (i, j) in enumerate(pairs):
        dots = first.axes[index].collections[0]
        second = other.axes[index].collections[0]
        np.testing.assert_array_equal(dots.get_offsets(), second.get_offsets())
        z = dots.get_array()
        assert len(z) == 3
        np.testing.assert_array_equal(z, first.axes[0].collections[0].get_array())
        rows = [np.flatnonzero(sample.calibration_z == value)[0] for value in z]
        np.testing.assert_array_equal(dots.get_offsets(), xyz[rows][:, [i, j]])


@pytest.fixture
def umap(sample: DevelopmentSample) -> Projection:
    """Provide distinct native coordinates and repeated positions in labelled sets."""
    return Projection(
        replace(sample, mean=np.array([1.5]), std=np.array([0.25])),
        np.array([[0, 0, 0]] * 2 + [[1, 1, 1]] * 3),
        np.array([[0, 0, 0]] * 3 + [[1, 1, 1]]),
        {"method": "umap"},
        0,
        0,
        fit_coordinates=np.array([[0, 0, 2], [1, 0, 1]], dtype=np.float32),
    )


def test_umap_density_uses_every_row_and_chosen_axes(
    umap: Projection, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The density plot uses native coordinates and never applies the scatter cap."""
    monkeypatch.setattr(diagnostics, "_DISPLAY_ROWS", 1)
    figure = plot_umap(umap, axes=(2, 0))
    figure.set_dpi(72)
    FigureCanvasAgg(figure).draw()
    axis, bar = figure.axes
    assert axis.get_xlabel() == "Component 3" and axis.get_ylabel() == "Component 1"
    assert "fit" in axis.get_title() and "2 galaxies" in axis.get_title()
    image = axis.images[0]
    assert isinstance(image.norm, LogNorm) and bar.get_ylabel() == "Galaxies per bin"
    counts = image.get_array()
    assert counts.sum() == 2 and counts.count() == 2
    row, col = np.where(~counts.mask)
    assert row[0] < row[1] and col[0] > col[1]
    calibration = plot_umap(umap, population="calibration")
    values = calibration.axes[0].images[0].get_array()
    np.testing.assert_array_equal(values.compressed(), [2, 3])


def test_umap_bin_means_recover_original_units(umap: Projection) -> None:
    """Mean colours undo standardisation once and match the labelled population."""
    feature = plot_umap(umap, colour="u-g", population="calibration")
    assert "(mag)" in feature.axes[1].get_ylabel()
    means = feature.axes[0].images[0].get_array().compressed()
    np.testing.assert_allclose(means, [1.5 + 0.25, 1.5 + 0.25 * 7])
    for population, expected in (("calibration", [1, 5.5 / 3]), ("validation", [0.75, 1.4])):
        redshift = plot_umap(umap, colour="z_true", population=population)
        image = redshift.axes[0].images[0]
        assert image.get_clim() == (0, 3)
        np.testing.assert_allclose(image.get_array().compressed(), expected)
    raw = replace(umap.sample, standardize=False, feature_names=("mag_i_obs",))
    assert umap.fit_coordinates is not None
    two = replace(umap, sample=raw, fit_coordinates=umap.fit_coordinates[:, :2])
    magnitude = plot_umap(two, colour="mag_i_obs")
    assert "magnitude" in magnitude.axes[1].get_ylabel()
    np.testing.assert_allclose(magnitude.axes[0].images[0].get_array().compressed(), [0, 1])


def test_umap_rejects_unlabelled_truth_and_invalid_views(umap: Projection) -> None:
    """Reject missing fit coordinates, unpaired rows and out-of-range components."""
    with pytest.raises(ValueError, match="z_true"):
        plot_umap(umap, colour="z_true")
    with pytest.raises(ValueError, match="colour"):
        plot_umap(umap, colour="g-r")
    with pytest.raises(ValueError, match="population"):
        plot_umap(umap, population="test")
    with pytest.raises(ValueError, match="UMAP"):
        plot_umap(replace(umap, settings={"method": "opentsne"}))
    for pair in ((0, 0), (0, 3), (-1, 2), (True, 2)):
        with pytest.raises(ValueError, match="axes"):
            plot_umap(umap, axes=pair)
    for coordinates in (None, np.zeros((2, 1)), np.zeros((2, 4)), np.ones((3, 2))):
        with pytest.raises(ValueError, match="coordinates"):
            plot_umap(replace(umap, fit_coordinates=coordinates))


def test_comparison_shows_paired_errors_and_missing_support(
    sample: DevelopmentSample,
) -> None:
    """The paired error bar and both support percentages apply the same mask."""
    direct = project(sample, None)
    one = score_neighbours(direct, 1)
    two = score_neighbours(direct, 2)
    missing = score_cells(_som(sample, "rectangular"))
    mask = np.array([True, False, True, True])
    figure = plot_comparison(
        {"two": two, "one": one, "SOM": missing}, baseline="one", mask=mask
    )
    figure.set_dpi(72)
    FigureCanvasAgg(figure).draw()
    left, right = figure.axes
    assert any("No paired score" in text.get_text() for text in left.texts)
    assert one.losses is not None and two.losses is not None
    delta = (two.losses - one.losses)[mask]
    endpoints = delta.mean() + np.array([-1, 1]) * delta.std(ddof=1) / np.sqrt(3)
    np.testing.assert_allclose(left.collections[0].get_segments()[0][:, 0], endpoints)
    widths = [bar.get_width() for bar in right.patches]
    np.testing.assert_allclose(widths, [0, 0, 100 / 3, 0, 100, 100 / 3])


def test_comparison_with_one_target(sample: DevelopmentSample) -> None:
    """One selected galaxy still has a difference but no standard error."""
    two = score_neighbours(project(sample, None), 2)
    figure = plot_comparison(
        {"two": two}, baseline="two", mask=np.array([True, False, False, False])
    )
    left, right = figure.axes
    assert "SE" not in left.get_title()
    assert "Median" in right.get_xlabel()
    assert right.patches[0].get_width() == 2
