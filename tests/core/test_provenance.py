"""Verify atomic publication, streaming SHA-256 and resumable manifest entries."""

import hashlib
import re
import subprocess
from collections.abc import Iterator
from multiprocessing import get_context
from pathlib import Path

import pytest

from manifoldcloud.core import provenance
from manifoldcloud.core.config import REPOSITORY
from manifoldcloud.core.provenance import (
    atomic_path,
    command_line,
    load_manifest,
    record_file,
    verified_entry,
)


def _record_parallel_output(folder: Path, index: int) -> None:
    """Write and record one numbered output for the manifest tests.

    Arguments
    ---------
    folder : Path
        Directory holding the numbered output and the shared manifest.
    index : int
        Number used to make the output path distinct for each writer.
    """
    output = folder / f"rows_{index}.txt"
    output.write_text(str(index), encoding="utf-8")
    record_file(
        folder / "manifest.json",
        output,
        source="fixture",
        command="test",
        row_count=1,
    )


def test_atomic_file_and_manifest(tmp_path: Path) -> None:
    """Atomic publication records a read-only raw file and detects later byte changes."""
    output = tmp_path / "rows.parquet"
    manifest = tmp_path / "manifest.json"
    payload = b"test catalogue data"
    with atomic_path(output) as part:
        assert part.name.endswith(".part")
        assert not output.exists()
        part.write_bytes(payload)
    assert output.read_bytes() == payload
    assert not part.exists()
    assert verified_entry(manifest, output) is None
    
    # Check the published file against its manifest entry.
    record_file(
        manifest,
        output,
        source="fixture",
        command="test",
        row_count=7,
        raw=True,
    )
    entry = load_manifest(manifest)["files"][output.name]
    assert entry["sha256"] == hashlib.sha256(payload).hexdigest()
    assert entry["row_count"] == 7
    assert entry["utc_time"].endswith("+00:00")
    assert entry["package_versions"]["python"]
    assert not output.stat().st_mode & 0o222
    assert verified_entry(manifest, output) == entry
    with atomic_path(output) as part:
        part.write_bytes(b"different bytes")
    assert verified_entry(manifest, output) is None


@pytest.fixture
def fresh_commit() -> Iterator[None]:
    """Let a test determine the commit anew, and the tests after it as well."""
    provenance._commit.cache_clear()
    yield
    provenance._commit.cache_clear()


def test_record_names_the_commit_of_the_code(
    tmp_path: Path,
    fresh_commit: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A record holds the commit directly after the package versions, marked when tracked files differ from it, determined once in a process and read without optional locks.

    Arguments
    ---------
    fresh_commit : None
        Clears the stored commit before and after the test.
    """
    head = "0123456789abcdef0123456789abcdef01234567"
    replies = {"rev-parse": f"{head}\n", "--no-optional-locks": ""}
    calls = []
    
    def git(
        command: list[str],
        **options: object,
    ) -> subprocess.CompletedProcess[str]:
        """Answer the two git commands from the fabricated replies.

        Arguments
        ---------
        command : list[str]
            Command line that the record asks for.
        **options : object
            Options of subprocess.run, of which the working folder is checked.

        Returns
        -------
        subprocess.CompletedProcess[str]
            Successful result whose output is the reply for the word after git.
        """
        assert options["cwd"] == REPOSITORY
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, stdout=replies[command[1]])
    
    monkeypatch.setattr(provenance.subprocess, "run", git)
    output = tmp_path / "rows.txt"
    output.write_text("rows", encoding="utf-8")
    manifest = tmp_path / "manifest.json"
    options = {"source": "fixture", "command": "test", "row_count": 1}
    entry = record_file(manifest, output, **options)
    assert list(entry)[3:5] == ["package_versions", "commit"]
    assert entry["commit"] == head
    assert load_manifest(manifest)["files"][output.name]["commit"] == head
    assert calls == [
        ["git", "rev-parse", "HEAD"],
        ["git", "--no-optional-locks", "status", "--porcelain", "--untracked-files=no"],
    ]
    
    # The commit is determined once in a process.
    replies["--no-optional-locks"] = " M manifoldcloud/core/provenance.py\n"
    assert record_file(manifest, output, **options)["commit"] == head
    assert len(calls) == 2
    provenance._commit.cache_clear()
    assert record_file(manifest, output, **options)["commit"] == f"{head}+changes"


@pytest.mark.parametrize(
    "failure",
    [
        subprocess.CalledProcessError(128, ["git", "rev-parse", "HEAD"]),
        FileNotFoundError("git"),
    ],
)
def test_record_holds_no_commit_when_git_fails(
    tmp_path: Path,
    fresh_commit: None,
    monkeypatch: pytest.MonkeyPatch,
    failure: Exception,
) -> None:
    """A record holds None as its commit outside a git checkout or without git.

    Arguments
    ---------
    fresh_commit : None
        Clears the stored commit before and after the test.
    failure : Exception
        Error that the git command raises.
    """
    
    def git(command: list[str], **options: object) -> None:
        """Fail as git does outside a checkout or when it is not installed.

        Arguments
        ---------
        command : list[str]
            Command line that the record asks for.
        **options : object
            Options of subprocess.run, which the stub does not use.

        Raises
        ------
        Exception
            Always, with the parametrised failure.
        """
        raise failure
    
    monkeypatch.setattr(provenance.subprocess, "run", git)
    output = tmp_path / "rows.txt"
    output.write_text("rows", encoding="utf-8")
    entry = record_file(
        tmp_path / "manifest.json",
        output,
        source="fixture",
        command="test",
        row_count=1,
    )
    assert "commit" in entry and entry["commit"] is None


def test_the_commit_of_this_checkout_has_forty_hexadecimal_digits(
    fresh_commit: None,
) -> None:
    """The real git commands give 40 hexadecimal digits with or without the mark of changes, or None outside a checkout.

    Arguments
    ---------
    fresh_commit : None
        Clears the stored commit before and after the test.
    """
    commit = provenance._commit()
    if (REPOSITORY / ".git").exists():
        assert re.fullmatch(r"[0-9a-f]{40}(\+changes)?", commit)
    else:
        assert commit is None or re.fullmatch(r"[0-9a-f]{40}(\+changes)?", commit)


@pytest.mark.parametrize("record", ["null", "{}", '{"files":[]}', '{"files":{"x":1}}'])
def test_malformed_manifest_is_not_overwritten(tmp_path: Path, record: str) -> None:
    """A malformed existing manifest stops publication without replacing prior files.

    Arguments
    ---------
    record : str
        JSON with an invalid manifest container or entry.
    """
    path = tmp_path / "result"
    path.write_text("original")
    manifest = tmp_path / "manifest.json"
    manifest.write_text(record)
    with provenance.staged_path(path) as part:
        part.write_text("new")
        with pytest.raises(ValueError, match="manifest"):
            provenance.publish_files(
                {path: part}, source="fixture", command="test", row_count=1
            )
    assert path.read_text() == "original"
    assert manifest.read_text() == record
    assert set(tmp_path.iterdir()) == {path, manifest}


def test_write_failure_preserves_previous_file(tmp_path: Path) -> None:
    """A failed write leaves the previous file and removes its temporary replacement."""
    output = tmp_path / "summary.json"
    output.write_text("original")
    with pytest.raises(RuntimeError, match="interrupted"):
        with atomic_path(output) as part:
            part.write_text("unfinished")
            raise RuntimeError("interrupted")
    assert output.read_text() == "original"
    assert list(tmp_path.iterdir()) == [output]


def test_manifest_holds_no_machine_paths(tmp_path: Path) -> None:
    """The manifest stores local sources relative to its own folder."""
    folder = tmp_path / "processed"
    source = tmp_path / "raw" / "shell.parquet"
    output = folder / "table.parquet"
    for path, payload in ((source, b"raw"), (output, b"rows")):
        path.parent.mkdir()
        path.write_bytes(payload)
    manifest = folder / "manifest.json"
    labels = ["https://example.org/shell.hdf5", "CosmoHub catalogue 353"]
    entry = record_file(
        manifest,
        output,
        source=[source, str(source), *labels],
        command=command_line("scripts/catalogue/build.py", ["--catalogue", "diffsky"]),
        row_count=1,
    )
    assert entry["source"] == ["../raw/shell.parquet", "../raw/shell.parquet", *labels]
    assert entry["command"] == "python scripts/catalogue/build.py --catalogue diffsky"
    assert str(tmp_path) not in manifest.read_text()
    assert list(load_manifest(manifest)["files"]) == ["table.parquet"]


def test_recording_leaves_only_the_outputs_and_the_manifest(tmp_path: Path) -> None:
    """Recording two files leaves only the outputs and their manifest."""
    _record_parallel_output(tmp_path, 0)
    _record_parallel_output(tmp_path, 1)
    assert {path.name for path in tmp_path.iterdir()} == {
        "rows_0.txt",
        "rows_1.txt",
        "manifest.json",
    }


def test_parallel_records_keep_every_entry(tmp_path: Path) -> None:
    """Eight spawned writers each leave an entry in the shared manifest."""
    context = get_context("spawn")
    processes = []
    try:
        for index in range(8):
            process = context.Process(
                target=_record_parallel_output,
                args=(tmp_path, index),
            )
            process.start()
            processes.append(process)
        for process in processes:
            process.join(timeout=30)
            assert process.exitcode == 0
    finally:
        for process in processes:
            if process.is_alive():
                process.terminate()
                process.join()
            process.close()
    assert set(load_manifest(tmp_path / "manifest.json")["files"]) == {
        f"rows_{index}.txt" for index in range(8)
    }
