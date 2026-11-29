# Notebooks

Short tutorial notebooks for anyone who has the `ManifoldConda` environment.

| Notebook | What it does | Time to run |
|---|---|---|
| [two_catalogues.ipynb](two_catalogues.ipynb) | Loads a 1% sample of Flagship 2 and of Diffsky, keeps the galaxies inside a magnitude cut and a redshift cut (i < 24.0 and 0.0 < z < 3.0 as stored), and plots their sky positions, number counts and five colours, a corner plot of the colours for each catalogue, and each colour against redshift | About ten seconds |

## Open a notebook

From the repository root:

```bash
conda activate ManifoldConda
jupyter lab notebooks/two_catalogues.ipynb
```

Then run the cells from top to bottom with Shift + Enter.

## The sample files

The notebook reads `flagship_sample.parquet` and `diffsky_sample.parquet`. It looks for them in `outputs/data/sample/`, where `python scripts/make_raw_sample.py --make` writes them from the full catalogues. If your two files are in another folder, write that folder in `SAMPLE_FOLDER`, in the second code cell of the notebook.

## Stored without outputs

The notebooks are stored without their outputs, so the figures appear only after you run them. This keeps figures made from the catalogues out of the repository. Before you commit a notebook, choose **Kernel > Restart Kernel and Clear Outputs of All Cells** and save.
