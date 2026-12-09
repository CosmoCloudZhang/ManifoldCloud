"""Acquire the Diffsky shells from the public server and verify the stored rows.

The mock stores each shell of a sky patch as two files, one for the resolved haloes and one for the synthetic haloes. The script reads the needed columns of both and keeps the rows below the acquisition limit in the i band. Each shell becomes one Parquet file under raw/diffsky/<catalogue>/patch_<number>/ in the data root, with its checksum and source in manifest.json. A shell whose file already matches its recorded checksum, and whose record holds the present acquisition limit and columns, is skipped, so an interrupted run can be restarted with the same command. Shells on the server are read three at a time, each in a process of its own. The server needs no account.

Run python scripts/acquisition/fetch_diffsky.py with --check, --fetch or --verify. Use --patch to select one patch, or omit it to process every configured patch in order. The fetch reads HDF5 shells and saves the filter transmission curves alongside the Parquet files. Verification uses the local copies.
"""

import argparse
from collections.abc import Collection, Iterable, Iterator, Sequence
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from time import perf_counter, sleep
from types import SimpleNamespace
from typing import Any

import aiohttp
import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from manifoldcloud.acquisition.diffsky import (
    KINDS,
    TransferBudget,
    copy_resource,
    curves_location,
    file_info,
    open_file,
    read_columns,
    resource_sizes,
    shell_locations,
)
from manifoldcloud.acquisition.flagship import box_area_deg2, flagship_box
from manifoldcloud.core.config import load, resolve_data_root
from manifoldcloud.core.provenance import (
    atomic_path,
    command_line,
    record_file,
    verified_entry,
)

PROGRAM = "scripts/acquisition/fetch_diffsky.py"
# Build and patches on which the reference values below and DEPTH_REFERENCE of the validation were measured. A test compares them with the default settings, so a change of build or patches asks for new measurements.
MEASURED_ON = ("lsst_dp2_10_22_2026", (14, 13))
# Number of configured steps, the lowest and the highest, when FULL_SOURCE_BYTES was measured. The same test compares them with the default settings, and the recorded size applies to no other step list.
MEASURED_STEPS = (67, 97, 487)
# Rows and synthetic rows of four source shells before selection, read on 4 December 2026 for patch 14 and on 6 December 2026 for patch 13.
REFERENCE_COUNTS = {
    14: {
        487: (207, 140),
        442: (13_261, 10_080),
        392: (47_795, 40_085),
        300: (321_741, 270_350),
    },
    13: {
        487: (177, 143),
        442: (12_983, 9_998),
        392: (50_786, 39_814),
        300: (322_699, 270_432),
    },
}
# Rows of step 300 with i < 25.3 and p_merge < 0.5.
REFERENCE_STEP_300_BRIGHT = {14: 129_710, 13: 130_533}
# Size in bytes of the 134 source files of each patch, two for each shell.
FULL_SOURCE_BYTES = {14: 109_599_166_088, 13: 109_915_690_108}
# The original i-band limit at which the Flagship density is checked, used here for comparison.
DENSITY_CUT = 25.3
# The original i-band magnitude below which the depth check counts floor-halo galaxies. The reference shares of the validation were measured at this value, so it does not follow the gold-sample setting.
DEPTH_CUT = 24.1
# Largest distance in mag from the acquisition limit to the faintest stored row of a complete patch. On 7 December 2026 the four stored patches of both catalogues ended within 5e-7 mag of the limit.
LIMIT_REACH = 0.01
# Largest share of the rows of a complete patch that may lie outside its Flagship 2 box. On 7 December 2026 the stored patches 14 and 13 had 897 of 9,906,507 and 915 of 10,011,313 rows outside their boxes.
OUTSIDE_SHARE = 0.01
# Seconds to wait before the second and third attempts at a remote shell.
RETRY_WAITS = (30, 120)
# Remote shells read at the same time, each in a process of its own. The first complete read of the patch, on 4 December 2026, used three.
WORKERS = 3


def diffsky_folder(root: str | Path, config: SimpleNamespace, patch: int) -> Path:
    """Return the folder for a patch of the configured catalogue.

    Arguments
    ---------
    root : str | pathlib.Path
        Catalogue data root.
    config : types.SimpleNamespace
        Project settings containing the Diffsky catalogue name.
    patch : int
        Sky patch number.

    Returns
    -------
    pathlib.Path
        Folder for the raw Diffsky Parquet files and their manifest.
    """
    return Path(root) / "raw" / "diffsky" / config.diffsky.catalogue / f"patch_{patch}"


def references_apply(config: SimpleNamespace) -> bool:
    """Tell whether the settings name the build on which the reference values were measured.

    Arguments
    ---------
    config : types.SimpleNamespace
        Project settings containing the Diffsky catalogue name.

    Returns
    -------
    bool
        True when diffsky.catalogue is the build of MEASURED_ON. Under another build no reference count, source size or depth reference is applied.
    """
    return config.diffsky.catalogue == MEASURED_ON[0]


def source_size_applies(config: SimpleNamespace) -> bool:
    """Tell whether the recorded size of the source files belongs to the configured steps.

    Arguments
    ---------
    config : types.SimpleNamespace
        Project settings containing the Diffsky catalogue name and steps.

    Returns
    -------
    bool
        True when the settings name the build of MEASURED_ON and their steps have the number, the lowest and the highest step of MEASURED_STEPS.
    """
    steps = config.diffsky.steps
    return (
        references_apply(config)
        and bool(steps)
        and (len(steps), min(steps), max(steps)) == MEASURED_STEPS
    )


def selected_steps(
    text: str | None,
    config: SimpleNamespace,
) -> tuple[list[int], bool]:
    """Resolve the requested Diffsky shell steps.

    Arguments
    ---------
    text : str | None
        Comma-separated shell numbers in the requested order. None or an empty string selects all configured steps.
    config : types.SimpleNamespace
        Project settings containing the available Diffsky steps.

    Returns
    -------
    tuple[list[int], bool]
        Selected steps and whether they cover the whole catalogue.

    Raises
    ------
    ValueError
        A step is malformed, repeated or absent from the configuration.
    """
    steps = (
        [int(step) for step in text.split(",")] if text else list(config.diffsky.steps)
    )
    if len(set(steps)) != len(steps) or not set(steps) <= set(config.diffsky.steps):
        raise ValueError("Supply unique Diffsky step numbers from config/default.toml")
    return steps, set(steps) == set(config.diffsky.steps)


def depth_statistics(
    table: pd.DataFrame,
    bright_cut: float,
) -> dict[str, int | list[float] | None]:
    """Measure depth across the raw shell before the magnitude cut.

    Arguments
    ---------
    table : pandas.DataFrame
        One row per galaxy, with unlensed i-band magnitudes and log halo masses.
    bright_cut : float
        Upper bound on unlensed i-band magnitude in mag for the bright count.

    Returns
    -------
    dict[str, int | list[float] | None]
        Edges of the most populated 0.5 mag bin and counts of floor-halo galaxies with and without the bright cut. None marks a histogram with no occupied bins.
    """
    magnitudes = table["lsst_i_unlensed"].to_numpy()
    finite = np.isfinite(magnitudes)
    floor = table["logmp_obs"].ge(10.5) & table["logmp_obs"].lt(10.6)
    peak = None
    if finite.any():
        counts, edges = np.histogram(
            magnitudes[finite],
            bins=np.arange(-50, 100.5, 0.5),
        )
        if counts.any():
            mode = np.argmax(counts)
            peak = [float(edges[mode]), float(edges[mode + 1])]
    return {
        "mag_bin_peak": peak,
        "floor_halo_rows": int(floor.sum()),
        "floor_halo_bright_rows": int((floor & (magnitudes < bright_cut)).sum()),
    }


def extract_shell(
    config: SimpleNamespace,
    location: str | Path,
    patch: int,
    step: int,
    budget: TransferBudget | None,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Read the two files of a shell and keep galaxies within the acquisition limit in the i band.

    Arguments
    ---------
    config : types.SimpleNamespace
        Project settings with the catalogue name, the requested columns and the i-band cut in mag.
    location : str | pathlib.Path
        Local folder or HTTPS address that holds the source files.
    patch : int
        Sky patch number in the source file names.
    step : int
        Simulation step identifying the shell.
    budget : TransferBudget | None
        Counter and limit for remote transfers, or None for an unlimited counter.

    Returns
    -------
    tuple[pandas.DataFrame, dict[str, Any]]
        Selected galaxy rows with the is_synthetic flag and the step, resolved haloes first, and the details for the record of the shell: the catalogue, the patch, the acquisition limit and the columns it was read with, and its counts and depth statistics before the cut.

    Raises
    ------
    ValueError
        A file carries another version label than the configured catalogue.
    """
    parts, rows, members, size = [], {}, {}, 0
    paths = shell_locations(location, step, patch)
    for (kind, _, synthetic), path in zip(KINDS, paths, strict=True):
        with open_file(path, budget=budget) as handle:
            
            # Check the version label before reading any column.
            info = file_info(handle)
            if info["catalogue"] != config.diffsky.catalogue:
                raise ValueError(
                    f"Step {step} carries the version label {info["catalogue"]!r}, expected {config.diffsky.catalogue}"
                )
            table = read_columns(handle, config.diffsky.columns)
        table["is_synthetic"] = synthetic
        parts.append(table)
        rows[kind], members[kind] = len(table), info["members"]
        size += info["bytes"]
    table = pd.concat(parts, ignore_index=True)
    
    # Keep galaxies below the magnitude limit and record their shell.
    selected = table.loc[table["lsst_i_unlensed"] < config.cuts.preselection_i].copy()
    selected["step"] = np.int64(step)
    redshift = table["redshift_true"]
    merged = table["p_merge"].ge(0.5)
    return selected, {
        "catalogue": config.diffsky.catalogue,
        "patch": patch,
        "preselection_i": config.cuts.preselection_i,
        "columns": list(config.diffsky.columns),
        "source_bytes": size,
        # The files carry no shell edges, so this is the range of the true redshifts of the rows.
        "z_range": [float(redshift.min()), float(redshift.max())] if len(table) else None,
        "rows": rows,
        "members": members,
        "rows_before": len(table),
        "rows_after": len(selected),
        "synthetic_before": int(table["is_synthetic"].sum()),
        "synthetic_after": int(selected["is_synthetic"].sum()),
        "merged_before": int(merged.sum()),
        "merged_after": int(selected["p_merge"].ge(0.5).sum()),
        "bright_and_unmerged": int((table["lsst_i_unlensed"].lt(25.3) & ~merged).sum()),
        "depth": depth_statistics(table, DEPTH_CUT),
    }


def fetched_with(
    details: dict[str, Any],
    config: SimpleNamespace,
    patch: int,
) -> bool:
    """Tell whether the record of a shell names the present acquisition settings.

    Arguments
    ---------
    details : dict[str, Any]
        Details of the manifest record of a shell, as extract_shell returns them.
    config : types.SimpleNamespace
        Project settings with the catalogue name, the requested columns and the i-band cut in mag.
    patch : int
        Sky patch number of the folder that holds the shell.

    Returns
    -------
    bool
        True when the details hold the catalogue, the patch, the acquisition limit and the column list of the settings. Details that lack one of the four keys give False.
    """
    present = {
        "catalogue": config.diffsky.catalogue,
        "patch": patch,
        "preselection_i": config.cuts.preselection_i,
        "columns": list(config.diffsky.columns),
    }
    return all(
        key in details and details[key] == value for key, value in present.items()
    )


def other_settings_message(step: int, path: Path) -> str:
    """Word the refusal of a shell whose record does not name the present settings.

    Arguments
    ---------
    step : int
        Simulation step identifying the shell.
    path : pathlib.Path
        Stored Parquet file of the shell.

    Returns
    -------
    str
        Message that names the shell and its file and the command that fetches it again.

    Notes
    -----
    The verification, the build and the sample refuse such a shell with the same words.
    """
    return f"Diffsky shell {step} was fetched with other settings than the present ones, or its record does not hold them: {path}. Run python scripts/acquisition/fetch_diffsky.py --fetch."


def extract_with_retries(
    config: SimpleNamespace,
    location: str | Path,
    patch: int,
    step: int,
    budget: TransferBudget | None,
    *,
    remote: bool,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Retry transient remote reads while extracting a shell.

    Arguments
    ---------
    config : types.SimpleNamespace
        Project settings supplying the Diffsky columns and the acquisition limit in mag.
    location : str | pathlib.Path
        Local folder path or HTTPS URL containing the HDF5 shells.
    patch : int
        Sky patch number in the source file names.
    step : int
        Simulation step identifying the shell.
    budget : TransferBudget | None
        Shared counter for HTTPS transfers. None lets each read use its own counter.
    remote : bool
        Enable retries after 30 and 120 seconds for a remote shell.

    Returns
    -------
    tuple[pandas.DataFrame, dict]
        Selected galaxies with their shell step and metadata about the raw and retained rows.

    Raises
    ------
    OSError or aiohttp.ClientError
        Reading the shell fails after the allowed attempts.
    """
    waits = RETRY_WAITS if remote else ()
    for wait in (*waits, None):
        try:
            return extract_shell(config, location, patch, step, budget)
        except (OSError, aiohttp.ClientError) as error:
            if wait is None:
                raise
            print(
                f"Step {step}: {type(error).__name__}: {error}; trying again in {wait} s",
                flush=True,
            )
            sleep(wait)


def check_reference_counts(patch: int, step: int, details: dict[str, Any]) -> None:
    """Compare the source counts for a reference shell with the recorded values.

    Arguments
    ---------
    patch : int
        Sky patch on which the reference values were measured.
    step : int
        Simulation step identifying one of the reference shells.
    details : dict
        Manifest details with raw and synthetic row counts and the bright, unmerged count for step 300.

    Raises
    ------
    ValueError
        A count differs from the reference value.
    """
    counts = details["rows_before"], details["synthetic_before"]
    reference = REFERENCE_COUNTS[patch][step]
    if counts != reference:
        raise ValueError(
            f"Patch {patch}, step {step} has rows/synthetic {counts}, "
            f"expected {reference}"
        )
    if (
        step == 300
        and details["bright_and_unmerged"] != REFERENCE_STEP_300_BRIGHT[patch]
    ):
        raise ValueError(
            f"Patch {patch}, step 300 bright and unmerged: "
            f"{details['bright_and_unmerged']:,}, "
            f"expected {REFERENCE_STEP_300_BRIGHT[patch]:,}"
        )


def check_empty_steps(steps: Collection[int], empty_steps: Collection[int]) -> None:
    """Accept empty shells only as a prefix of the redshift sequence from high to low.

    Arguments
    ---------
    steps : collections.abc.Collection[int]
        Simulation steps of all shells being checked. Lower steps correspond to higher redshifts.
    empty_steps : collections.abc.Collection[int]
        Steps whose shells contain no selected galaxies.

    Raises
    ------
    ValueError
        Every shell is empty or an empty shell occurs at or above the lowest nonempty step number.
    """
    if not empty_steps:
        return
    nonempty_steps = set(steps) - set(empty_steps)
    if not nonempty_steps or max(empty_steps) >= min(nonempty_steps):
        raise ValueError(
            f"Empty outputs outside the highest-redshift prefix: {sorted(empty_steps)}"
        )
    print(f"Empty highest-redshift steps: {sorted(empty_steps)}")


def fetch_curves(
    config: SimpleNamespace,
    location: str | Path,
    folder: Path,
    command: str,
    budget: TransferBudget | None,
    *,
    refresh: bool = False,
    required: bool = False,
) -> str:
    """Publish the filter transmission curves beside the shells.

    Arguments
    ---------
    config : types.SimpleNamespace
        Project settings containing the Diffsky catalogue name.
    location : str | pathlib.Path
        Local folder path or HTTPS URL containing the original curves.
    folder : pathlib.Path
        Local raw output folder that holds the shells and manifest.
    command : str
        Command line to record in the manifest.
    budget : TransferBudget | None
        Counter for HTTPS transfers. None lets the copy create its own counter.
    refresh : bool, default False
        Fetch again even if the existing file matches its checksum.
    required : bool, default False
        Treat a missing local source file as an error.

    Returns
    -------
    str
        Status of the existing or missing file, or size of the newly fetched file in bytes.

    Raises
    ------
    ValueError
        A required local curves file is missing or the transfer exceeds a size limit.
    """
    source = curves_location(location, config.diffsky.catalogue)
    output = folder / Path(str(source)).name
    manifest = folder / "manifest.json"
    if not refresh and verified_entry(manifest, output):
        return "verified existing output"
    if isinstance(source, Path) and not source.is_file():
        if required:
            raise ValueError(f"The Diffsky transmission curves are missing: {source}")
        return "not in the local folder; skipped"
    with atomic_path(output) as part:
        size = copy_resource(source, part, budget=budget)
    record_file(
        manifest,
        output,
        source=source,
        command=command,
        row_count=None,
        raw=True,
    )
    return f"{size:,} bytes"


def check(
    location: str | Path,
    steps: Sequence[int],
    full: bool,
    patch: int,
    *,
    compare: bool = True,
) -> None:
    """List the source size of each shell without transferring catalogue data.

    Arguments
    ---------
    location : str | pathlib.Path
        Local folder or HTTPS address that holds the source files.
    steps : collections.abc.Sequence[int]
        Simulation steps whose two files are measured.
    full : bool
        Whether the steps cover the whole patch, so that the total is compared with the recorded size where available.
    patch : int
        Sky patch number in the file names.
    compare : bool, default True
        Whether the recorded size belongs to the build and the steps of the settings, as source_size_applies tells. False lists the sizes and compares nothing.

    Raises
    ------
    ValueError
        The total of a whole catalogue differs from the recorded size.
    """
    paths = [path for step in steps for path in shell_locations(location, step, patch)]
    sizes = resource_sizes(paths)
    for number, step in enumerate(steps):
        print(f"Step {step}: {sizes[2 * number] + sizes[2 * number + 1]:,} source bytes")
    total = sum(sizes)
    print(
        f"Total source size: {total:,} bytes across {len(paths)} files of {len(steps)} shells"
    )
    reference = FULL_SOURCE_BYTES.get(patch)
    if full and compare and reference is not None:
        if total != reference:
            raise ValueError(
                f"Full Diffsky source size differs from {reference:,} bytes "
                f"for patch {patch}"
            )
        print("The total matches the size recorded for the catalogue.")


def store_shell(
    config: SimpleNamespace,
    location: str | Path,
    folder: Path,
    patch: int,
    step: int,
    command: str,
) -> tuple[int, dict[str, Any], TransferBudget, float]:
    """Extract one shell, publish its Parquet file and record it in the manifest.

    Arguments
    ---------
    config : types.SimpleNamespace
        Project settings with the catalogue name, the requested columns and the i-band cut in mag.
    location : str | pathlib.Path
        Local folder or HTTPS address that holds the source files.
    folder : pathlib.Path
        Local raw output folder that holds the shells and manifest.
    patch : int
        Sky patch number in the source file names.
    step : int
        Simulation step identifying the shell.
    command : str
        Command line to record in the manifest.

    Returns
    -------
    tuple[int, dict[str, Any], TransferBudget, float]
        The step, the shell's counts before and after the cut, the transfer counter of this shell and the seconds taken.

    Raises
    ------
    ValueError
        The stored Parquet file has another row count than the selected table.
    """
    started = perf_counter()
    budget = TransferBudget()
    sources = shell_locations(location, step, patch)
    output = folder / f"shell_{step}.parquet"
    selected, details = extract_with_retries(
        config,
        location,
        patch,
        step,
        budget,
        remote=not isinstance(sources[0], Path),
    )
    
    # Check the completed Parquet data before publishing and recording it.
    with atomic_path(output) as part:
        selected.to_parquet(part, index=False)
        if pq.ParquetFile(part).metadata.num_rows != len(selected):
            raise ValueError(f"Step {step} has an inconsistent Parquet row count")
    record_file(
        folder / "manifest.json",
        output,
        source=[str(source) for source in sources],
        command=command,
        row_count=len(selected),
        details=details,
        raw=True,
    )
    return step, details, budget, perf_counter() - started


def store_shell_in_worker(
    config: SimpleNamespace,
    location: str | Path,
    folder: Path,
    patch: int,
    step: int,
    command: str,
) -> tuple[int, dict[str, Any], TransferBudget, float]:
    """Run store_shell in a worker process and report a failure as text.

    Arguments
    ---------
    config : types.SimpleNamespace
        Project settings with the catalogue name, the requested columns and the i-band cut in mag.
    location : str | pathlib.Path
        Local folder or HTTPS address that holds the source files.
    folder : pathlib.Path
        Local raw output folder that holds the shells and manifest.
    patch : int
        Sky patch number in the source file names.
    step : int
        Simulation step identifying the shell.
    command : str
        Command line to record in the manifest.

    Returns
    -------
    tuple[int, dict[str, Any], TransferBudget, float]
        The step, the shell's counts before and after the cut, the transfer counter of this shell and the seconds taken.

    Raises
    ------
    ValueError
        The shell could not be stored. The message names the original error and its text.

    Notes
    -----
    Some errors of the HTTP client hold objects that cannot be sent from one process to another, so the worker sends the text of the error instead.
    """
    try:
        return store_shell(config, location, folder, patch, step, command)
    except (OSError, ValueError, aiohttp.ClientError) as error:
        raise ValueError(f"{type(error).__name__}: {error}") from None


def read_shells(
    config: SimpleNamespace,
    location: str | Path,
    folder: Path,
    patch: int,
    steps: Sequence[int],
    command: str,
    workers: int,
    failures: list[int],
) -> Iterator[tuple[int, dict[str, Any], TransferBudget, float]]:
    """Store the given shells and yield each one as it is completed.

    Arguments
    ---------
    config : types.SimpleNamespace
        Project settings with the catalogue name, the requested columns and the i-band cut in mag.
    location : str | pathlib.Path
        Local folder or HTTPS address that holds the source files.
    folder : pathlib.Path
        Local raw output folder that holds the shells and manifest.
    patch : int
        Sky patch number in the source file names.
    steps : collections.abc.Sequence[int]
        Simulation steps of the shells to store.
    command : str
        Command line to record in the manifest.
    workers : int
        Number of shells read at the same time. One reads them in this process, in the given order.
    failures : list[int]
        Receives the step of each shell that a worker process could not store.

    Yields
    ------
    tuple[int, dict[str, Any], TransferBudget, float]
        The step, the shell's counts before and after the cut, the transfer counter of this shell and the seconds taken.

    Notes
    -----
    With one worker the first error ends the run. With several, the other shells are still read, each failure is printed, and the caller decides what to do with the failed steps.
    """
    if workers == 1:
        for step in steps:
            yield store_shell(config, location, folder, patch, step, command)
        return
    with ProcessPoolExecutor(max_workers=workers) as pool:
        jobs = {
            pool.submit(
                store_shell_in_worker,
                config,
                location,
                folder,
                patch,
                step,
                command,
            ): step
            for step in steps
        }
        for job in as_completed(jobs):
            try:
                result = job.result()
            except ValueError as error:
                failures.append(jobs[job])
                print(f"Step {jobs[job]} failed: {error}", flush=True)
                continue
            yield result


def report_shell(
    step: int,
    number: int,
    total: int,
    details: dict[str, Any],
    action: str,
) -> None:
    """Print the counts of one shell on one line.

    Arguments
    ---------
    step : int
        Simulation step identifying the shell.
    number : int
        Position of the shell among those reported so far, starting at one.
    total : int
        Number of shells requested.
    details : dict[str, Any]
        Counts of the shell before and after the acquisition limit.
    action : str
        What was done: reused, or the bytes and seconds of the transfer.
    """
    print(
        f"Step {step} ({number} of {total}): {details["rows_before"]:,} before, "
        f"{details["rows_after"]:,} after, {details["synthetic_before"]:,} synthetic before; {action}",
        flush=True,
    )
    if step == 300:
        print(
            f"Step 300: i < 25.3 and p_merge < 0.5: {details["bright_and_unmerged"]:,} rows",
            flush=True,
        )


def _all_stored(
    config: SimpleNamespace,
    folder: Path,
    patch: int,
    steps: Sequence[int],
) -> bool:
    """Tell whether the transmission curves and every given shell can be reused.

    Arguments
    ---------
    config : types.SimpleNamespace
        Project settings with the catalogue name, the requested columns and the i-band cut in mag.
    folder : pathlib.Path
        Local raw output folder that holds the shells, curves and manifest.
    patch : int
        Sky patch number of the folder.
    steps : collections.abc.Sequence[int]
        Simulation steps of the shells to test.

    Returns
    -------
    bool
        True when the curves file matches its recorded checksum and every shell matches its recorded checksum and was fetched with the present settings.

    Notes
    -----
    The test reads the stored files for their checksums and stops at the first file that cannot be reused. It asks nothing of the source location.
    """
    manifest = folder / "manifest.json"
    curves = folder / Path(str(curves_location(folder, config.diffsky.catalogue))).name
    if not verified_entry(manifest, curves):
        return False
    for step in steps:
        saved = verified_entry(manifest, folder / f"shell_{step}.parquet")
        if not saved or not fetched_with(saved.get("details", {}), config, patch):
            return False
    return True


def fetch(
    args: argparse.Namespace,
    config: SimpleNamespace,
    root: str | Path,
    patch: int,
) -> None:
    """Extract the selected shells and curves, reusing stored outputs by default.

    Arguments
    ---------
    args : argparse.Namespace
        Parsed options for source location, step selection and refreshing, with the original command arguments for provenance.
    config : types.SimpleNamespace
        Project settings containing the catalogue location, columns, steps and magnitude limits.
    root : str | pathlib.Path
        Catalogue data root where the Parquet, curves and manifest files are stored.
    patch : int
        Sky patch to acquire.

    Raises
    ------
    ValueError
        One or more shells could not be stored, a stored shell fails its checksum, or an empty shell lies outside the highest redshifts. The stored shells are kept, so the same command continues the run.

    Notes
    -----
    A stored shell is reused when its file matches its recorded checksum and its record names the catalogue, the patch, the acquisition limit and the column list of the present settings, as fetched_with tests. A shell whose file matches its checksum but whose record names other settings, or none, is read again as a shell named by --refresh is.
    A run over every configured step without --refresh that finds every shell reusable and the transmission curves matching their checksum prints one sentence and returns before anything is asked of the source location.
    """
    location = args.location or config.diffsky.location
    steps, full = selected_steps(args.steps, config)
    folder = diffsky_folder(root, config, patch)
    manifest = folder / "manifest.json"
    
    # Stay offline when a complete run would reuse every file.
    if full and not args.refresh and _all_stored(config, folder, patch, steps):
        print(
            f"Diffsky patch {patch}: all {len(steps)} shells and the transmission curves are already stored, match their checksums and were fetched with the present settings; nothing was fetched. Add --refresh to fetch again.",
            flush=True,
        )
        return
    if full:
        check(location, steps, full, patch, compare=source_size_applies(config))
    
    # Prepare one transfer counter for the whole run.
    command = command_line(PROGRAM, args.arguments)
    remote = not isinstance(shell_locations(location, steps[0], patch)[0], Path)
    budget = TransferBudget()
    started = perf_counter()
    empty_steps, pending, failures = [], [], []
    number = 0
    
    # Fetch the support file before extracting or reusing the requested shells.
    try:
        curves = fetch_curves(
            config,
            location,
            folder,
            command,
            budget,
            refresh=args.refresh,
            required=full,
        )
        print(f"Transmission curves: {curves}", flush=True)
        
        # Reuse the shells whose files match their recorded checksums and were fetched with the present settings.
        for step in steps:
            output = folder / f"shell_{step}.parquet"
            saved = None if args.refresh else verified_entry(manifest, output)
            if saved and not fetched_with(saved.get("details", {}), config, patch):
                print(
                    f"Step {step}: stored with other acquisition settings, or without a record of them; reading it again",
                    flush=True,
                )
                saved = None
            if not saved:
                pending.append(step)
                continue
            output.chmod(output.stat().st_mode & ~0o222)
            number += 1
            report_shell(step, number, len(steps), saved["details"], "verified existing output")
            if saved["details"]["rows_after"] == 0:
                empty_steps.append(step)
        
        # Read the other shells, several at a time when they come from the server.
        for step, details, used, seconds in read_shells(
            config,
            location,
            folder,
            patch,
            pending,
            command,
            WORKERS if remote else 1,
            failures,
        ):
            budget.bytes_received += used.bytes_received
            budget.bytes_reserved += used.bytes_reserved
            budget.requests += used.requests
            number += 1
            report_shell(
                step,
                number,
                len(steps),
                details,
                f"{used.bytes_received:,} bytes in {seconds:.2f} s",
            )
            if details["rows_after"] == 0:
                empty_steps.append(step)
            if full and not verified_entry(manifest, folder / f"shell_{step}.parquet"):
                raise ValueError(f"Manifest checksum failed for step {step}")
    finally:
        elapsed = perf_counter() - started
        rate = budget.bytes_received / 1_000_000 / elapsed
        print(
            f"Transfer: {budget.bytes_received:,} payload bytes; {budget.bytes_reserved:,} reserved bytes; "
            f"{budget.requests} range requests; {elapsed:.2f} s; {rate:.3f} MB/s",
            flush=True,
        )
    if failures:
        raise ValueError(
            f"{len(failures)} of {len(steps)} shells failed: {sorted(failures)}. "
            "Run the same command again to continue."
        )
    if full:
        check_empty_steps(steps, empty_steps)
    print(f"Stored {len(steps)} of {len(config.diffsky.steps)} shells in {folder}")


def verify(
    config: SimpleNamespace,
    folder: Path,
    patch: int,
    steps: Iterable[int] | None = None,
) -> dict[str, int | float | list[int]]:
    """Verify local Diffsky shells against their checksums, settings, cuts and reference counts.

    Arguments
    ---------
    config : types.SimpleNamespace
        Project settings containing the Diffsky steps, columns and magnitude cut in mag, and the bounds of the Flagship boxes in degrees.
    folder : pathlib.Path
        Local folder with the extracted shells, curves and manifest.
    patch : int
        Sky patch to verify against its box and reference counts.
    steps : collections.abc.Iterable[int] | None, default None
        Shell numbers to check. None checks every configured shell and the transmission curves.

    Returns
    -------
    dict[str, int | float | list[int]]
        Shell and galaxy counts, the number of rows outside the Flagship box, faintest i-band magnitude in mag and empty steps. A full check also returns bright galaxy density per deg².

    Raises
    ------
    ValueError
        A shell or curves file is missing or fails a verification check, or the record of a shell names other acquisition settings than the present ones or none.

    Notes
    -----
    The check reads one shell at a time and makes no network requests. A verified shell matches its recorded checksum, and its record names the catalogue, the patch, the acquisition limit and the column list of the present settings, as fetched_with tests. This holds for a subset of the shells too. The reference counts were measured on the build of MEASURED_ON and are compared under that build alone.
    A patch holds whole haloes, and the satellites of a halo near its edge can lie beyond the edge. Rows outside the Flagship box are therefore counted and reported. In a complete patch they may be at most the share OUTSIDE_SHARE of its rows, which tells a box in another place from the footprint of the patch. A check of a subset of the shells omits this test.
    The faintest row of a complete patch must lie within LIMIT_REACH mag of the acquisition limit. A check of a subset of the shells omits this test.
    """
    full = steps is None
    steps = list(config.diffsky.steps) if full else list(steps)
    manifest = folder / "manifest.json"
    limit = config.cuts.preselection_i
    box = flagship_box(config, patch)
    reference = REFERENCE_COUNTS.get(patch, {}) if references_apply(config) else {}
    checked = ["lsst_i_unlensed", "step", "lc_patch", "ra", "dec"]
    required = {*config.diffsky.columns, "is_synthetic", *checked}
    rows = bright = outside = 0
    faintest = -np.inf
    empty_steps, reference_steps = [], []
    
    # Verify each stored shell and accumulate the measured counts.
    for step in steps:
        path = folder / f"shell_{step}.parquet"
        if not path.exists():
            raise ValueError(f"Diffsky shell {step} has not been acquired yet: {path}")
        entry = verified_entry(manifest, path)
        if not entry:
            raise ValueError(
                f"Diffsky shell {step} has no manifest record or differs from its "
                f"recorded checksum: {path}"
            )
        if not fetched_with(entry.get("details", {}), config, patch):
            raise ValueError(other_settings_message(step, path))
        shell = pq.ParquetFile(path)
        missing = required - set(shell.schema_arrow.names)
        if missing:
            raise ValueError(
                f"Diffsky shell {step} is missing columns: {", ".join(sorted(missing))}"
            )
        table = shell.read(columns=checked)
        magnitudes = table.column("lsst_i_unlensed").to_numpy()
        ra, dec = table.column("ra").to_numpy(), table.column("dec").to_numpy()
        details = entry["details"]
        if not len(magnitudes) == entry["row_count"] == details["rows_after"]:
            raise ValueError(
                f"Diffsky shell {step} has {len(magnitudes):,} rows; the manifest records "
                f"{entry["row_count"]:,}."
            )
        if not np.all(table.column("step").to_numpy() == step):
            raise ValueError(
                f"Diffsky shell {step} has rows labelled with another step."
            )
        if not np.all(table.column("lc_patch").to_numpy() == patch):
            raise ValueError(
                f"Diffsky shell {step} has rows from another patch than {patch}."
            )
        if not np.all(magnitudes < limit):
            raise ValueError(
                f"Diffsky shell {step} has rows that fail the acquisition limit "
                f"i < {limit}."
            )
        if step in reference:
            check_reference_counts(patch, step, details)
            reference_steps.append(step)
        if len(magnitudes):
            faintest = max(faintest, float(magnitudes.max()))
        else:
            empty_steps.append(step)
        rows += len(magnitudes)
        bright += int(np.count_nonzero(magnitudes < DENSITY_CUT))
        outside += len(magnitudes) - int(
            np.count_nonzero(
                (box.ra_min <= ra)
                & (ra < box.ra_max)
                & (box.dec_min <= dec)
                & (dec < box.dec_max)
            )
        )
    
    # Report the checked rows and stop here when only a subset was requested.
    print(
        f"Diffsky patch {patch}, shells: {len(steps)} of {len(config.diffsky.steps)}, "
        f"{rows:,} rows, all within the acquisition limit i < {limit}, "
        f"faintest i = {faintest:.4f}"
    )
    print(
        f"Rows outside the Flagship 2 box: {outside:,} of {rows:,} "
        f"(judged for a complete patch: at most {OUTSIDE_SHARE:.0%})"
    )
    if reference_steps:
        print(
            f"Reference shells {", ".join(map(str, reference_steps))}: source counts match the recorded values"
        )
    result = {
        "shells": len(steps),
        "rows": rows,
        "bright_rows": bright,
        "outside_box": outside,
        "faintest_i": faintest,
        "empty_steps": empty_steps,
    }
    if not full:
        print(
            "Checked a subset of the shells. Run --verify without --steps for the whole catalogue."
        )
        return result
    
    # Check the files and report the density for complete acquisitions.
    check_empty_steps(steps, empty_steps)
    if outside > OUTSIDE_SHARE * rows:
        raise ValueError(
            f"{outside:,} of {rows:,} rows of Diffsky patch {patch} lie outside its Flagship 2 box, more than {OUTSIDE_SHARE:.0%}. The box of the settings is not the footprint of this patch: correct config/default.toml."
        )
    distance = limit - faintest
    if distance > LIMIT_REACH:
        raise ValueError(
            f"The stored shells of Diffsky patch {patch} end at i = {faintest:.4f}, "
            f"{distance:.4f} mag brighter than the acquisition limit i < {limit}. "
            "They were fetched with a brighter limit. Run --fetch --refresh."
        )
    curves = folder / Path(str(curves_location(folder, config.diffsky.catalogue))).name
    if not curves.exists():
        raise ValueError(
            f"The Diffsky transmission curves have not been acquired yet: {curves}"
        )
    if not verified_entry(manifest, curves):
        raise ValueError(
            "The Diffsky transmission curves have no manifest record or differ from their "
            f"recorded checksum: {curves}"
        )
    result["density"] = bright / box_area_deg2(box)
    print(
        f"Density at i < {DENSITY_CUT}: {result["density"]:,.0f} per deg^2 (no reference value is set)"
    )
    print("Transmission curves: verified")
    print("Diffsky acquisition verified.")
    return result


def main(argv: Sequence[str] | None = None) -> None:
    """Run the Diffsky acquisition command.

    Arguments
    ---------
    argv : collections.abc.Sequence[str] | None, default None
        Command-line arguments without the script name. None reads the process arguments.

    Raises
    ------
    SystemExit
        The requested operation fails or argparse handles a help or usage request.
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
        "--steps",
        help="Comma-separated subset of the catalogue steps (default: all)",
    )
    parser.add_argument(
        "--patch",
        type=int,
        help="Diffsky sky patch number (default: all configured patches)",
    )
    parser.add_argument(
        "--location",
        help="With --check or --fetch: a local folder or HTTPS address "
        "that holds the source files",
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="With --fetch: read the shells again even if their checksums match "
        "and their records hold the present acquisition limit and columns",
    )
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument(
        "--check",
        action="store_true",
        help="List the source sizes; transfers no catalogue data",
    )
    action.add_argument(
        "--fetch",
        action="store_true",
        help="Extract the shells; safe to restart",
    )
    action.add_argument(
        "--verify",
        action="store_true",
        help="Check the stored shells offline",
    )
    args = parser.parse_args(argv)
    
    # Reject options that do not apply to the requested operation.
    if args.refresh and not args.fetch:
        parser.error("--refresh applies only to --fetch")
    if args.verify and args.location:
        parser.error("--location applies only to --check and --fetch")
    args.arguments = argv
    try:
        config = load()
        root = resolve_data_root(args.data_root, config)
        patches = config.diffsky.patches
        if args.patch is not None:
            if args.patch not in patches:
                parser.error(f"--patch must be one of {', '.join(map(str, patches))}")
            patches = [args.patch]
        for patch in patches:
            if args.verify:
                steps = selected_steps(args.steps, config)[0] if args.steps else None
                verify(config, diffsky_folder(root, config, patch), patch, steps)
            elif args.check:
                print(f"Diffsky patch {patch}")
                check(
                    args.location or config.diffsky.location,
                    *selected_steps(args.steps, config),
                    patch,
                    compare=source_size_applies(config),
                )
            else:
                print(f"Diffsky patch {patch}", flush=True)
                fetch(args, config, root, patch)
    except (OSError, ValueError, aiohttp.ClientError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
