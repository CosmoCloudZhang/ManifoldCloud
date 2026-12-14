"""Check that the ManifoldConda environment can run every part of the project.

Run it from the repository root after creating or updating the environment:

    python scripts/check_environment.py

Each line reports one check. The script compares the installed versions with the pins in environment.yml, confirms that every conda package came from a channel that environment.yml names, and then runs a small real task with each group of packages, so a pass means more than "the imports work".
"""

import io
import json
import os
import re
import sys
import time
import warnings
from contextlib import redirect_stderr, redirect_stdout
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from tempfile import TemporaryDirectory

REPOSITORY = Path(__file__).resolve().parents[1]


def pinned_versions() -> dict[str, str]:
    """Read the `name=version` and `name==version` pins from environment.yml.

    Returns
    -------
    dict[str, str]
        Pinned versions from the recipe, keyed by package name.
    """
    pins = {}
    for line in (
        (REPOSITORY / "environment.yml").read_text(encoding="utf-8").splitlines()
    ):
        match = re.match(r"\s*- ([A-Za-z0-9_.-]+)==?([0-9][0-9.]*)", line)
        if match:
            pins[match.group(1)] = match.group(2)
    return pins


def check_versions() -> str:
    """Check that the installed versions satisfy the recipe's pins.

    Returns
    -------
    str
        Status with the number of matching pins.

    Raises
    ------
    RuntimeError
        At least one pinned package is missing or has a different version.
    """
    pins = pinned_versions()
    wrong = []
    for name, pin in pins.items():
        if name == "python":
            found = ".".join(map(str, sys.version_info[:3]))
        else:
            try:
                # Conda sometimes prefixes the name of a Python distribution.
                found = version(name.removeprefix("python-"))
            except PackageNotFoundError:
                found = "missing"
        if found != pin and not found.startswith(pin + "."):
            wrong.append(f"{name} is {found}, the recipe pins {pin}")
    if wrong:
        raise RuntimeError(
            "; ".join(wrong)
            + ". Run `conda env update -n ManifoldConda -f environment.yml --prune`."
        )
    return f"{len(pins)} pinned packages match environment.yml"


def recipe_channels() -> list[str]:
    """Read the channel names from environment.yml.

    Returns
    -------
    list[str]
        Channel names in recipe order, with their URL prefixes removed.
    """
    text = (REPOSITORY / "environment.yml").read_text(encoding="utf-8")
    block = re.search(r"^channels:\n((?:[ \t]+.*\n|\n)*)", text, flags=re.MULTILINE)
    names = (
        re.findall(r"^[ \t]+- ([^\s#]+)", block.group(1), flags=re.MULTILINE)
        if block
        else []
    )
    return [name.rstrip("/").rsplit("/", 1)[-1] for name in names]


def check_channels() -> str:
    """Confirm from conda's own records that every package came from a channel of the recipe.

    Returns
    -------
    str
        Status with the number of Conda packages and their channels.

    Raises
    ------
    RuntimeError
        The recipe has no channels, the interpreter has no Conda package records or a package came from an unlisted channel.

    Notes
    -----
    Conda uses the channels of environment.yml first and then those of the user's own settings, so a build can take packages from a channel that the recipe does not name.
    """
    channels = recipe_channels()
    if not channels:
        raise RuntimeError("environment.yml names no channel")
    folder = Path(sys.prefix) / "conda-meta"
    records = [
        json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(folder.glob("*.json"))
    ]
    if not records:
        raise RuntimeError(
            f"{folder} holds no package records, so this Python is not in a conda environment"
        )
    
    # Group package records by any channels absent from the recipe.
    elsewhere = {}
    for record in records:
        source = (record.get("channel") or "an unknown source").rstrip("/")
        subdir = record.get("subdir")
        if subdir and source.endswith(f"/{subdir}"):
            source = source[:-len(subdir) - 1]
        if not set(channels) & set(source.split("/")):
            elsewhere.setdefault(source, []).append(record.get("name", "?"))
    if elsewhere:
        found = "; ".join(
            f"{len(names)} from {source} ({', '.join(names[:5])}{', ...' if len(names) > 5 else ''})"
            for source, names in sorted(elsewhere.items())
        )
        raise RuntimeError(
            f"{sum(map(len, elsewhere.values()))} of {len(records)} conda packages did not come from "
            f"{' or '.join(channels)}: {found}. conda also uses the channels of your own settings; "
            "see `conda config --show channels channel_priority`."
        )
    return f"{len(records)} conda packages, all from {' and '.join(channels)}"


def check_package() -> str:
    """Verify that the installed package uses this checkout and can load its settings.

    Returns
    -------
    str
        Status with the installed version and configured number of Diffsky shells.

    Raises
    ------
    RuntimeError
        The installed package points at a different repository.
    """
    from manifoldcloud.core.config import REPOSITORY as installed
    from manifoldcloud.core.config import load
    
    if installed != REPOSITORY:
        raise RuntimeError(
            f"manifoldcloud is installed from {installed}, not from this folder"
        )
    config = load()
    return f"manifoldcloud {version('manifoldcloud')} from this folder, {len(config.diffsky.steps)} Diffsky shells configured"


def check_catalogue_files(folder: Path) -> str:
    """Round-trip small HDF5, Parquet and combined catalogue files.

    Arguments
    ---------
    folder : Path
        Temporary folder for the generated test files.

    Returns
    -------
    str
        Status describing the file formats checked.

    Raises
    ------
    AssertionError
        Values read from one of the files differ from the input.
    """
    import h5py
    import numpy as np
    import pandas as pd
    import tables_io
    
    from manifoldcloud.catalogue.build import write_catalogue
    
    # Check an uncompressed HDF5 file, the form of the Diffsky source files.
    values = np.arange(1024, dtype=np.int64)
    path = folder / "source.hdf5"
    with h5py.File(path, "w") as handle:
        handle.create_dataset("values", data=values)
    with h5py.File(path) as handle:
        np.testing.assert_array_equal(handle["values"][:], values)
    
    # Check the raw Parquet and the project's combined HDF5 layout.
    table = folder / "table.parquet"
    frame = pd.DataFrame({"values": values})
    frame.to_parquet(table, index=False)
    pd.testing.assert_frame_equal(pd.read_parquet(table), frame)
    combined = folder / "catalogue.hdf5"
    write_catalogue(combined, frame, {})
    np.testing.assert_array_equal(tables_io.read(str(combined))["values"], values)
    return "HDF5, Parquet and combined catalogue round trips"


def check_remote_access() -> str:
    """Import the HTTP clients and the dependency used for offline HTTP tests.

    Returns
    -------
    str
        Versions of the clients.
    """
    import aiohttp
    import fsspec
    import requests
    import responses  # noqa: F401  Confirm the test dependency is installed.
    
    return f"fsspec {fsspec.__version__}, aiohttp {aiohttp.__version__}, requests {requests.__version__} (no network used)"


def check_photometry() -> str:
    """Load the Rubin throughput curves and measure Year 1 photometric scatter.

    Returns
    -------
    str
        Status including i-band photometric scatter in mag.

    Raises
    ------
    RuntimeError
        The filter list differs from ugrizy or the i-band scatter is outside the expected range.
    """
    import numpy as np
    import pandas as pd
    from photerr import LsstErrorModel
    from speclite.filters import load_filters
    
    bands = [curve.meta["band_name"] for curve in load_filters("lsst2023-*")]
    if bands != list("ugrizy"):
        raise RuntimeError(f"speclite returned Rubin bands {bands}")
    catalogue = pd.DataFrame({band: np.full(200, 24.0) for band in bands})
    noisy = LsstErrorModel(nYrObs=1)(catalogue, random_state=1)
    scatter = float(np.nanstd(noisy["i"]))
    if not 0.01 < scatter < 0.5:
        raise RuntimeError(
            f"photerr gave an i-band scatter of {scatter:.3f} mag at i = 24"
        )
    return f"Rubin filter curves, Year 1 noise ({scatter:.3f} mag scatter at i = 24)"


def _colour_sample(rows: int, seed: int) -> dict:
    """Fabricate magnitudes that depend smoothly on redshift, as real colours do.

    Arguments
    ---------
    rows : int
        Number of fabricated galaxies.
    seed : int
        Seed for the redshift and magnitude draws.

    Returns
    -------
    dict[str, numpy.ndarray]
        Six magnitude arrays in mag and one dimensionless redshift array, all of shape (rows,).
    """
    import numpy as np
    
    rng = np.random.default_rng(seed)
    redshift = rng.uniform(0.05, 1.5, rows)
    table = {
        f"mag_{band}_lsst": (
            24 - 0.5 * index + (1.5 - 0.3 * index) * redshift
            + rng.normal(0, 0.05, rows)
        )
        for index, band in enumerate("ugrizy")
    }
    return {**table, "redshift": redshift}


def check_manifold_learning() -> str:
    """Run the four manifold-learning packages on a fabricated magnitude sample.

    Returns
    -------
    str
        Status describing the completed fits and the explained variance of two principal components.

    Raises
    ------
    RuntimeError
        An embedding has the wrong shape or UMAP produces nonfinite held-out coordinates.
    """
    import numpy as np
    import umap
    from minisom import MiniSom
    from openTSNE import TSNE
    from sklearn.decomposition import PCA
    
    sample = _colour_sample(600, seed=2)
    features = np.column_stack([sample[f"mag_{band}_lsst"] for band in "ugrizy"])
    explained = PCA(n_components=2).fit(features).explained_variance_ratio_.sum()
    reducer = umap.UMAP(n_neighbors=15, random_state=3).fit(features[:500])
    placed = reducer.transform(features[500:])
    som = MiniSom(5, 5, features.shape[1], random_seed=4)
    som.train(features, 500)
    embedding = TSNE(
        n_iter=100,
        early_exaggeration_iter=50,
        random_state=5,
    ).fit(features[:300])
    if (
        placed.shape != (100, 2)
        or not np.isfinite(placed).all()
        or embedding.shape != (300, 2)
    ):
        raise RuntimeError("An embedding returned the wrong shape or non-finite values")
    return f"PCA ({explained:.0%} in two components), UMAP with new points placed on a fitted map, MiniSom, openTSNE"


def check_rail(folder: Path) -> str:
    """Train a RAIL self-organising map and check its redshift calibration.

    Arguments
    ---------
    folder : Path
        Temporary working folder for the RAIL products.

    Returns
    -------
    str
        Status comparing the calibrated and true mean redshifts and giving the installed package versions.

    Raises
    ------
    RuntimeError
        The calibrated density is invalid or its mean differs by more than 0.1 from the sample mean.
    """
    import numpy as np
    from rail.interactive.estimation.algos import somoclu_som
    
    train, target = _colour_sample(1500, seed=6), _colour_sample(1500, seed=7)
    grid = np.linspace(0.0, 2.0, 401)
    here = Path.cwd()
    os.chdir(folder)
    try:
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            trained = somoclu_som.somoclu_informer(
                training_data=train,
                hdf5_groupname="",
                n_rows=8,
                n_columns=8,
            )
            result = somoclu_som.somoclu_summarizer(
                input_data=target,
                spec_data=train,
                model=trained["model"],
                hdf5_groupname="",
                spec_groupname="",
                zmin=0.0,
                zmax=2.0,
                nzbins=40,
                n_samples=5,
            )
    finally:
        os.chdir(here)
    
    # Check the distribution before comparing its first moment to the known mean.
    density = np.atleast_2d(result["single_NZ"].pdf(grid))
    if (
        density.shape != (1, grid.size)
        or density.dtype.kind not in "fiu"
        or not np.isfinite(density).all()
        or (density < 0).any()
    ):
        raise RuntimeError("RAIL must return one finite, nonnegative density on the grid")
    density = density[0].astype(np.float64, copy=False)
    with np.errstate(over="ignore"):
        integral = np.trapezoid(density, grid)
        if not np.isfinite(integral) or integral <= 0:
            raise RuntimeError("RAIL's redshift density needs a positive finite integral")
        mean = float(np.trapezoid(grid * density, grid) / integral)
    truth = float(target["redshift"].mean())
    if not np.isfinite(mean) or abs(mean - truth) > 0.1:
        raise RuntimeError(
            f"RAIL's SOM gave a mean redshift of {mean:.3f}; the test sample has {truth:.3f}"
        )
    return (
        f"RAIL SOM trained on one sample and calibrated another: mean z {mean:.3f} "
        f"against {truth:.3f} (pz-rail-base {version('pz-rail-base')}, qp {version('qp-prob')})"
    )


def main() -> None:
    """Run every environment check and exit with an error if any fails."""
    warnings.filterwarnings("ignore")
    print(f"Python {sys.version.split()[0]} at {sys.prefix}")
    failures = 0
    with TemporaryDirectory() as scratch:
        scratch = Path(scratch)
        checks = (
            ("versions", check_versions),
            ("channels", check_channels),
            ("package", check_package),
            ("catalogue files", lambda: check_catalogue_files(scratch)),
            ("remote access", check_remote_access),
            ("photometry", check_photometry),
            ("manifold learning", check_manifold_learning),
            ("RAIL", lambda: check_rail(scratch)),
        )
        for name, check in checks:
            started = time.perf_counter()
            try:
                detail = check()
            except Exception as error:  # Report every failing check, then exit nonzero.
                failures += 1
                print(f"FAIL  {name}: {type(error).__name__}: {error}")
            else:
                print(f"ok    {name}: {detail} [{time.perf_counter() - started:.1f} s]")
    if failures:
        raise SystemExit(f"{failures} of {len(checks)} checks failed.")
    print("The environment is ready.")


if __name__ == "__main__":
    main()
