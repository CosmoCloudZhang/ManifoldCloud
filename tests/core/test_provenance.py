"""Verify atomic publication, streaming SHA-256 and resumable manifest entries."""

import hashlib
from multiprocessing import get_context
from pathlib import Path

import pytest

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
