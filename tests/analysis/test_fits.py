"""Check that a saved fit keeps its scaling and places galaxies as before."""

from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from manifoldcloud.analysis.fits import (
    Config,
    KMeansConfig,
    fit_algorithm,
    load_fit,
    save_fit,
)
from manifoldcloud.analysis.maps import SOMConfig, TSNEConfig, UMAPConfig
from manifoldcloud.analysis.split import Split
from manifoldcloud.analysis.trials import run_trial


@pytest.fixture(scope="module")
def split() -> Split:
    """Return 300 training and 500 validation galaxies with a known scaling."""
    rng = np.random.default_rng(6)
    z = rng.uniform(0.1, 2.5, 800)
    x = np.sin(z[:, None] * np.linspace(0.3, 2, 27)) + rng.normal(0, 0.05, (800, 27))
    x = x.astype(np.float32)
    return Split(
        training_id=np.arange(300), training_x=x[:300], training_z=z[:300],
        validation_id=np.arange(300, 800), validation_x=x[300:], validation_z=z[300:],
        fold=np.arange(500) % 5, mean=np.arange(27.0), std=np.full(27, 2.0),
    )


@pytest.mark.parametrize(
    "config",
    [
        KMeansConfig(groups=8),
        SOMConfig(side=3, epochs=2),
        UMAPConfig(n_neighbors=10, n_epochs=20, label_weight=0.5),
        TSNEConfig(
            n_components=3, perplexity=10, n_iter=20, early_exaggeration_iter=10
        ),
    ],
)
def test_a_saved_fit_places_galaxies_as_before(
    split: Split, config: Config, tmp_path: Path
) -> None:
    """Raw features of new galaxies are scaled, placed and scored the same after loading."""
    fit = fit_algorithm(split, config)
    save_fit(fit, tmp_path / "fit.pkl")
    loaded = load_fit(tmp_path / "fit.pkl")
    raw = split.validation_x.astype(np.float64) * split.std + split.mean
    scaled = loaded.scale(raw)
    np.testing.assert_allclose(scaled, split.validation_x, atol=1e-5)
    positions = fit.place(split.validation_x)
    np.testing.assert_array_equal(loaded.place(split.validation_x), positions)
    assert (loaded.config, loaded.training_size) == (config, 300)
    trial = run_trial(split, config, (8,), fit=loaded)
    np.testing.assert_array_equal(trial.positions, positions)


def test_a_fit_of_another_trial_is_refused(split: Split) -> None:
    """A fit with other settings or another scaling cannot score this trial."""
    fit = fit_algorithm(split, KMeansConfig(groups=8))
    with pytest.raises(ValueError, match="another configuration or training sample"):
        run_trial(split, KMeansConfig(groups=9), fit=fit)
    with pytest.raises(ValueError, match="another configuration or training sample"):
        run_trial(replace(split, mean=split.mean + 1), KMeansConfig(groups=8), fit=fit)
