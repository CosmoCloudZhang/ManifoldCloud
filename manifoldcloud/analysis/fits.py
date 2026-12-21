"""Fit an algorithm on the training galaxies, place new galaxies and save the fit with its feature scaling."""

import pickle
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from numpy.typing import NDArray
from sklearn.cluster import KMeans

from manifoldcloud.analysis.features import apply_scaler
from manifoldcloud.analysis.maps import (
    FittedMap,
    SOMConfig,
    TSNEConfig,
    UMAPConfig,
    fit_map,
)
from manifoldcloud.analysis.split import Split
from manifoldcloud.core.provenance import atomic_path

# UMAP placements depend slightly on the batch, so every run uses the same size.
_BATCH = 50_000


@dataclass(frozen=True)
class KMeansConfig:
    """Divide the 27 scaled features into groups with k-means, from one k-means++ start."""
    
    groups: int = 1024
    random_state: int = 42


type Config = KMeansConfig | SOMConfig | UMAPConfig | TSNEConfig


@dataclass(frozen=True)
class Fit:
    """Fitted algorithm, its settings and the scaling that its features need.

    seconds is the time that the fit took.
    """
    
    config: Config
    model: KMeans | FittedMap
    mean: NDArray[np.float64]
    std: NDArray[np.float64]
    training_size: int
    seconds: float
    
    def scale(self, features: NDArray[np.float64]) -> NDArray[np.float32]:
        """Scale features from build_features with the constants of the training galaxies.

        Arguments
        ---------
        features : numpy.ndarray
            Unscaled features of any galaxies, shape (rows, 27).

        Returns
        -------
        numpy.ndarray
            Features ready for place.
        """
        return apply_scaler(features, self.mean, self.std).astype(np.float32)
    
    def place(self, scaled: NDArray[np.float32]) -> NDArray:
        """Put galaxies in the fitted algorithm without changing it.

        Arguments
        ---------
        scaled : numpy.ndarray
            Features scaled with the constants of this fit.

        Returns
        -------
        numpy.ndarray
            Group numbers for k-means and the SOM, coordinates for UMAP and t-SNE, in input order.
        """
        if isinstance(self.model, KMeans):
            return self.model.predict(scaled).astype(np.int64)
        return np.concatenate([
            self.model.transform(scaled[i:i + _BATCH])
            for i in range(0, len(scaled), _BATCH)
        ])


def fit_algorithm(split: Split, config: Config) -> Fit:
    """Fit one algorithm on the training galaxies.

    Arguments
    ---------
    split : Split
        Training galaxies and the scaling of their features.
    config : KMeansConfig, SOMConfig, UMAPConfig or TSNEConfig
        Algorithm and settings.

    Returns
    -------
    Fit
        Fitted algorithm, ready to place new galaxies.

    Notes
    -----
    Only a UMAPConfig with a label_weight receives redshifts, and only those of the training galaxies.
    """
    start = time.perf_counter()
    if isinstance(config, KMeansConfig):
        model = KMeans(
            config.groups, n_init=1, max_iter=100, random_state=config.random_state
        ).fit(split.training_x)
    else:
        method = {SOMConfig: "somoclu", UMAPConfig: "umap", TSNEConfig: "opentsne"}
        supervised = isinstance(config, UMAPConfig) and config.label_weight is not None
        model = fit_map(
            method[type(config)], split.training_x, config=config,
            redshifts=split.training_z if supervised else None,
        )
    seconds = time.perf_counter() - start
    size = len(split.training_x)
    return Fit(config, model, split.mean, split.std, size, seconds)


def save_fit(fit: Fit, path: str | Path) -> None:
    """Save a fit in one local file.

    Arguments
    ---------
    fit : Fit
        Result of fit_algorithm.
    path : str or pathlib.Path
        Destination. The file appears only when it is complete.
    """
    with atomic_path(path) as part, part.open("wb") as stream:
        pickle.dump(fit, stream, protocol=pickle.HIGHEST_PROTOCOL)


def load_fit(path: str | Path) -> Fit:
    """Load a fit that you saved yourself, with the same package versions.

    Arguments
    ---------
    path : str or pathlib.Path
        File written by save_fit. Loading a pickle runs code, so open only files of your own.

    Returns
    -------
    Fit
        The fit, which places galaxies exactly as before it was saved.
    """
    with Path(path).open("rb") as stream:
        return pickle.load(stream)
