"""Apply Rubin Year 1 photometric errors to harmonised magnitudes."""

import numpy as np
import pandas as pd
from numpy.typing import ArrayLike, NDArray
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

    Notes
    -----
    The model takes the absolute value of a negative observed flux and puts a measurement below one sigma at the one-sigma limit. Magnitude and error then come from the same flux, so a magnitude at its limit always has the error of the limit, 2.5 log10(2) = 0.7526 mag.
    """
    return LsstErrorModel(
        nYrObs=1,
        extendedType="auto",
        majorCol="a_hl",
        minorCol="b_hl",
        sigLim=1,
        ndMode="sigLim",
        absFlux=True,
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
        Galaxy rows with original Rubin magnitudes in mag and major and minor half-light axes in arcseconds.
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


def noise_to_signal(
    model: LsstErrorModel,
    magnitudes: ArrayLike,
    major: NDArray,
    minor: NDArray,
    column: str,
) -> NDArray[np.float64]:
    """Return one band's coadded noise-to-signal ratios using photerr's private relation.

    Arguments
    ---------
    model : photerr.LsstErrorModel
        Photometry model for the observations.
    magnitudes : numpy.typing.ArrayLike
        Original magnitudes in mag, shape (rows,).
    major : numpy.typing.NDArray
        Major half-light axes in arcseconds, shape (rows,).
    minor : numpy.typing.NDArray
        Minor half-light axes in arcseconds, shape (rows,).
    column : str
        Model band column, such as mag_i.

    Returns
    -------
    numpy.typing.NDArray[numpy.float64]
        Dimensionless noise-to-signal ratio of each row.
    """
    values = np.asarray(magnitudes, dtype=np.float64).reshape(-1, 1)
    return model._get_nsr_from_mags(values, major, minor, [column]).ravel()


def limiting_magnitude(
    model: LsstErrorModel,
    ratio: float,
    major: NDArray,
    minor: NDArray,
    column: str,
) -> NDArray[np.float64]:
    """Return one band's limiting magnitudes using photerr's private inverse relation.

    Arguments
    ---------
    model : photerr.LsstErrorModel
        Photometry model for the observations.
    ratio : float
        Dimensionless coadded noise-to-signal ratio at the limit.
    major : numpy.typing.NDArray
        Major half-light axes in arcseconds, shape (rows,).
    minor : numpy.typing.NDArray
        Minor half-light axes in arcseconds, shape (rows,).
    column : str
        Model band column, such as mag_i.

    Returns
    -------
    numpy.typing.NDArray[numpy.float64]
        Limiting magnitude of each row, in mag.
    """
    return model._get_mags_from_nsr(ratio, major, minor, [column]).ravel()


def observe(
    table: pd.DataFrame,
    seed: int,
    model: LsstErrorModel | None = None,
    batch_rows: int = BATCH_ROWS,
) -> pd.DataFrame:
    """Observe consecutive batches of one table with a single generator.

    Arguments
    ---------
    table : pandas.DataFrame
        Galaxy rows with original Rubin magnitudes in mag and major and minor half-light axes in arcseconds.
    seed : int
        Seed for the generator of this table. The build calls the function once for each patch, with the seed of that patch.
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
