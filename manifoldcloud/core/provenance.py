"""Publish complete files atomically and record their provenance and SHA-256."""

import fcntl
import json
import os
import platform
import shlex
import subprocess
import sys
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from functools import cache
from hashlib import file_digest
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from tempfile import NamedTemporaryFile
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
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(
        dir=destination.parent,
        prefix=f".{destination.name}.",
        suffix=".part",
        delete=False,
    ) as file:
        part = Path(file.name)
    
    # Replace the destination only after the writer returns.
    try:
        yield part
        part.replace(destination)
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
    """
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"files": {}}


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
    # Measure the file and assemble its provenance entry.
    manifest_path = Path(manifest_path)
    output = Path(output)
    key = _entry_key(manifest_path, output)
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
    
    # Lock the folder: it outlives the replacement of the manifest and leaves no file behind.
    folder = os.open(manifest_path.parent, os.O_RDONLY)
    try:
        fcntl.flock(folder, fcntl.LOCK_EX)
        manifest = load_manifest(manifest_path)
        manifest["files"][key] = entry
        write_json(manifest_path, manifest)
    finally:
        os.close(folder)
    
    # Keep raw files read-only once recorded.
    if raw:
        output.chmod(output.stat().st_mode & ~0o222)
    return entry
