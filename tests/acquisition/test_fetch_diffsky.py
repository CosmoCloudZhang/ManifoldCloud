"""Exercise the Diffsky fetch command using the two local files of a shell."""

import os
import shutil
import subprocess
import sys
import tomllib
from collections.abc import Iterator, Mapping, Sequence
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import h5py
import numpy as np
import pandas as pd
import pytest

from manifoldcloud.acquisition import diffsky, fetch_diffsky
from manifoldcloud.core.config import DIFFSKY_REFERENCE, load
from manifoldcloud.core.provenance import (
    atomic_path,
    load_manifest,
    record_file,
    verified_entry,
)

SCRIPT = (
    Path(__file__).resolve().parents[2] / "scripts" / "acquisition" / "fetch_diffsky.py"
)
# A small catalogue for the offline check; none of its steps is a reference shell.
CONFIG = SimpleNamespace(
    diffsky=SimpleNamespace(
        catalogue="c_test",
        steps=[97, 100, 102],
        patches=[14, 13],
        area_deg2=64.4578,
        columns=["gal_id", "lc_patch", "ra", "dec", "lsst_i_unlensed"],
    ),
    flagship=SimpleNamespace(
        boxes=SimpleNamespace(
            patch_14=SimpleNamespace(
                ra_min=180.0,
                ra_max=210.0,
                dec_min=75.6385,
                dec_max=80.9313,
            ),
            patch_13=SimpleNamespace(
                ra_min=150.0,
                ra_max=180.0,
                dec_min=75.6385,
                dec_max=80.9313,
            ),
        ),
    ),
    cuts=SimpleNamespace(preselection_i=26.5),
)
# The two source files of step 487: the resolved haloes, then the synthetic haloes.
SOURCES = (
    "lc_cores-487.14.diffsky_gals.hdf5",
    "lc_cores-487.14.diffsky_gals.synthetic_halos.hdf5",
)


def test_reference_values_belong_to_the_default_settings() -> None:
    """The recorded reference values were measured on the build and patches of the default settings."""
    settings = SCRIPT.parents[2] / "config" / "default.toml"
    with settings.open("rb") as source:
        default = tomllib.load(source)["diffsky"]
    patches = tuple(default["patches"])
    assert (default["catalogue"], patches) == DIFFSKY_REFERENCE[:2], (
        "Measure REFERENCE_COUNTS, REFERENCE_STEP_300_BRIGHT and FULL_SOURCE_BYTES "
        "of the Diffsky fetch and DEPTH_REFERENCE of the validation on the new build "
        "or patch."
    )
    for reference in (
        fetch_diffsky.REFERENCE_COUNTS,
        fetch_diffsky.REFERENCE_STEP_300_BRIGHT,
        fetch_diffsky.FULL_SOURCE_BYTES,
    ):
        assert reference.keys() == set(patches)
    assert tuple(default["steps"]) == DIFFSKY_REFERENCE[2], (
        "Measure FULL_SOURCE_BYTES of the Diffsky fetch on the new step list."
    )


@pytest.fixture
def three_shell_reference(monkeypatch: pytest.MonkeyPatch) -> None:
    """Use the three shells and two patches of the fabricated catalogue as reference."""
    data = CONFIG.diffsky
    monkeypatch.setattr(
        "manifoldcloud.core.config.DIFFSKY_REFERENCE",
        (data.catalogue, tuple(data.patches), tuple(data.steps)),
    )


def _write_source(path: Path, label: str, columns: Mapping[str, np.ndarray]) -> None:
    """Write one uncompressed source file in the published layout.

    Arguments
    ---------
    path : pathlib.Path
        Destination HDF5 file.
    label : str
        Version label stored in the metadata group.
    columns : collections.abc.Mapping[str, numpy.ndarray]
        Values of shape (rows,) keyed by stored column name. The positions go to ra_nfw and dec_nfw, and a name ending in _unlensed to the group of magnitudes.
    """
    with h5py.File(path, "w") as file:
        file.create_group("metadata").attrs["mock_version_name"] = label
        data = file.create_group("data")
        for column, values in columns.items():
            if column.endswith("_unlensed"):
                name = f"unlensed_magnitudes/{column.removesuffix("_unlensed")}"
            else:
                name = {"ra": "ra_nfw", "dec": "dec_nfw"}.get(column, column)
            data.create_dataset(name, data=values)


@pytest.fixture
def fetch_fixture(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[Path, Path, Path, list[str]]:
    """Create the two local files of a Diffsky shell and its transmission curves, with settings and arguments to fetch it.

    Returns
    -------
    tuple[pathlib.Path, pathlib.Path, pathlib.Path, list[str]]
        Source folder, empty data root, expected Parquet path and base arguments for patch 14. The command loads settings whose only step is 487 in this process, and the recorded source size of patch 14 is that of the two files.
    """
    config = load()
    config.diffsky.steps = [487]
    monkeypatch.setattr(fetch_diffsky, "load", lambda: config)
    source = tmp_path / "source" / config.diffsky.catalogue
    source.mkdir(parents=True)
    files = (
        ([1, 2, 3], [20.0, 26.5, 26.6], [0.0, 0.5, 0.0], [0.011, 0.012, 0.02]),
        ([4, 5], [26.0, np.nan], [0.5, 0.0], [0.005, 0.015]),
    )
    for name, (ids, magnitudes, merged, redshifts) in zip(SOURCES, files, strict=True):
        values = {
            "gal_id": np.array(ids, dtype=np.int64),
            "lc_patch": np.full(len(ids), 14, dtype=np.int64),
            "ra": np.full(len(ids), 195.0),
            "dec": np.full(len(ids), 78.0),
            "redshift_true": np.array(redshifts, dtype=np.float32),
            "lsst_i_unlensed": np.array(magnitudes, dtype=np.float32),
            "p_merge": np.array(merged, dtype=np.float32),
        }
        columns = {
            column: values.get(column, np.ones(len(ids), dtype=np.float32))
            for column in config.diffsky.columns
        }
        _write_source(source / name, config.diffsky.catalogue, columns)
    diffsky.curves_location(source, config.diffsky.catalogue).write_bytes(
        b"filter curves"
    )
    _record_source_size(monkeypatch, source, [487])
    
    data_root = tmp_path / "data"
    data_root.mkdir()
    output = fetch_diffsky.diffsky_folder(data_root, config, 14) / "shell_487.parquet"
    arguments = [
        "--data-root",
        str(data_root),
        "--location",
        str(source),
        "--patch",
        "14",
    ]
    return source, data_root, output, arguments


@pytest.fixture
def complete_fixture(
    fetch_fixture: tuple[Path, Path, Path, list[str]],
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[SimpleNamespace, Path, list[str]]:
    """Extend the settings to two steps and give the source folder every file of patch 14.

    Arguments
    ---------
    fetch_fixture : tuple[pathlib.Path, pathlib.Path, pathlib.Path, list[str]]
        Source folder with the two files of step 487, empty data root, expected output and base arguments.

    Returns
    -------
    tuple[types.SimpleNamespace, pathlib.Path, list[str]]
        Settings with steps 475 and 487 that the command loads in this process, the folder of patch 14 in the data root, and the arguments of a fetch of patch 14 from the source folder. The recorded source size of patch 14 is that of the four files.
    """
    source, _, output, arguments = fetch_fixture
    config = fetch_diffsky.load()
    config.diffsky.steps = [475, 487]
    _copy_sources(source, 475)
    _record_source_size(monkeypatch, source, config.diffsky.steps)
    return config, output.parent, [*arguments, "--fetch"]


def _copy_sources(source: Path, step: int) -> None:
    """Give another step the two source files of step 487.

    Arguments
    ---------
    source : pathlib.Path
        Folder that holds the two source files of step 487.
    step : int
        Simulation step whose two files are written.
    """
    for name in SOURCES:
        shutil.copyfile(source / name, source / name.replace("-487.", f"-{step}."))


def _record_source_size(
    monkeypatch: pytest.MonkeyPatch,
    source: Path,
    steps: Sequence[int],
    patch: int = 14,
) -> None:
    """Use the fabricated shells and their total size as the reference for a patch.

    Arguments
    ---------
    monkeypatch : pytest.MonkeyPatch
        Fixture that restores the recorded size when the test ends.
    source : pathlib.Path
        Folder that holds the two source files of every given step.
    steps : collections.abc.Sequence[int]
        Simulation steps whose files are measured.
    patch : int, default 14
        Sky patch number in the file names.
    """
    size = sum(
        path.stat().st_size
        for step in steps
        for path in diffsky.shell_locations(source, step, patch)
    )
    monkeypatch.setitem(fetch_diffsky.FULL_SOURCE_BYTES, patch, size)
    monkeypatch.setattr(
        "manifoldcloud.core.config.DIFFSKY_REFERENCE",
        (*DIFFSKY_REFERENCE[:2], tuple(steps)),
    )


def _store_shell(
    folder: Path,
    step: int,
    magnitudes: Sequence[float],
    *,
    labels: list[int] | None = None,
    patches: list[int] | None = None,
    positions: list[tuple[float, float]] | None = None,
    rows: int | None = None,
    columns: list[str] | None = None,
    record: dict[str, Any] | None = None,
) -> Path:
    """Write a fabricated Parquet shell and its manifest entry.

    Arguments
    ---------
    folder : pathlib.Path
        Destination folder for the shell and manifest, named patch_<number>. The record names that patch.
    step : int
        Simulation step used in the filename and as the default row label.
    magnitudes : collections.abc.Sequence[float]
        Unlensed i-band magnitudes in mag, one per galaxy.
    labels : list[int] | None, default None
        Simulation step per galaxy, in row order. None uses the shell step for every row.
    patches : list[int] | None, default None
        Sky patch number per galaxy, in row order. None uses patch 14 for every row.
    positions : list[tuple[float, float]] | None, default None
        Right ascension and declination per galaxy in degrees, in row order. None puts every row at the middle of the box.
    rows : int | None, default None
        Row count to record in the manifest. None uses the table's row count.
    columns : list[str] | None, default None
        Columns to write, in file order. None or an empty list writes every column.
    record : dict[str, Any] | None, default None
        Acquisition settings that replace those of CONFIG in the record, keyed by catalogue, patch, preselection_i or columns. A value of None leaves the key out of the record. None records the settings of CONFIG.

    Returns
    -------
    pathlib.Path
        Path to the generated Parquet shell.
    """
    folder.mkdir(parents=True, exist_ok=True)
    positions = [(195.0, 78.0)] * len(magnitudes) if positions is None else positions
    table = pd.DataFrame(
        {
            "gal_id": np.arange(len(magnitudes), dtype=np.int64),
            "lc_patch": (
                np.full(len(magnitudes), 14, dtype=np.int64)
                if patches is None
                else patches
            ),
            "ra": np.array([ra for ra, _ in positions], dtype=np.float64),
            "dec": np.array([dec for _, dec in positions], dtype=np.float64),
            "lsst_i_unlensed": np.array(magnitudes, dtype=np.float32),
            "is_synthetic": np.zeros(len(magnitudes), dtype=bool),
            "step": (
                np.full(len(magnitudes), step, dtype=np.int64)
                if labels is None
                else labels
            ),
        }
    )
    path = folder / f"shell_{step}.parquet"
    table[columns or list(table)].to_parquet(path, index=False)
    count = len(table) if rows is None else rows
    details = {
        "catalogue": CONFIG.diffsky.catalogue,
        "patch": int(folder.name.removeprefix("patch_")),
        "preselection_i": CONFIG.cuts.preselection_i,
        "columns": list(CONFIG.diffsky.columns),
        "rows_before": count,
        "rows_after": count,
        "synthetic_before": 0,
        **(record or {}),
    }
    record_file(
        folder / "manifest.json",
        path,
        source="fixture",
        command="test",
        row_count=count,
        details={key: value for key, value in details.items() if value is not None},
    )
    return path


def _store_curves(folder: Path) -> Path:
    """Write a stand-in for the transmission curves and record its digest.

    Arguments
    ---------
    folder : pathlib.Path
        Existing shell folder that holds the manifest.

    Returns
    -------
    pathlib.Path
        Path to the generated curves file.
    """
    curves = folder / f"diffsky_{CONFIG.diffsky.catalogue}_transmission_curves.hdf5"
    curves.write_bytes(b"filter curves")
    record_file(
        folder / "manifest.json",
        curves,
        source="fixture",
        command="test",
        row_count=None,
    )
    return curves


def test_check_leaves_data_root_empty(
    fetch_fixture: tuple[Path, Path, Path, list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The check operation reports the source size of the shell and writes no data.

    Arguments
    ---------
    fetch_fixture : tuple[pathlib.Path, pathlib.Path, pathlib.Path, list[str]]
        Source folder, empty data root, expected output and base arguments.
    """
    source, data_root, _, arguments = fetch_fixture
    fetch_diffsky.main([*arguments, "--check"])
    text = capsys.readouterr().out
    size = sum((source / name).stat().st_size for name in SOURCES)
    assert f"Step 487: {size:,} source bytes" in text
    assert f"Total source size: {size:,} bytes across 2 files of 1 shells" in text
    assert not list(data_root.iterdir())


def test_check_adds_the_two_files_of_each_shell(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The check lists each shell with the size of its two files and compares the total with the recorded size."""
    lengths = {475: (10, 20), 487: (300, 4_000)}
    for step, pair in lengths.items():
        for suffix, length in zip(("", ".synthetic_halos"), pair, strict=True):
            path = tmp_path / f"lc_cores-{step}.14.diffsky_gals{suffix}.hdf5"
            path.write_bytes(bytes(length))
    
    # The total must match the recorded size, and the sizes are listed before it is compared.
    with pytest.raises(ValueError, match="Full Diffsky source size differs"):
        fetch_diffsky.check(tmp_path, [475, 487], 14)
    assert capsys.readouterr().out.splitlines() == [
        "Step 475: 30 source bytes",
        "Step 487: 4,300 source bytes",
        "Total source size: 4,330 bytes across 4 files of 2 shells",
    ]
    
    # The files of another patch are absent, so the patch is part of their names.
    with pytest.raises(FileNotFoundError, match=r"lc_cores-487\.15\.diffsky_gals"):
        fetch_diffsky.check(tmp_path, [487], 15)
    monkeypatch.setitem(fetch_diffsky.FULL_SOURCE_BYTES, 14, 4_330)
    capsys.readouterr()
    fetch_diffsky.check(tmp_path, [475, 487], 14)
    assert capsys.readouterr().out.splitlines()[-1] == (
        "The total matches the size recorded for the catalogue."
    )
    for path in diffsky.shell_locations(tmp_path, 487, 13):
        path.write_bytes(b"fixture")
    monkeypatch.setitem(fetch_diffsky.FULL_SOURCE_BYTES, 13, 14)
    fetch_diffsky.check(tmp_path, [487], 13)
    assert capsys.readouterr().out.splitlines()[-1] == (
        "The total matches the size recorded for the catalogue."
    )


def test_check_selects_one_patch_or_checks_both_in_settings_order(
    fetch_fixture: tuple[Path, Path, Path, list[str]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The check selects patch 13 explicitly or processes both patches in order.

    Arguments
    ---------
    fetch_fixture : tuple[pathlib.Path, pathlib.Path, pathlib.Path, list[str]]
        Source folder, empty data root, expected output and base arguments for patch 14.
    """
    source, data_root, _, arguments = fetch_fixture
    for path in diffsky.shell_locations(source, 487, 13):
        path.write_bytes(b"fixture")
    _record_source_size(monkeypatch, source, [487], 13)
    arguments = arguments[:-2]
    fetch_diffsky.main([*arguments, "--check", "--patch", "13"])
    text = capsys.readouterr().out
    assert text.splitlines()[0] == "Diffsky patch 13"
    assert "Diffsky patch 14" not in text
    assert "Total source size: 14 bytes across 2 files of 1 shells" in text
    fetch_diffsky.main([*arguments, "--check"])
    text = capsys.readouterr().out
    assert [line for line in text.splitlines() if line.startswith("Diffsky patch")] == [
        "Diffsky patch 14",
        "Diffsky patch 13",
    ]
    assert not list(data_root.iterdir())


def test_fetch_filters_rows_and_repairs_a_corrupt_resume(
    fetch_fixture: tuple[Path, Path, Path, list[str]],
) -> None:
    """Fetch joins the two files, applies the magnitude cut, reuses intact output and repairs corruption.

    Arguments
    ---------
    fetch_fixture : tuple[pathlib.Path, pathlib.Path, pathlib.Path, list[str]]
        Source folder, data root, expected output and base arguments.
    """
    source, _, output, arguments = fetch_fixture
    manifest = output.with_name("manifest.json")
    config = load()
    fetch_diffsky.main([*arguments, "--fetch"])
    
    # Check the selected values, with the rows of the resolved haloes first.
    table = pd.read_parquet(output)
    assert list(table.columns) == [*config.diffsky.columns, "is_synthetic", "step"]
    assert table["gal_id"].tolist() == [1, 4]
    assert table["is_synthetic"].tolist() == [False, True]
    assert table["step"].tolist() == [487, 487]
    assert table["lc_patch"].tolist() == [14, 14]
    assert table["lsst_i_unlensed"].tolist() == [20.0, 26.0]
    
    # Check the two sources and the raw counts recorded in the manifest.
    original = verified_entry(manifest, output)
    assert original is not None
    assert original["row_count"] == 2
    assert [Path(item).name for item in original["source"]] == list(SOURCES)
    assert not any(item.startswith("/") for item in original["source"])
    details = original["details"]
    assert details["catalogue"] == config.diffsky.catalogue
    assert details["patch"] == 14
    assert details["source_bytes"] == sum(
        (source / name).stat().st_size for name in SOURCES
    )
    assert details["z_range"] == pytest.approx([0.005, 0.02])
    assert details["rows"] == {"cores": 3, "synth_cores": 2}
    members = 1 + sum(
        not column.endswith("_unlensed") for column in config.diffsky.columns
    )
    assert details["members"] == {"cores": members, "synth_cores": members}
    assert details["rows_before"] == 5
    assert details["rows_after"] == 2
    assert details["synthetic_before"] == 2
    assert details["synthetic_after"] == 1
    assert details["merged_before"] == 2
    assert details["merged_after"] == 1
    assert details["bright_and_unmerged"] == 1
    assert not output.stat().st_mode & 0o222
    original_stat = output.stat()
    
    # Confirm that a verified file is reused on the next fetch.
    fetch_diffsky.main([*arguments, "--fetch"])
    assert verified_entry(manifest, output) == original
    assert output.stat().st_ino == original_stat.st_ino
    assert output.stat().st_mtime_ns == original_stat.st_mtime_ns
    
    # Change the output and check that the next fetch restores it.
    with atomic_path(output) as part:
        part.write_bytes(b"corrupt output")
    assert verified_entry(manifest, output) is None
    fetch_diffsky.main([*arguments, "--fetch"])
    assert verified_entry(manifest, output)["sha256"] == original["sha256"]
    pd.testing.assert_frame_equal(pd.read_parquet(output), table)
    curves = diffsky.curves_location(source, config.diffsky.catalogue)
    assert set(load_manifest(manifest)["files"]) == {output.name, curves.name}
    assert not output.stat().st_mode & 0o222


def test_a_fetched_shell_records_the_settings_it_was_fetched_with(
    fetch_fixture: tuple[Path, Path, Path, list[str]],
) -> None:
    """The record of a fetched shell holds the acquisition limit and the column list of the settings, directly after the patch.

    Arguments
    ---------
    fetch_fixture : tuple[pathlib.Path, pathlib.Path, pathlib.Path, list[str]]
        Source folder, data root, expected output and base arguments.
    """
    source, _, output, arguments = fetch_fixture
    config = load()
    details = fetch_diffsky.extract_shell(config, source, 14, 487, None)[1]
    assert list(details)[:4] == ["catalogue", "patch", "preselection_i", "columns"]
    fetch_diffsky.main([*arguments, "--fetch"])
    stored = verified_entry(output.with_name("manifest.json"), output)["details"]
    assert stored == details
    assert stored["preselection_i"] == config.cuts.preselection_i == 26.5
    assert stored["columns"] == list(config.diffsky.columns)
    assert fetch_diffsky.fetched_with(stored, config, 14)


@pytest.mark.parametrize(
    "key, value",
    [
        ("catalogue", "another_build"),
        ("patch", 13),
        ("preselection_i", 26.0),
        ("columns", ["gal_id", "lc_patch", "ra", "dec"]),
    ],
)
def test_fetched_with_compares_the_four_settings_of_a_record(
    key: str,
    value: str | int | float | list[str],
) -> None:
    """A record matches the settings only when it holds the catalogue, the patch, the limit and the columns, each with the value of the settings.

    Arguments
    ---------
    key : str
        Key of the record that is changed or left out.
    value : str | int | float | list[str]
        Value that differs from the settings.
    """
    details = {
        "catalogue": CONFIG.diffsky.catalogue,
        "patch": 14,
        "preselection_i": CONFIG.cuts.preselection_i,
        "columns": list(CONFIG.diffsky.columns),
        "rows_after": 0,
    }
    assert fetch_diffsky.fetched_with(details, CONFIG, 14)
    assert not fetch_diffsky.fetched_with(details, CONFIG, 13)
    assert not fetch_diffsky.fetched_with({**details, key: value}, CONFIG, 14)
    del details[key]
    assert not fetch_diffsky.fetched_with(details, CONFIG, 14)
    assert not fetch_diffsky.fetched_with({}, CONFIG, 14)


def test_fetch_reads_stored_shells_again_only_under_other_settings(
    complete_fixture: tuple[SimpleNamespace, Path, list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A second fetch reads nothing again under the same settings and reads every shell again under another acquisition limit.

    Arguments
    ---------
    complete_fixture : tuple[types.SimpleNamespace, pathlib.Path, list[str]]
        Settings with two steps, the folder of patch 14 and the arguments of a complete fetch.
    """
    config, folder, arguments = complete_fixture
    manifest = folder / "manifest.json"
    names = [f"shell_{step}.parquet" for step in config.diffsky.steps]
    fetch_diffsky.main(arguments)
    first = load_manifest(manifest)["files"]
    assert [first[name]["details"]["preselection_i"] for name in names] == [26.5, 26.5]
    assert [first[name]["row_count"] for name in names] == [2, 2]
    capsys.readouterr()
    
    # Under the same settings every record stays as the first fetch wrote it.
    fetch_diffsky.main(arguments)
    assert "reading it again" not in capsys.readouterr().out
    assert load_manifest(manifest)["files"] == first
    
    # Under a brighter limit every shell is announced, read again and recorded with the new limit.
    config.cuts.preselection_i = 25.0
    fetch_diffsky.main(arguments)
    lines = capsys.readouterr().out.splitlines()
    for step in config.diffsky.steps:
        assert (
            f"Step {step}: stored with other acquisition settings, or without a record of them; reading it again"
            in lines
        )
    second = load_manifest(manifest)["files"]
    for name in names:
        assert second[name]["details"]["preselection_i"] == 25.0
        assert second[name]["row_count"] == 1
        assert second[name]["utc_time"] != first[name]["utc_time"]
        assert pd.read_parquet(folder / name)["lsst_i_unlensed"].tolist() == [20.0]
        assert fetch_diffsky.fetched_with(second[name]["details"], config, 14)


def test_incomplete_settings_fail_before_cache_or_verification(
    complete_fixture: tuple[SimpleNamespace, Path, list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Having a full cache cannot make an incomplete or repeated list of steps valid.

    Arguments
    ---------
    complete_fixture : tuple[types.SimpleNamespace, pathlib.Path, list[str]]
        Settings, folder and command for a patch with two measured shells.
    """
    config, folder, arguments = complete_fixture
    fetch_diffsky.main(arguments)
    manifest = folder / "manifest.json"
    original = manifest.read_bytes()
    capsys.readouterr()
    for steps in ([], [475], [475, 475]):
        config.diffsky.steps = steps
        with pytest.raises(SystemExit) as stopped:
            fetch_diffsky.main(arguments)
        assert stopped.value.code == 1
        assert "diffsky.steps" in capsys.readouterr().err
        with pytest.raises(ValueError, match="diffsky.steps"):
            fetch_diffsky.verify(config, folder, 14)
    assert manifest.read_bytes() == original


def test_fetch_stays_offline_when_everything_is_stored(
    complete_fixture: tuple[SimpleNamespace, Path, list[str]],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A second complete fetch prints one sentence without asking the source, and reads again on --refresh or for a removed shell.

    Arguments
    ---------
    complete_fixture : tuple[types.SimpleNamespace, pathlib.Path, list[str]]
        Settings with two steps, the folder of patch 14 and the arguments of a complete fetch.
    """
    config, folder, arguments = complete_fixture
    manifest = folder / "manifest.json"
    names = [f"shell_{step}.parquet" for step in config.diffsky.steps]
    sentence = (
        "Diffsky patch 14: all 2 shells and the transmission curves are already "
        "stored, match their checksums and were fetched with the present settings; "
        "nothing was fetched. Add --refresh to fetch again."
    )
    fetch_diffsky.main(arguments)
    first = load_manifest(manifest)["files"]
    assert sentence not in capsys.readouterr().out
    
    # A location that does not exist is never asked, and the command ends without an error.
    absent = list(arguments)
    absent[absent.index("--location") + 1] = str(tmp_path / "absent")
    fetch_diffsky.main(absent)
    assert capsys.readouterr().out.splitlines() == ["Diffsky patch 14", sentence]
    assert load_manifest(manifest)["files"] == first
    
    # A refresh runs as before, and the absent location fails it.
    with pytest.raises(SystemExit) as error:
        fetch_diffsky.main([*absent, "--refresh"])
    assert error.value.code == 1
    assert sentence not in capsys.readouterr().out
    
    # With --refresh and the true location every shell is read again.
    fetch_diffsky.main([*arguments, "--refresh"])
    lines = capsys.readouterr().out.splitlines()
    assert sentence not in lines
    for number, step in enumerate(config.diffsky.steps, start=1):
        start = f"Step {step} ({number} of 2): 5 before, 2 after, 2 synthetic before; "
        assert [line for line in lines if line.startswith(start)][0].endswith(" s")
    second = load_manifest(manifest)["files"]
    assert all(second[name]["utc_time"] != first[name]["utc_time"] for name in names)
    
    # With one shell file removed the fetch reads that shell and reuses the other.
    (folder / names[0]).unlink()
    fetch_diffsky.main(arguments)
    lines = capsys.readouterr().out.splitlines()
    assert sentence not in lines
    counts = "5 before, 2 after, 2 synthetic before"
    assert f"Step 487 (1 of 2): {counts}; verified existing output" in lines
    read = [line for line in lines if line.startswith(f"Step 475 (2 of 2): {counts}")]
    assert len(read) == 1 and read[0].endswith(" s")
    third = load_manifest(manifest)["files"]
    assert third[names[0]]["utc_time"] != second[names[0]]["utc_time"]
    assert third[names[1]] == second[names[1]]
    assert verified_entry(manifest, folder / names[0])
    
    # Changed curves also send the fetch back to the source.
    curves = folder / f"diffsky_{config.diffsky.catalogue}_transmission_curves.hdf5"
    curves.chmod(0o644)
    curves.write_bytes(b"changed after acquisition")
    fetch_diffsky.main(arguments)
    text = capsys.readouterr().out
    assert sentence not in text and "Transmission curves: 13 bytes" in text
    fetch_diffsky.main(absent)
    assert capsys.readouterr().out.splitlines() == ["Diffsky patch 14", sentence]


def test_fetch_stores_each_configured_patch_in_its_own_folder(
    fetch_fixture: tuple[Path, Path, Path, list[str]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The default fetch stores both patches in separate folders and manifests.

    Arguments
    ---------
    fetch_fixture : tuple[pathlib.Path, pathlib.Path, pathlib.Path, list[str]]
        Source folder, empty data root, expected output and base arguments for patch 14.
    """
    source, data_root, _, arguments = fetch_fixture
    for name in SOURCES:
        sibling = source / name.replace(".14.", ".13.")
        shutil.copyfile(source / name, sibling)
        with h5py.File(sibling, "r+") as file:
            file["data/lc_patch"][:] = 13
    _record_source_size(monkeypatch, source, [487], 13)
    fetch_diffsky.main([*arguments[:-2], "--fetch"])
    text = capsys.readouterr().out
    assert [line for line in text.splitlines() if line.startswith("Diffsky patch")] == [
        "Diffsky patch 14",
        "Diffsky patch 13",
    ]
    config = load()
    for patch in (14, 13):
        folder = fetch_diffsky.diffsky_folder(data_root, config, patch)
        output = folder / "shell_487.parquet"
        assert pd.read_parquet(output)["lc_patch"].tolist() == [patch, patch]
        assert verified_entry(folder / "manifest.json", output)["details"]["patch"] == (
            patch
        )


@pytest.mark.parametrize("changed", [SOURCES[:1], SOURCES[1:], SOURCES])
def test_fetch_rejects_a_file_of_another_version(
    fetch_fixture: tuple[Path, Path, Path, list[str]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    changed: tuple[str, ...],
) -> None:
    """Fetch stores nothing for a shell whose files carry another version label than the configured catalogue.

    Arguments
    ---------
    fetch_fixture : tuple[pathlib.Path, pathlib.Path, pathlib.Path, list[str]]
        Source folder, data root, expected output and base arguments.
    changed : tuple[str, ...]
        Names of the source files that are given another version label.
    """
    source, _, output, arguments = fetch_fixture
    config = load()
    for name in changed:
        with h5py.File(source / name, "r+") as file:
            file["metadata"].attrs["mock_version_name"] = "another_build"
    with pytest.raises(
        ValueError,
        match=f"Step 487 carries the version label 'another_build', expected {config.diffsky.catalogue}$",
    ):
        fetch_diffsky.extract_shell(config, source, 14, 487, None)
    
    # The command reports the same error and publishes no shell.
    _record_source_size(monkeypatch, source, [487])
    with pytest.raises(SystemExit) as error:
        fetch_diffsky.main([*arguments, "--fetch"])
    assert error.value.code == 1
    assert "Step 487 carries the version label" in capsys.readouterr().err
    assert not output.exists()
    assert not list(output.parent.glob("shell_*"))


def test_local_transmission_curves_are_published_once(
    fetch_fixture: tuple[Path, Path, Path, list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Fetch records the local curves file once and reuses the verified copy.

    Arguments
    ---------
    fetch_fixture : tuple[pathlib.Path, pathlib.Path, pathlib.Path, list[str]]
        Source folder, data root, expected output and base arguments.
    """
    _, _, output, arguments = fetch_fixture
    name = f"diffsky_{load().diffsky.catalogue}_transmission_curves.hdf5"
    fetch_diffsky.main([*arguments, "--fetch"])
    assert "Transmission curves: 13 bytes" in capsys.readouterr().out
    curves = output.with_name(name)
    assert curves.read_bytes() == b"filter curves"
    assert not curves.stat().st_mode & 0o222
    entry = verified_entry(output.with_name("manifest.json"), curves)
    assert entry["source"].endswith(name) and not entry["source"].startswith("/")
    
    # A later fetch that has a shell to read finds the curves stored.
    output.chmod(0o644)
    output.unlink()
    fetch_diffsky.main([*arguments, "--fetch"])
    assert "Transmission curves: verified existing output" in capsys.readouterr().out


def test_missing_curves_are_refused(tmp_path: Path) -> None:
    """A source folder without the curves file is refused."""
    config = load()
    arguments = (
        config,
        tmp_path / "source",
        tmp_path / "out",
        "test",
        diffsky.TransferBudget(),
    )
    with pytest.raises(ValueError, match="transmission curves are missing"):
        fetch_diffsky.fetch_curves(*arguments)


def test_a_patch_without_reference_values_is_refused(
    fetch_fixture: tuple[Path, Path, Path, list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The command names a configured patch for which no reference values are recorded."""
    _, _, _, arguments = fetch_fixture
    fetch_diffsky.load().diffsky.patches.append(15)
    with pytest.raises(SystemExit) as stopped:
        fetch_diffsky.main([*arguments, "--check"])
    assert stopped.value.code == 1
    assert "Got [14, 13, 15]" in capsys.readouterr().err


def test_support_copy_refuses_shell_sized_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The support file copier refuses inputs above the byte limit."""
    source = tmp_path / "large.hdf5"
    source.write_bytes(b"0123456789")
    monkeypatch.setattr(diffsky, "MAX_SUPPORT_BYTES", 5)
    with pytest.raises(ValueError, match="Refusing to copy 10 bytes"):
        diffsky.copy_resource(source, tmp_path / "copy.hdf5")
    assert not (tmp_path / "copy.hdf5").exists()


def test_remote_shell_is_retried_and_local_shell_is_not(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Transient remote reads retry, and local reads raise on the first failure."""
    attempts = []
    
    def flaky(
        config: SimpleNamespace | None,
        location: str | Path,
        patch: int,
        step: int,
        budget: diffsky.TransferBudget | None,
    ) -> tuple[str, dict[str, int]]:
        """Record attempts and simulate two transient read failures.

        Arguments
        ---------
        config : types.SimpleNamespace | None
            Catalogue settings forwarded by the retry helper. The stub accepts None because it reads no data.
        location : str | pathlib.Path
            Source location forwarded by the retry helper.
        patch : int
            Sky patch number forwarded by the retry helper.
        step : int
            Simulation step to record on each attempt.
        budget : diffsky.TransferBudget | None
            Shared transfer counter forwarded by the retry helper. None supplies no counter.

        Returns
        -------
        tuple[str, dict[str, int]]
            Stand-in table label and raw row count on the third attempt.

        Raises
        ------
        OSError
            The attempt is one of the first two since the counter was cleared.
        """
        attempts.append(step)
        if len(attempts) < 3:
            raise OSError("connection reset")
        return "table", {"rows_before": 1}
    
    monkeypatch.setattr(fetch_diffsky, "extract_shell", flaky)
    monkeypatch.setattr(fetch_diffsky, "RETRY_WAITS", (0, 0))
    assert fetch_diffsky.extract_with_retries(
        None,
        "https://example.org/",
        14,
        487,
        None,
        remote=True,
    )[0] == "table"
    assert attempts == [487, 487, 487]
    assert capsys.readouterr().out.count("trying again") == 2
    attempts.clear()
    with pytest.raises(OSError, match="connection reset"):
        fetch_diffsky.extract_with_retries(None, "/local", 14, 487, None, remote=False)
    assert attempts == [487]


def test_worker_processes_store_shells_in_one_manifest(
    fetch_fixture: tuple[Path, Path, Path, list[str]],
) -> None:
    """Two worker processes store two shells and record both in the same manifest.

    Arguments
    ---------
    fetch_fixture : tuple[pathlib.Path, pathlib.Path, pathlib.Path, list[str]]
        Source folder, data root, expected output and base arguments.
    """
    source, _, output, _ = fetch_fixture
    _copy_sources(source, 475)
    folder, failures = output.parent, []
    shells = [487, 475]
    results = list(
        fetch_diffsky.read_shells(
            load(), source, folder, 14, shells, "test", 2, failures
        )
    )
    assert failures == []
    assert sorted(result[0] for result in results) == [475, 487]
    for step, details, used, seconds in results:
        shell = folder / f"shell_{step}.parquet"
        assert (details["rows_before"], details["rows_after"]) == (5, 2)
        assert used.requests == 0
        assert seconds > 0
        assert verified_entry(folder / "manifest.json", shell)["details"] == details
        assert pd.read_parquet(shell)["step"].tolist() == [step, step]
    assert set(load_manifest(folder / "manifest.json")["files"]) == {
        "shell_475.parquet",
        "shell_487.parquet",
    }


def test_a_failed_shell_is_named_and_the_others_are_stored(
    fetch_fixture: tuple[Path, Path, Path, list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """With several workers a failure is printed and listed while the other shell is stored. With one worker the first error ends the run.

    Arguments
    ---------
    fetch_fixture : tuple[pathlib.Path, pathlib.Path, pathlib.Path, list[str]]
        Source folder, data root, expected output and base arguments. The source holds step 487 only.
    """
    source, _, output, _ = fetch_fixture
    folder, failures, config = output.parent, [], load()
    shells = [475, 487]
    results = list(
        fetch_diffsky.read_shells(
            config, source, folder, 14, shells, "test", 2, failures
        )
    )
    assert [result[0] for result in results] == [487]
    assert failures == [475]
    assert "Step 475 failed: FileNotFoundError: " in capsys.readouterr().out
    assert verified_entry(folder / "manifest.json", output)
    assert not (folder / "shell_475.parquet").exists()
    
    # One worker reads in this process and lets the first error through.
    output.chmod(0o644)
    output.unlink()
    failures.clear()
    with pytest.raises(FileNotFoundError):
        list(
            fetch_diffsky.read_shells(
                config, source, folder, 14, shells, "test", 1, failures
            )
        )
    assert failures == []
    assert not output.exists()


def test_a_worker_reports_an_error_as_text(monkeypatch: pytest.MonkeyPatch) -> None:
    """An error raised in a worker becomes a ValueError that carries its name and text, which every process can receive."""
    
    def refuse(*arguments: object) -> None:
        """Fail as an unreachable server does.

        Arguments
        ---------
        *arguments : object
            Arguments of store_shell, which the stub does not use.

        Raises
        ------
        OSError
            Always.
        """
        raise OSError("connection refused")
    
    monkeypatch.setattr(fetch_diffsky, "store_shell", refuse)
    with pytest.raises(ValueError, match="^OSError: connection refused$") as error:
        fetch_diffsky.store_shell_in_worker(
            None,
            "https://example.org/",
            Path(),
            14,
            487,
            "test",
        )
    assert error.value.__cause__ is None


@pytest.mark.parametrize("remote", [True, False])
def test_fetch_reads_the_server_in_parallel_and_names_failed_shells(
    fetch_fixture: tuple[Path, Path, Path, list[str]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    remote: bool,
) -> None:
    """Fetch gives the server several workers and a local folder one, and ends with the failed steps and the way to continue.

    Arguments
    ---------
    fetch_fixture : tuple[pathlib.Path, pathlib.Path, pathlib.Path, list[str]]
        Source folder, data root, expected output and base arguments.
    remote : bool
        Whether the source is an HTTPS address. The stubs keep the test offline.
    """
    source, data_root, output, _ = fetch_fixture
    seen = []
    
    def fail_every_shell(
        config: SimpleNamespace,
        location: str | Path,
        folder: Path,
        patch: int,
        steps: Sequence[int],
        command: str,
        workers: int,
        failures: list[int],
    ) -> Iterator[tuple[int, dict[str, int], diffsky.TransferBudget, float]]:
        """Record the number of workers and report every shell as failed.

        Arguments
        ---------
        config : types.SimpleNamespace
            Project settings forwarded by the fetch.
        location : str | pathlib.Path
            Source location forwarded by the fetch.
        folder : pathlib.Path
            Raw output folder forwarded by the fetch.
        patch : int
            Sky patch number forwarded by the fetch.
        steps : collections.abc.Sequence[int]
            Steps that the fetch found missing.
        command : str
            Command line forwarded by the fetch.
        workers : int
            Number of shells the fetch asks to read at the same time.
        failures : list[int]
            Receives every requested step.

        Yields
        ------
        tuple[int, dict[str, int], diffsky.TransferBudget, float]
            Nothing: no shell is stored.
        """
        seen.append(workers)
        failures.extend(steps)
        yield from ()
    
    monkeypatch.setattr(fetch_diffsky, "read_shells", fail_every_shell)
    monkeypatch.setattr(fetch_diffsky, "fetch_curves", lambda *_, **__: "stub")
    monkeypatch.setattr(fetch_diffsky, "check", lambda *_: None)
    location = "https://example.org/mock/" if remote else str(source)
    arguments = ["--data-root", str(data_root), "--location", location, "--patch", "14"]
    with pytest.raises(SystemExit) as error:
        fetch_diffsky.main([*arguments, "--fetch"])
    assert error.value.code == 1
    assert seen == [fetch_diffsky.WORKERS if remote else 1]
    assert fetch_diffsky.WORKERS == 3
    captured = capsys.readouterr()
    assert "Transfer: 0 payload bytes" in captured.out
    assert (
        "1 of 1 shells failed: [487]. Run the same command again to continue."
        in captured.err
    )
    assert not output.exists()


def test_the_script_runs_the_command(tmp_path: Path) -> None:
    """The script starts the command of the package, which names the first missing shell of an empty data root."""
    result = subprocess.run(
        [sys.executable, "-B", str(SCRIPT), "--data-root", str(tmp_path), "--verify"],
        capture_output=True,
        text=True,
        timeout=30,
        env={**os.environ, "PYTHONPATH": str(SCRIPT.parents[2])},
    )
    assert result.returncode == 1
    assert result.stdout == ""
    assert "Diffsky shell 97 has not been acquired yet: " in result.stderr


@pytest.mark.parametrize(
    "options",
    [
        [],
        ["--check", "--fetch"],
        ["--fetch", "--verify"],
        ["--check", "--refresh"],
        ["--verify", "--refresh"],
        ["--verify", "--location", "x"],
        ["--verify", "--patch", "15"],
    ],
)
def test_the_command_rejects_invalid_combinations_of_options(
    tmp_path: Path,
    options: list[str],
) -> None:
    """The command rejects absent or conflicting acquisition options.

    Arguments
    ---------
    options : list[str]
        Invalid set of operation and modifier arguments.
    """
    with pytest.raises(SystemExit) as error:
        fetch_diffsky.main(["--data-root", str(tmp_path), *options])
    assert error.value.code == 2


def test_verify_checks_a_fetched_shell_offline(
    fetch_fixture: tuple[Path, Path, Path, list[str]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Offline verification checks the fetched shell against the reference counts.

    Arguments
    ---------
    fetch_fixture : tuple[pathlib.Path, pathlib.Path, pathlib.Path, list[str]]
        Source folder, data root, expected output and base arguments.
    """
    _, data_root, output, arguments = fetch_fixture
    fetch_diffsky.main([*arguments, "--fetch"])
    capsys.readouterr()
    arguments = ["--data-root", str(data_root), "--verify", "--patch", "14"]
    
    # The fabricated shell differs from the original step 487 reference.
    with pytest.raises(SystemExit) as error:
        fetch_diffsky.main(arguments)
    assert error.value.code == 1
    assert (
        "Patch 14, step 487 has rows/synthetic (5, 2), expected (207, 140)"
        in capsys.readouterr().err
    )
    
    monkeypatch.setitem(fetch_diffsky.REFERENCE_COUNTS, 14, {487: (5, 2)})
    fetch_diffsky.main(arguments)
    text = capsys.readouterr().out
    assert "Diffsky patch 14, shells: 1 of 1, 2 rows" in text
    assert "Reference shells 487: source counts match the recorded values" in text
    assert text.endswith("Diffsky acquisition verified.\n")
    result = fetch_diffsky.verify(fetch_diffsky.load(), output.parent, 14)
    assert (
        result["rows"] == result["bright_rows"] + 1 == 2
        and result["faintest_i"] == 26.0
    )


@pytest.mark.usefixtures("three_shell_reference")
def test_verify_covers_the_whole_catalogue_and_the_curves(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Full verification checks every shell and the transmission curves."""
    folder = fetch_diffsky.diffsky_folder(tmp_path, CONFIG, 14)
    with pytest.raises(ValueError, match="shell 97 has not been acquired yet"):
        fetch_diffsky.verify(CONFIG, folder, 14)
    _store_shell(folder, 97, [])  # No selected rows at the highest redshift.
    # One row lies on the lower edges of the box, which belong to it.
    _store_shell(folder, 100, [20.0, 25.0], positions=[(195.0, 78.0), (209.9, 78.0)])
    shell = _store_shell(
        folder,
        102,
        [24.0, 26.495],
        positions=[(180.0, 75.6385), (195.0, 75.7)],
    )
    with pytest.raises(
        ValueError,
        match="transmission curves have not been acquired yet",
    ):
        fetch_diffsky.verify(CONFIG, folder, 14)
    curves = _store_curves(folder)
    capsys.readouterr()
    
    assert fetch_diffsky.verify(CONFIG, folder, 14) == {
        "shells": 3,
        "rows": 4,
        "bright_rows": 3,
        "outside_box": 0,
        "faintest_i": pytest.approx(26.495, abs=1e-5),
        "empty_steps": [97],
        "density": pytest.approx(3 / 32.2289, rel=1e-5),
    }
    text = capsys.readouterr().out
    assert (
        "Diffsky patch 14, shells: 3 of 3, 4 rows" in text
        and "Empty highest-redshift steps: [97]" in text
    )
    assert (
        "Rows outside the Flagship 2 box: 0 of 4 "
        "(judged for a complete patch: at most 1%)" in text
    )
    assert text.endswith("Diffsky acquisition verified.\n")
    
    curves.write_bytes(b"changed after acquisition")
    with pytest.raises(ValueError, match="curves have no manifest record or differ"):
        fetch_diffsky.verify(CONFIG, folder, 14)
    shell.write_bytes(b"changed after acquisition")
    with pytest.raises(ValueError, match="shell 102 has no manifest record or differs"):
        fetch_diffsky.verify(CONFIG, folder, 14)


@pytest.mark.usefixtures("three_shell_reference")
def test_verify_selects_one_patch_or_uses_each_patch_box(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verification counts against each patch's own box and reports both in order."""
    monkeypatch.setattr(fetch_diffsky, "load", lambda: CONFIG)
    for patch, ra in ((14, 195.0), (13, 165.0)):
        folder = fetch_diffsky.diffsky_folder(tmp_path, CONFIG, patch)
        _store_shell(folder, 97, [])
        # A row in the other patch remains outside this patch's box, among 100 rows inside it.
        _store_shell(
            folder,
            100,
            [*[23.0] * 99, 24.0],
            patches=[patch] * 100,
            positions=[*[(ra, 78.0)] * 99, (360.0 - ra, 78.0)],
        )
        _store_shell(folder, 102, [26.495], patches=[patch], positions=[(ra, 78.0)])
        _store_curves(folder)
    command = ["--data-root", str(tmp_path), "--verify"]
    fetch_diffsky.main([*command, "--patch", "13"])
    text = capsys.readouterr().out
    assert text.startswith("Diffsky patch 13, shells:")
    assert "Diffsky patch 14" not in text
    
    fetch_diffsky.main(command)
    text = capsys.readouterr().out
    assert [
        line.split(",")[0]
        for line in text.splitlines()
        if line.startswith("Diffsky patch")
    ] == ["Diffsky patch 14", "Diffsky patch 13"]
    outside = (
        "Rows outside the Flagship 2 box: 1 of 101 "
        "(judged for a complete patch: at most 1%)"
    )
    assert text.count(outside) == 2
    assert text.count("Diffsky acquisition verified.") == 2


@pytest.mark.usefixtures("three_shell_reference")
@pytest.mark.parametrize(
    "record",
    [
        {"preselection_i": 26.0},
        {"columns": ["gal_id", "lc_patch", "ra", "dec"]},
        {"preselection_i": None, "columns": None},
    ],
)
def test_verify_refuses_shells_fetched_with_other_settings(
    tmp_path: Path,
    record: dict[str, float | list[str] | None],
) -> None:
    """Verification refuses a patch whose records hold another limit or column list or lack both.

    Arguments
    ---------
    record : dict[str, float | list[str] | None]
        Acquisition settings of the records that differ from those of CONFIG. None leaves the key out.
    """
    folder = fetch_diffsky.diffsky_folder(tmp_path, CONFIG, 14)
    shells = {97: [], 100: [24.0], 102: [26.495]}
    for step, magnitudes in shells.items():
        _store_shell(folder, step, magnitudes)
    _store_curves(folder)
    fetch_diffsky.verify(CONFIG, folder, 14)
    
    # The same rows pass their checksums, and only the records differ.
    for step, magnitudes in shells.items():
        _store_shell(folder, step, magnitudes, record=record)
    path = folder / "shell_97.parquet"
    with pytest.raises(ValueError) as error:
        fetch_diffsky.verify(CONFIG, folder, 14)
    assert str(error.value) == (
        "Diffsky shell 97 was fetched with other settings than the present ones, "
        f"or its record does not hold them: {path}. "
        "Run python scripts/acquisition/fetch_diffsky.py --fetch."
    )


@pytest.mark.usefixtures("three_shell_reference")
def test_verify_judges_the_rows_outside_the_box_of_a_complete_patch(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A patch passes with 1 of 100 rows outside its box and is refused with 2 of 100."""
    folder = fetch_diffsky.diffsky_folder(tmp_path, CONFIG, 14)
    inside = [(195.0, 78.0)] * 49
    _store_shell(folder, 97, [])
    _store_shell(folder, 100, [24.0] * 50)
    # One row lies on the upper edge in right ascension, which the box excludes.
    _store_shell(folder, 102, [26.495] * 50, positions=[*inside, (210.0, 78.0)])
    _store_curves(folder)
    result = fetch_diffsky.verify(CONFIG, folder, 14)
    assert (result["rows"], result["outside_box"]) == (100, 1)
    line = (
        "Rows outside the Flagship 2 box: {} of 100 "
        "(judged for a complete patch: at most 1%)"
    )
    assert line.format(1) in capsys.readouterr().out.splitlines()
    
    # A second row, below the box, exceeds the share.
    _store_shell(folder, 100, [24.0] * 50, positions=[*inside, (195.0, 75.6)])
    with pytest.raises(ValueError) as error:
        fetch_diffsky.verify(CONFIG, folder, 14)
    assert str(error.value) == (
        "2 of 100 rows of Diffsky patch 14 lie outside its Flagship 2 box, more than "
        "1%. The box of the settings is not the footprint of this patch: "
        "correct config/default.toml."
    )
    assert line.format(2) in capsys.readouterr().out.splitlines()
    assert fetch_diffsky.OUTSIDE_SHARE == 0.01


def test_check_and_fetch_compare_the_source_size_with_the_recorded_size(
    fetch_fixture: tuple[Path, Path, Path, list[str]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A check and a fetch of the default steps stop at another source size before anything is stored, and run to the end with the recorded size.

    Arguments
    ---------
    fetch_fixture : tuple[pathlib.Path, pathlib.Path, pathlib.Path, list[str]]
        Source folder with the two files of step 487, empty data root, expected output and base arguments.
    """
    source, data_root, _, arguments = fetch_fixture
    config = load()
    steps = list(config.diffsky.steps)
    assert steps[-1] == 487
    
    # Give every configured step the two files of step 487, against the recorded size of one step.
    for step in steps[:-1]:
        _copy_sources(source, step)
    monkeypatch.setattr(fetch_diffsky, "load", lambda: config)
    monkeypatch.setattr("manifoldcloud.core.config.DIFFSKY_REFERENCE", DIFFSKY_REFERENCE)
    for action in ("--check", "--fetch"):
        with pytest.raises(SystemExit) as error:
            fetch_diffsky.main([*arguments, action])
        assert error.value.code == 1
        assert "Full Diffsky source size differs" in capsys.readouterr().err
    assert not list(data_root.iterdir())
    
    # With the size of all the files recorded, the check passes and the fetch stores every shell.
    _record_source_size(monkeypatch, source, steps)
    fetch_diffsky.main([*arguments, "--check"])
    text = capsys.readouterr().out
    assert "bytes across 134 files of 67 shells" in text
    assert "The total matches the size recorded for the catalogue." in text
    fetch_diffsky.main([*arguments, "--fetch"])
    text = capsys.readouterr().out
    folder = fetch_diffsky.diffsky_folder(data_root, config, 14)
    assert f"Stored 67 of 67 shells in {folder}" in text
    assert len(list(folder.glob("shell_*.parquet"))) == 67


def test_verify_compares_the_source_counts_of_the_reference_shells(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Shells of the reference steps are refused with other source counts than the recorded ones and pass with them."""
    config = deepcopy(CONFIG)
    config.diffsky.steps = [300, 442, 487]
    monkeypatch.setattr(
        "manifoldcloud.core.config.DIFFSKY_REFERENCE",
        (config.diffsky.catalogue, (14, 13), tuple(config.diffsky.steps)),
    )
    shells = {300: [22.0], 442: [24.0], 487: [26.495]}
    folder = fetch_diffsky.diffsky_folder(tmp_path, config, 14)
    for step, magnitudes in shells.items():
        _store_shell(folder, step, magnitudes, record={"bright_and_unmerged": 1})
    _store_curves(folder)
    with pytest.raises(
        ValueError,
        match=r"Patch 14, step 300 has rows/synthetic \(1, 0\), expected \(321741, ",
    ):
        fetch_diffsky.verify(config, folder, 14)
    
    # With the counts of the fabricated shells recorded, the same shells pass.
    counts = dict.fromkeys(shells, (1, 0))
    monkeypatch.setitem(fetch_diffsky.REFERENCE_COUNTS, 14, counts)
    monkeypatch.setitem(fetch_diffsky.REFERENCE_STEP_300_BRIGHT, 14, 1)
    capsys.readouterr()
    assert fetch_diffsky.verify(config, folder, 14)["rows"] == 3
    text = capsys.readouterr().out
    matched = "Reference shells 300, 442, 487: source counts match the recorded values"
    assert matched in text
    assert text.endswith("Diffsky acquisition verified.\n")


def test_depth_statistics_counts_floor_halo_rows_and_the_bright_subset() -> None:
    """The depth record gives the peak bin and counts the bright floor-halo rows."""
    table = pd.DataFrame(
        {
            "lsst_i_unlensed": [22.1, 22.3, 24.5, 23.9, np.nan],
            "logmp_obs": [10.55, 10.7, 10.52, 10.59, 10.55],
        }
    )
    assert fetch_diffsky.depth_statistics(table, 24.1) == {
        "mag_bin_peak": [22.0, 22.5],
        "floor_halo_rows": 4,
        "floor_halo_bright_rows": 2,
    }


def test_reference_shell_counts_and_bright_count_are_selected_by_patch() -> None:
    """The step 300 counts and bright counts are compared with the patch's values."""
    counts = {
        "rows_before": 322_699,
        "synthetic_before": 270_432,
        "bright_and_unmerged": 130_533,
    }
    fetch_diffsky.check_reference_counts(13, 300, counts)
    with pytest.raises(ValueError, match=r"expected \(321741, 270350\)"):
        fetch_diffsky.check_reference_counts(14, 300, counts)
    counts["bright_and_unmerged"] = 129_710
    with pytest.raises(ValueError, match="expected 130,533"):
        fetch_diffsky.check_reference_counts(13, 300, counts)


@pytest.mark.usefixtures("three_shell_reference")
@pytest.mark.parametrize(
    "change, message",
    [
        (
            {"magnitudes": [24.0, 26.5]},
            "shell 102 has rows that fail the acquisition limit i < 26.5",
        ),
        (
            {"magnitudes": [24.0, np.nan]},
            "shell 102 has rows that fail the acquisition limit i < 26.5",
        ),
        (
            {"magnitudes": [24.0], "labels": [100]},
            "shell 102 has rows labelled with another step",
        ),
        (
            {"magnitudes": [24.0, 25.0], "patches": [14, 15]},
            "shell 102 has rows from another patch than 14",
        ),
        (
            {"magnitudes": [24.0], "rows": 2},
            "shell 102 has 1 rows; the manifest records 2",
        ),
        (
            {
                "magnitudes": [24.0],
                "columns": [
                    "gal_id",
                    "lc_patch",
                    "ra",
                    "dec",
                    "lsst_i_unlensed",
                    "step",
                ],
            },
            "missing columns: is_synthetic$",
        ),
        ({"magnitudes": []}, "Empty outputs outside the highest-redshift prefix"),
    ],
)
def test_verify_names_the_failed_check(
    tmp_path: Path,
    change: dict[str, list[float] | list[int] | list[str] | int],
    message: str,
) -> None:
    """Verification identifies which check fails on an inconsistent shell.

    Arguments
    ---------
    change : dict[str, list[float] | list[int] | list[str] | int]
        Fixture inputs that alter the i-band magnitudes in mag, step labels, patch numbers, columns or recorded row count.
    message : str
        Expected error text identifying the failed check.
    """
    folder = fetch_diffsky.diffsky_folder(tmp_path, CONFIG, 14)
    _store_shell(folder, 97, [22.0])
    _store_shell(folder, 100, [20.0])
    _store_shell(folder, 102, **change)
    _store_curves(folder)
    with pytest.raises(ValueError, match=message):
        fetch_diffsky.verify(CONFIG, folder, 14)
