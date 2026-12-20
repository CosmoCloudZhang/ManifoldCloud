"""Records shared by the local Diffsky rehearsal and placement checks."""

import os
import platform
import resource
import shlex
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
from sklearn.cluster import KMeans
from threadpoolctl import threadpool_limits

from manifoldcloud.analysis.metrics import evaluate
from manifoldcloud.core.config import REPOSITORY
from manifoldcloud.core.provenance import atomic_path, sha256, write_json

KMEANS = dict(init="k-means++", algorithm="lloyd", n_init=3, random_state=42)


def save_arrays(path: Path, **arrays: np.ndarray) -> None:
    """Keep row order and precision, without pickled array contents.

    Arguments
    ---------
    path : pathlib.Path
        Destination of the NumPy archive, published after the write succeeds.
    **arrays : numpy.ndarray
        Named arrays to store. An array containing Python objects is rejected.
    """
    if any(np.asarray(a).dtype.hasobject for a in arrays.values()):
        raise ValueError("Object arrays cannot be saved as experiment data.")
    with atomic_path(path) as part, part.open("wb") as stream:
        np.savez(stream, **arrays)


def _git(*args: str) -> str:
    """Read Git output from the checkout that supplied the analysis code.

    Arguments
    ---------
    *args : str
        Git subcommand and its arguments in command-line order.

    Returns
    -------
    str
        Standard output with trailing whitespace removed.
    """
    return subprocess.check_output(
        ["git", "--no-optional-locks", *args], cwd=REPOSITORY, text=True
    ).rstrip()


@contextmanager
def record(folder: Path) -> Iterator[dict]:
    """Start in a new directory. A complete manifest is the final publication step.

    Arguments
    ---------
    folder : pathlib.Path
        New run directory for the source archive, manifest and results.

    Yields
    ------
    dict
        Run details to update with input identities, settings and measurements.
        On success the manifest includes the hashes of all other files in the
        directory. On failure it records the exception before raising it again.
    """
    folder.mkdir(parents=True, exist_ok=False)
    start = time.perf_counter()
    details = {
        "status": "running",
        "started_utc": datetime.now(UTC).isoformat(),
        "invocation": shlex.join(sys.orig_argv),
        "interpreter": sys.executable,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "threads": {k: os.environ.get(k) for k in (
            "OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "VECLIB_MAXIMUM_THREADS",
            "NUMBA_NUM_THREADS", "MKL_NUM_THREADS", "LOKY_MAX_CPU_COUNT",
        )},
    }
    manifest = folder / "manifest.json"
    write_json(manifest, details)
    try:
        details["head"] = _git("rev-parse", "HEAD")
        details["working_tree"] = _git("status", "--porcelain", "-uall").splitlines()
        details["versions"] = {p: version(p) for p in (
            "numpy", "scipy", "scikit-learn", "umap-learn", "numba", "pynndescent",
            "openTSNE", "somoclu", "h5py", "pandas", "photerr", "astropy",
        )}
        with ZipFile(folder / "source.zip", "w", compression=ZIP_DEFLATED) as archive:
            for pattern in (
                "manifoldcloud/**/*.py", "scripts/analysis/*.py", "tests/analysis/*.py",
                "config/default.toml", "environment.yml", "pyproject.toml",
            ):
                for source in sorted(REPOSITORY.glob(pattern)):
                    archive.write(source, source.relative_to(REPOSITORY))
        yield details
        details["sha256"] = {
            str(path.relative_to(folder)): sha256(path)
            for path in sorted(folder.rglob("*")) if path.is_file() and path != manifest
        }
        details["status"] = "complete"
    except BaseException as error:
        details["status"] = "failed"
        details["error"] = repr(error)
        raise
    finally:
        details["finished_utc"] = datetime.now(UTC).isoformat()
        details["elapsed_seconds"] = time.perf_counter() - start
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        details["peak_rss_bytes"] = rss if sys.platform == "darwin" else rss * 1024
        write_json(manifest, details)
        print(
            folder, details["status"], f'{details["elapsed_seconds"]:.2f} s', flush=True
        )


def partition(points: np.ndarray, cells: int) -> KMeans:
    """Learn cells on calibration positions only.

    Arguments
    ---------
    points : numpy.ndarray
        Scaled photometry or projected coordinates, one row per calibration galaxy.
    cells : int
        Number of centres to fit. Every fitted cell must have a calibration row.

    Returns
    -------
    sklearn.cluster.KMeans
        Fitted centres and calibration labels for assigning subsequent samples.
    """
    with threadpool_limits(limits=1):
        model = KMeans(n_clusters=cells, **KMEANS).fit(
            np.asarray(points, dtype=np.float64)
        )
    if np.unique(model.labels_).size != cells:
        raise ValueError("K-means produced fewer populated cells than requested.")
    return model


def prediction(
    folder: Path,
    reference: np.ndarray,
    target: np.ndarray,
    samples: dict,
    cells: int,
    pool: str,
) -> tuple[dict, dict]:
    """Validate placements, persist the empirical distribution and retain uncovered IDs.

    Arguments
    ---------
    folder : pathlib.Path
        New directory for this prediction and its summary.
    reference : numpy.ndarray
        Cell labels in calibration ID order, shape (calibration rows,).
    target : numpy.ndarray
        Cell labels in the selected target pool's ID order, shape (target rows,).
    samples : dict
        Ordered survey IDs and calibration redshifts. Validation redshifts,
        when present for the selected pool, supply the held-out comparison.
    cells : int
        Number of cells, including those absent from either sample.
    pool : str
        Key prefix of the target sample, either validation or query.

    Returns
    -------
    tuple[dict, dict]
        Summary statistics and the arrays used to reconstruct the prediction.
    """
    folder.mkdir(parents=True, exist_ok=False)
    ids = samples[f"{pool}_id"]
    if target.shape != ids.shape or reference.shape != samples["calibration_id"].shape:
        raise ValueError("An assignment is missing or duplicated.")
    summary, arrays = evaluate(
        reference, samples["calibration_z"], target, cells, samples.get(f"{pool}_z")
    )
    save_arrays(
        folder / "prediction.npz", **arrays,
        reference_labels=reference, target_labels=target,
        reference_id=samples["calibration_id"], target_id=ids,
        unsupported_id=ids[arrays["unsupported_indices"]],
    )
    write_json(folder / "summary.json", summary)
    print(folder.name, summary, flush=True)
    return summary, arrays
