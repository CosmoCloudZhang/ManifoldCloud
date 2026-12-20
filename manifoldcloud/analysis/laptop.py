"""Train one Diffsky UMAP at a time and reopen the saved coordinates in Jupyter."""

import hashlib
import json
from pathlib import Path

import numpy as np

from manifoldcloud.analysis.development import DevelopmentSample, load_development
from manifoldcloud.analysis.experiments import Projection, _fingerprint, project
from manifoldcloud.analysis.maps import UMAPConfig
from manifoldcloud.analysis.records import save_arrays
from manifoldcloud.core.config import REPOSITORY

FIT_SIZE = 300_000
CALIBRATION_SIZE = 277_112
VALIDATION_SIZE = 50_000


def _check_block(block: int) -> None:
    """Keep the notebook and training script on the three tested draws."""
    if type(block) is not int or block not in (0, 1, 2):
        raise ValueError("Choose training block 0, 1 or 2.")


def laptop_directory(block: int = 0) -> Path:
    """Return a separate private folder for each disjoint training block."""
    _check_block(block)
    return REPOSITORY / "scratch" / "notebook" / "umap" / f"block-{block}"


def load_laptop_sample(path: str | Path, block: int = 0) -> DevelopmentSample:
    """Read one 300k fit with fixed calibration and validation IDs across blocks."""
    _check_block(block)
    return load_development(
        path, fit_size=FIT_SIZE, fit_offset=block * FIT_SIZE,
        calibration_size=CALIBRATION_SIZE, validation_size=VALIDATION_SIZE,
        features="all", standardize=True,
    )


def _sample_key(sample: DevelopmentSample) -> str:
    """Include the two labelled arrays in the shared sample's identity only."""
    features = {"features": sample.feature_names, "standardize": sample.standardize}
    digest = hashlib.sha256(_fingerprint(sample, features).encode())
    for z in (sample.calibration_z, sample.validation_z):
        digest.update(np.ascontiguousarray(z))
    return digest.hexdigest()


def train_umap(
    sample: DevelopmentSample, config: UMAPConfig, directory: str | Path
) -> Projection:
    """Explicitly request a fit or exact cache hit and keep the sample once per folder.

    The shared sample is private and includes calibration and validation redshifts.
    The separate UMAP position files contain no redshifts or executable objects.
    """
    if not isinstance(config, UMAPConfig) or config.n_components not in (2, 3):
        raise ValueError("Choose a 2D or 3D UMAP.")
    folder = Path(directory)
    path = folder / "sample.npz"
    key = _sample_key(sample)
    if path.exists():
        with np.load(path, allow_pickle=False) as archive:
            if str(archive["sample_key"]) != key:
                raise ValueError("Choose a separate folder for a different sample.")
    else:
        if any(folder.glob("umap-*.npz")):
            raise ValueError("The original shared sample is missing.")
        project(sample, None)  # Check disjoint membership before publishing any rows.
        save_arrays(path, sample_key=np.array(key), **vars(sample))
    return project(sample, config, cache=folder)


def _read_sample(path: Path) -> DevelopmentSample:
    """Restore and check the sample without reopening the survey catalogue."""
    with np.load(path, allow_pickle=False) as archive:
        arrays = dict(archive)
    key = str(arrays.pop("sample_key"))
    names = tuple(arrays.pop("feature_names").tolist())
    standardize = bool(arrays.pop("standardize").item())
    for values in arrays.values():
        values.setflags(write=False)
    sample = DevelopmentSample(feature_names=names, standardize=standardize, **arrays)
    if key != _sample_key(sample):
        raise ValueError("The shared sample contents have changed.")
    project(sample, None)
    return sample


def _read_umap(path: Path, sample: DevelopmentSample) -> Projection:
    """Check a saved embedding against its original settings and ordered sample."""
    with np.load(path, allow_pickle=False) as archive:
        metadata = json.loads(str(archive["metadata"]))
        settings = metadata["settings"]
        inputs = {k: v for k, v in settings.items() if k not in ("key", "resolved")}
        key = _fingerprint(sample, inputs)
        if (
            settings["method"] != "umap" or settings["key"] != key
            or path.name != f"umap-{key}.npz"
            or settings["features"] != list(sample.feature_names)
            or settings["standardize"] != sample.standardize
        ):
            raise ValueError(f"{path.name} does not match the saved sample or settings.")
        dim = settings["config"]["n_components"]
        if dim not in (2, 3):
            raise ValueError("Expected 2D or 3D UMAP coordinates.")
        arrays = {}
        for role in ("fit", "calibration", "validation"):
            name = "fit_coordinates" if role == "fit" else role
            x = archive[name]
            if x.shape != (len(getattr(sample, f"{role}_id")), dim) or not np.isfinite(x).all():
                raise ValueError(f"Invalid {role} coordinates in {path.name}.")
            x.setflags(write=False)
            arrays[name] = x
    return Projection(sample, cached=True, **arrays, **metadata)


def umap_label(projection: Projection) -> str:
    """Identify a map in the notebook menu, including runs with different seeds."""
    c = projection.settings["config"]
    return (
        f"{c['n_components']}D · {c['n_neighbors']} neighbours · "
        f"min_dist {c['min_dist']} · {c['metric']} · seed {c['random_state']} · "
        f"{projection.settings['key'][:10]}"
    )


def open_umaps(directory: str | Path) -> dict[str, Projection]:
    """Open saved 3D and 2D maps with shared arrays, without fitting or importing UMAP.

    An empty folder returns an empty dictionary. Historical fits remain readable
    after package upgrades. Training uses the current code and version fingerprints.
    """
    folder = Path(directory)
    paths = sorted(folder.glob("umap-*.npz"))
    if not paths:
        return {}
    sample = _read_sample(folder / "sample.npz")
    projections = [_read_umap(path, sample) for path in paths]
    projections.sort(key=lambda p: -p.validation.shape[1])
    return {umap_label(p): p for p in projections}
