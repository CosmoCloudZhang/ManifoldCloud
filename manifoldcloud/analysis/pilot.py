"""Fit one Diffsky map, evaluate the paired holdout and compare fixed-map projections.

Read a completed rehearsal and save the fitted map, holdout predictions and query placements in a new run directory.

    python scripts/analysis/pilot.py --rehearsal scratch/runs/example/rehearsal --method umap --fit-size 20000 --output scratch/runs/example/fit20000/umap
"""

import argparse
import json
import time
from pathlib import Path

import numpy as np

from manifoldcloud.analysis.features import FEATURE_NAMES, apply_scaler
from manifoldcloud.analysis.maps import FittedMap, fit_map, load_map, save_map
from manifoldcloud.analysis.metrics import cdf_gaps
from manifoldcloud.analysis.records import (
    KMEANS,
    partition,
    prediction,
    record,
    save_arrays,
)
from manifoldcloud.core.provenance import sha256, write_json

CELLS = 1024
PERMUTATION_SEED = 2026121504
BATCHES = {
    "single": (50_000,),
    "reload": (50_000,),
    "five": (10_000,) * 5,
    "short_tail": (10_000,) * 4 + (9872, 128),
    "permuted": (50_000,),
}


def _inputs(folder: Path, size: int) -> tuple[dict, dict, dict]:
    """Only import the verified Diffsky samples and their size-matched scaler.

    Arguments
    ---------
    folder : pathlib.Path
        Completed rehearsal directory with the manifest and NumPy archives.
    size : int
        Number of rows at the start of the ordered fit sample. The scaler
        must have been measured on exactly these IDs.

    Returns
    -------
    tuple[dict, dict, dict]
        Original sample arrays, scaled float32 matrices for the four pools
        and SHA-256 digests of the manifest and both input archives.
    """
    manifest = folder / "manifest.json"
    previous = json.loads(manifest.read_text())
    if (
        previous["status"] != "complete"
        or set(previous["controls"]) != {"1", "64", "256"}
        or previous["feature_names"] != list(FEATURE_NAMES)
    ):
        raise ValueError(
            "The paired rehearsal is incomplete or has different features."
        )
    inputs = {"manifest.json": sha256(manifest)}
    for name in ("samples.npz", f"scaler_{size}.npz"):
        inputs[name] = sha256(folder / name)
        if inputs[name] != previous["sha256"][name]:
            raise ValueError(f"Rehearsal input has changed: {name}.")
    with np.load(folder / "samples.npz", allow_pickle=False) as archive:
        samples = dict(archive)
    with np.load(folder / f"scaler_{size}.npz", allow_pickle=False) as scaler:
        if not np.array_equal(samples["fit_id"][:size], scaler["fit_id"]):
            raise ValueError("Wrong fit IDs for the saved scaler.")
        scaled = {
            pool: apply_scaler(
                samples[f"{pool}_x"][:n], scaler["mean"], scaler["std"]
            ).astype(np.float32)
            for pool, n in (
                ("fit", size), ("calibration", None),
                ("validation", None), ("query", None),
            )
        }
    return samples, scaled, inputs


def _place(
    model: FittedMap, features: np.ndarray, batches: tuple[int, ...], order: np.ndarray
) -> np.ndarray:
    """Project in call order and undo the permutation before comparing assignments.

    Arguments
    ---------
    model : FittedMap
        Fixed map for every call in this placement.
    features : numpy.ndarray
        Scaled query data in the original sample order, shape (queries, 27).
    batches : tuple[int, ...]
        Positive row counts for successive calls, together covering all queries.
    order : numpy.ndarray
        Permutation of query row indices to send to those calls.

    Returns
    -------
    numpy.ndarray
        Projected coordinates of shape (queries, 2) or native SOM labels of
        shape (queries,), in the original sample order.
    """
    if sum(batches) != len(features) or min(batches) <= 0 or not np.array_equal(
        np.sort(order), np.arange(len(features))
    ):
        raise ValueError("Each query must appear exactly once.")
    calls = np.split(order, np.cumsum(batches)[:-1])
    placed = np.concatenate([model.transform(features[rows]) for rows in calls])
    if len(placed) != len(features) or not np.isfinite(placed).all():
        raise ValueError("A query was not placed on the map.")
    return placed[np.argsort(order)]


def _compare(first: tuple, other: tuple) -> dict:
    """Contrast the same query IDs with fixed cells. No full error on missing mass.

    Arguments
    ---------
    first : tuple
        Baseline labels, prediction summary and empirical distribution arrays.
    other : tuple
        The same three quantities for an alternative placement in matching ID order.

    Returns
    -------
    dict
        Label and occupancy changes, differences in mass and mean contribution,
        and mean and CDF comparisons when both predictions have full coverage.
        Signed changes subtract the baseline from the alternative.
    """
    labels, summary, arrays = first
    labels_b, summary_b, arrays_b = other
    n = len(labels)
    moved = int(np.count_nonzero(labels != labels_b))
    tv = np.abs(arrays["target_counts"] - arrays_b["target_counts"]).sum() / (2 * n)
    delta = maximum = area = None
    if not (summary["uncovered"] or summary_b["uncovered"]):
        delta = summary_b["predicted_mean"] - summary["predicted_mean"]
        maximum, area = cdf_gaps(
            arrays["steps"], arrays["cumulative"],
            arrays_b["steps"], arrays_b["cumulative"],
        )
    return {
        "changed": moved, "changed_fraction": moved / n, "occupancy_tv": float(tv),
        "mean_change": delta, "max_cdf_gap": maximum, "integrated_cdf_gap": area,
        "uncovered_change": summary_b["uncovered"] - summary["uncovered"],
        "covered_contribution_change": (
            summary_b["mean_contribution"] - summary["mean_contribution"]
        ),
    }


def pilot(rehearsal: Path, output: Path, method: str, size: int) -> None:
    """Keep calibration and centres fixed across five placements of a disjoint sample.

    Arguments
    ---------
    rehearsal : pathlib.Path
        Completed Diffsky rehearsal with matched samples and scaling constants.
    output : pathlib.Path
        New directory for the fitted map, holdout prediction, placement
        comparisons and run manifest.
    method : str
        Map family, one of umap, opentsne and somoclu. The first two use cells
        learned on the projected calibration sample. The SOM uses native neurons.
    size : int
        Number of fit rows, either 20,000 or 50,000.
    """
    with record(output) as run:
        samples, data, hashes = _inputs(rehearsal, size)
        times = {}
        run.update(
            method=method, fit_rows=size, rehearsal=str(rehearsal.resolve()),
            input_sha256=hashes, cells=CELLS, seconds=times,
            permutation_seed=PERMUTATION_SEED, batches=BATCHES,
            kmeans=None if method == "somoclu" else KMEANS,
            kmeans_fit_threads=None if method == "somoclu" else 1,
        )
        print(f"Fitting {method} on {size} rows", flush=True)
        start = time.perf_counter()
        model = fit_map(method, data["fit"])
        times["fit_with_imports"] = time.perf_counter() - start
        run["settings"] = model.settings
        print(model.settings, flush=True)
        if method == "somoclu":
            repeat = fit_map(method, data["fit"])
            if not np.array_equal(model.model, repeat.model):
                raise ValueError("Repeated SOM fit changed the codebook.")
            run["same_codebook_on_refit"] = True
        start = time.perf_counter()
        calibration = model.transform(data["calibration"])
        times["calibration_first_transform"] = time.perf_counter() - start
        start = time.perf_counter()
        cells = None if method == "somoclu" else partition(calibration, CELLS)
        
        def assign(positions: np.ndarray) -> np.ndarray:
            """Use native neuron labels or find the nearest fixed map centres.

            Arguments
            ---------
            positions : numpy.ndarray
                One SOM label or one pair of map coordinates per galaxy.

            Returns
            -------
            numpy.ndarray
                One integer cell label for each input row, in the same order.
            """
            if cells is None:
                return positions
            return cells.predict(np.asarray(positions, dtype=np.float64))
        
        reference = assign(calibration)
        if cells is not None and not np.array_equal(reference, cells.labels_):
            raise ValueError("Nearest centres disagree with fitted calibration labels.")
        times["partition"] = time.perf_counter() - start
        start = time.perf_counter()
        validation = model.transform(data["validation"])
        times["validation"] = time.perf_counter() - start
        run["validation"], _ = prediction(
            output / "validation", reference, assign(validation),
            samples, CELLS, "validation",
        )
        save_arrays(
            output / "fit.npz", fit_id=samples["fit_id"][:size],
            centres=model.model if cells is None else cells.cluster_centers_,
            calibration=calibration, validation=validation,
        )
        state = output / "state.pkl"
        save_map(model, state)
        run["placements"] = {}
        repeated = {}
        original_order = np.arange(len(data["query"]))
        for name, batches in BATCHES.items():
            if name == "reload":
                # Only load the trusted artifact just written by this run.
                model = load_map(state)
                if not np.array_equal(
                    model.transform(data["calibration"]), calibration
                ):
                    raise ValueError(
                        "Calibration coordinates changed after reloading the map."
                    )
                run["same_calibration_on_reload"] = True
            order = original_order
            if name == "permuted":
                order = np.random.default_rng(PERMUTATION_SEED).permutation(
                    original_order
                )
            start = time.perf_counter()
            coordinates = _place(model, data["query"], batches, order)
            times[name] = time.perf_counter() - start
            labels = assign(coordinates)
            if name == "single":
                baseline = coordinates
            if name == "reload" and not np.array_equal(baseline, coordinates):
                raise ValueError("Identical query placement changed after reload.")
            folder = output / name
            summary, arrays = prediction(
                folder, reference, labels, samples, CELLS, "query"
            )
            save_arrays(
                folder / "placement.npz", coordinates=coordinates, call_order=order
            )
            repeated[name] = (labels, summary, arrays)
            comparison = _compare(repeated["single"], repeated[name])
            if name == "reload" and comparison["changed"]:
                raise ValueError("Identical query labels changed after reload.")
            run["placements"][name] = {"summary": summary, "vs_single": comparison}
            print(name, "vs single", comparison, flush=True)
        run["short_tail_vs_five"] = _compare(repeated["five"], repeated["short_tail"])
        run["last_128_changed_vs_five"] = int(np.count_nonzero(
            repeated["five"][0][-128:] != repeated["short_tail"][0][-128:]
        ))
        write_json(output / "stability.json", run["placements"])


def main() -> None:
    """Launch one paired pilot using a completed rehearsal directory."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rehearsal", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="New run directory")
    parser.add_argument(
        "--method", choices=("umap", "opentsne", "somoclu"), required=True
    )
    parser.add_argument("--fit-size", type=int, choices=(20_000, 50_000), required=True)
    args = parser.parse_args()
    pilot(args.rehearsal, args.output, args.method, args.fit_size)
