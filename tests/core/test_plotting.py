"""Check the figure style and deterministic PDF export."""

import tomllib
from pathlib import Path

import matplotlib as mpl
import pytest
from matplotlib.figure import Figure

from manifoldcloud.core.plotting import (
    CATALOGUE_COLOURS,
    STAGE_COLOURS,
    STYLE_PATH,
    apply_style,
    corner_size,
    figure_size,
    plot_style,
    save_pdf,
    style_parameters,
    text_scale,
    text_sizes,
)


def test_plot_style_uses_settings_and_restores_parameters() -> None:
    """The figure style applies the configured settings within its block."""
    with STYLE_PATH.open("rb") as source:
        settings = tomllib.load(source)
    font, figure, axes = (settings[name] for name in ("font", "figure", "axes"))
    expected = {
        "font.family": ["serif"],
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
        "xtick.direction": "in",
        "ytick.direction": "in",
        "xtick.top": True,
        "xtick.bottom": True,
        "ytick.left": True,
        "ytick.right": True,
        "xtick.minor.visible": True,
        "ytick.minor.visible": True,
        "legend.frameon": False,
        "pdf.fonttype": 42,
        "ps.fonttype": 42,
    }
    
    with mpl.rc_context({"font.size": 8, "axes.grid": True}):
        previous = {name: mpl.rcParams[name] for name in expected}
        with plot_style():
            assert {name: mpl.rcParams[name] for name in expected} == expected
        assert {name: mpl.rcParams[name] for name in expected} == previous


def test_plot_style_restores_parameters_after_error() -> None:
    """The previous settings return when drawing raises an error."""
    with mpl.rc_context({"font.size": 8}):
        with pytest.raises(RuntimeError, match="drawing failed"), plot_style():
            raise RuntimeError("drawing failed")
        assert mpl.rcParams["font.size"] == 8


def test_apply_style_keeps_parameters() -> None:
    """Applying the style leaves its settings in force."""
    expected = mpl.RcParams(style_parameters())
    with mpl.rc_context({"font.size": 8}):
        apply_style()
        assert {name: mpl.rcParams[name] for name in expected} == expected


def test_figure_sizes_follow_panel_settings() -> None:
    """Panels keep their configured size up to two columns and their shape beyond."""
    assert figure_size() == pytest.approx((5.6, 4.4))
    assert figure_size(1, 2) == pytest.approx((11.2, 4.4))
    assert figure_size(2, 3) == pytest.approx((11.2, 8.8 * 2 / 3))
    assert corner_size(7) == pytest.approx((16.8, 16.8))


def test_text_grows_with_figures_wider_than_two_panels() -> None:
    """Text keeps its size up to two panels and grows in proportion beyond."""
    assert text_scale(4.8) == 1.0
    assert text_scale(11.2) == pytest.approx(1.0)
    assert text_scale(16.8) == pytest.approx(1.5)
    assert text_sizes(9.6) == {"label": 14, "tick": 12, "legend": 11, "title": 16}
    assert text_sizes(16.8) == pytest.approx(
        {"label": 21.0, "tick": 18.0, "legend": 16.5, "title": 24.0},
    )


def test_catalogue_colours_are_dark_cyan_and_dark_orange() -> None:
    """Flagship 2 is drawn in dark cyan and Diffsky in dark orange."""
    assert CATALOGUE_COLOURS == {"flagship": "darkcyan", "diffsky": "darkorange"}


def test_stage_colours_follow_the_pipeline_and_avoid_the_catalogues() -> None:
    """The three stages have their own colours, in pipeline order."""
    assert STAGE_COLOURS == {
        "original": "darkblue",
        "observed": "darkmagenta",
        "sample": "darkred",
    }
    assert not set(STAGE_COLOURS.values()) & set(CATALOGUE_COLOURS.values())


def test_style_rejects_missing_latex_tools(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The style names the missing tools when LaTeX is enabled."""
    settings = tmp_path / "figures.toml"
    source = STYLE_PATH.read_text().replace("use_tex = false", "use_tex = true")
    settings.write_text(source)
    monkeypatch.setattr("shutil.which", lambda name: None)
    
    with pytest.raises(RuntimeError) as error:
        style_parameters(settings)
    assert all(name in str(error.value) for name in ("latex", "dvipng", "gs"))


def test_style_rejects_non_pdf_format(tmp_path: Path) -> None:
    """The style rejects an export format other than PDF."""
    settings = tmp_path / "figures.toml"
    source = STYLE_PATH.read_text().replace('format = "pdf"', 'format = "png"')
    settings.write_text(source)
    with pytest.raises(ValueError):
        style_parameters(settings)


def test_save_pdf_rejects_non_pdf_path(tmp_path: Path) -> None:
    """A PDF export requires a destination with the PDF suffix."""
    destination = tmp_path / "figure.png"
    with pytest.raises(ValueError):
        save_pdf(Figure(), destination)
    assert not destination.exists()


def test_save_pdf_rasterizes_data_and_is_reproducible(tmp_path: Path) -> None:
    """Repeated saves keep vector labels and write the same PDF bytes."""
    first = tmp_path / "first.pdf"
    second = tmp_path / "second.pdf"
    with plot_style():
        figure = Figure(figsize=(2, 2))
        axis = figure.subplots()
        axis.plot([0, 1], [1, 0], label="Line")
        axis.axhline(0.5)
        points = axis.scatter([0, 1], [0.2, 0.3])
        bar = axis.bar([0.5], [0.4], width=0.1)[0]
        title = axis.set_title("Galaxies")
        legend = axis.legend()
        save_pdf(figure, first)
        save_pdf(figure, second)
    
    assert all(line.get_rasterized() for line in axis.lines)
    assert points.get_rasterized()
    assert bar.get_rasterized()
    assert not title.get_rasterized()
    assert not legend.get_rasterized()
    assert not axis.spines["left"].get_rasterized()
    assert not axis.xaxis.get_major_ticks()[0].tick1line.get_rasterized()
    pdf = first.read_bytes()
    assert pdf.startswith(b"%PDF")
    assert pdf == second.read_bytes()
