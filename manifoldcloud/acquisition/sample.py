"""Make and verify deterministic samples of the two stored raw catalogues.

Run python scripts/acquisition/sample.py with --make to write two sample Parquet files, their manifest and a README from the verified raw catalogues of every patch. Run the same command with --verify to check the stored sample files offline, including that they were made from the raw files that the settings name now and with the present settings.
"""

import argparse
from collections.abc import Iterable, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
from numpy.typing import NDArray

from manifoldcloud.acquisition.fetch_diffsky import diffsky_folder
from manifoldcloud.acquisition.fetch_flagship import flagship_folder
from manifoldcloud.acquisition.flagship import IDENTIFIERS
from manifoldcloud.acquisition.status import check_raw_settings
from manifoldcloud.core.config import load, resolve_data_root
from manifoldcloud.core.provenance import (
    atomic_path,
    command_line,
    load_manifest,
    portable_source,
    record_file,
    verified_entry,
    write_text,
)
from manifoldcloud.core.sampling import uniform_from_id

FLAGSHIP_NAME = "flagship_sample.parquet"
DIFFSKY_NAME = "diffsky_sample.parquet"
DEFAULT_FRACTION = 0.01
FOLDER = "sample"
FLAGSHIP_RULE = "random_index < fraction"
DIFFSKY_RULE = "uniform_from_id(gal_id) < fraction"
PROGRAM = "scripts/acquisition/sample.py"


def sample_folder(root: str | Path) -> Path:
    """Return the sample folder directly under the data root.

    Arguments
    ---------
    root : str | pathlib.Path
        Catalogue data root.

    Returns
    -------
    pathlib.Path
        Folder for the sample Parquet files, manifest and README.

    Raises
    ------
    ValueError
        The sample folder is a symbolic link.
    """
    folder = Path(root) / FOLDER
    if folder.is_symlink():
        raise ValueError(f"Sample folder must not be a symbolic link: {FOLDER!r}")
    return folder


def _selected(
    rows: pa.RecordBatch | pa.Table,
    column: str,
    fraction: float,
) -> NDArray[np.bool_]:
    """Mark the rows whose sampling value falls below the requested fraction.

    Arguments
    ---------
    rows : pyarrow.RecordBatch | pyarrow.Table
        Galaxy rows containing the sampling column.
    column : str
        Name of the sampling column. A Diffsky gal_id is hashed to a value in [0, 1), and a Flagship random_index is used directly.
    fraction : float
        Dimensionless upper bound on the sampling value.

    Returns
    -------
    numpy.typing.NDArray[numpy.bool_]
        Selection mask of shape (rows,).
    """
    values = rows[column].to_numpy()
    if column == "gal_id":
        values = uniform_from_id(values)
    return values < fraction


def sample_flagship(path: str | Path, fraction: float) -> pa.Table:
    """Select Flagship rows by random_index.

    Arguments
    ---------
    path : str | pathlib.Path
        Raw Flagship Parquet file.
    fraction : float
        Dimensionless upper bound on the stored random_index.

    Returns
    -------
    pyarrow.Table
        Selected galaxies in ascending order of halo_id and then galaxy_id and in input column order, with the original column types and no schema metadata.

    Notes
    -----
    The data query names no order, so the rows are put in the order in which the build reads them, by the columns of IDENTIFIERS with a stable sort. The sample then does not depend on the order in which CosmoHub returned the rows.
    """
    with pq.ParquetFile(path) as source:
        schema = source.schema_arrow.remove_metadata()
        batches = [
            batch.filter(_selected(batch, "random_index", fraction))
            for batch in source.iter_batches(batch_size=500_000, columns=schema.names)
        ]
    table = pa.Table.from_batches(batches, schema=schema)
    
    # The last key of a lexical sort is the first identifier.
    keys = [table[column].to_numpy() for column in reversed(IDENTIFIERS)]
    return table.take(np.lexsort(keys))


def sample_diffsky(
    folder: str | Path,
    steps: Iterable[int],
    fraction: float,
) -> pa.Table:
    """Select Diffsky rows by the identifier hash.

    Arguments
    ---------
    folder : str | pathlib.Path
        Folder containing the raw Diffsky Parquet files.
    steps : collections.abc.Iterable[int]
        Simulation steps in the order to read their shells.
    fraction : float
        Dimensionless upper bound on the uniform value derived from each gal_id.

    Returns
    -------
    pyarrow.Table
        Selected galaxies in the requested shell order and their original row order within each shell.
    """
    samples = []
    for step in steps:
        with pq.ParquetFile(Path(folder) / f"shell_{step}.parquet") as source:
            table = (
                source.read(columns=source.schema_arrow.names)
                .replace_schema_metadata()
            )
        samples.append(table.filter(_selected(table, "gal_id", fraction)))
    return pa.concat_tables(samples)


def _raw_sources(
    root: str | Path,
    config: SimpleNamespace,
) -> tuple[list[Path], list[Path]]:
    """List the sources of both samples in the order of the configured patches.

    Arguments
    ---------
    root : str | pathlib.Path
        Catalogue data root.
    config : types.SimpleNamespace
        Project settings containing the Diffsky build and patches.

    Returns
    -------
    tuple[list[pathlib.Path], list[pathlib.Path]]
        Flagship Parquet files and Diffsky folders, each in patch order.
    """
    patches = config.diffsky.patches
    flagship = [
        flagship_folder(root, config, patch) / "flagship.parquet" for patch in patches
    ]
    return flagship, [diffsky_folder(root, config, patch) for patch in patches]


def _raw_files(
    root: str | Path,
    config: SimpleNamespace,
) -> tuple[list[Path], list[Path]]:
    """List the raw files that both samples are read from.

    Arguments
    ---------
    root : str | pathlib.Path
        Catalogue data root.
    config : types.SimpleNamespace
        Project settings containing the Diffsky build, patches and simulation steps.

    Returns
    -------
    tuple[list[pathlib.Path], list[pathlib.Path]]
        The Flagship 2 file of each patch, and every configured shell of each patch in the step order of the settings. Patches follow the settings order.
    """
    flagship, folders = _raw_sources(root, config)
    shells = [
        folder / f"shell_{step}.parquet"
        for folder in folders
        for step in config.diffsky.steps
    ]
    return flagship, shells


def _sample_settings(config: SimpleNamespace) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return the settings that the record of each sample holds.

    Arguments
    ---------
    config : types.SimpleNamespace
        Project settings containing the CosmoHub catalogue number, table and columns, the Diffsky build, columns, patches and steps and the acquisition limit in mag.

    Returns
    -------
    tuple[dict[str, Any], dict[str, Any]]
        Settings of the Flagship 2 sample, with catalogue, table, columns, preselection_i, patches and row_order, and of the Diffsky sample, with catalogue, columns, preselection_i, patches and steps. Sequences are lists, as a manifest stores them. The row order is the string halo_id, galaxy_id, as the record of the combined Flagship 2 catalogue holds it.
    """
    limit = config.cuts.preselection_i
    patches = list(config.diffsky.patches)
    flagship = {
        "catalogue": config.flagship.catalogue,
        "table": config.flagship.table,
        "columns": list(config.flagship.columns),
        "preselection_i": limit,
        "patches": patches,
        "row_order": ", ".join(IDENTIFIERS),
    }
    diffsky = {
        "catalogue": config.diffsky.catalogue,
        "columns": list(config.diffsky.columns),
        "preselection_i": limit,
        "patches": patches,
        "steps": list(config.diffsky.steps),
    }
    return flagship, diffsky


def _raw_checksums(
    manifest: Path,
    paths: Iterable[Path],
) -> dict[str, str | None] | None:
    """Read the recorded checksums of raw files from the manifests of their folders.

    Arguments
    ---------
    manifest : pathlib.Path
        Manifest of the sample, which fixes the form of the keys.
    paths : collections.abc.Iterable[pathlib.Path]
        Raw files, each with the manifest of its folder beside it.

    Returns
    -------
    dict[str, str | None] | None
        SHA-256 of the record of each raw file, keyed by its path as the manifest of the sample stores a source. A file without a record has None. The result is None when the manifest of a raw folder is absent.

    Notes
    -----
    Only the manifests are read, so the raw files themselves are not needed.
    """
    records: dict[Path, dict[str, Any]] = {}
    checksums = {}
    for path in paths:
        raw_manifest = path.parent / "manifest.json"
        if raw_manifest not in records:
            if not raw_manifest.is_file():
                return None
            records[raw_manifest] = load_manifest(raw_manifest)["files"]
        record = records[raw_manifest].get(path.name, {})
        checksums[portable_source(manifest, path)] = record.get("sha256")
    return checksums


def _raw_rows(path: Path) -> int:
    """Read the recorded row count of a raw file whose checksum matches.

    Arguments
    ---------
    path : pathlib.Path
        Raw catalogue Parquet file with a manifest beside it.

    Returns
    -------
    int
        Row count recorded for the raw file.

    Raises
    ------
    ValueError
        The manifest cannot be verified or the input file is missing or changed.
    """
    try:
        entry = verified_entry(path.parent / "manifest.json", path)
    except (OSError, ValueError) as error:
        raise ValueError(
            f"Cannot verify {path}. Run python scripts/acquisition/status.py"
        ) from error
    if entry is None:
        raise ValueError(
            f"Missing or changed raw file {path}. "
            "Run python scripts/acquisition/status.py"
        )
    return entry["row_count"]


def _fraction(value: float) -> float:
    """Validate a sampling fraction.

    Arguments
    ---------
    value : float
        Requested dimensionless sampling fraction in (0, 1].

    Returns
    -------
    float
        The validated fraction.

    Raises
    ------
    ValueError
        The value lies outside the allowed interval.
    """
    if not 0 < value <= 1:
        raise ValueError("Sample fraction must be greater than 0 and at most 1")
    return value


def _write_sample(
    path: Path,
    table: pa.Table,
    details: dict[str, Any],
) -> None:
    """Write the sample as Zstandard-compressed Parquet with sampling metadata.

    Arguments
    ---------
    path : pathlib.Path
        Destination path for the Parquet file.
    table : pyarrow.Table
        Selected galaxies with one row per galaxy.
    details : dict[str, Any]
        Sampling rule, dimensionless fraction and number of rows before sampling. Other keys of the record are not written to the file.
    """
    metadata = {
        "sample_rule": details["rule"],
        "sample_fraction": str(details["fraction"]),
        "source_rows": str(details["source_rows"]),
    }
    pq.write_table(table.replace_schema_metadata(metadata), path, compression="zstd")


def _readme(
    config: SimpleNamespace,
    fraction: float,
    flagship_rows: int,
    diffsky_rows: int,
) -> str:
    """Describe the two sample files and their terms of use in Markdown.

    Arguments
    ---------
    config : types.SimpleNamespace
        Project settings with the CosmoHub catalogue number and the Diffsky build, patches and area in square degrees.
    fraction : float
        Dimensionless sampling fraction for both catalogues.
    flagship_rows : int
        Number of rows selected from Flagship.
    diffsky_rows : int
        Number of rows selected from Diffsky.

    Returns
    -------
    str
        Sample README text with the catalogue sources, sampling rules and row counts.
    """
    diffsky = config.diffsky
    patches = ", ".join(map(str, diffsky.patches))
    label = "patch" if len(diffsky.patches) == 1 else "patches"
    return f"""# A sample of the raw ManifoldCloud catalogues

Made by `python scripts/acquisition/sample.py --make`. Each file keeps a fixed fraction ({fraction}) of the rows of the raw catalogue, chosen by a rule that gives the same rows on every machine.

| File | Source | Rule | Rows |
|---|---|---|---|
| `{FLAGSHIP_NAME}` | Euclid Flagship 2, release 1.1, CosmoHub catalogue {config.flagship.catalogue} | `{FLAGSHIP_RULE}` | {flagship_rows:,} |
| `{DIFFSKY_NAME}` | Diffsky `{diffsky.catalogue}` | `{DIFFSKY_RULE}` | {diffsky_rows:,} |

Both cover the same {diffsky.area_deg2} deg² across {label} {patches}. Check the files with `python scripts/acquisition/sample.py --verify`.

## Terms

These files are for use within the project. Do not pass them on or publish them.

Flagship 2 is served by CosmoHub, which asks every user of its data to include this text in the acknowledgements:

> This work has made use of CosmoHub (Tallada et al. 2020; Carretero et al. 2018), developed by PIC (maintained by IFAE and CIEMAT) in collaboration with ICE-CSIC. It received funding from the Spanish government (grant EQC2021-007479-P funded by MCIN/AEI/10.13039/501100011033), the EU NextGeneration/PRTR (PRTR-C17.I1), and the Generalitat de Catalunya.

The Flagship catalogue has its own reference papers, listed on its CosmoHub page. No redistribution licence has been identified for Diffsky.
"""


def make(
    config: SimpleNamespace,
    root: str | Path,
    fraction: float,
    command: str,
) -> None:
    """Verify the raw sources and write both sample files with provenance.

    Arguments
    ---------
    config : types.SimpleNamespace
        Project settings containing the CosmoHub catalogue number, table and columns, the Diffsky catalogue name, columns, patches, area and simulation steps, and the acquisition limit in mag.
    root : str | pathlib.Path
        Data root containing the raw inputs and the sample output folder.
    fraction : float
        Dimensionless sampling fraction in (0, 1].
    command : str
        Command line to record in the sample manifest.

    Raises
    ------
    ValueError
        The fraction is invalid, the destination is a symbolic link, no Diffsky patches or steps are configured, the raw files were fetched with other settings than the present ones, or a raw input fails verification.

    Notes
    -----
    Before any raw file is read, check_raw_settings confirms from the manifests and the stored SQL that the raw files of both catalogues were fetched with the present settings, because the record of a sample names the present settings.
    The record of each sample file holds, beside the sampling rule, the settings that it was made with and the recorded checksum of every raw file read. The schema metadata of the Parquet files hold the sampling rule alone, so the files keep their bytes when a record gains a key.
    """
    fraction = _fraction(fraction)
    destination = sample_folder(root)
    flagship, diffsky = _raw_sources(root, config)
    if not flagship:
        raise ValueError("No Diffsky patches are configured")
    steps = list(config.diffsky.steps)
    if not steps:
        raise ValueError(
            "No Diffsky shells are configured. Run python scripts/acquisition/status.py"
        )
    for name in ("flagship", "diffsky"):
        check_raw_settings(name, root, config)
    flagship_rows = sum(_raw_rows(path) for path in flagship)
    diffsky_rows = sum(
        _raw_rows(folder / f"shell_{step}.parquet")
        for folder in diffsky
        for step in steps
    )
    
    # Select rows from the verified sources in patch order.
    flagship_sample = pa.concat_tables([
        sample_flagship(path, fraction) for path in flagship
    ])
    diffsky_sample = pa.concat_tables([
        sample_diffsky(folder, steps, fraction) for folder in diffsky
    ])
    manifest = destination / "manifest.json"
    flagship_settings, diffsky_settings = _sample_settings(config)
    flagship_files, diffsky_files = _raw_files(root, config)
    flagship_details = {
        "fraction": fraction,
        "rule": FLAGSHIP_RULE,
        "source_rows": flagship_rows,
        "settings": flagship_settings,
        "raw_sha256": _raw_checksums(manifest, flagship_files),
    }
    diffsky_details = {
        "fraction": fraction,
        "rule": DIFFSKY_RULE,
        "source_rows": diffsky_rows,
        "settings": diffsky_settings,
        "raw_sha256": _raw_checksums(manifest, diffsky_files),
    }
    
    # Prepare both files before publishing either one.
    flagship_output, diffsky_output = (
        destination / FLAGSHIP_NAME,
        destination / DIFFSKY_NAME,
    )
    with (
        atomic_path(flagship_output) as flagship_part,
        atomic_path(diffsky_output) as diffsky_part,
    ):
        _write_sample(flagship_part, flagship_sample, flagship_details)
        _write_sample(diffsky_part, diffsky_sample, diffsky_details)
    
    # Record the published files and describe the sample.
    for output, source, sample, details in (
        (flagship_output, flagship, flagship_sample, flagship_details),
        (diffsky_output, diffsky, diffsky_sample, diffsky_details),
    ):
        record_file(
            manifest,
            output,
            source=source,
            command=command,
            row_count=sample.num_rows,
            details=details,
        )
        print(f"{output.name}: {sample.num_rows:,} rows")
    write_text(
        destination / "README.md",
        _readme(config, fraction, flagship_sample.num_rows, diffsky_sample.num_rows),
    )


def _verify_file(
    path: Path,
    columns: Iterable[str],
    column: str,
    rule: str,
    sources: list[Path],
    settings: dict[str, Any],
    raw_files: list[Path],
) -> int:
    """Verify the record, the metadata and the sampled rows of one Parquet file.

    Arguments
    ---------
    path : pathlib.Path
        Sample Parquet file with a manifest beside it.
    columns : collections.abc.Iterable[str]
        Expected columns in file order.
    column : str
        Column used to compute each row's sampling value.
    rule : str
        Sampling rule expected in the manifest details.
    sources : list[pathlib.Path]
        Raw files or folders that the settings name now, in patch order. They need not exist.
    settings : dict[str, Any]
        Settings that the record of a sample made now would hold, from _sample_settings.
    raw_files : list[pathlib.Path]
        Raw files that a sample made now would be read from. They need not exist.

    Returns
    -------
    int
        Verified row count.

    Raises
    ------
    ValueError
        The checksum, source, settings, raw checksums, schema, row count or sampling rule fails verification.

    Notes
    -----
    A record whose settings differ from the present ones, or that holds none, is refused. The recorded checksums of the raw files are compared with the records of the raw manifests when the manifest of every raw folder that the settings name exists. When a raw manifest is absent this comparison is left out, so a sample can be verified on a machine without the raw files.
    """
    manifest = path.parent / "manifest.json"
    entry = verified_entry(manifest, path)
    if entry is None:
        raise ValueError("missing or changed since sampling")
    stored = entry["source"]
    if isinstance(stored, str):
        stored = [stored]
    if stored != portable_source(manifest, sources):
        raise ValueError(
            "made from other raw files than the settings name now. "
            "Run python scripts/acquisition/sample.py --make"
        )
    details = entry["details"]
    if details.get("settings") != settings:
        raise ValueError(
            "made with other settings than the present ones. "
            "Run python scripts/acquisition/sample.py --make"
        )
    present = _raw_checksums(manifest, raw_files)
    if present is not None and details.get("raw_sha256") != present:
        raise ValueError(
            "made from raw files with other checksums than the raw manifests hold now. "
            "Run python scripts/acquisition/sample.py --make"
        )
    fraction = _fraction(details["fraction"])
    if details["rule"] != rule:
        raise ValueError("sampling rule differs from the expected rule")
    
    # Verify the schema and selections against the recorded rule.
    with pq.ParquetFile(path) as source:
        schema = source.schema_arrow
        if source.metadata.num_rows != entry["row_count"]:
            raise ValueError("row count differs from the manifest")
        if schema.names != list(columns):
            raise ValueError("columns differ from the expected columns")
        if b"comments" in (schema.metadata or {}):
            raise ValueError("schema contains a comments entry")
        if not _selected(source.read(columns=[column]), column, fraction).all():
            raise ValueError("one or more rows break the sampling rule")
    return entry["row_count"]


def verify(config: SimpleNamespace, root: str | Path) -> bool:
    """Check both sample files against their manifest and sampling rules.

    Arguments
    ---------
    config : types.SimpleNamespace
        Project settings containing the CosmoHub catalogue number, table and columns, the Diffsky catalogue name, columns, patches and steps, and the acquisition limit in mag.
    root : str | pathlib.Path
        Data root containing the sample folder. The raw files need not be present.

    Returns
    -------
    bool
        True when both files pass their checks.

    Raises
    ------
    ValueError
        The sample folder is a symbolic link.

    Notes
    -----
    A sample made with other settings than the present ones, or whose record holds none, fails. The checksums of the raw files are compared with the raw manifests only where the manifest of every raw folder exists, so a sample can be verified on a machine without the raw files.
    """
    directory = sample_folder(root)
    flagship, diffsky = _raw_sources(root, config)
    flagship_settings, diffsky_settings = _sample_settings(config)
    flagship_files, diffsky_files = _raw_files(root, config)
    complete = True
    for name, columns, column, rule, sources, settings, raw_files in (
        (
            FLAGSHIP_NAME,
            config.flagship.columns,
            "random_index",
            FLAGSHIP_RULE,
            flagship,
            flagship_settings,
            flagship_files,
        ),
        (
            DIFFSKY_NAME,
            [*config.diffsky.columns, "is_synthetic", "step"],
            "gal_id",
            DIFFSKY_RULE,
            diffsky,
            diffsky_settings,
            diffsky_files,
        ),
    ):
        try:
            rows = _verify_file(
                directory / name,
                columns,
                column,
                rule,
                sources,
                settings,
                raw_files,
            )
        except (OSError, ValueError, KeyError, TypeError) as error:
            print(f"{name}: {error}")
            complete = False
        else:
            print(f"{name}: {rows:,} rows verified")
    if complete:
        print("Sample verified.")
    return complete


def main(argv: Sequence[str] | None = None) -> None:
    """Run the offline sample command.

    Arguments
    ---------
    argv : collections.abc.Sequence[str] | None, default None
        Command-line arguments without the script name. None reads the process arguments.

    Raises
    ------
    SystemExit
        Making or verifying the sample fails or argparse handles a help or usage request.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--data-root",
        type=Path,
        help="Folder for catalogue data (default: outputs/data)",
    )
    parser.add_argument(
        "--fraction",
        type=float,
        default=DEFAULT_FRACTION,
        help="Sample fraction (default: 0.01)",
    )
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument(
        "--make",
        action="store_true",
        help="Make a sample from verified local raw files",
    )
    action.add_argument(
        "--verify",
        action="store_true",
        help="Verify the sample offline",
    )
    args = parser.parse_args(argv)
    try:
        fraction = _fraction(args.fraction)
        config = load()
        root = resolve_data_root(args.data_root, config)
        if args.make:
            make(config, root, fraction, command_line(PROGRAM, argv))
        elif not verify(config, root):
            parser.exit(1)
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")
