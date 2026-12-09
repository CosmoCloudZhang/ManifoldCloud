"""Acquire the Flagship counts and catalogue from CosmoHub and verify the stored rows.

The script signs in to CosmoHub's web API, submits the SQL, waits for the query and downloads its Parquet result. It leaves counts.parquet, flagship.parquet, the SQL and manifest.json under raw/flagship2/patch_<number>/ in the data root, named after the Diffsky patch whose footprint the box shares. A result that is already stored and matches its checksum is not queried again. The e-mail and password are asked for at a prompt and are never stored.

Run python scripts/acquisition/fetch_flagship.py with --check, --fetch, --verify or --columns. Add --patch N to act on one patch, or omit it to act on all patches in settings order. A run over several patches signs in once if it needs CosmoHub and keeps the session for those patches. The catalogue settings supply the table, columns, boxes and magnitude cut.
"""

import argparse
import os
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from getpass import getpass
from math import isfinite
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pyarrow.parquet as pq

from manifoldcloud.acquisition.cosmohub import CosmoHubClient, CosmoHubError
from manifoldcloud.acquisition.flagship import (
    I_FLUX,
    box_area_deg2,
    build_count_query,
    build_data_query,
    count_cuts,
    count_label,
    flagship_box,
)
from manifoldcloud.core.config import load, resolve_data_root
from manifoldcloud.core.logs import setup_logging
from manifoldcloud.core.provenance import (
    atomic_path,
    command_line,
    load_manifest,
    portable_source,
    record_file,
    verified_entry,
    write_json,
    write_text,
)

PROGRAM = "scripts/acquisition/fetch_flagship.py"
SOURCE = "CosmoHub catalogue 353 (Euclid Flagship 2)"
PRIVATE_KEYS = {
    "authorization",
    "cookie",
    "e_mail",
    "email",
    "password",
    "token",
    "x_token",
    "access_token",
    "refresh_token",
    "user_email",
    "username",
}
# Galaxies per square degree at i < 25.3, from the Flagship counts in the pipeline plan.
REFERENCE_CUT = 25.3
REFERENCE_DENSITY = 192_700
DENSITY_TOLERANCE = 0.10
# Largest difference in square degrees between the area of the box and the area in the settings. The settings give the bounds of the box and the area to four decimals.
AREA_TOLERANCE = 0.001


def flagship_folder(root: Path | str, config: SimpleNamespace, patch: int) -> Path:
    """Return the folder that holds the Flagship queries and their results.

    Arguments
    ---------
    root : Path | str
        Catalogue data root.
    config : SimpleNamespace
        Settings with the Diffsky patch numbers.
    patch : int
        Diffsky patch number whose footprint the box shares.

    Returns
    -------
    Path
        Folder of the Flagship box, named after that patch, under the raw data directory.

    Raises
    ------
    ValueError
        The patch is missing from the settings.
    """
    if patch not in config.diffsky.patches:
        raise ValueError(f"Patch {patch} is not in the settings.")
    return Path(root) / "raw" / "flagship2" / f"patch_{patch}"


def check_footprint(config: SimpleNamespace) -> float:
    """Confirm that the Flagship boxes cover the configured area patch by patch.

    Arguments
    ---------
    config : SimpleNamespace
        Settings with the bounds of the Flagship boxes in degrees and the total area in square degrees.

    Returns
    -------
    float
        Sum of the box areas in square degrees.

    Raises
    ------
    ValueError
        The patches or their boxes are missing, a box area or their total differs from its expected area by more than AREA_TOLERANCE, or the boxes of two patches overlap in an area.

    Notes
    -----
    Two boxes overlap when their intervals of right ascension overlap in more than a point and their intervals of declination do too. Boxes that share an edge do not overlap.
    """
    patches = config.diffsky.patches
    if not patches or len(patches) != len(set(patches)):
        raise ValueError(
            "The settings must name a nonempty list of distinct Diffsky patches."
        )
    expected_total = config.diffsky.area_deg2
    if not isfinite(expected_total) or expected_total <= 0:
        raise ValueError("diffsky.area_deg2 must be finite and positive.")
    expected_area = expected_total / len(patches)
    
    # Check each box and the total so that all reported densities use the right area.
    total = 0.0
    for patch in patches:
        area = box_area_deg2(flagship_box(config, patch))
        if not isfinite(area) or abs(area - expected_area) > AREA_TOLERANCE:
            raise ValueError(
                f"The Flagship box for patch {patch} covers {area:.4f} deg^2, but "
                f"diffsky.area_deg2 per patch is {expected_area:.4f}. Both catalogues "
                "must cover the same sky: correct config/default.toml."
            )
        total += area
    if abs(total - expected_total) > AREA_TOLERANCE:
        raise ValueError(
            f"The Flagship boxes cover {total:.4f} deg^2, but diffsky.area_deg2 is "
            f"{expected_total}. Both catalogues must cover the same sky: "
            "correct config/default.toml."
        )
    
    # Refuse two boxes that cover a part of the sky twice.
    boxes = [(patch, flagship_box(config, patch)) for patch in patches]
    for number, (first, one) in enumerate(boxes):
        for second, other in boxes[number + 1:]:
            if (
                max(one.ra_min, other.ra_min) < min(one.ra_max, other.ra_max)
                and max(one.dec_min, other.dec_min) < min(one.dec_max, other.dec_max)
            ):
                raise ValueError(
                    f"The Flagship boxes of patches {first} and {second} overlap. Both catalogues must cover each part of the sky once: correct config/default.toml."
                )
    return total


def _public_metadata(value: Any) -> Any:
    """Remove private fields recursively from a CosmoHub JSON response.

    Arguments
    ---------
    value : Any
        JSON object, array or scalar from the service.

    Returns
    -------
    Any
        Metadata with private keys removed from every object.
    """
    if isinstance(value, dict):
        return {
            key: _public_metadata(item)
            for key, item in value.items()
            if key.casefold().replace("-", "_") not in PRIVATE_KEYS
        }
    if isinstance(value, list):
        return [_public_metadata(item) for item in value]
    return value


def _column_names(metadata: Any) -> set[str]:
    """Extract names from the column information in CosmoHub metadata.

    Arguments
    ---------
    metadata : Any
        Decoded CosmoHub JSON, which may contain a columns or fields entry at the top level or inside a nested object.

    Returns
    -------
    set[str]
        Names reported by CosmoHub, or an empty set if no column information is present.
    """
    if not isinstance(metadata, dict):
        return set()
    for key in ("columns", "fields"):
        columns = metadata.get(key)
        if isinstance(columns, dict):
            return set(columns)
        if isinstance(columns, list):
            return {
                item
                if isinstance(item, str)
                else item.get("name", item.get("column_name"))
                for item in columns
                if isinstance(item, (str, dict))
            } - {None}
    
    # Look for the column information in a nested catalogue object.
    for key in ("catalog", "catalogue", "data", "schema"):
        names = _column_names(metadata.get(key))
        if names:
            return names
    return set()


def _required_columns(config: SimpleNamespace, count: bool) -> list[str]:
    """List the columns required in a Flagship query result.

    Arguments
    ---------
    config : SimpleNamespace
        Loaded settings with the requested Flagship catalogue columns.
    count : bool
        Use the count query's aggregates when true and the configured columns otherwise.

    Returns
    -------
    list[str]
        Names of all required columns.
    """
    if count:
        return [
            "n_all",
            "n_kind_01",
            *(
                f"{count_label(cut)}{suffix}"
                for cut in count_cuts(config.cuts.preselection_i)
                for suffix in ("", "_kind_01")
            ),
        ]
    return config.flagship.columns


def _validate_parquet(path: Path, config: SimpleNamespace, count: bool) -> int:
    """Check a Flagship result's Parquet schema and report its row count.

    Arguments
    ---------
    path : Path
        Downloaded Parquet result.
    config : SimpleNamespace
        Loaded settings with the required columns for the data query.
    count : bool
        Check the aggregate columns and require one row when true.

    Returns
    -------
    int
        Number of rows reported by the Parquet metadata.

    Raises
    ------
    ValueError
        The file is unreadable, lacks a required column or has an invalid aggregate row count.
    """
    try:
        result = pq.ParquetFile(path)
        missing = set(_required_columns(config, count)) - set(result.schema_arrow.names)
        rows = result.metadata.num_rows
    except (OSError, ValueError):
        raise ValueError(
            "The Flagship result could not be opened as Parquet."
        ) from None
    if missing:
        raise ValueError(
            f"The Flagship result is missing required columns: {', '.join(sorted(missing))}"
        )
    if count and rows != 1:
        raise ValueError("The Flagship count result must contain a single row.")
    return rows


def _query(config: SimpleNamespace, patch: int, count: bool) -> str:
    """Construct the SQL for the box of a configured patch.

    Arguments
    ---------
    config : SimpleNamespace
        Loaded table, projected columns, sky bounds and magnitude cut.
    patch : int
        Diffsky patch number of the box to query.
    count : bool
        Build the aggregate query when true and the data query otherwise.

    Returns
    -------
    str
        SQL ready to send to CosmoHub.
    """
    catalogue = config.flagship
    box = flagship_box(config, patch)
    if count:
        return build_count_query(catalogue.table, [box], config.cuts.preselection_i)
    return build_data_query(
        catalogue.table,
        catalogue.columns,
        [box],
        i_limit=config.cuts.preselection_i,
    )


def _files(folder: Path, count: bool) -> tuple[Path, Path]:
    """Return the paths of the SQL and of its result.

    Arguments
    ---------
    folder : Path
        Directory holding the Flagship queries and results.
    count : bool
        Choose filenames for the count query when true and the data query otherwise.

    Returns
    -------
    tuple[Path, Path]
        Paths to the SQL text and the Parquet result, in that order.
    """
    if count:
        return folder / "count_query.sql", folder / "counts.parquet"
    return folder / "query.sql", folder / "flagship.parquet"


def query_is_current(
    config: SimpleNamespace,
    folder: Path,
    patch: int,
    count: bool = False,
) -> bool:
    """Tell whether the stored SQL is the query of the present settings and its result was recorded after it.

    Arguments
    ---------
    config : SimpleNamespace
        Settings used to reconstruct the current query.
    folder : Path
        Directory holding the Flagship queries, results and manifest.
    patch : int
        Diffsky patch number of the box to query.
    count : bool, default False
        Check the count query when true and the data query otherwise.

    Returns
    -------
    bool
        Whether the SQL file matches its recorded checksum, its text is the query of the present settings, the result file has a record in the manifest and the record of the SQL is not newer than the record of the result.

    Notes
    -----
    The check reads the SQL file and the manifest and does not read the result file, so it costs the same for a catalogue of any size. The result needs a manifest timestamp at least as recent as the SQL, so an interrupted new query cannot reuse an earlier result.
    """
    manifest = folder / "manifest.json"
    query, output = _files(folder, count)
    sent = verified_entry(manifest, query)
    result = load_manifest(manifest)["files"].get(portable_source(manifest, output))
    return bool(
        sent
        and result
        and query.read_text(encoding="utf-8") == _query(config, patch, count)
        and datetime.fromisoformat(sent["utc_time"])
        <= datetime.fromisoformat(result["utc_time"])
    )


def _stored(config: SimpleNamespace, folder: Path, patch: int, count: bool) -> bool:
    """Tell whether the result of the present query is stored and matches its checksum.

    Arguments
    ---------
    config : SimpleNamespace
        Settings used to reconstruct the current query.
    folder : Path
        Directory holding the Flagship queries, results and manifest.
    patch : int
        Diffsky patch number of the box to query.
    count : bool
        Check the aggregate result when true and the data result otherwise.

    Returns
    -------
    bool
        Whether both files match their recorded checksums and the SQL matches the current settings.

    Notes
    -----
    The SQL is tested by query_is_current, which also requires that the result was recorded after it. This function adds the checksum of the result file.
    """
    _, output = _files(folder, count)
    return query_is_current(config, folder, patch, count) and (
        verified_entry(folder / "manifest.json", output) is not None
    )


def _save_query(
    config: SimpleNamespace,
    folder: Path,
    patch: int,
    command: str,
    count: bool,
) -> tuple[Path, str]:
    """Write the SQL to disk and record it in the manifest.

    Arguments
    ---------
    config : SimpleNamespace
        Settings used to construct the query.
    folder : Path
        Directory for the Flagship query and manifest.
    patch : int
        Diffsky patch number of the box to query.
    command : str
        Repository-relative command invocation to record in the manifest.
    count : bool
        Save the count query when true and the data query otherwise.

    Returns
    -------
    tuple[Path, str]
        Path to the saved file and the SQL that it contains.
    """
    sql = _query(config, patch, count)
    query, _ = _files(folder, count)
    write_text(query, sql)
    record_file(
        folder / "manifest.json",
        query,
        source=SOURCE,
        command=command,
        row_count=None,
        raw=True,
    )
    return query, sql


def _save_result(
    config: SimpleNamespace,
    folder: Path,
    patch: int,
    command: str,
    count: bool,
    writer: Callable[[Path], object],
) -> None:
    """Validate and publish a downloaded result, then record it in the manifest.

    Arguments
    ---------
    config : SimpleNamespace
        Settings used to validate the Parquet result and report the counts.
    folder : Path
        Directory for the Parquet result and manifest.
    patch : int
        Diffsky patch number of the box that was queried.
    command : str
        Repository-relative command invocation to record in the manifest.
    count : bool
        Save and report the aggregate result when true, or save the data result otherwise.
    writer : Callable[[Path], object]
        Function that writes the downloaded result to the temporary path it receives.
    """
    _, output = _files(folder, count)
    with atomic_path(output) as part:
        writer(part)
        rows = _validate_parquet(part, config, count)
    
    # Record the published result and report the count query's findings.
    record_file(
        folder / "manifest.json",
        output,
        source=SOURCE,
        command=command,
        row_count=rows,
        raw=True,
    )
    print(f"Saved {rows:,} rows to {output}")
    if count:
        report_counts(config, output, patch)


def report_counts(config: SimpleNamespace, path: Path, patch: int) -> None:
    """Show the counts and what they predict for the data query, before it is run.

    Arguments
    ---------
    config : SimpleNamespace
        Settings with the magnitude cut in mag and box bounds in degrees.
    path : Path
        Parquet file containing the single aggregate row from the count query.
    patch : int
        Diffsky patch number of the box that was queried.

    Notes
    -----
    The count at i < REFERENCE_CUT comes from the count query, which measures that limit whatever the acquisition limit. The density is therefore compared with the reference at every acquisition limit.
    """
    (row,) = pq.read_table(path).to_pylist()
    for name, value in row.items():
        print(
            f"  {name}: {value:,}" if isinstance(value, int) else f"  {name}: {value}"
        )
    
    # Compare the selected counts with the reference density.
    expected = row.get(f"{count_label(config.cuts.preselection_i)}_kind_01")
    bright = row.get(f"{count_label(REFERENCE_CUT)}_kind_01")
    if not isinstance(expected, int) or not isinstance(bright, int):
        print(
            "The counts for the selection are missing, so the data query cannot be checked in advance."
        )
        return
    density = bright / box_area_deg2(flagship_box(config, patch))
    ratio = density / REFERENCE_DENSITY
    print(f"The data query will return {expected:,} rows.")
    print(
        f"Density at i < {REFERENCE_CUT}: {density:,.0f} per deg^2 "
        f"({ratio - 1:+.1%} against the reference {REFERENCE_DENSITY:,})"
    )
    if abs(ratio - 1) > DENSITY_TOLERANCE:
        print(
            f"This differs by more than {DENSITY_TOLERANCE:.0%}: review the box and the selection before running the data query."
        )


def _sign_in(client: CosmoHubClient, environ: Mapping[str, str]) -> None:
    """Sign in with configured or prompted credentials and clear their redaction.

    Arguments
    ---------
    client : CosmoHubClient
        Client that receives the credentials and stores the returned token in memory.
    environ : Mapping[str, str]
        Environment variables supplying credentials when present.
    """
    email = environ.get("COSMOHUB_EMAIL") or input("CosmoHub e-mail: ")
    password = environ.get("COSMOHUB_PASSWORD") or getpass("CosmoHub password: ")
    redaction = setup_logging(secrets=(email, password))
    try:
        client.sign_in(email, password)
    finally:
        redaction.secrets = ()
        del email, password


def _save_columns(
    config: SimpleNamespace,
    folder: Path,
    command: str,
    client: CosmoHubClient,
) -> None:
    """Save the catalogue metadata and confirm that it lists every requested column.

    Arguments
    ---------
    config : SimpleNamespace
        Loaded catalogue ID and requested columns.
    folder : Path
        Directory for the catalogue metadata and manifest.
    command : str
        Repository-relative command invocation to record in the manifest.
    client : CosmoHubClient
        Signed-in client for reading catalogue metadata.

    Raises
    ------
    ValueError
        At least one requested column is absent from the returned metadata.
    """
    metadata = _public_metadata(client.catalog_metadata(config.flagship.catalogue))
    columns = _column_names(metadata)
    missing = set(config.flagship.columns) - columns
    if missing:
        raise ValueError(
            f"CosmoHub metadata is missing columns: {', '.join(sorted(missing))}"
        )
    
    # Publish the checked metadata and record its checksum.
    output = folder / "catalog_metadata.json"
    write_json(output, metadata)
    record_file(
        folder / "manifest.json",
        output,
        source=SOURCE,
        command=command,
        row_count=len(columns),
        raw=True,
    )
    print(f"Verified all {len(config.flagship.columns)} requested columns in {output}")


def _acquire(
    config: SimpleNamespace,
    folder: Path,
    patch: int,
    command: str,
    client: CosmoHubClient,
    *,
    count: bool,
    resume: int | None,
    poll_interval: float,
) -> None:
    """Run the count query or the data query and store its result.

    Arguments
    ---------
    config : SimpleNamespace
        Settings used to construct the query and validate the returned columns.
    folder : Path
        Directory for the SQL, the Parquet result and their manifest.
    patch : int
        Diffsky patch number of the box to query.
    command : str
        Repository-relative command invocation to record in the manifest.
    client : CosmoHubClient
        Signed-in client that submits queries and downloads results.
    count : bool
        Acquire the count query result when true and the data query result otherwise.
    resume : int | None
        ID of an existing query to wait for, or None to submit a new one.
    poll_interval : float
        Time in seconds between status requests.
    """
    _, sql = _save_query(config, folder, patch, command, count)
    query_id = resume
    if query_id is None:
        client.check_syntax(sql)
        query_id = client.submit(sql)
        print(f"Submitted CosmoHub query {query_id}", flush=True)
    
    # Wait for the query to finish before publishing its result.
    url = client.poll(query_id, interval=poll_interval)
    _save_result(
        config, folder, patch, command, count, lambda part: client.download(url, part)
    )


def verify(
    config: SimpleNamespace,
    folder: Path,
    patch: int,
) -> dict[str, int | float | dict[str, Any] | None]:
    """Check the stored catalogue against its checksum, the selection and the count query.

    Arguments
    ---------
    config : SimpleNamespace
        Loaded settings with the current queries, box bounds in degrees and magnitude cut in mag.
    folder : Path
        Directory holding Flagship SQL text, the Parquet files and their manifest.
    patch : int
        Diffsky patch number of the box that was queried.

    Returns
    -------
    dict[str, int | float | dict[str, Any] | None]
        Total and bright row counts, faintest i-band magnitude in mag, bright density per square degree, ratio to the reference density and the aggregate row. The ratio is None when the acquisition limit is brighter than REFERENCE_CUT.

    Raises
    ------
    ValueError
        A required file or checksum is missing or the stored query, catalogue rows or reference density fails validation.

    Notes
    -----
    The catalogue is read in batches to limit memory use.
    The reference density was measured at i < REFERENCE_CUT. When the acquisition limit is brighter, the stored rows do not reach that limit, so the density is not compared and one line says so. The count check compares it at every limit, because its count comes from the count query.
    """
    manifest = folder / "manifest.json"
    counts, data = folder / "counts.parquet", folder / "flagship.parquet"
    for path, label in ((counts, "count result"), (data, "catalogue")):
        if not path.exists():
            raise ValueError(f"The Flagship {label} has not been acquired yet: {path}")
        if not verified_entry(manifest, path):
            raise ValueError(
                f"The Flagship {label} has no manifest record or differs from its recorded checksum: {path}"
            )
    
    # Confirm that the recorded SQL matches the current settings and precedes its result.
    for count, label, step in (
        (True, "count query", "--check"),
        (False, "data query", "--fetch"),
    ):
        query, _ = _files(folder, count)
        if (
            not verified_entry(manifest, query)
            or query.read_text(encoding="utf-8") != _query(config, patch, count)
        ):
            raise ValueError(
                f"The stored Flagship {label} is missing or differs from the query that the settings describe now: {query}. Run {step} again."
            )
        if not _stored(config, folder, patch, count):
            raise ValueError(
                f"The stored Flagship {label} is newer than its result, so the result "
                f"answers an earlier query: {query}. Run {step} again."
            )
    (count_row,) = pq.read_table(counts).to_pylist()
    box, limit = flagship_box(config, patch), config.cuts.preselection_i
    expected = count_row.get(f"{count_label(limit)}_kind_01")
    if expected is None:
        raise ValueError(
            f"The count query has no column for the i < {limit} selection."
        )
    
    # Check each batch against the selection and accumulate the measured counts.
    rows = bright = 0
    faintest = -np.inf
    columns = ["ra_gal", "dec_gal", "kind", I_FLUX]
    for batch in pq.ParquetFile(data).iter_batches(batch_size=250_000, columns=columns):
        ra, dec, kind, flux = (
            batch.column(name).to_numpy(zero_copy_only=False) for name in columns
        )
        if not np.all(
            (box.ra_min <= ra)
            & (ra < box.ra_max)
            & (box.dec_min <= dec)
            & (dec < box.dec_max)
        ):
            raise ValueError("The Flagship catalogue has rows outside the box.")
        if not np.isin(kind, (0, 1)).all():
            raise ValueError(
                "The Flagship catalogue has rows that are not galaxies (kind 0 or 1)."
            )
        if not np.all(np.isfinite(flux) & (flux > 0)):
            raise ValueError(
                "The Flagship catalogue has rows without a positive i-band flux."
            )
        mag_i = -2.5 * np.log10(flux.astype(np.float64)) - 48.6
        if not np.all(mag_i < limit):
            raise ValueError(
                "The Flagship catalogue has rows that fail the acquisition limit "
                f"i < {limit}."
            )
        rows += len(mag_i)
        bright += int(np.count_nonzero(mag_i < REFERENCE_CUT))
        faintest = max(faintest, float(mag_i.max()))
    if rows != expected:
        raise ValueError(
            f"The Flagship catalogue has {rows:,} rows; the count query found {expected:,}."
        )
    
    # Compare the bright counts per square degree with the reference density.
    density = bright / box_area_deg2(box)
    compared = not limit < REFERENCE_CUT
    result = {
        "rows": rows,
        "faintest_i": faintest,
        "bright_rows": bright,
        "density": density,
        "density_ratio": density / REFERENCE_DENSITY if compared else None,
        "counts": count_row,
    }
    print(f"Count query: {count_row}")
    print(
        f"Catalogue: {rows:,} rows, all inside the box, all galaxies, faintest i = {faintest:.4f}"
    )
    if compared:
        print(
            f"Density at i < {REFERENCE_CUT}: {density:,.0f} per deg^2 ({result['density_ratio'] - 1:+.1%} against the reference {REFERENCE_DENSITY:,})"
        )
        if abs(result["density_ratio"] - 1) > DENSITY_TOLERANCE:
            raise ValueError(
                f"The density differs from the reference by more than {DENSITY_TOLERANCE:.0%}."
            )
    else:
        print(
            f"Density at i < {REFERENCE_CUT}: not compared, because the acquisition limit i < {limit} is brighter."
        )
    print("Flagship acquisition verified.")
    return result


def main(
    argv: Sequence[str] | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> None:
    """Run the selected Flagship acquisition or verification action.

    Arguments
    ---------
    argv : Sequence[str] | None, default None
        Command arguments without the script name. None reads the process arguments.
    environ : Mapping[str, str] | None, default None
        Environment values used for sign-in. None uses the process environment.

    Raises
    ------
    SystemExit
        The arguments are invalid, a command error occurs or argparse displays help.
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
    parser.add_argument(
        "--patch",
        type=int,
        metavar="N",
        help="Act on patch N (default: all configured patches in order)",
    )
    parser.add_argument(
        "--resume",
        type=int,
        metavar="ID",
        help=(
            "With --check or --fetch on one patch: wait for a query submitted earlier "
            "instead of submitting a new one"
        ),
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="With --check or --fetch: query again even if the stored result matches its checksum",
    )
    parser.add_argument("--poll-interval", type=float, default=10.0, metavar="SECONDS")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument(
        "--check",
        action="store_true",
        help="Run the small count query, which tests the route to CosmoHub",
    )
    action.add_argument(
        "--fetch",
        action="store_true",
        help="Run the data query and download the catalogue; safe to restart",
    )
    action.add_argument(
        "--verify",
        action="store_true",
        help="Check the stored results offline",
    )
    action.add_argument(
        "--columns",
        action="store_true",
        help="Optional: compare the requested columns with the catalogue metadata",
    )
    args = parser.parse_args(argv)
    if not (args.check or args.fetch) and (args.resume is not None or args.refresh):
        parser.error("--resume and --refresh apply only to --check and --fetch")
    if not isfinite(args.poll_interval) or args.poll_interval < 0:
        parser.error("--poll-interval must be finite and nonnegative")
    
    # Check local results before opening a CosmoHub session.
    client = None
    try:
        config = load()
        patches = config.diffsky.patches
        if args.patch is not None:
            if args.patch not in patches:
                parser.error(f"Patch {args.patch} is not in the settings.")
            patches = [args.patch]
        if args.resume is not None and len(patches) > 1:
            parser.error(
                "--resume requires --patch when several patches are configured"
            )
        check_footprint(config)
        root = resolve_data_root(args.data_root, config)
        command = command_line(PROGRAM, argv)
        for patch in patches:
            if len(patches) > 1:
                print(f"Flagship 2 patch {patch}:")
            folder = flagship_folder(root, config, patch)
            if args.verify:
                verify(config, folder, patch)
            elif (
                not args.columns
                and args.resume is None
                and not args.refresh
                and _stored(config, folder, patch, args.check)
            ):
                result = "count result" if args.check else "catalogue"
                print(
                    f"The Flagship {result} is already stored and matches its "
                    "checksum; nothing was queried. Add --refresh to query "
                    "CosmoHub again."
                )
                if args.check:
                    report_counts(config, _files(folder, True)[1], patch)
            else:
                if client is None:
                    client = CosmoHubClient()
                    _sign_in(client, os.environ if environ is None else environ)
                if args.columns:
                    _save_columns(config, folder, command, client)
                else:
                    _acquire(
                        config,
                        folder,
                        patch,
                        command,
                        client,
                        count=args.check,
                        resume=args.resume,
                        poll_interval=args.poll_interval,
                    )
    except (CosmoHubError, OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    finally:
        if client is not None:
            client.close()


if __name__ == "__main__":
    main()
