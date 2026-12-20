"""Check population summaries and Diffsky holdout scores on fabricated rows."""

import json

import numpy as np
import pytest
from numpy.typing import ArrayLike

from manifoldcloud.analysis.metrics import cdf_gaps, evaluate

SCORES = (
    "truth_mean",
    "signed_bias",
    "absolute_bias",
    "max_cdf_gap",
    "integrated_cdf_gap",
    "grid_score",
)


def test_cdf_gaps_include_simultaneous_jumps_and_both_limits() -> None:
    """Compare exact CDF steps at both endpoints and at shared interior jumps."""
    # Gaps of 1/4 on [0, 1) and 1/2 on [1, 3). The tied steps at 1
    # must be evaluated together and the final jump at 3 has zero width.
    a = ([0, 1, 1, 3], [0.25, 0.4, 0.5, 1])
    b = ([1], [1])
    assert cdf_gaps(*a, *b) == (0.5, 1.25)
    assert cdf_gaps(*b, *a) == (0.5, 1.25)
    assert cdf_gaps(*a, [0, 1, 3], [0.25, 0.5, 1]) == (0.0, 0.0)
    assert cdf_gaps([0.11], [1], [0.12], [1]) == pytest.approx((1, 0.01))


@pytest.mark.parametrize(
    ("steps", "cumulative"),
    [
        ([], []),
        ([1], [0.75]),
        ([1], [1.01]),
        ([0, 1], [1]),
        ([-1, 1], [0.5, 1]),
        ([1, 4], [0.5, 1]),
        ([2, 1], [0.5, 1]),
        ([1, 2, 3], [0.5, 0.4, 1]),
        ([1, 2], [-0.1, 1]),
        ([np.nan], [1]),
        ([1], [np.nan]),
    ],
)
def test_cdf_gaps_reject_incomplete_or_invalid_cdfs(
    steps: ArrayLike, cumulative: ArrayLike,
) -> None:
    """Reject incomplete mass, malformed arrays and invalid CDF steps."""
    with pytest.raises(ValueError):
        cdf_gaps([1], [1], steps, cumulative)


def test_prediction_without_truth_is_complete_and_serialisable() -> None:
    """Retain the prediction and occupancy diagnostics without computing scores."""
    summary, arrays = evaluate([0, 0, 1], [0.25, 1.25, 2.25], [0, 1, 1, 1], np.int64(3))
    assert json.loads(json.dumps(summary, allow_nan=False)) == summary
    assert summary["reference_rows"] == 3
    assert summary["target_rows"] == 4
    assert summary["cells"] == 3
    assert summary["occupied_reference"] == summary["occupied_target"] == 2
    assert summary["effective_reference"] == pytest.approx(9 / 5)
    assert summary["effective_target"] == pytest.approx(16 / 10)
    assert summary["singleton_mass"] == 0.75
    assert summary["uncovered"] == 0
    assert summary["covered_mass"] == 1
    assert summary["mean_contribution"] == summary["predicted_mean"] == 1.875
    assert summary["mean_bounds"] == [1.875, 1.875]
    assert all(summary[key] is None for key in SCORES)
    np.testing.assert_array_equal(arrays["reference_counts"], [2, 1, 0])
    np.testing.assert_array_equal(arrays["target_counts"], [1, 3, 0])
    np.testing.assert_array_equal(arrays["weights"], [0.125, 0.125, 0.75])
    np.testing.assert_array_equal(arrays["steps"], [0.25, 1.25, 2.25])
    np.testing.assert_array_equal(arrays["cumulative"], [0.125, 0.25, 1])
    expected = np.zeros(60)
    expected[[5, 25, 45]] = [0.125, 0.125, 0.75]
    np.testing.assert_array_equal(arrays["histogram"], expected)
    assert arrays["unsupported_indices"].size == 0


def test_holdout_errors_use_the_empirical_distribution_and_correct_sign() -> None:
    """Check the CDF gaps and the sign of the predicted mean minus the holdout mean."""
    inputs = ([0, 0, 1], [0.25, 1.25, 2.25], [0, 1, 1, 1], 3)
    _, unscored = evaluate(*inputs)
    summary, scored = evaluate(*inputs, truth=[0.25, 0.25, 1.25, 2.25])
    for key in unscored:
        np.testing.assert_array_equal(unscored[key], scored[key])
    assert summary["truth_mean"] == 1.0
    assert summary["signed_bias"] == summary["absolute_bias"] == 0.875
    assert summary["max_cdf_gap"] == 0.5
    assert summary["integrated_cdf_gap"] == 0.875
    negative, _ = evaluate([0], [1], [0], 1, truth=[2])
    assert negative["signed_bias"] == -1
    assert negative["absolute_bias"] == 1


def test_conditional_score_detects_swapped_redshifts_with_identical_population(
) -> None:
    """Distinguish two conditional forecasts with the same population distribution."""
    inputs = ([0, 1], [0.5, 1.5], [0, 1], 2)
    matched, _ = evaluate(*inputs, truth=[0.5, 1.5])
    swapped, _ = evaluate(*inputs, truth=[1.5, 0.5])
    for summary in (matched, swapped):
        assert summary["signed_bias"] == summary["max_cdf_gap"] == 0
        assert summary["integrated_cdf_gap"] == 0
    assert matched["grid_score"] == 0
    assert swapped["grid_score"] == pytest.approx(20 / 59)


def test_grid_score_matches_direct_average_over_rows_and_inclusive_edges() -> None:
    """Compare the cell calculation with the error for each row at each edge."""
    labels = np.array([0, 0, 0, 1, 1, 3], dtype=np.uint32)
    z = np.array([0.0, 0.05, 0.05, 1.5, 2.95, 2.1])
    targets = np.array([1, 1, 0, 1])
    truth = np.array([2.95, 3.0, 0.05, 1.5])
    summary, _ = evaluate(labels, z, targets, 4, truth=truth)
    squared = []
    for label, observed in zip(targets, truth):
        for i in range(1, 60):
            forecast = np.mean(z[labels == label] <= i / 20)
            squared.append((forecast - float(observed <= i / 20)) ** 2)
    assert summary["grid_score"] == pytest.approx(np.mean(squared), abs=1e-14)


def test_partial_support_retains_mass_and_indices_without_scores() -> None:
    """Keep the uncovered target index and bound the full mean without rescaling."""
    summary, arrays = evaluate(
        [0, 0, 1], [0.2, 0.6, 1.2], [0, 2, 0, 0], 3, truth=[1, 1, 2, 2]
    )
    assert summary["uncovered"] == 0.25
    assert summary["covered_mass"] == 0.75
    assert summary["mean_contribution"] == pytest.approx(0.3)
    assert summary["mean_bounds"] == pytest.approx([0.3, 1.05])
    assert summary["singleton_mass"] == 0.0
    assert summary["predicted_mean"] is None
    assert all(summary[key] is None for key in SCORES)
    np.testing.assert_array_equal(arrays["unsupported_indices"], [1])
    np.testing.assert_array_equal(arrays["cumulative"], [0.375, 0.75])
    assert arrays["histogram"].sum() == 0.75


def test_no_support_returns_bounds_even_with_empty_reference() -> None:
    """An empty reference leaves every target uncovered and the full mean in [0, 3]."""
    summary, arrays = evaluate(np.array([], dtype=int), [], [0, 1], 2, truth=[1, 2])
    assert summary["effective_reference"] == 0
    assert summary["mean_bounds"] == [0, 3]
    assert summary["uncovered"] == 1
    assert summary["predicted_mean"] is None
    assert all(summary[key] is None for key in SCORES)
    np.testing.assert_array_equal(arrays["unsupported_indices"], [0, 1])
    assert not arrays["histogram"].any()
    assert arrays["cumulative"].size == 0


@pytest.mark.parametrize("truth", [[1, 1], [[1]], [-1], [np.nan], [3.1]])
def test_invalid_holdout_is_rejected_even_with_incomplete_coverage(
    truth: ArrayLike,
) -> None:
    """Validate holdout redshifts even when coverage precludes scoring."""
    with pytest.raises(ValueError, match="holdout"):
        evaluate([0], [1], [1], 2, truth=truth)


def test_out_of_range_reference_cannot_silently_drop_histogram_mass() -> None:
    """Reject reference redshifts outside the gold histogram limits."""
    with pytest.raises(ValueError, match="Gold reference"):
        evaluate([0], [3.1], [0], 1)
