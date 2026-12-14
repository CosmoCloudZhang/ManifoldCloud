"""Publish complete files atomically and record their provenance and SHA-256."""

import fcntl
import json
import os
import platform
import shlex
import subprocess
import sys
from collections.abc import Iterator, Sequence
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime
from functools import cache
from hashlib import file_digest
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from typing import Any

from manifoldcloud.core.config import REPOSITORY


@contextmanager
def atomic_path(destination: str | Path) -> Iterator[Path]:
    """Yield a sibling .part path and publish it only if the writer succeeds.

    Arguments
    ---------
    destination : str | Path
        Final file path. Its parent directories are created if needed.

    Yields
    ------
    Path
        Temporary path on the same filesystem as the destination.

    Notes
    -----
    An exception from the writer leaves any previous destination intact and removes the temporary file.
    """
    with staged_path(destination) as part:
        yield part
        part.replace(destination)


@contextmanager
def staged_path(destination: str | Path) -> Iterator[Path]:
    """Yield a sibling temporary file and remove it unless the caller moves it.

    Arguments
    ---------
    destination : str | Path
        Final path whose parent folder will hold the temporary file.

    Yields
    ------
    Path
        Path to use while preparing the output for publication.
    """
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(
        dir=destination.parent,
        prefix=f".{destination.name}.",
        suffix=".part",
        delete=False,
    ) as file:
        part = Path(file.name)
    
    try:
        yield part
    finally:
        part.unlink(missing_ok=True)


def write_text(destination: str | Path, content: str) -> None:
    """Publish UTF-8 text atomically.

    Arguments
    ---------
    destination : str | Path
        Final path for the text file.
    content : str
        Entire text to write, including any final newline.
    """
    with atomic_path(destination) as part:
        part.write_text(content, encoding="utf-8")


def write_json(destination: str | Path, data: object) -> None:
    """Publish consistently formatted, standards-compliant JSON.

    Arguments
    ---------
    destination : str | Path
        Final path for the JSON file.
    data : object
        JSON-serializable content containing only finite numeric values.
    """
    write_text(
        destination,
        json.dumps(data, indent=2, sort_keys=True, allow_nan=False) + "\n",
    )


def sha256(path: str | Path) -> str:
    """Return the SHA-256 hex digest without loading the whole file.

    Arguments
    ---------
    path : str | Path
        File to read in binary mode.

    Returns
    -------
    str
        Lowercase hexadecimal SHA-256 digest of the stored bytes.
    """
    with Path(path).open("rb") as file:
        return file_digest(file, "sha256").hexdigest()


def command_line(program: str, arguments: Sequence[str] | None = None) -> str:
    """Describe a command by its script in the repository, however it was started.

    Arguments
    ---------
    program : str
        Path to the Python script relative to the repository.
    arguments : Sequence[str] | None, default None
        Arguments to record after the script name. None reads the arguments of the running command.

    Returns
    -------
    str
        Shell-quoted command beginning with python and the script path.
    """
    return shlex.join([
        "python",
        program,
        *(sys.argv[1:] if arguments is None else arguments),
    ])


@cache
def _versions() -> dict[str, str]:
    """Return the installed versions of Python and packages involved in data processing.

    Returns
    -------
    dict[str, str]
        Versions keyed by package name, with unavailable packages omitted.
    """
    versions = {"python": platform.python_version()}
    for name in (
        "manifoldcloud",
        "numpy",
        "scipy",
        "pandas",
        "pyarrow",
        "h5py",
        "fsspec",
        "aiohttp",
        "requests",
        "astropy",
        "speclite",
        "photerr",
        "matplotlib",
    ):
        try:
            versions[name] = version(name)
        except PackageNotFoundError:
            continue
    return versions


@cache
def _commit() -> str | None:
    """Return the commit of the repository that holds this package.

    Returns
    -------
    str | None
        Output of git rev-parse HEAD in the repository folder, with +changes appended when git --no-optional-locks status --porcelain --untracked-files=no prints anything there. None when the folder is not a git checkout or git cannot be run.

    Notes
    -----
    The value is determined once in a process, so every record of a run names the same commit. The status command runs without optional locks, so naming the commit never writes to .git.
    """
    commands = (
        ["git", "rev-parse", "HEAD"],
        [
            "git",
            "--no-optional-locks",
            "status",
            "--porcelain",
            "--untracked-files=no",
        ],
    )
    try:
        head, changes = (
            subprocess.run(
                command,
                cwd=REPOSITORY,
                capture_output=True,
                text=True,
                check=True,
            ).stdout.strip()
            for command in commands
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    return f"{head}+changes" if changes else head


def load_manifest(path: str | Path) -> dict[str, Any]:
    """Read an existing manifest or return an empty one.

    Arguments
    ---------
    path : str | Path
        Path to the JSON manifest.

    Returns
    -------
    dict[str, Any]
        Manifest with its files mapping, initially empty if the file is absent.

    Raises
    ------
    ValueError
        An existing manifest is invalid JSON or lacks a mapping of file names to records.
    """
    try:
        manifest = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"files": {}}
    if (
        not isinstance(manifest, dict)
        or not isinstance(manifest.get("files"), dict)
        or any(not isinstance(entry, dict) for entry in manifest["files"].values())
    ):
        raise ValueError(f"Invalid files mapping in manifest {path}.")
    return manifest


def _entry_key(manifest_path: str | Path, output: str | Path) -> str:
    """Express an output path relative to the manifest's containing directory.

    Arguments
    ---------
    manifest_path : str | Path
        Path to the JSON manifest.
    output : str | Path
        Path to a file within the manifest directory.

    Returns
    -------
    str
        Relative path used as the key in the files mapping.

    Raises
    ------
    ValueError
        The resolved output lies outside of the resolved manifest folder.
    """
    return str(Path(output).resolve().relative_to(Path(manifest_path).parent.resolve()))


def _portable(source: Any, folder: Path) -> Any:
    """Express local paths relative to the manifest folder; leave URLs and labels alone.

    Arguments
    ---------
    source : Any
        Source label, URL, local path or nested list or tuple of source values.
    folder : Path
        Resolved directory containing the manifest.

    Returns
    -------
    Any
        Source with local paths made relative and sequences converted to lists.

    Notes
    -----
    A manifest then reads the same on every machine, and a data root can be moved without leaving absolute paths behind.
    """
    if isinstance(source, (list, tuple)):
        return [_portable(item, folder) for item in source]
    if isinstance(source, Path) or (isinstance(source, str) and os.path.isabs(source)):
        return Path(os.path.relpath(Path(source).resolve(), folder)).as_posix()
    return source


def portable_source(manifest_path: str | Path, source: Any) -> Any:
    """Express a source in the form that a manifest entry stores it.

    Arguments
    ---------
    manifest_path : str | Path
        Path to the JSON manifest.
    source : Any
        Source label, URL, local file path or nested list or tuple of these values.

    Returns
    -------
    Any
        Source with local paths made relative to the manifest folder and sequences converted to lists.

    Notes
    -----
    A command compares this value with the source of a stored entry to tell whether a file was made from the inputs that the settings name now.
    """
    return _portable(source, Path(manifest_path).parent.resolve())


def verified_entry(
    manifest_path: str | Path,
    output: str | Path,
) -> dict[str, Any] | None:
    """Return the entry if the output file exists and matches its recorded digest.

    Arguments
    ---------
    manifest_path : str | Path
        Path to the JSON manifest.
    output : str | Path
        Path to the file whose SHA-256 is checked.

    Returns
    -------
    dict[str, Any] | None
        Matching manifest entry, or None if either the entry or file is missing or the digest differs.
    """
    entry = load_manifest(manifest_path)["files"].get(_entry_key(manifest_path, output))
    if entry and Path(output).is_file() and sha256(output) == entry.get("sha256"):
        return entry
    return None


@contextmanager
def locked_directory(path: Path, *, shared: bool = False) -> Iterator[None]:
    """Lock a folder that outlives replacements of the files inside it.

    Arguments
    ---------
    path : Path
        Existing directory shared by readers and writers.
    shared : bool, default False
        Allow simultaneous readers. Writers always request exclusive access.

    Yields
    ------
    None
        The lock is held for the duration of the context.
    """
    folder = os.open(path, os.O_RDONLY)
    try:
        fcntl.flock(folder, fcntl.LOCK_SH if shared else fcntl.LOCK_EX)
        yield
    finally:
        os.close(folder)


def _file_entry(
    manifest_path: Path,
    output: Path,
    source: Any,
    command: str,
    row_count: int | None,
    details: dict[str, Any] | None,
) -> dict[str, Any]:
    """Measure the bytes to be recorded, which may still be in a staging file.

    Arguments
    ---------
    manifest_path : Path
        Destination manifest used to make source paths portable.
    output : Path
        File containing the complete output bytes.
    source : Any
        Source label, URL, path or sequence of inputs.
    command : str
        Command that produced the output.
    row_count : int | None
        Number of rows, or None for a file without a row count.
    details : dict[str, Any] | None
        Additional facts about the output, omitted when None.

    Returns
    -------
    dict[str, Any]
        Provenance entry ready for insertion in the destination manifest.
    """
    entry = {
        "source": portable_source(manifest_path, source),
        "command": command,
        "row_count": row_count,
        "package_versions": _versions(),
        "commit": _commit(),
        "sha256": sha256(output),
        "utc_time": datetime.now(UTC).isoformat(),
    }
    if details is not None:
        entry["details"] = details
    return entry


def record_file(
    manifest_path: str | Path,
    output: str | Path,
    *,
    source: Any,
    command: str,
    row_count: int | None,
    details: dict[str, Any] | None = None,
    raw: bool = False,
) -> dict[str, Any]:
    """Record one file using a safe source identifier and command supplied by the caller.

    Arguments
    ---------
    manifest_path : str | Path
        Path to the JSON manifest, whose parent must already exist.
    output : str | Path
        Published file inside the manifest folder.
    source : Any
        Source label, URL, local file path or nested list or tuple of these values.
    command : str
        Portable command line used to write the output.
    row_count : int | None
        Number of rows written, or None for a file with no tabular row count.
    details : dict[str, Any] | None, default None
        Additional JSON-serializable facts about the output. None omits the details field.
    raw : bool, default False
        Whether to remove write permissions from the published file after recording it.

    Returns
    -------
    dict[str, Any]
        Saved manifest entry with checksum, UTC time, package versions and the commit of the code that wrote the file. The commit is None outside a git checkout.
    """
    manifest_path = Path(manifest_path)
    output = Path(output)
    key = _entry_key(manifest_path, output)
    entry = _file_entry(manifest_path, output, source, command, row_count, details)
    with locked_directory(manifest_path.parent):
        manifest = load_manifest(manifest_path)
        manifest["files"][key] = entry
        write_json(manifest_path, manifest)

    # Keep raw files read-only once recorded.
    if raw:
        output.chmod(output.stat().st_mode & ~0o222)
    return entry


def publish_files(
    staged: dict[Path, Path],
    *,
    source: Any,
    command: str,
    row_count: int,
    details: dict[str, Any] | None = None,
) -> None:
    """Publish prepared files and their manifest entries under the same locks.

    Arguments
    ---------
    staged : dict[Path, Path]
        Final output paths mapped to closed temporary files beside them.
    source : Any
        Inputs shared by these outputs, as for record_file.
    command : str
        Command that prepared the files.
    row_count : int
        Number of rows represented by the outputs.
    details : dict[str, Any] | None, default None
        Additional provenance common to the outputs.

    Notes
    -----
    Hash the private files before taking the locks. Hold all destination folders in a fixed order while merging the records and replacing the files. Temporary hard links let us restore the previous set on an exception without copying the catalogues.
    """
    entries = {
        path: _file_entry(
            path.parent / "manifest.json", part, source, command, row_count, details
        )
        for path, part in staged.items()
    }
    replacements = staged.copy()
    with ExitStack() as stack:
        backups = {}
        for folder in sorted({path.parent for path in staged}):
            stack.enter_context(locked_directory(folder))
            manifest = folder / "manifest.json"
            records = load_manifest(manifest)
            for path, entry in entries.items():
                if path.parent == folder:
                    records["files"][path.name] = entry
            part = stack.enter_context(staged_path(manifest))
            write_json(part, records)
            replacements[manifest] = part
            backups[folder] = Path(stack.enter_context(TemporaryDirectory(dir=folder)))

        previous = {}
        for path in replacements:
            if path.exists():
                backup = backups[path.parent] / path.name
                backup.hardlink_to(path)
                previous[path] = backup

        try:
            for path, part in replacements.items():
                part.replace(path)
        except BaseException:
            for path in replacements:
                if path in previous:
                    previous[path].replace(path)
                else:
                    path.unlink(missing_ok=True)
            raise
