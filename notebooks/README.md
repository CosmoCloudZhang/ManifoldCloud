# Notebooks

Short tutorial notebooks for anyone who has the `ManifoldConda` environment.

Read the notebooks in the order shown. All five notebooks use the full catalogues. Have about 8 GB of free memory before you run them.

| Notebook | What it does | Time to run |
|---|---|---|
| [acquisition/dataset.ipynb](acquisition/dataset.ipynb) | Reads the full raw Flagship 2 and Diffsky catalogues, describes their rows and compares redshift, magnitude and colour inside a common window | About 15 seconds |
| [catalogue/harmonisation.ipynb](catalogue/harmonisation.ipynb) | Converts the full raw catalogues to common columns and units, with examples of flux, identifiers and galaxy size | About 18 seconds |
| [catalogue/noise.ipynb](catalogue/noise.ipynb) | Repeats the Rubin Year 1 noise calculation and explores magnitude errors, detection limits and colours | About 19 seconds |
| [catalogue/selection.ipynb](catalogue/selection.ipynb) | Calculates lensing quantities and compares how the cuts select galaxies in each catalogue | About 12 seconds |
| [catalogue/validation.ipynb](catalogue/validation.ipynb) | Compares the combined catalogues and their Year 1 lensing samples | About 8 seconds |

## Open a notebook

From the repository root:

```bash
conda activate ManifoldConda
jupyter lab notebooks/acquisition/dataset.ipynb
```

Then run the cells from top to bottom with Shift + Enter.

## The sample files

For lessons and quick tests, `python scripts/acquisition/sample.py --make` writes `flagship_sample.parquet` and `diffsky_sample.parquet` from the full catalogues to `outputs/data/sample/`.

## The full catalogue files

Check that the raw catalogues are present with `python scripts/acquisition/status.py` before running the dataset and harmonisation notebooks. Run `python scripts/catalogue/build.py` to prepare the combined files for the noise, selection and validation notebooks.

## Stored without outputs

The notebooks are stored without their outputs, so the figures appear only after you run them. This keeps figures made from the catalogues out of the repository. Before you commit a notebook, choose **Kernel > Restart Kernel and Clear Outputs of All Cells** and save.
