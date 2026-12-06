"""Check repeatable raw sampling and offline verification on fabricated catalogues."""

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
from manifoldcloud.core.provenance import load_manifest, record_file, write_json
from manifoldcloud.core.sampling import uniform_from_id

FLAGSHIP_COLUMNS = (
    "galaxy_id",
    "random_index",
    "true_redshift_gal",
    "observed_redshift_gal",
)
DIFFSKY_COLUMNS = ("gal_id", "ra")
CONFIG = SimpleNamespace(
    flagship=SimpleNamespace(catalogue=7, columns=FLAGSHIP_COLUMNS),
    diffsky=SimpleNamespace(
        catalogue="c_test",
        patches=[3],
        steps=[97, 487],
        columns=DIFFSKY_COLUMNS,
        area_deg2=2.5,
    ),
)


def _store(folder: Path, name: str, table: pa.Table) -> Path:
    """Write a raw Parquet table and record its digest and row count.

    Arguments
    ---------
    folder : pathlib.Path
        Destination folder for the table and manifest.
    name : str
        Name of the Parquet file.
    table : pyarrow.Table
        Input data with one row per fabricated galaxy.

    Returns
    -------
    pathlib.Path
        Path to the written Parquet file.
    """
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    pq.write_table(table, path)
    record_file(
        folder / "manifest.json",
        path,
        source="fixture",
        command="test",
        row_count=table.num_rows,
    )
    return path


@pytest.fixture
def raw_files(tmp_path: Path) -> dict[str, Path]:
    """Store a fabricated Flagship file and two Diffsky shells.

    Returns
    -------
    dict[str, pathlib.Path]
        Raw Parquet paths keyed by catalogue or shell label.
    """
    flagship = pa.table(
        {
            "galaxy_id": [101, 102, 103, 104],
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
        files[f"shell_{step}"] = _store(diffsky, f"shell_{step}.parquet", shell)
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


def test_flagship_sample_preserves_order_and_drops_comments(
    tmp_path: Path,
    raw_files: dict[str, Path],
) -> None:
    """Flagship sampling preserves row order and drops source comments.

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
    )
    flagship = pq.read_table(raw_files["flagship"])
    flagship = flagship.set_column(0, "galaxy_id", pa.array([201, 202, 203, 204]))
    _store(flagship_folder(tmp_path, config, 2), "flagship.parquet", flagship)
    for step, identifiers in ((97, [10, 11, 12]), (487, [13, 14, 15])):
        name = f"shell_{step}"
        shell = pq.read_table(raw_files[name])
        shell = shell.set_column(0, "gal_id", pa.array(identifiers))
        _store(diffsky_folder(tmp_path, config, 2), f"{name}.parquet", shell)
    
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
