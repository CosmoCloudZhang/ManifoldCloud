# Notebooks

Short tutorial notebooks for anyone who has the `ManifoldConda` environment.

Read the notebooks in the order shown. The harmonisation, noise, selection and validation notebooks use the full catalogues. Have about 8 GB of free memory before you run them.

| Notebook | What it does | Time to run |
|---|---|---|
| [acquisition/two_catalogues.ipynb](acquisition/two_catalogues.ipynb) | Loads a 1% sample of Flagship 2 and of Diffsky, keeps the galaxies inside a magnitude cut and a redshift cut (i < 24.0 and 0.0 < z < 3.0 as stored), and plots their sky positions, number counts and five colours, a corner plot of the colours for each catalogue, and each colour against redshift | About ten seconds |
| [catalogue/harmonisation.ipynb](catalogue/harmonisation.ipynb) | Converts the full raw catalogues to common columns and units, with examples of flux, identifiers and galaxy size | About 18 seconds |
| [catalogue/noise.ipynb](catalogue/noise.ipynb) | Repeats the Rubin Year 1 noise calculation and explores magnitude errors, detection limits and colours | About 19 seconds |
| [catalogue/selection.ipynb](catalogue/selection.ipynb) | Calculates lensing quantities and compares how the cuts select galaxies in each catalogue | About 12 seconds |
| [catalogue/validation.ipynb](catalogue/validation.ipynb) | Compares the combined catalogues and their Year 1 lensing samples | About 8 seconds |

## Open a notebook

From the repository root:

```bash
conda activate ManifoldConda
jupyter lab notebooks/acquisition/two_catalogues.ipynb
```

Then run the cells from top to bottom with Shift + Enter.

## The sample files

The two-catalogue tutorial reads `flagship_sample.parquet` and `diffsky_sample.parquet`. It looks for them in `outputs/data/sample/`, where `python scripts/acquisition/sample.py --make` writes them from the full catalogues. If your two files are in another folder, write that folder in `SAMPLE_FOLDER`, in the second code cell of the notebook.

## The full catalogue files

Check that the raw catalogues are present with `python scripts/acquisition/status.py` before running the harmonisation notebook. Run `python scripts/catalogue/build.py` to prepare the combined files for the noise, selection and validation notebooks.

## Stored without outputs

The notebooks are stored without their outputs, so the figures appear only after you run them. This keeps figures made from the catalogues out of the repository. Before you commit a notebook, choose **Kernel > Restart Kernel and Clear Outputs of All Cells** and save.
