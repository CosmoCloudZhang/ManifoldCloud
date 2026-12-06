"""Check the offline acquisition report against small fabricated data roots."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from manifoldcloud.acquisition import status
from manifoldcloud.acquisition.fetch_diffsky import diffsky_folder
from manifoldcloud.acquisition.fetch_flagship import flagship_folder
from manifoldcloud.core.provenance import record_file

CONFIG = SimpleNamespace(
    diffsky=SimpleNamespace(catalogue="c_test", patches=[7, 6], steps=[300, 487]),
)


def _store(folder: Path, name: str, rows: int | None) -> Path:
    """Write a generated data file and record its digest.

    Arguments
    ---------
    folder : pathlib.Path
        Destination folder for the file and manifest.
    name : str
        Filename written into the file as its contents.
    rows : int | None
        Galaxy count to record. None marks a supporting file.

    Returns
    -------
    pathlib.Path
        Path to the generated file.
    """
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(name.encode())
    record_file(
        folder / "manifest.json",
        path,
        source="fixture",
        command="test",
        row_count=rows,
    )
    return path


def test_empty_root_is_incomplete(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The report identifies all shells as missing from an empty root."""
    assert status.report(tmp_path, CONFIG) is False
    text = capsys.readouterr().out
    assert (
        "Diffsky c_test patch 7: 0 of 2 shells verified" in text
        and "missing or changed steps: 300, 487" in text
    )
    assert "Diffsky c_test patch 6: 0 of 2 shells verified" in text
    assert "Acquisition incomplete." in text


def _store_patch(root: Path, patch: int) -> Path:
    """Store the files of both catalogues for one patch.

    Arguments
    ---------
    root : pathlib.Path
        Catalogue data root.
    patch : int
        Fabricated patch number.

    Returns
    -------
    pathlib.Path
        Path to the step 300 shell.
    """
    diffsky = diffsky_folder(root, CONFIG, patch)
    flagship = flagship_folder(root, CONFIG, patch)
    assert flagship == root / "raw" / "flagship2" / f"patch_{patch}"
    shell = _store(diffsky, "shell_300.parquet", patch)
    _store(diffsky, "shell_487.parquet", 5)
    _store(diffsky, "diffsky_c_test_transmission_curves.hdf5", None)
    for name in status.FLAGSHIP_FILES.values():
        _store(flagship, name, 11 if name == "flagship.parquet" else None)
    return shell


def test_missing_second_patch(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The report distinguishes a complete patch and a missing patch."""
    _store_patch(tmp_path, 7)
    assert status.report(tmp_path, CONFIG) is False
    lines = capsys.readouterr().out.splitlines()
    assert [line for line in lines if "patch " in line] == [
        "Diffsky c_test patch 7: 2 of 2 shells verified, 12 rows",
        "Flagship 2 patch 7: 4 of 4 files verified, 11 rows",
        "Diffsky c_test patch 6: 0 of 2 shells verified, 0 rows",
        "Flagship 2 patch 6: 0 of 4 files verified",
    ]
    assert lines[-1] == "Acquisition incomplete."


def test_complete_root_and_a_changed_file(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The report totals verified rows per patch and detects a changed shell."""
    _store_patch(tmp_path, 7)
    shell = _store_patch(tmp_path, 6)
    assert status.report(tmp_path, CONFIG) is True
    text = capsys.readouterr().out
    assert "Diffsky c_test patch 7: 2 of 2 shells verified, 12 rows" in text
    assert "Diffsky c_test patch 6: 2 of 2 shells verified, 11 rows" in text
    assert "Flagship 2 patch 7: 4 of 4 files verified, 11 rows" in text
    assert "Flagship 2 patch 6: 4 of 4 files verified, 11 rows" in text
    assert text.endswith("Acquisition complete.\n")
    
    shell.write_bytes(b"changed after acquisition")
    assert status.diffsky_status(tmp_path, CONFIG, 6)["missing"] == [300]
    monkeypatch.setattr(status, "load", lambda: CONFIG)
    with pytest.raises(SystemExit) as error:
        status.main(["--data-root", str(tmp_path)])
    assert error.value.code == 1
