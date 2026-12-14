"""Check the combined catalogue files using small, verified raw inputs."""

import fcntl
import json
import os
from copy import deepcopy
from math import asin, degrees, radians, sin
from pathlib import Path
from types import SimpleNamespace

import h5py
import numpy as np
import pandas as pd
import pytest
import tables_io

from manifoldcloud.acquisition.fetch_diffsky import diffsky_folder
from manifoldcloud.acquisition.fetch_flagship import check_footprint, flagship_folder
from manifoldcloud.acquisition.flagship import (
    box_area_deg2,
    build_data_query,
    flagship_box,
)
from manifoldcloud.acquisition.status import check_raw_settings
from manifoldcloud.catalogue import build
from manifoldcloud.catalogue.harmonise import (
    check_raw_files,
    harmonise,
    raw_paths,
    read_raw,
)
from manifoldcloud.catalogue.noise import observe
from manifoldcloud.core.config import load
from manifoldcloud.core.provenance import (
    load_manifest,
    record_file,
    sha256,
    verified_entry,
    write_json,
)
from tests.catalogue.helpers import SCHEMA_FIELDS


def _store_raw(
    folder: Path,
    filename: str,
    table: pd.DataFrame,
    config: SimpleNamespace | None = None,
) -> Path:
    """Write fabricated rows and record the file in the raw manifest.

    Arguments
    ---------
    folder : Path
        Raw catalogue directory, named patch_<number>.
    filename : str
        Parquet filename expected by the reader.
    table : pd.DataFrame
        Fabricated rows in the provider's raw schema.
    config : SimpleNamespace | None, default None
        Settings that the file is recorded as fetched with. A Flagship 2 file gets the data query of these settings as query.sql, recorded before the result. A Diffsky shell gets their catalogue, acquisition limit and columns and the patch of the folder in its record. None records the file alone, which the build refuses.

    Returns
    -------
    Path
        Path to the recorded Parquet file.
    """
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / filename
    table.to_parquet(path, index=False)
    details = None
    if config is not None:
        patch = int(folder.name.removeprefix("patch_"))
        if filename == "flagship.parquet":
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
        row_count=len(table),
        details=details,
    )
    return path


@pytest.fixture
def raw_files(
    tmp_path: Path,
    raw_catalogues: tuple[pd.DataFrame, pd.DataFrame],
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[SimpleNamespace, tuple[pd.DataFrame, pd.DataFrame]]:
    """Prepare a verified Flagship file and two verified Diffsky shells.

    Arguments
    ---------
    raw_catalogues : tuple[pd.DataFrame, pd.DataFrame]
        Fabricated Flagship and Diffsky rows in their raw schemas.

    Returns
    -------
    tuple[SimpleNamespace, tuple[pd.DataFrame, pd.DataFrame]]
        Settings for the two Diffsky steps and the fabricated raw rows.
    """
    config = load()
    config.diffsky.steps = [487, 97]
    config.diffsky.patches = [14]
    config.diffsky.area_deg2 = 32.2289
    monkeypatch.setattr(
        "manifoldcloud.core.config.DIFFSKY_REFERENCE",
        (config.diffsky.catalogue, (14, 13), tuple(config.diffsky.steps)),
    )
    flagship, diffsky = raw_catalogues
    folder = flagship_folder(tmp_path, config, 14)
    _store_raw(folder, "flagship.parquet", flagship, config)
    folder = diffsky_folder(tmp_path, config, 14)
    for index, step in ((1, 487), (0, 97)):
        _store_raw(
            folder,
            f"shell_{step}.parquet",
            diffsky.iloc[[index]].assign(step=step),
            config,
        )
    return config, raw_catalogues


@pytest.fixture
def two_patch_files(
    tmp_path: Path,
    raw_files: tuple[SimpleNamespace, tuple[pd.DataFrame, pd.DataFrame]],
) -> SimpleNamespace:
    """Store a second patch with its own provider identifiers and positions.

    Arguments
    ---------
    raw_files : tuple[SimpleNamespace, tuple[pd.DataFrame, pd.DataFrame]]
        Settings and verified fabricated raw rows of patch 14.

    Returns
    -------
    SimpleNamespace
        Settings for the two verified patches in the temporary data root.
    """
    config = deepcopy(raw_files[0])
    config.diffsky.patches.append(13)
    config.diffsky.area_deg2 *= 2
    flagship, diffsky = raw_files[1]
    _store_raw(
        flagship_folder(tmp_path, config, 13),
        "flagship.parquet",
        flagship.assign(halo_id=[43, 2**60 + 1], ra_gal=[165.0, 165.2]),
        config,
    )
    folder = diffsky_folder(tmp_path, config, 13)
    diffsky = diffsky.assign(gal_id=[-5, 2**60 + 1], ra=[165.0, 165.2], lc_patch=13)
    for index, step in ((1, 487), (0, 97)):
        _store_raw(
            folder,
            f"shell_{step}.parquet",
            diffsky.iloc[[index]].assign(step=step),
            config,
        )
    return config


def test_raw_paths_and_rows_follow_patch_then_shell_order(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The raw reader follows the patch and shell order or selects one patch."""
    config = load()
    config.diffsky.steps = [487, 97]
    monkeypatch.setattr(
        "manifoldcloud.core.config.DIFFSKY_REFERENCE",
        (config.diffsky.catalogue, (14, 13), tuple(config.diffsky.steps)),
    )
    flagship = tmp_path / "raw" / "flagship2"
    diffsky = tmp_path / "raw" / "diffsky" / config.diffsky.catalogue
    expected = {"flagship": [], "diffsky": []}
    for patch in (14, 13):
        patch_name = f"patch_{patch}"
        expected["flagship"].append(
            _store_raw(
                flagship / patch_name,
                "flagship.parquet",
                pd.DataFrame({"row": [patch], "halo_id": [patch], "galaxy_id": [0]}),
            )
        )
        for step in (97, 487):
            expected["diffsky"].append(
                _store_raw(
                    diffsky / patch_name,
                    f"shell_{step}.parquet",
                    pd.DataFrame({"row": [patch * 1000 + step]}),
                )
            )
    for name, paths in expected.items():
        assert raw_paths(name, tmp_path, config) == paths
    assert read_raw("flagship", tmp_path, config)["row"].tolist() == [14, 13]
    assert read_raw("diffsky", tmp_path, config)["row"].tolist() == [
        14097, 14487, 13097, 13487,
    ]
    
    # Read the second patch alone and reject a patch that the settings do not name.
    for name in expected:
        patch_paths = [
            path for path in expected[name] if path.parent.name == "patch_13"
        ]
        assert raw_paths(name, tmp_path, config, patch=13) == patch_paths
        for operation in (raw_paths, read_raw):
            with pytest.raises(ValueError, match="Patch 12 is not in the settings"):
                operation(name, tmp_path, config, patch=12)
    assert read_raw("flagship", tmp_path, config, patch=13)["row"].tolist() == [13]
    assert read_raw("diffsky", tmp_path, config, patch=13)["row"].tolist() == [
        13097, 13487,
    ]


def test_check_of_raw_files_names_the_first_missing_file_and_its_command(
    tmp_path: Path,
    two_patch_files: SimpleNamespace,
) -> None:
    """With every raw file in place the check returns the raw paths, and it names the first missing file with the fetch command of its catalogue.

    Arguments
    ---------
    two_patch_files : SimpleNamespace
        Settings for two patches of fabricated raw files.
    """
    config = two_patch_files
    for name in ("flagship", "diffsky"):
        assert check_raw_files(name, tmp_path, config) == raw_paths(
            name, tmp_path, config
        )
    
    # Remove a shell of each patch: the first in the order of the paths is named.
    shells = raw_paths("diffsky", tmp_path, config)
    for shell in (shells[3], shells[1]):
        shell.unlink()
    with pytest.raises(FileNotFoundError) as error:
        check_raw_files("diffsky", tmp_path, config)
    assert str(error.value) == (
        f"Missing raw catalogue file {shells[1]}. "
        "Run python scripts/acquisition/fetch_diffsky.py --fetch."
    )
    assert check_raw_files("flagship", tmp_path, config) == raw_paths(
        "flagship", tmp_path, config
    )
    flagship = raw_paths("flagship", tmp_path, config, patch=13)[0]
    flagship.unlink()
    with pytest.raises(FileNotFoundError) as error:
        check_raw_files("flagship", tmp_path, config)
    assert str(error.value) == (
        f"Missing raw catalogue file {flagship}. "
        "Run python scripts/acquisition/fetch_flagship.py --fetch."
    )


def test_flagship_rows_are_read_and_built_in_identifier_order(
    tmp_path: Path,
    raw_files: tuple[SimpleNamespace, tuple[pd.DataFrame, pd.DataFrame]],
) -> None:
    """A raw Flagship 2 file and a copy with its rows reversed give the same raw table and combined files with the same SHA-256, and Diffsky rows keep their file order.

    Arguments
    ---------
    raw_files : tuple[SimpleNamespace, tuple[pd.DataFrame, pd.DataFrame]]
        Settings and raw rows for the verified local input files.
    """
    config, (flagship, diffsky) = raw_files
    folder = flagship_folder(tmp_path, config, 14)
    rows = pd.concat([flagship] * 3, ignore_index=True).assign(
        halo_id=[5, 3, 3, 9, 1, 7],
        galaxy_id=[0, 1, 0, 0, 0, 0],
        true_redshift_gal=[0.31, 0.32, 0.33, 0.34, 0.35, 0.36],
    )
    path = _store_raw(folder, "flagship.parquet", rows, config)
    stored = sha256(path)
    first = read_raw("flagship", tmp_path, config)
    assert first.index.tolist() == list(range(6))
    assert first["halo_id"].tolist() == [1, 3, 3, 5, 7, 9]
    assert first["galaxy_id"].tolist() == [0, 0, 1, 0, 0, 0]
    assert first["true_redshift_gal"].tolist() == [0.35, 0.33, 0.32, 0.31, 0.36, 0.34]
    build.build_catalogue("flagship", tmp_path, config, command="test order")
    combined = build.catalogue_path(tmp_path, "flagship")
    digest = sha256(combined)
    built = build.read_catalogue(combined, ["id", "halo_id", "galaxy_id"])
    assert built["id"].tolist() == list(range(6))
    assert built["halo_id"].tolist() == [1, 3, 3, 5, 7, 9]
    
    # The same rows in the reverse order are another raw file and the same catalogue.
    _store_raw(folder, "flagship.parquet", rows.iloc[::-1], config)
    assert sha256(path) != stored
    pd.testing.assert_frame_equal(read_raw("flagship", tmp_path, config), first)
    build.build_catalogue("flagship", tmp_path, config, command="test order")
    assert sha256(combined) == digest
    
    # Diffsky rows stay as their files hold them, shell after shell.
    shell = diffsky.assign(gal_id=[9, 2], step=97)
    _store_raw(diffsky_folder(tmp_path, config, 14), "shell_97.parquet", shell, config)
    assert read_raw("diffsky", tmp_path, config)["gal_id"].tolist() == [9, 2, 2**60]


def test_flagship_patches_stay_in_settings_order_and_are_sorted_within(
    tmp_path: Path,
    two_patch_files: SimpleNamespace,
) -> None:
    """With two patches the Flagship 2 rows keep the patch order of the settings, and each patch is sorted within itself.

    Arguments
    ---------
    two_patch_files : SimpleNamespace
        Settings for two patches of fabricated raw files.
    """
    config = two_patch_files
    expected = [41, 2**60, 43, 2**60 + 1]
    assert read_raw("flagship", tmp_path, config)["halo_id"].tolist() == expected
    for patch in config.diffsky.patches:
        path = raw_paths("flagship", tmp_path, config, patch=patch)[0]
        _store_raw(path.parent, path.name, pd.read_parquet(path).iloc[::-1], config)
    table = read_raw("flagship", tmp_path, config)
    assert table["halo_id"].tolist() == expected
    assert table.index.tolist() == [0, 1, 2, 3]
    assert read_raw("flagship", tmp_path, config, patch=13)["halo_id"].tolist() == [
        43,
        2**60 + 1,
    ]


def test_catalogue_layout_and_round_trip(tmp_path: Path) -> None:
    """The HDF5 layout round-trips columns, data types and attributes."""
    path = build.catalogue_path(tmp_path, "flagship")
    assert path == tmp_path / "catalogue" / "flagship.hdf5"
    table = pd.DataFrame(
        {
            "id": np.array([3, 2**60], dtype=np.int64),
            "ra": np.array([195.2, 195.9], dtype=np.float64),
            "mag_i": np.array([23.0, np.nan], dtype=np.float32),
            "gold": np.array([True, False], dtype=np.bool_),
        }
    )
    attributes = {
        "catalogue": "flagship",
        "settings": {"seed": 42},
        "bands": ["r", "i"],
    }
    build.write_catalogue(path, table, attributes)
    
    # Check the on-disk columns and their HDF5 settings.
    with h5py.File(path) as file:
        assert list(file) == list(table.columns)
        for name, dataset in file.items():
            assert isinstance(dataset, h5py.Dataset)
            assert dataset.compression == "gzip"
            assert dataset.compression_opts == 4
            assert dataset.shuffle
            assert dataset.chunks == (262_144,)
            np.testing.assert_array_equal(dataset[:], table[name].to_numpy())
    
    # Check that both readers recover the original rows.
    pd.testing.assert_frame_equal(build.read_catalogue(path), table)
    pd.testing.assert_frame_equal(
        build.read_catalogue(path, ["gold", "id"]),
        table[["gold", "id"]],
    )
    pd.testing.assert_frame_equal(
        pd.DataFrame(tables_io.read(str(path)))[table.columns], table
    )
    
    stored = build.read_attributes(path)
    assert stored["catalogue"] == attributes["catalogue"]
    for key in ("settings", "bands"):
        assert json.loads(stored[key]) == attributes[key]


def test_cli_builds_both_catalogues_with_reproducible_digests(
    tmp_path: Path,
    raw_files: tuple[SimpleNamespace, tuple[pd.DataFrame, pd.DataFrame]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The default build prepares both catalogues with reproducible file digests.

    Arguments
    ---------
    raw_files : tuple[SimpleNamespace, tuple[pd.DataFrame, pd.DataFrame]]
        Settings and raw rows for the verified local input files.
    """
    config, raw = raw_files
    monkeypatch.setattr(build, "load", lambda: config)
    build.main(["--data-root", str(tmp_path)])
    printed = capsys.readouterr().out
    manifest = tmp_path / "catalogue" / "manifest.json"
    digests = {}
    
    # Check each output schema, provenance entry and recorded measurement.
    for name, original, identifiers in zip(
        ("flagship", "diffsky"),
        raw,
        (("halo_id", "galaxy_id"), ("gal_id",)),
    ):
        assert name in printed
        path = build.catalogue_path(tmp_path, name)
        table = build.read_catalogue(path)
        expected_types = {
            "id": np.int64,
            "patch": np.int16,
            **dict.fromkeys(identifiers, np.int64),
            **SCHEMA_FIELDS,
            **{
                f"mag_{band}_{kind}": np.float32
                for band in "ugrizy"
                for kind in ("obs", "err")
            },
            "snr": np.float32,
            "resolution": np.float32,
            "shape_noise": np.float32,
            "gold": np.bool_,
        }
        assert table.dtypes.to_dict() == expected_types
        np.testing.assert_array_equal(table["id"], [0, 1])
        np.testing.assert_array_equal(table["patch"], [14, 14])
        for column in identifiers:
            np.testing.assert_array_equal(table[column], original[column])
        assert set(tables_io.read(str(path))) == set(table.columns)
        
        attrs = build.read_attributes(path)
        assert attrs["catalogue"] == name
        assert attrs["rows"] == len(original)
        assert attrs["size_rule"] == "flux_weighted_quadrature"
        assert json.loads(attrs["patch_order"]) == [14]
        orders = {"flagship": "halo_id, galaxy_id", "diffsky": "file"}
        assert attrs["row_order"] == orders[name]
        keys = list(build.preparation_attributes(name, config))
        assert keys[keys.index("patch_order") + 1] == "row_order"
        assert json.loads(attrs["seeds"]) == {
            "14": getattr(config.seeds.patch_14, f"noise_{name}"),
        }
        assert attrs["batch_rows"] == 250_000
        assert attrs["area_deg2"] == pytest.approx(config.diffsky.area_deg2)
        for attribute in (
            "noise_model",
            "seeing",
            "selection",
            "coefficients",
            "selection_steps",
        ):
            assert isinstance(json.loads(attrs[attribute]), dict)
        assert json.loads(attrs["source"]) == vars(config.source)
        selection_steps = json.loads(attrs["selection_steps"])
        gold_rows = table["gold"].sum()
        assert selection_steps["resolution"] == gold_rows
        noise = table["shape_noise"]
        limit = config.source.shape_noise_max
        shear = table["gold"] & np.isfinite(noise) & (noise < limit)
        area = config.diffsky.area_deg2
        assert attrs["density"] == gold_rows / (area * 3600)
        assert attrs["shear_rows"] == shear.sum()
        assert 0.0 <= attrs["shear_effective_density"] <= attrs["density"]
        assert "effective_density" not in attrs
        assert f"  patch 14: 2 rows, {gold_rows} gold rows" in printed
        entry = verified_entry(manifest, path)
        assert entry["row_count"] == len(original)
        digests[name] = entry["sha256"]
    
    # Rebuild both files and compare their digests.
    for name, digest in digests.items():
        build.build_catalogue(name, tmp_path, config, command="test repeat")
        assert sha256(build.catalogue_path(tmp_path, name)) == digest


def test_build_reads_the_seed_and_configured_area_of_patch_13(
    tmp_path: Path,
    raw_catalogues: tuple[pd.DataFrame, pd.DataFrame],
) -> None:
    """A patch 13 build uses its seed and the configured area.

    Arguments
    ---------
    raw_catalogues : tuple[pandas.DataFrame, pandas.DataFrame]
        Fabricated Flagship and Diffsky rows in their raw schemas.
    """
    config = load()
    config.diffsky.patches = [13]
    config.diffsky.area_deg2 = 32.2289
    flagship = raw_catalogues[0].assign(ra_gal=[165.0, 165.2])
    folder = flagship_folder(tmp_path, config, 13)
    _store_raw(folder, "flagship.parquet", flagship, config)
    attrs = build.build_catalogue("flagship", tmp_path, config, command="test patch 13")
    assert attrs["seeds"] == {"13": 44}
    area = config.diffsky.area_deg2 * 3600
    assert attrs["density"] == attrs["selection_steps"]["resolution"] / area


@pytest.mark.parametrize("name", ["flagship", "diffsky"])
def test_build_observes_each_patch_with_its_own_seed(
    tmp_path: Path,
    two_patch_files: SimpleNamespace,
    name: str,
) -> None:
    """The stored r and i photometry matches the noise drawn with each patch's seed.

    Arguments
    ---------
    two_patch_files : SimpleNamespace
        Settings for two patches of fabricated raw files.
    name : str
        Catalogue key, flagship or diffsky.
    """
    config = two_patch_files
    build.build_catalogue(name, tmp_path, config, command="test patch seeds")
    bands = ["mag_r_obs", "mag_i_obs"]
    path = build.catalogue_path(tmp_path, name)
    table = build.read_catalogue(path, ["patch", *bands])
    observations = []
    for patch in config.diffsky.patches:
        seed = getattr(getattr(config.seeds, f"patch_{patch}"), f"noise_{name}")
        raw = read_raw(name, tmp_path, config, patch)
        expected = observe(harmonise(name, raw, config), seed)[bands].to_numpy()
        stored = table.loc[table["patch"] == patch, bands].to_numpy()
        np.testing.assert_array_equal(stored, expected)
        observations.append(stored)
    assert not np.array_equal(*observations, equal_nan=True)


@pytest.mark.parametrize(
    "name, identifiers",
    [("flagship", ("halo_id", "galaxy_id")), ("diffsky", ("gal_id",))],
)
def test_combined_catalogue_keeps_patch_order_and_first_patch_values(
    tmp_path: Path,
    two_patch_files: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    name: str,
    identifiers: tuple[str, ...],
) -> None:
    """The combined file appends patch 13 and keeps every value of patch 14.

    Arguments
    ---------
    two_patch_files : SimpleNamespace
        Settings for two patches of fabricated raw files.
    name : str
        Catalogue key, flagship or diffsky.
    identifiers : tuple[str, ...]
        Provider identifier columns in the raw and combined files.
    """
    config = two_patch_files
    single = deepcopy(config)
    single.diffsky.patches = [14]
    single.diffsky.area_deg2 /= 2
    initial = build.build_catalogue(name, tmp_path, single, command="test first patch")
    path = build.catalogue_path(tmp_path, name)
    first = build.read_catalogue(path)
    with pytest.raises(ValueError, match="other raw files"):
        build.check_catalogue(name, tmp_path, config)
    
    # Build through the CLI and check the appended rows and recorded patch counts.
    monkeypatch.setattr(build, "load", lambda: config)
    build.main(["--data-root", str(tmp_path), "--catalogue", name])
    printed = capsys.readouterr().out
    table = build.read_catalogue(path)
    assert table.columns[:2].tolist() == ["id", "patch"]
    assert table["patch"].dtype == np.int16
    np.testing.assert_array_equal(table["id"], np.arange(4))
    np.testing.assert_array_equal(table["patch"], [14, 14, 13, 13])
    pd.testing.assert_frame_equal(table.iloc[:len(first)], first, check_exact=True)
    second = read_raw(name, tmp_path, config, patch=13)
    for identifier in identifiers:
        np.testing.assert_array_equal(
            table[identifier].iloc[len(first):],
            second[identifier],
        )
    
    attrs = build.read_attributes(path)
    assert json.loads(attrs["patch_order"]) == [14, 13]
    assert json.loads(attrs["seeds"]) == {
        str(patch): getattr(getattr(config.seeds, f"patch_{patch}"), f"noise_{name}")
        for patch in config.diffsky.patches
    }
    patches = json.loads(attrs["patches"])
    assert list(patches) == ["14", "13"]
    assert patches["14"] == initial["patches"]["14"]
    totals = json.loads(attrs["selection_steps"])
    assert list(totals) == ["mag_i_obs", "z_true", "snr", "resolution"]
    for cut, count in totals.items():
        assert count == sum(data["selection_steps"][cut] for data in patches.values())
    for patch, data in patches.items():
        rows = table.loc[table["patch"] == int(patch), "gold"]
        assert data["rows"] == len(rows)
        assert data["selection_steps"]["resolution"] == rows.sum()
        assert f"  patch {patch}: {len(rows)} rows, {rows.sum()} gold rows" in printed
    assert build.check_catalogue(name, tmp_path, config) == path


@pytest.mark.parametrize(
    "name, identifiers",
    [("flagship", ("halo_id", "galaxy_id")), ("diffsky", ("gal_id",))],
)
def test_cross_patch_identifier_leaves_earlier_catalogue_in_place(
    tmp_path: Path,
    two_patch_files: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    name: str,
    identifiers: tuple[str, ...],
) -> None:
    """A provider ID repeated across patches gives one error and keeps the earlier file.

    Arguments
    ---------
    two_patch_files : SimpleNamespace
        Settings for two patches of fabricated raw files.
    name : str
        Catalogue key, flagship or diffsky.
    identifiers : tuple[str, ...]
        Columns jointly identifying a provider row.
    """
    config = two_patch_files
    build.build_catalogue(name, tmp_path, config, command="test before duplicate")
    path = build.catalogue_path(tmp_path, name)
    digest = sha256(path)
    manifest = path.with_name("manifest.json")
    earlier_manifest = manifest.read_bytes()
    
    # Copy one identifier from patch 14 into the first raw file of patch 13.
    first = read_raw(name, tmp_path, config, patch=14)
    raw_path = raw_paths(name, tmp_path, config, patch=13)[0]
    repeated = pd.read_parquet(raw_path)
    for column in identifiers:
        repeated.loc[repeated.index[0], column] = first[column].iloc[0]
    _store_raw(raw_path.parent, raw_path.name, repeated, config)
    monkeypatch.setattr(build, "load", lambda: config)
    with pytest.raises(SystemExit) as failure:
        build.main(["--data-root", str(tmp_path), "--catalogue", name])
    assert failure.value.code == 1
    message = capsys.readouterr().err
    assert len(message.splitlines()) == 1
    assert "identifiers occur in more than one patch" in message
    assert sha256(path) == digest
    assert manifest.read_bytes() == earlier_manifest


def test_build_appends_each_patch_before_reading_the_next(
    tmp_path: Path,
    two_patch_files: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The build reads each patch only after the previous HDF5 append completes.

    Arguments
    ---------
    two_patch_files : SimpleNamespace
        Settings for two patches of fabricated raw files.
    """
    events: list[tuple[str, int]] = []
    append = build._append_rows
    
    def record_read(
        name: str,
        root: str | Path,
        config: SimpleNamespace,
        patch: int | None = None,
    ) -> pd.DataFrame:
        """Record each read and return the actual raw rows of that patch."""
        assert patch is not None
        events.append(("read", patch))
        return read_raw(name, root, config, patch=patch)
    
    def record_append(file: h5py.File, table: pd.DataFrame, offset: int) -> None:
        """Record the completed append after checking the new dataset slice."""
        append(file, table, offset)
        patch = int(table["patch"].iloc[0])
        assert file["patch"][offset:].tolist() == [patch] * len(table)
        events.append(("append", patch))
    
    monkeypatch.setattr(build, "read_raw", record_read)
    monkeypatch.setattr(build, "_append_rows", record_append)
    build.build_catalogue("flagship", tmp_path, two_patch_files, command="test append")
    assert events == [("read", 14), ("append", 14), ("read", 13), ("append", 13)]


def test_patch_densities_use_the_configured_area_per_patch(
    tmp_path: Path,
    two_patch_files: SimpleNamespace,
) -> None:
    """The stored densities divide by the configured area even when box areas differ.

    Arguments
    ---------
    two_patch_files : SimpleNamespace
        Settings for two patches of fabricated raw files.
    """
    config = two_patch_files
    config.diffsky.area_deg2 = 2.0
    fluxes = [f"lsst_{band}_el_model3_ext" for band in "ugrizy"]
    for patch in config.diffsky.patches:
        box = flagship_box(config, patch)
        box.ra_min = 195.0 if patch == 14 else 165.0
        box.ra_max = box.ra_min + 1.0
        box.dec_min = 78.0
        box.dec_max = degrees(asin(sin(radians(box.dec_min)) + radians(1.0004)))
        assert box_area_deg2(box) == pytest.approx(1.0004, abs=1e-12)
        raw = read_raw("flagship", tmp_path, config, patch=patch)
        raw[fluxes] *= 100
        folder = flagship_folder(tmp_path, config, patch)
        _store_raw(folder, "flagship.parquet", raw, config)
    assert check_footprint(config) == pytest.approx(2.0008, abs=1e-12)
    
    # Use bright rows so the area choice is observable in each patch's density.
    attrs = build.build_catalogue("flagship", tmp_path, config, command="test density")
    table = build.read_catalogue(build.catalogue_path(tmp_path, "flagship"))
    noise = table["shape_noise"]
    for patch, data in attrs["patches"].items():
        gold = table["gold"] & (table["patch"] == int(patch))
        shear = gold & np.isfinite(noise) & (noise < config.source.shape_noise_max)
        shear_noise = noise.loc[shear].to_numpy(dtype=np.float64)
        assert len(shear_noise) > 0
        assert data["density"] == gold.sum() / 3600
        assert data["shear_rows"] == len(shear_noise)
        weights = 0.26**2 / (0.26**2 + shear_noise**2)
        density = weights.sum() / 3600
        assert data["shear_effective_density"] == pytest.approx(density, rel=1e-12)
    assert attrs["density"] == table["gold"].sum() / 7200
    assert attrs["shear_rows"] == sum(
        data["shear_rows"] for data in attrs["patches"].values()
    )
    mean_density = sum(
        data["shear_effective_density"] for data in attrs["patches"].values()
    ) / 2
    assert attrs["shear_effective_density"] == pytest.approx(mean_density, rel=1e-12)


def test_check_accepts_a_fresh_catalogue_and_names_what_went_stale(
    tmp_path: Path,
    raw_files: tuple[SimpleNamespace, tuple[pd.DataFrame, pd.DataFrame]],
) -> None:
    """The check passes a fresh build and names other settings, other raw files and changed bytes.

    Arguments
    ---------
    raw_files : tuple[SimpleNamespace, tuple[pd.DataFrame, pd.DataFrame]]
        Settings and raw rows for the verified local input files.
    """
    config, _ = raw_files
    for name in ("flagship", "diffsky"):
        build.build_catalogue(name, tmp_path, config, command="test check")
        path = build.catalogue_path(tmp_path, name)
        assert build.check_catalogue(name, tmp_path, config) == path
    remedy = r"scripts/catalogue/build\.py"
    
    # A changed limit, seed or area is named by its stored key.
    changed = deepcopy(config)
    changed.selection.resolution_min = 0.5
    with pytest.raises(ValueError, match=rf"other settings \(selection\).*{remedy}"):
        build.check_catalogue("flagship", tmp_path, changed)
    changed = deepcopy(config)
    changed.seeds.patch_14.noise_diffsky = 7
    changed.diffsky.area_deg2 = 34.3774
    with pytest.raises(ValueError, match=r"other settings \(seeds, area_deg2\)"):
        build.check_catalogue("diffsky", tmp_path, changed)
    
    # Another Diffsky build names other raw files for Diffsky alone.
    changed = deepcopy(config)
    changed.diffsky.catalogue = "c260710_09_02_2026"
    with pytest.raises(ValueError, match=rf"other raw files.*{remedy}"):
        build.check_catalogue("diffsky", tmp_path, changed)
    assert build.check_catalogue("flagship", tmp_path, changed) == path.with_name(
        "flagship.hdf5"
    )
    
    # A changed byte and a missing file each have their own message.
    path = build.catalogue_path(tmp_path, "flagship")
    with path.open("ab") as stream:
        stream.write(b"0")
    with pytest.raises(ValueError, match=r"differs from its recorded checksum"):
        build.check_catalogue("flagship", tmp_path, config)
    path.unlink()
    with pytest.raises(ValueError, match=rf"Missing combined catalogue.*{remedy}"):
        build.check_catalogue("flagship", tmp_path, config)


@pytest.mark.parametrize("name", ["flagship", "diffsky"])
def test_check_refuses_changed_source_columns(
    tmp_path: Path,
    raw_files: tuple[SimpleNamespace, tuple[pd.DataFrame, pd.DataFrame]],
    name: str,
) -> None:
    """The check verifies the acquisition columns even when the file checksums have not changed.

    Arguments
    ---------
    raw_files : tuple[SimpleNamespace, tuple[pd.DataFrame, pd.DataFrame]]
        Settings and raw rows for the verified local input files.
    name : str
        Catalogue whose list of requested columns changes.
    """
    config, _ = raw_files
    build.build_catalogue(name, tmp_path, config, command="test columns")
    changed = deepcopy(config)
    getattr(changed, name).columns.pop()
    with pytest.raises(ValueError, match=rf"fetch_{name}\.py --fetch"):
        build.check_catalogue(name, tmp_path, changed)


@pytest.mark.parametrize(
    "key, replacement",
    [
        ("seeds", '{"14": 123}'),
        ("seeds", "{"),
        ("selection_steps", None),
        ("density", 123.0),
        ("rows", [2, 2]),
        ("unexpected", "extra"),
    ],
)
def test_check_compares_embedded_attributes_even_with_a_matching_digest(
    tmp_path: Path,
    raw_files: tuple[SimpleNamespace, tuple[pd.DataFrame, pd.DataFrame]],
    key: str,
    replacement: str | float | list[int] | None,
) -> None:
    """A valid file checksum cannot mask HDF5 attributes that disagree with the manifest.

    Arguments
    ---------
    raw_files : tuple[SimpleNamespace, tuple[pd.DataFrame, pd.DataFrame]]
        Settings and raw rows for the verified local input files.
    key : str
        Attribute to replace or remove.
    replacement : str | float | list[int] | None
        New value, or None to remove the attribute.
    """
    config, _ = raw_files
    build.build_catalogue("diffsky", tmp_path, config, command="test attributes")
    path = build.catalogue_path(tmp_path, "diffsky")
    with h5py.File(path, "r+") as file:
        if replacement is None:
            del file.attrs[key]
        else:
            file.attrs[key] = replacement

    # Simulate measuring the replacement file with the earlier build's metadata.
    manifest_path = path.with_name("manifest.json")
    manifest = load_manifest(manifest_path)
    manifest["files"][path.name]["sha256"] = sha256(path)
    write_json(manifest_path, manifest)
    assert verified_entry(manifest_path, path) is not None
    with pytest.raises(ValueError, match=rf"{key}.*scripts/catalogue/build\.py"):
        build.check_catalogue("diffsky", tmp_path, config)


def test_interrupted_rebuild_keeps_previous_seed_and_record(
    tmp_path: Path,
    raw_files: tuple[SimpleNamespace, tuple[pd.DataFrame, pd.DataFrame]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A competing writer cannot enter between file and manifest replacement.

    Arguments
    ---------
    raw_files : tuple[SimpleNamespace, tuple[pd.DataFrame, pd.DataFrame]]
        Settings and verified raw rows of patch 14.
    """
    config, _ = raw_files
    build.build_catalogue("diffsky", tmp_path, config, command="original")
    path = build.catalogue_path(tmp_path, "diffsky")
    manifest = path.with_name("manifest.json")
    original = manifest.read_bytes()
    changed = deepcopy(config)
    changed.seeds.patch_14.noise_diffsky = 123
    replace = Path.replace
    checked = []

    def interrupt(part: Path, target: Path) -> Path:
        """Try to acquire the writer lock at both switches and fail the second."""
        if target in (path, manifest) and part.suffix == ".part":
            folder = os.open(path.parent, os.O_RDONLY)
            try:
                with pytest.raises(BlockingIOError):
                    fcntl.flock(folder, fcntl.LOCK_EX | fcntl.LOCK_NB)
            finally:
                os.close(folder)
            checked.append(target)
            if target == manifest:
                assert json.loads(build.read_attributes(path)["seeds"]) == {"14": 123}
                raise OSError("manifest write interrupted")
        return replace(part, target)

    monkeypatch.setattr(Path, "replace", interrupt)
    with pytest.raises(OSError, match="manifest write interrupted"):
        build.build_catalogue("diffsky", tmp_path, changed, command="new seed")
    assert checked == [path, manifest]
    assert manifest.read_bytes() == original
    assert build.check_catalogue("diffsky", tmp_path, config) == path
    assert set(path.parent.iterdir()) == {path, manifest}


def test_incomplete_diffsky_stops_before_either_build(
    tmp_path: Path,
    raw_files: tuple[SimpleNamespace, tuple[pd.DataFrame, pd.DataFrame]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A partial patch fails before a two-catalogue build can replace Flagship.

    Arguments
    ---------
    raw_files : tuple[SimpleNamespace, tuple[pd.DataFrame, pd.DataFrame]]
        Settings and verified raw rows of patch 14.
    """
    config, _ = raw_files
    config.diffsky.steps = [487]
    monkeypatch.setattr(build, "load", lambda: config)
    with pytest.raises(SystemExit) as stopped:
        build.main(["--data-root", str(tmp_path)])
    assert stopped.value.code == 1
    with pytest.raises(ValueError, match="diffsky.steps"):
        build.build_catalogue("diffsky", tmp_path, config, command="one shell")
    for operation in (read_raw, check_raw_files):
        with pytest.raises(ValueError, match="diffsky.steps"):
            operation("diffsky", tmp_path, config)
    assert not (tmp_path / "catalogue").exists()


def test_check_refuses_an_inconsistent_row_count_or_malformed_details(
    tmp_path: Path,
    raw_files: tuple[SimpleNamespace, tuple[pd.DataFrame, pd.DataFrame]],
) -> None:
    """A contradictory row count or invalid details in the manifest give a rebuild instruction.

    Arguments
    ---------
    raw_files : tuple[SimpleNamespace, tuple[pd.DataFrame, pd.DataFrame]]
        Settings and raw rows for the verified local input files.
    """
    config, _ = raw_files
    build.build_catalogue("flagship", tmp_path, config, command="test manifest")
    path = build.catalogue_path(tmp_path, "flagship")
    manifest_path = path.with_name("manifest.json")
    manifest = load_manifest(manifest_path)
    entry = manifest["files"][path.name]
    entry["row_count"] += 1
    write_json(manifest_path, manifest)
    with pytest.raises(ValueError, match=r"rows.*scripts/catalogue/build\.py"):
        build.check_catalogue("flagship", tmp_path, config)
    entry["row_count"] -= 1
    entry["details"] = None
    write_json(manifest_path, manifest)
    with pytest.raises(ValueError, match=r"details.*scripts/catalogue/build\.py"):
        build.check_catalogue("flagship", tmp_path, config)


def test_check_refuses_changed_or_unrecorded_raw_checksums(
    tmp_path: Path,
    raw_files: tuple[SimpleNamespace, tuple[pd.DataFrame, pd.DataFrame]],
) -> None:
    """A combined catalogue needs the current checksums of all its raw files.

    Arguments
    ---------
    raw_files : tuple[SimpleNamespace, tuple[pd.DataFrame, pd.DataFrame]]
        Settings and raw rows for the verified local input files.
    """
    config, (flagship, _) = raw_files
    for name in ("flagship", "diffsky"):
        build.build_catalogue(name, tmp_path, config, command="test raw checksums")
    flagship_path = build.catalogue_path(tmp_path, "flagship")
    diffsky_path = build.catalogue_path(tmp_path, "diffsky")
    manifest_path = flagship_path.with_name("manifest.json")
    manifest = load_manifest(manifest_path)
    flagship_record = manifest["files"][flagship_path.name]
    raw_path, = raw_paths("flagship", tmp_path, config)
    recorded = flagship_record["details"]["raw_sha256"]
    assert recorded == build.raw_checksums("flagship", tmp_path, config)
    assert recorded == {"../raw/flagship2/patch_14/flagship.parquet": sha256(raw_path)}
    
    # Store different rows with a new checksum at the original path.
    _store_raw(raw_path.parent, raw_path.name, flagship.iloc[[0]])
    with pytest.raises(ValueError, match="other checksums"):
        build.check_catalogue("flagship", tmp_path, config)
    assert build.check_catalogue("diffsky", tmp_path, config) == diffsky_path
    
    # An earlier manifest has no raw checksums, even for an otherwise valid file.
    del manifest["files"][diffsky_path.name]["details"]["raw_sha256"]
    write_json(manifest_path, manifest)
    with pytest.raises(ValueError, match="other checksums"):
        build.check_catalogue("diffsky", tmp_path, config)


@pytest.mark.parametrize(
    "name, order",
    [("flagship", "halo_id, galaxy_id"), ("diffsky", "file")],
)
def test_check_refuses_a_catalogue_without_its_recorded_row_order(
    tmp_path: Path,
    raw_files: tuple[SimpleNamespace, tuple[pd.DataFrame, pd.DataFrame]],
    name: str,
    order: str,
) -> None:
    """A combined catalogue whose record holds no row order, or another one, is refused with row_order named.

    Arguments
    ---------
    raw_files : tuple[SimpleNamespace, tuple[pd.DataFrame, pd.DataFrame]]
        Settings and raw rows for the verified local input files.
    name : str
        Catalogue key, flagship or diffsky.
    order : str
        Row order that the build records for the catalogue.
    """
    config, _ = raw_files
    build.build_catalogue(name, tmp_path, config, command="test row order")
    path = build.catalogue_path(tmp_path, name)
    assert build.check_catalogue(name, tmp_path, config) == path
    manifest_path = path.with_name("manifest.json")
    manifest = load_manifest(manifest_path)
    details = manifest["files"][path.name]["details"]
    assert details["row_order"] == order
    
    # A catalogue built before the order was recorded holds none.
    for value in ("file" if name == "flagship" else "gal_id", None):
        if value is None:
            del details["row_order"]
        else:
            details["row_order"] = value
        write_json(manifest_path, manifest)
        with pytest.raises(ValueError) as error:
            build.check_catalogue(name, tmp_path, config)
        assert str(error.value) == (
            "The combined catalogue was built with other settings (row_order): "
            f"{path}. Run python scripts/catalogue/build.py."
        )


@pytest.mark.parametrize(
    "name, section, setting, value, recorded_key",
    [
        ("flagship", "flagship", "h", 0.7123, "conversion"),
        ("diffsky", "diffsky", "h0", 71.23, "conversion"),
        ("diffsky", "diffsky", "omega_m", 0.2512, "conversion"),
        ("flagship", "cuts", "preselection_i", 25.123, "acquisition"),
        ("diffsky", "cuts", "preselection_i", 25.123, "acquisition"),
        ("flagship", "flagship", "table", "another_table", "acquisition"),
    ],
)
def test_check_names_changed_acquisition_and_conversion_settings(
    tmp_path: Path,
    raw_files: tuple[SimpleNamespace, tuple[pd.DataFrame, pd.DataFrame]],
    name: str,
    section: str,
    setting: str,
    value: float | str,
    recorded_key: str,
) -> None:
    """The check names the recorded key when one acquisition or conversion setting changes.

    Arguments
    ---------
    raw_files : tuple[SimpleNamespace, tuple[pd.DataFrame, pd.DataFrame]]
        Settings and raw rows for the verified local input files.
    name : str
        Catalogue key, flagship or diffsky.
    section : str
        Settings table that holds the changed value.
    setting : str
        Key that holds the changed value in the settings table.
    value : float | str
        Value to use in place of the one recorded at the build.
    recorded_key : str
        Catalogue record key that the error names.
    """
    config, _ = raw_files
    build.build_catalogue(name, tmp_path, config, command="test recorded settings")
    changed = deepcopy(config)
    setattr(getattr(changed, section), setting, value)
    with pytest.raises(ValueError, match=rf"other settings \({recorded_key}\)"):
        build.check_catalogue(name, tmp_path, changed)


def test_check_notices_a_moved_box_for_flagship_only(
    tmp_path: Path,
    two_patch_files: SimpleNamespace,
) -> None:
    """Moving a box at the same area invalidates only the Flagship catalogue.

    Arguments
    ---------
    two_patch_files : SimpleNamespace
        Settings for two patches of fabricated raw files.
    """
    config = two_patch_files
    for name in ("flagship", "diffsky"):
        build.build_catalogue(name, tmp_path, config, command="test moved box")
    
    # Move the second box without changing its area.
    changed = deepcopy(config)
    box = flagship_box(changed, 13)
    box.ra_min -= 1.0
    box.ra_max -= 1.0
    assert check_footprint(changed) == pytest.approx(check_footprint(config))
    with pytest.raises(ValueError, match=r"other settings \(acquisition\)"):
        build.check_catalogue("flagship", tmp_path, changed)
    assert build.check_catalogue("diffsky", tmp_path, changed) == build.catalogue_path(
        tmp_path, "diffsky"
    )


def test_cli_stops_at_a_box_of_another_area(
    tmp_path: Path,
    raw_files: tuple[SimpleNamespace, tuple[pd.DataFrame, pd.DataFrame]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The build writes nothing when the area of the settings is not that of the box.

    Arguments
    ---------
    raw_files : tuple[SimpleNamespace, tuple[pd.DataFrame, pd.DataFrame]]
        Settings and raw rows for the verified local input files.
    """
    config = deepcopy(raw_files[0])
    config.diffsky.area_deg2 = 34.3774
    monkeypatch.setattr(build, "load", lambda: config)
    with pytest.raises(SystemExit) as failure:
        build.main(["--data-root", str(tmp_path)])
    assert failure.value.code == 1
    message = capsys.readouterr().err
    assert len(message.splitlines()) == 1
    assert "Both catalogues must cover the same sky" in message
    assert not (tmp_path / "catalogue").exists()


def test_build_refuses_flagship_files_of_another_data_query(
    tmp_path: Path,
    raw_files: tuple[SimpleNamespace, tuple[pd.DataFrame, pd.DataFrame]],
) -> None:
    """The build writes nothing when the stored data query is not the query of the present settings.

    Arguments
    ---------
    raw_files : tuple[SimpleNamespace, tuple[pd.DataFrame, pd.DataFrame]]
        Settings and raw rows for the verified local input files.
    """
    config, _ = raw_files
    check_raw_settings("flagship", tmp_path, config)
    changed = deepcopy(config)
    changed.cuts.preselection_i = 26.0
    path = flagship_folder(tmp_path, config, 14) / "flagship.parquet"
    with pytest.raises(ValueError) as error:
        build.build_catalogue("flagship", tmp_path, changed, command="test query")
    assert str(error.value) == (
        "The stored Flagship 2 catalogue of patch 14 does not answer the data query "
        f"of the present settings: {path}. "
        "Run python scripts/acquisition/fetch_flagship.py --fetch."
    )
    assert not (tmp_path / "catalogue").exists()
    
    # The check reads the SQL and the manifest, so it does not need the result file.
    path.unlink()
    check_raw_settings("flagship", tmp_path, config)
    path.with_name("query.sql").unlink()
    with pytest.raises(ValueError, match="does not answer the data query"):
        check_raw_settings("flagship", tmp_path, config)
    with pytest.raises(ValueError, match="Unknown catalogue: cosmos"):
        check_raw_settings("cosmos", tmp_path, config)


def test_build_refuses_diffsky_shells_fetched_with_other_settings(
    tmp_path: Path,
    raw_files: tuple[SimpleNamespace, tuple[pd.DataFrame, pd.DataFrame]],
) -> None:
    """The build writes nothing when the record of a shell holds another acquisition limit, and a shell without a record keeps its message.

    Arguments
    ---------
    raw_files : tuple[SimpleNamespace, tuple[pd.DataFrame, pd.DataFrame]]
        Settings and raw rows for the verified local input files.
    """
    config, (_, diffsky) = raw_files
    check_raw_settings("diffsky", tmp_path, config)
    changed = deepcopy(config)
    changed.cuts.preselection_i = 26.0
    folder = diffsky_folder(tmp_path, config, 14)
    with pytest.raises(ValueError) as error:
        build.build_catalogue("diffsky", tmp_path, changed, command="test shells")
    assert str(error.value) == (
        "Diffsky shell 97 was fetched with other settings than the present ones, "
        f"or its record does not hold them: {folder / "shell_97.parquet"}. "
        "Run python scripts/acquisition/fetch_diffsky.py --fetch."
    )
    assert not (tmp_path / "catalogue").exists()
    
    # One shell stored under the brighter limit is named under the first settings.
    shell = diffsky.iloc[[1]].assign(step=487)
    _store_raw(folder, "shell_487.parquet", shell, changed)
    with pytest.raises(
        ValueError,
        match="shell 487 was fetched with other settings",
    ):
        build.build_catalogue("diffsky", tmp_path, config, command="test shells")
    _store_raw(folder, "shell_487.parquet", shell)
    with pytest.raises(
        ValueError,
        match="shell 487 was fetched with other settings",
    ):
        build.build_catalogue("diffsky", tmp_path, config, command="test shells")
    assert not (tmp_path / "catalogue").exists()
    
    # A shell without a record comes first in step order and keeps the present message.
    manifest = load_manifest(folder / "manifest.json")
    del manifest["files"]["shell_97.parquet"]
    write_json(folder / "manifest.json", manifest)
    with pytest.raises(
        ValueError,
        match=r"Unverified raw file: .*shell_97\.parquet\. Run python scripts/acquisition/status\.py\.",
    ):
        check_raw_settings("diffsky", tmp_path, config)


def test_missing_shell_leaves_no_output(
    tmp_path: Path,
    raw_files: tuple[SimpleNamespace, tuple[pd.DataFrame, pd.DataFrame]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A missing shell prevents publication and produces a single CLI error.

    Arguments
    ---------
    raw_files : tuple[SimpleNamespace, tuple[pd.DataFrame, pd.DataFrame]]
        Settings and raw rows for the inputs before removing a Diffsky shell.
    """
    config, _ = raw_files
    (diffsky_folder(tmp_path, config, 14) / "shell_487.parquet").unlink()
    with pytest.raises(
        ValueError,
        match=r"shell_487\.parquet.*scripts/acquisition/status\.py",
    ):
        build.build_catalogue("diffsky", tmp_path, config, command="test missing shell")
    assert not build.catalogue_path(tmp_path, "diffsky").exists()
    assert not (tmp_path / "catalogue" / "manifest.json").exists()
    
    monkeypatch.setattr(build, "load", lambda: config)
    with pytest.raises(SystemExit) as failure:
        build.main(["--data-root", str(tmp_path), "--catalogue", "diffsky"])
    assert failure.value.code == 1
    message = capsys.readouterr().err
    assert len(message.splitlines()) == 1
    assert "shell_487.parquet" in message
