"""Check exact validation statistics, null handling and Diffsky depth gates."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from manifoldcloud.catalogue.build import (
    catalogue_path,
    read_catalogue,
    write_catalogue,
)
from manifoldcloud.catalogue.validate import diffsky_depth, main, summarise_catalogue
from manifoldcloud.core.config import OUTPUTS, load
from manifoldcloud.core.provenance import verified_entry


@pytest.fixture
def catalogue_file(tmp_path: Path) -> Path:
    """Write six fabricated catalogue rows with a mix of finite and missing values.

    Returns
    -------
    Path
        Temporary HDF5 catalogue with two rows already marked as selected.
    """
    frame = pd.DataFrame(
        {
            "z_true": [0.09, 0.15, 0.15, 0.25, 0.25, np.nan],
            "mag_u": [28.0, 29.0, 31.0, np.inf, 28.0, 29.0],
            "mag_g": [26.0, 27.0, 28.0, 27.0, np.nan, 27.0],
            "mag_r": [25.0, 26.0, 25.0, 26.0, 26.0, 26.0],
            "mag_i": [23.75, 24.0, 24.1, 25.3, np.nan, -np.inf],
            "mag_z": [23.25, 23.5, 23.6, 24.8, 24.8, 24.8],
            "mag_y": [23.0, 23.0, 23.1, 24.3, 24.5, 24.5],
            "a_hl": [0.2, 0.4, 0.6, np.nan, 0.8, 0.8],
            "mag_i_obs": [23.5, 23.6, 23.8, 24.1, 23.9, 23.1],
            "mag_i_err": [0.1, 0.9, 0.17, 0.4, 0.2, 0.15],
            "snr": [20.0, 24.0, 10.0, 20.0, 20.0, 20.0],
            "resolution": [0.2, 0.6, 0.2, 0.2, 0.1, 0.2],
            "shape_noise": [0.13, 0.195, 0.1, 0.1, 0.19, 0.1],
        },
        dtype="float32",
    )
    path = catalogue_path(tmp_path, "flagship")
    write_catalogue(
        path,
        frame.assign(sample=[True, True, False, False, False, False]),
        {},
    )
    return path


def test_catalogue_summary_matches_counts_colours_and_sizes(
    catalogue_file: Path,
) -> None:
    """The summary matches expected binned counts, median colours and sizes.

    Arguments
    ---------
    catalogue_file : Path
        Fabricated HDF5 catalogue including missing measurements.
    """
    result = summarise_catalogue(catalogue_file, area_deg2=2, config=load())
    assert result["rows"] == 6
    assert result["totals"] == {"i_lt_24_1": 2, "i_lt_25_3": 3}
    assert result["number_counts"] == [
        {"mag_lo": 23.5, "count": 1, "per_deg2": 0.5},
        {"mag_lo": 24.0, "count": 2, "per_deg2": 1.0},
        {"mag_lo": 25.0, "count": 1, "per_deg2": 0.5},
    ]
    assert result["redshift_distribution"] == [
        {"z_lo": 0.0, "count": 1},
        {"z_lo": 0.1, "count": 1},
    ]
    assert result["colours"][0] == {
        "z_lo": 0.0,
        "u-g": 2.0,
        "g-r": 1.0,
        "r-i": 1.25,
        "i-z": 0.5,
        "z-y": 0.25,
    }
    redshift_middle = result["colours"][1]
    assert redshift_middle == pytest.approx(
        {
            "z_lo": 0.1,
            "u-g": 2.5,
            "g-r": 2.0,
            "r-i": 1.45,
            "i-z": 0.5,
            "z-y": 0.5,
        }
    )
    assert result["colours"][2]["z_lo"] == 0.2
    assert result["colours"][2]["u-g"] is None
    assert [row["mag_lo"] for row in result["sizes"]] == [23.5, 24.0]
    assert [row["median_a_hl"] for row in result["sizes"]] == pytest.approx([0.2, 0.5])


def test_catalogue_summary_reports_lensing_sample(catalogue_file: Path) -> None:
    """The summary reports cut counts, densities and selected-sample statistics.

    Arguments
    ---------
    catalogue_file : Path
        Fabricated HDF5 catalogue with two selected rows.
    """
    result = summarise_catalogue(catalogue_file, area_deg2=2, config=load())
    assert result["median_i_error"] == pytest.approx(0.17)
    assert result["selection_steps"] == {
        "mag_i_obs": 5,
        "z_true": 4,
        "snr": 3,
        "resolution": 2,
        "shape_noise": 2,
    }
    assert result["density"] == pytest.approx(2 / 7200)
    # Shape-noise values of one half and three quarters of 0.26 have weights 0.8 and 0.64.
    assert result["effective_density"] == pytest.approx(1.44 / 7200)
    sample = result["sample"]
    assert sample["rows"] == 2
    assert sample["redshift_distribution"] == [
        {"z_lo": 0.0, "count": 1},
        {"z_lo": 0.1, "count": 1},
    ]
    assert sample["medians"] == pytest.approx(
        {"z_true": 0.12, "snr": 22.0, "resolution": 0.4, "shape_noise": 0.1625}
    )
    assert set(sample["histograms"]) == {"snr", "resolution", "shape_noise"}


def test_catalogue_summary_allows_empty_catalogue(
    tmp_path: Path,
    catalogue_file: Path,
) -> None:
    """An empty catalogue gives empty distributions and zero densities.

    Arguments
    ---------
    catalogue_file : Path
        Fabricated catalogue used as the schema for the empty HDF5 file.
    """
    empty = tmp_path / "empty.hdf5"
    write_catalogue(empty, read_catalogue(catalogue_file).iloc[:0], {})
    config = load()
    result = summarise_catalogue(empty, area_deg2=1, config=config)
    assert result["rows"] == 0
    assert result["totals"] == {"i_lt_24_1": 0, "i_lt_25_3": 0}
    for key in ("number_counts", "redshift_distribution", "colours", "sizes"):
        assert result[key] == []
    assert result["median_i_error"] is None
    assert result["density"] == result["effective_density"] == 0.0
    assert result["sample"]["rows"] == 0
    assert result["sample"]["redshift_distribution"] == []
    assert result["sample"]["medians"] == dict.fromkeys(
        ("z_true", "snr", "resolution", "shape_noise")
    )
    with pytest.raises(ValueError, match="area"):
        summarise_catalogue(empty, area_deg2=0, config=config)


def test_main_writes_only_the_requested_catalogue_and_output_folder(
    tmp_path: Path,
    catalogue_file: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The CLI writes figures and a summary only for the requested catalogue and folder.

    Arguments
    ---------
    catalogue_file : Path
        Fabricated Flagship HDF5 catalogue read by the CLI.
    """
    monkeypatch.setenv("MPLCONFIGDIR", str(tmp_path / "matplotlib"))
    patterns = (
        "figures/data_validation",
        "figures/data_validation/*",
        "tables",
        "tables/*",
    )
    initial_outputs = {
        path: path.stat().st_mtime_ns
        for pattern in patterns
        for path in OUTPUTS.glob(pattern)
    }
    
    outputs = tmp_path / "outputs"
    data_root = catalogue_file.parent.parent
    main(["--data-root", str(data_root), "--catalogue", "flagship"], outputs=outputs)
    
    summary = outputs / "tables" / "data_validation_summary.json"
    assert list(json.loads(summary.read_text())["catalogues"]) == ["flagship"]
    assert verified_entry(summary.with_name("manifest.json"), summary)["row_count"] == 6
    figures_folder = outputs / "figures" / "data_validation"
    figures = sorted(figures_folder.glob("*.png"))
    assert {path.stem for path in figures} == {
        "number_counts",
        "redshift_distribution",
        "colours",
        "sizes",
        "sample_redshift_distribution",
        "sample_snr",
        "sample_resolution",
        "sample_shape_noise",
    }
    for figure in figures:
        assert figure.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
        assert verified_entry(
            figures_folder / "manifest.json", figure
        )["row_count"] == 6
    assert {
        path: path.stat().st_mtime_ns
        for pattern in patterns
        for path in OUTPUTS.glob(pattern)
    } == initial_outputs


def _depth_entry(
    mag_lo: float,
    floor: int,
    bright: int,
) -> dict[str, dict[str, dict[str, list[float] | int]]]:
    """Build the depth measurements for a fabricated shell manifest entry.

    Arguments
    ---------
    mag_lo : float
        Lower edge of the peak bin, in mag.
    floor : int
        Total number of rows at the halo mass floor.
    bright : int
        Number of floor-halo rows brighter than the depth check threshold.

    Returns
    -------
    dict[str, dict[str, dict[str, list[float] | int]]]
        Manifest entry containing the magnitude bin and floor-halo counts under details.depth.
    """
    return {
        "details": {
            "depth": {
                "mag_bin_peak": [mag_lo, mag_lo + 0.5],
                "floor_halo_rows": floor,
                "floor_halo_bright_rows": bright,
            }
        }
    }


def test_diffsky_depth_enforces_peak_and_percentage_point_tolerance() -> None:
    """Depth validation enforces the reference peak and percentage-point tolerance."""
    manifest = {
        "files": {
            "shell_442.parquet": _depth_entry(22.0, 100, 65),
            "shell_392.parquet": _depth_entry(24.5, 1000, 14),
            "shell_300.parquet": _depth_entry(26.5, 100, 0),
        }
    }
    matches = diffsky_depth(manifest)
    assert matches["passed"]
    assert [row["floor_halo_bright_percent"] for row in matches["rows"]] == [
        65.0,
        1.4,
        0.0,
    ]
    assert matches["rows"][0]["difference_percentage_points"] == 2.0
    
    manifest["files"]["shell_442.parquet"] = _depth_entry(22.0, 100, 66)
    manifest["files"]["shell_392.parquet"] = _depth_entry(24.0, 1000, 14)
    del manifest["files"]["shell_300.parquet"]
    different = diffsky_depth(manifest)
    assert not different["passed"]
    assert [(row["step"], row["status"]) for row in different["rows"]] == [
        (442, "failed"),
        (392, "failed"),
        (300, "missing"),
    ]
