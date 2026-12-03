"""Apply the shared figure style and export figures as PDFs."""

import shutil
import tomllib
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import matplotlib as mpl
from matplotlib.figure import Figure

from manifoldcloud.core.config import CONFIG_DIR

STYLE_PATH = CONFIG_DIR / "figures.toml"
CATALOGUE_LABELS = {"flagship": "Flagship 2", "diffsky": "Diffsky"}
CATALOGUE_COLOURS = {"flagship": "darkcyan", "diffsky": "darkorange"}
# The stages in pipeline order. Their colours belong to neither catalogue.
STAGE_COLOURS = {
    "original": "darkblue",
    "observed": "darkmagenta",
    "sample": "darkred",
}


def _settings(config_path: str | Path) -> dict[str, Any]:
    """Read the figure settings from a TOML file.

    Arguments
    ---------
    config_path : str | Path
        Path to the figure settings.

    Returns
    -------
    dict[str, Any]
        Figure settings as TOML tables.
    """
    with Path(config_path).open("rb") as stream:
        return tomllib.load(stream)


def style_parameters(config_path: str | Path = STYLE_PATH) -> dict[str, Any]:
    """Translate the figure settings into Matplotlib parameters.

    Arguments
    ---------
    config_path : str | Path, default STYLE_PATH
        Path to the figure settings.

    Returns
    -------
    dict[str, Any]
        Matplotlib parameters for the shared style.

    Raises
    ------
    ValueError
        The configured figure format is other than PDF.
    RuntimeError
        LaTeX text rendering is enabled and at least one required executable is missing.
    """
    settings = _settings(config_path)
    font = settings["font"]
    figure = settings["figure"]
    axes = settings["axes"]
    if figure["format"] != "pdf":
        raise ValueError(f"Figure format must be pdf, got {figure['format']!r}")
    if font["use_tex"]:
        missing = [name for name in ("latex", "dvipng", "gs") if not shutil.which(name)]
        if missing:
            raise RuntimeError(f"LaTeX text rendering requires {', '.join(missing)}")
    
    return {
        "font.family": "serif",
        "font.serif": font["serif"],
        "mathtext.fontset": font["mathtext"],
        "font.size": font["size"],
        "axes.labelsize": font["label_size"],
        "axes.titlesize": font["title_size"],
        "xtick.labelsize": font["tick_size"],
        "ytick.labelsize": font["tick_size"],
        "legend.fontsize": font["legend_size"],
        "figure.titlesize": font["figure_title_size"],
        "text.usetex": font["use_tex"],
        "figure.dpi": figure["dpi"],
        "savefig.dpi": figure["save_dpi"],
        "savefig.format": figure["format"],
        "axes.linewidth": axes["line_width"],
        "axes.grid": False,
        "grid.alpha": axes["grid_alpha"],
        "xtick.direction": "in",
        "ytick.direction": "in",
        "xtick.bottom": True,
        "xtick.top": True,
        "ytick.left": True,
        "ytick.right": True,
        "xtick.minor.visible": True,
        "ytick.minor.visible": True,
        "legend.frameon": False,
        "pdf.fonttype": 42,
        "ps.fonttype": 42,
    }


@contextmanager
def plot_style(config_path: str | Path = STYLE_PATH) -> Iterator[None]:
    """Apply the shared style while a command draws and saves its figures.

    Arguments
    ---------
    config_path : str | Path, default STYLE_PATH
        Path to the figure settings.

    Yields
    ------
    None
        Matplotlib uses the shared style inside the context and restores the previous parameters on exit.
    """
    with mpl.rc_context(style_parameters(config_path)):
        yield


def apply_style(config_path: str | Path = STYLE_PATH) -> None:
    """Apply the shared style for the rest of a notebook session.

    Arguments
    ---------
    config_path : str | Path, default STYLE_PATH
        Path to the figure settings.
    """
    mpl.rcParams.update(style_parameters(config_path))


def figure_size(
    rows: int = 1,
    columns: int = 1,
    config_path: str | Path = STYLE_PATH,
) -> tuple[float, float]:
    """Return the size of a figure with a rectangular grid of panels.

    Arguments
    ---------
    rows : int, default 1
        Number of rows of panels.
    columns : int, default 1
        Number of columns of panels.
    config_path : str | Path, default STYLE_PATH
        Path to the figure settings.

    Returns
    -------
    tuple[float, float]
        Width and height in inches.
    """
    figure = _settings(config_path)["figure"]
    return columns * figure["panel_width"], rows * figure["panel_height"]


def corner_size(
    quantities: int,
    config_path: str | Path = STYLE_PATH,
) -> tuple[float, float]:
    """Return the size of a square corner figure.

    Arguments
    ---------
    quantities : int
        Number of quantities shown along each side.
    config_path : str | Path, default STYLE_PATH
        Path to the figure settings.

    Returns
    -------
    tuple[float, float]
        Width and height in inches.
    """
    side = quantities * _settings(config_path)["figure"]["corner_panel"]
    return side, side


def text_scale(width: float, config_path: str | Path = STYLE_PATH) -> float:
    """Return the factor by which text and lines grow on a wide figure.

    Arguments
    ---------
    width : float
        Figure width in inches.
    config_path : str | Path, default STYLE_PATH
        Path to the figure settings.

    Returns
    -------
    float
        Figure width divided by the width of two standard panels, and never below one.

    Notes
    -----
    A notebook shrinks every wide figure to the width of its cell. Text that keeps its size in points then shrinks with the figure, so a figure wider than the standard two-panel figure needs larger text to read at the same size on screen.
    """
    reference = 2 * _settings(config_path)["figure"]["panel_width"]
    return max(1.0, width / reference)


def text_sizes(width: float, config_path: str | Path = STYLE_PATH) -> dict[str, float]:
    """Return the font sizes for a figure of the given width.

    Arguments
    ---------
    width : float
        Figure width in inches.
    config_path : str | Path, default STYLE_PATH
        Path to the figure settings.

    Returns
    -------
    dict[str, float]
        Sizes in points for the axis labels, tick labels, legend and figure title, keyed by label, tick, legend and title.
    """
    font = _settings(config_path)["font"]
    scale = text_scale(width, config_path)
    return {
        "label": scale * font["label_size"],
        "tick": scale * font["tick_size"],
        "legend": scale * font["legend_size"],
        "title": scale * font["figure_title_size"],
    }


def change_size(
    quantities: int,
    config_path: str | Path = STYLE_PATH,
) -> tuple[float, float]:
    """Return the size of a change or share-kept figure.

    Arguments
    ---------
    quantities : int
        Number of quantities shown, one per panel.
    config_path : str | Path, default STYLE_PATH
        Path to the figure settings.

    Returns
    -------
    tuple[float, float]
        Width and height in inches.
    """
    figure = _settings(config_path)["figure"]
    return quantities * figure["change_panel_width"], figure["change_panel_height"]


def rasterize_data(figure: Figure) -> None:
    """Mark the data layers of each axis for raster rendering.

    Arguments
    ---------
    figure : matplotlib.figure.Figure
        Figure with lines, collections or patches to rasterise.
    """
    for axis in figure.axes:
        for artist in (*axis.lines, *axis.collections, *axis.patches):
            artist.set_rasterized(True)


def save_pdf(
    figure: Figure,
    destination: str | Path,
    **savefig_options: Any,
) -> None:
    """Save a PDF with rasterised data layers and vector text and axes.

    Arguments
    ---------
    figure : matplotlib.figure.Figure
        Figure drawn inside plot_style.
    destination : str | Path
        Destination file ending in .pdf.
    **savefig_options : Any
        Additional Matplotlib savefig options.

    Raises
    ------
    ValueError
        The destination does not end in .pdf.
    """
    if Path(destination).suffix != ".pdf":
        raise ValueError(f"Figure destination must end in .pdf: {destination}")
    rasterize_data(figure)
    
    metadata = dict(savefig_options.pop("metadata", None) or {})
    metadata.update(CreationDate=None, ModDate=None)
    savefig_options.update(format="pdf", dpi=mpl.rcParams["savefig.dpi"])
    figure.savefig(destination, metadata=metadata, **savefig_options)
