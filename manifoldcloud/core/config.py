"""Locate the repository folders, load the catalogue settings and resolve the data root."""

import os
import tomllib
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
    """
    directory = Path(config_dir) if config_dir is not None else CONFIG_DIR
    with (directory / "default.toml").open("rb") as stream:
        settings = tomllib.load(stream)
    local = directory / "local.toml"
    read_local = config_dir is not None or not os.environ.get(DEFAULTS_ONLY_ENV)
    if read_local and local.is_file():
        with local.open("rb") as stream:
            settings = _merge(settings, tomllib.load(stream))
    return _namespace(settings)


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
