# Notebooks

Short tutorial notebooks for anyone who has the `ManifoldConda` environment.

Read the notebooks in the order shown. All five notebooks use the full catalogues. Have about 8 GB of free memory before you run them.

| Notebook | Inputs | What it shows and measures | Measured run time |
|---|---|---|---:|
| [acquisition/dataset.ipynb](acquisition/dataset.ipynb) | Full raw Parquet catalogues | Describes the kinds of galaxies in each catalogue. Compares redshift, magnitude and colour after the same cuts. | 11.58 s |
| [catalogue/harmonisation.ipynb](catalogue/harmonisation.ipynb) | Full raw Parquet and combined HDF5 catalogues | Works through flux, identifiers and galaxy sizes. Checks the row counts and photometry and compares sizes and shapes. | 15.41 s |
| [catalogue/noise.ipynb](catalogue/noise.ipynb) | Combined HDF5 catalogues | Replays the measurements and compares magnitude errors and detection limits. Counts which galaxies enter or leave the window and measures how their colours change. | 48.53 s |
| [catalogue/selection.ipynb](catalogue/selection.ipynb) | Combined HDF5 catalogues | Explains the cuts on the signal-to-noise ratio, the squared size ratio and the shear noise. Measures how many galaxies each cut removes and compares the resulting samples. | 24.02 s |
| [catalogue/validation.ipynb](catalogue/validation.ipynb) | Combined HDF5 catalogues | Measures the differences at each stage and compares the samples with Rubin Year 1. Shows how the limit on the squared size ratio and the synthetic galaxies change the samples. | 21.43 s |

## The full catalogue files

Check that the raw catalogues are present with `python scripts/acquisition/status.py` before running the dataset and harmonisation notebooks. Run `python scripts/catalogue/build.py` to prepare the combined files for harmonisation, noise, selection and validation.

## The sample files

For lessons and quick tests, `python scripts/acquisition/sample.py --make` writes `flagship_sample.parquet` and `diffsky_sample.parquet` from the full catalogues to `outputs/data/sample/`.

## Open a notebook

From the repository root:

```bash
conda activate ManifoldConda
jupyter lab notebooks/acquisition/dataset.ipynb
```

Then run the cells from top to bottom with Shift + Enter.

## Stored without outputs

The notebooks are stored without their outputs, so the figures appear only after you run them. This keeps figures made from the catalogues out of the repository. Before you commit a notebook, choose **Kernel > Restart Kernel and Clear Outputs of All Cells** and save.
