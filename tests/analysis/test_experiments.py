"""Verify projections, empirical CDFs and paired comparisons on tiny samples."""

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from numpy.typing import NDArray

from manifoldcloud.analysis import experiments
from manifoldcloud.analysis.development import DevelopmentSample
from manifoldcloud.analysis.experiments import (
    Projection,
    compare,
    project,
    score_cells,
    score_neighbours,
)
from manifoldcloud.analysis.maps import SOMConfig, UMAPConfig


@pytest.fixture
def sample() -> DevelopmentSample:
    """Keep two well-separated groups with ties at 1 and 11 broken by descending IDs."""
    return DevelopmentSample(
        fit_x=np.arange(40, dtype=float).reshape(8, 5),
        calibration_x=np.repeat([[0.0], [2.0], [10.0], [12.0], [14.0]], 5, axis=1),
        validation_x=np.repeat([[1.0], [0.0], [11.0], [14.0]], 5, axis=1),
        fit_id=np.arange(8),
        calibration_id=2**59 + np.arange(5, 0, -1),
        validation_id=np.arange(11, 15),
        calibration_z=np.array([0.5, 1.5, 1.0, 2.0, 2.5]),
        validation_z=np.array([1.5, 0.75, 1.5, 2.25]),
        mean=np.zeros(5),
        std=np.ones(5),
        feature_names=("u-g", "g-r", "r-i", "i-z", "z-y"),
        standardize=False,
    )


def test_direct_preserves_the_inputs(
    sample: DevelopmentSample,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The direct control bypasses map fitting and scoring leaves all arrays intact."""
    monkeypatch.setattr(experiments, "fit_map", lambda *a, **kw: pytest.fail("map fit"))
    before = {
        name: x.copy() for name, x in vars(sample).items() if isinstance(x, np.ndarray)
    }
    direct = project(sample, None)
    assert direct.settings["method"] == "direct"
    assert direct.fit_seconds == direct.placement_seconds == 0
    np.testing.assert_array_equal(direct.calibration, sample.calibration_x)
    np.testing.assert_array_equal(direct.validation, sample.validation_x)
    score_cells(direct, 2)
    score_cells(direct, 2, algorithm="tree")
    score_neighbours(direct, 2)
    for name, expected in before.items():
        np.testing.assert_array_equal(getattr(sample, name), expected)


@pytest.mark.parametrize("role", ["fit_id", "calibration_id", "validation_id"])
def test_reject_reused_ids(sample: DevelopmentSample, role: str) -> None:
    """A repeated provider ID fails both within a sample and across roles."""
    ids = getattr(sample, role).copy()
    ids[0] = ids[1]
    with pytest.raises(ValueError):
        project(replace(sample, **{role: ids}), None)
    ids[0] = sample.validation_id[0] if role == "fit_id" else sample.fit_id[0]
    with pytest.raises(ValueError):
        project(replace(sample, **{role: ids}), None)


@pytest.mark.parametrize("role", ["calibration_z", "validation_z"])
def test_reject_bad_truth(sample: DevelopmentSample, role: str) -> None:
    """Missing or invalid redshifts cannot silently shorten a comparison."""
    truth = getattr(sample, role)
    for changed in (truth[:-1], truth[:, None], truth + np.nan, truth + 3):
        with pytest.raises(ValueError, match="redshift"):
            project(replace(sample, **{role: changed}), None)


def test_som_cache_preserves_codebook(sample: DevelopmentSample, tmp_path: Path) -> None:
    """A cached map keeps the prototypes needed to assess training convergence."""
    config = SOMConfig(side=2, epochs=3)
    first = project(sample, config, cache=tmp_path)
    saved = project(sample, config, cache=tmp_path)
    assert saved.cached and not first.cached
    assert first.codebook is not None and first.codebook.shape == (4, 5)
    np.testing.assert_array_equal(saved.codebook, first.codebook)
    np.testing.assert_array_equal(saved.validation, first.validation)


def test_projection_cache_tracks_positions_and_ignores_redshifts(
    sample: DevelopmentSample,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cache each ordered projection once and retain the current redshifts on reuse."""
    fits: list[NDArray] = []
    batches: list[int] = []

    class FakeMap:
        """Return a known three-dimensional result for every row."""

        settings = {"backend": "test"}
        model = SimpleNamespace(embedding_=sample.fit_x[:, :3].astype("f4"))

        def transform(self, x: NDArray) -> NDArray:
            """Record each batch to catch dropped rows or mixed samples."""
            batches.append(len(x))
            return x[:, :3] * 2 + 1

    def fake_fit(method: str, x: NDArray, *, config: UMAPConfig) -> FakeMap:
        """Record the fit sample without invoking a map library."""
        assert method == "umap" and config.n_components == 3
        fits.append(x.copy())
        return FakeMap()

    monkeypatch.setattr(experiments, "fit_map", fake_fit)
    monkeypatch.setattr(experiments, "version", lambda name: "test")
    config = UMAPConfig(n_components=3, n_neighbors=2)
    first = project(sample, config, batch_size=3, cache=tmp_path)
    assert not first.cached and batches == [3, 2, 3, 1]
    np.testing.assert_array_equal(fits[0], sample.fit_x)
    np.testing.assert_array_equal(first.fit_coordinates, sample.fit_x[:, :3])
    np.testing.assert_array_equal(
        first.calibration, sample.calibration_x[:, :3] * 2 + 1
    )
    np.testing.assert_array_equal(first.validation, sample.validation_x[:, :3] * 2 + 1)
    relabelled = replace(
        sample,
        calibration_z=sample.calibration_z[::-1].copy(),
        validation_z=sample.validation_z[::-1].copy(),
    )
    saved = project(relabelled, config, batch_size=3, cache=tmp_path)
    assert saved.cached and len(fits) == 1 and batches == [3, 2, 3, 1]
    assert saved.sample is relabelled and saved.settings == first.settings
    assert saved.fit_seconds == first.fit_seconds
    assert saved.placement_seconds == first.placement_seconds
    np.testing.assert_array_equal(saved.fit_coordinates, first.fit_coordinates)
    np.testing.assert_array_equal(saved.calibration, first.calibration)
    np.testing.assert_array_equal(saved.validation, first.validation)

    # Keep every change isolated so omitting any one from the fingerprint fails.
    for changed in (
        replace(sample, fit_x=sample.fit_x + 1),
        replace(sample, calibration_x=sample.calibration_x + 1),
        replace(sample, validation_x=sample.validation_x + 1),
        replace(sample, validation_id=sample.validation_id[::-1].copy()),
    ):
        assert not project(changed, config, batch_size=3, cache=tmp_path).cached
    assert not project(sample, config, batch_size=2, cache=tmp_path).cached
    other = replace(config, min_dist=0.25)
    assert not project(sample, other, batch_size=3, cache=tmp_path).cached
    assert len(fits) == 7

    # A truncated archive cannot supply positions for a different number of rows.
    path = tmp_path / f"umap-{first.settings['key']}.npz"
    with np.load(path, allow_pickle=False) as archive:
        contents = dict(archive)
    contents["validation"] = first.validation[:-1]
    np.savez(path, **contents)
    with pytest.raises(ValueError, match="cache"):
        project(sample, config, batch_size=3, cache=tmp_path)


def test_cells_match_membership_and_independent_edge_scores(
    sample: DevelopmentSample,
) -> None:
    """Tree and scikit-learn Lloyd assignments agree up to label order on separated groups."""
    direct = project(sample, None)
    members = [[0, 1], [0, 1], [2, 3, 4], [2, 3, 4]]
    edges = np.arange(1, 60) / 20
    expected = []
    for rows, truth in zip(members, sample.validation_z, strict=True):
        forecast = (sample.calibration_z[rows, None] <= edges).mean(axis=0)
        expected.append(np.mean((forecast - (truth <= edges)) ** 2))
    for algorithm in ("tree", "lloyd"):
        trial = score_cells(direct, 2, algorithm=algorithm)
        assert trial.reference_labels is not None and trial.target_labels is not None
        for label, rows in zip(trial.target_labels, members, strict=True):
            np.testing.assert_array_equal(
                np.flatnonzero(trial.reference_labels == label), rows
            )
        np.testing.assert_array_equal(trial.support, [2, 2, 3, 3])
        assert trial.losses is not None
        np.testing.assert_allclose(trial.losses, expected, rtol=0, atol=1e-14)
        assert trial.summary["grid_score"] == pytest.approx(np.mean(expected))
        assert trial.summary["grid_se"] == pytest.approx(np.std(expected, ddof=1) / 2)
        assert trial.summary["median_support"] == 2.5


def test_tree_reassigns_both_samples_at_iteration_limit(
    sample: DevelopmentSample,
) -> None:
    """A single update moves the boundary from 13.25 to 9.8125 in each column."""
    x = np.repeat([[0.0], [2.0], [8.0], [12.5], [14.0]], 5, axis=1)
    direct = project(replace(sample, calibration_x=x), None)
    # Seed 0 picks centres 12.5 and 14. The first update moves 12.5 to 5.625.
    trial = score_cells(direct, 2, algorithm="tree", seed=0, max_iter=1)
    assert trial.summary["iterations"] == 1
    assert trial.summary["last_changed_fraction"] == pytest.approx(0.2)
    np.testing.assert_array_equal(trial.reference_labels, [0, 0, 0, 1, 1])
    np.testing.assert_array_equal(trial.target_labels, [0, 0, 1, 1])
    np.testing.assert_array_equal(trial.support, [3, 3, 2, 2])


def test_native_som_keeps_missing_mass(sample: DevelopmentSample) -> None:
    """A missing cell prevents a full score and keeps its target in the mean bounds."""
    som = Projection(
        sample,
        np.array([0, 0, 1, 1, 2]),
        np.array([2, 0, 3, 1]),
        {"method": "somoclu", "config": {"side": 2}},
        0,
        0,
    )
    trial = score_cells(som)
    np.testing.assert_array_equal(trial.support, [1, 2, 0, 2])
    assert trial.summary["cells"] == 4 and trial.summary["rule"] == "native"
    assert trial.summary["uncovered"] == trial.summary["singleton_mass"] == 0.25
    assert trial.summary["mean_bounds"] == pytest.approx([1.25, 2.0])
    assert trial.losses is None
    assert trial.summary["grid_score"] is trial.summary["grid_se"] is None
    baseline = score_neighbours(project(sample, None), 1)
    row = compare({"direct": baseline, "som": trial}).loc["som"]
    assert row["uncovered"] == row["singleton"] == 0.25
    assert pd.isna(row["score"]) and pd.isna(row["difference"])
    with pytest.raises(ValueError, match="SOM"):
        score_neighbours(som, 1)
    with pytest.raises(ValueError, match="SOM"):
        score_cells(som, 4)


def test_neighbour_ties_and_full_calibration(sample: DevelopmentSample) -> None:
    """The smaller signed ID wins exact ties at k=1, even beyond float64 precision."""
    direct = project(sample, None)
    trial = score_neighbours(direct, 1)
    # Predicted redshifts 1.5, 0.5, 2.0 and 2.5 miss 0, 5, 10 and 5 thresholds.
    expected = np.array([0, 5, 10, 5]) / 59
    assert trial.losses is not None
    np.testing.assert_allclose(trial.losses, expected)
    np.testing.assert_array_equal(trial.support, [1, 1, 1, 1])
    assert trial.summary["predicted_mean"] == 1.625
    assert trial.summary["signed_bias"] == 0.125
    assert trial.summary["max_cdf_gap"] == trial.summary["integrated_cdf_gap"] == 0.25
    assert trial.summary["grid_se"] == pytest.approx(expected.std(ddof=1) / 2)
    all_rows = score_neighbours(direct, len(sample.calibration_id))
    one_cell = score_cells(direct, 1)
    assert all_rows.losses is not None and one_cell.losses is not None
    np.testing.assert_allclose(all_rows.losses, one_cell.losses)
    for key in ("predicted_mean", "grid_score", "max_cdf_gap", "integrated_cdf_gap"):
        assert all_rows.summary[key] == pytest.approx(one_cell.summary[key])


def test_compare_pairs_losses_inside_mask(sample: DevelopmentSample) -> None:
    """The chosen baseline and mask apply before computing each paired uncertainty."""
    direct = project(sample, None)
    trials = {"two": score_neighbours(direct, 2), "one": score_neighbours(direct, 1)}
    mask = np.array([True, False, True, True])
    table = compare(trials, baseline="one", mask=mask)
    assert table.loc["one", "difference"] == table.loc["one", "paired_se"] == 0
    row = table.loc["two"]
    expected = np.array([5, 5, 2.5]) / 59
    difference = expected - np.array([0, 10, 5]) / 59
    assert row["n"] == 3 and row["median_support"] == 2
    assert row["score"] == pytest.approx(expected.mean())
    assert row["se"] == pytest.approx(expected.std(ddof=1) / np.sqrt(3))
    assert row["difference"] == pytest.approx(difference.mean())
    assert row["paired_se"] == pytest.approx(difference.std(ddof=1) / np.sqrt(3))
    for invalid in (mask.astype(int), np.zeros_like(mask), mask[:-1]):
        with pytest.raises(ValueError, match="mask"):
            compare(trials, mask=invalid)


@pytest.mark.parametrize(
    "field", ["calibration_id", "validation_id", "calibration_z", "validation_z"]
)
def test_compare_rejects_misaligned_samples(
    sample: DevelopmentSample,
    field: str,
) -> None:
    """A change in either paired sample's IDs or truths prevents a comparison."""
    changed = replace(sample, **{field: getattr(sample, field)[::-1].copy()})
    a = score_neighbours(project(sample, None), 1)
    b = score_neighbours(project(changed, None), 1)
    with pytest.raises(ValueError, match=field):
        compare({"original": a, "changed": b})
