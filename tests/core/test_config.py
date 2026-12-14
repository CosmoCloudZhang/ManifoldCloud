"""Check overrides and data-root resolution without touching local configuration."""

import os
import socket
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from manifoldcloud.core.config import (
    DATA_ROOT_ENV,
    DEFAULT_DATA_ROOT,
    DEFAULTS_ONLY_ENV,
    DIFFSKY_REFERENCE,
    REPOSITORY,
    check_diffsky,
    check_settings,
    load,
    resolve_data_root,
)


def test_root_priority(tmp_path: Path) -> None:
    """The command line takes precedence over the environment and local settings."""
    cli, environment, local = (tmp_path / name for name in ("cli", "env", "local"))
    for path in (cli, environment, local):
        path.mkdir()
    config = SimpleNamespace(data_root=str(local))
    with patch.dict("os.environ", {DATA_ROOT_ENV: str(environment)}, clear=True):
        assert resolve_data_root(cli, config) == cli
        assert resolve_data_root(config=config) == environment
    with patch.dict("os.environ", {}, clear=True):
        assert resolve_data_root(config=config) == local
        with pytest.raises(
            ValueError,
            match="existing directory.*--data-root.*MANIFOLDCLOUD_DATA_ROOT.*config/local.toml",
        ):
            resolve_data_root(tmp_path / "missing", config)


def test_default_root_is_outputs_data_and_is_created(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Data-root resolution creates the default folder under outputs."""
    assert (REPOSITORY / "pyproject.toml").is_file()
    assert DEFAULT_DATA_ROOT == REPOSITORY / "outputs" / "data"
    default = tmp_path / "outputs" / "data"
    monkeypatch.setattr("manifoldcloud.core.config.DEFAULT_DATA_ROOT", default)
    with patch.dict("os.environ", {}, clear=True):
        assert resolve_data_root(config=SimpleNamespace()) == default
    assert default.is_dir()


def test_local_toml_merge(tmp_path: Path) -> None:
    """Local TOML overrides its named settings and preserves other defaults."""
    (tmp_path / "default.toml").write_text(
        "[diffsky]\nlocation='remote'\nsteps=[487]\n",
    )
    (tmp_path / "local.toml").write_text(
        "data_root='/catalogues'\n[diffsky]\nlocation='local'\n",
    )
    config = load(tmp_path)
    assert Path(config.data_root) == Path("/catalogues")
    assert config.diffsky.location == "local"
    assert config.diffsky.steps == [487]


def test_defaults_only_leaves_explicit_config_folders_alone(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The defaults-only switch skips overrides in the repository folder."""
    (tmp_path / "default.toml").write_text("[diffsky]\npatches = [14, 13]\n")
    (tmp_path / "local.toml").write_text("[diffsky]\npatches = [14]\n")
    monkeypatch.setattr("manifoldcloud.core.config.CONFIG_DIR", tmp_path)
    monkeypatch.setenv(DEFAULTS_ONLY_ENV, "1")
    assert load().diffsky.patches == [14, 13]
    assert load(tmp_path).diffsky.patches == [14]
    monkeypatch.delenv(DEFAULTS_ONLY_ENV)
    assert load().diffsky.patches == [14]


@pytest.mark.parametrize(
    "settings, message",
    [
        (
            "[flagship]\nh = 0\n",
            "Setting flagship.h = 0 is not allowed: it must be finite and positive.",
        ),
        (
            "[diffsky]\nomega_m = 1.2\n",
            "Setting diffsky.omega_m = 1.2 is not allowed: "
            "it must be finite, above 0 and below 1.",
        ),
        (
            "[cuts]\nyear1_i = 27.0\npreselection_i = 26.5\n",
            "Setting cuts.year1_i = 27.0 is not allowed: "
            "it must not exceed cuts.preselection_i = 26.5.",
        ),
        (
            "[selection]\nz_min = 3.0\nz_max = 3.0\n",
            "Setting selection.z_min = 3.0 is not allowed: "
            "it must be below selection.z_max = 3.0.",
        ),
    ],
)
def test_load_refuses_a_setting_outside_its_range(
    tmp_path: Path,
    settings: str,
    message: str,
) -> None:
    """Loading names the setting, its value and the rule when default.toml or local.toml breaks a range.

    Arguments
    ---------
    settings : str
        TOML text with one setting, or one pair of settings, outside the allowed range.
    message : str
        Expected text of the error.
    """
    (tmp_path / "default.toml").write_text(settings)
    with pytest.raises(ValueError) as error:
        load(tmp_path)
    assert str(error.value) == message
    
    # The merged settings are tested, so an override in local.toml is refused as well.
    (tmp_path / "default.toml").write_text("[diffsky]\npatches = [14, 13]\n")
    assert load(tmp_path).diffsky.patches == [14, 13]
    (tmp_path / "local.toml").write_text(settings)
    with pytest.raises(ValueError) as error:
        load(tmp_path)
    assert str(error.value) == message


@pytest.mark.parametrize(
    "name, value, rule",
    [
        ("flagship.h", float("inf"), "be finite and positive"),
        ("diffsky.h0", -67.66, "be finite and positive"),
        ("diffsky.area_deg2", 0.0, "be finite and positive"),
        ("source.shape_noise_max", float("nan"), "be finite and positive"),
        ("diffsky.omega_m", 0, "be finite, above 0 and below 1"),
        ("diffsky.omega_m", 1.0, "be finite, above 0 and below 1"),
        ("cuts.preselection_i", float("inf"), "be finite"),
        ("cuts.year1_i", float("nan"), "be finite"),
        ("selection.i_min", float("-inf"), "be finite"),
        ("selection.z_min", "0.0", "be finite and not negative"),
        ("selection.z_min", -0.01, "be finite and not negative"),
        ("selection.z_max", True, "be finite"),
        ("selection.snr_min", -1.0, "be finite and not negative"),
        ("selection.resolution_min", -0.1, "be finite and not negative"),
        ("cuts.year1_i", 26.6, "not exceed cuts.preselection_i = 26.5"),
        ("selection.i_min", 24.1, "be below cuts.year1_i = 24.1"),
        ("selection.z_min", 3.5, "be below selection.z_max = 3.0"),
    ],
)
def test_check_settings_names_each_broken_rule(
    name: str,
    value: float | int | str | bool,
    rule: str,
) -> None:
    """Each rule refuses a value outside it and names the setting, the value and the rule.

    Arguments
    ---------
    name : str
        Table and key of the changed setting, joined by a full stop.
    value : float | int | str | bool
        Value outside the range of the setting.
    rule : str
        Rule as the message words it after "it must".
    """
    config = load()
    check_settings(config)
    table, key = name.split(".")
    setattr(getattr(config, table), key, value)
    with pytest.raises(ValueError) as error:
        check_settings(config)
    message = f"Setting {name} = {value} is not allowed: it must {rule}."
    assert str(error.value) == message


def test_check_settings_accepts_the_limits_and_absent_settings() -> None:
    """Values on the allowed side of each limit pass, and a setting that is absent is not tested."""
    config = load()
    config.selection.snr_min = 0
    config.selection.resolution_min = 0.0
    config.cuts.year1_i = config.cuts.preselection_i
    check_settings(config)
    del config.cuts.preselection_i
    config.cuts.year1_i = 30.0
    check_settings(config)
    check_settings(SimpleNamespace(diffsky=SimpleNamespace(patches=[14])))
    check_settings(SimpleNamespace())


@pytest.mark.parametrize("cut", [25.3, 25.5, 26.5])
def test_supported_acquisition_limits(cut: float) -> None:
    """The count limits that reach the density reference pass the settings check.

    Arguments
    ---------
    cut : float
        Acquisition limit in mag.
    """
    config = load()
    config.cuts.preselection_i = cut
    check_settings(config)


@pytest.mark.parametrize(
    "key, value",
    [
        ("catalogue", "another_build"),
        ("patches", []),
        ("patches", [14, 14]),
        ("patches", [13, 15]),
        ("patches", [14.0]),
        ("steps", []),
        ("steps", [487]),
        ("steps", [*DIFFSKY_REFERENCE[2], 487]),
        ("steps", [97, 97, *DIFFSKY_REFERENCE[2][2:]]),
        ("steps", [97, 101, *DIFFSKY_REFERENCE[2][2:]]),
        ("steps", [97.0, *DIFFSKY_REFERENCE[2][1:]]),
    ],
)
def test_diffsky_requires_the_measured_build_and_shells(key: str, value: object) -> None:
    """The reference check rejects a change of build, unmeasured patches and incorrect shell lists.

    Arguments
    ---------
    key : str
        Diffsky setting to change.
    value : object
        Invalid value, including step lists with the same length and endpoints.
    """
    config = load()
    setattr(config.diffsky, key, value)
    with pytest.raises(ValueError, match=rf"diffsky\.{key}"):
        check_diffsky(config)


def test_diffsky_accepts_either_patch_and_any_shell_order() -> None:
    """The order can change and a run on one patch still requires the whole patch."""
    config = load()
    config.diffsky.steps.reverse()
    for selected, other in ((13, 14), (14, 13)):
        config.diffsky.patches = [selected]
        check_diffsky(config, selected)
        with pytest.raises(ValueError, match="diffsky.patches"):
            check_diffsky(config, other)


def test_session_uses_defaults_and_refuses_remote_connections() -> None:
    """The test session reads only defaults and rejects a remote socket address."""
    assert os.environ[DEFAULTS_ONLY_ENV] == "1"
    with (
        socket.socket() as connection,
        pytest.raises(OSError, match="Tests run offline"),
    ):
        connection.connect(("192.0.2.1", 443))
