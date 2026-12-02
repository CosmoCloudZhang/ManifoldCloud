"""Check the common galaxy schema using both complete synthetic raw schemas."""

import numpy as np
import pandas as pd
import pytest
from astropy.cosmology import FlatLambdaCDM

from manifoldcloud.catalogue.harmonise import (
    harmonise,
    harmonise_diffsky,
    harmonise_flagship,
    harmonised_columns,
    validate_harmonised,
)
from manifoldcloud.core.config import load
from tests.catalogue.helpers import SCHEMA_FIELDS

CONFIG = load()
COSMOLOGY = FlatLambdaCDM(H0=CONFIG.diffsky.h0, Om0=CONFIG.diffsky.omega_m)


@pytest.mark.parametrize(("name", "raw_index", "provider_ids"), [
    ("flagship", 0, ("halo_id", "galaxy_id")),
    ("diffsky", 1, ("gal_id",)),
])
def test_harmonised_schema_and_identifiers(raw_catalogues, name, raw_index, provider_ids):
    raw = raw_catalogues[raw_index]
    expected = {"id": np.int64, **dict.fromkeys(provider_ids, np.int64), **SCHEMA_FIELDS}
    assert harmonised_columns(name) == expected

    result = harmonise(name, raw, CONFIG)

    assert result.dtypes.to_dict() == expected
    np.testing.assert_array_equal(result["id"], [0, 1])
    for column in provider_ids:
        np.testing.assert_array_equal(result[column], raw[column])
    validate_harmonised(result, name)


def test_flagship_flux_round_trip_and_bulge_only_sizes(raw_catalogues):
    flagship, _ = raw_catalogues
    result = harmonise_flagship(flagship)
    assert list(result.index) == list(flagship.index)
    assert "id" not in result
    for band in "ugrizy":
        round_trip = 10 ** (-0.4 * (result[f"mag_{band}"].to_numpy(dtype=np.float64) + 48.6))
        np.testing.assert_allclose(round_trip, flagship[f"lsst_{band}_el_model3_ext"], rtol=2e-6, atol=0)
    assert result["is_central"].tolist() == [True, False]
    assert not result["is_synthetic"].any()
    assert result["p_merge"].isna().all()
    np.testing.assert_allclose(result["random_index"], flagship["random_index"])
    np.testing.assert_allclose(result["log_mstar"], flagship["log_stellar_mass"] - 2 * np.log10(0.67))
    np.testing.assert_allclose(result["a_hl"], [np.sqrt(0.3 * 0.25 ** 2 + 0.7 * 0.5 ** 2), 0.55])
    np.testing.assert_allclose(result["b_hl"], [np.sqrt(0.3 * 0.15 ** 2 + 0.7 * 0.4 ** 2), 0.55 * 0.7])


def test_diffsky_sizes_flux_share_and_stable_hash(raw_catalogues):
    flagship, diffsky = raw_catalogues
    result = harmonise_diffsky(diffsky, COSMOLOGY)
    assert list(result.index) == list(diffsky.index)
    assert "id" not in result
    np.testing.assert_array_equal(result["gal_id"], diffsky["gal_id"])
    np.testing.assert_allclose(result["a_disk"] / result["b_disk"], diffsky["alpha_disk"] / diffsky["beta_disk"])
    np.testing.assert_allclose(result["a_bulge"] / result["b_bulge"], diffsky["alpha_bulge"] / diffsky["beta_bulge"])
    second_share = 1 / (1 + 10 ** (-0.4) + 10 ** (-0.8))
    np.testing.assert_allclose(result["bulge_frac"], [1 / 3, second_share])
    np.testing.assert_allclose(result["mag_i"], diffsky["lsst_i_unlensed"])
    np.testing.assert_allclose(result["log_mstar"], diffsky["logsm_obs"])
    np.testing.assert_allclose(result["p_merge"], diffsky["p_merge"])
    assert result["is_central"].tolist() == [True, False]
    assert result["is_synthetic"].tolist() == [False, True]

    random = result["random_index"]
    assert (random >= 0).all() and (random < 1).all()
    assert random.nunique() == 2
    shuffled = harmonise_diffsky(diffsky.iloc[::-1], COSMOLOGY)
    pd.testing.assert_series_equal(shuffled["random_index"].sort_index(), random)

    converted = harmonise_flagship(flagship)
    medians = [catalogue.loc[catalogue["mag_i"].between(23.5, 24.5), "a_hl"].median()
               for catalogue in (converted, result)]
    assert all(0.1 < median < 1.0 for median in medians)
    assert max(medians) / min(medians) < 2


def test_validation_rejects_missing_schema_nonfinite_values_and_reversed_axes(raw_catalogues):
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


@pytest.mark.parametrize(("name", "raw_index", "column"), [
    ("flagship", 0, "halo_id"),
    ("diffsky", 1, "gal_id"),
    ("diffsky", 1, "id"),
])
def test_validation_rejects_repeated_identifiers(raw_catalogues, name, raw_index, column):
    result = harmonise(name, raw_catalogues[raw_index], CONFIG)
    result[column] = np.full(len(result), result[column].iloc[0], dtype=np.int64)
    with pytest.raises(ValueError, match=column):
        validate_harmonised(result, name)


def test_empty_raw_shell_retains_harmonised_schema(raw_catalogues):
    _, diffsky = raw_catalogues
    result = harmonise("diffsky", diffsky.iloc[0:0], CONFIG)
    assert result.empty
    validate_harmonised(result, "diffsky")
