# ManifoldCloud

ManifoldCloud supports a mentored student research project on photometric-redshift calibration for the Rubin Observatory Legacy Survey of Space and Time. The project asks how a map of galaxy colours learned on one simulated sky behaves on a different simulation. Diffsky is the reference catalogue, on which the relation between colour and redshift is learned. Euclid Flagship 2 is the application catalogue, to which the learned relation is transferred and on which the transfer is tested. The mentor's reference catalogue preparation ran on the full Flagship 2 and Diffsky catalogues on 5 December 2026. Students write their own conversion and check it against this reference.

This repository holds the shared conda environment, the code that acquires the two simulated catalogues and the reference preparation. The students develop the analysis that follows.

The word "reference" has three uses here. The reference catalogue is always Diffsky. The mentor's reference preparation is the mentor's version of the catalogue code, which runs on both catalogues. The Rubin Year 1 reference is the source sample that the survey expects after one year, with which the validation compares both lensing samples.

## Status

| Module | Purpose | State |
|---|---|---|
| `manifoldcloud.core` | Settings, logging, provenance | Complete |
| `manifoldcloud.acquisition` | Retrieve Flagship 2 and Diffsky | Complete and tested; the present catalogues were acquired on 5 December 2026 |
| `manifoldcloud.catalogue` | Harmonisation, Rubin Year 1 noise, lensing selection and validation | Mentor's reference version, run on the full catalogues on 5 December 2026. Students write their own conversion and check it against this version. |
| Map training, redshift calibration, evaluation | | Not started; developed by the students |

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

## Acquire the catalogues

Catalogue data are not part of the repository. They are written to `outputs/data/`, which git ignores. Both catalogues are acquired with the same three steps: a small check of the route, the fetch, and an offline check of the stored rows. The full instructions are in [documents/reproduce_data.md](documents/reproduce_data.md); the commands are:

```bash
python scripts/acquisition/fetch_flagship.py --check    # small count query through CosmoHub
python scripts/acquisition/fetch_flagship.py --fetch    # the Flagship rows, 1.4 GB
python scripts/acquisition/fetch_flagship.py --verify   # checks the stored Flagship rows

python scripts/acquisition/fetch_diffsky.py --check     # sizes of the 134 Diffsky source files
python scripts/acquisition/fetch_diffsky.py --fetch     # the Diffsky rows, 2.2 GB
python scripts/acquisition/fetch_diffsky.py --verify    # checks the stored Diffsky rows

python scripts/acquisition/status.py                   # both catalogues: what is present and intact
```

The only difference is the sign-in. Flagship 2 needs a CosmoHub account; the script asks for the e-mail and password at a prompt and stores neither. Diffsky is read from a public HTTPS server and needs no account: the reader requests only the byte ranges that hold the needed columns, so only a small part of the 110 GB of source files is transferred.

Both fetch steps skip what is already stored and intact, so the same command can be run again after an interruption.

Every stored file is listed in a `manifest.json` beside it, with its SHA-256, its source, the command that made it and the package versions.

A 1% sample of both raw catalogues is available for lessons and quick tests. It writes 142,502 Flagship rows and 99,005 Diffsky rows to `outputs/data/sample/` and takes about 40 MB in total.

```bash
python scripts/acquisition/sample.py --make
python scripts/acquisition/sample.py --verify
```

The [dataset notebook](notebooks/acquisition/dataset.ipynb) describes the rows of the full raw catalogues and compares redshift, magnitude and colour after the same cuts. The following notebooks measure what changes during [harmonisation](notebooks/catalogue/harmonisation.ipynb), [Rubin Year 1 noise](notebooks/catalogue/noise.ipynb) and [lensing selection](notebooks/catalogue/selection.ipynb), then [compare the stages and check the samples against Rubin Year 1](notebooks/catalogue/validation.ipynb).

## Layout

```
manifoldcloud/        the Python package
  core/               settings, logging, provenance, sampling, figure style and catalogue comparisons
  acquisition/        Diffsky reader and fetch, Flagship queries, CosmoHub client, status, a sample of the raw rows
  catalogue/          mentor's reference preparation, run on the full catalogues on 5 December 2026
                      students check their own conversion against this version
scripts/              command-line entry points
  acquisition/        fetch the raw data, check acquisition and make a sample
  catalogue/          build and validate the combined catalogues
  check_environment.py check the installed environment
tests/                run offline with fabricated data
  core/               settings, logging, provenance, figure style and comparisons
  acquisition/        readers, fetch commands, status and sampling
  catalogue/          preparation, selection and validation
notebooks/            tutorial notebooks, stored without outputs
  acquisition/        comparison of the two full raw catalogues
  catalogue/          harmonisation, noise, selection and validation
config/default.toml   catalogue names, columns, sky box, cuts and seeds
config/figures.toml   shared settings for figures
documents/            guides and the decisions log
outputs/              generated data, figures and tables (ignored by git)
  data/               raw and combined catalogues, manifests and samples
  figures/            figures from production runs of the scripts
  tables/             summary tables from production runs of the scripts
report/               LaTeX sources of the written reports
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
- **Diffsky** synthetic galaxy catalogue `lsst_dp2_10_22_2026`, patch 14, read from its author's folder on the [NERSC portal](https://portal.nersc.gov/cfs/hacc/aphearin/diffsky_data/lsst_dp2_10_22_2026/). It is the reference catalogue.

Both are used over the same 32.2289 deg² of sky, at right ascension 180° to 210° and declination 75.6385° to 80.9313°. The [decisions log](documents/decisions_log.md) records why the roles and the build were chosen. The catalogues belong to their providers and carry their own terms of use and citation requirements. Check those terms before sharing any file derived from them.

## Tools this project builds on

The environment includes [RAIL](https://github.com/LSSTDESC/rail) and [qp](https://github.com/LSSTDESC/qp) from the LSST Dark Energy Science Collaboration, [photerr](https://github.com/jfcrenshaw/photerr) for Rubin photometric noise, and `umap-learn`, `minisom`, `somoclu` and `openTSNE` for map training.

## How the code was written

AI coding assistants helped write the first pipeline, the restructuring and the reference version of the catalogue module under the mentor's direction and review. The first build's plan, instructions and run report remain in Git history. The last commit that holds them is `415ebef`.

## Licence

The code is released under the MIT licence; see [LICENSE](LICENSE). The licence does not cover the catalogue data.
