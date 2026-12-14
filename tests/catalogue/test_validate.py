"""Check validation statistics, stage comparisons and command output."""

import json
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import h5py
import numpy as np
import pandas as pd
import pytest
from matplotlib.figure import Figure
from speclite.filters import load_filters

from manifoldcloud.acquisition.fetch_diffsky import diffsky_folder
from manifoldcloud.acquisition.flagship import build_data_query, flagship_box
from manifoldcloud.catalogue import validate
from manifoldcloud.catalogue.build import (
    catalogue_path,
    preparation_attributes,
    raw_checksums,
    read_catalogue,
    write_catalogue,
)
from manifoldcloud.catalogue.harmonise import raw_paths
from manifoldcloud.catalogue.selection import select
from manifoldcloud.catalogue.validate import (
    compare_stages,
    composition,
    diffsky_depth,
    plot_redshift_reference,
    reference_redshift_distribution,
    reference_summary,
    sensitivity,
    stage_tables,
    summarise_catalogue,
    weighted_sample,
)
from manifoldcloud.core.comparison import PHOTOMETRY, STRUCTURE
from manifoldcloud.core.config import load
from manifoldcloud.core.provenance import record_file, verified_entry

COMPARISON_KEYS = {"comparison", "composition", "sensitivity", "reference"}


@pytest.fixture
def catalogue_file(tmp_path: Path) -> Path:
    """Write six fabricated catalogue rows with a mix of finite and missing values.

    Returns
    -------
    Path
        Temporary HDF5 catalogue with two rows already marked as gold.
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
            # The fifth row sits on the configured limit, which the strict cut excludes.
            "resolution": [1.0, 3.0, 1.0, 1.0, load().selection.resolution_min, 1.0],
            "shape_noise": [0.13, 0.39, 0.1, 0.1, 0.19, 0.1],
        },
        dtype="float32",
    )
    path = catalogue_path(tmp_path, "flagship")
    write_catalogue(
        path,
        frame.assign(gold=[True, True, False, False, False, False]),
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


def test_catalogue_summary_reports_gold_and_shear_check(catalogue_file: Path) -> None:
    """The summary reports gold statistics and separately counts the shear check.

    Arguments
    ---------
    catalogue_file : Path
        Fabricated HDF5 catalogue with one gold row on each side of the shear-noise limit.
    """
    result = summarise_catalogue(catalogue_file, area_deg2=2, config=load())
    assert result["median_i_error"] == pytest.approx(0.17)
    assert result["selection_steps"] == {
        "mag_i_obs": 5,
        "z_true": 4,
        "snr": 3,
        "resolution": 2,
    }
    assert result["density"] == pytest.approx(2 / 7200)
    # The gold row with shape noise of half of 0.26 has a shear weight of 0.8.
    assert "effective_density" not in result
    assert result["shear"] == pytest.approx(
        {"rows": 1, "density": 1 / 7200, "effective_density": 0.8 / 7200}
    )
    gold = result["gold"]
    assert gold["rows"] == 2
    assert gold["redshift_distribution"] == [
        {"z_lo": 0.0, "count": 1},
        {"z_lo": 0.1, "count": 1},
    ]
    assert gold["medians"] == pytest.approx(
        {"z_true": 0.12, "snr": 22.0, "resolution": 2.0, "shape_noise": 0.26}
    )
    assert set(gold["histograms"]) == {"snr", "resolution", "shape_noise"}
    histogram = gold["histograms"]["shape_noise"]
    assert histogram["edges"][-1] > 0.26
    assert sum(histogram["counts"]) == 2


def test_catalogue_summary_refuses_a_stored_gold_flag_of_other_cuts(
    tmp_path: Path,
    catalogue_file: Path,
) -> None:
    """The summary refuses a file whose stored gold flag differs from the cuts of the present settings in any row.

    Arguments
    ---------
    catalogue_file : Path
        Fabricated HDF5 catalogue whose gold flags follow the default cuts.
    """
    config = load()
    summarise_catalogue(catalogue_file, area_deg2=2, config=config)
    table = read_catalogue(catalogue_file)
    
    # Flip the stored flag of the third row, which fails the signal-to-noise cut.
    table.loc[2, "gold"] = True
    flipped = tmp_path / "flipped.hdf5"
    write_catalogue(flipped, table, {})
    with pytest.raises(ValueError) as error:
        summarise_catalogue(flipped, area_deg2=2, config=config)
    assert str(error.value) == (
        "The stored gold flag differs from the cuts of the present settings in 1 rows: "
        f"{flipped}. Run python scripts/catalogue/build.py."
    )
    
    # The untouched file is refused once the settings ask for a larger size ratio.
    config.selection.resolution_min = 3.0
    with pytest.raises(ValueError, match="present settings in 2 rows"):
        summarise_catalogue(catalogue_file, area_deg2=2, config=config)


def test_median_error_window_follows_the_faint_limit(
    tmp_path: Path,
    catalogue_file: Path,
) -> None:
    """Under a faint limit of 23.0 the median error is that of the rows strictly between 22.9 and 23.1.

    Arguments
    ---------
    catalogue_file : Path
        Fabricated HDF5 catalogue used as the schema for the rows around the limit.
    """
    config = load()
    config.cuts.year1_i = 23.0
    table = read_catalogue(catalogue_file).assign(
        mag_i=np.array([22.9, 22.95, 23.05, 23.1, 23.0, 24.1], dtype=np.float32),
        mag_i_err=np.array([0.9, 0.1, 0.3, 0.9, 0.2, 0.9], dtype=np.float32),
    )
    
    # The stored gold flag must be the one of the same faint limit.
    path = tmp_path / "limit_23.hdf5"
    write_catalogue(path, select(table.drop(columns="gold"), config), {})
    result = summarise_catalogue(path, area_deg2=2, config=config)
    assert result["median_i_error"] == pytest.approx(0.2)
    assert result["totals"]["i_lt_23_0"] == 2
    
    # At the default limit the window is 24.0 to 24.2, which holds the last row alone.
    config = load()
    write_catalogue(path, select(table.drop(columns="gold"), config), {})
    result = summarise_catalogue(path, area_deg2=2, config=config)
    assert result["median_i_error"] == pytest.approx(0.9)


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
    assert result["density"] == 0.0
    assert result["shear"] == {"rows": 0, "density": 0.0, "effective_density": 0.0}
    assert result["gold"]["rows"] == 0
    assert result["gold"]["redshift_distribution"] == []
    assert result["gold"]["medians"] == dict.fromkeys(
        ("z_true", "snr", "resolution", "shape_noise")
    )
    with pytest.raises(ValueError, match="area"):
        summarise_catalogue(empty, area_deg2=0, config=config)


@pytest.fixture
def comparison_files(tmp_path: Path) -> dict[str, Path]:
    """Write two small catalogues with different stage memberships.

    Returns
    -------
    dict[str, Path]
        Combined catalogue paths keyed by catalogue name.
    """
    paths = {}
    rows = {
        "flagship": {
            "z_true": [0.25, 0.5, 0.6, 1.25, 0.75, 3.0],
            "observed_i": [21, 25, 23, 23, 16, 21],
            "resolution": [1.5, 0.2, 0.75, 0.3, 1.5, 1.5],
            "is_central": [True, False, False, True, False, True],
            "is_synthetic": [False, False, False, False, False, False],
            "p_merge": [np.nan] * 6,
            "gold": [True, False, True, False, False, False],
            "shape_noise": [0.13, 0.13, 0.39, 0.13, 0.13, 0.13],
        },
        "diffsky": {
            "z_true": [0.5, 0.75, 1.0, 1.25, 0.25, 3.0],
            "observed_i": [22, 23, 25, 23, 16, 22],
            "resolution": [0.75, 1.5, 0.75, 0.3, 1.5, 1.5],
            "is_central": [True, False, True, True, False, True],
            "is_synthetic": [True, False, True, False, False, False],
            "p_merge": [0.0, 0.125, 0.0, 0.5, 0.75, 0.0],
            "gold": [True, True, False, False, False, False],
            "shape_noise": [0.13] * 6,
        },
    }
    original_i = np.array([21, 22, 25, 25, 16, 22], dtype=np.float32)
    major = np.array([0.25, 0.5, 0.75, 1.0, 0.5, 1.0], dtype=np.float32)
    offsets = (2.0, 1.0, 0.5, 0.0, -0.25, -0.5)
    for catalogue, columns in rows.items():
        frame = pd.DataFrame(columns)
        observed_i = frame.pop("observed_i").to_numpy(dtype=np.float32)
        for band, offset in zip("ugrizy", offsets, strict=True):
            frame[f"mag_{band}"] = original_i + offset
            frame[f"mag_{band}_obs"] = observed_i + offset
        frame = frame.assign(
            patch=np.array([13, 13, 14, 14, 14, 14], dtype=np.int16),
            a_hl=major,
            b_hl=major / 2,
            mag_i_err=0.1,
            snr=20.0,
        )
        path = catalogue_path(tmp_path, catalogue)
        write_catalogue(path, frame, {})
        paths[catalogue] = path
    return paths


@pytest.fixture
def comparison_config() -> SimpleNamespace:
    """Use a two-square-degree area and the limit behind the stored gold flags."""
    config = load()
    config.diffsky.area_deg2 = 2.0
    config.selection.resolution_min = 0.5
    return config


def test_stage_tables_apply_stage_cuts_and_include_structure(
    tmp_path: Path,
    comparison_files: dict[str, Path],
    comparison_config: SimpleNamespace,
) -> None:
    """Each stage uses its matching magnitude columns, cuts and gold flag, and a request for some stages reads their columns alone.

    Arguments
    ---------
    comparison_files : dict[str, Path]
        Two fabricated combined catalogue paths.
    comparison_config : SimpleNamespace
        Settings for the magnitude and redshift cuts.
    """
    stages = stage_tables(comparison_files, comparison_config)
    memberships = {
        "original": (([0.25, 0.5], [21, 22]), ([0.5, 0.75], [21, 22])),
        "observed": (
            ([0.25, 0.6, 1.25], [21, 23, 23]),
            ([0.5, 0.75, 1.25], [22, 23, 23]),
        ),
        "gold": (([0.25, 0.6], [21, 23]), ([0.5, 0.75], [22, 23])),
    }
    assert set(stages) == set(memberships)
    for stage, expected in memberships.items():
        catalogues = zip(comparison_files, expected, strict=True)
        for catalogue, (redshift, magnitude) in catalogues:
            table = stages[stage][catalogue]
            assert tuple(table.columns) == (*PHOTOMETRY, *STRUCTURE)
            assert table["z_true"].tolist() == pytest.approx(redshift)
            assert table["i"].tolist() == magnitude
            assert (table["u-g"] == 1.0).all()
            assert (table["axis_ratio"] == 0.5).all()
    
    # The given stages come in the given order, with the tables of the full request.
    chosen = stage_tables(comparison_files, comparison_config, ("gold", "observed"))
    assert list(chosen) == ["gold", "observed"]
    for stage, tables in chosen.items():
        for catalogue, table in tables.items():
            pd.testing.assert_frame_equal(table, stages[stage][catalogue])
    
    # The observed stage needs neither the original magnitudes nor the gold flag.
    original = [f"mag_{band}" for band in "ugrizy"]
    table = read_catalogue(comparison_files["diffsky"])
    table = table.drop(columns=["gold", *original])
    path = tmp_path / "observed_columns.hdf5"
    write_catalogue(path, table, {})
    observed = stage_tables({"diffsky": path}, comparison_config, ("observed",))
    pd.testing.assert_frame_equal(
        observed["observed"]["diffsky"], stages["observed"]["diffsky"]
    )
    with pytest.raises(KeyError):
        stage_tables({"diffsky": path}, comparison_config, ("original",))


def test_compare_stages_reports_counts_means_and_worked_distance(
    comparison_files: dict[str, Path],
    comparison_config: SimpleNamespace,
) -> None:
    """The stage summary records density and the half-unit redshift distance.

    Arguments
    ---------
    comparison_files : dict[str, Path]
        Two fabricated combined catalogue paths.
    comparison_config : SimpleNamespace
        Settings with a two-square-degree comparison area.
    """
    stages = stage_tables(comparison_files, comparison_config)
    summary = compare_stages(stages, comparison_config)
    assert set(summary) == {"original", "observed", "gold"}
    for stage, counts in summary.items():
        rows = 3 if stage == "observed" else 2
        for record in counts["catalogues"].values():
            assert record["rows"] == rows
            assert record["density"] == pytest.approx(rows / 7200)
    original = summary["original"]
    assert original["catalogues"]["flagship"]["mean_redshift"] == 0.375
    assert original["catalogues"]["diffsky"]["mean_redshift"] == 0.625
    # At z=0.25 the first empirical CDF is 1/2 and the second is 0.
    assert original["mismatch"]["z_true"] == {
        "flagship_median": 0.375,
        "diffsky_median": 0.625,
        "median_difference": -0.25,
        "ks_distance": 0.5,
    }
    json.dumps(summary, allow_nan=False)


def test_distance_figure_draws_the_distances_of_the_summary(
    comparison_files: dict[str, Path],
    comparison_config: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The distances are measured once for each stage, and the bars of the figure have the heights that the summary records, with no height for a missing distance.

    Arguments
    ---------
    comparison_files : dict[str, Path]
        Two fabricated combined catalogue paths.
    comparison_config : SimpleNamespace
        Settings with a two-square-degree comparison area.
    """
    measured = []
    measure = validate.mismatch
    monkeypatch.setattr(
        validate, "mismatch", lambda tables: measured.append(1) or measure(tables)
    )
    monkeypatch.setattr(validate, "plot_numbers", lambda *arguments: Figure())
    monkeypatch.setattr(validate, "plot_corner", lambda *arguments: Figure())
    stages = stage_tables(comparison_files, comparison_config)
    comparison = compare_stages(stages, comparison_config)
    comparison["gold"]["mismatch"]["g-r"]["ks_distance"] = None
    figures = validate.plot_comparison(stages, comparison_config, comparison)
    assert len(measured) == 3
    
    # The bars come stage by stage, in the order of the quantities of the summary.
    axis, = figures["mismatch"].axes
    heights = np.reshape([bar.get_height() for bar in axis.patches], (3, 9))
    for drawn, stage in zip(heights, ("original", "observed", "gold"), strict=True):
        recorded = [
            values["ks_distance"] for values in comparison[stage]["mismatch"].values()
        ]
        np.testing.assert_array_equal(drawn, np.array(recorded, dtype=np.float64))
    assert np.isnan(heights[2, 3]) and np.isfinite(np.delete(heights, 21)).all()


def test_composition_counts_row_types_in_each_stage(
    comparison_files: dict[str, Path],
    comparison_config: SimpleNamespace,
) -> None:
    """Composition counts centrals, satellites and synthetic galaxies by stage.

    Arguments
    ---------
    comparison_files : dict[str, Path]
        Two fabricated combined catalogue paths.
    comparison_config : SimpleNamespace
        Settings for the magnitude and redshift cuts.
    """
    result = composition(comparison_files, comparison_config)
    stages = ("all", "original", "observed", "gold")
    keys = ("centrals", "satellites", "synthetic", "max_p_merge")
    expected = {
        "flagship": (
            (3, 3, 0, None),
            (1, 1, 0, None),
            (2, 1, 0, None),
            (1, 1, 0, None),
        ),
        "diffsky": (
            (4, 2, 2, 0.75),
            (1, 1, 1, 0.125),
            (2, 1, 1, 0.5),
            (1, 1, 1, 0.125),
        ),
    }
    assert result == {
        name: {
            stage: dict(zip(keys, values, strict=True))
            for stage, values in zip(stages, counts, strict=True)
        }
        for name, counts in expected.items()
    }


def test_sensitivity_changes_resolution_without_mutating_inputs(
    comparison_files: dict[str, Path],
    comparison_config: SimpleNamespace,
) -> None:
    """A stricter resolution limit keeps fewer rows without changing either file.

    Arguments
    ---------
    comparison_files : dict[str, Path]
        Two fabricated combined catalogue paths.
    comparison_config : SimpleNamespace
        Settings for the gold cuts and the comparison area.
    """
    before = {name: path.read_bytes() for name, path in comparison_files.items()}
    original_limits = vars(comparison_config.selection).copy()
    result = sensitivity(comparison_files, comparison_config)
    limits = result["limits"]
    for name in comparison_files:
        counts = [limits[limit][name]["rows"] for limit in ("0.1", "0.5", "1.0")]
        assert counts == [3, 2, 1]
    assert result["diffsky_without_synthetic"] == pytest.approx(
        {
            "rows": 1,
            "density": 1 / 7200,
            "mean_redshift": 0.75,
            "median_redshift": 0.75,
        }
    )
    after = {name: path.read_bytes() for name, path in comparison_files.items()}
    assert after == before
    assert vars(comparison_config.selection) == original_limits


def test_reference_redshift_distribution_integrates_to_ten() -> None:
    """The Rubin Year 1 reference integrates to ten per square arcminute."""
    redshift = np.linspace(0.0, 3.0, 20_001)
    density = reference_redshift_distribution(redshift)
    assert np.trapezoid(density, redshift) == pytest.approx(10.0, rel=1e-6)


def test_reference_rejects_negative_redshift_before_integration() -> None:
    """Direct use of the reference curve cannot bypass its physical domain."""
    with pytest.raises(ValueError, match="nonnegative z_min"):
        reference_redshift_distribution([0.1, 0.3], z_min=-0.1)


def test_one_weighted_sample_serves_the_reference_summary_and_figure(
    comparison_files: dict[str, Path],
    comparison_config: SimpleNamespace,
) -> None:
    """The gold rows below the shear-noise limit are read once with their weights, and the summary and the figure take them.

    Arguments
    ---------
    comparison_files : dict[str, Path]
        Two fabricated combined catalogue paths.
    comparison_config : SimpleNamespace
        Settings with a two-square-degree comparison area.
    """
    samples = {
        name: weighted_sample(path, comparison_config)
        for name, path in comparison_files.items()
    }
    
    # The second gold row of Flagship 2 lies above the limit, and a shape noise of half of 0.26 gives a weight of 0.8.
    redshift, weights = samples["flagship"]
    assert redshift.tolist() == [0.25]
    assert weights.tolist() == pytest.approx([0.8])
    redshift, weights = samples["diffsky"]
    assert redshift.tolist() == [0.5, 0.75]
    assert weights.tolist() == pytest.approx([0.8, 0.8])
    summary = reference_summary(samples, comparison_config)
    assert summary["n_eff"] == 10.0
    assert summary["catalogues"]["flagship"] == pytest.approx({
        "effective_density": 0.8 / 7200,
        "mean_redshift": 0.25,
        "median_redshift": 0.25,
    })
    assert summary["catalogues"]["diffsky"] == pytest.approx({
        "effective_density": 1.6 / 7200,
        "mean_redshift": 0.625,
        "median_redshift": 0.5,
    })
    figure = plot_redshift_reference(samples, comparison_config)
    axis, = figure.axes
    assert len(axis.patches) == 2
    assert [line.get_label() for line in axis.lines] == ["Rubin Year 1"]


@pytest.fixture
def validation_config(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Use the reverse patch order to exercise the CLI's settings order, and the limit behind the stored gold flags."""
    config = load()
    config.diffsky.patches = [13, 14]
    config.selection.resolution_min = 0.5
    monkeypatch.setattr(validate, "load", lambda: config)
    return config


@pytest.fixture
def validation_root(
    comparison_files: dict[str, Path],
    validation_config: SimpleNamespace,
) -> Path:
    """Add raw manifests with depth evidence and the filter curves of every patch.

    Arguments
    ---------
    comparison_files : dict[str, Path]
        Two fabricated combined catalogue paths.
    validation_config : SimpleNamespace
        Settings for the local validation CLI.

    Returns
    -------
    Path
        Temporary data root accepted by the validation command.
    """
    root = comparison_files["diffsky"].parent.parent
    config = validation_config
    
    # Give each configured raw file a recorded digest without creating the file.
    raw_records = {}
    for name in comparison_files:
        for raw in raw_paths(name, root, config):
            entries = raw_records.setdefault(raw.parent, {})
            digest = sha256(raw.relative_to(root).as_posix().encode()).hexdigest()
            entries[raw.name] = {"sha256": digest}
    measurements = ((13, 22.0, 721, 31), (14, 22.5, 712, 29))
    for patch, peak, bright_442, bright_392 in measurements:
        source = diffsky_folder(root, config, patch)
        entries = raw_records[source]
        entries["shell_442.parquet"].update(_depth_entry(peak, 1000, bright_442))
        entries["shell_392.parquet"].update(_depth_entry(24.5, 1000, bright_392))
        entries["shell_300.parquet"].update(_depth_entry(26.5, 1000, 1))
        for entry in entries.values():
            entry.setdefault("details", {}).update(
                catalogue=config.diffsky.catalogue,
                patch=patch,
                preselection_i=config.cuts.preselection_i,
                columns=list(config.diffsky.columns),
            )
    for folder, entries in raw_records.items():
        folder.mkdir(parents=True)
        manifest = folder / "manifest.json"
        if "flagship.parquet" in entries:
            patch = int(folder.name.removeprefix("patch_"))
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
            entries["query.sql"] = record_file(
                manifest, query, source="fixture", command="test", row_count=None
            )
            entries["flagship.parquet"]["utc_time"] = entries["query.sql"]["utc_time"]
        manifest.write_text(json.dumps({"files": entries}), encoding="utf-8")
    
    # Record each combined file as built from the present raw files with the present settings.
    for name, path in comparison_files.items():
        attributes = {**preparation_attributes(name, config), "rows": 6}
        write_catalogue(path, read_catalogue(path), attributes)
        record_file(
            path.with_name("manifest.json"),
            path,
            source=raw_paths(name, root, config),
            command="test",
            row_count=6,
            details={
                **attributes,
                "raw_sha256": raw_checksums(name, root, config),
            },
        )
    
    # Every patch supplies its own curves for the default comparison.
    name = f"diffsky_{config.diffsky.catalogue}_transmission_curves.hdf5"
    for patch in config.diffsky.patches:
        with h5py.File(diffsky_folder(root, config, patch) / name, "w") as handle:
            for reference in load_filters("lsst2023-*"):
                band = reference.meta["band_name"]
                group = handle.create_group(f"lsst_{band}")
                group["wave"] = reference.wavelength
                group["transmission"] = reference.response
    return root


@pytest.fixture
def empty_figures(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stand in for the figures of the command with two empty ones, for the tests that do not look at them."""
    monkeypatch.setattr(
        validate, "plot_comparison", lambda *arguments: {"mismatch": Figure()}
    )
    monkeypatch.setattr(
        validate, "plot_redshift_reference", lambda *arguments: Figure()
    )


@pytest.mark.usefixtures("empty_figures")
def test_main_writes_to_the_outputs_option(
    tmp_path: Path,
    validation_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The outputs option sends a trial validation's summary and figures to the chosen folder and leaves the default folder alone.

    Arguments
    ---------
    validation_root : Path
        Root containing the fabricated catalogues and Diffsky fixtures.
    """
    default_outputs = tmp_path / "default_outputs"
    default_report = default_outputs / "tables" / "data_validation_summary.json"
    default_report.parent.mkdir(parents=True)
    default_report.write_text("existing output\n", encoding="utf-8")
    monkeypatch.setattr(validate, "OUTPUTS", default_outputs)
    initial_outputs = {
        path: path.stat().st_mtime_ns for path in default_outputs.rglob("*")
    }
    outputs = tmp_path / "trial_outputs"
    validate.main(["--data-root", str(validation_root), "--outputs", str(outputs)])
    summary = outputs / "tables" / "data_validation_summary.json"
    result = json.loads(summary.read_text(encoding="utf-8"))
    assert set(result["catalogues"]) == {"flagship", "diffsky"}
    assert COMPARISON_KEYS <= set(result)
    assert (outputs / "figures" / "data_validation" / "mismatch.pdf").is_file()
    assert {
        path: path.stat().st_mtime_ns for path in default_outputs.rglob("*")
    } == initial_outputs


def test_main_requires_an_output_folder_for_a_different_data_root(
    tmp_path: Path,
    validation_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The command requires an output folder when data come from a different root.

    Arguments
    ---------
    validation_root : Path
        Root containing the fabricated catalogues and Diffsky fixtures.
    """
    default_outputs = tmp_path / "default_outputs"
    monkeypatch.setattr(validate, "OUTPUTS", default_outputs)
    with pytest.raises(SystemExit) as failure:
        validate.main(["--data-root", str(validation_root)])
    assert failure.value.code == 2
    assert "--outputs must name the folder" in capsys.readouterr().err
    assert not default_outputs.exists()


def test_main_uses_default_outputs_for_the_configured_data_root(
    tmp_path: Path,
    validation_root: Path,
    validation_config: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A validation on the data root of the settings writes to the default output folder.

    Arguments
    ---------
    validation_root : Path
        Root containing the fabricated catalogues and Diffsky fixtures.
    validation_config : SimpleNamespace
        Settings for the local validation CLI.
    """
    default_outputs = tmp_path / "default_outputs"
    monkeypatch.setattr(validate, "OUTPUTS", default_outputs)
    monkeypatch.delenv("MANIFOLDCLOUD_DATA_ROOT", raising=False)
    validation_config.data_root = str(validation_root)
    validate.main([])
    summary = default_outputs / "tables" / "data_validation_summary.json"
    assert COMPARISON_KEYS <= json.loads(summary.read_bytes()).keys()


def test_main_writes_ten_pdfs_and_the_comparison_summary(
    tmp_path: Path,
    validation_root: Path,
    validation_config: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The two-catalogue CLI writes ten verified PDFs and all comparison keys.

    Arguments
    ---------
    validation_root : Path
        Root containing the fabricated catalogues and Diffsky fixtures.
    validation_config : SimpleNamespace
        Settings for the two patch areas and the validation CLI.
    """
    monkeypatch.setenv("MPLCONFIGDIR", str(tmp_path / "matplotlib"))
    outputs = tmp_path / "outputs"
    validate.main(["--data-root", str(validation_root), "--outputs", str(outputs)])
    
    summary = outputs / "tables" / "data_validation_summary.json"
    result = json.loads(summary.read_text(encoding="utf-8"))
    assert set(result["catalogues"]) == {"flagship", "diffsky"}
    assert COMPARISON_KEYS <= set(result)
    assert result["diffsky_depth"]["passed"]
    assert [
        (row["patch"], row["step"], row["status"])
        for row in result["diffsky_depth"]["rows"]
    ] == [
        (patch, step, "passed")
        for patch in (13, 14)
        for step in (442, 392, 300)
    ]
    
    # Both patches contribute to each catalogue's counts and the area of each density.
    area_deg2 = validation_config.diffsky.area_deg2
    area_arcmin2 = area_deg2 * 3600
    shear_rows = {"flagship": 1, "diffsky": 2}
    for name, catalogue in result["catalogues"].items():
        count = shear_rows[name]
        assert catalogue["density"] == pytest.approx(2 / area_arcmin2)
        assert catalogue["shear"] == pytest.approx({
            "rows": count,
            "density": count / area_arcmin2,
            "effective_density": 0.8 * count / area_arcmin2,
        })
        for row in catalogue["number_counts"]:
            assert row["per_deg2"] == pytest.approx(row["count"] / area_deg2)
    for stage in result["comparison"].values():
        for data in stage["catalogues"].values():
            assert data["density"] == pytest.approx(data["rows"] / area_arcmin2)
    for limit in result["sensitivity"]["limits"].values():
        for data in limit.values():
            assert data["density"] == pytest.approx(data["rows"] / area_arcmin2)
            assert set(data) == {"rows", "density", "mean_redshift", "median_redshift"}
    non_synthetic = result["sensitivity"]["diffsky_without_synthetic"]
    assert non_synthetic["density"] == pytest.approx(1 / area_arcmin2)
    for name, data in result["reference"]["catalogues"].items():
        assert data["effective_density"] == pytest.approx(
            0.8 * shear_rows[name] / area_arcmin2
        )
    assert result["reference"]["catalogues"]["flagship"]["mean_redshift"] == 0.25
    
    # Each patch uses half the footprint area even when their row counts differ.
    patch_area = area_arcmin2 / 2
    expected_patches = {
        "flagship": {"13": (1, 0.25, 1), "14": (1, 0.6, 0)},
        "diffsky": {"13": (2, 0.625, 0), "14": (0, None, 0)},
    }
    assert set(result["patches"]) == set(expected_patches)
    for name, expected in expected_patches.items():
        patches = result["patches"][name]
        assert set(patches) == set(expected)
        for patch, (gold_rows, mean_redshift, below) in expected.items():
            assert patches[patch] == pytest.approx({
                "rows": 2 if patch == "13" else 4,
                "gold_rows": gold_rows,
                "gold_density": gold_rows / patch_area,
                "gold_mean_redshift": mean_redshift,
                "gold_rows_below_0_3": below,
            })
    
    # The report records both depth manifests and the curves of both patches.
    entry = verified_entry(summary.with_name("manifest.json"), summary)
    assert entry is not None
    sources = [(summary.parent / path).resolve() for path in entry["source"]]
    hashes = {path.stem: sha256(path.read_bytes()).hexdigest() for path in sources[:2]}
    assert entry["details"]["catalogue_sha256"] == hashes
    assert entry["package_versions"]["scipy"]
    first = diffsky_folder(validation_root, validation_config, 13)
    second = diffsky_folder(validation_root, validation_config, 14)
    release = validation_config.diffsky.catalogue
    curve_name = f"diffsky_{release}_transmission_curves.hdf5"
    assert sources[-4:] == [
        first / "manifest.json",
        second / "manifest.json",
        first / curve_name,
        second / curve_name,
    ]
    
    # The CLI publishes ten verified figures, including the gold stage.
    figures_folder = outputs / "figures" / "data_validation"
    figures = sorted(figures_folder.glob("*.pdf"))
    assert {path.stem for path in figures} == {
        "original_numbers",
        "original_corner",
        "original_structure",
        "observed_numbers",
        "observed_corner",
        "gold_numbers",
        "gold_corner",
        "gold_structure",
        "mismatch",
        "gold_shear_reference",
    }
    for figure in figures:
        with figure.open("rb") as stream:
            assert stream.read(4) == b"%PDF"
        entry = verified_entry(figures_folder / "manifest.json", figure)
        assert entry is not None
        assert entry["row_count"] == 12
        assert entry["details"]["catalogue_sha256"] == hashes


@pytest.mark.usefixtures("empty_figures")
def test_main_reports_a_failed_depth_shell(
    tmp_path: Path,
    validation_root: Path,
    validation_config: SimpleNamespace,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failed shell prints the depth evidence of every patch and leaves no summary, and with the passing evidence the same command writes it.

    Arguments
    ---------
    validation_root : Path
        Root containing the fabricated catalogues and Diffsky fixtures.
    validation_config : SimpleNamespace
        Settings for the local validation CLI.
    """
    config = validation_config
    manifest = diffsky_folder(validation_root, config, 14) / "manifest.json"
    passing = manifest.read_text(encoding="utf-8")
    records = json.loads(passing)
    records["files"]["shell_392.parquet"]["details"].update(
        _depth_entry(24.0, 1000, 29)["details"]
    )
    manifest.write_text(json.dumps(records), encoding="utf-8")
    
    # Print the evidence for both patches when the command reports a failure.
    outputs = tmp_path / "outputs"
    argv = ["--data-root", str(validation_root), "--outputs", str(outputs)]
    with pytest.raises(SystemExit) as failure:
        validate.main(argv)
    assert failure.value.code == 1
    messages = capsys.readouterr()
    assert "Diffsky depth evidence did not meet the reference checks" in messages.err
    lines = [
        line for line in messages.out.splitlines() if line.startswith("Diffsky depth:")
    ]
    assert len(lines) == 6
    assert all("'status': 'passed'" in line for line in lines[:3])
    assert "'patch': 14, 'step': 392, 'status': 'failed'" in lines[4]
    summary = outputs / "tables" / "data_validation_summary.json"
    assert not summary.exists()
    assert not [path for path in outputs.rglob("*") if path.is_file()]
    
    # With the passing evidence the same command writes the summary and records the curves of both patches.
    manifest.write_text(passing, encoding="utf-8")
    validate.main(argv)
    result = json.loads(summary.read_text(encoding="utf-8"))
    assert result["diffsky_depth"]["passed"]
    assert all(band["match"] for band in result["diffsky_filter_curves"].values())
    entry = verified_entry(summary.with_name("manifest.json"), summary)
    assert entry is not None
    name = f"diffsky_{config.diffsky.catalogue}_transmission_curves.hdf5"
    assert [(summary.parent / path).resolve() for path in entry["source"][-2:]] == [
        diffsky_folder(validation_root, config, patch) / name
        for patch in config.diffsky.patches
    ]


def test_main_rejects_an_unmeasured_build(
    tmp_path: Path,
    validation_config: SimpleNamespace,
    request: pytest.FixtureRequest,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An unmeasured release cannot reuse the reference even with matching peaks."""
    validation_config.diffsky.catalogue = "another_build"
    validation_root = request.getfixturevalue("validation_root")
    outputs = tmp_path / "outputs"
    with pytest.raises(SystemExit) as failure:
        validate.main(["--data-root", str(validation_root), "--outputs", str(outputs)])
    assert failure.value.code == 1
    assert "diffsky.catalogue" in capsys.readouterr().err
    assert not outputs.exists()


def test_main_compares_the_curves_of_every_patch(
    tmp_path: Path,
    validation_root: Path,
    validation_config: SimpleNamespace,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Curves of the second patch that differ from the reference fail the validation, and so do curves that are missing.

    Arguments
    ---------
    validation_root : Path
        Root containing the fabricated catalogues and Diffsky fixtures.
    validation_config : SimpleNamespace
        Settings for the local validation CLI, with patch 13 before patch 14.
    """
    config = validation_config
    name = f"diffsky_{config.diffsky.catalogue}_transmission_curves.hdf5"
    second = diffsky_folder(validation_root, config, config.diffsky.patches[1]) / name
    with h5py.File(second, "r+") as handle:
        handle["lsst_r/transmission"][100] += 0.01
    outputs = tmp_path / "outputs"
    with pytest.raises(SystemExit) as failure:
        validate.main(["--data-root", str(validation_root), "--outputs", str(outputs)])
    assert failure.value.code == 1
    assert "Diffsky r filter differs from lsst2023" in capsys.readouterr().err
    assert not [path for path in outputs.rglob("*") if path.is_file()]
    
    # Without the curves of the second patch the comparison fails as well.
    second.unlink()
    outputs = tmp_path / "other_outputs"
    with pytest.raises(SystemExit) as failure:
        validate.main(["--data-root", str(validation_root), "--outputs", str(outputs)])
    assert failure.value.code == 1
    assert not (outputs / "tables").exists()


def test_main_writes_nothing_until_the_depth_check_has_passed(
    tmp_path: Path,
    validation_root: Path,
    validation_config: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A failed depth check draws nothing and creates no folder, a figure that cannot be rendered leaves no summary, no figure and no temporary file, and both keep earlier outputs as they were.

    Arguments
    ---------
    validation_root : Path
        Root containing the fabricated catalogues and Diffsky fixtures.
    validation_config : SimpleNamespace
        Settings for the local validation CLI.
    """
    monkeypatch.setenv("MPLCONFIGDIR", str(tmp_path / "matplotlib"))
    drawn = []
    
    def draw_comparison(
        stages: object,
        config: SimpleNamespace,
        comparison: object,
    ) -> dict[str, Figure]:
        """Record the call and stand in for the comparison figures with two empty ones.

        Arguments
        ---------
        stages : object
            Comparison tables, which the stub does not use.
        config : SimpleNamespace
            Settings of the command.
        comparison : object
            Measured comparison of the stages, which the stub does not use.

        Returns
        -------
        dict[str, Figure]
            Two empty figures keyed by the names of real ones.
        """
        drawn.append("comparison")
        return {"mismatch": Figure(), "gold_numbers": Figure()}
    
    def draw_reference(samples: object, config: SimpleNamespace) -> Figure:
        """Record the call and stand in for the reference figure with an empty one.

        Arguments
        ---------
        samples : object
            Weighted redshifts of both catalogues, which the stub does not use.
        config : SimpleNamespace
            Settings of the command.

        Returns
        -------
        Figure
            An empty figure.
        """
        drawn.append("reference")
        return Figure()
    
    monkeypatch.setattr(validate, "plot_comparison", draw_comparison)
    monkeypatch.setattr(validate, "plot_redshift_reference", draw_reference)
    manifest = diffsky_folder(validation_root, validation_config, 14) / "manifest.json"
    passing = manifest.read_text(encoding="utf-8")
    records = json.loads(passing)
    records["files"]["shell_392.parquet"]["details"].update(
        _depth_entry(24.0, 1000, 29)["details"]
    )
    failing = json.dumps(records)
    outputs = tmp_path / "outputs"
    argv = ["--data-root", str(validation_root), "--outputs", str(outputs)]
    
    def files() -> dict[Path, bytes]:
        """Read every file under the output folder.

        Returns
        -------
        dict[Path, bytes]
            Contents keyed by path.
        """
        return {
            path: path.read_bytes() for path in outputs.rglob("*") if path.is_file()
        }
    
    # The depth check is judged once its rows are printed: nothing is drawn and no folder is made.
    manifest.write_text(failing, encoding="utf-8")
    with pytest.raises(SystemExit) as failure:
        validate.main(argv)
    assert failure.value.code == 1
    messages = capsys.readouterr()
    assert "Diffsky depth evidence did not meet the reference checks" in messages.err
    assert "'patch': 14, 'step': 392, 'status': 'failed'" in messages.out
    assert "vs speclite lsst2023" not in messages.out
    assert drawn == []
    assert not outputs.exists()
    
    # A passing run publishes the three figures, the summary and their records.
    manifest.write_text(passing, encoding="utf-8")
    validate.main(argv)
    assert drawn == ["comparison", "reference"]
    lines = capsys.readouterr().out.splitlines()
    depth = [number for number, line in enumerate(lines) if "Diffsky depth:" in line]
    curves = [number for number, line in enumerate(lines) if "vs speclite" in line]
    assert len(depth) == 6 and len(curves) == 6 and max(depth) < min(curves)
    earlier = files()
    assert {path.relative_to(outputs).as_posix() for path in earlier} == {
        "tables/data_validation_summary.json",
        "tables/manifest.json",
        "figures/data_validation/mismatch.pdf",
        "figures/data_validation/gold_numbers.pdf",
        "figures/data_validation/gold_shear_reference.pdf",
        "figures/data_validation/manifest.json",
    }
    
    # A later failed depth check keeps the earlier files and leaves no temporary file.
    manifest.write_text(failing, encoding="utf-8")
    with pytest.raises(SystemExit) as failure:
        validate.main(argv)
    assert failure.value.code == 1
    assert files() == earlier
    assert drawn == ["comparison", "reference"]
    
    # An interruption at the last manifest restores both folders and their records.
    manifest.write_text(passing, encoding="utf-8")
    replace = Path.replace
    last = outputs / "tables" / "manifest.json"

    def interrupt(part: Path, target: Path) -> Path:
        """Fail once the files and the figure manifest have been replaced."""
        if target == last and part.suffix == ".part":
            assert (outputs / "figures/data_validation/mismatch.pdf").read_bytes() == b"new"
            raise OSError("last manifest interrupted")
        return replace(part, target)

    with monkeypatch.context() as publishing:
        publishing.setattr(Path, "replace", interrupt)
        publishing.setattr(validate, "save_pdf", lambda fig, part: part.write_bytes(b"new"))
        with pytest.raises(SystemExit) as failure:
            validate.main(argv)
        assert failure.value.code == 1
        assert "last manifest interrupted" in capsys.readouterr().err
        assert files() == earlier

    # A figure that cannot be rendered also publishes nothing.
    manifest.write_text(passing, encoding="utf-8")
    calls = []
    
    def refuse_the_second(figure: Figure, destination: Path) -> None:
        """Write the first figure and fail at the second.

        Arguments
        ---------
        figure : matplotlib.figure.Figure
            Figure that the command renders.
        destination : Path
            Temporary PDF file.

        Raises
        ------
        OSError
            The call is the second one.
        """
        calls.append(destination)
        if len(calls) == 2:
            raise OSError("No space left on device")
        destination.write_bytes(b"%PDF other bytes")
    
    monkeypatch.setattr(validate, "save_pdf", refuse_the_second)
    with pytest.raises(SystemExit) as failure:
        validate.main(argv)
    assert failure.value.code == 1
    assert "No space left on device" in capsys.readouterr().err
    assert len(calls) == 2
    assert files() == earlier


def test_main_stops_at_a_catalogue_built_with_other_settings(
    tmp_path: Path,
    validation_root: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The command names a catalogue recorded with another area and writes nothing.

    Arguments
    ---------
    validation_root : Path
        Root containing the fabricated catalogues and Diffsky fixtures.
    """
    manifest = validation_root / "catalogue" / "manifest.json"
    records = json.loads(manifest.read_text(encoding="utf-8"))
    records["files"]["diffsky.hdf5"]["details"]["area_deg2"] = 34.3774
    manifest.write_text(json.dumps(records), encoding="utf-8")
    outputs = tmp_path / "outputs"
    with pytest.raises(SystemExit) as failure:
        validate.main(["--data-root", str(validation_root), "--outputs", str(outputs)])
    assert failure.value.code == 1
    message = capsys.readouterr().err
    assert len(message.splitlines()) == 1
    assert "other settings (area_deg2)" in message
    assert "diffsky.hdf5" in message
    assert "scripts/catalogue/build.py" in message
    assert not outputs.exists()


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
            "shell_442.parquet": _depth_entry(22.5, 1000, 732),
            "shell_392.parquet": _depth_entry(24.5, 1000, 29),
            "shell_300.parquet": _depth_entry(26.5, 1000, 1),
        }
    }
    # All three measurements exist but none comes from this one-shell build.
    partial = diffsky_depth(manifest, 14, [487])
    assert not partial["passed"]
    assert all(row["status"] == "missing" for row in partial["rows"])
    matches = diffsky_depth(manifest, 14, [442, 392, 300])
    assert matches["passed"]
    assert [row["floor_halo_bright_percent"] for row in matches["rows"]] == [
        73.2,
        2.9,
        0.1,
    ]
    assert matches["rows"][0]["difference_percentage_points"] == 2.0
    
    manifest["files"]["shell_442.parquet"] = _depth_entry(22.5, 1000, 733)
    manifest["files"]["shell_392.parquet"] = _depth_entry(24.0, 1000, 29)
    del manifest["files"]["shell_300.parquet"]
    different = diffsky_depth(manifest, 14, [442, 392, 300])
    assert not different["passed"]
    assert [(row["step"], row["status"]) for row in different["rows"]] == [
        (442, "failed"),
        (392, "failed"),
        (300, "missing"),
    ]


def test_diffsky_depth_uses_the_reference_of_the_patch() -> None:
    """The fabricated peak and share for patch 13 use its own reference values."""
    manifest = {
        "files": {
            "shell_442.parquet": _depth_entry(22.0, 1000, 721),
            "shell_392.parquet": _depth_entry(24.5, 1000, 31),
            "shell_300.parquet": _depth_entry(26.5, 1000, 1),
        }
    }
    depth = diffsky_depth(manifest, 13, [442, 392, 300])
    assert depth["passed"]
    assert [row["expected_floor_halo_bright_percent"] for row in depth["rows"]] == [
        72.1,
        3.1,
        0.1,
    ]
    assert not diffsky_depth(manifest, 14, [442, 392, 300])["passed"]
