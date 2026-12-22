# Notebooks

Short tutorial notebooks for anyone who has the `ManifoldConda` environment.

Read the notebooks in the order shown. They use patches 14 and 13, which span right ascension 150° to 210° over 64.4578 deg². Have about 8 GB of free memory for the catalogue tutorials. Larger map experiments need a separate memory estimate.

| Notebook | Inputs | What it shows and measures | Measured run time |
|---|---|---|---:|
| [acquisition/dataset.ipynb](acquisition/dataset.ipynb) | Full raw Parquet catalogues | Describes the kinds of galaxies in each catalogue. Compares redshift, magnitude and colour after the same cuts. | 19 s |
| [catalogue/harmonisation.ipynb](catalogue/harmonisation.ipynb) | Full raw Parquet and combined HDF5 catalogues | Works through flux, identifiers and galaxy sizes. Checks the row counts and photometry and compares sizes and shapes. | 30 s |
| [catalogue/noise.ipynb](catalogue/noise.ipynb) | Full raw Parquet and combined HDF5 catalogues | Replays the measurements with each patch's seed and checks them against the combined files. Compares magnitude errors and detection limits. Counts which galaxies enter or leave the window and measures how their colours change. | 121 s |
| [catalogue/selection.ipynb](catalogue/selection.ipynb) | Combined HDF5 catalogues | Explains the cuts on the signal-to-noise ratio and the squared size ratio. Measures how many galaxies each cut removes, compares the gold samples and counts the gold galaxies below the shear-noise limit. | 48 s |
| [catalogue/validation.ipynb](catalogue/validation.ipynb) | Combined HDF5 catalogues | Measures the differences at each stage and gives the gold sample patch by patch. Compares the gold galaxies below the shear-noise limit with Rubin Year 1 and shows how the squared size-ratio limit and synthetic galaxies affect the gold samples. | 44 s |
| [analysis/groups.ipynb](analysis/groups.ipynb) | Combined Diffsky HDF5 | Predicts redshifts from groups of similar galaxies, with k-means, a self-organising map and one UMAP. Holds three exercises and starts the trial sheet. | 178 s |
| [analysis/settings.ipynb](analysis/settings.ipynb) | Combined Diffsky HDF5. Section 4 also reads a results table that the mentor sends | Compares UMAP without and with redshifts, separates real changes from luck and shows two predictions that look perfect in one number. Holds three exercises. | 238 s |
| [analysis/experiments.ipynb](analysis/experiments.ipynb) | Saved laptop UMAPs or combined Diffsky HDF5 | Explore a 300,000-galaxy embedding, compare predictions on fixed validation galaxies and change resolution without refitting. [Experiment guide](../documents/experiments.md#laptop-umap) | About 7 s with two saved laptop maps. New fits run on demand. |

## The full catalogue files

Check that the raw catalogues for both patches are present with `python scripts/acquisition/status.py` before running the dataset, harmonisation and noise notebooks. The dataset and harmonisation notebooks read the raw files in the configured patch order, patch 14 before patch 13. Run `python scripts/catalogue/build.py` to prepare one combined file per catalogue for harmonisation, noise, selection and validation. Each file contains both patches in the same order. [Raw folders and fetch commands](../documents/reproduce_data.md)

## A fixed 1% of the rows

For lessons and quick tests, keep the rows of a combined catalogue whose `random_index` is below 0.01. They are the same galaxies on every machine, each with its observed photometry and its `gold` flag. [Reading the combined files](../documents/reproduce_data.md)

## Open a notebook

From the repository root:

```bash
conda activate ManifoldConda
jupyter lab notebooks/acquisition/dataset.ipynb
```

Then run the cells from top to bottom with Shift + Enter.

The notebooks `analysis/groups.ipynb` and `analysis/settings.ipynb` hold exercises. Work in a copy in `scratch/`, which Git ignores, so that a later `git pull` does not meet your answers:

```bash
mkdir -p scratch
cp notebooks/analysis/groups.ipynb scratch/my_groups.ipynb
jupyter lab scratch/my_groups.ipynb
```

## Stored without outputs

The notebooks are stored without their outputs, so the figures appear only after you run them. This keeps figures made from the catalogues out of the repository. Before you commit a notebook, choose **Kernel > Restart Kernel and Clear Outputs of All Cells** and save.
