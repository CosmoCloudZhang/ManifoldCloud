"""Fit, save and replay pilot maps on fabricated scaled feature matrices."""

import hashlib
import json
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from manifoldcloud.analysis.maps import (
    SOMConfig,
    TSNEConfig,
    UMAPConfig,
    _winners,
    fit_map,
    load_map,
    save_map,
)


@pytest.mark.parametrize(
    ("method", "rows"),
    # At 4,096 rows UMAP builds the same kind of search index as in the pilots.
    [("umap", 4096), ("opentsne", 192), ("somoclu", 192)],
)
def test_frozen_map_replays_queries(method: str, rows: int, tmp_path: Path) -> None:
    """Replay the same batch after a short tail and after reloading the saved fit."""
    generator = np.random.default_rng(42)
    fit = generator.standard_normal((rows, 27), dtype=np.float32)
    query = generator.standard_normal((71, 27), dtype=np.float32)
    fitted = fit_map(method, fit)
    settings = fitted.settings
    assert json.loads(json.dumps(settings, allow_nan=False)) == settings
    assert settings["method"] == method
    assert settings["fit_rows"] == rows
    assert settings["n_features"] == 27
    assert settings["dtype"] == "float32"
    
    if method == "opentsne":
        frame = np.array(fitted.model)
        assert fitted.model.interp_coeffs is not None
        assert settings["backend"] == "fft"
        assert settings["neighbors"] == "Annoy"
        assert settings["neighbor_settings"]["n_jobs"] == 1
        assert settings["fit_learning_rates"] == [rows / 12, rows]
        assert settings["median_neighbors"] == 15
        np.testing.assert_array_equal(frame.max(axis=0) + frame.min(axis=0), 0)
    elif method == "umap":
        assert settings["neighbors"] == "NNDescent"
        assert settings["threads"] == 1
        assert settings["fit"]["n_epochs"] == 200
        assert settings["fit"]["transform_seed"] == 42
        assert settings["transform_epochs"] == 66
        assert settings["transform_learning_rate"] == 0.25
        assert not settings["anchor"] and fitted.anchor_row is None
    
    first = fitted.transform(query)
    tail = fitted.transform(query[-1:])
    shape = () if method == "somoclu" else (2,)
    assert first.shape == (len(query), *shape)
    assert tail.shape == (1, *shape)
    assert np.isfinite(first).all() and np.isfinite(tail).all()
    if method == "opentsne":
        np.testing.assert_array_equal(fitted.model, frame)
    elif method == "somoclu":
        assert fitted.model.shape == (1024, 27)
        assert settings["train"]["radius0"] == 16
        assert np.issubdtype(first.dtype, np.integer)
        for row, label in zip(query, first, strict=True):
            distances = np.linalg.norm(fitted.model.astype(np.float64) - row, axis=1)
            assert label == distances.argmin()
    
    path = tmp_path / "map.pkl"
    save_map(fitted, path)
    assert list(tmp_path.iterdir()) == [path]
    restored = load_map(path)
    assert restored.settings == settings
    np.testing.assert_array_equal(restored.transform(query), first)
    np.testing.assert_array_equal(restored.transform(query[-1:]), tail)
    np.testing.assert_array_equal(fitted.transform(query), first)
    with pytest.raises(ValueError, match="finite"):
        restored.transform(np.full((1, 27), np.nan))
    
    # Older saved states predate feature selection and the optional anchor.
    del restored.settings["n_features"]
    del restored.anchor_row
    np.testing.assert_array_equal(restored.transform(query), first)
    with pytest.raises(ValueError, match="27 columns"):
        restored.transform(query[:, :5])


@pytest.mark.parametrize("dimensions", [2, 3])
def test_barnes_hut_control_and_three_dimensions(dimensions: int, tmp_path: Path) -> None:
    """Fit and reload Barnes–Hut projections in both dimensions without a grid."""
    data = np.random.default_rng(42).standard_normal((180, 6))
    config = TSNEConfig(
        n_components=dimensions, perplexity=10, transform_perplexity=7,
        early_exaggeration_iter=20, n_iter=30, transform_n_iter=20,
        learning_rate=25, transform_learning_rate=0.2,
        negative_gradient_method="bh" if dimensions == 2 else "auto",
    )
    fitted = fit_map("opentsne", data[:128], config=config)
    assert fitted.settings["backend"] == "bh"
    assert fitted.settings["fit_learning_rates"] == [25, 25]
    assert fitted.settings["median_neighbors"] == 21
    assert fitted.settings["neighbor_settings"]["k"] == 30
    assert fitted.settings["transform"]["learning_rate"] == 0.2
    assert fitted.model.interp_coeffs is None
    frame = fitted.model.copy()
    positions = fitted.transform(data[128:])
    assert positions.shape == (52, dimensions)
    np.testing.assert_array_equal(fitted.model, frame)
    path = tmp_path / "bh.pkl"
    save_map(fitted, path)
    np.testing.assert_array_equal(load_map(path).transform(data[128:]), positions)


def test_anchored_umap_uses_only_the_first_fit_row(tmp_path: Path) -> None:
    """Compare the anchored transform with explicit appending and discarding."""
    data = np.random.default_rng(4).standard_normal((192, 5), dtype=np.float32)
    config = UMAPConfig(
        n_components=3, n_neighbors=10, min_dist=0, metric="manhattan",
        anchor=True, n_epochs=60, learning_rate=0.5,
    )
    fitted = fit_map("umap", data[:128], config=config)
    assert fitted.settings["anchor"] and fitted.settings["anchor_index"] == 0
    assert fitted.settings["anchor_sha256"] == hashlib.sha256(data[0]).hexdigest()
    assert fitted.settings["transform_epochs"] == 20
    assert fitted.settings["transform_learning_rate"] == 0.125
    assert fitted.settings["fit"]["metric"] == "manhattan"
    assert fitted.settings["fit"]["n_neighbors"] == 10
    assert fitted.settings["fit"]["min_dist"] == 0
    query = data[128:]
    expected = fitted.model.transform(np.vstack((query, data[:1])))[:-1]
    actual = fitted.transform(query)
    assert actual.shape == (len(query), 3)
    np.testing.assert_array_equal(actual, expected)
    # The small fixture uses exact neighbours. Approximate search on larger samples can still vary.
    split = np.concatenate([fitted.transform(query[:-1]), fitted.transform(query[-1:])])
    np.testing.assert_array_equal(split, actual)
    path = tmp_path / "anchored.pkl"
    save_map(fitted, path)
    restored = load_map(path)
    np.testing.assert_array_equal(restored.transform(query), actual)
    with pytest.raises(ValueError, match="5 columns"):
        restored.transform(np.ones((1, 6)))


def test_smaller_som_records_topology_and_radius() -> None:
    """Changing the topology and size updates both prototypes and settings."""
    data = np.random.default_rng(6).standard_normal((160, 5))
    config = SOMConfig(side=8, gridtype="hexagonal", maptype="toroid", epochs=3)
    fitted = fit_map("somoclu", data[:128], config=config)
    assert fitted.settings["train"]["radius0"] == 4
    assert fitted.settings["train"]["epochs"] == 3
    assert fitted.settings["fit"]["gridtype"] == "hexagonal"
    assert fitted.settings["fit"]["maptype"] == "toroid"
    assert fitted.model.shape == (64, 5)
    labels = fitted.transform(data[128:])
    assert labels.shape == (32,) and (labels < 64).all()
    with pytest.raises(ValueError, match="5 columns"):
        fitted.transform(np.ones((1, 27)))


def test_winners_preserve_first_ties_across_large_grid_batches() -> None:
    """Check assignments either side of the 512-row block boundary on a 64 by 64 map."""
    codebook = np.zeros((4096, 5), dtype=np.float32)
    codebook[-2:] = 1
    data = np.zeros((515, 5), dtype=np.float32)
    data[511:514] = 1
    labels = _winners(data, codebook)
    np.testing.assert_array_equal(labels, np.where(data[:, 0], 4094, 0))


def test_somoclu_preserves_the_random_state_and_repeats() -> None:
    """The PCA start is fixed and its seed does not change later random draws."""
    fit = np.random.default_rng(3).standard_normal((300, 27), dtype=np.float32)
    before = np.random.get_state()
    first = fit_map("somoclu", fit)
    after = np.random.get_state()
    np.testing.assert_array_equal(before[1], after[1])
    assert before[2:] == after[2:]
    second = fit_map("somoclu", fit)
    np.testing.assert_array_equal(first.model, second.model)


@pytest.mark.parametrize(
    ("method", "features", "message"),
    [
        ("other", np.zeros((100, 27)), "Unknown map"),
        ("umap", np.zeros((100, 26)), "27 columns"),
        ("umap", np.zeros((0, 27)), "nonempty"),
        ("opentsne", np.full((100, 27), np.inf), "finite"),
        ("umap", np.zeros((30, 27)), "30 fit rows"),
        ("opentsne", np.zeros((90, 27)), "90 fit rows"),
        ("somoclu", np.zeros((1, 27)), "two fit rows"),
    ],
)
def test_reject_invalid_fits(method: str, features: np.ndarray, message: str) -> None:
    """Guard against malformed inputs and silent changes to neighbour counts."""
    with pytest.raises(ValueError, match=message):
        fit_map(method, features)


@pytest.mark.parametrize(
    ("config", "name", "value"),
    [
        (SOMConfig(), "side", 1),
        (SOMConfig(), "epochs", 1.5),
        (SOMConfig(), "epochs", 1),
        (SOMConfig(), "radius0", 0),
        (SOMConfig(), "radiusN", np.inf),
        (SOMConfig(), "gridtype", "triangle"),
        (SOMConfig(), "maptype", "sphere"),
        (UMAPConfig(), "n_neighbors", 1),
        (UMAPConfig(), "min_dist", -0.1),
        (UMAPConfig(), "min_dist", 1.1),
        (UMAPConfig(), "n_epochs", 2),
        (UMAPConfig(), "anchor", "yes"),
        (UMAPConfig(), "transform_seed", -1),
        (TSNEConfig(), "n_components", 4),
        (TSNEConfig(), "perplexity", 0),
        (TSNEConfig(), "transform_perplexity", -1),
        (TSNEConfig(), "learning_rate", "bad"),
        (TSNEConfig(), "transform_learning_rate", np.nan),
        (TSNEConfig(), "n_iter", True),
        (TSNEConfig(), "random_state", 2**32),
    ],
)
def test_invalid_configurations(
    config: SOMConfig | UMAPConfig | TSNEConfig,
    name: str,
    value: object,
) -> None:
    """Reject invalid settings with the parameter name before loading a solver."""
    with pytest.raises(ValueError, match=name):
        replace(config, **{name: value})


def test_incompatible_settings_fail_before_fit() -> None:
    """Catch incompatible solvers, configuration classes and sample sizes."""
    data = np.ones((100, 5))
    with pytest.raises(ValueError, match="FFT"):
        TSNEConfig(n_components=3, negative_gradient_method="fft")
    with pytest.raises(ValueError, match="SOMConfig"):
        fit_map("somoclu", data, config=UMAPConfig())
    with pytest.raises(ValueError, match="120 fit rows"):
        fit_map("opentsne", data, config=TSNEConfig(perplexity=40))
    with pytest.raises(ValueError, match="transform_perplexity"):
        fit_map("opentsne", data, config=TSNEConfig(transform_perplexity=40))
    with pytest.raises(ValueError, match="100 fit rows"):
        fit_map("umap", data, config=UMAPConfig(n_neighbors=100))
