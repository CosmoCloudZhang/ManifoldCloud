"""Check the offline acquisition report against small fabricated data roots."""

from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from manifoldcloud.acquisition import status
from manifoldcloud.acquisition.fetch_diffsky import diffsky_folder
from manifoldcloud.acquisition.fetch_flagship import flagship_folder
from manifoldcloud.acquisition.flagship import (
    build_count_query,
    build_data_query,
    flagship_box,
)
from manifoldcloud.core.provenance import record_file

CONFIG = SimpleNamespace(
    diffsky=SimpleNamespace(
        catalogue="c_test",
        patches=[7, 6],
        steps=[300, 487],
        columns=["gal_id", "lsst_i_unlensed"],
    ),
    flagship=SimpleNamespace(
        table="t_test",
        columns=["galaxy_id", "lsst_i_el_model3_ext"],
        boxes=SimpleNamespace(
            patch_7=SimpleNamespace(ra_min=10.0, ra_max=11.0, dec_min=0.0, dec_max=1.0),
            patch_6=SimpleNamespace(ra_min=11.0, ra_max=12.0, dec_min=0.0, dec_max=1.0),
        ),
    ),
    cuts=SimpleNamespace(preselection_i=26.5),
)


@pytest.fixture(autouse=True)
def status_reference(monkeypatch: pytest.MonkeyPatch) -> None:
    """Use the two patches and two shells of the fabricated catalogue as reference."""
    data = CONFIG.diffsky
    monkeypatch.setattr(
        "manifoldcloud.core.config.DIFFSKY_REFERENCE",
        (data.catalogue, tuple(data.patches), tuple(data.steps)),
    )


def _store(
    folder: Path,
    name: str,
    rows: int | None,
    *,
    text: str | None = None,
    details: dict[str, Any] | None = None,
) -> Path:
    """Write a generated data file and record its digest.

    Arguments
    ---------
    folder : pathlib.Path
        Destination folder for the file and manifest.
    name : str
        Filename, also written into the file as its contents when no text is given.
    rows : int | None
        Galaxy count to record. None marks a supporting file.
    text : str | None, default None
        Contents of the file. None writes the filename.
    details : dict[str, Any] | None, default None
        Details of the record. None records none.

    Returns
    -------
    pathlib.Path
        Path to the generated file.
    """
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes((name if text is None else text).encode())
    record_file(
        folder / "manifest.json",
        path,
        source="fixture",
        command="test",
        row_count=rows,
        details=details,
    )
    return path


def _shell_details(config: SimpleNamespace, patch: int) -> dict[str, Any]:
    """Return the four keys that the record of a shell holds about its acquisition.

    Arguments
    ---------
    config : types.SimpleNamespace
        Settings that the shell is recorded as fetched with.
    patch : int
        Fabricated patch number.

    Returns
    -------
    dict[str, Any]
        Catalogue, patch, acquisition limit and columns.
    """
    return {
        "catalogue": config.diffsky.catalogue,
        "patch": patch,
        "preselection_i": config.cuts.preselection_i,
        "columns": list(config.diffsky.columns),
    }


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
    """Store the files of both catalogues for one patch as fetched with CONFIG.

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
    details = _shell_details(CONFIG, patch)
    shell = _store(diffsky, "shell_300.parquet", patch, details=details)
    _store(diffsky, "shell_487.parquet", 5, details=details)
    _store(diffsky, "diffsky_c_test_transmission_curves.hdf5", None)
    
    # Each query is recorded before its result.
    box = flagship_box(CONFIG, patch)
    query = build_data_query(
        CONFIG.flagship.table,
        CONFIG.flagship.columns,
        [box],
        i_limit=CONFIG.cuts.preselection_i,
    )
    queries = {
        "query.sql": query,
        "count_query.sql": build_count_query(CONFIG.flagship.table, [box]),
    }
    for name in status.FLAGSHIP_FILES.values():
        _store(
            flagship,
            name,
            11 if name == "flagship.parquet" else None,
            text=queries.get(name),
        )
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


@pytest.mark.parametrize("steps", [[], [300], [300, 300]])
def test_report_rejects_an_incomplete_shell_list(tmp_path: Path, steps: list[int]) -> None:
    """Cached shells cannot make an incomplete or repeated shell list pass the report.

    Arguments
    ---------
    steps : list[int]
        Invalid shell list supplied in the settings.
    """
    for patch in CONFIG.diffsky.patches:
        _store_patch(tmp_path, patch)
    changed = deepcopy(CONFIG)
    changed.diffsky.steps = steps
    with pytest.raises(ValueError, match="diffsky.steps"):
        status.report(tmp_path, changed)
    with pytest.raises(ValueError, match="diffsky.steps"):
        status.check_raw_settings("diffsky", tmp_path, changed)


def test_report_rejects_an_interrupted_count_query(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An intact result older than its count query fails status without invalidating the data query."""
    for patch in CONFIG.diffsky.patches:
        _store_patch(tmp_path, patch)
    folder = flagship_folder(tmp_path, CONFIG, 7)
    query = (folder / "count_query.sql").read_text()
    _store(folder, "count_query.sql", None, text=query)
    assert status.report(tmp_path, CONFIG) is False
    assert "stored count query" in capsys.readouterr().out
    assert status.flagship_status(tmp_path, CONFIG, 7)["current"] is True
    status.check_raw_settings("flagship", tmp_path, CONFIG)


def test_report_names_files_fetched_with_other_settings(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The report names the shells and the data query of other settings and calls the acquisition incomplete."""
    other = "  fetched with other settings: "
    stale = "  the stored data query is not the query of the present settings"
    assert status.report(tmp_path, CONFIG) is False
    text = capsys.readouterr().out
    assert other not in text and stale not in text
    for patch in CONFIG.diffsky.patches:
        _store_patch(tmp_path, patch)
        assert status.diffsky_status(tmp_path, CONFIG, patch)["other_settings"] == []
        assert status.flagship_status(tmp_path, CONFIG, patch)["current"] is True
    
    # One shell recorded with a brighter limit is named, and the queries stay current.
    changed = deepcopy(CONFIG)
    changed.cuts.preselection_i = 25.5
    _store(
        diffsky_folder(tmp_path, CONFIG, 6),
        "shell_300.parquet",
        6,
        details=_shell_details(changed, 6),
    )
    assert status.report(tmp_path, CONFIG) is False
    lines = capsys.readouterr().out.splitlines()
    assert "Diffsky c_test patch 6: 2 of 2 shells verified, 11 rows" in lines
    assert [line for line in lines if line.startswith(other)] == [f"{other}300"]
    assert stale not in lines
    assert lines[-1] == "Acquisition incomplete."
    
    # Under a brighter limit every other shell and both data queries belong to other settings.
    assert status.report(tmp_path, changed) is False
    lines = capsys.readouterr().out.splitlines()
    assert [line for line in lines if line.startswith(other)] == [
        f"{other}300, 487",
        f"{other}487",
    ]
    assert lines.count(stale) == 2
    assert lines[-1] == "Acquisition incomplete."
    assert status.diffsky_status(tmp_path, changed, 7)["other_settings"] == [300, 487]
    assert status.flagship_status(tmp_path, changed, 7)["current"] is False
    
    # Another table changes both queries.
    changed = deepcopy(CONFIG)
    changed.flagship.table = "t_other"
    _store_patch(tmp_path, 6)
    assert status.report(tmp_path, CONFIG) is True
    capsys.readouterr()
    assert status.report(tmp_path, changed) is False
    lines = capsys.readouterr().out.splitlines()
    assert lines.count(stale) == 2
    assert sum("stored count query" in line for line in lines) == 2
    assert not [line for line in lines if line.startswith(other)]
    assert lines[-1] == "Acquisition incomplete."
