"""Check the stored form and public Python names of the example notebooks."""

import ast
import json
from importlib import import_module
from pathlib import Path

import pytest

NOTEBOOK_ROOT = Path(__file__).resolve().parents[1] / "notebooks"
NOTEBOOKS = (
    "acquisition/dataset.ipynb",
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
