"""Verify the paths from a saved rehearsal to paired query placements."""

import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from manifoldcloud.analysis import pilot
from manifoldcloud.analysis.features import FEATURE_NAMES
from manifoldcloud.analysis.metrics import evaluate
from manifoldcloud.analysis.records import prediction, record, save_arrays
from manifoldcloud.analysis.rehearse import _describe, _full_control
from manifoldcloud.core.provenance import sha256


def test_call_order_is_restored_after_short_tail() -> None:
    """Reorder the queries before placement, then restore their exact ID order."""
    data = np.arange(30).reshape(10, 3)
    calls = []
    
    def transform(block: np.ndarray) -> np.ndarray:
        """Track the rows sent to each call, then return two coordinates."""
        calls.append(block)
        return block[:, :2]
    
    order = np.arange(10)[::-1]
    model = SimpleNamespace(transform=transform)
    placed = pilot._place(model, data, (4, 4, 2), order)
    np.testing.assert_array_equal(placed, data[:, :2])
    np.testing.assert_array_equal(np.concatenate(calls), data[order])
    assert list(map(len, calls)) == [4, 4, 2]
    for batches, indices in (
        ((4, 4, 1), order),
        ((10, 0), order),
        ((10,), np.zeros(10, dtype=int)),
    ):
        with pytest.raises(ValueError, match="exactly once"):
            pilot._place(model, data, batches, indices)


def test_comparison_distinguishes_changed_labels_from_changed_predictions() -> None:
    """Shuffling target labels changes individuals but leaves the mixture fixed."""
    def distribution(labels: list[int]) -> tuple:
        """Return the two-cell prediction with an additional unsupported cell."""
        return np.array(labels), *evaluate([0, 1], [0.25, 1.25], labels, 3)
    
    base = distribution([0, 0, 1, 1])
    shuffle = pilot._compare(base, distribution([1, 1, 0, 0]))
    assert shuffle["changed"] == 4
    assert (
        shuffle["occupancy_tv"] == shuffle["mean_change"] == shuffle["max_cdf_gap"] == 0
    )
    shift = pilot._compare(base, distribution([1, 0, 1, 1]))
    assert shift["changed"] == 1
    assert shift["mean_change"] == shift["max_cdf_gap"] == shift["occupancy_tv"] == 0.25
    missing = pilot._compare(base, distribution([2, 0, 1, 1]))
    assert missing["uncovered_change"] == 0.25
    assert missing["mean_change"] is missing["max_cdf_gap"] is None


def test_prediction_keeps_unsupported_ids_and_withholds_scores(tmp_path: Path) -> None:
    """Missing support keeps the target row and an invalid assignment fails."""
    samples = dict(
        calibration_id=np.array([40, 50]), calibration_z=np.array([0.3, 0.7]),
        validation_id=np.array([9, 6, 8]), validation_z=np.array([0.2, 0.5, 0.6]),
    )
    labels = np.zeros(2, dtype=int)
    summary, _ = prediction(
        tmp_path / "ok", labels, np.array([0, 1, 0]), samples, 2, "validation"
    )
    assert summary["grid_score"] is None
    assert summary["predicted_mean"] is None
    with np.load(tmp_path / "ok/prediction.npz") as saved:
        np.testing.assert_array_equal(saved["unsupported_id"], [6])
        np.testing.assert_array_equal(saved["target_id"], [9, 6, 8])
    with pytest.raises(ValueError, match="missing"):
        prediction(tmp_path / "short", labels, labels, samples, 2, "validation")


def test_run_stops_on_failure_and_preserves_partial_record(tmp_path: Path) -> None:
    """A failed stage cannot silently satisfy a dependency or be overwritten."""
    folder = tmp_path / "example"
    with pytest.raises(RuntimeError, match="interrupted"):
        with record(folder):
            raise RuntimeError("interrupted")
    assert json.loads((folder / "manifest.json").read_text())["status"] == "failed"
    with pytest.raises(FileExistsError):
        with record(folder):
            pass
    with pytest.raises(ValueError, match="incomplete"):
        pilot._inputs(folder, 20_000)


def test_rehearsal_checksums_and_scaler_membership(tmp_path: Path) -> None:
    """Reject both valid data with a different scaler order and changed input bytes."""
    with record(tmp_path / "good") as info:
        folder = tmp_path / "good"
        info.update(
            controls={"1": {}, "64": {}, "256": {}}, feature_names=FEATURE_NAMES
        )
        ids = np.array([1, 2, 3])
        data = np.arange(6).reshape(3, 2)
        save_arrays(
            folder / "samples.npz", fit_id=ids, fit_x=data, calibration_x=data,
            validation_x=data, query_x=data,
        )
        save_arrays(
            folder / "scaler_3.npz", fit_id=ids[::-1], mean=np.zeros(2), std=np.ones(2)
        )
    with pytest.raises(ValueError, match="Wrong fit IDs"):
        pilot._inputs(folder, 3)
    assert sha256(folder / "samples.npz") == info["sha256"]["samples.npz"]
    (folder / "samples.npz").write_bytes(b"damaged")
    with pytest.raises(ValueError, match="changed"):
        pilot._inputs(folder, 3)


def test_full_control_checks_stored_mean_and_reference_ties(tmp_path: Path) -> None:
    """Check all redshift steps and the population identity using only a target count."""
    samples = dict(
        gold_id=np.arange(3), gold_patch=np.array([13, 14, 14]),
        gold_z=np.array([0.5, 0.5, 2.0]),
    )
    stored = {"catalogues": {
        "diffsky": {"rows": 3, "mean_redshift": 1.0},
        "flagship": {"rows": 4, "mean_redshift": 0.9},
    }}
    summary = _full_control(tmp_path, samples, 4, stored)
    assert summary["steps"] == 2
    assert summary["predicted_mean"] == 1
    with pytest.raises(ValueError, match="disagrees"):
        _full_control(tmp_path, samples, 5, stored)
    with pytest.raises(ValueError, match="rank"):
        _describe(np.ones((100, 27)), np.full(100, 13))
