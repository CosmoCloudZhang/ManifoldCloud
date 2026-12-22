# ManifoldCloud

ManifoldCloud supports a mentored student research project on photometric-redshift calibration for the Rubin Observatory Legacy Survey of Space and Time. The project asks how a map of galaxy colours learned on one simulated sky behaves on a different simulation. Diffsky is the reference catalogue, on which the relation between colour and redshift is learned. Euclid Flagship 2 is the application catalogue, to which the learned relation is transferred and on which the transfer is tested. The mentor's reference preparation ran on both catalogues across patches 14 and 13. Students write their own conversion and check it against this reference.

This repository holds the shared conda environment, catalogue acquisition and preparation code, and the analysis package that compares calibration methods on Diffsky.

The word "reference" has three uses here. The reference catalogue is always Diffsky. The mentor's reference preparation is the mentor's version of the catalogue code, which runs on both catalogues. The Rubin Year 1 reference is the source sample that the survey expects after one year. The validation compares it with the gold galaxies below the shear-noise limit in each catalogue.

## Status

| Module | Purpose | State |
|---|---|---|
| `manifoldcloud.core` | Settings, logging, provenance | Complete |
| `manifoldcloud.acquisition` | Retrieve Flagship 2 and Diffsky | Both patches acquired and verified |
| `manifoldcloud.catalogue` | Harmonisation, Rubin Year 1 noise, gold-sample selection and validation | Mentor's reference version, run on the full two-patch catalogues. Students write their own conversion and check it against this version. |
| `manifoldcloud.analysis` | Photometric features, calibration, map training and placement checks | Comparison on Diffsky under way. Flagship 2 is scored afterwards. |

## Install

The environment is built and tested on macOS with Apple silicon. The recipe also resolves for Intel Macs but has not been run on one. You need [Miniforge](https://conda-forge.org/download/) or another conda installation.

```bash
git clone https://github.com/CosmoCloudZhang/ManifoldCloud.git
cd ManifoldCloud
conda env create -f environment.yml
conda activate ManifoldConda
python scripts/check_environment.py
```

The check takes about a minute. It compares the installed versions with `environment.yml`, confirms that every conda package came from a channel that the recipe names, and runs a small task with each group of packages, including a RAIL self-organising map. It ends with `The environment is ready.`

Three rules keep every copy of the environment the same:

- Create it from the repository root. The recipe installs the `manifoldcloud` package from this folder, so the folder must stay where it is.
- Add packages by editing `environment.yml`, then run `conda env update -n ManifoldConda -f environment.yml --prune`. Avoid a bare `conda install` or `pip install`.
- The name `ManifoldConda` is case-sensitive.

Run the tests with:

```bash
python -m pytest
```

The tests set `MANIFOLDCLOUD_DEFAULTS_ONLY`, so they read `config/default.toml` alone, whatever `config/local.toml` holds. A connection from a test to another machine is refused unless the test is marked `network`.

## Acquire the catalogues

Catalogue data are written to `outputs/data/`, which git ignores. Both catalogues are acquired in three steps. Check the route, fetch the rows, then verify the stored rows offline. The commands below run on every configured patch in order, patch 14 followed by patch 13. [Full acquisition instructions](documents/reproduce_data.md)

```bash
python scripts/acquisition/fetch_flagship.py --check    # small count query through CosmoHub
python scripts/acquisition/fetch_flagship.py --fetch    # store the Flagship rows, about 2.9 GB
python scripts/acquisition/fetch_flagship.py --verify   # checks the stored Flagship rows

python scripts/acquisition/fetch_diffsky.py --check     # sizes of the 268 Diffsky source files
python scripts/acquisition/fetch_diffsky.py --fetch     # store the Diffsky rows, about 4.4 GB
python scripts/acquisition/fetch_diffsky.py --verify    # checks the stored Diffsky rows

python scripts/acquisition/status.py                   # both catalogues: what is present and intact
```

Add `--patch N` to a `fetch_flagship.py` or `fetch_diffsky.py` command to work on one patch. For example, these commands operate on patch 13 alone.

```bash
python scripts/acquisition/fetch_flagship.py --check --patch 13
python scripts/acquisition/fetch_diffsky.py --verify --patch 13
```

Flagship 2 needs a CosmoHub account. The script keeps the password in memory during sign-in. **Keep the raw Parquet files private.** CosmoHub included the account holder's e-mail address in the metadata of both the count and data files for each patch.

Diffsky is read from a public HTTPS server and needs no account. The checks require build `lsst_dp2_10_22_2026` and all 67 shells of each selected patch. The reader requests only the byte ranges that hold the needed columns, transferring about 27.3 GB from 220 GB of source files across both patches. The recorded fetches took about 12 minutes per Flagship 2 patch and about 78 minutes per Diffsky patch.

Both fetch steps skip what is already stored, intact and fetched with the present settings, so the same command can be run again after an interruption.

Under `outputs/data/raw/`, Flagship 2 uses `flagship2/patch_14/` and `flagship2/patch_13/`. Diffsky uses `diffsky/lsst_dp2_10_22_2026/patch_14/` and `diffsky/lsst_dp2_10_22_2026/patch_13/`, each with 67 shells and a copy of the filter curves. Every stored file is listed in a `manifest.json` beside it, with its SHA-256, its source, the command that made it and the package versions.

The reference build took about three minutes and wrote two combined HDF5 catalogues totalling about 5 GB under `outputs/data/catalogue/`.

The [dataset notebook](notebooks/acquisition/dataset.ipynb) describes the rows of the full raw catalogues and compares redshift, magnitude and colour after the same cuts. The following notebooks measure what changes during [harmonisation](notebooks/catalogue/harmonisation.ipynb), [Rubin Year 1 noise](notebooks/catalogue/noise.ipynb) and [gold-sample selection](notebooks/catalogue/selection.ipynb), then [compare the stages and check the gold galaxies below the shear-noise limit against Rubin Year 1](notebooks/catalogue/validation.ipynb).

## Compare methods on Diffsky

The [comparison guide](documents/comparison.md) defines the split of Diffsky into training, validation and held-out galaxies, the prediction of a redshift and every metric. One command runs an algorithm and adds a row to a trial sheet:

```bash
python scripts/analysis/trial.py umap --dimensions 2 --min-dist 0.1
```

The [groups notebook](notebooks/analysis/groups.ipynb) introduces the methods and the metrics step by step, with exercises. The [settings notebook](notebooks/analysis/settings.ipynb) follows it and asks which changes of a setting are real.

Open the [interactive experiment notebook](notebooks/analysis/experiments.ipynb) to compare SOM training budgets, 2D and 3D embeddings, k-means resolution and direct neighbours on the same Diffsky galaxies. The [experiment guide](documents/experiments.md) explains the selection and diagnostics. The [SOM literature review](documents/som_literature.md) gives starting configurations.

## Layout

```
manifoldcloud/        the Python package
  core/               settings, logging, provenance, sampling, figure style and catalogue comparisons
  acquisition/        Diffsky reader and fetch, Flagship queries, CosmoHub client and status
  catalogue/          mentor's reference preparation, run on the full two-patch catalogues
                      students check their own conversion against this version
  analysis/           split of Diffsky, features, fits, scoring and trials
scripts/              command-line entry points
  acquisition/        fetch the raw data and check acquisition
  catalogue/          build and validate the combined catalogues
  analysis/           run one trial of an algorithm, save a UMAP for the experiment notebook
  check_environment.py check the installed environment
tests/                run offline with fabricated data
  core/               settings, logging, provenance, sampling, figure style and comparisons
  acquisition/        readers, fetch commands and status
  catalogue/          preparation, selection and validation
  analysis/           calibration, sampling, map and placement checks
notebooks/            tutorial notebooks, stored without outputs
  acquisition/        comparison of the two full raw catalogues
  catalogue/          harmonisation, noise, selection and validation
  analysis/           groups of similar galaxies and settings, both with exercises, interactive Diffsky map and calibration experiments
config/default.toml   catalogue names, columns, patches, sky boxes, cuts and seeds
config/figures.toml   shared settings for figures
documents/            guides and the decisions log
outputs/              generated data, figures and tables (ignored by git)
  data/               raw and combined catalogues and their manifests
  figures/            figures from production runs of the scripts
  tables/             summary tables from production runs of the scripts
report/               LaTeX sources of the written reports, none yet
scratch/              quick notes, scripts, prompts and exploratory results (ignored by git)
environment.yml       the single environment recipe
pyproject.toml        package metadata, pytest and Ruff settings
.editorconfig         indentation, line endings and whitespace
.markdownlint.jsonc   Markdown style settings
cspell.json           project spelling dictionary
```

To keep data elsewhere, pass `--data-root`, set `MANIFOLDCLOUD_DATA_ROOT`, or copy `config/local.example.toml` to `config/local.toml`.

## Documents

- [Reproduce the data](documents/reproduce_data.md)
- [Notebook reading order](notebooks/README.md)
- [Development guide](documents/development.md)
- [Decisions log](documents/decisions_log.md)

## Data sources

- **Euclid Flagship 2** mock galaxy catalogue, release 1.1, served by [CosmoHub](https://cosmohub.pic.es) as catalogue 353. It is the application catalogue.
- **Diffsky** synthetic galaxy catalogue `lsst_dp2_10_22_2026`, patches 14 and 13. It is the reference catalogue and is read from its author's folder. [NERSC portal](https://portal.nersc.gov/cfs/hacc/aphearin/diffsky_data/lsst_dp2_10_22_2026/)

Both catalogues are used over the same 64.4578 deg² of sky, at right ascension 150° to 210° and declination 75.6385° to 80.9313°. Each patch covers 32.2289 deg².

| Patch | Right ascension | Flagship 2 rows | Diffsky rows |
|---|---|---:|---:|
| 14 | 180° to 210° | 14,324,734 | 9,906,507 |
| 13 | 150° to 180° | 14,148,660 | 10,011,313 |
| Total | 150° to 210° | 28,473,394 | 19,917,820 |

Diffsky has 897 rows outside the box of patch 14 and 915 outside the box of patch 13. The count outside the two boxes together is 1,487, since some rows lie in the neighbouring patch's box. Flagship 2 has 38 rows up to 0.013 arcsec outside the footprint, within the rounding of the provider's coordinates.

The decisions log records why these catalogue roles and this footprint were chosen. The catalogues belong to their providers and carry their own terms of use and citation requirements. Check those terms before sharing any file derived from them. [Decisions log](documents/decisions_log.md)

## Tools this project builds on

The environment includes [RAIL](https://github.com/LSSTDESC/rail) and [qp](https://github.com/LSSTDESC/qp) from the LSST Dark Energy Science Collaboration, [photerr](https://github.com/jfcrenshaw/photerr) for Rubin photometric noise, and `umap-learn`, `minisom`, `somoclu` and `openTSNE` for map training.

## How the code was written

AI coding assistants helped write the first pipeline, the restructuring and the reference version of the catalogue module under the mentor's direction and review. The first build's plan, instructions and run report remain in Git history. The last commit that holds them is `415ebef`.

## Licence

The code is released under the MIT licence; see [LICENSE](LICENSE). The licence does not cover the catalogue data.
