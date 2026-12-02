"""Check reproducible Rubin Year 1 photometry and its detection limit."""

import numpy as np
import pandas as pd

from manifoldcloud.catalogue.noise import add_noise, make_noise_model, observe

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
        Noiseless magnitudes in mag, shape (rows,).
    a_hl : float | list[float] | np.ndarray, default 0.3
        Major half-light axis in arcsec, given as one value or one per row.
    b_hl : float | list[float] | np.ndarray, default 0.2
        Minor half-light axis in arcsec, given as one value or one per row.

    Returns
    -------
    pd.DataFrame
        Fabricated noiseless magnitudes, half-light axes and row identifiers.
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
    assert not params.absFlux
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
    assert np.isclose(u, 26.204, rtol=0, atol=0.0005).mean() > 0.8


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
