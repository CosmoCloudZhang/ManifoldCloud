"""Check the lensing calculations, the gold cuts and the shear check."""

from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from manifoldcloud.catalogue.selection import (
    effective_density,
    lensing_quantities,
    second_moment_radius,
    select,
    selection_steps,
    shear_check,
)
from manifoldcloud.core.config import load


def test_component_radii_ignore_axes_of_components_without_flux() -> None:
    """Second-moment radii use only components that contribute flux."""
    table = pd.DataFrame(
        {
            "a_disk": [2.0, np.nan, 2.0],
            "b_disk": [0.5, np.nan, 0.5],
            "a_bulge": [np.nan, 4.0, 4.0],
            "b_bulge": [np.nan, 1.0, 1.0],
            "bulge_frac": [0.0, 1.0, 0.25],
        }
    )
    disk_radius, bulge_radius = 1.46, 9.32
    expected = [
        disk_radius,
        bulge_radius,
        np.hypot(np.sqrt(0.75) * disk_radius, 0.5 * bulge_radius),
    ]
    np.testing.assert_allclose(second_moment_radius(table), expected)


def test_equal_band_signal_to_noise_with_unequal_fluxes() -> None:
    """The two-band lensing calculation uses flux-error weights when fluxes differ."""
    seeing = {"mag_r": 0.85, "mag_i": 1.15}
    model = SimpleNamespace(params=SimpleNamespace(theta=seeing))
    error = 2.5 * np.log10(1 + 1 / 20)
    table = pd.DataFrame(
        {
            "mag_r_obs": [22.5 + 2.5 * np.log10(2)],
            "mag_i_obs": [22.5],
            "mag_r_err": [error],
            "mag_i_err": [error],
            "a_disk": [2.0],
            "b_disk": [0.5],
            "a_bulge": [0.0],
            "b_bulge": [0.0],
            "bulge_frac": [0.0],
        }
    )
    result = lensing_quantities(table, model=model)
    
    radius = 1.46
    psf_r, psf_i = np.array([0.85, 1.15]) / (2 * np.sqrt(np.log(2)))
    # The r flux is half the i flux, so the inverse variance weights are 4:1.
    expected_snr = 60 / np.sqrt(5)
    expected_resolution = 5 * radius**2 / (4 * psf_r**2 + psf_i**2)
    shape_signal_r = 20 / (1 + (5.03 * (psf_r / radius)**2)**0.39)
    shape_signal_i = 20 / (1 + (5.03 * (psf_i / radius)**2)**0.39)
    expected_shape_noise = 1.58 / np.hypot(shape_signal_r, shape_signal_i)
    columns = ["snr", "resolution", "shape_noise"]
    np.testing.assert_allclose(
        result[columns].iloc[0],
        [expected_snr, expected_resolution, expected_shape_noise],
        rtol=1e-6,
    )
    assert (result[columns].dtypes == np.float32).all()
    pd.testing.assert_frame_equal(result[table.columns], table)


def test_all_gold_selection_boundaries_are_strict() -> None:
    """The four gold cuts exclude rows that equal their thresholds."""
    config = load()
    cuts = config.selection
    passes = {
        "mag_i_obs": 23.0,
        "z_true": 1.0,
        "snr": 20.0,
        "resolution": 1.0,
        "shape_noise": 0.1,
    }
    failures = [
        {"mag_i_obs": cuts.i_min},
        {"mag_i_obs": config.cuts.year1_i},
        {"z_true": cuts.z_min},
        {"z_true": cuts.z_max},
        {"snr": cuts.snr_min},
        {"resolution": cuts.resolution_min},
    ]
    table = pd.DataFrame([passes, *(passes | failure for failure in failures)])
    
    result = select(table, config)
    assert result.columns.tolist() == [*table.columns, "gold"]
    assert result["gold"].tolist() == [True] + [False] * len(failures)
    assert result["gold"].dtype == np.bool_
    pd.testing.assert_frame_equal(result[table.columns], table)
    assert list(selection_steps(table, config).items()) == [
        ("mag_i_obs", 5),
        ("z_true", 3),
        ("snr", 2),
        ("resolution", 1),
    ]


def test_gold_includes_a_row_above_the_shear_noise_limit() -> None:
    """A row above the shear-noise limit still passes the four gold cuts."""
    config = load()
    table = pd.DataFrame(
        {
            "mag_i_obs": [23.0],
            "z_true": [1.0],
            "snr": [20.0],
            "resolution": [1.0],
            "shape_noise": [1.5 * config.source.shape_noise_max],
        }
    )
    assert select(table, config)["gold"].tolist() == [True]


def test_shear_check_requires_gold_and_finite_shape_noise_below_the_limit() -> None:
    """The shear check keeps gold rows with finite shape noise below the limit."""
    config = load()
    limit = config.source.shape_noise_max
    table = pd.DataFrame(
        {
            "gold": [True, True, True, False, True, True, True],
            "shape_noise": [
                limit / 2,
                limit,
                1.5 * limit,
                limit / 2,
                np.inf,
                -np.inf,
                np.nan,
            ],
        }
    )
    result = shear_check(table, config)
    assert result.dtype == np.bool_
    np.testing.assert_array_equal(result, [True, False, False, False, False, False, False])


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("snr", np.inf),
        ("resolution", np.inf),
    ],
)
def test_nonfinite_signal_or_resolution_is_not_selected(
    column: str,
    value: float,
) -> None:
    """Gold selection rejects rows with nonfinite signal or resolution.

    Arguments
    ---------
    column : str
        Lensing quantity to replace.
    value : float
        Nonfinite dimensionless value to assign to the selected column.
    """
    table = pd.DataFrame(
        {
            "mag_i_obs": [23.0],
            "z_true": [1.0],
            "snr": [20.0],
            "resolution": [1.0],
            "shape_noise": [0.1],
        }
    )
    table[column] = value
    assert not select(table, load())["gold"].any()


@pytest.mark.filterwarnings("error::RuntimeWarning")
def test_zero_size_or_signal_gives_infinite_shape_noise() -> None:
    """A zero size or signal gives infinite shape noise without a runtime warning."""
    table = pd.DataFrame(
        {
            "mag_r_obs": [23.0, 23.0],
            "mag_i_obs": [23.0, 23.0],
            "z_true": [1.0, 1.0],
            "mag_r_err": [0.05, np.inf],
            "mag_i_err": [0.05, np.inf],
            "a_disk": [0.0, 0.5],
            "b_disk": [0.0, 0.3],
            "a_bulge": [0.0, 0.0],
            "b_bulge": [0.0, 0.0],
            "bulge_frac": [0.0, 0.0],
        }
    )
    result = lensing_quantities(table)
    assert np.isposinf(result["shape_noise"]).all()
    assert not select(result, load())["gold"].any()


def test_effective_density_weights_shapes_and_divides_by_area() -> None:
    """Effective density downweights noisier shapes and divides by sky area."""
    shape_noise = np.array([0.0, 0.26])
    assert effective_density(shape_noise, area_arcmin2=1.0) == pytest.approx(1.5)
    assert effective_density(shape_noise, area_arcmin2=2.0) == pytest.approx(0.75)
