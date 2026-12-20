"""Verify the private laptop sample and saved UMAP views without fitting a map."""

import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from numpy.typing import NDArray

from manifoldcloud.analysis import experiments, laptop
from manifoldcloud.analysis.development import DevelopmentSample
from manifoldcloud.analysis.maps import UMAPConfig


@pytest.fixture
def sample(monkeypatch: pytest.MonkeyPatch) -> DevelopmentSample:
    """Use distinct native and transformed coordinates so replay cannot conflate them."""
    def fake_fit(method: str, x: NDArray, *, config: UMAPConfig) -> SimpleNamespace:
        """Return synthetic coordinates while exercising the real cache writer."""
        assert method == "umap"
        dim = config.n_components
        return SimpleNamespace(
            settings={"backend": "test"},
            model=SimpleNamespace(embedding_=x[:, :dim].astype(np.float32)),
            transform=lambda rows: (rows[:, :dim] + 10).astype(np.float32),
        )

    monkeypatch.setattr(experiments, "fit_map", fake_fit)
    monkeypatch.setattr(experiments, "version", lambda name: "original")
    x = np.arange(75, dtype=np.float64).reshape(15, 5)
    ids = 2**59 + np.arange(15)
    return DevelopmentSample(
        fit_x=x[:8], calibration_x=x[8:12], validation_x=x[12:],
        fit_id=ids[:8], calibration_id=ids[8:12], validation_id=ids[12:],
        calibration_z=np.array([0.3, 0.6, 1.1, 1.4]),
        validation_z=np.array([2.0, 0.8, 0.4]),
        mean=np.arange(5.0), std=np.full(5, 2.0),
        feature_names=("u-g", "g-r", "r-i", "i-z", "z-y"),
    )


def test_reopen_both_maps_without_training(
    sample: DevelopmentSample, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A fresh session reads native coordinates and both placements from one shared sample."""
    folder = tmp_path / "example"
    assert laptop.open_umaps(folder) == {} and not folder.exists()
    maps = {}
    for dim in (2, 3):
        config = UMAPConfig(n_components=dim, n_neighbors=3)
        maps[dim] = laptop.train_umap(sample, config, folder)
        assert not maps[dim].cached
    assert len(list(folder.glob("*.npz"))) == 3
    with np.load(folder / "sample.npz", allow_pickle=False) as archive:
        assert "fit_z" not in archive
        np.testing.assert_array_equal(archive["calibration_z"], sample.calibration_z)
        np.testing.assert_array_equal(archive["validation_z"], sample.validation_z)
    for path in folder.glob("umap-*.npz"):
        with np.load(path, allow_pickle=False) as archive:
            assert set(archive.files) == {
                "fit_coordinates", "calibration", "validation", "metadata"
            }
            assert all(not a.dtype.hasobject for a in archive.values())
            metadata = str(archive["metadata"])
            assert "calibration_z" not in metadata and "validation_z" not in metadata

    monkeypatch.setattr(experiments, "fit_map", lambda *a, **kw: pytest.fail("refit"))
    assert laptop.train_umap(sample, config, folder).cached
    monkeypatch.setattr(experiments, "version", lambda name: pytest.fail("version lookup"))
    monkeypatch.setattr(laptop, "load_development", lambda *a, **kw: pytest.fail("catalogue"))
    restored = laptop.open_umaps(folder)
    assert [name[:2] for name in restored] == ["3D", "2D"]
    three, two = restored.values()
    assert three.sample is two.sample
    for key, before in vars(sample).items():
        after = getattr(three.sample, key)
        if isinstance(before, np.ndarray):
            np.testing.assert_array_equal(after, before)
            assert not after.flags.writeable
        else:
            assert after == before
    for dim, saved in ((3, three), (2, two)):
        assert saved.cached and saved.settings == maps[dim].settings
        assert saved.fit_coordinates is not None
        np.testing.assert_array_equal(saved.fit_coordinates, sample.fit_x[:, :dim])
        np.testing.assert_array_equal(saved.calibration, sample.calibration_x[:, :dim] + 10)
        np.testing.assert_array_equal(saved.validation, sample.validation_x[:, :dim] + 10)
        for array in (saved.fit_coordinates, saved.calibration, saved.validation):
            assert not array.flags.writeable


@pytest.mark.parametrize("field", ["fit_id", "fit_x", "calibration_z", "validation_z"])
def test_reject_different_sample_in_same_folder(
    sample: DevelopmentSample, tmp_path: Path, field: str,
) -> None:
    """Redshifts identify the shared private sample but never enter the map key."""
    config = UMAPConfig(n_neighbors=3)
    first = laptop.train_umap(sample, config, tmp_path)
    changed = replace(sample, **{field: getattr(sample, field)[::-1].copy()})
    with pytest.raises(ValueError, match="different sample"):
        laptop.train_umap(changed, config, tmp_path)
    other = laptop.train_umap(changed, config, tmp_path / "other")
    assert (first.settings["key"] == other.settings["key"]) == field.endswith("_z")
    assert len(laptop.open_umaps(tmp_path)) == 1
    if not field.endswith("_z"):
        foreign, = (tmp_path / "other").glob("umap-*.npz")
        foreign.rename(tmp_path / foreign.name)
        with pytest.raises(ValueError, match="does not match"):
            laptop.open_umaps(tmp_path)


def test_invalid_requests_leave_no_sample(sample: DevelopmentSample, tmp_path: Path) -> None:
    """A bad dimension or overlapping membership must fail before writing private data."""
    with pytest.raises(ValueError, match="2D or 3D"):
        laptop.train_umap(sample, UMAPConfig(n_components=4, n_neighbors=3), tmp_path)
    overlap = replace(sample, validation_id=sample.fit_id[:len(sample.validation_id)])
    with pytest.raises(ValueError, match="disjoint"):
        laptop.train_umap(overlap, UMAPConfig(n_neighbors=3), tmp_path)
    assert not list(tmp_path.iterdir())


def test_reject_changed_or_missing_shared_sample(
    sample: DevelopmentSample, tmp_path: Path,
) -> None:
    """Existing maps cannot silently acquire new labels or a replacement sample."""
    config = UMAPConfig(n_neighbors=3)
    laptop.train_umap(sample, config, tmp_path)
    path = tmp_path / "sample.npz"
    with np.load(path, allow_pickle=False) as archive:
        contents = dict(archive)
    contents["validation_z"][0] += 0.1
    np.savez(path, **contents)
    with pytest.raises(ValueError, match="sample contents"):
        laptop.open_umaps(tmp_path)
    path.rename(tmp_path / "damaged.npz")
    with pytest.raises(ValueError, match="missing"):
        laptop.train_umap(sample, config, tmp_path)


@pytest.mark.parametrize(
    "field", ["fit_coordinates", "calibration", "validation", "metadata", "archive"]
)
def test_reject_damaged_position_file(
    sample: DevelopmentSample, tmp_path: Path, field: str,
) -> None:
    """Detect invalid coordinates, altered settings and an unreadable archive."""
    laptop.train_umap(sample, UMAPConfig(n_neighbors=3), tmp_path)
    path, = tmp_path.glob("umap-*.npz")
    with np.load(path, allow_pickle=False) as archive:
        contents = dict(archive)
    if field == "archive":
        path.write_bytes(b"invalid archive")
    else:
        if field == "metadata":
            metadata = json.loads(str(contents[field]))
            metadata["settings"]["config"]["n_neighbors"] += 1
            contents[field] = np.array(json.dumps(metadata))
        elif field == "fit_coordinates":
            contents[field] = contents[field][:, :1]
        elif field == "calibration":
            contents[field] = contents[field][:-1]
        else:
            contents[field][0, 1] = np.nan
        np.savez(path, **contents)
    with pytest.raises(ValueError):
        laptop.open_umaps(tmp_path)


def test_training_blocks_use_distinct_offsets_and_folders(
    sample: DevelopmentSample, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only the offset and destination change across the three training blocks."""
    path = tmp_path / "diffsky.hdf5"
    calls = []

    def loader(source: Path, **options: object) -> DevelopmentSample:
        """Record sample requests without reading a catalogue."""
        assert source == path
        calls.append(options)
        return sample

    monkeypatch.setattr(laptop, "load_development", loader)
    monkeypatch.setattr(laptop, "REPOSITORY", tmp_path)
    for block in (0, 1, 2):
        assert laptop.load_laptop_sample(path, block) is sample
        assert laptop.laptop_directory(block) == (
            tmp_path / "scratch" / "notebook" / "umap" / f"block-{block}"
        )
    for invalid in (-1, 3, True, 1.0):
        with pytest.raises(ValueError, match="block"):
            laptop.load_laptop_sample(path, invalid)
    assert calls == [
        dict(
            fit_size=300_000, fit_offset=offset, calibration_size=277_112,
            validation_size=50_000, features="all", standardize=True,
        )
        for offset in (0, 300_000, 600_000)
    ]


def test_explorer_selects_valid_defaults_when_switching_maps(
    sample: DevelopmentSample, tmp_path: Path,
) -> None:
    """Returning to the fit or a 2D run must clear incompatible redshift and axis choices."""
    widgets = pytest.importorskip("ipywidgets")
    for dim in (3, 2):
        laptop.train_umap(sample, UMAPConfig(n_components=dim, n_neighbors=3), tmp_path)
    notebook = laptop.REPOSITORY / "notebooks" / "analysis" / "experiments.ipynb"
    cells = json.loads(notebook.read_bytes())["cells"]
    code = next(cell["source"] for cell in cells if cell["id"] == "explore")
    draws = []
    namespace = dict(
        widgets=widgets, Projection=experiments.Projection,
        embeddings=laptop.open_umaps(tmp_path),
        plot_umap=lambda positions, **options: draws.append(options),
        display=lambda item: None,
    )
    exec("".join(code), namespace)
    run, population, plane, colour, _ = namespace["explorer"].children
    assert draws[-1] == dict(population="fit", colour="density", axes=(0, 1))
    population.value = "validation"
    colour.value = "z_true"
    plane.value = (1, 2)
    assert draws[-1] == dict(population="validation", colour="z_true", axes=(1, 2))
    run.index = 1
    assert draws[-1] == dict(population="validation", colour="z_true", axes=(0, 1))
    population.value = "fit"
    assert draws[-1] == dict(population="fit", colour="density", axes=(0, 1))
