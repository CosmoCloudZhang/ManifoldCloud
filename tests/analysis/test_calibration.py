"""Check the cell weights and the predicted redshift distribution on fabricated samples with known answers."""

import inspect
from collections.abc import Callable
from pathlib import Path

import h5py
import numpy as np
import pytest
from numpy.typing import ArrayLike, NDArray

from manifoldcloud.analysis.calibration import (
    calibration_weights,
    mean_bounds,
    predicted_cdf,
    predicted_histogram,
    predicted_mean,
)
from manifoldcloud.analysis.features import (
    ERROR_COLUMNS,
    FEATURE_NAMES,
    MAGNITUDE_COLUMNS,
    apply_scaler,
    build_features,
    fit_scaler,
)
from manifoldcloud.catalogue.build import read_catalogue

# Absolute tolerance of float64 sums on the small samples below.
TOLERANCE = 1e-12
# The columns a prediction may read from each catalogue. The target list holds no redshift.
PHOTOMETRY_COLUMNS = [*MAGNITUDE_COLUMNS, *ERROR_COLUMNS]
REFERENCE_COLUMNS = [*PHOTOMETRY_COLUMNS, "z_true"]
TARGET_COLUMNS = PHOTOMETRY_COLUMNS

Prediction = tuple[float, NDArray[np.float64], NDArray[np.float64], float]


def _sample() -> tuple[NDArray[np.int64], NDArray[np.float64], NDArray[np.int64], int]:
    """Fabricate six cells with unequal counts, one reference galaxy alone in a cell, tied redshifts, a cell without reference galaxies and a cell without target galaxies."""
    generator = np.random.default_rng(7)
    reference_labels = np.repeat([0, 1, 2, 3, 5], [40, 25, 9, 1, 12])
    target_labels = np.repeat([0, 1, 2, 3, 4], [10, 30, 25, 20, 15])
    redshifts = np.round(generator.uniform(0.05, 2.95, size=reference_labels.size), 1)
    order = generator.permutation(reference_labels.size)
    return (
        reference_labels[order],
        redshifts[order],
        generator.permutation(target_labels),
        6,
    )


def _predict(
    reference_labels: ArrayLike,
    redshifts: ArrayLike,
    target_labels: ArrayLike,
    cells: int,
) -> Prediction:
    """Return the weighted redshift sum, the steps and cumulative weights, and the uncovered mass."""
    weights, _, _, uncovered = calibration_weights(
        reference_labels, target_labels, cells
    )
    steps, cumulative = predicted_cdf(redshifts, weights)
    return predicted_mean(redshifts, weights), steps, cumulative, uncovered


def _assert_same(prediction: Prediction, expected: Prediction) -> None:
    """Require the same sum, steps, cumulative weights and uncovered mass within the tolerance."""
    assert prediction[0] == pytest.approx(expected[0], rel=0, abs=TOLERANCE)
    np.testing.assert_array_equal(prediction[1], expected[1])
    np.testing.assert_allclose(prediction[2], expected[2], rtol=0, atol=TOLERANCE)
    assert prediction[3] == expected[3]


def test_weights_sum_to_covered_mass_and_cdf_combines_ties() -> None:
    """Case 1 of the work plan: the weights sum to one minus the uncovered mass, the cumulative weights rise, and equal redshifts make one step."""
    reference_labels, redshifts, target_labels, cells = _sample()
    weights, reference_counts, target_counts, uncovered = calibration_weights(
        reference_labels, target_labels, cells
    )
    np.testing.assert_array_equal(reference_counts, [40, 25, 9, 1, 0, 12])
    np.testing.assert_array_equal(target_counts, [10, 30, 25, 20, 15, 0])
    assert weights.shape == reference_labels.shape
    assert weights.dtype == np.float64
    assert uncovered == 0.15
    assert weights.sum() == pytest.approx(0.85, rel=0, abs=TOLERANCE)
    
    steps, cumulative = predicted_cdf(redshifts, weights)
    assert np.all(np.diff(steps) > 0)
    assert np.all(np.diff(cumulative) > 0)
    assert cumulative[-1] == pytest.approx(0.85, rel=0, abs=TOLERANCE)
    assert steps.size < np.count_nonzero(weights)
    for step, jump in zip(steps, np.diff(np.append(0.0, cumulative))):
        tied = weights[redshifts == step].sum()
        assert jump == pytest.approx(tied, rel=0, abs=TOLERANCE)


def test_tied_redshifts_in_two_cells_make_one_step() -> None:
    """Case 1 by hand: two galaxies at one redshift in different cells give one step of their combined weight."""
    weights, _, _, uncovered = calibration_weights([0, 0, 1, 1], [0, 1, 1, 1], 2)
    np.testing.assert_array_equal(weights, [0.125, 0.125, 0.375, 0.375])
    assert uncovered == 0.0
    steps, cumulative = predicted_cdf([0.5, 1.0, 0.5, 2.0], weights)
    np.testing.assert_array_equal(steps, [0.5, 1.0, 2.0])
    np.testing.assert_array_equal(cumulative, [0.5, 0.625, 1.0])


def test_one_cell_returns_the_reference_distribution() -> None:
    """Case 2: with every galaxy in one cell the prediction is the distribution of the reference redshifts."""
    generator = np.random.default_rng(11)
    redshifts = np.round(generator.uniform(0, 3, size=50), 1)
    weights, reference_counts, target_counts, uncovered = calibration_weights(
        np.zeros(50, dtype=np.int64), np.zeros(8, dtype=np.int64), 1
    )
    np.testing.assert_array_equal(weights, np.full(50, 1 / 50))
    np.testing.assert_array_equal(reference_counts, [50])
    np.testing.assert_array_equal(target_counts, [8])
    assert uncovered == 0.0
    assert predicted_mean(redshifts, weights) == pytest.approx(
        redshifts.mean(), rel=0, abs=TOLERANCE
    )
    
    steps, cumulative = predicted_cdf(redshifts, weights)
    values, counts = np.unique(redshifts, return_counts=True)
    assert values.size < redshifts.size
    np.testing.assert_array_equal(steps, values)
    np.testing.assert_allclose(
        cumulative, np.cumsum(counts) / 50, rtol=0, atol=TOLERANCE
    )


def test_matching_cell_shares_return_the_reference_distribution() -> None:
    """Case 3: when both samples have the same share of galaxies in every cell, every reference galaxy counts equally."""
    reference_labels = np.repeat([0, 1, 2], [6, 3, 1])
    target_labels = np.repeat([0, 1, 2], [12, 6, 2])
    redshifts = np.array([0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 1.1, 1.2, 1.3, 2.5])
    weights, _, _, uncovered = calibration_weights(reference_labels, target_labels, 3)
    np.testing.assert_array_equal(weights, np.full(10, 1 / 10))
    assert uncovered == 0.0
    assert predicted_mean(redshifts, weights) == pytest.approx(
        redshifts.mean(), rel=0, abs=TOLERANCE
    )
    steps, cumulative = predicted_cdf(redshifts, weights)
    np.testing.assert_array_equal(steps, redshifts)
    np.testing.assert_allclose(
        cumulative, np.arange(1, 11) / 10, rtol=0, atol=TOLERANCE
    )


def test_unequal_counts_give_the_hand_example() -> None:
    """Case 4: cells of 90 and 10 reference galaxies count by their target shares, which gives the mean 0.85 worked by hand."""
    reference_labels = np.repeat([0, 1], [90, 10])
    redshifts = np.repeat([0.4, 1.0], [90, 10])
    assert redshifts.mean() == pytest.approx(0.46, rel=0, abs=TOLERANCE)
    
    weights, _, _, uncovered = calibration_weights(
        reference_labels, np.repeat([0, 1], [25, 75]), 2
    )
    np.testing.assert_allclose(weights[:90], 25 / (100 * 90), rtol=0, atol=TOLERANCE)
    np.testing.assert_allclose(weights[90:], 0.075, rtol=0, atol=TOLERANCE)
    assert uncovered == 0.0
    assert weights[:90].sum() == pytest.approx(0.25, rel=0, abs=TOLERANCE)
    assert weights[90:].sum() == pytest.approx(0.75, rel=0, abs=TOLERANCE)
    assert predicted_mean(redshifts, weights) == pytest.approx(
        0.85, rel=0, abs=TOLERANCE
    )
    steps, cumulative = predicted_cdf(redshifts, weights)
    np.testing.assert_array_equal(steps, [0.4, 1.0])
    np.testing.assert_allclose(cumulative, [0.25, 1.0], rtol=0, atol=TOLERANCE)
    
    # Equal target counts give each cell one half, although one cell has nine times the reference galaxies.
    weights, _, _, _ = calibration_weights(
        reference_labels, np.repeat([0, 1], [50, 50]), 2
    )
    assert weights[:90].sum() == pytest.approx(0.5, rel=0, abs=TOLERANCE)
    assert weights[90:].sum() == pytest.approx(0.5, rel=0, abs=TOLERANCE)
    assert predicted_mean(redshifts, weights) == pytest.approx(
        0.7, rel=0, abs=TOLERANCE
    )


def test_prediction_survives_reordering_renaming_and_duplication() -> None:
    """Case 5: the prediction depends on the cell counts and the redshifts in each cell, not on row order, cell names or common factors in the counts."""
    reference_labels, redshifts, target_labels, cells = _sample()
    expected = _predict(reference_labels, redshifts, target_labels, cells)
    generator = np.random.default_rng(13)
    
    # Reference rows reordered together with their redshifts.
    order = generator.permutation(reference_labels.size)
    _assert_same(
        _predict(reference_labels[order], redshifts[order], target_labels, cells),
        expected,
    )
    
    # Target labels shuffled among the target galaxies, which leaves every cell count as it was.
    shuffled = generator.permutation(target_labels)
    assert np.any(shuffled != target_labels)
    _assert_same(_predict(reference_labels, redshifts, shuffled, cells), expected)
    
    # Cells renamed in both samples at once.
    names = generator.permutation(cells)
    assert np.any(names != np.arange(cells))
    _assert_same(
        _predict(names[reference_labels], redshifts, names[target_labels], cells),
        expected,
    )
    
    # Every target galaxy entered twice.
    _assert_same(
        _predict(reference_labels, redshifts, np.tile(target_labels, 2), cells),
        expected,
    )
    
    # All reference galaxies of one cell entered twice.
    cell = reference_labels == 0
    _assert_same(
        _predict(
            np.concatenate([reference_labels, reference_labels[cell]]),
            np.concatenate([redshifts, redshifts[cell]]),
            target_labels,
            cells,
        ),
        expected,
    )
    
    # A change of the cell counts does change the prediction: move the target galaxies of cell 1 to cell 0.
    moved = np.where(target_labels == 1, 0, target_labels)
    changed = _predict(reference_labels, redshifts, moved, cells)
    assert abs(changed[0] - expected[0]) > 1e-3


def test_single_reference_galaxy_carries_the_share_of_its_cell() -> None:
    """Case 6: one reference galaxy alone in a cell receives the whole target share of that cell."""
    redshifts = np.array([0.3, 0.5, 0.7, 2.2])
    weights, reference_counts, _, uncovered = calibration_weights(
        [0, 0, 0, 1], np.repeat([0, 1], [3, 7]), 2
    )
    np.testing.assert_array_equal(reference_counts, [3, 1])
    np.testing.assert_allclose(weights, [0.1, 0.1, 0.1, 0.7], rtol=0, atol=TOLERANCE)
    assert uncovered == 0.0
    steps, cumulative = predicted_cdf(redshifts, weights)
    np.testing.assert_array_equal(steps, redshifts)
    np.testing.assert_allclose(cumulative, [0.1, 0.2, 0.3, 1.0], rtol=0, atol=TOLERANCE)
    assert predicted_mean(redshifts, weights) == pytest.approx(
        1.69, rel=0, abs=TOLERANCE
    )


def test_uncovered_mass_is_reported_and_bounds_the_mean() -> None:
    """Case 7: target galaxies in a cell without reference galaxies are left out of the weights and widen the mean to a range."""
    reference_labels = np.zeros(5, dtype=np.int64)
    redshifts = np.array([0.2, 0.3, 0.4, 0.5, 0.6])
    weights, reference_counts, target_counts, uncovered = calibration_weights(
        reference_labels, np.repeat([0, 1], [3, 1]), 2
    )
    np.testing.assert_array_equal(reference_counts, [5, 0])
    np.testing.assert_array_equal(target_counts, [3, 1])
    assert uncovered == 0.25
    np.testing.assert_allclose(weights, 0.15, rtol=0, atol=TOLERANCE)
    assert weights.sum() == pytest.approx(0.75, rel=0, abs=TOLERANCE)
    covered_mean = predicted_mean(redshifts, weights)
    assert covered_mean == pytest.approx(0.3, rel=0, abs=TOLERANCE)
    assert mean_bounds(covered_mean, uncovered, 0.0, 3.0) == pytest.approx(
        (0.3, 1.05), rel=0, abs=TOLERANCE
    )
    _, cumulative = predicted_cdf(redshifts, weights)
    assert cumulative[-1] == pytest.approx(0.75, rel=0, abs=TOLERANCE)
    mass = predicted_histogram(redshifts, weights, np.linspace(0, 3, 61))
    assert mass.sum() == pytest.approx(0.75, rel=0, abs=TOLERANCE)
    
    # Every target galaxy uncovered: no weight at all, and the mean can be anywhere in the redshift range.
    for labels in (reference_labels, np.array([], dtype=np.int64)):
        weights, _, _, uncovered = calibration_weights(
            labels, np.ones(4, dtype=np.int64), 2
        )
        assert uncovered == 1.0
        assert weights.shape == labels.shape
        assert not weights.any()
        covered_mean = predicted_mean(redshifts[:labels.size], weights)
        assert covered_mean == 0.0
        assert mean_bounds(covered_mean, uncovered, 0.0, 3.0) == (0.0, 3.0)
        steps, cumulative = predicted_cdf(redshifts[:labels.size], weights)
        assert steps.size == cumulative.size == 0
        assert steps.dtype == cumulative.dtype == np.float64


def test_cell_without_target_galaxies_contributes_nothing() -> None:
    """Case 8: reference galaxies in a cell that no target galaxy occupies have zero weight."""
    redshifts = np.array([0.4, 0.8, 2.0, 2.5])
    expected = _predict([0, 0, 1, 1], redshifts, np.zeros(6, dtype=np.int64), 2)
    weights, _, target_counts, _ = calibration_weights(
        [0, 0, 1, 1], np.zeros(6, dtype=np.int64), 2
    )
    np.testing.assert_array_equal(target_counts, [6, 0])
    np.testing.assert_array_equal(weights, [0.5, 0.5, 0.0, 0.0])
    assert expected[0] == pytest.approx(0.6, rel=0, abs=TOLERANCE)
    np.testing.assert_array_equal(expected[1], [0.4, 0.8])
    np.testing.assert_array_equal(expected[2], [0.5, 1.0])
    assert expected[3] == 0.0
    
    # The redshifts of the unoccupied cell can take any value without effect.
    redshifts[2:] = [0.1, 2.9]
    _assert_same(
        _predict([0, 0, 1, 1], redshifts, np.zeros(6, dtype=np.int64), 2), expected
    )


def _write_columns(path: Path, columns: dict[str, NDArray]) -> None:
    """Write named columns as the root datasets of an HDF5 file, as the catalogues store them."""
    with h5py.File(path, "w") as file:
        for name, values in columns.items():
            file[name] = values


def _photometry(
    generator: np.random.Generator, rows: int
) -> dict[str, NDArray[np.float32]]:
    """Draw fabricated observed magnitudes and errors under their catalogue names."""
    return {
        **{
            name: generator.uniform(18, 26, size=rows).astype(np.float32)
            for name in MAGNITUDE_COLUMNS
        },
        **{
            name: generator.uniform(0.01, 0.5, size=rows).astype(np.float32)
            for name in ERROR_COLUMNS
        },
    }


def _predict_from_files(reference_path: Path, target_path: Path) -> Prediction:
    """Predict from two catalogue files, reading only the allowed columns of each."""
    reference = read_catalogue(reference_path, columns=REFERENCE_COLUMNS)
    target = read_catalogue(target_path, columns=TARGET_COLUMNS)
    assert list(target) == TARGET_COLUMNS
    
    reference_features, _ = build_features(
        reference[MAGNITUDE_COLUMNS], reference[ERROR_COLUMNS]
    )
    target_features, _ = build_features(
        target[MAGNITUDE_COLUMNS], target[ERROR_COLUMNS]
    )
    mean, std = fit_scaler(reference_features)
    
    # Four cells supplied by hand: the signs of the scaled i magnitude and of the scaled g-r colour.
    brightness, colour = FEATURE_NAMES.index("mag_i_obs"), FEATURE_NAMES.index("g-r")
    labels = []
    for features in (reference_features, target_features):
        scaled = apply_scaler(features, mean, std)
        labels.append(2 * (scaled[:, brightness] > 0) + (scaled[:, colour] > 0))
    return _predict(labels[0], reference["z_true"], labels[1], 4)


def test_prediction_never_reads_target_redshifts(tmp_path: Path) -> None:
    """Case 9: with the target redshifts present, shuffled or absent from the file, the prediction is the same."""
    assert list(inspect.signature(calibration_weights).parameters) == [
        "reference_labels", "target_labels", "cells",
    ]
    assert not {"z_true", "z_obs"} & set(TARGET_COLUMNS)
    
    generator = np.random.default_rng(17)
    reference = _photometry(generator, rows=300)
    slope = 0.1 * (reference["mag_i_obs"] - 18)
    reference["z_true"] = (slope + generator.uniform(0.05, 2.0, size=300)).astype(
        np.float32
    )
    target = _photometry(generator, rows=200)
    truth = {
        "z_true": generator.uniform(0.05, 2.95, size=200).astype(np.float32),
        "z_obs": generator.uniform(0.05, 2.95, size=200).astype(np.float32),
    }
    order = generator.permutation(200)
    shuffled_truth = {name: values[order] for name, values in truth.items()}
    
    _write_columns(tmp_path / "reference.hdf5", reference)
    _write_columns(tmp_path / "with_truth.hdf5", {**target, **truth})
    _write_columns(tmp_path / "shuffled_truth.hdf5", {**target, **shuffled_truth})
    _write_columns(tmp_path / "without_truth.hdf5", target)
    
    # The loader's default reads every column, redshifts included, which is why the column list is explicit.
    assert {"z_true", "z_obs"} <= set(read_catalogue(tmp_path / "with_truth.hdf5"))
    expected = _predict_from_files(
        tmp_path / "reference.hdf5", tmp_path / "with_truth.hdf5"
    )
    assert expected[3] == 0.0
    assert expected[1].size > 100
    for name in ("shuffled_truth", "without_truth"):
        prediction = _predict_from_files(
            tmp_path / "reference.hdf5", tmp_path / f"{name}.hdf5"
        )
        assert prediction[0] == expected[0]
        np.testing.assert_array_equal(prediction[1], expected[1])
        np.testing.assert_array_equal(prediction[2], expected[2])
        assert prediction[3] == expected[3]


def test_histogram_holds_the_mass_of_each_interval() -> None:
    """The plotting histogram sums the weights between its edges and drops galaxies outside them."""
    reference_labels, redshifts, target_labels, cells = _sample()
    weights, _, _, uncovered = calibration_weights(
        reference_labels, target_labels, cells
    )
    edges = np.linspace(0, 3, 61)
    mass = predicted_histogram(redshifts, weights, edges)
    assert mass.shape == (60,)
    assert mass.sum() == pytest.approx(1 - uncovered, rel=0, abs=TOLERANCE)
    for lower, upper, value in zip(edges[:-1], edges[1:], mass):
        inside = (redshifts >= lower) & (redshifts < upper)
        assert value == pytest.approx(weights[inside].sum(), rel=0, abs=TOLERANCE)
    
    low = predicted_histogram(redshifts, weights, [0.0, 1.5])
    assert low.shape == (1,)
    assert low[0] == pytest.approx(
        weights[redshifts <= 1.5].sum(), rel=0, abs=TOLERANCE
    )
    assert low[0] < 1 - uncovered


@pytest.mark.parametrize(
    ("reference_labels", "target_labels", "cells", "message"),
    [
        ([0, 1], [0, 2], 2, "target labels must lie between 0 and 1"),
        ([-1, 0], [0, 1], 2, "reference labels must lie between 0 and 1"),
        ([0.0, 1.0], [0, 1], 2, "reference labels must be a one-dimensional array"),
        ([0, 1], [[0, 1]], 2, "target labels must be a one-dimensional array"),
        ([0, 1], [np.nan, 1.0], 2, "target labels must be a one-dimensional array"),
        ([0, 1], [], 2, "target sample is empty"),
        ([0, 1], [0, 1], 0, "at least one cell"),
    ],
)
def test_calibration_weights_rejects_bad_input(
    reference_labels: ArrayLike,
    target_labels: ArrayLike,
    cells: int,
    message: str,
) -> None:
    """Labels outside the cells, labels that are not integers, an empty target and no cells are errors."""
    with pytest.raises(ValueError, match=message):
        calibration_weights(reference_labels, target_labels, cells)


def test_number_of_cells_must_be_an_integer() -> None:
    """A fractional number of cells is refused instead of being rounded."""
    with pytest.raises(TypeError):
        calibration_weights([0, 1], [0, 1], 2.0)


@pytest.mark.parametrize(
    "predict",
    [
        predicted_mean,
        predicted_cdf,
        lambda redshifts, weights: predicted_histogram(redshifts, weights, [0.0, 3.0]),
    ],
)
def test_predictions_reject_bad_redshifts_and_weights(predict: Callable) -> None:
    """Unequal lengths, a redshift that is not finite and a negative or non-finite weight are errors."""
    with pytest.raises(ValueError, match="one value for each reference galaxy"):
        predict([0.5, 1.0], [0.5])
    with pytest.raises(ValueError, match="one value for each reference galaxy"):
        predict([[0.5, 1.0]], [[0.5, 0.5]])
    with pytest.raises(ValueError, match="redshift is not finite"):
        predict([0.5, np.nan], [0.5, 0.5])
    with pytest.raises(ValueError, match="weight is negative or not finite"):
        predict([0.5, 1.0], [0.5, -0.5])
    with pytest.raises(ValueError, match="weight is negative or not finite"):
        predict([0.5, 1.0], [0.5, np.inf])


def test_bounds_and_edges_reject_bad_input() -> None:
    """An uncovered mass outside 0 to 1, reversed limits and edges that do not increase are errors."""
    with pytest.raises(ValueError, match="uncovered mass must lie between 0 and 1"):
        mean_bounds(0.3, 1.5, 0.0, 3.0)
    with pytest.raises(ValueError, match="exceeds the upper limit"):
        mean_bounds(0.3, 0.25, 3.0, 0.0)
    for edges in ([0.0], [0.0, 1.0, 1.0], [[0.0, 1.0]]):
        with pytest.raises(ValueError, match="at least two increasing redshifts"):
            predicted_histogram([0.5], [1.0], edges)


@pytest.mark.parametrize(
    "values",
    [
        (np.nan, 0.25, 0.0, 3.0),
        (0.3, np.nan, 0.0, 3.0),
        (0.3, 0.25, -np.inf, 3.0),
        (0.3, 0.0, 0.0, np.inf),
        (1e308, 1.0, 0.0, 1e308),
    ],
)
def test_mean_bounds_reject_nonfinite_inputs_and_outputs(
    values: tuple[float, float, float, float],
) -> None:
    """Reject non-finite arguments and bounds that overflow during addition."""
    with pytest.raises(ValueError, match="finite"):
        mean_bounds(*values)
