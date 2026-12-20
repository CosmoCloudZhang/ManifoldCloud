"""Fit once and compare many Diffsky calibration rules in a notebook."""

import hashlib
import json
import time
from dataclasses import asdict, dataclass
from importlib.metadata import version
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from numpy.typing import NDArray
from scipy.spatial import cKDTree

from manifoldcloud.analysis import maps
from manifoldcloud.analysis.calibration import predicted_cdf
from manifoldcloud.analysis.development import DevelopmentSample
from manifoldcloud.analysis.maps import SOMConfig, TSNEConfig, UMAPConfig, fit_map
from manifoldcloud.analysis.metrics import _EDGES, _cell_cumulative, cdf_gaps, evaluate
from manifoldcloud.analysis.records import partition, save_arrays
from manifoldcloud.core.provenance import sha256

type MapConfig = SOMConfig | UMAPConfig | TSNEConfig
_METHOD = {SOMConfig: "somoclu", TSNEConfig: "opentsne", UMAPConfig: "umap"}
_PACKAGE = {"somoclu": "somoclu", "opentsne": "openTSNE", "umap": "umap-learn"}


@dataclass(frozen=True)
class Projection:
    """Hold the same calibration and validation positions for every downstream comparison.

    SOM positions are native integer cell labels. Continuous embeddings retain all their dimensions. UMAP also keeps the learned coordinates in fit ID order, separate from the two out-of-sample transforms. The direct control retains the original features. Cached timings describe the original run.
    """

    sample: DevelopmentSample
    calibration: NDArray
    validation: NDArray
    settings: dict[str, Any]
    fit_seconds: float
    placement_seconds: float
    cached: bool = False
    codebook: NDArray[np.float32] | None = None
    fit_coordinates: NDArray[np.float32] | None = None


@dataclass(frozen=True)
class Trial:
    """Keep a prediction's settings, diagnostics and per-galaxy losses together."""

    projection: Projection
    summary: dict[str, Any]
    losses: NDArray[np.float64] | None
    support: NDArray[np.int64]
    reference_labels: NDArray[np.int64] | None = None
    target_labels: NDArray[np.int64] | None = None


def _fingerprint(sample: DevelopmentSample, settings: dict) -> str:
    """Identify ordered photometry and placement settings without using either set of labels."""
    digest = hashlib.sha256(json.dumps(settings, sort_keys=True).encode())
    for array in (
        sample.fit_id, sample.calibration_id, sample.validation_id,
        sample.fit_x, sample.calibration_x, sample.validation_x, sample.mean, sample.std,
    ):
        digest.update(str((array.shape, array.dtype)).encode())
        digest.update(np.ascontiguousarray(array))
    return digest.hexdigest()


def project(
    sample: DevelopmentSample,
    config: MapConfig | None,
    *,
    batch_size: int = 50_000,
    cache: str | Path | None = None,
) -> Projection:
    """Fit on unlabelled photometry and place both labelled samples separately.

    Arguments
    ---------
    sample : DevelopmentSample
        Three disjoint samples in the same feature space.
    config : SOMConfig, UMAPConfig, TSNEConfig or None
        None selects the direct feature control without fitting a map.
    batch_size : int
        Fixed number of real rows per transform, apart from the last partial call.
    cache : str or pathlib.Path or None
        Optional private directory for reusable positions. Only arrays and JSON are loaded.

    Returns
    -------
    Projection
        Calibration and holdout positions, settings and original timings.

    Notes
    -----
    For reusable model states instead of positions, use maps.fit_map and maps.save_map. Keep the scaler and ordered feature names with the model.
    """
    if type(batch_size) is not int or batch_size < 1:
        raise ValueError("batch_size must be a positive integer.")
    if config is not None and type(config) not in _METHOD:
        raise TypeError("Expected a SOMConfig, UMAPConfig, TSNEConfig or None.")
    for ids, x in (
        (sample.fit_id, sample.fit_x),
        (sample.calibration_id, sample.calibration_x),
        (sample.validation_id, sample.validation_x),
    ):
        if ids.ndim != 1 or not ids.size or x.shape != (len(ids), len(sample.feature_names)):
            raise ValueError("Check feature names and the correspondence of IDs to rows.")
    ids = np.concatenate((sample.fit_id, sample.calibration_id, sample.validation_id))
    if len(np.unique(ids)) != len(ids):
        raise ValueError("Use unique IDs and disjoint samples without overlap.")
    for z, keys in (
        (sample.calibration_z, sample.calibration_id),
        (sample.validation_z, sample.validation_id),
    ):
        if z.shape != keys.shape or not np.all((z >= 0) & (z <= 3)):
            raise ValueError("Supply one finite redshift in [0, 3] per labelled row.")
    method = "direct" if config is None else _METHOD[type(config)]
    settings = {
        "method": method,
        "features": list(sample.feature_names),
        "standardize": sample.standardize,
        "fit_rows": len(sample.fit_x),
        "batch_size": batch_size,
        "config": {} if config is None else asdict(config),
    }
    if config is None:
        return Projection(sample, sample.calibration_x, sample.validation_x, settings, 0, 0)

    settings["versions"] = {
        name: version(name)
        for name in (_PACKAGE[method], "numpy", "scipy", "scikit-learn", "numba", "pynndescent")
    }
    settings["source"] = [sha256(__file__), sha256(maps.__file__)]
    path = None
    if cache is not None:
        key = _fingerprint(sample, settings)
        settings["key"] = key
        path = Path(cache) / f"{method}-{key}.npz"
        if path.is_file():
            with np.load(path, allow_pickle=False) as archive:
                metadata = json.loads(str(archive["metadata"]))
                if metadata["settings"]["key"] != key:
                    raise ValueError("The projection cache belongs to another configuration.")
                calibration, validation = archive["calibration"], archive["validation"]
                for values, ids in (
                    (calibration, sample.calibration_id), (validation, sample.validation_id)
                ):
                    shape = (len(ids),) if isinstance(config, SOMConfig) else (
                        len(ids), config.n_components
                    )
                    if values.shape != shape or not np.isfinite(values).all():
                        raise ValueError("The projection cache has invalid coordinates.")
                    if isinstance(config, SOMConfig) and (
                        values.dtype.kind not in "iu" or values.min() < 0
                        or values.max() >= config.side**2
                    ):
                        raise ValueError("Invalid SOM labels in the projection cache.")
                codebook = None
                if isinstance(config, SOMConfig):
                    codebook = archive["codebook"]
                    if codebook.shape != (config.side**2, len(sample.feature_names)) or (
                        codebook.dtype != np.float32 or not np.isfinite(codebook).all()
                    ):
                        raise ValueError("Invalid SOM prototypes in the projection cache.")
                fit_coordinates = None
                if isinstance(config, UMAPConfig):
                    fit_coordinates = archive["fit_coordinates"]
                    if fit_coordinates.shape != (len(sample.fit_id), config.n_components) or (
                        not np.isfinite(fit_coordinates).all()
                    ):
                        raise ValueError("Invalid UMAP fit coordinates in the projection cache.")
                return Projection(
                    sample, calibration, validation, cached=True, codebook=codebook,
                    fit_coordinates=fit_coordinates, **metadata,
                )

    start = time.perf_counter()
    model = fit_map(method, sample.fit_x, config=config)
    fit_seconds = time.perf_counter() - start
    settings["resolved"] = model.settings
    # The optimiser's coordinates differ from re-projecting training rows.
    fit_coordinates = None
    if isinstance(config, UMAPConfig):
        fit_coordinates = model.model.embedding_.copy()

    def place(x: NDArray) -> NDArray:
        """Keep input order and preserve the last partial batch."""
        return np.concatenate([
            model.transform(x[i:i + batch_size]) for i in range(0, len(x), batch_size)
        ])

    start = time.perf_counter()
    calibration = place(sample.calibration_x)
    validation = place(sample.validation_x)
    metadata = dict(
        settings=settings, fit_seconds=fit_seconds,
        placement_seconds=time.perf_counter() - start,
    )
    codebook = model.model if isinstance(config, SOMConfig) else None
    extra = {}
    if codebook is not None:
        extra["codebook"] = codebook
    if fit_coordinates is not None:
        extra["fit_coordinates"] = fit_coordinates
    if path is not None:
        save_arrays(
            path, calibration=calibration, validation=validation,
            metadata=np.array(json.dumps(metadata, allow_nan=False)),
            **extra,
        )
    return Projection(sample, calibration, validation, **extra, **metadata)


def _tree_cells(
    calibration: NDArray,
    validation: NDArray,
    cells: int,
    seed: int,
    max_iter: int,
) -> tuple[NDArray, NDArray, int, float]:
    """Run Lloyd iterations with exact tree queries and one seeded draw of initial centres.

    Designed for large K in two or three dimensions. Empty centres retain their previous locations. The caller reports the actual occupancy and any missed targets. Always reassign both sets against the final centres.
    """
    x = np.asarray(calibration, dtype=np.float64)
    centres = x[np.random.default_rng(seed).choice(len(x), cells, replace=False)]
    tree = cKDTree(centres)
    labels = tree.query(x)[1]
    for iteration in range(1, max_iter + 1):
        counts = np.bincount(labels, minlength=cells)
        new = centres.copy()
        for j in range(x.shape[1]):
            total = np.bincount(labels, weights=x[:, j], minlength=cells)
            np.divide(total, counts, out=new[:, j], where=counts > 0)
        centres = new
        tree = cKDTree(centres)
        updated = tree.query(x)[1]
        changed = float(np.mean(updated != labels))
        labels = updated
        if changed == 0:
            break
    return labels, tree.query(validation)[1], iteration, changed


def _se(values: NDArray) -> float | None:
    """Return one conditional standard error or None for a single galaxy."""
    if len(values) < 2:
        return None
    return float(np.std(values, ddof=1) / np.sqrt(len(values)))


def _losses(probabilities: NDArray, truth: NDArray) -> NDArray:
    """Average squared CDF errors within each validation galaxy."""
    return np.square(probabilities - (truth[:, None] <= _EDGES[1:-1])).mean(axis=1)


def score_cells(
    projection: Projection,
    cells: int | None = None,
    *,
    algorithm: str = "lloyd",
    seed: int = 42,
    max_iter: int = 30,
) -> Trial:
    """Calibrate native SOM units or partition a saved representation.

    Arguments
    ---------
    projection : Projection
        Fixed positions from project.
    cells : int or None
        Omit for a SOM. For other methods the default is 1,024.
    algorithm : str
        "lloyd" uses the original three-start k-means++ baseline. "tree" runs one fast random-start k-means screen on a continuous map.
    seed : int
        Seed for tree initialisation. The original baseline always uses 42.
    max_iter : int
        Maximum tree Lloyd iterations. The original baseline uses scikit-learn defaults.

    Returns
    -------
    Trial
        Original population metrics, support for each target, and conditional losses if every target has support.
    """
    start = time.perf_counter()
    sample = projection.sample
    method = projection.settings["method"]
    options: dict[str, Any] = {}
    if algorithm not in ("lloyd", "tree"):
        raise ValueError("Choose lloyd or tree.")
    if method == "somoclu":
        if cells is not None or algorithm != "lloyd" or seed != 42 or max_iter != 30:
            raise ValueError("Change the SOM side length before fitting. Omit cells and algorithm.")
        cells = projection.settings["config"]["side"] ** 2
        ref, target = projection.calibration, projection.validation
        algorithm = "native"
    else:
        cells = 1024 if cells is None else cells
        if type(cells) is not int or not 1 <= cells <= len(projection.calibration):
            raise ValueError("Choose a positive cell count up to the calibration size.")
        if algorithm == "tree":
            if type(max_iter) is not int or max_iter <= 0:
                raise ValueError("max_iter must be a positive integer.")
            if type(seed) is not int or seed < 0:
                raise ValueError("seed must be a nonnegative integer.")
            ref, target, steps, changed = _tree_cells(
                projection.calibration, projection.validation, cells, seed, max_iter
            )
            options.update(
                iterations=steps, max_iter=max_iter, partition_seed=seed,
                last_changed_fraction=changed,
            )
        else:
            if seed != 42 or max_iter != 30:
                raise ValueError("Custom partition seed and iteration limit require tree.")
            model = partition(projection.calibration, cells)
            ref = model.labels_
            target = model.predict(projection.validation.astype(np.float64))
            options.update(iterations=int(model.n_iter_), partition_seed=42)
    summary, arrays = evaluate(
        ref, sample.calibration_z, target, cells, sample.validation_z
    )
    support = arrays["reference_counts"][target]
    losses = None
    if not summary["uncovered"]:
        counts = _cell_cumulative(ref.astype(np.int64), sample.calibration_z, cells)
        losses = _losses(counts[target] / support[:, None], sample.validation_z)
        if not np.isclose(losses.mean(), summary["grid_score"], rtol=0, atol=1e-12):
            raise ArithmeticError("Per-galaxy losses disagree with the population of scores.")
    summary.update(
        method=method, rule=algorithm, grid_se=None if losses is None else _se(losses),
        median_support=float(np.median(support)), scoring_seconds=time.perf_counter() - start,
        **options,
    )
    return Trial(projection, summary, losses, support, ref, target)


def score_neighbours(projection: Projection, k: int = 35) -> Trial:
    """Use the unweighted empirical CDF of k labelled neighbours per target.

    Resolve ties at the cutoff by the calibration galaxy ID. Native SOM labels have no Euclidean distance, so they cannot be passed to this function.
    """
    if projection.settings["method"] == "somoclu":
        raise ValueError("Score a SOM using its native cells.")
    sample = projection.sample
    if type(k) is not int or not 1 <= k <= len(sample.calibration_id):
        raise ValueError("Choose k between one and the calibration size.")
    start = time.perf_counter()
    x = np.asarray(projection.calibration, dtype=np.float64)
    tree = cKDTree(x)
    truth, z = sample.validation_z, sample.calibration_z
    losses = np.empty(len(truth))
    totals = np.zeros(len(z), dtype=np.int64)
    # Bound the neighbourhood matrix even at large k.
    chunk = max(1, min(4096, 250_000 // k))
    for i in range(0, len(truth), chunk):
        rows = slice(i, i + chunk)
        y = np.asarray(projection.validation[rows], dtype=np.float64)
        distances, indices = tree.query(y, k=k + 1)
        nearest = indices[:, :k].copy()
        for j in np.flatnonzero(distances[:, k - 1] == distances[:, k]):
            squared = np.square(x - y[j]).sum(axis=1)
            nearest[j] = np.lexsort((sample.calibration_id, squared))[:k]
        np.add.at(totals, nearest, 1)
        values = z[nearest]
        cdf = np.column_stack([(values <= edge).mean(axis=1) for edge in _EDGES[1:-1]])
        losses[rows] = _losses(cdf, truth[rows])
    weights = totals / (k * len(truth))
    steps, cdf = predicted_cdf(z, weights)
    unique, counts = np.unique(truth, return_counts=True)
    maximum, area = cdf_gaps(steps, cdf, unique, counts.cumsum() / len(truth))
    mean = float(weights @ z)
    summary = dict(
        method=projection.settings["method"], rule="knn", k=k,
        grid_score=float(losses.mean()), grid_se=_se(losses), uncovered=0.0,
        median_support=k, singleton_mass=float(k == 1), predicted_mean=mean,
        signed_bias=mean - float(truth.mean()), max_cdf_gap=maximum,
        integrated_cdf_gap=area, scoring_seconds=time.perf_counter() - start,
    )
    return Trial(projection, summary, losses, np.full(len(truth), k))


def compare(
    trials: dict[str, Trial],
    *,
    baseline: str | None = None,
    mask: NDArray[np.bool_] | None = None,
) -> pd.DataFrame:
    """Compare losses on matched validation galaxies against a named baseline.

    A mask restricts the conditional comparisons and support statistics. Cells missing support have no full score. The uncertainty describes holdout variation conditional on the fitted maps and calibration.
    """
    if not trials:
        raise ValueError("Supply at least one named trial.")
    reference = trials[next(iter(trials)) if baseline is None else baseline]
    sample = reference.projection.sample
    if mask is None:
        mask = np.ones(len(sample.validation_id), dtype=bool)
    if mask.shape != sample.validation_id.shape or mask.dtype != bool or not mask.any():
        raise ValueError("Use a nonempty boolean mask aligned to the validation sample.")
    rows = []
    for name, trial in trials.items():
        placement = trial.projection
        other = placement.sample
        for key in ("validation_id", "validation_z", "calibration_id", "calibration_z"):
            if not np.array_equal(getattr(sample, key), getattr(other, key)):
                raise ValueError(f"Unpaired {key} for {name}.")
        loss = None if trial.losses is None else trial.losses[mask]
        delta = None
        if loss is not None and reference.losses is not None:
            delta = loss - reference.losses[mask]
        rows.append(dict(
            trial=name, method=trial.summary["method"], fit_rows=len(other.fit_id),
            rule=trial.summary["rule"], cells=trial.summary.get("cells"),
            last_changed_fraction=trial.summary.get("last_changed_fraction"),
            k=trial.summary.get("k"), n=int(mask.sum()),
            score=None if loss is None else float(loss.mean()),
            se=None if loss is None else _se(loss),
            difference=None if delta is None else float(delta.mean()),
            paired_se=None if delta is None else _se(delta),
            uncovered=float(np.mean(trial.support[mask] == 0)),
            singleton=float(np.mean(trial.support[mask] == 1)),
            median_support=float(np.median(trial.support[mask])),
            fit_s=placement.fit_seconds, place_s=placement.placement_seconds,
            score_s=trial.summary["scoring_seconds"], cached=placement.cached,
        ))
    return pd.DataFrame(rows).set_index("trial")
