"""Run one algorithm with one set of settings on Diffsky and record the result in a trial sheet.

Every algorithm follows the same steps. It is fitted on the training galaxies and puts each validation galaxy in a group. The groups are scored by five-fold cross-prediction inside the validation part.
"""

import argparse
import csv
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
from numpy.typing import NDArray
from sklearn.cluster import KMeans

from manifoldcloud.analysis.experiments import _tree_cells
from manifoldcloud.analysis.maps import SOMConfig, TSNEConfig, UMAPConfig, fit_map
from manifoldcloud.analysis.scoring import Prediction, cross_predict, score
from manifoldcloud.analysis.split import Split, load_split
from manifoldcloud.core.config import REPOSITORY, resolve_data_root

GROUP_COUNTS = (1024, 2048, 4096, 8192, 16384)
TRIAL_SHEET = REPOSITORY / "scratch" / "trials" / "trial_sheet.csv"
_BATCH = 50_000
_METRICS = {
    "bias_median": "median bias",
    "bias_mean": "mean bias",
    "sigma_nmad": "sigma_NMAD",
    "outliers": "outliers",
    "crps": "CRPS",
    "cde_loss": "CDE loss",
    "pit_distance": "PIT distance",
    "inside_68": "inside 68%",
    "nz_mean": "n(z) mean difference",
    "nz_gap": "n(z) gap",
    "labels": "labels per galaxy",
}


@dataclass(frozen=True)
class KMeansConfig:
    """Divide the 27 scaled features into groups with k-means, from one k-means++ start."""
    
    groups: int = 1024
    random_state: int = 42


type Config = KMeansConfig | SOMConfig | UMAPConfig | TSNEConfig


@dataclass(frozen=True)
class Trial:
    """Result of one configuration.

    table holds the metrics of each group count. groups and prediction belong to the group count with the lowest CRPS. positions holds the coordinates of the validation galaxies for UMAP and t-SNE, and repeats the group numbers for k-means and the SOM. seconds is the time of the fit and the placement.
    """
    
    config: Config
    training_size: int
    table: pd.DataFrame
    positions: NDArray
    groups: NDArray[np.int64]
    prediction: Prediction
    seconds: float
    
    @property
    def best(self) -> pd.Series:
        """Metrics at the group count with the lowest CRPS."""
        return self.table.loc[self.table["crps"].idxmin()]


def describe(config: Config) -> tuple[str, str, int]:
    """Name the algorithm, its settings and its seed as they appear in the trial sheet.

    Arguments
    ---------
    config : KMeansConfig, SOMConfig, UMAPConfig or TSNEConfig
        Settings of one trial.

    Returns
    -------
    tuple[str, str, int]
        Algorithm, configuration and seed of the fit.
    """
    if isinstance(config, KMeansConfig):
        return "k-means", "27 features", config.random_state
    if isinstance(config, SOMConfig):
        settings = f"{config.side} x {config.side}, {config.epochs} epochs"
        return "SOM", settings, config.pca_seed
    if isinstance(config, TSNEConfig):
        name, settings = "t-SNE", f"perplexity {config.perplexity:g}"
    else:
        name = "UMAP"
        settings = f"neighbours {config.n_neighbors}, min_dist {config.min_dist:g}"
        if config.label_weight is not None:
            name = "Supervised UMAP"
            settings += f", weight {config.label_weight:g}"
    return f"{name} {config.n_components}D", settings, config.random_state


def _place(split: Split, config: Config) -> NDArray:
    """Fit on the training galaxies and return the group or coordinates of each validation galaxy.

    Arguments
    ---------
    split : Split
        Training and validation galaxies.
    config : KMeansConfig, SOMConfig, UMAPConfig or TSNEConfig
        Algorithm and settings.

    Returns
    -------
    numpy.ndarray
        Group numbers for k-means and the SOM, coordinates for UMAP and t-SNE, in validation order.

    Notes
    -----
    Only a UMAPConfig with a label_weight receives redshifts, and only those of the training galaxies.
    """
    if isinstance(config, KMeansConfig):
        model = KMeans(
            config.groups, n_init=1, max_iter=100, random_state=config.random_state
        ).fit(split.training_x)
        return model.predict(split.validation_x).astype(np.int64)
    method = {SOMConfig: "somoclu", UMAPConfig: "umap", TSNEConfig: "opentsne"}
    supervised = isinstance(config, UMAPConfig) and config.label_weight is not None
    fitted = fit_map(
        method[type(config)], split.training_x, config=config,
        redshifts=split.training_z if supervised else None,
    )
    x = split.validation_x
    return np.concatenate(
        [fitted.transform(x[i:i + _BATCH]) for i in range(0, len(x), _BATCH)]
    )


def run_trial(
    split: Split, config: Config, group_counts: Sequence[int] = GROUP_COUNTS
) -> Trial:
    """Fit one configuration, group the validation galaxies and score the groups.

    Arguments
    ---------
    split : Split
        Training and validation galaxies from load_split.
    config : KMeansConfig, SOMConfig, UMAPConfig or TSNEConfig
        Algorithm and settings.
    group_counts : Sequence[int], default GROUP_COUNTS
        Numbers of groups to try on the coordinates of UMAP or t-SNE. k-means and the SOM set their own.

    Returns
    -------
    Trial
        Metrics of every group count, with the groups and predictions of the best one.

    Notes
    -----
    The groups of a UMAP or t-SNE are k-means cells on the coordinates of the validation galaxies. Redshifts play no part in forming them.
    """
    start = time.perf_counter()
    positions = _place(split, config)
    seconds = time.perf_counter() - start
    if positions.ndim == 1:
        own = config.groups if isinstance(config, KMeansConfig) else config.side**2
        groupings = {own: positions}
    else:
        groupings = {
            count: _tree_cells(positions, positions, count, 42, 30)[0]
            for count in group_counts
        }
    rows, best = [], None
    for count, groups in groupings.items():
        prediction = cross_predict(groups, split.validation_z, split.fold)
        metrics = score(prediction, split.validation_z)
        rows.append({"groups": count, **metrics})
        if best is None or metrics["crps"] < best[0]:
            best = metrics["crps"], groups, prediction
    return Trial(
        config, len(split.training_x), pd.DataFrame(rows), positions, *best[1:], seconds
    )


def record(
    trial: Trial,
    path: str | Path = TRIAL_SHEET,
    *,
    expected: str = "",
    learned: str = "",
) -> None:
    """Add one row to the trial sheet, for the group count with the lowest CRPS.

    Arguments
    ---------
    trial : Trial
        Result of run_trial.
    path : str or pathlib.Path, default TRIAL_SHEET
        CSV file. It is created with a header if it does not exist.
    expected : str, default ""
        What you expected before the run.
    learned : str, default ""
        What you learned from it.
    """
    algorithm, configuration, seed = describe(trial.config)
    row = {
        "date": date.today().isoformat(),
        "algorithm": algorithm,
        "configuration": configuration,
        "seed": seed,
        "training galaxies": trial.training_size,
        "groups": int(trial.best["groups"]),
        "expected before the run": expected,
        **{name: f"{trial.best[key]:.5g}" for key, name in _METRICS.items()},
        "seconds": f"{trial.seconds:.0f}",
        "what I learned": learned,
    }
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists()
    with path.open("a", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, row)
        if new:
            writer.writeheader()
        writer.writerow(row)


def main(argv: Sequence[str] | None = None) -> None:
    """Run one trial from the command line and add it to the trial sheet.

    Arguments
    ---------
    argv : Sequence[str] | None, default None
        Algorithm and settings. None reads the command line.
    """
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--expected", default="", help="what you expect to see")
    shared.add_argument("--training-size", type=int, default=100_000)
    shared.add_argument("--validation-size", type=int, default=300_000)
    shared.add_argument(
        "--full", action="store_true", help="use the whole training and validation part"
    )
    shared.add_argument("--sheet", type=Path, default=TRIAL_SHEET)
    shared.add_argument("--data-root", type=Path)
    counts = argparse.ArgumentParser(add_help=False)
    counts.add_argument("--groups", type=int, nargs="+", default=GROUP_COUNTS)
    counts.add_argument("--dimensions", type=int, choices=(2, 3), default=2)
    
    parser = argparse.ArgumentParser(description=main.__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="algorithm", required=True)
    kmeans = commands.add_parser("kmeans", parents=[shared])
    kmeans.add_argument("--groups", type=int, default=1024)
    kmeans.add_argument("--seed", type=int, default=42)
    som = commands.add_parser("som", parents=[shared])
    som.add_argument("--side", type=int, default=32)
    som.add_argument("--epochs", type=int, default=30)
    som.add_argument("--seed", type=int, default=42)
    umap = commands.add_parser("umap", parents=[shared, counts])
    umap.add_argument("--neighbours", type=int, default=30)
    umap.add_argument("--min-dist", type=float, default=0.1)
    umap.add_argument("--label-weight", type=float, help="between 0 and 1: supervised")
    umap.add_argument("--seed", type=int, default=3)
    tsne = commands.add_parser("tsne", parents=[shared, counts])
    tsne.add_argument("--perplexity", type=float, default=30)
    tsne.add_argument("--seed", type=int, default=5)
    args = parser.parse_args(argv)
    
    if args.algorithm == "kmeans":
        config = KMeansConfig(args.groups, args.seed)
    elif args.algorithm == "som":
        config = SOMConfig(side=args.side, epochs=args.epochs, pca_seed=args.seed)
    elif args.algorithm == "umap":
        config = UMAPConfig(
            n_components=args.dimensions, n_neighbors=args.neighbours,
            min_dist=args.min_dist, label_weight=args.label_weight,
            random_state=args.seed,
        )
    else:
        config = TSNEConfig(
            n_components=args.dimensions, perplexity=args.perplexity,
            random_state=args.seed,
        )
    split = load_split(
        resolve_data_root(args.data_root) / "catalogue" / "diffsky.hdf5",
        training_size=None if args.full else args.training_size,
        validation_size=None if args.full else args.validation_size,
    )
    if args.algorithm in ("umap", "tsne"):
        trial = run_trial(split, config, args.groups)
    else:
        trial = run_trial(split, config)
    algorithm, configuration, _ = describe(config)
    print(f"{algorithm}, {configuration}: {trial.seconds:.0f} s to fit and place")
    print(trial.table.to_string(index=False, float_format="{:.4f}".format))
    record(trial, args.sheet, expected=args.expected)
    print(f"Added to {args.sheet}")
