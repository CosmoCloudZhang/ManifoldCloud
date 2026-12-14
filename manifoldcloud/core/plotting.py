"""Apply the shared figure style and export figures as PDFs."""

import tomllib
from collections.abc import Iterator
from contextlib import contextmanager
from functools import cache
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
    "observed": "olive",
    "gold": "darkred",
}


@cache
def _settings() -> dict[str, Any]:
    """Read the figure settings of STYLE_PATH once.

    Returns
    -------
    dict[str, Any]
        Figure settings as TOML tables. Every caller receives the same dictionary and leaves it unchanged.
    """
    with STYLE_PATH.open("rb") as stream:
        return tomllib.load(stream)


def style_parameters() -> dict[str, Any]:
    """Translate the figure settings into Matplotlib parameters.

    Returns
    -------
    dict[str, Any]
        Matplotlib parameters for the shared style.
    """
    settings = _settings()
    font = settings["font"]
    figure = settings["figure"]
    axes = settings["axes"]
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
        # LensCloud renders text with LaTeX on its own hosts. The Macs of this project have no LaTeX, so text uses the serif fonts of the settings with STIX mathematics.
        "text.usetex": False,
        "figure.dpi": figure["dpi"],
        "savefig.dpi": figure["save_dpi"],
        "savefig.format": "pdf",
        "axes.linewidth": axes["line_width"],
        "axes.grid": False,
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
def plot_style() -> Iterator[None]:
    """Apply the shared style while a command draws and saves its figures.

    Yields
    ------
    None
        Matplotlib uses the shared style inside the context and restores the previous parameters on exit.
    """
    with mpl.rc_context(style_parameters()):
        yield


def apply_style() -> None:
    """Apply the shared style for the rest of a notebook session."""
    mpl.rcParams.update(style_parameters())


def figure_size(rows: int = 1, columns: int = 1) -> tuple[float, float]:
    """Return the size of a figure with a rectangular grid of panels.

    Arguments
    ---------
    rows : int, default 1
        Number of rows of panels.
    columns : int, default 1
        Number of columns of panels.

    Returns
    -------
    tuple[float, float]
        Width and height in inches. The width never exceeds two standard panels.

    Notes
    -----
    A notebook shrinks every wide figure to the width of its cell, and the text shrinks with it. A grid of more than two columns therefore shares the width of two standard panels, and its panels keep their shape. Text then reads at the same size in every figure.
    """
    figure = _settings()["figure"]
    width = columns * figure["panel_width"]
    height = rows * figure["panel_height"]
    limit = 2 * figure["panel_width"]
    if width > limit:
        width, height = limit, height * limit / width
    return width, height


def corner_size(quantities: int) -> tuple[float, float]:
    """Return the size of a square corner figure.

    Arguments
    ---------
    quantities : int
        Number of quantities shown along each side.

    Returns
    -------
    tuple[float, float]
        Width and height in inches.
    """
    side = quantities * _settings()["figure"]["corner_panel"]
    return side, side


def text_scale(width: float) -> float:
    """Return the factor by which text and lines grow on a wide figure.

    Arguments
    ---------
    width : float
        Figure width in inches.

    Returns
    -------
    float
        Figure width divided by the width of two standard panels, and never below one.

    Notes
    -----
    A notebook shrinks every wide figure to the width of its cell. Text that keeps its size in points then shrinks with the figure, so a figure wider than the standard two-panel figure needs larger text to read at the same size on screen.
    """
    reference = 2 * _settings()["figure"]["panel_width"]
    return max(1.0, width / reference)


def text_sizes(width: float) -> dict[str, float]:
    """Return the font sizes for a figure of the given width.

    Arguments
    ---------
    width : float
        Figure width in inches.

    Returns
    -------
    dict[str, float]
        Sizes in points for the axis labels, tick labels, legend and figure title, keyed by label, tick, legend and title.
    """
    font = _settings()["font"]
    scale = text_scale(width)
    return {
        "label": scale * font["label_size"],
        "tick": scale * font["tick_size"],
        "legend": scale * font["legend_size"],
        "title": scale * font["figure_title_size"],
    }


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


def save_pdf(figure: Figure, destination: str | Path) -> None:
    """Save a PDF with rasterised data layers and vector text and axes.

    Arguments
    ---------
    figure : matplotlib.figure.Figure
        Figure drawn inside plot_style.
    destination : str | Path
        Destination file. It receives a PDF whatever its suffix, so a command can render into a temporary file and publish it later.
    """
    rasterize_data(figure)
    figure.savefig(
        destination,
        metadata={"CreationDate": None, "ModDate": None},
        format="pdf",
        dpi=mpl.rcParams["savefig.dpi"],
    )
