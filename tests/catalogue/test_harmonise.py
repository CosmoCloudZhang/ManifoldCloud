"""Check the common galaxy schema using both complete synthetic raw schemas."""

from copy import deepcopy

import numpy as np
import pandas as pd
import pytest
from astropy.cosmology import FlatLambdaCDM

from manifoldcloud.acquisition.flagship import IDENTIFIERS
from manifoldcloud.catalogue.harmonise import (
    PROVIDER_IDS,
    harmonise,
    harmonise_diffsky,
    harmonise_flagship,
    harmonised_columns,
    sort_flagship_rows,
    validate_harmonised,
)
from manifoldcloud.catalogue.selection import second_moment_radius
from manifoldcloud.core.config import load
from tests.catalogue.helpers import SCHEMA_FIELDS

CONFIG = load()
COSMOLOGY = FlatLambdaCDM(H0=CONFIG.diffsky.h0, Om0=CONFIG.diffsky.omega_m)


def test_flagship_identifiers_come_from_the_acquisition_package() -> None:
    """The Flagship 2 identifiers of the catalogue package are the pair that the acquisition package defines, halo_id first."""
    assert PROVIDER_IDS["flagship"] is IDENTIFIERS
    assert IDENTIFIERS == ("halo_id", "galaxy_id")
    assert PROVIDER_IDS["diffsky"] == ("gal_id",)


def test_flagship_rows_are_sorted_by_halo_and_then_galaxy() -> None:
    """The rows come in ascending order of halo_id and then galaxy_id, each with its own values and index label."""
    table = pd.DataFrame(
        {
            "galaxy_id": [0, 1, 0, 0, 2],
            "halo_id": [5, 3, 3, 9, 3],
            "true_redshift_gal": [0.31, 0.32, 0.33, 0.34, 0.35],
        },
        index=[10, 11, 12, 13, 14],
    )
    ordered = sort_flagship_rows(table)
    assert list(ordered.columns) == list(table.columns)
    assert ordered["halo_id"].tolist() == [3, 3, 3, 5, 9]
    assert ordered["galaxy_id"].tolist() == [0, 1, 2, 0, 0]
    assert ordered["true_redshift_gal"].tolist() == [0.33, 0.32, 0.35, 0.31, 0.34]
    assert ordered.index.tolist() == [12, 11, 14, 10, 13]
    
    # A table already in order comes back as it is.
    pd.testing.assert_frame_equal(sort_flagship_rows(ordered), ordered)


@pytest.mark.parametrize(
    ("name", "raw_index", "provider_ids"),
    [
        ("flagship", 0, ("halo_id", "galaxy_id")),
        ("diffsky", 1, ("gal_id",)),
    ],
)
def test_harmonised_schema_and_identifiers(
    raw_catalogues: tuple[pd.DataFrame, pd.DataFrame],
    name: str,
    raw_index: int,
    provider_ids: tuple[str, ...],
) -> None:
    """Harmonisation preserves provider identifiers and assigns sequential IDs.

    Arguments
    ---------
    raw_catalogues : tuple[pd.DataFrame, pd.DataFrame]
        Fabricated Flagship and Diffsky rows in their raw schemas.
    name : str
        Catalogue to harmonise.
    raw_index : int
        Position of the catalogue in the fixture tuple.
    provider_ids : tuple[str, ...]
        Raw identifier columns that the common schema retains.
    """
    raw = raw_catalogues[raw_index]
    expected = {
        "id": np.int64,
        **dict.fromkeys(provider_ids, np.int64),
        **SCHEMA_FIELDS,
    }
    assert harmonised_columns(name) == expected
    
    result = harmonise(name, raw, CONFIG)
    
    assert result.dtypes.to_dict() == expected
    np.testing.assert_array_equal(result["id"], [0, 1])
    for column in provider_ids:
        np.testing.assert_array_equal(result[column], raw[column])
    validate_harmonised(result, name)


def test_flagship_flux_round_trip_and_bulge_only_sizes(
    raw_catalogues: tuple[pd.DataFrame, pd.DataFrame],
) -> None:
    """Flagship fluxes round-trip and bulge-only rows retain their bulge sizes.

    Arguments
    ---------
    raw_catalogues : tuple[pd.DataFrame, pd.DataFrame]
        Fabricated raw rows, including a bulge-only Flagship galaxy.
    """
    flagship, _ = raw_catalogues
    result = harmonise_flagship(flagship, h=0.67)
    assert list(result.index) == list(flagship.index)
    assert "id" not in result
    for band in "ugrizy":
        round_trip = 10 ** (
            -0.4 * (result[f"mag_{band}"].to_numpy(dtype=np.float64) + 48.6)
        )
        np.testing.assert_allclose(
            round_trip,
            flagship[f"lsst_{band}_el_model3_ext"],
            rtol=2e-6,
            atol=0,
        )
    assert result["is_central"].tolist() == [True, False]
    assert not result["is_synthetic"].any()
    assert result["p_merge"].isna().all()
    np.testing.assert_allclose(result["random_index"], flagship["random_index"])
    np.testing.assert_allclose(
        result["log_mstar"],
        flagship["log_stellar_mass"] - 2 * np.log10(0.67),
    )
    np.testing.assert_allclose(
        result["a_hl"],
        [np.sqrt(0.3 * 0.25 ** 2 + 0.7 * 0.5 ** 2), 0.55],
    )
    np.testing.assert_allclose(
        result["b_hl"],
        [np.sqrt(0.3 * 0.15 ** 2 + 0.7 * 0.4 ** 2), 0.55 * 0.7],
    )
    assert second_moment_radius(result)[1] == pytest.approx(4.66 * 0.55 * np.sqrt(0.7))


@pytest.mark.parametrize("fraction", [0.2, np.nan])
def test_flagship_rejects_an_inconsistent_bulge_only_row(
    raw_catalogues: tuple[pd.DataFrame, pd.DataFrame],
    fraction: float,
) -> None:
    """A bulge-only row needs the same unit bulge weight for aperture and lensing sizes.

    Arguments
    ---------
    raw_catalogues : tuple[pd.DataFrame, pd.DataFrame]
        Raw rows including a bulge-only Flagship galaxy with no disk axes.
    fraction : float
        Contradictory or missing fraction of the flux in the bulge.
    """
    flagship, _ = raw_catalogues
    flagship.loc[flagship["dominant_shape"] == 0, "bulge_fraction"] = fraction
    with pytest.raises(ValueError, match="bulge-only.*bulge_fraction = 1"):
        harmonise("flagship", flagship, CONFIG)


def test_harmonise_uses_the_flagship_h_setting(
    raw_catalogues: tuple[pd.DataFrame, pd.DataFrame],
) -> None:
    """A smaller Flagship h increases the stored stellar masses.

    Arguments
    ---------
    raw_catalogues : tuple[pd.DataFrame, pd.DataFrame]
        Fabricated raw rows, including Flagship stellar masses in provider units.
    """
    flagship, _ = raw_catalogues
    config = deepcopy(CONFIG)
    config.flagship.h = 0.5
    original = harmonise("flagship", flagship, CONFIG)["log_mstar"]
    adjusted = harmonise("flagship", flagship, config)["log_mstar"]
    difference = 2 * np.log10(CONFIG.flagship.h / 0.5)
    np.testing.assert_allclose(adjusted - original, difference, atol=1e-6, rtol=0)


def test_diffsky_sizes_flux_share_and_stable_hash(
    raw_catalogues: tuple[pd.DataFrame, pd.DataFrame],
) -> None:
    """Diffsky preserves component geometry and assigns order-independent hashes.

    Arguments
    ---------
    raw_catalogues : tuple[pd.DataFrame, pd.DataFrame]
        Fabricated rows in both provider schemas for comparing converted sizes.
    """
    flagship, diffsky = raw_catalogues
    result = harmonise_diffsky(diffsky, COSMOLOGY)
    assert list(result.index) == list(diffsky.index)
    assert "id" not in result
    np.testing.assert_array_equal(result["gal_id"], diffsky["gal_id"])
    np.testing.assert_allclose(
        result["a_disk"] / result["b_disk"],
        diffsky["alpha_disk"] / diffsky["beta_disk"],
    )
    np.testing.assert_allclose(
        result["a_bulge"] / result["b_bulge"],
        diffsky["alpha_bulge"] / diffsky["beta_bulge"],
    )
    second_share = 1 / (1 + 10 ** (-0.4) + 10 ** (-0.8))
    np.testing.assert_allclose(result["bulge_frac"], [1 / 3, second_share])
    np.testing.assert_allclose(result["mag_i"], diffsky["lsst_i_unlensed"])
    np.testing.assert_allclose(result["log_mstar"], diffsky["logsm_obs"])
    np.testing.assert_allclose(result["p_merge"], diffsky["p_merge"])
    assert result["is_central"].tolist() == [True, False]
    assert result["is_synthetic"].tolist() == [False, True]
    
    # Check that row order does not affect the random index.
    random = result["random_index"]
    assert (random >= 0).all() and (random < 1).all()
    assert random.nunique() == 2
    shuffled = harmonise_diffsky(diffsky.iloc[::-1], COSMOLOGY)
    pd.testing.assert_series_equal(shuffled["random_index"].sort_index(), random)
    
    # Check that the two catalogues give similar sizes at comparable magnitudes.
    converted = harmonise_flagship(flagship, h=CONFIG.flagship.h)
    medians = [
        catalogue.loc[catalogue["mag_i"].between(23.5, 24.5), "a_hl"].median()
        for catalogue in (converted, result)
    ]
    assert all(0.1 < median < 1.0 for median in medians)
    assert max(medians) / min(medians) < 2


def test_validation_rejects_missing_schema_nonfinite_values_and_reversed_axes(
    raw_catalogues: tuple[pd.DataFrame, pd.DataFrame],
) -> None:
    """Validation rejects schema errors, nonfinite photometry and reversed axes.

    Arguments
    ---------
    raw_catalogues : tuple[pd.DataFrame, pd.DataFrame]
        Fabricated raw rows from which to build the valid Diffsky starting table.
    """
    _, diffsky = raw_catalogues
    result = harmonise("diffsky", diffsky, CONFIG)
    with pytest.raises(ValueError, match="schema"):
        validate_harmonised(result.drop(columns="random_index"), "diffsky")
    with pytest.raises(ValueError, match="schema"):
        validate_harmonised(result.astype({"mag_i": np.float64}), "diffsky")
    
    result.iloc[0, result.columns.get_loc("mag_i")] = np.float32(np.inf)
    with pytest.raises(ValueError, match="Nonfinite.*mag_i"):
        validate_harmonised(result, "diffsky")
    result.iloc[0, result.columns.get_loc("mag_i")] = np.float32(24.0)
    result.iloc[0, result.columns.get_loc("b_hl")] = np.float32(2.0)
    with pytest.raises(ValueError, match="minor axis exceeds"):
        validate_harmonised(result, "diffsky")


@pytest.mark.parametrize(
    ("name", "raw_index", "column"),
    [
        ("flagship", 0, "halo_id"),
        ("diffsky", 1, "gal_id"),
        ("diffsky", 1, "id"),
    ],
)
def test_validation_rejects_repeated_identifiers(
    raw_catalogues: tuple[pd.DataFrame, pd.DataFrame],
    name: str,
    raw_index: int,
    column: str,
) -> None:
    """Validation rejects duplicate common IDs and provider identifiers.

    Arguments
    ---------
    raw_catalogues : tuple[pd.DataFrame, pd.DataFrame]
        Fabricated raw rows in both provider schemas.
    name : str
        Catalogue whose output is validated.
    raw_index : int
        Position of the catalogue in the fixture tuple.
    column : str
        Identifier column to fill with a repeated value.
    """
    result = harmonise(name, raw_catalogues[raw_index], CONFIG)
    result[column] = np.full(len(result), result[column].iloc[0], dtype=np.int64)
    with pytest.raises(ValueError, match=column):
        validate_harmonised(result, name)


def test_empty_raw_shell_retains_harmonised_schema(
    raw_catalogues: tuple[pd.DataFrame, pd.DataFrame],
) -> None:
    """An empty Diffsky shell retains the common schema after harmonisation.

    Arguments
    ---------
    raw_catalogues : tuple[pd.DataFrame, pd.DataFrame]
        Fabricated raw rows that supply the Diffsky schema before taking an empty slice.
    """
    _, diffsky = raw_catalogues
    result = harmonise("diffsky", diffsky.iloc[0:0], CONFIG)
    assert result.empty
    validate_harmonised(result, "diffsky")
