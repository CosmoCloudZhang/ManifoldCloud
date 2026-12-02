"""Read and convert raw Flagship and Diffsky galaxies to common columns and units."""

import numpy as np
import pandas as pd
from astropy.cosmology import FlatLambdaCDM

from manifoldcloud.acquisition.fetch_diffsky import diffsky_folder
from manifoldcloud.acquisition.fetch_flagship import flagship_folder
from manifoldcloud.catalogue.sizes import (
    bulge_flux_fraction,
    combine_axes,
    diffsky_axes,
)
from manifoldcloud.core.provenance import verified_entry
from manifoldcloud.core.sampling import uniform_from_id

CATALOGUES = ("flagship", "diffsky")
BANDS = tuple("ugrizy")
MAG_COLUMNS = [f"mag_{band}" for band in BANDS]
_PROVIDER_IDS = {"flagship": ("halo_id", "galaxy_id"), "diffsky": ("gal_id",)}
_COMMON_COLUMNS = {
    "ra": np.float64, "dec": np.float64,
    "z_true": np.float32, "z_obs": np.float32,
    **dict.fromkeys(MAG_COLUMNS, np.float32),
    "a_disk": np.float32, "b_disk": np.float32,
    "a_bulge": np.float32, "b_bulge": np.float32,
    "bulge_frac": np.float32, "a_hl": np.float32, "b_hl": np.float32,
    "log_mstar": np.float32, "is_central": np.bool_, "is_synthetic": np.bool_,
    "p_merge": np.float32, "random_index": np.float32,
}
_FINITE_COLUMNS = [*MAG_COLUMNS, "z_true", "a_hl", "b_hl"]


def harmonised_columns(name):
    """Return the ordered names and NumPy types of the harmonised columns."""
    if name not in CATALOGUES:
        raise ValueError(f"Unknown catalogue: {name}")
    return {"id": np.int64, **dict.fromkeys(_PROVIDER_IDS[name], np.int64), **_COMMON_COLUMNS}


def raw_paths(name, root, config):
    """Return the raw Parquet paths in the catalogue's original order."""
    if name == "flagship":
        return [flagship_folder(root) / "flagship.parquet"]
    if name != "diffsky":
        raise ValueError(f"Unknown catalogue: {name}")
    folder = diffsky_folder(root, config)
    return [folder / f"shell_{step}.parquet" for step in sorted(config.diffsky.steps)]


def read_raw(name, root, config):
    """Read every row of a catalogue from its manifest-verified sources."""
    paths = raw_paths(name, root, config)
    for path in paths:
        if verified_entry(path.with_name("manifest.json"), path) is None:
            raise ValueError(f"Unverified raw file: {path}. Run python scripts/acquisition/status.py.")
    if name == "flagship":
        return pd.read_parquet(paths[0])
    return pd.concat([pd.read_parquet(path) for path in paths], ignore_index=True)


def _frame(raw, name, values):
    types = harmonised_columns(name)
    del types["id"]
    return pd.DataFrame(values, index=raw.index, columns=list(types)).astype(types)


def _ab_magnitude(flux):
    with np.errstate(divide="ignore", invalid="ignore"):
        return -2.5 * np.log10(np.asarray(flux, dtype=np.float64)) - 48.6


def harmonise_flagship(raw, h=0.67):
    """Convert cgs Flagship fluxes, radii and h-scaled stellar masses."""
    a_disk, a_bulge = raw["disk_r50"], raw["bulge_r50"]
    b_disk = a_disk * raw["disk_axis_ratio"]
    b_bulge = a_bulge * raw["bulge_axis_ratio"]
    fraction = raw["bulge_fraction"]
    a_hl, b_hl = combine_axes(a_disk, b_disk, a_bulge, b_bulge, fraction,
                               bulge_only=raw["dominant_shape"].eq(0))
    return _frame(raw, "flagship", {
        "halo_id": raw["halo_id"], "galaxy_id": raw["galaxy_id"],
        "ra": raw["ra_gal"], "dec": raw["dec_gal"],
        "z_true": raw["true_redshift_gal"], "z_obs": raw["observed_redshift_gal"],
        **{f"mag_{band}": _ab_magnitude(raw[f"lsst_{band}_el_model3_ext"]) for band in BANDS},
        "a_disk": a_disk, "b_disk": b_disk, "a_bulge": a_bulge, "b_bulge": b_bulge,
        "bulge_frac": fraction, "a_hl": a_hl, "b_hl": b_hl,
        "log_mstar": raw["log_stellar_mass"] - 2 * np.log10(h),
        "is_central": raw["kind"].eq(0), "is_synthetic": False,
        "p_merge": np.nan, "random_index": raw["random_index"],
    })


def harmonise_diffsky(raw, cosmology):
    """Convert Diffsky's intrinsic magnitudes, stellar masses and flux-weighted sizes."""
    redshift = raw["redshift_true"]
    a_disk, b_disk = diffsky_axes(raw["r50_disk_2d"], raw["alpha_disk"], raw["beta_disk"], redshift, cosmology)
    a_bulge, b_bulge = diffsky_axes(raw["r50_bulge_2d"], raw["alpha_bulge"], raw["beta_bulge"], redshift, cosmology)
    fraction = bulge_flux_fraction(raw["lsst_i_bulge_unlensed"], raw["lsst_i_disk_unlensed"],
                                  raw["lsst_i_knots_unlensed"])
    a_hl, b_hl = combine_axes(a_disk, b_disk, a_bulge, b_bulge, fraction)
    return _frame(raw, "diffsky", {
        "gal_id": raw["gal_id"], "ra": raw["ra"], "dec": raw["dec"],
        "z_true": redshift, "z_obs": raw["redshift_obs"],
        **{f"mag_{band}": raw[f"lsst_{band}_unlensed"] for band in BANDS},
        "a_disk": a_disk, "b_disk": b_disk, "a_bulge": a_bulge, "b_bulge": b_bulge,
        "bulge_frac": fraction, "a_hl": a_hl, "b_hl": b_hl,
        "log_mstar": raw["logsm_obs"], "is_central": raw["central"].eq(1),
        "is_synthetic": raw["is_synthetic"], "p_merge": raw["p_merge"],
        "random_index": uniform_from_id(raw["gal_id"]),
    })


def harmonise(name, raw, config):
    """Harmonise a catalogue without reordering it and add its row numbers."""
    if name == "flagship":
        table = harmonise_flagship(raw, h=config.flagship.h)
    elif name == "diffsky":
        cosmology = FlatLambdaCDM(H0=config.diffsky.h0, Om0=config.diffsky.omega_m)
        table = harmonise_diffsky(raw, cosmology)
    else:
        raise ValueError(f"Unknown catalogue: {name}")
    table.insert(0, "id", np.arange(len(table), dtype=np.int64))
    return table


def validate_harmonised(table, name):
    """Check the typed schema, finite values, axis order and unique identifiers."""
    types = harmonised_columns(name)
    if list(table.columns) != list(types) or any(table[column].dtype != dtype for column, dtype in types.items()):
        raise ValueError("The harmonised columns and types do not match the approved schema")

    for column in _FINITE_COLUMNS:
        if not np.isfinite(table[column]).all():
            raise ValueError(f"Nonfinite harmonised values in {column}")
    if (table["b_hl"] > table["a_hl"]).any():
        raise ValueError("A harmonised half-light minor axis exceeds its major axis")
    if not table["id"].is_unique:
        raise ValueError("Harmonised id values must be distinct")
    identifiers = list(_PROVIDER_IDS[name])
    if table.duplicated(identifiers).any():
        raise ValueError(f"Harmonised {', '.join(identifiers)} identifiers must be distinct")
