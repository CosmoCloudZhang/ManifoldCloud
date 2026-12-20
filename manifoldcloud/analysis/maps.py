"""Fit a SOM, UMAP or t-SNE map on photometry and place new rows on the fixed map."""

import hashlib
import math
import pickle
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import ArrayLike, NDArray
from scipy.spatial.distance import cdist
from threadpoolctl import threadpool_limits

from manifoldcloud.analysis.features import FEATURE_NAMES
from manifoldcloud.core.provenance import atomic_path

_JOBS = 8


def _integer(name: str, value: int, minimum: int = 1) -> None:
    """Require a whole count or seed, excluding booleans."""
    if type(value) is not int or value < minimum:
        raise ValueError(f"{name} must be an integer of at least {minimum}.")


def _positive(name: str, value: float | str, *, allow_zero: bool = False) -> None:
    """Require a finite, positive numeric setting, optionally including zero."""
    if (
        isinstance(value, bool) or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value < 0 or (value == 0 and not allow_zero)
    ):
        limit = "nonnegative" if allow_zero else "positive"
        raise ValueError(f"{name} must be finite and {limit}.")


def _seed(name: str, value: int) -> None:
    """Require an integer seed in the range used by NumPy's random state."""
    _integer(name, value, 0)
    if value >= 2**32:
        raise ValueError(f"{name} must be smaller than 2**32.")


@dataclass(frozen=True)
class SOMConfig:
    """Train a square Somoclu grid with a Gaussian neighbourhood and linear cooling.

    The default starting radius is half the side length in grid units. Choose rectangular or hexagonal cells on a planar or wrapping (toroid) map.
    """
    
    side: int = 32
    epochs: int = 10
    radius0: float | None = None
    radiusN: float = 1
    gridtype: str = "rectangular"
    maptype: str = "planar"
    pca_seed: int = 42
    
    def __post_init__(self) -> None:
        """Check grid geometry and training parameters before allocating a map."""
        _integer("side", self.side, 2)
        # Linear cooling divides by the number of intervals between epochs.
        _integer("epochs", self.epochs, 2)
        if self.radius0 is not None:
            _positive("radius0", self.radius0)
        _positive("radiusN", self.radiusN)
        if self.gridtype not in ("rectangular", "hexagonal"):
            raise ValueError("gridtype must be rectangular or hexagonal.")
        if self.maptype not in ("planar", "toroid"):
            raise ValueError("maptype must be planar or toroid.")
        _seed("pca_seed", self.pca_seed)


@dataclass(frozen=True)
class UMAPConfig:
    """Set the graph neighbourhood, embedding geometry and UMAP optimisation.

    With anchor=True each transform appends the first fit row to stabilise the maximum graph weight. Only the requested rows are returned.

    With a label_weight the fit is supervised: galaxies of similar redshift are also drawn together. The weight runs from 0, which follows the photometry alone, to 1, which follows the redshifts alone.
    """
    
    n_components: int = 2
    n_neighbors: int = 30
    min_dist: float = 0.1
    metric: str = "euclidean"
    n_epochs: int = 200
    learning_rate: float = 1.0
    random_state: int = 3
    transform_seed: int = 42
    anchor: bool = False
    label_weight: float | None = None
    
    def __post_init__(self) -> None:
        """Check the layout, distance, placement and supervision options."""
        _integer("n_components", self.n_components)
        _integer("n_neighbors", self.n_neighbors, 2)
        _integer("n_epochs", self.n_epochs, 3)
        _positive("min_dist", self.min_dist, allow_zero=True)
        if self.min_dist > 1:
            raise ValueError("min_dist cannot exceed the fixed spread of 1.")
        if not isinstance(self.metric, str) or self.metric in ("", "precomputed"):
            raise ValueError("metric must name a distance on photometric features.")
        _positive("learning_rate", self.learning_rate)
        _seed("random_state", self.random_state)
        _seed("transform_seed", self.transform_seed)
        if not isinstance(self.anchor, bool):
            raise ValueError("anchor must be True or False.")
        if self.label_weight is not None and not 0 <= self.label_weight <= 1:
            raise ValueError("label_weight must lie between 0 and 1.")


@dataclass(frozen=True)
class TSNEConfig:
    """Set openTSNE fit and placement independently.

    The default solver uses FFT in two dimensions and Barnes–Hut in three. Set negative_gradient_method to 'bh' for a two-dimensional Barnes–Hut control. The fit learning rate 'auto' uses the fit count divided by each phase's exaggeration.
    """
    
    n_components: int = 2
    perplexity: float = 30
    transform_perplexity: float = 5
    n_iter: int = 500
    learning_rate: float | str = "auto"
    metric: str = "euclidean"
    early_exaggeration_iter: int = 250
    early_exaggeration: float = 12
    exaggeration: float = 1
    transform_n_iter: int = 250
    transform_learning_rate: float = 0.1
    transform_exaggeration: float = 1.5
    random_state: int = 5
    negative_gradient_method: str = "auto"
    
    def __post_init__(self) -> None:
        """Check solver compatibility and the two separate optimisation schedules."""
        _integer("n_components", self.n_components)
        if self.n_components not in (2, 3):
            raise ValueError("openTSNE n_components must be 2 or 3.")
        if self.negative_gradient_method not in ("auto", "fft", "bh"):
            raise ValueError("negative_gradient_method must be auto, fft or bh.")
        if self.n_components == 3 and self.negative_gradient_method == "fft":
            raise ValueError("FFT cannot place points in 3D. Use bh or auto.")
        if not isinstance(self.metric, str) or self.metric in ("", "precomputed"):
            raise ValueError("metric must name a distance on photometric features.")
        for name in ("perplexity", "transform_perplexity"):
            value = getattr(self, name)
            _positive(name, value)
            if value < 1:
                raise ValueError(f"{name} must be at least one.")
        _integer("early_exaggeration_iter", self.early_exaggeration_iter, 0)
        _integer("n_iter", self.n_iter)
        _integer("transform_n_iter", self.transform_n_iter)
        if self.learning_rate != "auto":
            _positive("learning_rate", self.learning_rate)
        _positive("transform_learning_rate", self.transform_learning_rate)
        _positive("early_exaggeration", self.early_exaggeration)
        _positive("exaggeration", self.exaggeration)
        _positive("transform_exaggeration", self.transform_exaggeration)
        _seed("random_state", self.random_state)


def _features(features: ArrayLike) -> NDArray[np.float32]:
    """Validate the actual float32 inputs that the map will receive.

    Arguments
    ---------
    features : numpy.typing.ArrayLike
        One row per galaxy, with five colours, one magnitude and five colours, or the complete 27 features.

    Returns
    -------
    numpy.ndarray
        Nonempty, finite matrix in contiguous row order, converted to float32.
    """
    data = np.asarray(features, dtype=np.float32, order="C")
    widths = (5, 6, len(FEATURE_NAMES))
    if data.ndim != 2 or not len(data) or data.shape[1] not in widths:
        raise ValueError(
            f"Expected a nonempty matrix with 5, 6 or {len(FEATURE_NAMES)} columns."
        )
    if not np.isfinite(data).all():
        raise ValueError("Map inputs must be finite.")
    return data


def _winners(
    data: NDArray[np.float32], codebook: NDArray[np.float32]
) -> NDArray[np.int64]:
    """Return row-major neuron numbers, taking the first neuron in a tie.

    Arguments
    ---------
    data : numpy.ndarray
        Scaled input features with one galaxy per row.
    codebook : numpy.ndarray
        SOM prototypes in the same feature space, ordered by map row and then column.

    Returns
    -------
    numpy.ndarray
        Zero-based index of the closest prototype in Euclidean distance for each galaxy.
    """
    labels = np.empty(len(data), dtype=np.int64)
    # Keep the float64 distance matrix near 16 MiB even when the map grows.
    rows = max(1, (16 * 1024**2) // (8 * len(codebook)))
    for start in range(0, len(data), rows):
        block = slice(start, start + rows)
        labels[block] = cdist(
            data[block], codebook, metric="sqeuclidean"
        ).argmin(axis=1)
    return labels


@dataclass
class FittedMap:
    """Fitted projection or native SOM codebook and the settings used to place rows."""
    
    method: str
    model: Any
    settings: dict[str, Any]
    anchor_row: NDArray[np.float32] | None = None
    
    def transform(self, features: ArrayLike) -> NDArray:
        """Return embedding coordinates for UMAP and openTSNE or one SOM label per row.

        Arguments
        ---------
        features : numpy.typing.ArrayLike
            One batch of galaxies scaled with the constants used to fit the map.

        Returns
        -------
        numpy.ndarray
            Coordinates of shape (rows, n_components) or native neuron indices of shape (rows,), in input order.

        Notes
        -----
        Send each projection batch exactly as recorded. Anchoring stabilises UMAP's graph weight scale, but approximate neighbours may still vary across batches.
        """
        data = _features(features)
        width = self.settings.get("n_features", len(FEATURE_NAMES))
        if data.shape[1] != width:
            raise ValueError(f"The fitted map needs {width} columns.")
        if self.method == "somoclu":
            return _winners(data, self.model)
        rows = len(data)
        if self.anchor_row is not None:
            data = np.vstack((data, self.anchor_row))
        with threadpool_limits(limits={"blas": 1, "openmp": self.settings["threads"]}):
            coordinates = np.asarray(
                self.model.transform(data, **self.settings["transform"])
            )
        dimensions = self.settings["fit"]["n_components"]
        if (
            coordinates.shape != (len(data), dimensions)
            or not np.isfinite(coordinates).all()
        ):
            raise ValueError(
                f"{self.method} failed to place every row in {dimensions} dimensions."
            )
        return coordinates[:rows]


def _fit_umap(
    data: NDArray[np.float32],
    config: UMAPConfig,
    redshifts: NDArray[np.float64] | None,
) -> FittedMap:
    """Fit the compatibility layout with explicit fit and placement seeds.

    Arguments
    ---------
    data : numpy.ndarray
        Scaled float32 features of the Diffsky fit sample.
    config : UMAPConfig
        Graph, layout, placement and supervision settings.
    redshifts : numpy.ndarray or None
        Redshifts of the same galaxies for a supervised fit, otherwise None.

    Returns
    -------
    FittedMap
        Fitted UMAP model, its neighbour search method and the settings used for placement.

    Notes
    -----
    The layout starts from the first principal components. UMAP's own default, the spectral start, needs a workspace of about √N × N numbers: an estimated 8 GiB for a quarter of the Diffsky gold galaxies.
    """
    if len(data) <= config.n_neighbors:
        raise ValueError(f"UMAP needs more than {config.n_neighbors} fit rows.")
    if len(data) <= config.n_components:
        raise ValueError("UMAP needs more fit rows than components.")
    if (redshifts is None) != (config.label_weight is None):
        raise ValueError("Supervised UMAP needs both redshifts and a label_weight.")
    
    from umap import UMAP
    
    fit = dict(
        n_components=config.n_components, metric=config.metric,
        n_neighbors=config.n_neighbors, min_dist=config.min_dist, spread=1.0,
        n_epochs=config.n_epochs, learning_rate=config.learning_rate,
        compatibility_layout=True, n_jobs=1, init="pca",
        random_state=config.random_state, transform_seed=config.transform_seed,
    )
    if config.label_weight is not None:
        fit.update(target_metric="l2", target_weight=config.label_weight)
    with threadpool_limits(limits=1):
        model = UMAP(**fit).fit(data, y=redshifts)
    if not np.isfinite(model.embedding_).all():
        raise ValueError("UMAP produced non-finite fit coordinates.")
    index = getattr(model, "_knn_search_index", None)
    anchor = data[:1].copy() if config.anchor else None
    return FittedMap("umap", model, {
        "fit": fit, "transform": {}, "threads": 1, "backend": "compatibility",
        "neighbors": type(index).__name__ if index is not None else "exact",
        "anchor": config.anchor, "anchor_index": 0 if config.anchor else None,
        "anchor_sha256": hashlib.sha256(anchor).hexdigest() if anchor is not None else None,
        "transform_epochs": config.n_epochs // 3,
        "transform_learning_rate": config.learning_rate / 4,
    }, anchor)


def _fit_opentsne(data: NDArray[np.float32], config: TSNEConfig) -> FittedMap:
    """Freeze the coordinate frame before any calibration or query placement.

    Arguments
    ---------
    data : numpy.ndarray
        Scaled float32 features of the Diffsky fit sample.
    config : TSNEConfig
        Optimisation and placement settings, including the negative gradient solver.

    Returns
    -------
    FittedMap
        Centred openTSNE embedding with a search index and an interpolation grid for FFT only.
    """
    k = int(3 * config.perplexity)
    if len(data) <= k:
        raise ValueError(f"openTSNE needs more than {k} fit rows for this perplexity.")
    placement_k = int(3 * config.transform_perplexity)
    if placement_k > len(data):
        raise ValueError("Too few fit rows for transform_perplexity.")
    
    from openTSNE import TSNE
    from openTSNE.nearest_neighbors import Annoy
    
    solver = config.negative_gradient_method
    if solver == "auto":
        solver = "fft" if config.n_components == 2 else "bh"
    fit = dict(
        n_components=config.n_components, metric=config.metric,
        perplexity=config.perplexity, initialization="pca",
        early_exaggeration_iter=config.early_exaggeration_iter,
        early_exaggeration=config.early_exaggeration, n_iter=config.n_iter,
        exaggeration=config.exaggeration, learning_rate=config.learning_rate,
        negative_gradient_method=solver, n_jobs=_JOBS, random_state=config.random_state,
    )
    # Keep the seeded Annoy tree construction serial even with a threaded FFT.
    neighbors = dict(
        k=k, metric=fit["metric"], n_jobs=1,
        random_state=fit["random_state"], knn_kwargs={"n_trees": 50},
    )
    transform = dict(
        perplexity=config.transform_perplexity, initialization="median", k=25,
        n_iter=config.transform_n_iter, learning_rate=config.transform_learning_rate,
        exaggeration=config.transform_exaggeration, early_exaggeration_iter=0,
    )
    with threadpool_limits(limits={"blas": 1, "openmp": _JOBS}):
        model = TSNE(neighbors=Annoy(data, **neighbors), **fit).fit(data)
        if not np.isfinite(model).all():
            raise ValueError("openTSNE produced non-finite fit coordinates.")
        # Transform recentres the embedding in place. Remove the shift up front and settle roundoff before the first placement.
        origin = (model.max(axis=0) + model.min(axis=0)) / 2
        model -= origin
        if solver == "fft":
            model.prepare_interpolation_grid()
        else:
            model -= (model.max(axis=0) + model.min(axis=0)) / 2
        if np.any(model.max(axis=0) + model.min(axis=0)):
            raise ValueError("openTSNE placement origin is unstable.")
    rates = [config.learning_rate] * 2
    if config.learning_rate == "auto":
        rates = [len(data) / config.early_exaggeration, len(data) / config.exaggeration]
    return FittedMap("opentsne", model, {
        "fit": fit, "transform": transform, "threads": _JOBS,
        "backend": model.gradient_descent_params["negative_gradient_method"],
        "neighbors": type(model.affinities.knn_index).__name__,
        "neighbor_settings": neighbors, "origin_subtracted": origin.tolist(),
        "fit_learning_rates": rates,
        "median_neighbors": min(transform["k"], placement_k),
    })


def _fit_somoclu(data: NDArray[np.float32], config: SOMConfig) -> FittedMap:
    """Train a square SOM and retain its native prototype vectors for assignment.

    Arguments
    ---------
    data : numpy.ndarray
        Scaled float32 features of the Diffsky fit sample.
    config : SOMConfig
        Topology, radius schedule, epochs and initialisation seed.

    Returns
    -------
    FittedMap
        One prototype per neuron in row-major order, with the training and assignment settings.
    """
    if len(data) < 2:
        raise ValueError("Somoclu needs at least two fit rows for PCA.")
    
    from somoclu import Somoclu
    
    fit = dict(
        n_columns=config.side, n_rows=config.side, maptype=config.maptype,
        gridtype=config.gridtype, std_coeff=0.5,
        initialization="pca", neighborhood="gaussian", compactsupport=False,
        vect_distance="euclidean", kerneltype=0,
    )
    train = dict(
        epochs=config.epochs, radius0=config.radius0 or config.side / 2,
        radiusN=config.radiusN, radiuscooling="linear",
        scale0=0.1, scaleN=0.01, scalecooling="linear",
    )
    # Somoclu's randomized PCA uses NumPy's legacy random state. Restore it after this serial fit so the caller's sampling remains independent.
    seed = config.pca_seed
    model = Somoclu(**fit)
    state = np.random.get_state()
    try:
        np.random.seed(seed)
        with threadpool_limits(limits={"blas": 1, "openmp": _JOBS}):
            model.train(data, **train)
    finally:
        np.random.set_state(state)
    codebook = model.codebook.reshape(config.side**2, data.shape[1]).copy()
    if not np.isfinite(codebook).all():
        raise ValueError("Somoclu produced non-finite prototypes.")
    return FittedMap("somoclu", codebook, {
        "fit": fit, "train": train, "pca_seed": seed, "threads": _JOBS,
        "backend": "cpu", "transform": {"metric": "euclidean", "order": "row-major"},
    })


def fit_map(
    method: str,
    features: ArrayLike,
    *,
    config: SOMConfig | UMAPConfig | TSNEConfig | None = None,
    redshifts: NDArray[np.float64] | None = None,
) -> FittedMap:
    """Fit a map on the supplied photometry, using the default settings of its method if none are given.

    Arguments
    ---------
    method : str
        One of umap, opentsne or somoclu.
    features : numpy.typing.ArrayLike
        Photometry of the selected Diffsky fit sample, with 5, 6 or 27 columns.
    config : SOMConfig, UMAPConfig, TSNEConfig or None, default None
        Settings for the selected method. Use the same feature order and preprocessing at placement.
    redshifts : numpy.ndarray or None, default None
        Redshifts of the fit sample, for a UMAPConfig with a label_weight only.

    Returns
    -------
    FittedMap
        Fitted projection or native SOM prototypes, together with the recorded settings.

    Raises
    ------
    ValueError
        The method is unknown, the features are invalid or the sample is too small for the method.
    """
    data = _features(features)
    if method != "umap" and redshifts is not None:
        raise ValueError("Only UMAP can learn from redshifts.")
    if method == "umap":
        if config is not None and not isinstance(config, UMAPConfig):
            raise ValueError("umap requires UMAPConfig.")
        fitted = _fit_umap(data, config or UMAPConfig(), redshifts)
    elif method == "opentsne":
        if config is not None and not isinstance(config, TSNEConfig):
            raise ValueError("opentsne requires TSNEConfig.")
        fitted = _fit_opentsne(data, config or TSNEConfig())
    elif method == "somoclu":
        if config is not None and not isinstance(config, SOMConfig):
            raise ValueError("somoclu requires SOMConfig.")
        fitted = _fit_somoclu(data, config or SOMConfig())
    else:
        raise ValueError(f"Unknown map method {method!r}.")
    fitted.settings.update(
        method=method, fit_rows=len(data), n_features=data.shape[1],
        dtype="float32", blas_threads=1,
    )
    return fitted


def save_map(model: FittedMap, path: str | Path) -> None:
    """Atomically save a fitted map and its search index in one local file.

    Arguments
    ---------
    model : FittedMap
        Projection or SOM codebook and the settings needed to place new rows.
    path : str or pathlib.Path
        Destination for the local pickle.
    """
    with atomic_path(path) as part, part.open("wb") as stream:
        pickle.dump(model, stream, protocol=pickle.HIGHEST_PROTOCOL)


def load_map(path: str | Path) -> FittedMap:
    """Restore a trusted local pickle in the same software environment.

    Arguments
    ---------
    path : str or pathlib.Path
        Path to a trusted map saved with save_map.

    Returns
    -------
    FittedMap
        Restored map and settings for replaying the recorded projection batches.
    """
    with Path(path).open("rb") as stream:
        model = pickle.load(stream)
    if not isinstance(model, FittedMap):
        raise ValueError("The saved object is not a fitted map.")
    return model
