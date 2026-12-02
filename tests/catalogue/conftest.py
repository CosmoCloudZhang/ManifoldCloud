"""Provide fabricated raw catalogues for preparation tests."""

import numpy as np
import pandas as pd
import pytest

from manifoldcloud.core.config import load

CONFIG = load()


@pytest.fixture
def raw_catalogues() -> tuple[pd.DataFrame, pd.DataFrame]:
    """Provide two fabricated rows per catalogue in their raw provider schemas.

    Returns
    -------
    tuple[pd.DataFrame, pd.DataFrame]
        Flagship rows followed by Diffsky rows, including a bulge-only Flagship row and a synthetic Diffsky row.
    """
    flagship = pd.DataFrame(
        {column: [1, 1] for column in CONFIG.flagship.columns},
        index=[9, 12],
    )
    flagship = flagship.assign(
        halo_id=[41, 2 ** 60],
        galaxy_id=[0, 0],
        kind=[0, 1],
        random_index=[0.12, 0.34],
        ra_gal=[230.0, 230.2],
        dec_gal=[25.0, 25.1],
        true_redshift_gal=[0.32, 0.35],
        observed_redshift_gal=[0.321, 0.351],
        dominant_shape=[1, 0],
        bulge_fraction=[0.3, 0.2],
        disk_r50=[0.5, np.nan],
        disk_axis_ratio=[0.8, np.nan],
        bulge_r50=[0.25, 0.55],
        bulge_axis_ratio=[0.6, 0.7],
        log_stellar_mass=[9.1, 9.6],
    )
    for offset, band in enumerate("ugrizy"):
        magnitudes = np.array([23.85, 24.05]) + 0.05 * offset
        flagship[f"lsst_{band}_el_model3_ext"] = 10 ** (-0.4 * (magnitudes + 48.6))
    
    diffsky = pd.DataFrame(
        {column: [1, 1] for column in CONFIG.diffsky.columns},
        index=[4, 7],
    )
    diffsky = diffsky.assign(
        gal_id=[-4, 2 ** 60],
        central=[1, 0],
        lc_patch=[843, 843],
        ra=[230.0, 230.2],
        dec=[-25.0, -25.1],
        redshift_true=[0.32, 0.35],
        redshift_obs=[0.319, 0.349],
        r50_disk_2d=[2.0, 2.5],
        alpha_disk=[3.0, 4.0],
        beta_disk=[2.4, 2.0],
        r50_bulge_2d=[1.0, 1.3],
        alpha_bulge=[1.5, 2.0],
        beta_bulge=[0.9, 1.8],
        bulge_to_total=[0.9, 0.8],
        lsst_i_bulge_unlensed=[24.0, 22.0],
        lsst_i_disk_unlensed=[24.0, 23.0],
        lsst_i_knots_unlensed=[24.0, 24.0],
        logsm_obs=[9.0, 9.5],
        p_merge=[0.1, 0.4],
        is_synthetic=[False, True],
        step=[392, 392],
    )
    for offset, band in enumerate("ugrizy"):
        diffsky[f"lsst_{band}_unlensed"] = np.array([23.9, 24.1]) + 0.05 * offset
    return flagship, diffsky
