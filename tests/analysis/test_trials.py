"""Run every algorithm on fabricated galaxies and check what a fit receives and what the sheet records."""

import csv
from pathlib import Path

import h5py
import numpy as np
import pytest
import umap
from numpy.typing import NDArray

from manifoldcloud.analysis.maps import SOMConfig, TSNEConfig, UMAPConfig, fit_map
from manifoldcloud.analysis.split import Split
from manifoldcloud.analysis.trials import (
    Config,
    KMeansConfig,
    describe,
    main,
    record,
    run_trial,
)


@pytest.fixture(scope="module")
def split() -> Split:
    """Return 400 training and 1,500 validation galaxies whose features follow their redshift."""
    rng = np.random.default_rng(3)
    z = rng.uniform(0.1, 2.5, 1900)
    x = np.sin(z[:, None] * np.linspace(0.3, 2, 27)) + rng.normal(0, 0.05, (1900, 27))
    x = x.astype(np.float32)
    return Split(
        training_id=np.arange(400), training_x=x[:400], training_z=z[:400],
        validation_id=np.arange(400, 1900), validation_x=x[400:], validation_z=z[400:],
        fold=np.arange(1500) % 5, mean=np.zeros(27), std=np.ones(27),
    )


@pytest.mark.parametrize(
    ("config", "name"),
    [
        (KMeansConfig(groups=16), ("k-means", "27 features", 42)),
        (SOMConfig(side=4, epochs=3), ("SOM", "4 x 4, 3 epochs", 42)),
        (
            UMAPConfig(n_neighbors=10, n_epochs=30),
            ("UMAP 2D", "neighbours 10, min_dist 0.1", 3),
        ),
        (
            UMAPConfig(n_components=3, n_neighbors=10, n_epochs=30, label_weight=0.5),
            ("Supervised UMAP 3D", "neighbours 10, min_dist 0.1, weight 0.5", 3),
        ),
        (
            TSNEConfig(perplexity=10, n_iter=50, early_exaggeration_iter=20),
            ("t-SNE 2D", "perplexity 10", 5),
        ),
    ],
)
def test_every_algorithm_beats_one_group(
    split: Split, config: Config, name: tuple[str, str, int]
) -> None:
    """Each algorithm is named, scored at its group counts and better than no photometry."""
    trial = run_trial(split, config, group_counts=(8, 16))
    assert describe(config) == name
    own = trial.positions.ndim == 1
    assert trial.table["groups"].tolist() == ([16] if own else [8, 16])
    assert trial.best["crps"] == trial.table["crps"].min()
    assert trial.best["crps"] == pytest.approx(trial.prediction.crps.mean())
    assert trial.groups.shape == split.validation_z.shape
    one = run_trial(split, KMeansConfig(groups=1))
    assert trial.best["crps"] < one.best["crps"] / 2


@pytest.mark.parametrize("weight", [None, 0.5])
def test_the_fit_sees_training_redshifts_only(
    split: Split, monkeypatch: pytest.MonkeyPatch, weight: float | None
) -> None:
    """A supervised fit receives the training redshifts and an unsupervised fit receives none."""
    received = []
    fit = umap.UMAP.fit
    
    def spy(self: umap.UMAP, data: NDArray, y: NDArray | None = None) -> umap.UMAP:
        """Keep the labels of the call and fit as usual."""
        received.append((data.copy(), y))
        return fit(self, data, y=y)
    
    monkeypatch.setattr(umap.UMAP, "fit", spy)
    config = UMAPConfig(n_neighbors=10, n_epochs=20, label_weight=weight)
    run_trial(split, config, group_counts=(8,))
    (data, labels), = received
    np.testing.assert_array_equal(data, split.training_x)
    if weight is None:
        assert labels is None
    else:
        np.testing.assert_array_equal(labels, split.training_z)


def test_redshifts_and_label_weight_belong_together(split: Split) -> None:
    """Half of the supervised settings, a weight out of range and labels for t-SNE are errors."""
    x, z = split.training_x, split.training_z
    with pytest.raises(ValueError, match="both redshifts and a label_weight"):
        fit_map("umap", x, config=UMAPConfig(label_weight=0.5))
    with pytest.raises(ValueError, match="both redshifts and a label_weight"):
        fit_map("umap", x, config=UMAPConfig(), redshifts=z)
    with pytest.raises(ValueError, match="between 0 and 1"):
        UMAPConfig(label_weight=1.5)
    with pytest.raises(ValueError, match="Only UMAP"):
        fit_map("opentsne", x, redshifts=z)


def test_the_sheet_keeps_every_trial(split: Split, tmp_path: Path) -> None:
    """Two trials give one header and two rows, with the sentences as they were written."""
    sheet = tmp_path / "trials" / "sheet.csv"
    trial = run_trial(split, KMeansConfig(groups=16))
    record(trial, sheet, expected="More groups, less scatter", learned='It was "true"')
    record(trial, sheet)
    with sheet.open(newline="", encoding="utf-8") as stream:
        first, second = csv.DictReader(stream)
    assert first["expected before the run"] == "More groups, less scatter"
    assert first["what I learned"] == 'It was "true"'
    assert second["what I learned"] == ""
    assert (first["algorithm"], first["groups"]) == ("k-means", "16")
    assert first["training galaxies"] == "400"
    assert float(first["CRPS"]) == pytest.approx(trial.best["crps"], rel=1e-4)


def test_command_adds_a_row(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """The command reads the catalogue, prints the metrics and writes the sheet."""
    rng = np.random.default_rng(4)
    folder = tmp_path / "catalogue"
    folder.mkdir()
    with h5py.File(folder / "diffsky.hdf5", "w") as file:
        file.attrs["catalogue"] = "diffsky"
        file["gold"] = np.ones(2000, dtype=bool)
        file["gal_id"] = np.arange(2000)
        file["random_index"] = rng.random(2000)
        file["z_true"] = rng.uniform(0, 3, 2000)
        for band in "ugrizy":
            file[f"mag_{band}_obs"] = rng.uniform(19, 28, 2000)
            file[f"mag_{band}_err"] = rng.uniform(0.01, 0.8, 2000)
    sheet = tmp_path / "sheet.csv"
    main([
        "kmeans", "--groups", "8", "--training-size", "300", "--validation-size", "400",
        "--expected", "nothing", "--data-root", str(tmp_path), "--sheet", str(sheet),
    ])
    assert "k-means, 27 features" in capsys.readouterr().out
    main([
        "som", "--side", "3", "--epochs", "2", "--full", "--data-root", str(tmp_path),
        "--sheet", str(sheet),
    ])
    with sheet.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    assert [row["training galaxies"] for row in rows] == ["300", "500"]
    assert [row["algorithm"] for row in rows] == ["k-means", "SOM"]
