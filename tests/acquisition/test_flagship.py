"""Verify Flagship SQL against the approved columns, footprint and cuts."""

import re
import sqlite3
import tomllib
from collections.abc import Iterable
from contextlib import closing
from math import log10, pi
from pathlib import Path
from types import SimpleNamespace

import pytest

from manifoldcloud.acquisition.fetch_flagship import AREA_TOLERANCE
from manifoldcloud.acquisition.flagship import (
    COUNT_CUTS,
    box_area_deg2,
    build_count_query,
    build_data_query,
    count_cuts,
    count_label,
)

ROOT = Path(__file__).resolve().parents[2]
TABLE = "euclid_fs2_mock_dr_v1_1_phz"
BOX = {
    "ra_min": 180.0,
    "ra_max": 210.0,
    "dec_min": 75.6385,
    "dec_max": 80.9313,
}
COLUMNS = [
    "galaxy_id",
    "halo_id",
    "kind",
    "random_index",
    "ra_gal",
    "dec_gal",
    "true_redshift_gal",
    "observed_redshift_gal",
    "lsst_u_el_model3_ext",
    "lsst_g_el_model3_ext",
    "lsst_r_el_model3_ext",
    "lsst_i_el_model3_ext",
    "lsst_z_el_model3_ext",
    "lsst_y_el_model3_ext",
    "dominant_shape",
    "bulge_fraction",
    "bulge_r50",
    "disk_r50",
    "bulge_axis_ratio",
    "disk_axis_ratio",
    "bulge_nsersic",
    "inclination_angle",
    "log_stellar_mass",
    "log_sfr",
    "color_kind",
    "euclid_nisp_h",
]


def _flux(magnitude: float) -> float:
    """Convert an AB magnitude to the flux density used by the query.

    Arguments
    ---------
    magnitude : float
        Input AB magnitude in mag.

    Returns
    -------
    float
        Flux density in erg s⁻¹ cm⁻² Hz⁻¹.
    """
    return 10 ** (-0.4 * (magnitude + 48.6))


def _connection(
    rows: Iterable[tuple[int, float, float, int, float]],
) -> sqlite3.Connection:
    """Populate an in-memory table for executing the generated SQL.

    Arguments
    ---------
    rows : collections.abc.Iterable[tuple[int, float, float, int, float]]
        Galaxy ID, right ascension and declination in degrees, object kind, and i-band flux density in erg s⁻¹ cm⁻² Hz⁻¹ for each row.

    Returns
    -------
    sqlite3.Connection
        Open connection. The caller closes it after running the query.
    """
    connection = sqlite3.connect(":memory:")
    connection.create_function("log10", 1, log10, deterministic=True)
    connection.execute(f"CREATE TABLE {TABLE} ({", ".join(COLUMNS)})")
    connection.executemany(
        f"INSERT INTO {TABLE} (galaxy_id, ra_gal, dec_gal, kind, lsst_i_el_model3_ext) "
        "VALUES (?, ?, ?, ?, ?)",
        rows,
    )
    return connection


def test_box_area_is_the_solid_angle_between_the_bounds() -> None:
    """The area of a box follows from its bounds, for a mapping and for a namespace."""
    whole_sky = {"ra_min": 0.0, "ra_max": 360.0, "dec_min": -90.0, "dec_max": 90.0}
    assert box_area_deg2(whole_sky) == pytest.approx(4 * pi * (180 / pi) ** 2)
    northern_cap = SimpleNamespace(ra_min=0.0, ra_max=360.0, dec_min=30.0, dec_max=90.0)
    assert box_area_deg2(northern_cap) == pytest.approx(pi * (180 / pi) ** 2)
    assert box_area_deg2(BOX) == pytest.approx(32.228892, abs=1e-6)


def test_default_boxes_cover_the_area_of_the_settings() -> None:
    """Both default boxes cover equal parts of the configured area."""
    with (ROOT / "config" / "default.toml").open("rb") as source:
        config = tomllib.load(source)
    assert config["diffsky"]["patches"] == [14, 13]
    boxes = config["flagship"]["boxes"]
    assert boxes["patch_14"] == BOX
    assert boxes["patch_13"] == {**BOX, "ra_min": 150.0, "ra_max": 180.0}
    areas = [box_area_deg2(box) for box in boxes.values()]
    area = config["diffsky"]["area_deg2"]
    assert areas == pytest.approx([area / 2, area / 2], abs=AREA_TOLERANCE)
    assert sum(areas) == pytest.approx(area, abs=AREA_TOLERANCE)


def test_box_data_query_selects_the_approved_columns() -> None:
    """The configured box query selects the approved columns in order."""
    with (ROOT / "config" / "default.toml").open("rb") as source:
        config = tomllib.load(source)
    flagship = config["flagship"]
    assert flagship["table"] == TABLE
    assert flagship["columns"] == COLUMNS
    data_query = build_data_query(
        flagship["table"],
        flagship["columns"],
        [flagship["boxes"]["patch_14"]],
        i_limit=config["cuts"]["preselection_i"],
    )
    selected = re.search(r"\bSELECT\s+(.*?)\s+FROM\b", data_query, re.I | re.S)[1]
    columns = [column.strip() for column in selected.split(",")]
    assert columns == COLUMNS
    assert len(columns) == 26
    assert not any(
        word in name.lower()
        for word in ("odonnell", "error", "mag_gal")
        for name in columns
    )


def test_data_query_filters_both_boxes_with_half_open_bounds() -> None:
    """The data query applies half-open box bounds and the galaxy and flux cuts."""
    second = SimpleNamespace(ra_min=210, ra_max=215, dec_min=23, dec_max=29)
    data_query = build_data_query(TABLE, COLUMNS, [BOX, second])
    rows = [
        (1, BOX["ra_min"], BOX["dec_min"], 0, _flux(24.0)),
        (2, BOX["ra_max"], 78, 0, _flux(24.0)),
        (3, 195, BOX["dec_max"], 0, _flux(24.0)),
        (4, 196, 78, 2, _flux(24.0)),
        (5, 196, 78, 1, _flux(26.6)),
        (6, 196, 78, 1, 0.0),
        (7, 209, 24, 1, _flux(25.0)),
        (8, 213, 24, 1, _flux(25.0)),
        (9, 213, 24, 2, _flux(25.0)),
        (10, 213, 29, 1, _flux(25.0)),
    ]
    with closing(_connection(rows)) as connection:
        result = connection.execute(data_query)
        assert [column[0] for column in result.description] == COLUMNS
        assert sorted(row[0] for row in result) == [1, 8]


def test_count_query_reports_all_and_galaxy_counts_at_every_cut() -> None:
    """The count query reports total and galaxy-only counts at each magnitude cut."""
    assert count_cuts(26.5) == COUNT_CUTS
    sql = build_count_query(TABLE, [BOX], 26.5)
    assert sql.count(" AS n_i") == 10
    assert count_label(26.45) == "n_i2645"
    
    # Execute the default count query against one galaxy and one other object per cut.
    magnitudes = (26.0, 25.4, 25.0, 24.3, 23.8)
    rows = [
        (2 * index + kind, 195, 78, kind, _flux(magnitude))
        for index, magnitude in enumerate(magnitudes)
        for kind in (0, 2)
    ]
    rows.extend(
        (
            (100, 195, 78, 1, 0.0),
            (101, 195, 78, 3, -1.0),
            (102, BOX["ra_max"], 78, 0, _flux(23.8)),
        )
    )
    with closing(_connection(rows)) as connection:
        result = connection.execute(sql)
        counts = dict(
            zip(
                (column[0] for column in result.description),
                result.fetchone(),
                strict=True,
            )
        )
    
    expected = {"n_all": 12, "n_kind_01": 6}
    for cut, galaxy_count in zip(
        (265, 255, 253, 245, 241),
        range(5, 0, -1),
        strict=True,
    ):
        expected[f"n_i{cut}"] = 2 * galaxy_count
        expected[f"n_i{cut}_kind_01"] = galaxy_count
    assert counts == expected
