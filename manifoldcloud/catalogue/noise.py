"""Apply Rubin Year 1 photometric errors to harmonised magnitudes."""

import numpy as np
import pandas as pd
from photerr import LsstErrorModel

from manifoldcloud.catalogue.harmonise import BANDS, MAG_COLUMNS

BATCH_ROWS = 250_000
OBSERVED_COLUMNS = [
    f"{column}_{suffix}"
    for column in MAG_COLUMNS
    for suffix in ("obs", "err")
]


def make_noise_model() -> LsstErrorModel:
    """Build the extended-source Rubin Year 1 model with limits for non-detections.

    Returns
    -------
    photerr.LsstErrorModel
        Model using the half-light axes for aperture size and the one-sigma magnitude limit for non-detections.
    """
    return LsstErrorModel(
        nYrObs=1,
        extendedType="auto",
        majorCol="a_hl",
        minorCol="b_hl",
        sigLim=1,
        ndMode="sigLim",
        absFlux=False,
        decorrelate=True,
        renameDict={band: f"mag_{band}" for band in BANDS},
    )


def add_noise(
    table: pd.DataFrame,
    random_state: int | np.random.Generator,
    model: LsstErrorModel | None = None,
) -> pd.DataFrame:
    """Add observed magnitudes and their errors without replacing truth.

    Arguments
    ---------
    table : pandas.DataFrame
        Galaxy rows with noiseless Rubin magnitudes in mag and major and minor half-light axes in arcseconds.
    random_state : int | numpy.random.Generator
        Reproducible seed or existing random generator for the photometry model.
    model : photerr.LsstErrorModel | None, default None
        Photometry model. None creates the Rubin Year 1 model.

    Returns
    -------
    pandas.DataFrame
        Original rows with float32 observed magnitudes and uncertainties in mag for all six bands.
    """
    model = make_noise_model() if model is None else model
    measurements = model(
        table[[*MAG_COLUMNS, "a_hl", "b_hl"]],
        random_state=random_state,
    )
    observed = {}
    for column in MAG_COLUMNS:
        observed[f"{column}_obs"] = measurements[column].astype(np.float32)
        observed[f"{column}_err"] = measurements[f"{column}_err"].astype(np.float32)
    return table.assign(**observed)


def observe(
    table: pd.DataFrame,
    seed: int,
    model: LsstErrorModel | None = None,
    batch_rows: int = BATCH_ROWS,
) -> pd.DataFrame:
    """Observe consecutive batches with one generator for the entire catalogue.

    Arguments
    ---------
    table : pandas.DataFrame
        Galaxy rows with noiseless Rubin magnitudes in mag and major and minor half-light axes in arcseconds.
    seed : int
        Seed for the catalogue-wide generator.
    model : photerr.LsstErrorModel | None, default None
        Photometry model. None creates the Rubin Year 1 model once for all batches.
    batch_rows : int, default BATCH_ROWS
        Maximum number of galaxy rows per batch.

    Returns
    -------
    pandas.DataFrame
        Original rows and index with float32 observed magnitudes and uncertainties in mag for all six bands.

    Raises
    ------
    ValueError
        The requested batch size is less than one row.
    """
    if batch_rows < 1:
        raise ValueError("batch_rows must be positive")
    model = make_noise_model() if model is None else model
    random_state = np.random.default_rng(seed)
    inputs = table[[*MAG_COLUMNS, "a_hl", "b_hl"]]
    values = np.empty((len(OBSERVED_COLUMNS), len(table)), dtype=np.float32)
    
    # Fill the output array in catalogue order with the shared generator.
    for start in range(0, len(table), batch_rows):
        stop = start + batch_rows
        batch = add_noise(inputs.iloc[start:stop], random_state, model)
        values[:, start:stop] = batch[OBSERVED_COLUMNS].to_numpy().T
    
    # Attach the observed columns on the original row index.
    observed = pd.DataFrame(values.T, columns=OBSERVED_COLUMNS, index=table.index)
    return pd.concat([table, observed], axis=1)
