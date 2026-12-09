"""Check repeatable raw sampling and offline verification on fabricated catalogues."""

from copy import deepcopy
from pathlib import Path
from shutil import copytree
from types import SimpleNamespace

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from manifoldcloud.acquisition import sample
from manifoldcloud.acquisition.fetch_diffsky import diffsky_folder
from manifoldcloud.acquisition.fetch_flagship import flagship_folder
from manifoldcloud.acquisition.flagship import build_data_query, flagship_box
from manifoldcloud.core.provenance import (
    load_manifest,
    record_file,
    sha256,
    write_json,
)
from manifoldcloud.core.sampling import uniform_from_id

FLAGSHIP_COLUMNS = (
    "galaxy_id",
    "halo_id",
    "random_index",
    "true_redshift_gal",
    "observed_redshift_gal",
)
DIFFSKY_COLUMNS = ("gal_id", "ra")
CONFIG = SimpleNamespace(
    flagship=SimpleNamespace(
        catalogue=7,
        table="t_test",
        columns=FLAGSHIP_COLUMNS,
        boxes=SimpleNamespace(
            patch_3=SimpleNamespace(ra_min=10.0, ra_max=11.0, dec_min=0.0, dec_max=1.0),
            patch_2=SimpleNamespace(ra_min=11.0, ra_max=12.0, dec_min=0.0, dec_max=1.0),
        ),
    ),
    diffsky=SimpleNamespace(
        catalogue="c_test",
        patches=[3],
        steps=[97, 487],
        columns=DIFFSKY_COLUMNS,
        area_deg2=2.5,
    ),
    cuts=SimpleNamespace(preselection_i=26.5),
)


def _store(
    folder: Path,
    name: str,
    table: pa.Table,
    config: SimpleNamespace | None = None,
) -> Path:
    """Write a raw Parquet table and record its digest and row count.

    Arguments
    ---------
    folder : pathlib.Path
        Destination folder for the table and manifest, named patch_<number> when settings are given.
    name : str
        Name of the Parquet file.
    table : pyarrow.Table
        Input data with one row per fabricated galaxy.
    config : types.SimpleNamespace | None, default None
        Settings that the file is recorded as fetched with. A Flagship 2 file gets the data query of these settings as query.sql, recorded before the result. A Diffsky shell gets their catalogue, acquisition limit and columns and the patch of the folder in its record. None records the file alone, which the sampling refuses.

    Returns
    -------
    pathlib.Path
        Path to the written Parquet file.
    """
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    pq.write_table(table, path)
    details = None
    if config is not None:
        patch = int(folder.name.removeprefix("patch_"))
        if name == "flagship.parquet":
            query = folder / "query.sql"
            query.write_text(
                build_data_query(
                    config.flagship.table,
                    config.flagship.columns,
                    [flagship_box(config, patch)],
                    i_limit=config.cuts.preselection_i,
                ),
                encoding="utf-8",
            )
            record_file(
                folder / "manifest.json",
                query,
                source="fixture",
                command="test",
                row_count=None,
            )
        else:
            details = {
                "catalogue": config.diffsky.catalogue,
                "patch": patch,
                "preselection_i": config.cuts.preselection_i,
                "columns": list(config.diffsky.columns),
            }
    record_file(
        folder / "manifest.json",
        path,
        source="fixture",
        command="test",
        row_count=table.num_rows,
        details=details,
    )
    return path


@pytest.fixture
def raw_files(tmp_path: Path) -> dict[str, Path]:
    """Store a fabricated Flagship file and two Diffsky shells as fetched with CONFIG.

    Returns
    -------
    dict[str, pathlib.Path]
        Raw Parquet paths keyed by catalogue or shell label.
    """
    flagship = pa.table(
        {
            "galaxy_id": [101, 102, 103, 104],
            "halo_id": [1, 2, 3, 4],
            "random_index": pa.array([0.0, 0.0099, 0.01, 0.5], type=pa.float32()),
            "true_redshift_gal": pa.nulls(4, type=pa.float32()),
            "observed_redshift_gal": pa.nulls(4, type=pa.float32()),
        },
        metadata={b"comments": b"Someone <someone@example.org>"},
    )
    files = {
        "flagship": _store(
            flagship_folder(tmp_path, CONFIG, 3),
            "flagship.parquet",
            flagship,
            CONFIG,
        )
    }
    diffsky = diffsky_folder(tmp_path, CONFIG, 3)
    for step, identifiers in ((97, [2, 0, 1]), (487, [-1, 12345, 987654321012345])):
        shell = pa.table(
            {
                "gal_id": identifiers,
                "ra": [195.1, 195.2, 195.3],
                "is_synthetic": [True, False, False],
                "step": pa.array([step] * 3, type=pa.int16()),
            },
            metadata={b"fixture": b"raw shell"},
        )
        files[f"shell_{step}"] = _store(
            diffsky,
            f"shell_{step}.parquet",
            shell,
            CONFIG,
        )
    return files


def test_uniform_from_id_matches_known_hashes() -> None:
    """Identifier hashes match the reference values regardless of row order."""
    identifiers = np.array([0, 1, 2, 12345, 987654321012345, -1], dtype=np.int64)
    result = uniform_from_id(identifiers)
    assert result.dtype == np.float32
    assert np.all((result >= 0) & (result < 1))
    np.testing.assert_array_equal(uniform_from_id(identifiers[::-1]), result[::-1])
    np.testing.assert_array_equal(
        np.rint(result.astype(np.float64) * 2**24),
        [14819496, 9505325, 9918517, 2232706, 5985647, 14997873],
    )


def test_flagship_sample_sorts_rows_and_drops_comments(
    tmp_path: Path,
    raw_files: dict[str, Path],
) -> None:
    """Flagship sampling returns rows stored in identifier order as they are and drops source comments.

    Arguments
    ---------
    raw_files : dict[str, pathlib.Path]
        Fabricated raw catalogue paths, including the Flagship file with comments.
    """
    path = raw_files["flagship"]
    table = sample.sample_flagship(path, 0.01)
    assert table.schema.equals(
        pq.read_schema(path).remove_metadata(),
        check_metadata=True,
    )
    assert table["galaxy_id"].to_pylist() == [101, 102]
    
    sample.make(CONFIG, tmp_path, 0.01, "test")
    output = tmp_path / "sample" / sample.FLAGSHIP_NAME
    assert b"comments" not in pq.read_schema(output).metadata
    assert b"someone@example.org" not in output.read_bytes()


def test_flagship_sample_does_not_depend_on_the_order_of_the_raw_rows(
    tmp_path: Path,
    raw_files: dict[str, Path],
) -> None:
    """A raw Flagship 2 file and a copy with its rows reversed give the same sample, in ascending order of halo_id and then galaxy_id.

    Arguments
    ---------
    raw_files : dict[str, pathlib.Path]
        Fabricated raw catalogue paths, of which the Flagship file supplies the columns.
    """
    raw = pq.read_table(raw_files["flagship"])
    raw = raw.set_column(0, "galaxy_id", pa.array([0, 1, 0, 0]))
    raw = raw.set_column(1, "halo_id", pa.array([5, 3, 3, 1]))
    forward = _store(tmp_path / "forward", "flagship.parquet", raw)
    backward = _store(tmp_path / "backward", "flagship.parquet", raw.take([3, 2, 1, 0]))
    assert forward.read_bytes() != backward.read_bytes()
    first = sample.sample_flagship(forward, 1.0)
    second = sample.sample_flagship(backward, 1.0)
    assert first.equals(second)
    assert first.schema.equals(raw.schema.remove_metadata(), check_metadata=True)
    assert first["halo_id"].to_pylist() == [1, 3, 3, 5]
    assert first["galaxy_id"].to_pylist() == [0, 0, 1, 0]
    
    # Whole rows move with their identifiers.
    assert first["random_index"].to_pylist() == pytest.approx([0.5, 0.01, 0.0099, 0.0])
    assert sample.sample_flagship(backward, 0.01)["halo_id"].to_pylist() == [3, 5]


def test_diffsky_sample_preserves_order_and_columns(
    tmp_path: Path,
    raw_files: dict[str, Path],
) -> None:
    """Diffsky sampling preserves the requested shell and row order and columns.

    Arguments
    ---------
    raw_files : dict[str, pathlib.Path]
        Fabricated raw catalogue paths, including the two Diffsky shells.
    """
    table = sample.sample_diffsky(
        diffsky_folder(tmp_path, CONFIG, 3),
        CONFIG.diffsky.steps,
        0.6,
    )
    expected = pa.concat_tables(
        [
            pq.ParquetFile(raw_files["shell_97"]).read().take([0, 2]),
            pq.ParquetFile(raw_files["shell_487"]).read().take([1, 2]),
        ]
    ).replace_schema_metadata(None)
    assert table.equals(expected, check_metadata=True)
    assert table["step"].to_pylist() == [97, 97, 487, 487]


def test_sample_verifies_without_the_raw_files(
    tmp_path: Path,
    raw_files: dict[str, Path],
) -> None:
    """The copied sample verifies without access to its raw sources.

    Arguments
    ---------
    raw_files : dict[str, pathlib.Path]
        Fabricated raw catalogues used to create the original sample.
    """
    sample.make(CONFIG, tmp_path, 0.6, "test")
    offline_root = tmp_path / "offline"
    copytree(tmp_path / "sample", offline_root / "sample")
    assert sample.verify(CONFIG, offline_root) is True


def test_sample_verifies_an_earlier_single_source_manifest(
    tmp_path: Path,
    raw_files: dict[str, Path],
) -> None:
    """Verification accepts a single recorded path for the same single raw source.

    Arguments
    ---------
    raw_files : dict[str, pathlib.Path]
        Fabricated raw catalogues used to create the sample.
    """
    sample.make(CONFIG, tmp_path, 0.6, "test")
    path = tmp_path / "sample" / "manifest.json"
    manifest = load_manifest(path)
    for entry in manifest["files"].values():
        entry["source"] = entry["source"][0]
    write_json(path, manifest)
    assert sample.verify(CONFIG, tmp_path) is True


def test_readme_names_the_build_patch_and_area_of_the_settings(
    tmp_path: Path,
    raw_files: dict[str, Path],
) -> None:
    """The sample README takes the catalogue number, the Diffsky build, the patch and the area from the settings.

    Arguments
    ---------
    raw_files : dict[str, pathlib.Path]
        Fabricated raw catalogues used to create the sample.
    """
    sample.make(CONFIG, tmp_path, 0.6, "test")
    text = (tmp_path / "sample" / "README.md").read_text(encoding="utf-8")
    assert "Euclid Flagship 2, release 1.1, CosmoHub catalogue 7 |" in text
    assert "Diffsky `c_test` |" in text
    assert "Both cover the same 2.5 deg² across patch 3." in text


def test_sample_covers_both_patches_in_settings_order(
    tmp_path: Path,
    raw_files: dict[str, Path],
) -> None:
    """Each sample includes both patches in order and verifies their provenance.

    Arguments
    ---------
    raw_files : dict[str, pathlib.Path]
        Fabricated raw catalogues of the first patch.
    """
    config = SimpleNamespace(
        flagship=CONFIG.flagship,
        diffsky=SimpleNamespace(
            **{**vars(CONFIG.diffsky), "patches": [3, 2], "area_deg2": 5.0},
        ),
        cuts=CONFIG.cuts,
    )
    flagship = pq.read_table(raw_files["flagship"])
    flagship = flagship.set_column(0, "galaxy_id", pa.array([201, 202, 203, 204]))
    folder = flagship_folder(tmp_path, config, 2)
    _store(folder, "flagship.parquet", flagship, config)
    folder = diffsky_folder(tmp_path, config, 2)
    for step, identifiers in ((97, [10, 11, 12]), (487, [13, 14, 15])):
        name = f"shell_{step}"
        shell = pq.read_table(raw_files[name])
        shell = shell.set_column(0, "gal_id", pa.array(identifiers))
        _store(folder, f"{name}.parquet", shell, config)
    
    sample.make(config, tmp_path, 1.0, "test")
    directory = tmp_path / "sample"
    table = pq.read_table(directory / sample.FLAGSHIP_NAME)
    assert table["galaxy_id"].to_pylist() == [101, 102, 103, 104, 201, 202, 203, 204]
    table = pq.read_table(directory / sample.DIFFSKY_NAME)
    assert table["gal_id"].to_pylist() == [
        2, 0, 1, -1, 12345, 987654321012345, 10, 11, 12, 13, 14, 15,
    ]
    entries = load_manifest(directory / "manifest.json")["files"]
    assert entries[sample.FLAGSHIP_NAME]["details"]["source_rows"] == 8
    assert entries[sample.DIFFSKY_NAME]["details"]["source_rows"] == 12
    text = (directory / "README.md").read_text(encoding="utf-8")
    assert "Both cover the same 5.0 deg² across patches 3, 2." in text
    
    offline_root = tmp_path / "offline"
    copytree(directory, offline_root / "sample")
    assert sample.verify(config, offline_root) is True
    config.diffsky.patches.reverse()
    assert sample.verify(config, offline_root) is False


def test_repeated_make_has_identical_parquet_digests(
    tmp_path: Path,
    raw_files: dict[str, Path],
) -> None:
    """Repeated sampling of the same inputs produces the same file digests.

    Arguments
    ---------
    raw_files : dict[str, pathlib.Path]
        Fabricated raw catalogues used for both sample runs.
    """
    manifest = tmp_path / "sample" / "manifest.json"
    sample.make(CONFIG, tmp_path, 0.6, "test")
    first = load_manifest(manifest)["files"]
    sample.make(CONFIG, tmp_path, 0.6, "test")
    second = load_manifest(manifest)["files"]
    for name in (sample.FLAGSHIP_NAME, sample.DIFFSKY_NAME):
        assert second[name]["sha256"] == first[name]["sha256"]


def test_verify_rejects_a_changed_byte(
    tmp_path: Path,
    raw_files: dict[str, Path],
) -> None:
    """Sample verification fails after one Parquet byte changes.

    Arguments
    ---------
    raw_files : dict[str, pathlib.Path]
        Fabricated raw catalogue paths used to create the sample.
    """
    sample.make(CONFIG, tmp_path, 0.6, "test")
    assert sample.verify(CONFIG, tmp_path) is True
    output = tmp_path / "sample" / sample.FLAGSHIP_NAME
    with output.open("r+b") as stream:
        stream.seek(4)
        byte = stream.read(1)
        stream.seek(4)
        stream.write(bytes([byte[0] ^ 1]))
    assert sample.verify(CONFIG, tmp_path) is False


def test_verify_rejects_a_sample_of_other_raw_files(
    tmp_path: Path,
    raw_files: dict[str, Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Sample verification fails when the settings name another Diffsky build than the sample came from.

    Arguments
    ---------
    raw_files : dict[str, pathlib.Path]
        Fabricated raw catalogue paths used to create the sample.
    """
    sample.make(CONFIG, tmp_path, 0.6, "test")
    capsys.readouterr()
    other = SimpleNamespace(
        flagship=CONFIG.flagship,
        diffsky=SimpleNamespace(**{**vars(CONFIG.diffsky), "catalogue": "c_other"}),
        cuts=CONFIG.cuts,
    )
    assert sample.verify(other, tmp_path) is False
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith(f"{sample.FLAGSHIP_NAME}: ")
    assert lines[0].endswith("rows verified")
    assert lines[1].startswith(
        f"{sample.DIFFSKY_NAME}: made from other raw files than the settings name now"
    )
    assert "scripts/acquisition/sample.py --make" in lines[1]
    assert len(lines) == 2


def test_record_holds_the_settings_and_the_raw_checksums(
    tmp_path: Path,
    raw_files: dict[str, Path],
) -> None:
    """The record of each sample holds the settings it was made with and the recorded checksum of every raw file, and the Parquet files hold the sampling rule alone.

    Arguments
    ---------
    raw_files : dict[str, pathlib.Path]
        Fabricated raw catalogue paths used to create the sample.
    """
    sample.make(CONFIG, tmp_path, 0.6, "test")
    directory = tmp_path / "sample"
    entries = load_manifest(directory / "manifest.json")["files"]
    details = entries[sample.FLAGSHIP_NAME]["details"]
    assert details["settings"] == {
        "catalogue": 7,
        "table": "t_test",
        "columns": list(FLAGSHIP_COLUMNS),
        "preselection_i": 26.5,
        "patches": [3],
        "row_order": "halo_id, galaxy_id",
    }
    assert details["raw_sha256"] == {
        "../raw/flagship2/patch_3/flagship.parquet": sha256(raw_files["flagship"]),
    }
    assert entries[sample.FLAGSHIP_NAME]["source"] == list(details["raw_sha256"])
    details = entries[sample.DIFFSKY_NAME]["details"]
    assert details["settings"] == {
        "catalogue": "c_test",
        "columns": list(DIFFSKY_COLUMNS),
        "preselection_i": 26.5,
        "patches": [3],
        "steps": [97, 487],
    }
    assert details["raw_sha256"] == {
        f"../raw/diffsky/c_test/patch_3/shell_{step}.parquet": sha256(
            raw_files[f"shell_{step}"]
        )
        for step in (97, 487)
    }
    for name in (sample.FLAGSHIP_NAME, sample.DIFFSKY_NAME):
        assert set(pq.read_schema(directory / name).metadata) == {
            b"sample_rule",
            b"sample_fraction",
            b"source_rows",
        }


def test_verify_rejects_a_flagship_sample_without_a_recorded_row_order(
    tmp_path: Path,
    raw_files: dict[str, Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A Flagship 2 sample whose record holds no row order, as one made in file order, fails the verification, and the Diffsky sample still passes.

    Arguments
    ---------
    raw_files : dict[str, pathlib.Path]
        Fabricated raw catalogue paths used to create the sample.
    """
    sample.make(CONFIG, tmp_path, 0.6, "test")
    path = tmp_path / "sample" / "manifest.json"
    manifest = load_manifest(path)
    files = manifest["files"]
    del files[sample.FLAGSHIP_NAME]["details"]["settings"]["row_order"]
    assert "row_order" not in files[sample.DIFFSKY_NAME]["details"]["settings"]
    write_json(path, manifest)
    capsys.readouterr()
    assert sample.verify(CONFIG, tmp_path) is False
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == (
        f"{sample.FLAGSHIP_NAME}: made with other settings than the present ones. "
        "Run python scripts/acquisition/sample.py --make"
    )
    assert lines[1].startswith(f"{sample.DIFFSKY_NAME}: ")
    assert lines[1].endswith("rows verified")


@pytest.mark.parametrize(
    "section, setting, value, refused",
    [
        ("flagship", "catalogue", 8, [sample.FLAGSHIP_NAME]),
        ("flagship", "table", "t_other", [sample.FLAGSHIP_NAME]),
        ("cuts", "preselection_i", 26.0, [sample.FLAGSHIP_NAME, sample.DIFFSKY_NAME]),
        ("diffsky", "steps", [97], [sample.DIFFSKY_NAME]),
    ],
)
def test_verify_rejects_a_sample_made_with_other_settings(
    tmp_path: Path,
    raw_files: dict[str, Path],
    capsys: pytest.CaptureFixture[str],
    section: str,
    setting: str,
    value: int | float | str | list[int],
    refused: list[str],
) -> None:
    """Sample verification fails, with and without the raw folders, when a recorded setting differs from the present one or the record holds none.

    Arguments
    ---------
    raw_files : dict[str, pathlib.Path]
        Fabricated raw catalogue paths used to create the sample.
    section : str
        Settings table that holds the changed value.
    setting : str
        Key that holds the changed value in the settings table.
    value : int | float | str | list[int]
        Value to use in place of the one recorded with the sample.
    refused : list[str]
        Names of the sample files that the verification refuses.
    """
    sample.make(CONFIG, tmp_path, 0.6, "test")
    offline_root = tmp_path / "offline"
    copytree(tmp_path / "sample", offline_root / "sample")
    changed = deepcopy(CONFIG)
    setattr(getattr(changed, section), setting, value)
    message = (
        "made with other settings than the present ones. "
        "Run python scripts/acquisition/sample.py --make"
    )
    for root in (tmp_path, offline_root):
        assert sample.verify(CONFIG, root) is True
        capsys.readouterr()
        assert sample.verify(changed, root) is False
        lines = capsys.readouterr().out.splitlines()
        assert [line for line in lines if line.endswith(message)] == [
            f"{name}: {message}" for name in refused
        ]
        assert len(lines) == 2
    
    # A record made before the settings were recorded holds none and is refused.
    path = offline_root / "sample" / "manifest.json"
    manifest = load_manifest(path)
    for entry in manifest["files"].values():
        del entry["details"]["settings"]
    write_json(path, manifest)
    assert sample.verify(CONFIG, offline_root) is False
    assert capsys.readouterr().out.count(message) == 2


def test_verify_rejects_a_sample_of_raw_files_with_other_checksums(
    tmp_path: Path,
    raw_files: dict[str, Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Sample verification fails after a raw file is stored again with other rows, and leaves the comparison out where the raw manifests are absent.

    Arguments
    ---------
    raw_files : dict[str, pathlib.Path]
        Fabricated raw catalogue paths used to create the sample.
    """
    sample.make(CONFIG, tmp_path, 0.6, "test")
    offline_root = tmp_path / "offline"
    copytree(tmp_path / "sample", offline_root / "sample")
    assert sample.verify(CONFIG, tmp_path) is True
    capsys.readouterr()
    
    # Store one shell again with one row fewer at the same path.
    path = raw_files["shell_487"]
    _store(path.parent, path.name, pq.read_table(path).slice(0, 2))
    assert sample.verify(CONFIG, tmp_path) is False
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].endswith("rows verified")
    assert lines[1] == (
        f"{sample.DIFFSKY_NAME}: made from raw files with other checksums than the "
        "raw manifests hold now. Run python scripts/acquisition/sample.py --make"
    )
    assert len(lines) == 2
    assert sample.verify(CONFIG, offline_root) is True
    
    # A raw manifest that no longer records a file also differs, and one absent raw manifest leaves the comparison out.
    path = raw_files["flagship"]
    manifest = load_manifest(path.with_name("manifest.json"))
    del manifest["files"][path.name]
    write_json(path.with_name("manifest.json"), manifest)
    capsys.readouterr()
    assert sample.verify(CONFIG, tmp_path) is False
    assert capsys.readouterr().out.count("other checksums") == 2
    path.with_name("manifest.json").unlink()
    assert sample.verify(CONFIG, tmp_path) is False
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].endswith("rows verified") and "other checksums" in lines[1]


def test_make_refuses_raw_files_fetched_with_other_settings(
    tmp_path: Path,
    raw_files: dict[str, Path],
) -> None:
    """Sampling writes no file when the stored Flagship 2 data query or the record of a Diffsky shell belongs to another acquisition limit.

    Arguments
    ---------
    raw_files : dict[str, pathlib.Path]
        Fabricated raw catalogue paths, recorded as fetched with CONFIG.
    """
    changed = deepcopy(CONFIG)
    changed.cuts.preselection_i = 26.0
    path = raw_files["flagship"]
    with pytest.raises(ValueError) as error:
        sample.make(changed, tmp_path, 0.6, "test")
    assert str(error.value) == (
        "The stored Flagship 2 catalogue of patch 3 does not answer the data query "
        f"of the present settings: {path}. "
        "Run python scripts/acquisition/fetch_flagship.py --fetch."
    )
    assert not (tmp_path / "sample").exists()
    
    # The Flagship 2 file answers the present query, and the records of the shells hold the other limit.
    for step in (97, 487):
        shell = raw_files[f"shell_{step}"]
        _store(shell.parent, shell.name, pq.read_table(shell), changed)
    shell = raw_files["shell_97"]
    with pytest.raises(ValueError) as error:
        sample.make(CONFIG, tmp_path, 0.6, "test")
    assert str(error.value) == (
        "Diffsky shell 97 was fetched with other settings than the present ones, "
        f"or its record does not hold them: {shell}. "
        "Run python scripts/acquisition/fetch_diffsky.py --fetch."
    )
    assert not (tmp_path / "sample").exists()
    
    # Under the settings of those records the Flagship 2 query is refused first.
    with pytest.raises(ValueError, match="does not answer the data query"):
        sample.make(changed, tmp_path, 0.6, "test")
    assert not (tmp_path / "sample").exists()


@pytest.mark.parametrize("name, missing", [("flagship", True), ("shell_487", False)])
def test_make_rejects_raw_files_that_fail_manifest_verification(
    tmp_path: Path,
    raw_files: dict[str, Path],
    name: str,
    missing: bool,
) -> None:
    """Sampling rejects raw files that are missing or fail their checksums.

    Arguments
    ---------
    raw_files : dict[str, pathlib.Path]
        Fabricated raw catalogue paths keyed by name or shell label.
    name : str
        Label of the raw file to remove or overwrite.
    missing : bool
        Remove the file when true. Otherwise replace it with different bytes.
    """
    path = raw_files[name]
    if missing:
        path.unlink()
    else:
        path.write_bytes(b"changed after acquisition")
    with pytest.raises(ValueError, match=r"Run python scripts/acquisition/status\.py"):
        sample.make(CONFIG, tmp_path, 0.6, "test")


@pytest.mark.parametrize(
    "options, message",
    [
        (["--fraction", "0"], "fraction"),
        (["--fraction", "1.5"], "fraction"),
    ],
)
def test_main_rejects_invalid_options(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    options: list[str],
    message: str,
) -> None:
    """The command rejects fractions outside the supported range.

    Arguments
    ---------
    options : list[str]
        Command arguments that set an invalid sampling fraction.
    message : str
        Expected text in the diagnostic.
    """
    with pytest.raises(SystemExit) as error:
        sample.main(["--data-root", str(tmp_path), "--make", *options])
    assert error.value.code != 0
    captured = capsys.readouterr()
    assert message in captured.err + captured.out
