"""Check reproducible Rubin Year 1 photometry and its detection limit."""

import numpy as np
import pandas as pd
from photerr import ErrorModel

from manifoldcloud.catalogue.noise import (
    add_noise,
    limiting_magnitude,
    make_noise_model,
    noise_to_signal,
    observe,
)

BANDS = "ugrizy"


def _catalogue(
    magnitudes: list[float] | np.ndarray,
    a_hl: float | list[float] | np.ndarray = 0.3,
    b_hl: float | list[float] | np.ndarray = 0.2,
) -> pd.DataFrame:
    """Make a truth table with the same magnitudes in all six bands.

    Arguments
    ---------
    magnitudes : list[float] | np.ndarray
        Original magnitudes in mag, shape (rows,).
    a_hl : float | list[float] | np.ndarray, default 0.3
        Major half-light axis in arcsec, given as one value or one per row.
    b_hl : float | list[float] | np.ndarray, default 0.2
        Minor half-light axis in arcsec, given as one value or one per row.

    Returns
    -------
    pd.DataFrame
        Fabricated original magnitudes, half-light axes and row identifiers.
    """
    n = len(magnitudes)
    return pd.DataFrame(
        {
            **{
                f"mag_{band}": np.asarray(magnitudes, dtype=np.float32)
                for band in BANDS
            },
            "a_hl": np.broadcast_to(np.asarray(a_hl, dtype=np.float32), (n,)),
            "b_hl": np.broadcast_to(np.asarray(b_hl, dtype=np.float32), (n,)),
            "id": np.arange(n, dtype=np.int64),
        },
        index=np.arange(201, 201 + n),
    )


def test_installed_rubin_year1_model() -> None:
    """The installed noise model uses the configured Rubin Year 1 parameters."""
    params = make_noise_model().params
    assert params.nYrObs == 1
    assert params.extendedType == "auto"
    assert (params.majorCol, params.minorCol) == ("a_hl", "b_hl")
    assert params.sigLim == 1
    assert params.ndMode == "sigLim"
    assert params.absFlux
    assert params.decorrelate
    assert set(params.nVisYr) == {f"mag_{band}" for band in BANDS}
    assert (params.theta["mag_r"], params.theta["mag_i"]) == (1.02, 0.99)


def test_reproducible_measurements_keep_truth_and_add_only_photometry() -> None:
    """Seeded noise adds reproducible photometry while preserving the truth columns."""
    model = make_noise_model()
    truth = _catalogue(np.linspace(23.95, 24.24, 200))
    first = add_noise(truth, random_state=42, model=model)
    second = add_noise(truth, random_state=np.random.default_rng(42))
    pd.testing.assert_frame_equal(first, second)
    pd.testing.assert_frame_equal(first[truth.columns], truth)
    measurements = {f"mag_{band}_{kind}" for band in BANDS for kind in ("obs", "err")}
    assert set(first.columns) == set(truth.columns) | measurements
    assert (first[list(measurements)].dtypes == np.float32).all()
    other = add_noise(truth, random_state=43, model=model)
    assert not first["mag_i_obs"].equals(other["mag_i_obs"])
    
    empty = add_noise(truth.iloc[:0], random_state=42, model=model)
    assert empty.empty
    assert empty.dtypes.equals(first.dtypes)


def test_observe_is_independent_of_batch_size_and_keeps_faint_measurements() -> None:
    """Noise leaves finite measurements and gives the same result at either batch size."""
    truth = _catalogue(np.linspace(20, 30, 1000))
    whole = observe(truth, seed=42, batch_rows=1000)
    batches = observe(truth, seed=42, batch_rows=250)
    pd.testing.assert_frame_equal(whole, batches)
    assert np.isfinite(whole[[f"mag_{band}_obs" for band in BANDS]]).all().all()


def test_faint_point_sources_use_the_u_band_detection_limit() -> None:
    """Faint point sources at the u-band limit keep finite observed magnitudes."""
    truth = _catalogue(np.full(10_000, 32.0), a_hl=0, b_hl=0)
    u = add_noise(truth, random_state=42)["mag_u_obs"]
    assert np.isfinite(u).all()
    assert u.le(26.204).all()
    
    # The fluxes within one sigma of zero, about 68% of them, stand at the limit. The others are brighter than one sigma, whatever their sign.
    assert 0.66 < np.isclose(u, 26.204, rtol=0, atol=0.0005).mean() < 0.70


def test_a_magnitude_at_its_limit_has_the_error_of_the_limit() -> None:
    """With absolute fluxes every observed magnitude at its one-sigma limit has the error 2.5 log10(2) and every other one a smaller error, in every band, and with signed fluxes the same rows break this."""
    rows = 3000
    major = np.tile([0.0, 0.3, 0.8], rows // 3)
    truth = _catalogue(np.linspace(24.0, 31.0, rows), a_hl=major, b_hl=major / 2)
    limit_error = 2.5 * np.log10(2)
    model = make_noise_model()
    signed = ErrorModel(model.params, absFlux=False)
    assert model.params.absFlux and not signed.params.absFlux
    
    # Both models draw the same noise, so a difference comes from the sign of the fluxes alone.
    for current in (model, signed):
        result = add_noise(truth, random_state=42, model=current)
        for band in BANDS:
            column = f"mag_{band}"
            limit = limiting_magnitude(current, 1.0, major, major / 2, column)
            observed = result[f"{column}_obs"].to_numpy(dtype=np.float64)
            error = result[f"{column}_err"].to_numpy(dtype=np.float64)
            at_limit = np.abs(observed - limit) <= 1e-5
            assert at_limit.any() and not at_limit.all(), column
            assert (error[~at_limit] < limit_error).all(), column
            off = np.abs(error[at_limit] - limit_error) > 1e-6
            if current is model:
                assert not off.any(), column
            else:
                # A negative flux stood at the limit with the smaller error of its absolute value.
                assert off.sum() > 100, column
                assert (error[at_limit][off] < limit_error).all(), column


def test_larger_galaxies_have_larger_i_band_errors() -> None:
    """Larger apparent sizes yield larger i-band errors at fixed magnitude."""
    truth = _catalogue([24.0] * 3, a_hl=[0.0, 0.5, 1.0], b_hl=[0.0, 0.3, 0.6])
    result = add_noise(truth, random_state=1)
    np.testing.assert_allclose(
        result["mag_i_err"],
        [0.072, 0.145, 0.231],
        rtol=0,
        atol=0.0005,
    )


def test_point_source_limits_match_photerr() -> None:
    """The coadded point-source limits agree with photerr in every Rubin band."""
    model = make_noise_model()
    no_size = np.zeros(1)
    five_sigma = model.getLimitingMags(nSigma=5, coadded=True)
    one_sigma = model.getLimitingMags(nSigma=1, coadded=True)
    for band in BANDS:
        column = f"mag_{band}"
        ratio = noise_to_signal(model, [five_sigma[column]], no_size, no_size, column)
        limit = limiting_magnitude(model, 1.0, no_size, no_size, column)
        np.testing.assert_allclose(ratio, [0.2], rtol=1e-9, atol=0, err_msg=column)
        np.testing.assert_allclose(
            limit, [one_sigma[column]], rtol=0, atol=1e-9, err_msg=column
        )


def test_extended_source_limit_is_brighter_and_inverts_the_ratio() -> None:
    """The i-band magnitude at the given ratio is brighter for extended sources."""
    model = make_noise_model()
    column = "mag_i"
    major = np.array([0.3, 0.6])
    minor = np.array([0.2, 0.4])
    point_limit = model.getLimitingMags(nSigma=1, coadded=True)[column]
    limit = limiting_magnitude(model, 1.0, major, minor, column)
    assert (limit < point_limit).all()
    ratio = noise_to_signal(model, limit, major, minor, column)
    np.testing.assert_allclose(ratio, [1.0, 1.0], rtol=1e-9, atol=0)
