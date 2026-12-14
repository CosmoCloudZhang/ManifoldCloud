# Development guide

## Repository layout

Use the corresponding package subfolder in `scripts/`, `tests/` and `notebooks/` wherever there is content for `core`, `acquisition` or `catalogue`. Name each script after the module whose `main()` it calls. `scripts/check_environment.py` checks the whole project and stays at the top level. The [notebook guide](../notebooks/README.md) gives the reading order.

When removing a feature, remove its code, its tests and its references in the guides and notebooks in the same change. Keep the history in the [decisions log](decisions_log.md).

## Python conventions

| Aspect | Convention |
| --- | --- |
| Indentation | Use four spaces per level. Save files as UTF-8 with LF line endings and a final newline. |
| Width | Aim for 88 characters for code. Keep each prose paragraph in a docstring, comment, Markdown file or text string on one source line. |
| Blank lines | Use two empty lines between top-level functions and classes. Leave one line between methods or distinct steps inside a function, with the indentation of the next line. Blank lines inside strings are empty. |
| Imports | Group standard library, third-party and project imports, separated by one blank line. Put sorted `import` statements before sorted `from` statements in each group. Use one import per line and put imports at the top, with local imports where a function checks them. |
| Signatures | Annotate every argument and return, including test functions. Use accurate types, built-in containers and `X \| None`. Use `Any` for open-ended values. Long signatures put one argument per line with a trailing comma. |
| Collections and calls | Keep short expressions on one line. For longer expressions, put one item per line and align closing brackets with the start of the statement. Indent continuation lines by four spaces. |
| Docstrings | Start every module, class and function with a one-sentence summary. Give command modules their inputs, outputs and invocation. Order the applicable sections as Arguments, Returns or Yields, Raises and Notes. Underline each heading with matching hyphens. Describe arguments in signature order with `name : type`, defaults, units, shapes and the meaning of `None`. Test summaries describe behaviour in the present tense. In tests, list only parametrised values and project fixtures in Arguments. |
| Module structure | Put the module docstring first, then imports, constants and helpers. Finish entry points with `main()` and the `if __name__ == "__main__":` guard. Importing a module leaves its tasks to the caller. |
| Step comments | At a genuine transition in a function, leave one blank line and explain what the next step does. |
| Whitespace and quotes | Use spaces around operators and after commas, and double quotes for strings. Trim trailing whitespace on nonblank lines. |
| Notebooks | Apply the same conventions to code cells. Save four-space JSON with empty outputs and null execution counts. |

```python
import numpy as np
from numpy.typing import ArrayLike

INTRINSIC_SHAPE_NOISE = 0.26


def effective_density(shape_noise: ArrayLike, area_arcmin2: float) -> float:
    """Return the effective number of galaxies per square arcminute.

    Arguments
    ---------
    shape_noise : numpy.typing.ArrayLike
        Dimensionless shape-measurement noise for each selected galaxy, shape (rows,).
    area_arcmin2 : float
        Sky area in square arcminutes.

    Returns
    -------
    float
        Sum of the weights divided by the sky area, in galaxies per square arcminute.

    Notes
    -----
    Equation 9 of Chang et al. (2013) weights each galaxy by the intrinsic shape variance divided by the sum of the intrinsic and measured shape variances.
    """
    intrinsic_variance = INTRINSIC_SHAPE_NOISE**2
    variance = np.asarray(shape_noise, dtype=np.float64)**2
    return float(
        np.sum(intrinsic_variance / (intrinsic_variance + variance)) / area_arcmin2
    )
```

## Figures

The settings in `config/figures.toml` follow the LensCloud project. Draw and save command figures inside `plot_style()` so the fonts and settings apply during rendering. [Figure settings](../config/figures.toml) · [Plotting module](../manifoldcloud/core/plotting.py)

- Use a Times-like serif with STIX mathematics. Body text is 13 pt, axis labels and titles 14 pt, ticks 12 pt, legends 11 pt and figure titles 16 pt.
- Use `figure_size()` for panels of 5.6 by 4.4 inches and `corner_size()` for square panels of 2.4 inches. The display resolution is 256 dpi.
- A notebook shrinks a wide figure to the width of its cell, and the text shrinks with it. No figure but the corner is therefore wider than the 11.2 inches of two standard panels. For three or more columns, `figure_size()` returns that width and keeps the shape of the panels. A change or share-kept figure wraps into rows of three panels.
- In a corner figure, multiply the text sizes and line widths by `text_scale()`, the figure width divided by 11.2 inches and never below one. The seven-quantity corner is 16.8 inches wide, so its text is 1.5 times the sizes above.
- Use unfilled histograms and unfilled bars with a 1.4 pt edge. Keep the 1.0 pt axis lines, inward ticks on all four sides, minor ticks and frameless legends. Leave the grid off.
- Where an axis carries one label for each group of bars, keep every label level and centred under its group. Break a label that is too long into two lines and do not turn it.
- Use `viridis` with a logarithmic scale for a density map. Leave empty cells white and share one scale and colour bar along a row.
- Use `darkcyan` for Flagship 2 and `darkorange` for Diffsky. Where the stages are compared, use `darkblue` for original, `olive` for observed and `darkred` for gold, in pipeline order. These colours belong to neither catalogue. Use black for a reference that belongs to neither catalogue.
- Use mathematical italics for quantities. Label a count axis with “Number of galaxies” or give its units.
- The letter z names both the redshift and a Rubin band. Write a redshift with a subscript in every label, title and printed table: $z_\mathrm{true}$ for the true redshift, and $z_\mathrm{spec}$ and $z_\mathrm{phot}$ for spectroscopic and photometric redshifts. A z without a subscript is the band. Give a band letter on its own the word “magnitude” or “band”, or put it in a colour such as $i-z$. Take labels from `LABELS` and write the magnitude and redshift cuts with `cuts_label()` in a figure and with `cuts_text()` in a printed line.
- Call the stage before the noise the original stage, and its magnitudes the original magnitudes.
- Write the lensing quantities with the symbols of Zhang et al. (2026): $\mu$ for the signal-to-noise ratio, $\eta$ for the squared size ratio and $\sigma_\gamma$ for the shear noise, with $\sigma_\epsilon$ for the intrinsic shape noise and a, b and c for the coefficients of the shear-noise formula. Take their axis labels from `LABELS`. The stored columns keep the names `snr`, `resolution` and `shape_noise`.
- Title a figure of galaxies with its stage and cuts or with “Gold sample”.
- Draw the boundary of the shear-noise cut from the formula, $\mu = (a/\sigma_\epsilon)[1+(b/\eta)^c]$, and name it in the legend. It is exact for a galaxy equally bright in r and i.
- In a corner panel, draw the contours that enclose 75%, 50% and 25% of each catalogue as solid, dashed and round-dotted lines. Show every galaxy outside its own catalogue's 75% contour. Count those galaxies in 240 cells along each axis and give each cell the catalogue colours mixed by the two counts, so the colour shows which catalogue has more galaxies there.

A persistent figure is a PDF written by `save_pdf()`. It rasterises the data layers at 512 dpi and keeps the text and axes as vectors.

Draw a figure with a counterpart at another stage using the same function so the ranges, bins and styles agree. [Shared comparison module](../manifoldcloud/core/comparison.py)

In a notebook, select the inline backend and call `apply_style()` once in the set-up cell. End a cell that draws with a shared function with `display(figure)`, and a cell that draws with `pyplot` with `plt.show()`.

## Notebooks of a stage

The harmonisation, noise and selection notebooks follow this outline.

1. **Aim.** In the first Markdown cell, give the title, explain the stage in two sentences, and state its inputs, sections and run time.
2. **What the stage does.** Work through the rule or formula on one example, then measure it on every row of both catalogues.
3. **What it changes in each catalogue.** Compare before and after within each catalogue using the relevant change figures and table.
4. **The two catalogues after the stage.** Use the standard figures and mismatch table. Include the distances from the previous stage for quantities compared there.
5. **In numbers.** Collect what the stage did to each catalogue in one table.
6. **Try it yourself.** Set tasks for the reader to work through.

## Editor settings

- [`pyproject.toml`](../pyproject.toml) sets Ruff's Python target, width and checks for syntax, undefined and unused names, and import order.
- [`.editorconfig`](../.editorconfig) sets indentation and line endings and preserves Python's indented blank lines.
- [`.markdownlint.jsonc`](../.markdownlint.jsonc) sets four-space list indentation and allows long prose lines.
- `cspell.json` supplies the project's additional words for Code Spell Checker.

Leave whole-file formatters disabled to preserve indented blank lines. Use Ruff's **Organize imports** action to sort imports. Do not apply Ruff's fixes to a notebook: Ruff rewrites the file with another indentation than the stored form. Correct a notebook through its JSON.

## Spelling

Code Spell Checker uses both US and UK English. Correct typos in the source and preserve provider columns, printed or tested messages and quoted titles. Add reviewed project terms to the sorted, lowercase `words` list, and put one-file tokens such as fabricated test values in overrides for their files. Use the bundled dictionaries for ordinary words and keep spelling checks enabled for tracked files.
