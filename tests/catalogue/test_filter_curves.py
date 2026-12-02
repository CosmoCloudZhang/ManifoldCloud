"""Exercise comparison against installed Rubin curves with local HDF5 fixtures."""

from pathlib import Path

import h5py
import numpy as np
import pytest
from speclite.filters import load_filters

from manifoldcloud.catalogue.validate import compare_filter_curves


@pytest.fixture
def transmission_file(tmp_path: Path) -> Path:
    """Write all six installed Rubin filter curves with extra zero padding.

    Returns
    -------
    Path
        Temporary HDF5 file with wavelength and transmission datasets per band.
    """
    path = tmp_path / "transmission_curves.hdf5"
    with h5py.File(path, "w") as handle:
        for reference in load_filters("lsst2023-*"):
            band = reference.meta["band_name"]
            group = handle.create_group(f"lsst_{band}")
            before = reference.wavelength[0] - np.arange(198, 0, -1)
            after = reference.wavelength[-1] + np.arange(1, 511)
            group["wave"] = np.concatenate([before, reference.wavelength, after])
            group["transmission"] = np.pad(
                reference.response,
                (len(before), len(after)),
            )
    return path


def test_filter_curves_match_with_extra_zero_padding(transmission_file: Path) -> None:
    """Zero-padded copies match the reference throughput in all six bands.

    Arguments
    ---------
    transmission_file : Path
        Fabricated HDF5 file with the padded filter curves.
    """
    result = compare_filter_curves(transmission_file)
    assert set(result) == set("ugrizy")
    for match in result.values():
        assert match["samples"] == 8500
        assert match["match"] is True
        assert match["max_absolute_difference"] <= 1e-12


@pytest.mark.parametrize(
    "alteration",
    ["transmission", "shifted_grid", "truncated", "duplicate_wave"],
)
def test_filter_curve_changes_are_rejected(
    transmission_file: Path,
    alteration: str,
) -> None:
    """The curve comparison rejects changed throughput or wavelength samples.

    Arguments
    ---------
    transmission_file : Path
        Fabricated HDF5 file with the padded filter curves.
    alteration : str
        Change to make to the g-band data.
    """
    with h5py.File(transmission_file, "r+") as handle:
        group = handle["lsst_g"]
        if alteration == "transmission":
            values = group["transmission"]
            index = np.argmax(values[:])
            values[index] = values[index] - 0.001
        elif alteration == "shifted_grid":
            group["wave"][:] += 0.25
        elif alteration == "truncated":
            for name in ("wave", "transmission"):
                short = group[name][3500:]
                del group[name]
                group[name] = short
        else:
            group["wave"][100] = group["wave"][99]
    with pytest.raises(ValueError, match=r"\bg\b|lsst_g"):
        compare_filter_curves(transmission_file)
