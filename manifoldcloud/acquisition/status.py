"""Report which acquired files are present and still match their recorded checksums.

The check is offline. It reads every stored file once to recompute its SHA-256, so it answers "is the raw data complete and unchanged?" before any later step.

Run python scripts/acquisition/status.py to compare the stored raw files with their manifests and print the verified and missing files for each patch of each catalogue.

The module also holds check_raw_settings, with which the build refuses raw files that were fetched with other settings than the present ones.
"""

import argparse
from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace

from manifoldcloud.acquisition.diffsky import curves_location
from manifoldcloud.acquisition.fetch_diffsky import (
    diffsky_folder,
    fetched_with,
    other_settings_message,
    stored_shell,
)
from manifoldcloud.acquisition.fetch_flagship import flagship_folder, query_is_current
from manifoldcloud.core.config import check_diffsky, load, resolve_data_root
from manifoldcloud.core.provenance import load_manifest, verified_entry

FLAGSHIP_FILES = {
    "count query": "count_query.sql",
    "data query": "query.sql",
    "count result": "counts.parquet",
    "catalogue": "flagship.parquet",
}


def diffsky_status(
    root: str | Path,
    config: SimpleNamespace,
    patch: int,
) -> dict[str, Path | list[int] | int | bool]:
    """Check which Diffsky files of a patch match their recorded checksums and the present settings.

    Arguments
    ---------
    root : str | pathlib.Path
        Catalogue data root.
    config : types.SimpleNamespace
        Project settings containing the Diffsky catalogue name, simulation steps and columns and the acquisition limit.
    patch : int
        Diffsky patch number.

    Returns
    -------
    dict[str, pathlib.Path | list[int] | int | bool]
        Raw folder, verified and missing shell steps, verified galaxy count, whether the transmission curves verify and, as other_settings, the steps whose file matches its checksum and whose record names other acquisition settings than the present ones or none.
    """
    check_diffsky(config, patch)
    folder = diffsky_folder(root, config, patch)
    verified, other, rows = [], [], 0
    for step in config.diffsky.steps:
        entry, usable = stored_shell(config, folder, patch, step)
        if entry:
            verified.append(step)
            rows += entry["row_count"]
            if not usable:
                other.append(step)
    curves = curves_location(folder, config.diffsky.catalogue)
    return {
        "folder": folder,
        "verified": verified,
        "missing": [step for step in config.diffsky.steps if step not in verified],
        "rows": rows,
        "curves": verified_entry(folder / "manifest.json", curves) is not None,
        "other_settings": other,
    }


def flagship_status(
    root: str | Path,
    config: SimpleNamespace,
    patch: int,
) -> dict[str, Path | list[str] | int | bool | None]:
    """Check which Flagship files of a patch match their recorded checksums and the present settings.

    Arguments
    ---------
    root : str | pathlib.Path
        Catalogue data root.
    config : types.SimpleNamespace
        Project settings containing the configured patches and the table, columns, boxes and acquisition limit of the data query.
    patch : int
        Diffsky patch number that names the Flagship folder.

    Returns
    -------
    dict[str, pathlib.Path | list[str] | int | bool | None]
        Raw folder, labels of verified and missing files, the galaxy count if the catalogue verifies and whether the data query (current) and count query (count_current) match the present settings and precede their results. None marks an unavailable count.
    """
    folder = flagship_folder(root, config, patch)
    manifest = folder / "manifest.json"
    entries = {
        label: verified_entry(manifest, folder / name)
        for label, name in FLAGSHIP_FILES.items()
    }
    catalogue = entries["catalogue"]
    return {
        "folder": folder,
        "verified": [label for label, entry in entries.items() if entry],
        "missing": [label for label, entry in entries.items() if not entry],
        "rows": catalogue["row_count"] if catalogue else None,
        "current": query_is_current(config, folder, patch),
        "count_current": query_is_current(config, folder, patch, count=True),
    }


def check_raw_settings(name: str, root: str | Path, config: SimpleNamespace) -> None:
    """Check that the stored raw files of a catalogue were fetched with the present settings.

    Arguments
    ---------
    name : str
        Catalogue key, flagship or diffsky.
    root : str | pathlib.Path
        Data root containing the raw acquisition files.
    config : types.SimpleNamespace
        Settings that name the raw files and hold the acquisition limit, the Flagship table, columns and boxes and the Diffsky catalogue and columns.

    Raises
    ------
    ValueError
        The catalogue name is unknown, the stored Flagship 2 data query of a patch is not the query of the present settings, a Diffsky shell has no record, or the record of a shell names other acquisition settings than the present ones or none.

    Notes
    -----
    The check reads only manifests and SQL files, so it costs the same for raw files of any size. The build calls it before it reads a raw file. For Flagship 2 each configured patch must satisfy query_is_current for the data query. For Diffsky the record of every configured shell must satisfy fetched_with, with the patches in settings order and the shells of a patch in ascending step order, and the first that does not is named.
    """
    if name == "flagship":
        for patch in config.diffsky.patches:
            folder = flagship_folder(root, config, patch)
            if not query_is_current(config, folder, patch):
                raise ValueError(
                    f"The stored Flagship 2 catalogue of patch {patch} does not answer the data query of the present settings: {folder / "flagship.parquet"}. Run python scripts/acquisition/fetch_flagship.py --fetch."
                )
        return
    if name != "diffsky":
        raise ValueError(f"Unknown catalogue: {name}")
    check_diffsky(config)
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
                raise ValueError(other_settings_message(step, path))


def report(root: str | Path, config: SimpleNamespace) -> bool:
    """Print the acquisition status for every patch of both catalogues.

    Arguments
    ---------
    root : str | pathlib.Path
        Data root containing the raw files and their manifests.
    config : types.SimpleNamespace
        Project settings containing the Diffsky catalogue name, patches and simulation steps.

    Returns
    -------
    bool
        True when all Flagship files, Diffsky shells and transmission curves match their checksums, every shell was fetched with the present settings and both stored Flagship queries match the present settings and precede their results.
    """
    check_diffsky(config)
    print(f"Data root: {root}")
    patches = config.diffsky.patches
    steps = len(config.diffsky.steps)
    complete = True
    for patch in patches:
        # Report the Diffsky shells and curves.
        diffsky = diffsky_status(root, config, patch)
        print(
            f"Diffsky {config.diffsky.catalogue} patch {patch}: "
            f"{len(diffsky["verified"])} of {steps} shells verified, "
            f"{diffsky["rows"]:,} rows"
        )
        if diffsky["missing"]:
            missing = ", ".join(map(str, diffsky["missing"]))
            print(f"  missing or changed steps: {missing}")
        if diffsky["other_settings"]:
            other = ", ".join(map(str, diffsky["other_settings"]))
            print(f"  fetched with other settings: {other}")
        curves = "verified" if diffsky["curves"] else "missing or changed"
        print(f"  transmission curves: {curves}")
        
        # Report the Flagship queries and results.
        flagship = flagship_status(root, config, patch)
        rows = f", {flagship["rows"]:,} rows" if flagship["rows"] is not None else ""
        print(
            f"Flagship 2 patch {patch}: {len(flagship["verified"])} of "
            f"{len(FLAGSHIP_FILES)} files verified{rows}"
        )
        if flagship["missing"]:
            print(f"  missing or changed: {", ".join(flagship["missing"])}")
        stale = "catalogue" in flagship["verified"] and not flagship["current"]
        if stale:
            print("  the stored data query is not the query of the present settings")
        stale_count = "count result" in flagship["verified"] and not flagship["count_current"]
        if stale_count:
            print("  the stored count query differs from the settings or is newer than its result")
        if (
            diffsky["missing"]
            or diffsky["other_settings"]
            or not diffsky["curves"]
            or flagship["missing"]
            or stale
            or stale_count
        ):
            complete = False
    
    print("Acquisition complete." if complete else "Acquisition incomplete.")
    return complete


def main(argv: Sequence[str] | None = None) -> None:
    """Run the acquisition status command.

    Arguments
    ---------
    argv : collections.abc.Sequence[str] | None, default None
        Command-line arguments without the script name. None reads the process arguments.

    Raises
    ------
    SystemExit
        Exit with a status of 0 for complete acquisition or 1 for incomplete acquisition or failed verification. Argparse handles help and usage errors.
    """
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--data-root",
        type=Path,
        help="Folder for catalogue data (default: outputs/data)",
    )
    args = parser.parse_args(argv)
    try:
        config = load()
        complete = report(resolve_data_root(args.data_root, config), config)
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    parser.exit(0 if complete else 1)


if __name__ == "__main__":
    main()
