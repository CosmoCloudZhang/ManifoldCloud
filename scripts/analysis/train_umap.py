"""Save one laptop UMAP for the interactive experiment notebook."""

from argparse import ArgumentParser
from pathlib import Path

from manifoldcloud.analysis.laptop import (
    laptop_directory,
    load_laptop_sample,
    train_umap,
)
from manifoldcloud.analysis.maps import UMAPConfig
from manifoldcloud.core.config import resolve_data_root


def main() -> None:
    """Train a single graph per process so its memory is released on exit."""
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--block", type=int, choices=(0, 1, 2), default=0)
    parser.add_argument("--dimensions", type=int, choices=(2, 3), default=3)
    parser.add_argument("--n-neighbors", type=int, default=30)
    parser.add_argument("--min-dist", type=float, default=0.1)
    parser.add_argument("--metric", default="euclidean")
    parser.add_argument("--seed", type=int, default=3)
    parser.add_argument("--data-root", type=Path)
    args = parser.parse_args()
    config = UMAPConfig(
        n_components=args.dimensions, n_neighbors=args.n_neighbors, min_dist=args.min_dist,
        metric=args.metric, random_state=args.seed, anchor=True,
    )
    path = resolve_data_root(args.data_root) / "catalogue" / "diffsky.hdf5"
    folder = laptop_directory(args.block)
    sample = load_laptop_sample(path, args.block)
    print(f"Block {args.block} · {len(sample.fit_id):,} training galaxies · {config}", flush=True)
    projection = train_umap(sample, config, folder)
    print("Reused saved positions" if projection.cached else "Saved a new fit")
    print(folder / f"umap-{projection.settings['key']}.npz")
    print(
        f"Original fit {projection.fit_seconds:.1f} s · "
        f"placement {projection.placement_seconds:.1f} s"
    )


if __name__ == "__main__":
    main()
