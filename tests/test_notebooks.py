"""Check notebook storage, public Python names and selected example cells."""

import ast
import json
from importlib import import_module
from pathlib import Path
from unittest.mock import Mock

import pandas as pd
import pytest
from matplotlib.figure import Figure

from manifoldcloud.catalogue.build import write_catalogue
from manifoldcloud.core.config import load

NOTEBOOK_ROOT = Path(__file__).resolve().parents[1] / "notebooks"
NOTEBOOKS = (
    "acquisition/dataset.ipynb",
    "analysis/groups.ipynb",
    "analysis/settings.ipynb",
    "catalogue/harmonisation.ipynb",
    "catalogue/noise.ipynb",
    "catalogue/selection.ipynb",
    "catalogue/validation.ipynb",
)


def _private(name: str) -> bool:
    """Tell whether a name begins with exactly one underscore."""
    return name.startswith("_") and not name.startswith("__")


def _check_imports_and_attributes(source: str, location: str) -> None:
    """Check that package imports exist and that cells only read public names."""
    for node in ast.walk(ast.parse(source, filename=location)):
        if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load):
            assert not _private(node.attr), f"{location} reads {node.attr}"
        elif isinstance(node, ast.Import):
            for alias in node.names:
                parts = alias.name.split(".")
                if parts[0] == "manifoldcloud":
                    assert not any(map(_private, parts)), (
                        f"{location} imports {alias.name}"
                    )
                    import_module(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            parts = node.module.split(".")
            if parts[0] == "manifoldcloud":
                assert not any(map(_private, parts)), (
                    f"{location} imports from {node.module}"
                )
                names = [alias.name for alias in node.names]
                for name in names:
                    assert not _private(name), f"{location} imports {name}"
                module = __import__(node.module, fromlist=names)
                for name in names:
                    assert hasattr(module, name), f"{location} imports an absent name {name}"


@pytest.mark.parametrize("notebook", NOTEBOOKS)
def test_notebook_uses_the_stored_form_and_public_names(notebook: str) -> None:
    """A stored notebook has canonical JSON, no outputs and valid public names.

    Arguments
    ---------
    notebook : str
        Required notebook path relative to the notebook directory.
    """
    contents = (NOTEBOOK_ROOT / notebook).read_bytes()
    parsed = json.loads(contents)
    canonical = json.dumps(parsed, indent=4, sort_keys=True, ensure_ascii=False) + "\n"
    assert contents == canonical.encode("utf-8")
    
    for cell in parsed["cells"]:
        if cell["cell_type"] == "code":
            location = f"{notebook}:{cell['id']}"
            assert cell["outputs"] == [], f"{location} has stored outputs"
            assert cell["execution_count"] is None, f"{location} has an execution count"
            _check_imports_and_attributes("".join(cell["source"]), location)


@pytest.mark.parametrize("configured", [0.1, 0.2])
def test_validation_shows_the_configured_resolution_limit(
    tmp_path: Path,
    configured: float,
) -> None:
    """The table and both panels include the configured limit exactly once.

    Arguments
    ---------
    configured : float
        Minimum squared size ratio, either a standard trial or an additional limit.
    """
    notebook = NOTEBOOK_ROOT / "catalogue/validation.ipynb"
    cells = {
        cell["id"]: "".join(cell["source"])
        for cell in json.loads(notebook.read_bytes())["cells"]
    }
    config = load()
    config.selection.resolution_min = configured
    table = pd.DataFrame(
        {
            "z_true": [0.5, 0.8],
            "mag_i_obs": [20.0, 21.0],
            "snr": [12.0, 15.0],
            "resolution": [0.15, 1.1],
            "is_synthetic": [False, False],
        }
    )
    path = tmp_path / "example.hdf5"
    write_catalogue(path, table, {})
    figure = Figure()
    plots = Mock()
    plots.subplots.return_value = (figure, figure.subplots(1, 2))
    namespace = {
        "config": config,
        "paths": {"flagship": path, "diffsky": path},
        "z_min": config.selection.z_min,
        "z_max": config.selection.z_max,
    }
    exec(cells["validation-imports"], namespace)
    namespace["plt"] = plots
    for cell in (
        "sensitivity-table",
        "redshift-histogram",
        "resolution-curves",
        "resolution-figure",
    ):
        exec(cells[cell], namespace)
    expected = {0.1, 0.5, 1.0, configured}
    limits = namespace["resolution_results"].index.get_level_values("Limit on η")
    assert len(limits) == 2 * len(expected)
    assert set(map(float, limits)) == expected
    for axis in figure.axes:
        assert len(axis.patches) == len(expected)
        assert len({curve.get_linestyle() for curve in axis.patches}) == len(expected)
        solid = [p.get_label() for p in axis.patches if p.get_linestyle() == "-"]
        assert solid == [rf"$\eta > {configured:g}$"]
