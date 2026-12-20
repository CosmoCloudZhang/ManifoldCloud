"""Check the predictions and metrics against worked examples, direct calculation and RAIL."""

import numpy as np
import pytest
import qp
from rail.evaluation.metrics.cdeloss import CDELoss

from manifoldcloud.analysis.scoring import (
    BIN_WIDTH,
    BINS,
    Prediction,
    cross_predict,
    predict,
    score,
)


def sample(rows: int = 3000) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return groups, redshifts that depend on the group, and folds of fabricated galaxies."""
    rng = np.random.default_rng(8)
    groups = rng.integers(0, 12, rows)
    redshifts = np.clip(0.2 + groups / 8 + rng.normal(0, 0.15, rows), 0, 3)
    return groups, redshifts, np.arange(rows) % 5


def test_the_five_galaxies_of_the_first_lecture() -> None:
    """One bad galaxy moves the mean bias but hardly the median bias or σ_NMAD."""
    truth = np.array([0.20, 0.50, 0.80, 1.00, 1.50])
    point = np.array([0.22, 0.47, 0.83, 1.00, 0.60])
    nothing = np.zeros(5)
    prediction = Prediction(
        point=point, mean=point, crps=nothing, cde_loss=nothing,
        pit=np.linspace(0.1, 0.9, 5), labels=np.ones(5, dtype=int),
        histogram=np.zeros((5, BINS), dtype=np.float32),
    )
    result = score(prediction, truth)
    assert result["bias_median"] == pytest.approx(0)
    assert result["bias_mean"] == pytest.approx(-0.0693, abs=1e-4)
    assert result["sigma_nmad"] == pytest.approx(0.0247, abs=1e-4)
    assert result["outliers"] == pytest.approx(0.2)


def test_crps_of_three_labels() -> None:
    """Labels 0.4, 0.5 and 0.9 with a true redshift of 0.5 give 1/18."""
    prediction = predict(
        np.zeros(3, dtype=int), np.array([0.9, 0.4, 0.5]),
        np.zeros(1, dtype=int), np.array([0.5]),
    )
    assert prediction.point[0] == pytest.approx(0.5)
    assert prediction.mean[0] == pytest.approx(0.6)
    assert prediction.crps[0] == pytest.approx(1 / 18)
    assert 2 / 4 <= prediction.pit[0] <= 3 / 4


def test_predictions_agree_with_direct_calculation() -> None:
    """Median, CRPS and CDE loss equal those computed one galaxy at a time, and the CDE loss equals RAIL's."""
    groups, redshifts, fold = sample()
    prediction = cross_predict(groups, redshifts, fold)
    edges = np.arange(BINS + 1) * BIN_WIDTH
    densities = []
    for j in range(200):
        x = redshifts[(groups == groups[j]) & (fold != fold[j])]
        assert prediction.labels[j] == len(x)
        assert prediction.point[j] == pytest.approx(np.median(x))
        crps = np.abs(x - redshifts[j]).mean() - np.abs(x[:, None] - x).mean() / 2
        assert prediction.crps[j] == pytest.approx(crps, abs=1e-12)
        densities.append(np.histogram(x, bins=edges, density=True)[0])
    ensemble = qp.Ensemble(qp.hist, data={"bins": edges, "pdfs": np.array(densities)})
    grid = (np.arange(3000) + 0.5) / 1000
    rail = CDELoss(ensemble, grid, redshifts[:200]).evaluate().statistic
    assert prediction.cde_loss[:200].mean() == pytest.approx(rail, abs=1e-3)


def test_no_galaxy_contributes_to_its_own_prediction() -> None:
    """Changing one redshift leaves the prediction of that galaxy and of its whole fold unchanged."""
    groups, redshifts, fold = sample()
    before = cross_predict(groups, redshifts, fold)
    changed = redshifts.copy()
    changed[0] = 2.9
    after = cross_predict(groups, changed, fold)
    same = fold == fold[0]
    np.testing.assert_array_equal(before.point[same], after.point[same])
    np.testing.assert_array_equal(before.histogram[same], after.histogram[same])
    assert not np.array_equal(before.mean[~same], after.mean[~same])


def test_one_group_is_calibrated_and_useless() -> None:
    """Without photometry the median bias, PIT and n(z) look right while the scatter is that of the sample."""
    groups, redshifts, fold = sample(20_000)
    one = score(cross_predict(np.zeros_like(groups), redshifts, fold), redshifts)
    good = score(cross_predict(groups, redshifts, fold), redshifts)
    for result in (one, good):
        assert abs(result["bias_median"]) < 0.005
        assert result["pit_distance"] < 0.02
        assert result["inside_68"] == pytest.approx(0.68, abs=0.02)
        assert abs(result["nz_mean"]) < 0.001
    assert one["sigma_nmad"] > 2 * good["sigma_nmad"]
    assert one["crps"] > 2 * good["crps"]
    assert one["cde_loss"] > good["cde_loss"]


def test_a_group_without_labels_takes_the_whole_labelled_sample() -> None:
    """The galaxy stays in the score, with zero labels recorded."""
    prediction = predict(
        np.array([0, 0, 1]), np.array([0.1, 0.3, 0.8]),
        np.array([2, 1]), np.array([0.3, 0.8]),
    )
    np.testing.assert_array_equal(prediction.labels, [0, 1])
    np.testing.assert_allclose(prediction.point, [0.3, 0.8])
    np.testing.assert_allclose(prediction.mean, [0.4, 0.8])
    np.testing.assert_allclose(prediction.histogram.sum(axis=1), 1)
