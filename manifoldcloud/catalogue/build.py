"""Build the combined Flagship and Diffsky HDF5 catalogues from local raw data.

Run python scripts/catalogue/build.py with the verified raw Parquet catalogues and their manifests. It writes one combined HDF5 file per catalogue and a manifest under catalogue/ in the data root.
"""

import argparse
import json
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import h5py
import numpy as np
import pandas as pd
from photerr import LsstErrorModel

from manifoldcloud.acquisition.fetch_diffsky import diffsky_folder, fetched_with
from manifoldcloud.acquisition.fetch_flagship import (
    check_footprint,
    flagship_folder,
    query_is_current,
)
from manifoldcloud.acquisition.flagship import flagship_box
from manifoldcloud.catalogue.harmonise import (
    BANDS,
    CATALOGUES,
    PROVIDER_IDS,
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
    shear_check,
)
from manifoldcloud.catalogue.sizes import SIZE_RULE
from manifoldcloud.core.config import load, resolve_data_root
from manifoldcloud.core.provenance import (
    atomic_path,
    command_line,
    load_manifest,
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


def _append_rows(file: h5py.File, table: pd.DataFrame, offset: int) -> None:
    """Append prepared rows to the compressed datasets in column order.

    Arguments
    ---------
    file : h5py.File
        Open HDF5 file receiving the catalogue datasets.
    table : pandas.DataFrame
        Prepared rows of one patch in storage order.
    offset : int
        Number of rows already written to the file.
    """
    stop = offset + len(table)
    for column in table.columns:
        values = table[column].to_numpy()
        if column in file:
            dataset = file[column]
            dataset.resize((stop,))
            dataset[offset:stop] = values
        else:
            file.create_dataset(
                column,
                data=values,
                chunks=(CHUNK_ROWS,),
                maxshape=(None,),
                compression="gzip",
                compression_opts=4,
                shuffle=True,
                track_times=False,
            )


def _write_attributes(file: h5py.File, attributes: dict[str, Any]) -> None:
    """Write preparation and selection metadata at the HDF5 root.

    Arguments
    ---------
    file : h5py.File
        Open HDF5 file receiving the metadata.
    attributes : dict[str, Any]
        Attribute values, with lists and dictionaries encoded as JSON text.
    """
    for key, value in attributes.items():
        file.attrs[key] = (
            json.dumps(value, allow_nan=False)
            if isinstance(value, (dict, list))
            else value
        )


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
        _append_rows(file, table, 0)
        _write_attributes(file, attributes)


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
        Acquisition, conversion, patch, photometry, area, gold and source settings.
    model : photerr.LsstErrorModel | None, default None
        Photometry model. None creates the Rubin Year 1 model.

    Returns
    -------
    dict[str, Any]
        Catalogue key, acquisition settings, size rule, conversion settings, noise model, patch order, seeds, batch size, seeing in arcseconds, gold selection limits, source limits, coefficients and area in square degrees, in the order in which they are stored.

    Notes
    -----
    The build stores these values with the catalogue. A later command compares them with the present settings to tell whether a stored catalogue still belongs to them.
    """
    model = make_noise_model() if model is None else model
    patches = list(config.diffsky.patches)
    seed_name = f"noise_{name}"
    acquisition: dict[str, Any] = {"preselection_i": config.cuts.preselection_i}
    if name == "flagship":
        bounds = ("ra_min", "ra_max", "dec_min", "dec_max")
        boxes = {str(patch): flagship_box(config, patch) for patch in patches}
        acquisition["table"] = config.flagship.table
        acquisition["boxes"] = {
            patch: {bound: getattr(box, bound) for bound in bounds}
            for patch, box in boxes.items()
        }
        conversion = {"h": config.flagship.h}
    else:
        conversion = {"h0": config.diffsky.h0, "omega_m": config.diffsky.omega_m}
    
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
        "acquisition": acquisition,
        "size_rule": SIZE_RULE,
        "conversion": conversion,
        "noise_model": {
            "class": "photerr.LsstErrorModel",
            **settings,
            "renameDict": {band: f"mag_{band}" for band in BANDS},
        },
        "patch_order": patches,
        "seeds": {
            str(patch): getattr(getattr(config.seeds, f"patch_{patch}"), seed_name)
            for patch in patches
        },
        "batch_rows": BATCH_ROWS,
        "seeing": seeing(model),
        "selection": {**vars(config.selection), "year1_i": config.cuts.year1_i},
        "source": vars(config.source).copy(),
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


def raw_checksums(
    name: str,
    root: str | Path,
    config: SimpleNamespace,
) -> dict[str, str]:
    """Return the raw manifest checksums in source order.

    Arguments
    ---------
    name : str
        Catalogue key, flagship or diffsky.
    root : str | Path
        Data root containing the raw acquisition files.
    config : types.SimpleNamespace
        Settings that name the raw files.

    Returns
    -------
    dict[str, str]
        SHA-256 checksums keyed by source paths relative to the combined manifest.

    Raises
    ------
    ValueError
        A named raw file has no checksum in its folder's manifest.
    """
    combined_manifest = catalogue_path(root, name).with_name("manifest.json")
    records: dict[Path, dict[str, Any]] = {}
    checksums = {}
    for path in raw_paths(name, root, config):
        manifest = path.with_name("manifest.json")
        if manifest not in records:
            records[manifest] = load_manifest(manifest)["files"]
        record = records[manifest].get(portable_source(manifest, path), {})
        checksum = record.get("sha256")
        if checksum is None:
            raise ValueError(
                f"Unverified raw file: {path}. Run python scripts/acquisition/status.py."
            )
        checksums[portable_source(combined_manifest, path)] = checksum
    return checksums


def check_raw_settings(name: str, root: str | Path, config: SimpleNamespace) -> None:
    """Check that the stored raw files of a catalogue were fetched with the present settings.

    Arguments
    ---------
    name : str
        Catalogue key, flagship or diffsky.
    root : str | Path
        Data root containing the raw acquisition files.
    config : types.SimpleNamespace
        Settings that name the raw files and hold the acquisition limit, the Flagship table, columns and boxes and the Diffsky catalogue and columns.

    Raises
    ------
    ValueError
        The catalogue name is unknown, the stored Flagship 2 data query of a patch is not the query of the present settings, a Diffsky shell has no record, or the record of a shell names other acquisition settings than the present ones or none.

    Notes
    -----
    The check reads only manifests and SQL files, so it costs the same for raw files of any size. For Flagship 2 each configured patch must satisfy query_is_current for the data query. For Diffsky the record of every configured shell must satisfy fetched_with, with the patches in settings order and the shells of a patch in ascending step order, and the first that does not is named.
    """
    if name not in CATALOGUES:
        raise ValueError(f"Unknown catalogue: {name}")
    if name == "flagship":
        for patch in config.diffsky.patches:
            folder = flagship_folder(root, config, patch)
            if not query_is_current(config, folder, patch):
                raise ValueError(
                    f"The stored Flagship 2 catalogue of patch {patch} does not answer the data query of the present settings: {folder / "flagship.parquet"}. Run python scripts/acquisition/fetch_flagship.py --fetch."
                )
        return
    for patch in config.diffsky.patches:
        folder = diffsky_folder(root, config, patch)
        records = load_manifest(folder / "manifest.json")["files"]
        for step in sorted(config.diffsky.steps):
            path = folder / f"shell_{step}.parquet"
            record = records.get(path.name)
            if record is None:
                raise ValueError(
                    f"Unverified raw file: {path}. Run python scripts/acquisition/status.py."
                )
            if not fetched_with(record.get("details", {}), config, patch):
                raise ValueError(
                    f"Diffsky shell {step} was fetched with other settings than the present ones, or its record does not hold them: {path}. Run python scripts/acquisition/fetch_diffsky.py --fetch."
                )


def check_catalogue(name: str, root: str | Path, config: SimpleNamespace) -> Path:
    """Return a combined catalogue after checking that it belongs to the present settings.

    Arguments
    ---------
    name : str
        Catalogue key, flagship or diffsky.
    root : str | Path
        Data root containing the combined catalogue and its manifest.
    config : types.SimpleNamespace
        Settings that name the raw files and hold the photometry seeds, area, gold and source limits.

    Returns
    -------
    Path
        Path of the combined HDF5 catalogue.

    Raises
    ------
    ValueError
        The catalogue is missing, differs from its manifest record, was built from other raw files or raw checksums, or was built with other settings.

    Notes
    -----
    A combined catalogue keeps its path when the settings change, so a file built from an earlier build of Diffsky or an earlier box would otherwise be read as the present one. The check reads the combined file once for its checksum and uses only the raw manifests to check its sources.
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
    stored = entry.get("details", {})
    if stored.get("raw_sha256") != raw_checksums(name, root, config):
        raise ValueError(
            "The combined catalogue records no checksums of its raw files, or other "
            f"checksums than the raw manifests hold now: {path}. {remedy}"
        )
    
    # Compare the stored settings with the present ones in their JSON form.
    present = json.loads(json.dumps(preparation_attributes(name, config)))
    changed = [key for key, value in present.items() if stored.get(key) != value]
    if changed:
        raise ValueError(
            "The combined catalogue was built with other settings "
            f"({', '.join(changed)}): {path}. {remedy}"
        )
    return path


def _check_patch_identifiers(
    file: h5py.File,
    table: pd.DataFrame,
    columns: tuple[str, ...],
    offset: int,
) -> None:
    """Check the patch's provider identifiers against the rows already written.

    Arguments
    ---------
    file : h5py.File
        Open HDF5 file holding the earlier patches.
    table : pandas.DataFrame
        Harmonised rows of the patch to append.
    columns : tuple[str, ...]
        Provider identifier fields forming a unique key together.
    offset : int
        Number of rows already written to the file.

    Raises
    ------
    ValueError
        A provider identifier occurs in an earlier patch and in this patch.
    """
    current = table[list(columns)].to_records(index=False)
    current.sort()
    
    # Read only the identifier columns, in chunks of the earlier rows.
    for start in range(0, offset, CHUNK_ROWS):
        stop = min(start + CHUNK_ROWS, offset)
        previous = np.rec.fromarrays(
            [file[column][start:stop] for column in columns], names=columns
        )
        indices = np.searchsorted(current, previous)
        candidates = indices < len(current)
        if np.any(current[indices[candidates]] == previous[candidates]):
            raise ValueError(
                f"The {', '.join(columns)} identifiers occur in more than one patch."
            )


def build_catalogue(
    name: str,
    root: str | Path,
    config: SimpleNamespace,
    command: str,
) -> dict[str, Any]:
    """Prepare and append each patch before publishing the combined catalogue.

    Arguments
    ---------
    name : str
        Catalogue key, flagship or diffsky.
    root : str | Path
        Data root containing raw catalogue files and receiving the combined catalogue.
    config : types.SimpleNamespace
        Catalogue, photometry seeds, area, gold and source settings.
    command : str
        Repository-relative command recorded in the manifest.

    Returns
    -------
    dict[str, Any]
        Attributes written with the catalogue, including gold and shear-check counts and densities in galaxies per square arcminute.

    Raises
    ------
    ValueError
        The settings name no patches, the raw files were fetched with other settings than the present ones, a raw file fails checks, or an identifier is repeated.

    Notes
    -----
    Before anything else reads the data root, check_raw_settings confirms from the manifests and the stored SQL that the raw files were fetched with the present settings. The record of the catalogue names the acquisition limit of the present settings, so raw files of another limit must not be built into it.
    """
    path = catalogue_path(root, name)
    patches = config.diffsky.patches
    if not patches:
        raise ValueError("The catalogue build requires at least one patch.")
    check_raw_settings(name, root, config)
    checksums = raw_checksums(name, root, config)
    model = make_noise_model()
    settings = preparation_attributes(name, config, model)
    area_arcmin2 = config.diffsky.area_deg2 * 3600
    patch_area_arcmin2 = (config.diffsky.area_deg2 / len(patches)) * 3600
    patch_attributes = {}
    cuts: Counter[str] = Counter()
    rows = 0
    
    # Append each prepared patch to the temporary file in settings order.
    path.parent.mkdir(parents=True, exist_ok=True)
    with (
        atomic_path(path) as part,
        h5py.File(part, "w", track_order=True, track_times=False) as file,
    ):
        for patch in patches:
            table = harmonise(name, read_raw(name, root, config, patch), config)
            validate_harmonised(table, name)
            if rows:
                _check_patch_identifiers(file, table, PROVIDER_IDS[name], rows)
            table = observe(table, settings["seeds"][str(patch)], model)
            table = select(lensing_quantities(table, model), config)
            
            # Measure this patch with its own area before writing it.
            patch_cuts = selection_steps(table, config)
            shear_noise = table.loc[shear_check(table, config), "shape_noise"]
            patch_attributes[str(patch)] = {
                "rows": len(table),
                "selection_steps": patch_cuts,
                "density": patch_cuts["resolution"] / patch_area_arcmin2,
                "shear_rows": len(shear_noise),
                "shear_effective_density": effective_density(
                    shear_noise, patch_area_arcmin2
                ),
            }
            table["id"] += rows
            table.insert(1, "patch", np.int16(patch))
            _append_rows(file, table, rows)
            rows += len(table)
            cuts.update(patch_cuts)
            del table, shear_noise
        
        # Equal patch areas make the mean effective density the footprint density.
        shear_rows = sum(metrics["shear_rows"] for metrics in patch_attributes.values())
        shear_effective = sum(
            metrics["shear_effective_density"] for metrics in patch_attributes.values()
        ) / len(patches)
        attributes = {
            "catalogue": name,
            "rows": rows,
            **settings,
            "selection_steps": dict(cuts),
            "density": cuts["resolution"] / area_arcmin2,
            "shear_rows": shear_rows,
            "shear_effective_density": shear_effective,
            "patches": patch_attributes,
        }
        _write_attributes(file, attributes)
    
    # Record the file after the complete catalogue has been published.
    record_file(
        path.with_name("manifest.json"),
        path,
        source=raw_paths(name, root, config),
        command=command,
        row_count=rows,
        details={**attributes, "raw_sha256": checksums},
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
                f"  gold density: {attributes['density']:.3f} "
                "galaxies per square arcminute"
            )
            print(
                f"  below the shear-noise limit: {attributes['shear_rows']:,} rows, "
                f"{attributes['shear_effective_density']:.3f} effective galaxies "
                "per square arcminute",
                flush=True,
            )
            for patch, metrics in attributes["patches"].items():
                print(
                    f"  patch {patch}: {metrics['rows']:,} rows, "
                    f"{metrics['selection_steps']['resolution']:,} gold rows",
                    flush=True,
                )
    except (ValueError, OSError) as error:
        parser.exit(1, f"{' '.join(str(error).splitlines())}\n")
