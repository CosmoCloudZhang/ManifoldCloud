"""Share the expected schema of harmonised catalogues across tests."""

import numpy as np

SCHEMA_FIELDS = {
    "ra": np.float64,
    "dec": np.float64,
    **{
        column: np.float32
        for column in (
            "z_true",
            "z_obs",
            "mag_u",
            "mag_g",
            "mag_r",
            "mag_i",
            "mag_z",
            "mag_y",
            "a_disk",
            "b_disk",
            "a_bulge",
            "b_bulge",
            "bulge_frac",
            "a_hl",
            "b_hl",
            "log_mstar",
        )
    },
    "is_central": np.bool_,
    "is_synthetic": np.bool_,
    "p_merge": np.float32,
    "random_index": np.float32,
}
