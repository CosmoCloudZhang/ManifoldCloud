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
    A value such as flagship.h = 0 would give infinite masses that pass the checks of the conversion, so the ranges are tested when the settings are loaded. The rules for one setting are tested first, in this order: flagship.h, diffsky.h0, diffsky.area_deg2 and source.shape_noise_max are finite and positive; diffsky.omega_m is finite, above 0 and below 1; cuts.preselection_i, cuts.year1_i, selection.i_min, selection.z_min and selection.z_max are finite; selection.snr_min and selection.resolution_min are finite and not negative. Then cuts.year1_i must not exceed cuts.preselection_i, selection.i_min must be below cuts.year1_i and selection.z_min must be below selection.z_max, each where both settings are present.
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
                "selection.z_min",
                "selection.z_max",
            ),
        ),
        (
            "finite and not negative",
            lambda value: value >= 0,
            ("selection.snr_min", "selection.resolution_min"),
        ),
    )
    for rule, allowed, names in rules:
        for name in names:
            value = _setting(config, name)
            if value is not None and not (_finite(value) and allowed(value)):
                raise ValueError(
                    f"Setting {name} = {value} is not allowed: it must be {rule}."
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
