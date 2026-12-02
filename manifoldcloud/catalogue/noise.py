"""Apply Rubin Year 1 photometric errors to harmonised magnitudes."""

import numpy as np
import pandas as pd
from photerr import LsstErrorModel

from manifoldcloud.catalogue.harmonise import BANDS, MAG_COLUMNS


BATCH_ROWS = 250_000
OBSERVED_COLUMNS = [f"{column}_{suffix}" for column in MAG_COLUMNS for suffix in ("obs", "err")]


def make_noise_model():
    """Build the extended-source model with limits for non-detections."""
    return LsstErrorModel(
        nYrObs=1, extendedType="auto", majorCol="a_hl", minorCol="b_hl",
        sigLim=1, ndMode="sigLim", absFlux=False, decorrelate=True,
        renameDict={band: f"mag_{band}" for band in BANDS},
    )


def add_noise(table, random_state, model=None):
    """Add observed magnitudes and their errors without replacing truth."""
    model = make_noise_model() if model is None else model
    measurements = model(table[[*MAG_COLUMNS, "a_hl", "b_hl"]], random_state=random_state)
    observed = {}
    for column in MAG_COLUMNS:
        observed[f"{column}_obs"] = measurements[column].astype(np.float32)
        observed[f"{column}_err"] = measurements[f"{column}_err"].astype(np.float32)
    return table.assign(**observed)


def observe(table, seed, model=None, batch_rows=BATCH_ROWS):
    """Observe consecutive batches with one generator for the entire catalogue."""
    if batch_rows < 1:
        raise ValueError("batch_rows must be positive")
    model = make_noise_model() if model is None else model
    random_state = np.random.default_rng(seed)
    inputs = table[[*MAG_COLUMNS, "a_hl", "b_hl"]]
    values = np.empty((len(OBSERVED_COLUMNS), len(table)), dtype=np.float32)
    for start in range(0, len(table), batch_rows):
        stop = start + batch_rows
        batch = add_noise(inputs.iloc[start:stop], random_state, model)
        values[:, start:stop] = batch[OBSERVED_COLUMNS].to_numpy().T
    observed = pd.DataFrame(values.T, columns=OBSERVED_COLUMNS, index=table.index)
    return pd.concat([table, observed], axis=1)
