"""Check the two-file HDF5 reader with local and optional real shells."""

import os
from pathlib import Path

import h5py
import numpy as np
import pytest

from manifoldcloud.acquisition.diffsky import (
    KINDS,
    TransferBudget,
    file_info,
    open_file,
    read_columns,
    shell_locations,
    source_name,
)

CATALOGUE = "lsst_dp2_10_22_2026"
PATCH = 14
BASE_URL = f"https://portal.nersc.gov/cfs/hacc/aphearin/diffsky_data/{CATALOGUE}/"
# The two files of step 487: the resolved haloes, then the synthetic haloes.
NAMES = (
    "lc_cores-487.14.diffsky_gals.hdf5",
    "lc_cores-487.14.diffsky_gals.synthetic_halos.hdf5",
)
# First galaxy number and number of rows in each fabricated file, in the order of NAMES.
ROWS = ((0, 64), (64, 16))
# Members of each fabricated data group: four datasets and the group of magnitudes.
MEMBERS = 5
live = pytest.mark.skipif(
    os.environ.get("MANIFOLDCLOUD_DIFFSKY_NETWORK") != "1",
    reason="Set MANIFOLDCLOUD_DIFFSKY_NETWORK=1 to use the Diffsky endpoint",
)


@pytest.fixture
def local_shell(tmp_path: Path) -> Path:
    """Write the two uncompressed files of a shell in the published layout.

    Returns
    -------
    pathlib.Path
        Directory holding the file of the resolved haloes and the file of the synthetic haloes.
    """
    for name, (start, count) in zip(NAMES, ROWS, strict=True):
        ids = np.arange(start, start + count, dtype=np.int64)
        with h5py.File(tmp_path / name, "w") as file:
            file.create_group("metadata").attrs["mock_version_name"] = CATALOGUE
            data = file.create_group("data")
            data.create_dataset("gal_id", data=ids)
            
            # The reader takes the positions from ra_nfw and dec_nfw, so ra holds other values.
            data.create_dataset("ra", data=np.zeros(count))
            data.create_dataset("ra_nfw", data=195.0 + ids / 100)
            data.create_dataset("dec_nfw", data=78.0 + ids / 200)
            magnitudes = data.create_group("unlensed_magnitudes")
            magnitudes.create_dataset(
                "lsst_i",
                data=(20.0 + ids / 16).astype(np.float32),
            )
            magnitudes.create_dataset(
                "lsst_i_bulge",
                data=(21.0 + ids / 16).astype(np.float32),
            )
    return tmp_path


def test_shell_locations_name_the_two_files(tmp_path: Path) -> None:
    """A shell resolves to the file of the resolved haloes and the file of the synthetic haloes."""
    paths = tuple(tmp_path / name for name in NAMES)
    assert shell_locations(tmp_path, 487, 14) == paths
    assert shell_locations(str(tmp_path), "487", "14") == paths
    
    urls = tuple(f"{BASE_URL}{name}" for name in NAMES)
    assert shell_locations(BASE_URL, 487, 14) == urls
    assert shell_locations(BASE_URL.rstrip("/"), 487, 14) == urls


@pytest.mark.parametrize(
    "column, dataset",
    [
        ("gal_id", "gal_id"),
        ("ra", "ra_nfw"),
        ("dec", "dec_nfw"),
        ("lsst_i_unlensed", "unlensed_magnitudes/lsst_i"),
        ("lsst_i_bulge_unlensed", "unlensed_magnitudes/lsst_i_bulge"),
    ],
)
def test_source_name_translates_stored_names(column: str, dataset: str) -> None:
    """A stored column name maps to its dataset below the data group.

    Arguments
    ---------
    column : str
        Stored name of a plain column, a position, a magnitude or a component magnitude.
    dataset : str
        Expected path of the dataset below the data group.
    """
    assert source_name(column) == dataset


def test_local_files_return_the_stored_columns(local_shell: Path) -> None:
    """The reader returns the requested columns of each file under their stored names.

    Arguments
    ---------
    local_shell : pathlib.Path
        Directory containing the two fabricated HDF5 files.
    """
    columns = ["ra", "gal_id", "lsst_i_unlensed", "lsst_i_bulge_unlensed", "dec"]
    paths = shell_locations(local_shell, 487, PATCH)
    for path, (start, count) in zip(paths, ROWS, strict=True):
        with open_file(path) as file:
            assert file["data/ra_nfw"].id.get_create_plist().get_nfilters() == 0
            assert file["data/ra_nfw"].chunks is None
            catalogue = read_columns(file, columns)
        
        ids = np.arange(start, start + count)
        assert list(catalogue.columns) == columns
        np.testing.assert_array_equal(catalogue["gal_id"], ids)
        np.testing.assert_allclose(catalogue["ra"], 195.0 + ids / 100)
        np.testing.assert_allclose(catalogue["dec"], 78.0 + ids / 200)
        np.testing.assert_array_equal(catalogue["lsst_i_unlensed"], 20.0 + ids / 16)
        np.testing.assert_array_equal(
            catalogue["lsst_i_bulge_unlensed"],
            21.0 + ids / 16,
        )
        assert catalogue["lsst_i_unlensed"].dtype == np.float32


def test_file_info_reports_the_label_size_and_members(local_shell: Path) -> None:
    """The file summary gives the version label as text, the file size and the member count.

    Arguments
    ---------
    local_shell : pathlib.Path
        Directory containing the two fabricated HDF5 files.
    """
    for name in NAMES:
        path = local_shell / name
        with open_file(path) as file:
            assert file_info(file) == {
                "catalogue": CATALOGUE,
                "bytes": path.stat().st_size,
                "members": MEMBERS,
            }
    
    # A label stored as bytes is returned as text.
    path = local_shell / NAMES[1]
    with h5py.File(path, "r+") as file:
        file["metadata"].attrs["mock_version_name"] = np.bytes_("another_build")
    with open_file(path) as file:
        label = file_info(file)["catalogue"]
    assert type(label) is str and label == "another_build"


@pytest.mark.parametrize(
    "column, dataset",
    [
        ("missing_column", "/data/missing_column"),
        ("lsst_y_unlensed", "/data/unlensed_magnitudes/lsst_y"),
    ],
)
def test_missing_column_names_the_column(
    local_shell: Path,
    column: str,
    dataset: str,
) -> None:
    """The reader names the requested column that is absent and the dataset it looked for.

    Arguments
    ---------
    local_shell : pathlib.Path
        Directory containing the two fabricated HDF5 files.
    column : str
        Stored name of a plain column or a magnitude that the files lack.
    dataset : str
        Path in the file of the dataset that would hold the column.
    """
    for path in shell_locations(local_shell, 487, PATCH):
        with open_file(path) as file:
            with pytest.raises(KeyError, match=rf"{column!r} \({dataset}\)"):
                read_columns(file, ["gal_id", column])


@pytest.mark.parametrize("shape", [(63,), (65,), (64, 2)])
def test_unequal_or_nested_columns_are_rejected(
    local_shell: Path,
    shape: tuple[int, ...],
) -> None:
    """The reader rejects a dataset whose shape differs from one value per galaxy.

    Arguments
    ---------
    local_shell : pathlib.Path
        Directory containing the two fabricated HDF5 files.
    shape : tuple[int, ...]
        Shape of the added dataset, beside the 64 rows of the other columns.
    """
    path = local_shell / NAMES[0]
    with h5py.File(path, "r+") as file:
        file["data"].create_dataset("logmp_obs", data=np.ones(shape, dtype=np.float32))
    with open_file(path) as file:
        with pytest.raises(ValueError, match="Unequal or nested Diffsky columns"):
            read_columns(file, ["gal_id", "logmp_obs"])
        assert len(read_columns(file, ["gal_id", "ra"])) == 64


@pytest.mark.network
@live
def test_real_shell_487() -> None:
    """The two remote files of a shell expose the expected label, members, rows and patch."""
    budget = TransferBudget(limit=10_000_000)
    rows = {}
    for (kind, _, _), path in zip(
        KINDS,
        shell_locations(BASE_URL, 487, PATCH),
        strict=True,
    ):
        with open_file(path, budget=budget) as file:
            info = file_info(file)
            catalogue = read_columns(file, ["lc_patch", "ra", "dec"])
        
        assert info["catalogue"] == CATALOGUE
        assert info["members"] == 188
        assert info["bytes"] > 0
        assert catalogue["lc_patch"].eq(PATCH).all()
        rows[kind] = len(catalogue)
        
        # The positions are printed and not checked: their range in this build has not been measured.
        ra, dec = catalogue["ra"], catalogue["dec"]
        print(
            f"Step 487 {kind}: ra {ra.min():.4f} to {ra.max():.4f}, "
            f"dec {dec.min():.4f} to {dec.max():.4f}"
        )
    
    assert rows == {"cores": 67, "synth_cores": 140}
    print(f"Step 487: {CATALOGUE}, rows {rows}, 188 members per data group")


@pytest.mark.network
@live
def test_real_shell_300_transfers_only_requested_ranges() -> None:
    """Reading two remote columns of both files respects the transfer budget."""
    budget = TransferBudget(limit=30_000_000)
    rows = []
    for path in shell_locations(BASE_URL, 300, PATCH):
        with open_file(path, budget=budget) as file:
            catalogue = read_columns(file, ["lsst_i_unlensed", "redshift_true"])
        rows.append(len(catalogue))
    
    assert rows == [51_391, 270_350]
    assert 0 < budget.bytes_received < 30_000_000
    print(f"Step 300: {sum(rows):,} rows, {budget.bytes_received:,} payload bytes")
