"""Build the combined Flagship and Diffsky HDF5 catalogues from local raw data.

Run python scripts/catalogue/build.py with the verified raw Parquet catalogues and their manifests. It writes one combined HDF5 file per catalogue and a manifest under catalogue/ in the data root.
"""

import argparse
import json
from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import h5py
import pandas as pd
from photerr import LsstErrorModel

from manifoldcloud.acquisition.fetch_flagship import check_footprint
from manifoldcloud.acquisition.flagship import box_area_deg2, flagship_box
from manifoldcloud.catalogue.harmonise import (
    BANDS,
    CATALOGUES,
    harmonise,
    raw_paths,
    read_raw,
    validate_harmonised,
)
from manifoldcloud.catalogue.noise import BATCH_ROWS, make_noise_model, observe
from manifoldcloud.catalogue.selection import (
    BULGE_RADIUS_FACTOR,
    DISK_RADIUS_FACTOR,
    INTRINSIC_SHAPE_NOISE,
    SHAPE_COEFFICIENTS,
    effective_density,
    lensing_quantities,
    seeing,
    select,
    selection_steps,
)
from manifoldcloud.catalogue.sizes import SIZE_RULE
from manifoldcloud.core.config import load, resolve_data_root
from manifoldcloud.core.provenance import (
    atomic_path,
    command_line,
    portable_source,
    record_file,
    verified_entry,
)

PROGRAM = "scripts/catalogue/build.py"
CHUNK_ROWS = 262_144


def catalogue_path(root: str | Path, name: str) -> Path:
    """Return the path of a combined catalogue under the data root.

    Arguments
    ---------
    root : str | Path
        Catalogue data root.
    name : str
        Catalogue key, flagship or diffsky.

    Returns
    -------
    Path
        HDF5 destination under catalogue/.

    Raises
    ------
    ValueError
        The catalogue name is unknown.
    """
    if name not in CATALOGUES:
        raise ValueError(f"Unknown catalogue: {name}")
    return Path(root) / "catalogue" / f"{name}.hdf5"


def write_catalogue(
    path: str | Path,
    table: pd.DataFrame,
    attributes: dict[str, Any],
) -> None:
    """Publish an HDF5 file with compressed datasets at the root.

    Arguments
    ---------
    path : str | Path
        Final HDF5 destination.
    table : pandas.DataFrame
        Catalogue rows with one stored dataset per column.
    attributes : dict[str, Any]
        HDF5 attributes keyed by name. Lists and dictionaries are encoded as JSON text.
    """
    with (
        atomic_path(path) as part,
        h5py.File(part, "w", track_order=True, track_times=False) as file,
    ):
        for column in table.columns:
            file.create_dataset(
                column,
                data=table[column].to_numpy(),
                chunks=(CHUNK_ROWS,),
                maxshape=(max(len(table), CHUNK_ROWS),),
                compression="gzip",
                compression_opts=4,
                shuffle=True,
                track_times=False,
            )
        
        # Record the preparation and selection metadata at the root.
        for key, value in attributes.items():
            file.attrs[key] = (
                json.dumps(value, allow_nan=False)
                if isinstance(value, (dict, list))
                else value
            )


def read_catalogue(
    path: str | Path,
    columns: Sequence[str] | None = None,
) -> pd.DataFrame:
    """Read all columns or a requested projection into a pandas table.

    Arguments
    ---------
    path : str | Path
        Combined HDF5 catalogue to read.
    columns : Sequence[str] | None, default None
        Ordered dataset names to read. None reads every root dataset in file order.

    Returns
    -------
    pandas.DataFrame
        Catalogue in stored row order with the requested columns.
    """
    with h5py.File(path, "r") as file:
        root = file["/"]
        names = root.keys() if columns is None else columns
        return pd.DataFrame({name: root[name][:] for name in names}, copy=False)


def read_attributes(path: str | Path) -> dict[str, Any]:
    """Return the file attributes, with structured values stored as JSON text.

    Arguments
    ---------
    path : str | Path
        Combined HDF5 catalogue to open.

    Returns
    -------
    dict[str, Any]
        File attributes keyed by name, with JSON strings kept in their stored form.
    """
    with h5py.File(path, "r") as file:
        return dict(file.attrs)


def preparation_attributes(
    name: str,
    config: SimpleNamespace,
    model: LsstErrorModel | None = None,
) -> dict[str, Any]:
    """Return the settings that a combined catalogue is built with.

    Arguments
    ---------
    name : str
        Catalogue key, flagship or diffsky.
    config : types.SimpleNamespace
        Patch, photometry seed, area and selection settings.
    model : photerr.LsstErrorModel | None, default None
        Photometry model. None creates the Rubin Year 1 model.

    Returns
    -------
    dict[str, Any]
        Catalogue key, size rule, noise model, seed, batch size, seeing in arcseconds, selection limits, coefficients and area in square degrees, in the order in which they are stored.

    Notes
    -----
    The build stores these values with the catalogue. A later command compares them with the present settings to tell whether a stored catalogue still belongs to them.
    """
    model = make_noise_model() if model is None else model
    patch = config.diffsky.patches[0]
    seeds = getattr(config.seeds, f"patch_{patch}")
    settings = {
        key: getattr(model.params, key)
        for key in (
            "nYrObs",
            "extendedType",
            "majorCol",
            "minorCol",
            "sigLim",
            "ndMode",
            "absFlux",
            "decorrelate",
        )
    }
    a, b, c = SHAPE_COEFFICIENTS
    return {
        "catalogue": name,
        "size_rule": SIZE_RULE,
        "noise_model": {
            "class": "photerr.LsstErrorModel",
            **settings,
            "renameDict": {band: f"mag_{band}" for band in BANDS},
        },
        "seed": getattr(seeds, f"noise_{name}"),
        "batch_rows": BATCH_ROWS,
        "seeing": seeing(model),
        "selection": {**vars(config.selection), "year1_i": config.cuts.year1_i},
        "coefficients": {
            "a": a,
            "b": b,
            "c": c,
            "disk_radius_factor": DISK_RADIUS_FACTOR,
            "bulge_radius_factor": BULGE_RADIUS_FACTOR,
            "intrinsic_shape_noise": INTRINSIC_SHAPE_NOISE,
        },
        "area_deg2": config.diffsky.area_deg2,
    }


def check_catalogue(name: str, root: str | Path, config: SimpleNamespace) -> Path:
    """Return a combined catalogue after checking that it belongs to the present settings.

    Arguments
    ---------
    name : str
        Catalogue key, flagship or diffsky.
    root : str | Path
        Data root containing the combined catalogue and its manifest.
    config : types.SimpleNamespace
        Settings that name the raw files and hold the photometry seed, area and selection limits.

    Returns
    -------
    Path
        Path of the combined HDF5 catalogue.

    Raises
    ------
    ValueError
        The catalogue is missing, differs from its manifest record, was built from other raw files than the settings name, or was built with other settings.

    Notes
    -----
    A combined catalogue keeps its path when the settings change, so a file built from an earlier build of Diffsky or an earlier box would otherwise be read as the present one. The check reads the file once for its checksum and makes no other use of the raw files.
    """
    path = catalogue_path(root, name)
    remedy = "Run python scripts/catalogue/build.py."
    if not path.is_file():
        raise ValueError(f"Missing combined catalogue: {path}. {remedy}")
    manifest = path.with_name("manifest.json")
    entry = verified_entry(manifest, path)
    if entry is None:
        raise ValueError(
            "The combined catalogue has no manifest record or differs from its "
            f"recorded checksum: {path}. {remedy}"
        )
    if entry["source"] != portable_source(manifest, raw_paths(name, root, config)):
        raise ValueError(
            "The combined catalogue was built from other raw files than the settings "
            f"name now: {path}. {remedy}"
        )
    
    # Compare the stored settings with the present ones in their JSON form.
    present = json.loads(json.dumps(preparation_attributes(name, config)))
    stored = entry.get("details", {})
    changed = [key for key, value in present.items() if stored.get(key) != value]
    if changed:
        raise ValueError(
            "The combined catalogue was built with other settings "
            f"({', '.join(changed)}): {path}. {remedy}"
        )
    return path


def build_catalogue(
    name: str,
    root: str | Path,
    config: SimpleNamespace,
    command: str,
) -> dict[str, Any]:
    """Run the three preparation stages, write the HDF5 file and record it.

    Arguments
    ---------
    name : str
        Catalogue key, flagship or diffsky.
    root : str | Path
        Data root containing raw catalogue files and receiving the combined catalogue.
    config : types.SimpleNamespace
        Catalogue, photometry seed, area and selection settings.
    command : str
        Repository-relative command recorded in the manifest.

    Returns
    -------
    dict[str, Any]
        Attributes written with the catalogue, including selection counts and densities in galaxies per square arcminute.

    Raises
    ------
    ValueError
        The settings name more or fewer than one patch.
    """
    if len(config.diffsky.patches) != 1:
        raise ValueError("The catalogue build requires settings for one patch.")
    patch = config.diffsky.patches[0]
    
    # Harmonise and verify the raw data before drawing photometric noise.
    path = catalogue_path(root, name)
    table = harmonise(name, read_raw(name, root, config), config)
    validate_harmonised(table, name)
    
    # Observe the catalogue and apply the Year 1 lensing selection.
    model = make_noise_model()
    settings = preparation_attributes(name, config, model)
    table = observe(table, settings["seed"], model)
    table = select(lensing_quantities(table, model), config)
    
    # Collect the settings and measure the selected sample.
    cuts = selection_steps(table, config)
    area_arcmin2 = box_area_deg2(flagship_box(config, patch)) * 3600
    attributes = {
        "catalogue": name,
        "rows": len(table),
        **settings,
        "selection_steps": cuts,
        "density": cuts["shape_noise"] / area_arcmin2,
        "effective_density": effective_density(
            table.loc[table["sample"], "shape_noise"],
            area_arcmin2,
        ),
    }
    
    # Publish the catalogue before hashing it for the manifest.
    path.parent.mkdir(parents=True, exist_ok=True)
    write_catalogue(path, table, attributes)
    record_file(
        path.with_name("manifest.json"),
        path,
        source=raw_paths(name, root, config),
        command=command,
        row_count=len(table),
        details=attributes,
    )
    return attributes


def main(argv: Sequence[str] | None = None) -> None:
    """Run the combined catalogue build command.

    Arguments
    ---------
    argv : Sequence[str] | None, default None
        Arguments for data root and catalogue selection. None reads the command line.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--data-root",
        type=Path,
        help="Folder for catalogue data (default: outputs/data)",
    )
    parser.add_argument("--catalogue", choices=(*CATALOGUES, "both"), default="both")
    args = parser.parse_args(argv)
    try:
        config = load()
        check_footprint(config)
        root = resolve_data_root(args.data_root, config)
        command = command_line(PROGRAM, argv)
        for name in CATALOGUES if args.catalogue == "both" else (args.catalogue,):
            attributes = build_catalogue(name, root, config, command)
            print(f"{name}: {attributes['rows']:,} rows", flush=True)
            for criterion, count in attributes["selection_steps"].items():
                print(f"  {criterion}: {count:,} rows")
            print(
                f"  sample density: {attributes['density']:.3f} galaxies per square arcminute"
            )
            print(
                f"  effective density: {attributes['effective_density']:.3f} galaxies per square arcminute",
                flush=True,
            )
    except (ValueError, OSError) as error:
        parser.exit(1, f"{' '.join(str(error).splitlines())}\n")
