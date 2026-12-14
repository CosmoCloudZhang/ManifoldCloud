"""Locate the repository folders, load and check the catalogue settings and resolve the data root."""

import os
import tomllib
from math import isfinite
from operator import le, lt
from pathlib import Path
from types import SimpleNamespace
from typing import Any

# The package is installed in editable mode, so these folders sit beside it.
REPOSITORY = Path(__file__).resolve().parents[2]
CONFIG_DIR = REPOSITORY / "config"
OUTPUTS = REPOSITORY / "outputs"
DEFAULT_DATA_ROOT = OUTPUTS / "data"
DATA_ROOT_ENV = "MANIFOLDCLOUD_DATA_ROOT"
DEFAULTS_ONLY_ENV = "MANIFOLDCLOUD_DEFAULTS_ONLY"
DATA_ROOT_HELP = "Choose another folder with --data-root, MANIFOLDCLOUD_DATA_ROOT, or data_root in config/local.toml."

# Build, patches and complete shell membership for the measured source sizes, counts and depths. Changing the settings alone cannot establish new reference values.
DIFFSKY_REFERENCE = (
    "lsst_dp2_10_22_2026",
    (14, 13),
    (
        97, 100, 102, 105, 107, 110, 113, 116, 119, 121, 124, 127, 131, 134, 137,
        141, 144, 148, 151, 155, 159, 163, 167, 171, 176, 180, 184, 189, 194, 198,
        203, 208, 213, 219, 224, 230, 235, 241, 247, 253, 259, 266, 272, 279, 286,
        293, 300, 307, 315, 323, 331, 338, 347, 355, 365, 373, 382, 392, 401, 411,
        421, 432, 442, 453, 464, 475, 487,
    ),
)
# Flagship verification requires a count at the acquisition limit and a complete sample to the density reference limit.
FLAGSHIP_COUNT_CUTS = (26.5, 25.5, 25.3, 24.5, 24.1)
FLAGSHIP_REFERENCE_CUT = 25.3


def _merge(defaults: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
    """Apply local settings to a copy of the defaults, recursing into tables.

    Arguments
    ---------
    defaults : dict[str, Any]
        Base values from the default TOML table.
    overrides : dict[str, Any]
        Local values that replace or extend the defaults.

    Returns
    -------
    dict[str, Any]
        Merged settings with local values taking precedence.
    """
    result = dict(defaults)
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            value = _merge(result[key], value)
        result[key] = value
    return result


def _namespace(settings: dict[str, Any]) -> SimpleNamespace:
    """Expose the settings and their nested tables as attributes.

    Arguments
    ---------
    settings : dict[str, Any]
        Settings keyed by TOML field name.

    Returns
    -------
    SimpleNamespace
        Settings with each nested dictionary converted to a namespace.
    """
    return SimpleNamespace(**{
        key: _namespace(value) if isinstance(value, dict) else value
        for key, value in settings.items()
    })


def _setting(config: SimpleNamespace, name: str) -> Any:
    """Read a setting by its dotted name.

    Arguments
    ---------
    config : SimpleNamespace
        Settings accessible by attribute.
    name : str
        Table and key joined by a full stop, such as flagship.h.

    Returns
    -------
    Any
        Value of the setting, or None when the table or the key is absent.
    """
    value = config
    for key in name.split("."):
        value = getattr(value, key, None)
    return value


def _finite(value: Any) -> bool:
    """Tell whether a setting is a finite number.

    Arguments
    ---------
    value : Any
        Value of a setting.

    Returns
    -------
    bool
        True for an integer or a float that is neither infinite nor NaN. A truth value is not a number here.
    """
    number = isinstance(value, (int, float)) and not isinstance(value, bool)
    return number and isfinite(value)


def check_diffsky(config: SimpleNamespace, patch: int | None = None) -> None:
    """Require the measured Diffsky build and every shell of each chosen patch.

    Arguments
    ---------
    config : SimpleNamespace
        Settings with the catalogue name, patch numbers and simulation steps.
    patch : int | None, default None
        Patch being processed. None checks the settings alone.

    Raises
    ------
    ValueError
        The build or patches lack reference values, the patch is absent from the settings, or the steps omit, add or repeat a shell.
    """
    catalogue, measured_patches, measured_steps = DIFFSKY_REFERENCE
    if _setting(config, "diffsky.catalogue") != catalogue:
        raise ValueError(f"diffsky.catalogue must be the measured build {catalogue}.")
    patches = _setting(config, "diffsky.patches")
    if (
        not isinstance(patches, (list, tuple))
        or not patches
        or any(type(number) is not int for number in patches)
        or not set(patches) <= set(measured_patches)
        or len(set(patches)) != len(patches)
    ):
        raise ValueError(
            "diffsky.patches must name one or more distinct patches with reference "
            f"values from {measured_patches}. Got {patches!r}."
        )
    if patch is not None and (type(patch) is not int or patch not in patches):
        raise ValueError(f"Patch {patch} is not in diffsky.patches.")
    steps = _setting(config, "diffsky.steps")
    if (
        not isinstance(steps, (list, tuple))
        or len(steps) != len(measured_steps)
        or any(type(step) is not int for step in steps)
        or set(steps) != set(measured_steps)
    ):
        raise ValueError(
            f"diffsky.steps must include each of the {len(measured_steps)} shells "
            f"of {catalogue} exactly once. Restore the steps in config/default.toml."
        )


def check_settings(config: SimpleNamespace) -> None:
    """Check the ranges of the numeric settings that the conversions and cuts rely on.

    Arguments
    ---------
    config : SimpleNamespace
        Merged settings accessible by attribute. A setting that is absent is not tested.

    Raises
    ------
    ValueError
        The first setting that breaks its rule, named with its value and the rule.

    Notes
    -----
    A value such as flagship.h = 0 would give infinite masses that pass the checks of the conversion, so the ranges are tested when the settings are loaded. The acquisition limit must support the Flagship count and density checks. The Rubin Year 1 reference distribution requires a nonnegative lower redshift. Paired limits are compared when both are present.
    """
    rules = (
        (
            "finite and positive",
            lambda value: value > 0,
            (
                "flagship.h",
                "diffsky.h0",
                "diffsky.area_deg2",
                "source.shape_noise_max",
            ),
        ),
        (
            "finite, above 0 and below 1",
            lambda value: 0 < value < 1,
            ("diffsky.omega_m",),
        ),
        (
            "finite",
            lambda value: True,
            (
                "cuts.preselection_i",
                "cuts.year1_i",
                "selection.i_min",
                "selection.z_max",
            ),
        ),
        (
            "finite and not negative",
            lambda value: value >= 0,
            ("selection.z_min", "selection.snr_min", "selection.resolution_min"),
        ),
    )
    for rule, allowed, names in rules:
        for name in names:
            value = _setting(config, name)
            if value is not None and not (_finite(value) and allowed(value)):
                raise ValueError(
                    f"Setting {name} = {value} is not allowed: it must be {rule}."
                )
    
    # A Flagship query must support both the row count and the density check.
    limit = _setting(config, "cuts.preselection_i")
    supported = [cut for cut in FLAGSHIP_COUNT_CUTS if cut >= FLAGSHIP_REFERENCE_CUT]
    if limit is not None and limit not in supported:
        raise ValueError(
            f"Setting cuts.preselection_i = {limit} is not allowed: it must be one "
            f"of {supported} for the Flagship count and density checks."
        )

    # Compare the pairs of settings that must keep their order.
    pairs = (
        ("cuts.year1_i", "not exceed", le, "cuts.preselection_i"),
        ("selection.i_min", "be below", lt, "cuts.year1_i"),
        ("selection.z_min", "be below", lt, "selection.z_max"),
    )
    for name, rule, ordered, other in pairs:
        value, limit = _setting(config, name), _setting(config, other)
        if value is not None and limit is not None and not ordered(value, limit):
            raise ValueError(
                f"Setting {name} = {value} is not allowed: it must {rule} {other} = {limit}."
            )


def load(config_dir: str | Path | None = None) -> SimpleNamespace:
    """Return defaults recursively overridden by local settings, if present.

    Arguments
    ---------
    config_dir : str | Path | None, default None
        Folder containing default.toml and, optionally, local.toml. None selects the repository's config folder and skips local.toml if MANIFOLDCLOUD_DEFAULTS_ONLY is non-empty. An explicit folder includes its local.toml if present, regardless of that variable.

    Returns
    -------
    SimpleNamespace
        Merged configuration accessible by attribute.

    Raises
    ------
    ValueError
        A merged setting lies outside its range, as check_settings tests.
    """
    directory = Path(config_dir) if config_dir is not None else CONFIG_DIR
    with (directory / "default.toml").open("rb") as stream:
        settings = tomllib.load(stream)
    local = directory / "local.toml"
    read_local = config_dir is not None or not os.environ.get(DEFAULTS_ONLY_ENV)
    if read_local and local.is_file():
        with local.open("rb") as stream:
            settings = _merge(settings, tomllib.load(stream))
    config = _namespace(settings)
    check_settings(config)
    return config


def resolve_data_root(
    argument: str | Path | None = None,
    config: SimpleNamespace | None = None,
) -> Path:
    """Prefer the CLI, the environment, then TOML; otherwise use outputs/data.

    Arguments
    ---------
    argument : str | Path | None, default None
        Explicit data folder from the command line. None lets the environment or settings select it.
    config : SimpleNamespace | None, default None
        Settings that can specify a data_root attribute. None loads the default and local TOML files.

    Returns
    -------
    Path
        Resolved data folder. The default folder is created on first use.

    Raises
    ------
    ValueError
        The explicitly chosen folder does not exist or is not a directory.
    """
    config = load() if config is None else config
    value = (
        argument
        or os.environ.get(DATA_ROOT_ENV)
        or getattr(config, "data_root", None)
    )
    if not value:
        DEFAULT_DATA_ROOT.mkdir(parents=True, exist_ok=True)
        return DEFAULT_DATA_ROOT
    root = Path(value).expanduser().resolve()
    if not root.is_dir():
        raise ValueError(
            f"Data root is not an existing directory: {root}. {DATA_ROOT_HELP}"
        )
    return root
