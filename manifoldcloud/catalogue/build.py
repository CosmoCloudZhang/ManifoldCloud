"""Build the combined Flagship and Diffsky HDF5 catalogues from local raw data."""

import argparse
import fcntl
import json
from pathlib import Path

import h5py
import pandas as pd

from manifoldcloud.catalogue.harmonise import BANDS, CATALOGUES, harmonise, raw_paths, read_raw, validate_harmonised
from manifoldcloud.catalogue.noise import BATCH_ROWS, make_noise_model, observe
from manifoldcloud.catalogue.selection import (
    BULGE_RADIUS_FACTOR, DISK_RADIUS_FACTOR, INTRINSIC_SHAPE_NOISE, SHAPE_COEFFICIENTS,
    effective_density, lensing_quantities, seeing, select, selection_steps,
)
from manifoldcloud.catalogue.sizes import SIZE_RULE
from manifoldcloud.core.config import load, resolve_data_root
from manifoldcloud.core.provenance import atomic_path, command_line, record_file


PROGRAM = "scripts/build_catalogue.py"
CHUNK_ROWS = 262_144


def catalogue_path(root, name):
    """Return the path of a combined catalogue under the data root."""
    if name not in CATALOGUES:
        raise ValueError(f"Unknown catalogue: {name}")
    return Path(root) / "catalogue" / f"{name}.hdf5"


def write_catalogue(path, table, attributes):
    """Publish an HDF5 file with compressed datasets at the root."""
    with atomic_path(path) as part, h5py.File(part, "w", track_order=True, track_times=False) as file:
        for column in table.columns:
            file.create_dataset(
                column, data=table[column].to_numpy(), chunks=(CHUNK_ROWS,),
                maxshape=(max(len(table), CHUNK_ROWS),), compression="gzip", compression_opts=4,
                shuffle=True, track_times=False,
            )
        for key, value in attributes.items():
            file.attrs[key] = json.dumps(value, allow_nan=False) if isinstance(value, (dict, list)) else value


def read_catalogue(path, columns=None):
    """Read all columns or a requested projection into a pandas table."""
    with h5py.File(path, "r") as file:
        root = file["/"]
        names = root.keys() if columns is None else columns
        return pd.DataFrame({name: root[name][:] for name in names}, copy=False)


def read_attributes(path):
    """Return the file attributes, with structured values stored as JSON text."""
    with h5py.File(path, "r") as file:
        return dict(file.attrs)


def build_catalogue(name, root, config, command):
    """Run the three preparation stages, write the HDF5 file and record it."""
    path = catalogue_path(root, name)
    table = harmonise(name, read_raw(name, root, config), config)
    validate_harmonised(table, name)
    seed = getattr(config.seeds, f"noise_{name}")
    model = make_noise_model()
    table = observe(table, seed, model)
    table = select(lensing_quantities(table, model), config)
    cuts = selection_steps(table, config)
    area_deg2 = config.diffsky.area_deg2
    area_arcmin2 = area_deg2 * 3600
    settings = {
        key: getattr(model.params, key) for key in (
            "nYrObs", "extendedType", "majorCol", "minorCol", "sigLim", "ndMode", "absFlux", "decorrelate",
        )
    }
    a, b, c = SHAPE_COEFFICIENTS
    attributes = {
        "catalogue": name,
        "rows": len(table),
        "size_rule": SIZE_RULE,
        "noise_model": {"class": "photerr.LsstErrorModel", **settings,
                        "renameDict": {band: f"mag_{band}" for band in BANDS}},
        "seed": seed,
        "batch_rows": BATCH_ROWS,
        "seeing": seeing(model),
        "selection": {**vars(config.selection), "year1_i": config.cuts.year1_i},
        "coefficients": {"a": a, "b": b, "c": c, "disk_radius_factor": DISK_RADIUS_FACTOR,
                         "bulge_radius_factor": BULGE_RADIUS_FACTOR, "intrinsic_shape_noise": INTRINSIC_SHAPE_NOISE},
        "area_deg2": area_deg2,
        "selection_steps": cuts,
        "density": cuts["shape_noise"] / area_arcmin2,
        "effective_density": effective_density(table.loc[table["sample"], "shape_noise"], area_arcmin2),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    # Keep a concurrent rebuild from replacing the file before its digest is recorded.
    with path.with_name(f".{path.name}.lock.part").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        write_catalogue(path, table, attributes)
        record_file(path.with_name("manifest.json"), path, source=raw_paths(name, root, config),
                    command=command, row_count=len(table), details=attributes)
    return attributes


def main(argv=None):
    """Run the combined catalogue build command."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, help="Folder for catalogue data (default: outputs/data)")
    parser.add_argument("--catalogue", choices=(*CATALOGUES, "both"), default="both")
    args = parser.parse_args(argv)
    try:
        config = load()
        root = resolve_data_root(args.data_root, config)
        command = command_line(PROGRAM, argv)
        for name in CATALOGUES if args.catalogue == "both" else (args.catalogue,):
            attributes = build_catalogue(name, root, config, command)
            print(f"{name}: {attributes['rows']:,} rows", flush=True)
            for criterion, count in attributes["selection_steps"].items():
                print(f"  {criterion}: {count:,} rows")
            print(f"  sample density: {attributes['density']:.3f} galaxies per square arcminute")
            print(f"  effective density: {attributes['effective_density']:.3f} galaxies per square arcminute", flush=True)
    except (ValueError, OSError) as error:
        parser.exit(1, f"{' '.join(str(error).splitlines())}\n")
