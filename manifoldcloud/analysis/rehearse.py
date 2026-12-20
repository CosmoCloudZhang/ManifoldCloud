"""Verify the stored inputs, reproduce one cell and run the Diffsky holdout controls.

Read both verified catalogues and the published summary. Write the selected rows, scaling constants and predictions to a new run directory.

    python scripts/analysis/rehearse.py --output scratch/runs/example/rehearsal
"""

import argparse
import json
import time
from itertools import combinations
from pathlib import Path

import numpy as np

from manifoldcloud.analysis.features import FEATURE_NAMES, apply_scaler, fit_scaler
from manifoldcloud.analysis.metrics import evaluate
from manifoldcloud.analysis.records import (
    KMEANS,
    partition,
    prediction,
    record,
    save_arrays,
)
from manifoldcloud.analysis.samples import (
    FLAGSHIP_COLUMNS,
    ORDER_SEEDS,
    READ_COLUMNS,
    select_flagship,
    select_samples,
)
from manifoldcloud.catalogue.build import check_catalogue
from manifoldcloud.core.config import OUTPUTS, load, resolve_data_root
from manifoldcloud.core.provenance import load_manifest, verified_entry, write_json


def _describe(features: np.ndarray, patch: np.ndarray) -> dict:
    """Measure colour identities, rank and stored limits in the original matrix.

    Arguments
    ---------
    features : numpy.ndarray
        Unscaled magnitudes, errors and colours, shape (galaxies, 27).
    patch : numpy.ndarray
        Patch numbers in the same row order as the features.

    Returns
    -------
    dict
        Matrix shape, maximum colour residual, numerical rank and tolerance,
        patch counts and the fraction at the detection limit in each band.
    """
    if features.shape != (patch.size, 27) or not np.isfinite(features).all():
        raise ValueError("Invalid feature matrix.")
    columns = dict(zip(FEATURE_NAMES, features.T, strict=True))
    residual = max(
        abs(columns[f"{a}-{b}"] + columns[f"{b}-{c}"] - columns[f"{a}-{c}"]).max()
        for a, b, c in combinations("ugrizy", 3)
    )
    singular = np.linalg.svd(features - features.mean(axis=0), compute_uv=False)
    rank = int(np.count_nonzero(singular > 1e-10 * singular[0]))
    if rank != 12 or residual > 1e-12:
        raise ValueError(f"Feature rank {rank}, maximum colour residual {residual}.")
    limit_error = float(np.float32(2.5 * np.log10(2.0)))
    return {
        "shape": list(features.shape),
        "max_colour_residual": float(residual),
        "rank_relative_tolerance": 1e-10,
        "rank": rank,
        "patches": {str(p): int((patch == p).sum()) for p in (13, 14)},
        "limit_fractions_ugrizy": (
            (features[:, 6:12] == limit_error).mean(axis=0).tolist()
        ),
    }


def _full_control(folder: Path, samples: dict, targets: int, published: dict) -> dict:
    """Use only the target count. Check every Diffsky step against integer counts.

    Arguments
    ---------
    folder : pathlib.Path
        Rehearsal directory for the full one-cell prediction.
    samples : dict
        Diffsky sample arrays including all gold IDs, patches and true redshifts.
    targets : int
        Total number of Flagship gold galaxies assigned to the single cell.
    published : dict
        Gold comparison in the verified catalogue validation summary.

    Returns
    -------
    dict
        One-cell summary, published means, number of distinct redshifts and
        maximum difference from the empirical CDF computed from counts.
    """
    z = samples["gold_z"]
    summary, arrays = evaluate(
        np.zeros(z.size, dtype=int), z, np.zeros(targets, dtype=int), 1
    )
    values, counts = np.unique(z, return_counts=True)
    if not np.array_equal(arrays["steps"], values):
        raise ValueError("One cell changed the support of the reference distribution.")
    gap = float(np.abs(arrays["cumulative"] - counts.cumsum() / z.size).max())
    catalogues = published["catalogues"]
    expected = catalogues["diffsky"]["mean_redshift"]
    if (
        catalogues["diffsky"]["rows"] != z.size
        or catalogues["flagship"]["rows"] != targets
        or summary["uncovered"] != 0
        or gap > 1e-9
        or abs(z.mean() - expected) > 1e-12
        or abs(summary["predicted_mean"] - expected) > 1e-12
    ):
        raise ValueError("Full one-cell control disagrees with catalogue validation.")
    summary.update(
        empirical_cdf_max_roundoff=gap,
        published_mean=expected,
        published_target_mean=catalogues["flagship"]["mean_redshift"],
        steps=int(values.size),
    )
    save_arrays(
        folder / "one_cell.npz", gold_id=samples["gold_id"],
        gold_patch=samples["gold_patch"], gold_z=z, **arrays,
    )
    return summary


def _direct(folder: Path, samples: dict, scaled: dict, cells: int) -> dict:
    """Fit on development calibration rows. Require identical replay on the holdout.

    Arguments
    ---------
    folder : pathlib.Path
        New directory for this development control.
    samples : dict
        Calibration and validation IDs and redshifts in their saved order.
    scaled : dict
        The corresponding feature matrices scaled with the 20,000-row fit.
    cells : int
        One for the population control, or the number of k-means clusters
        to learn directly in the 27 features.

    Returns
    -------
    dict
        Holdout prediction summary and elapsed time in seconds.
    """
    start = time.perf_counter()
    if cells == 1:
        ref = np.zeros(len(scaled["calibration"]), dtype=int)
        target = np.zeros(len(scaled["validation"]), dtype=int)
    else:
        model = partition(scaled["calibration"], cells)
        ref = model.predict(scaled["calibration"])
        target = model.predict(scaled["validation"])
        repeat = partition(scaled["calibration"], cells)
        if not (
            np.array_equal(ref, model.labels_)
            and np.array_equal(ref, repeat.predict(scaled["calibration"]))
            and np.array_equal(target, repeat.predict(scaled["validation"]))
        ):
            raise ValueError("Identical direct k-means calls changed assignments.")
    result, _ = prediction(folder, ref, target, samples, cells, "validation")
    if cells == 1:
        if abs(result["predicted_mean"] - samples["calibration_z"].mean()) > 1e-12:
            raise ValueError("Development control changed the calibration mean.")
    else:
        save_arrays(folder / "centres.npz", centres=model.cluster_centers_)
    return {**result, "elapsed_seconds": time.perf_counter() - start}


def rehearse(folder: Path, root: Path, validation: Path) -> None:
    """Verify both inputs and retain only Diffsky rows in the training archive.

    Arguments
    ---------
    folder : pathlib.Path
        New run directory for verified samples, scalers, controls and manifest.
    root : pathlib.Path
        Data root containing the combined catalogues and acquisition manifests.
    validation : pathlib.Path
        Published validation summary beside its checksum manifest. The full
        one-cell check uses its gold counts and mean redshifts.
    """
    with record(folder) as run:
        config = load()
        if (config.selection.z_min, config.selection.z_max) != (0, 3):
            raise ValueError("The fixed grid requires gold redshift limits 0 and 3.")
        stored = verified_entry(validation.with_name("manifest.json"), validation)
        if not stored:
            raise ValueError("Cannot verify the published validation summary.")
        published = json.loads(validation.read_text())["comparison"]["gold"]
        paths = {
            name: check_catalogue(name, root, config)
            for name in ("diffsky", "flagship")
        }
        files = load_manifest(root / "catalogue" / "manifest.json")["files"]
        run.update(
            data_root=str(root),
            input_sha256={p.name: files[p.name]["sha256"] for p in paths.values()},
            validation_sha256=stored["sha256"],
            columns={"diffsky": READ_COLUMNS, "flagship": FLAGSHIP_COLUMNS},
            order_seeds=ORDER_SEEDS,
            feature_names=FEATURE_NAMES,
            kmeans=KMEANS, kmeans_fit_threads=1,
        )
        print("Verified both catalogues and the published summary.", flush=True)
        samples = select_samples(paths["diffsky"])
        target = select_flagship(paths["flagship"])
        checks = {}
        for pool in ("fit", "calibration", "validation", "query", "flagship"):
            source = target if pool == "flagship" else samples
            checks[pool] = _describe(source[f"{pool}_x"], source[f"{pool}_patch"])
        checks["first_fit"] = _describe(
            samples["fit_x"][:20_000], samples["fit_patch"][:20_000]
        )
        run["features"] = checks
        save_arrays(folder / "flagship_photometry_check.npz", **{
            k: v for k, v in target.items() if k != "flagship_x"
        })
        run["one_cell"] = _full_control(
            folder, samples, target["flagship_gold_count"], published
        )
        print("Full control", run["one_cell"], flush=True)
        samples = {k: v for k, v in samples.items() if not k.startswith("gold_")}
        save_arrays(folder / "samples.npz", **samples)
        run["scaling"] = {}
        for size in (20_000, 50_000):
            fit = samples["fit_x"][:size]
            mean, std = fit_scaler(fit)
            scaled_fit = apply_scaler(fit, mean, std)
            offset = float(abs(scaled_fit.mean(axis=0)).max())
            spread = float(abs(scaled_fit.std(axis=0) - 1).max())
            if max(offset, spread) > 1e-10:
                raise ValueError("The training features are not standardised.")
            # The target never contributes to a fit, partition or development score.
            f = apply_scaler(target["flagship_x"], mean, std)
            run["scaling"][str(size)] = {
                "max_abs_mean": offset, "max_std_error": spread,
                "flagship_means": f.mean(axis=0).tolist(),
                "flagship_stds": f.std(axis=0).tolist(),
            }
            save_arrays(
                folder / f"scaler_{size}.npz",
                mean=mean, std=std, fit_id=samples["fit_id"][:size],
            )
            if size == 20_000:
                scaled = {
                    p: apply_scaler(samples[f"{p}_x"], mean, std)
                    for p in ("calibration", "validation")
                }
        write_json(folder / "preflight.json", {**run, "status": "preflight_passed"})
        run["controls"] = {}
        for cells in (1, 64, 256):
            run["controls"][str(cells)] = _direct(
                folder / f"k{cells}", samples, scaled, cells
            )


def main() -> None:
    """Run the full one-cell check and three paired development controls."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New run directory")
    parser.add_argument("--data-root", type=Path)
    parser.add_argument(
        "--validation", type=Path,
        default=OUTPUTS / "tables/data_validation_summary.json",
    )
    args = parser.parse_args()
    rehearse(args.output, resolve_data_root(args.data_root), args.validation)
