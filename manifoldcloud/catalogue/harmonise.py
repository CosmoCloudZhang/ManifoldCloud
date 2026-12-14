"""Read and convert raw Flagship and Diffsky galaxies to common columns and units."""

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
from astropy.cosmology import FLRW, FlatLambdaCDM
from numpy.typing import ArrayLike, NDArray

from manifoldcloud.acquisition.fetch_diffsky import diffsky_folder
from manifoldcloud.acquisition.fetch_flagship import flagship_folder
from manifoldcloud.acquisition.flagship import IDENTIFIERS
from manifoldcloud.catalogue.sizes import (
    bulge_flux_fraction,
    combine_axes,
    diffsky_axes,
)
from manifoldcloud.core.config import check_diffsky
from manifoldcloud.core.provenance import verified_entry
from manifoldcloud.core.sampling import uniform_from_id

CATALOGUES = ("flagship", "diffsky")
BANDS = tuple("ugrizy")
MAG_COLUMNS = [f"mag_{band}" for band in BANDS]
PROVIDER_IDS = {"flagship": IDENTIFIERS, "diffsky": ("gal_id",)}
# The command that fetches the raw files of each catalogue.
_FETCH_COMMANDS = {
    "flagship": "python scripts/acquisition/fetch_flagship.py --fetch",
    "diffsky": "python scripts/acquisition/fetch_diffsky.py --fetch",
}
_COMMON_COLUMNS = {
    "ra": np.float64,
    "dec": np.float64,
    "z_true": np.float32,
    "z_obs": np.float32,
    **dict.fromkeys(MAG_COLUMNS, np.float32),
    "a_disk": np.float32,
    "b_disk": np.float32,
    "a_bulge": np.float32,
    "b_bulge": np.float32,
    "bulge_frac": np.float32,
    "a_hl": np.float32,
    "b_hl": np.float32,
    "log_mstar": np.float32,
    "is_central": np.bool_,
    "is_synthetic": np.bool_,
    "p_merge": np.float32,
    "random_index": np.float32,
}
_FINITE_COLUMNS = [*MAG_COLUMNS, "z_true", "a_hl", "b_hl"]


def harmonised_columns(name: str) -> dict[str, type[np.generic]]:
    """Return the ordered names and NumPy types of the harmonised columns.

    Arguments
    ---------
    name : str
        Catalogue key, flagship or diffsky.

    Returns
    -------
    dict[str, type[numpy.generic]]
        The shared and provider-specific schema in output column order.

    Raises
    ------
    ValueError
        The catalogue name is unknown.
    """
    if name not in CATALOGUES:
        raise ValueError(f"Unknown catalogue: {name}")
    return {
        "id": np.int64,
        **dict.fromkeys(PROVIDER_IDS[name], np.int64),
        **_COMMON_COLUMNS,
    }


def raw_paths(
    name: str,
    root: str | Path,
    config: SimpleNamespace,
    patch: int | None = None,
) -> list[Path]:
    """Return the raw Parquet paths in the configured patch order.

    Arguments
    ---------
    name : str
        Catalogue key, flagship or diffsky.
    root : str | Path
        Data root containing the raw acquisition files.
    config : types.SimpleNamespace
        Configuration identifying the Diffsky release, patches and shell steps.
    patch : int | None, default None
        Configured patch to list. None includes every patch in settings order.

    Returns
    -------
    list[Path]
        One Flagship Parquet path or the Diffsky shell paths in ascending step order for each patch.

    Raises
    ------
    ValueError
        The catalogue name is unknown or the patch is absent from the settings.
    """
    if name not in CATALOGUES:
        raise ValueError(f"Unknown catalogue: {name}")
    configured = config.diffsky.patches
    if patch is not None and patch not in configured:
        raise ValueError(f"Patch {patch} is not in the settings.")
    patches = configured if patch is None else [patch]
    if name == "flagship":
        return [
            flagship_folder(root, config, number) / "flagship.parquet"
            for number in patches
        ]
    steps = sorted(config.diffsky.steps)
    folders = [diffsky_folder(root, config, number) for number in patches]
    return [folder / f"shell_{step}.parquet" for folder in folders for step in steps]


def check_raw_files(
    name: str,
    root: str | Path,
    config: SimpleNamespace,
) -> list[Path]:
    """Return the raw Parquet paths of every patch after checking that each file is in place.

    Arguments
    ---------
    name : str
        Catalogue key, flagship or diffsky.
    root : str | Path
        Data root containing the raw acquisition files.
    config : types.SimpleNamespace
        Configuration identifying the Diffsky release, patches and shell steps.

    Returns
    -------
    list[Path]
        The paths of raw_paths for every configured patch, in the same order.

    Raises
    ------
    FileNotFoundError
        A raw file is missing. The message names the first one and the command that fetches it.
    ValueError
        The catalogue name is unknown or the Diffsky configuration is unsupported.

    Notes
    -----
    The check looks for the files and reads none of them. read_raw compares each file that it reads with the checksum of its manifest.
    """
    if name == "diffsky":
        check_diffsky(config)
    paths = raw_paths(name, root, config)
    for path in paths:
        if not path.is_file():
            raise FileNotFoundError(
                f"Missing raw catalogue file {path}. Run {_FETCH_COMMANDS[name]}."
            )
    return paths


def sort_flagship_rows(table: pd.DataFrame) -> pd.DataFrame:
    """Put the Flagship 2 rows of one patch in the order of their identifiers.

    Arguments
    ---------
    table : pandas.DataFrame
        Raw Flagship 2 rows of one patch, with the identifier columns of PROVIDER_IDS among their columns.

    Returns
    -------
    pandas.DataFrame
        The same rows in ascending order of halo_id and then galaxy_id. Each row keeps its index label.

    Notes
    -----
    The sort is stable. The last key of a lexical sort is the first identifier.
    """
    keys = [table[column].to_numpy() for column in reversed(IDENTIFIERS)]
    return table.iloc[np.lexsort(keys)]


def read_raw(
    name: str,
    root: str | Path,
    config: SimpleNamespace,
    patch: int | None = None,
) -> pd.DataFrame:
    """Read every row of the requested patches from manifest-verified sources.

    Arguments
    ---------
    name : str
        Catalogue key, flagship or diffsky.
    root : str | Path
        Data root containing the raw acquisition files.
    config : types.SimpleNamespace
        Configuration identifying the Diffsky release, patches and shell steps.
    patch : int | None, default None
        Configured patch to read. None reads every patch in settings order.

    Returns
    -------
    pandas.DataFrame
        Raw columns with a new index from zero and patches in settings order. The Flagship 2 rows of each patch are in ascending order of halo_id and then galaxy_id, the columns of PROVIDER_IDS. The Diffsky rows keep the order of their files, with the shells in ascending step order within each patch.

    Raises
    ------
    ValueError
        The catalogue name is unknown, the patch is absent from the settings, Diffsky is configured with an unsupported release or shell list, or a raw file fails checksum verification.

    Notes
    -----
    The Flagship 2 data query names no order, and the noise of a patch is drawn in row order with one generator, so the photometry would depend on the order in which CosmoHub returned the rows. Each patch is therefore sorted within itself by its identifiers, with sort_flagship_rows, before anything is drawn. Diffsky is read in the order of its files, which no service decides.
    """
    if name == "diffsky":
        check_diffsky(config)
    paths = raw_paths(name, root, config, patch)
    for path in paths:
        if verified_entry(path.with_name("manifest.json"), path) is None:
            raise ValueError(
                f"Unverified raw file: {path}. Run python scripts/acquisition/status.py."
            )
    if name != "flagship":
        return pd.concat([pd.read_parquet(path) for path in paths], ignore_index=True)
    
    # Sort each patch within itself.
    tables = [sort_flagship_rows(pd.read_parquet(path)) for path in paths]
    if len(tables) == 1:
        return tables[0].reset_index(drop=True)
    return pd.concat(tables, ignore_index=True)


def _frame(
    raw: pd.DataFrame,
    name: str,
    values: dict[str, pd.Series | NDArray | float | bool],
) -> pd.DataFrame:
    """Build the typed harmonised frame on the index of the raw table.

    Arguments
    ---------
    raw : pandas.DataFrame
        Raw rows supplying the output index.
    name : str
        Catalogue key determining the schema.
    values : dict[str, pandas.Series | numpy.ndarray | float | bool]
        Values by harmonised column name. Arrays and series have one value per raw row, while scalars fill the whole column.

    Returns
    -------
    pandas.DataFrame
        Harmonised columns in schema order and with the schema's dtypes, before assigning the internal row ID.
    """
    types = harmonised_columns(name)
    del types["id"]
    return pd.DataFrame(values, index=raw.index, columns=list(types)).astype(types)


def _ab_magnitude(flux: ArrayLike) -> NDArray[np.float64] | np.float64:
    """Convert cgs flux density to AB magnitude.

    Arguments
    ---------
    flux : numpy.typing.ArrayLike
        Flux density in erg s⁻¹ cm⁻² Hz⁻¹, supplied as a scalar or an array.

    Returns
    -------
    numpy.typing.NDArray[numpy.float64] | numpy.float64
        AB magnitudes in mag with the input shape.
    """
    with np.errstate(divide="ignore", invalid="ignore"):
        return -2.5 * np.log10(np.asarray(flux, dtype=np.float64)) - 48.6


def harmonise_flagship(raw: pd.DataFrame, h: float) -> pd.DataFrame:
    """Convert cgs Flagship fluxes, radii and h-scaled stellar masses.

    Arguments
    ---------
    raw : pandas.DataFrame
        Flagship galaxy rows with coordinates in degrees, half-light radii in arcseconds and cgs flux densities.
    h : float
        Dimensionless Hubble parameter used to convert the stored stellar masses to solar masses, flagship.h in the settings.

    Returns
    -------
    pandas.DataFrame
        Harmonised rows with AB magnitudes, half-light axes in arcseconds and log₁₀ stellar masses in solar units.

    Raises
    ------
    ValueError
        A bulge-only row assigns some flux to the disk or lacks a valid bulge fraction, or a contributing component has invalid axes.
    """
    a_disk, a_bulge = raw["disk_r50"], raw["bulge_r50"]
    b_disk = a_disk * raw["disk_axis_ratio"]
    b_bulge = a_bulge * raw["bulge_axis_ratio"]
    fraction = raw["bulge_fraction"]
    bulge_only = raw["dominant_shape"].eq(0)
    if (bulge_only & ~fraction.eq(1).fillna(False)).any():
        raise ValueError(
            "Flagship 2 bulge-only rows (dominant_shape = 0) require bulge_fraction = 1 "
            "for both the photometric aperture and the second-moment radius."
        )
    a_hl, b_hl = combine_axes(
        a_disk,
        b_disk,
        a_bulge,
        b_bulge,
        fraction,
        bulge_only=bulge_only,
    )
    
    # Convert source fluxes and map provider names to the common columns.
    return _frame(raw, "flagship", {
        "halo_id": raw["halo_id"],
        "galaxy_id": raw["galaxy_id"],
        "ra": raw["ra_gal"],
        "dec": raw["dec_gal"],
        "z_true": raw["true_redshift_gal"],
        "z_obs": raw["observed_redshift_gal"],
        **{
            f"mag_{band}": _ab_magnitude(raw[f"lsst_{band}_el_model3_ext"])
            for band in BANDS
        },
        "a_disk": a_disk,
        "b_disk": b_disk,
        "a_bulge": a_bulge,
        "b_bulge": b_bulge,
        "bulge_frac": fraction,
        "a_hl": a_hl,
        "b_hl": b_hl,
        "log_mstar": raw["log_stellar_mass"] - 2 * np.log10(h),
        "is_central": raw["kind"].eq(0),
        "is_synthetic": False,
        "p_merge": np.nan,
        "random_index": raw["random_index"],
    })


def harmonise_diffsky(raw: pd.DataFrame, cosmology: FLRW) -> pd.DataFrame:
    """Convert Diffsky's intrinsic magnitudes, stellar masses and flux-weighted sizes.

    Arguments
    ---------
    raw : pandas.DataFrame
        Diffsky galaxy rows with coordinates in degrees, projected component radii in kpc and intrinsic AB magnitudes in mag.
    cosmology : astropy.cosmology.FLRW
        Cosmology supplying angular-diameter distances for the size conversion.

    Returns
    -------
    pandas.DataFrame
        Harmonised rows with AB magnitudes, half-light axes in arcseconds and repeatable sampling values from the provider IDs.
    """
    redshift = raw["redshift_true"]
    a_disk, b_disk = diffsky_axes(
        raw["r50_disk_2d"],
        raw["alpha_disk"],
        raw["beta_disk"],
        redshift,
        cosmology,
    )
    a_bulge, b_bulge = diffsky_axes(
        raw["r50_bulge_2d"],
        raw["alpha_bulge"],
        raw["beta_bulge"],
        redshift,
        cosmology,
    )
    fraction = bulge_flux_fraction(
        raw["lsst_i_bulge_unlensed"],
        raw["lsst_i_disk_unlensed"],
        raw["lsst_i_knots_unlensed"],
    )
    a_hl, b_hl = combine_axes(a_disk, b_disk, a_bulge, b_bulge, fraction)
    
    # Map provider columns and hash IDs for deterministic sampling.
    return _frame(raw, "diffsky", {
        "gal_id": raw["gal_id"],
        "ra": raw["ra"],
        "dec": raw["dec"],
        "z_true": redshift,
        "z_obs": raw["redshift_obs"],
        **{f"mag_{band}": raw[f"lsst_{band}_unlensed"] for band in BANDS},
        "a_disk": a_disk,
        "b_disk": b_disk,
        "a_bulge": a_bulge,
        "b_bulge": b_bulge,
        "bulge_frac": fraction,
        "a_hl": a_hl,
        "b_hl": b_hl,
        "log_mstar": raw["logsm_obs"],
        "is_central": raw["central"].eq(1),
        "is_synthetic": raw["is_synthetic"],
        "p_merge": raw["p_merge"],
        "random_index": uniform_from_id(raw["gal_id"]),
    })


def harmonise(name: str, raw: pd.DataFrame, config: SimpleNamespace) -> pd.DataFrame:
    """Harmonise a catalogue without reordering it and add its row numbers.

    Arguments
    ---------
    name : str
        Catalogue key, flagship or diffsky.
    raw : pandas.DataFrame
        Original galaxy rows with the provider's raw columns.
    config : types.SimpleNamespace
        Configuration with the Flagship mass scaling or the Diffsky cosmology.

    Returns
    -------
    pandas.DataFrame
        Common typed columns for each original row, with a consecutive integer ID.

    Raises
    ------
    ValueError
        The catalogue name is unknown or the source values fail conversion.
    """
    if name == "flagship":
        table = harmonise_flagship(raw, h=config.flagship.h)
    elif name == "diffsky":
        cosmology = FlatLambdaCDM(H0=config.diffsky.h0, Om0=config.diffsky.omega_m)
        table = harmonise_diffsky(raw, cosmology)
    else:
        raise ValueError(f"Unknown catalogue: {name}")
    table.insert(0, "id", np.arange(len(table), dtype=np.int64))
    return table


def validate_harmonised(table: pd.DataFrame, name: str) -> None:
    """Check the typed schema, finite values, axis order and unique identifiers.

    Arguments
    ---------
    table : pandas.DataFrame
        Harmonised galaxy rows to validate.
    name : str
        Catalogue key used for the schema and the provider ID columns.

    Raises
    ------
    ValueError
        The catalogue is unknown or the table fails a schema, value or identifier check.
    """
    types = harmonised_columns(name)
    if list(table.columns) != list(types) or any(
        table[column].dtype != dtype for column, dtype in types.items()
    ):
        raise ValueError(
            "The harmonised columns and types do not match the approved schema"
        )
    
    # Require finite photometry, redshift and combined half-light axes.
    for column in _FINITE_COLUMNS:
        if not np.isfinite(table[column]).all():
            raise ValueError(f"Nonfinite harmonised values in {column}")
    if (table["b_hl"] > table["a_hl"]).any():
        raise ValueError("A harmonised half-light minor axis exceeds its major axis")
    
    # Check both internal row IDs and the provider IDs for duplicates.
    if not table["id"].is_unique:
        raise ValueError("Harmonised id values must be distinct")
    identifiers = list(PROVIDER_IDS[name])
    if table.duplicated(identifiers).any():
        raise ValueError(
            f"Harmonised {', '.join(identifiers)} identifiers must be distinct"
        )
