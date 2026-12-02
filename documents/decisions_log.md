# Data pipeline decisions

## 2026-11-25 overnight run

- The overnight prompt authorises local Git initialization and a baseline commit. The baseline contains the existing environment recipe and documents.
- The overnight prompt uses a repository virtual environment with the mentor's installed packages, limits live acquisition to the four-shell Diffsky pilot, defers S08, S09 and full S05, and sets the overnight data root to the ignored `data/` directory.
- S00 uses the mentor environment's existing build tooling for editable installation to avoid downloading build dependencies outside the package allow-list.
- S01 used approved outbound access to PyPI after the restricted sandbox could not resolve the package index. The three requested distributions resolved pytest's required dependencies `iniconfig` and `pluggy` inside `.venv`. The mentor conda environment was unchanged.
- S02 uses noise seeds 42 and 43 for Flagship and Diffsky, respectively, and a student subset fraction of 0.02. These are configurable defaults for reproducible runs and can be revised after the mentor measures the final files.
- S04 keeps fsspec's HTTP file interface and uses strict 206 responses, exact range endpoints, bounded metadata caching and coalesced prefetch. The Diffsky server reports `*` for total size in `Content-Range`; the reader accepts this with the exact offsets and verifies the received length. HEAD supplies the file size.
- The initial S00 editable install used pip's default ephemeral wheel-cache location. Pip reported that temporary path outside the repository. Later installs and test runs directed scratch files inside `.venv/` or `data/`.
- S05 records the magnitude histogram peak and the floor-halo counts in each raw manifest entry before applying the i < 26.5 selection. The S11 depth check needs the fainter rows and can now use the recorded counts without downloading the shell again.
- S05's four-shell row checks and checksums passed on all three pilot runs, but end-to-end speed reached 0.468, 0.501 and 0.640 MB/s against the unchanged >2.0 MB/s gate. The second run batched HDF5 object headers and removed fixed request-batch waits. The third used 128 KiB metadata blocks and a 64 KiB coalescing gap. The pilot scripts and verified data are available, and throughput is blocked. The downstream checks use the verified pilot files. The mentor can choose a local Globus transfer for full S05.
- S07 implements in-memory authentication and the no-network manual mode. The optional `--keyring` feature is omitted because it would require a dependency beyond the approved environment and the overnight workflow uses no persistence for credentials. Live response envelopes, API permission and download-token behaviour remain mentor checks.
- S11 uses projected Parquet scans with DuckDB's exact medians, a 1 GB memory setting, and scratch under the configured data root. Diffsky depth uses the uncut S05 counts. The optional live support-file check fetched 1,233,976 bytes. The `lsst2023` comparison aligns the 1 Å grids and uses a 1e-12 tolerance for floating-point interpolation. The largest measured difference was 6.12e-14.
- S12 uses `sample` for science membership and a separate `control_sample` boolean because the selections overlap. It stores the original rows and noisy magnitudes side by side. Numerical step order and a fixed batch size determine the seeded random stream. Output Parquet and summary JSON reproduce byte for byte. Provenance manifests record the new run time.
- S13 selects the configured 2% of science rows by `random_index` and keeps 21 analysis columns. The Diffsky pilot and separate synthetic Flagship fixture opened with pandas in the overnight virtual environment. The named `umapz` student interpreter was not available in the standard mentor or user conda locations, so its runtime check remains pending.

## 2026-11-25 single environment and acquisition module

- One conda environment, `ManifoldConda`, defined by the root `environment.yml`, replaces the mentor environment, the repository virtual environment and the separate student recipe. The students work on MacBooks, so only macOS is supported. Key packages are pinned to the minor release. `environment.lock.yml` records the exact versions that passed `scripts/check_environment.py`.
- RAIL is part of the environment: `pz-rail-base`, `qp-prob` and `tables-io` from conda-forge and `pz-rail-som` from PyPI. `pz-rail-astro-tools` is left out because it wraps the same `photerr` that the project calls directly. RAIL 2 has no UMAP stage.
- The package has three modules. `core` holds settings, logging and provenance. `acquisition` holds the Diffsky reader and fetch, the Flagship queries, the CosmoHub client and a status report. `catalogue` holds the pilot harmonisation, sizes, noise and validation. Development from `catalogue` onwards belongs to the students. The files in `scripts/` for acquisition only call functions in the package.
- Catalogue data default to `outputs/data/`. Figures and summary tables made by the scripts go to `outputs/figures/` and `outputs/tables/`. `report/` is reserved for the LaTeX sources of the written reports.
- Manifests record local sources relative to the folder that holds the manifest, and commands by their script path in the repository, so no machine-specific path is stored.
- The full Diffsky acquisition uses the public HTTPS server. The pilot was slow because each request waits 0.4 to 0.9 s before its first byte and the pilot shells are small; one stream carried 16 MiB in 2.1 s. The largest shell (step 127, 3.94 GB) needs 289 MB of column data in 75 requests of at most 8.4 MB. The 67 shells answered a size request and total 116,531,444,695 bytes. The estimate for the full run is 2 to 4 hours and is untested at that scale.
- The Diffsky fetch now also stores the filter transmission curves, repeats a failed remote shell after 30 s and 120 s, and sends no project name in its request headers.
- `scripts/fetch_flagship.py --verify` replaces the verification snippet in the reproduction guide. Manual mode is the recommended route to CosmoHub because the API mode has only been tested against fabricated replies.
- Measured on fabricated Flagship rows: a zero or negative flux in any band, an axis ratio of 1.0001 or a bulge fraction of 1.0001 makes harmonisation reject the whole batch. These limits are left for the catalogue stage to resolve.

## 2026-11-26 Flagship acquired through the CosmoHub API

- The count query and the data query ran through CosmoHub's web API, its first use against the live service. The calls match those made by the CosmoHub website on this date: sign-in with `GET /user`, `GET /catalogs/syntax`, `POST /queries`, `GET /queries` and the `download_results` address.
- Counts in the mirror box: 31,872,074 objects, all of `kind` 0 or 1. Noiseless i < 26.5: 15,393,044. i < 25.5: 7,730,176. i < 25.3: 6,701,647. i < 24.5: 3,713,082. i < 24.1: 2,736,498. The density at i < 25.3 is 194,943 per deg², 1.2% above the reference of 192,700.
- `flagship.parquet` holds 15,393,044 rows and 26 columns in 1,533,638,503 bytes. SHA-256: `3e2338f75779cde908560addda337bf86612b9883b76ba22dace1cdb3ea5d08f`. `counts.parquet` SHA-256: `1e9f4d24833bb462aedf13a532e0d526ad342879ab3e4710a7720bdd29cfb8c6`. The query and the download took about eight minutes.
- `scripts/fetch_flagship.py --verify` passed: every row lies inside the box, is a galaxy and has noiseless i < 26.5, and the row count equals the count query.
- Manual mode (`--mode manual` and `--input`) was removed at the mentor's request once both queries had passed, and `--mode` no longer exists. The manifest records the commands as they were run, `--mode api --count --submit` and `--mode api --submit`. If CosmoHub changes its API, the browser route can be restored from the commit before this change.
- Measured on the acquired rows: all six fluxes are positive and finite, both axis ratios lie between 0.108 and 1, and `bulge_fraction` lies between 0 and 1. The 728,425 rows with `dominant_shape` 0 have `bulge_fraction` exactly 1 and `disk_r50` exactly 0.
- `galaxy_id` numbers the galaxies inside one halo: it takes 5,373 distinct values, and it is 0 exactly where `kind` is 0. The pair `halo_id` and `galaxy_id` is unique. The pilot harmonisation copies `galaxy_id` alone into `gal_id`; this is left for the catalogue stage to resolve.
- Still open: the outcome of the three column checks in step 1.1 of the reproduction guide; whether CosmoHub accepts scripted use, since it publishes no API documentation or policy; and `--check-only`, which has not been run against CosmoHub.
- Still open: the access terms for Diffsky. On this date the HTTPS address served the files without credentials. The OpenCosmo portal marked the Diffsky dataset as restricted to the OpenCosmoALCF Globus group and its galaxy-catalogue product as unrestricted.

## 2026-11-26 Diffsky acquired; the same steps for both catalogues

- The full Diffsky extraction ran on this date with the command then named `--verify-full`. The manifest records 63 shells between 14:50 and 16:23 UTC, about an hour and a half; the four pilot shells of 25 November were kept. The earlier estimate was 2 to 4 hours.
- The 67 shells hold 8,754,707 rows with noiseless i < 26.5 out of 54,676,739 source rows. No shell is empty. The shells take 1,956,278,079 bytes and the transmission curves 1,233,976 bytes. Together with Flagship the acquired files take 3.5 GB; the earlier estimate of 10 GB included the products.
- `scripts/acquisition_status.py` reports the acquisition as complete: 67 of 67 shells, the curves and the four Flagship files match their checksums.
- At the mentor's request both fetch scripts now take the same three steps: `--check`, `--fetch` and `--verify`. Only the sign-in differs. For Flagship, `--check` replaces `--count --submit`, `--fetch` replaces `--submit`, and `--resume ID` is an option of either. For Diffsky, `--check` replaces `--dry-run --verify-full` and `--fetch` replaces `--verify-full`. The manifests keep the commands as they were run.
- `scripts/fetch_diffsky.py --verify` is new and offline. It recomputes every checksum and confirms that each shell has the columns and the row count in its manifest record, that every row carries its own step and has noiseless i < 26.5, that the four reference shells have the source counts of the pipeline plan, and that the curves are intact. It passed on the stored shells.
- The Diffsky density at noiseless i < 25.3 is 141,722 per deg², counting every stored row. Flagship has 194,943 per deg² at the same limit. No reference value is set for Diffsky, so the check reports the number without judging it. The difference is left for the catalogue stage to examine.
- `--check` and `--fetch` for Flagship no longer query CosmoHub when the result of the present query is stored and matches its checksum; `--refresh` queries again. Diffsky already skipped intact shells. The calls to CosmoHub are unchanged, but the new option names have run only against fabricated replies and against the stored files.
- `--verify-pilot` was removed with its throughput gate of 2 MB/s, which the pilot never passed for the reason recorded on 25 November. `--check-only` is now `--columns` and has still not been run against CosmoHub.

## 2026-11-26 Clean-up after the acquisition

- `scripts/make_flagship_query.py` was removed. It wrote the SQL to paste into the CosmoHub website; the fetch now writes the SQL beside its results. Its two SQL files moved to `tests/queries/`, where a test compares the query builder with them. They are identical to the stored `query.sql` and `count_query.sql`.
- `pilot_steps` was removed from `config/default.toml`; no code read it.
- `--byte-limit` was removed from the Diffsky fetch. It capped the transfer of the pilot run. The reader keeps its transfer limit, which its own tests use.
- `CosmoHubClient.cancel` was removed; no command called it.
- The ignore rule for `/data/`, the data folder of the first build, was removed.
- Conda holds only `base` and `ManifoldConda`. The package cache that no environment used was cleared, which freed 1.1 GB.
- `--columns` was kept until the mentor has run it once against CosmoHub.
- A `scratch/` folder at the repository root, created by the mentor and ignored by git, holds quick notes, scripts and prompts for one-off tasks. No tracked file depends on it.
- At the mentor's request the instructions given to the AI coding assistant for the first build and the run report of that build moved from `documents/archive/` to the mentor's `scratch/` folder. They remain in the git history; the last commit that holds them is `415ebef`. The pipeline plan stays in the archive because the code and the guide cite it.
- The tracked copies of the two Flagship queries were removed at the mentor's request, because the fetch stores the SQL it sends beside its results. `scripts/fetch_flagship.py --verify` now also confirms that this stored SQL is the query that the settings describe. The tests still run both queries on fabricated rows.
- `outputs/` is kept for production runs, at the mentor's request. The figures, the summary table and the data products of the four-shell pilot moved to the mentor's `scratch/` folder, and the pilot figures and table are no longer tracked; the last commit that holds them is `415ebef`. `scripts/validate.py` always writes to `outputs/figures/` and `outputs/tables/`, whatever shells it is given; this is left for the catalogue stage to resolve.

## 2026-11-26 Diffsky fetched again with the present command

- The mentor ran `scripts/fetch_diffsky.py --fetch --refresh`, which read all 67 shells and the transmission curves again. The run took 102 minutes, from 17:39 to 19:21 UTC. The manifest now records this command for every Diffsky file; these records replace those of the first run and of the pilot.
- The result equals the first run: 8,754,707 rows kept out of 54,676,739, no empty shell, and the same total of 1,956,278,079 bytes for the 67 shells.
- `scripts/fetch_diffsky.py --verify` passed on the rewritten shells, and `scripts/acquisition_status.py` reports the acquisition as complete.

## 2026-11-27 A sample of the raw catalogues

- `python scripts/make_raw_sample.py --make` writes both samples to `outputs/data/sample/`, and `python scripts/make_raw_sample.py --verify` checks the samples against their manifest.
- Flagship keeps rows where `random_index < fraction`. The raw Diffsky rows carry no random number, so Diffsky keeps rows where `uniform_from_id(gal_id) < fraction`. At a fraction of 0.01 the samples hold 154,354 Flagship rows and 87,804 Diffsky rows.
- The identifier hash moved unchanged from `catalogue/harmonise.py` to `core/sampling.py`. The caller in the harmonisation code now imports and uses it. This is the only change to the catalogue module.
- The sample drops the Flagship schema's `comments` metadata, which names the account holder. `--withhold` lets the command make a copy without specified columns.

## 2026-11-28 The environment check reports where the packages came from

- `scripts/check_environment.py` has a new line, `channels`. It reads the record that conda keeps for each installed package under `conda-meta/` and fails if a package did not come from a channel that `environment.yml` names. On the mentor's Mac it reports 339 conda packages, all from conda-forge. Packages installed by pip have no such record and are not counted.
- The reason is that `conda env create` uses the channels of the recipe first and then the channels of the user's own conda settings. A conda that was installed with Anaconda or Miniconda normally has Anaconda's own channel in its settings, so a build there can take packages from it. The question came up on 28 November 2026, when a student's first install printed a notice from that channel.
- Listing `nodefaults` among the channels of `environment.yml` was tried and withdrawn. With conda 26.9.4, `conda env create --dry-run` still used an extra channel from the user's settings and treated `nodefaults` as one more channel. The recipe is unchanged.
- The check has run on the mentor's environment and on fabricated records. It has not yet run on an environment that mixes channels.

## 2026-12-02 Combined catalogues and the Rubin Year 1 lensing selection

- The mentor's reference preparation keeps all acquired galaxies in `outputs/data/catalogue/flagship.hdf5` and `outputs/data/catalogue/diffsky.hdf5`. Each column is a root HDF5 dataset. Datasets use gzip level 4, byte shuffling and chunks of 262,144 rows. File attributes record the preparation settings and measured selection statistics, with a SHA-256 manifest beside the files.
- `id` is the row number starting at zero. Flagship keeps its unique pair `halo_id`, `galaxy_id`; `galaxy_id` numbers the galaxies within a halo. Diffsky keeps its unique `gal_id`. Rows follow Flagship file order and ascending Diffsky shell step.
- The CLI and filenames use `flagship` and `diffsky`. The combined build retires the standalone harmonisation and Year 1 Parquet commands and the `--steps` and `--student-only` options. The `sample` boolean replaces the brightness-only sample and the separate control flag. There is one output per full catalogue. The former 2% hand-off, the fixed median-size gates, and the magnitude-error and faint-tail gates were retired. Validation reads the combined files and computes statistics with NumPy and pandas. The environment smoke check now covers the combined HDF5 layout with `tables_io`.
- Rubin Year 1 noise uses `photerr.LsstErrorModel` with `nYrObs=1`, `extendedType="auto"`, `majorCol="a_hl"`, `minorCol="b_hl"`, `sigLim=1`, `ndMode="sigLim"`, `absFlux=False` and `decorrelate=True`. Seeds 42 and 43 feed a single generator per catalogue across batches of 250,000 rows. Measurements below the one-sigma flux limit are put at the galaxy's own limit. All observed magnitudes are present. The measured seeing is 1.02 arcsec in r and 0.99 arcsec in i.
- The selection combines r and i signal using inverse flux-error variance and takes the ratio of the squared galaxy second-moment radius to the effective squared seeing radius. The component factors 1.46 for disks and 4.66 for bulges come from the radial second moments of exponential and de Vaucouleurs profiles. The shape calculation uses Chang et al. (2013), equation 13, with coefficients 1.58, 5.03 and 0.39. It follows the combination in `SOMZCloud/DATASET/Y1/OBSERVE.py` (Zhang et al. 2026) with co-added photometry. The effective density weights each selected galaxy by `0.26**2 / (0.26**2 + shape_noise**2)` from Chang et al., equation 9.
- The strict cuts are `16 < mag_i_obs < 24.1`, `0 < z_true < 3`, `snr > 10`, `resolution > 0.1` and `shape_noise < 0.26`. The lensing quantities must be finite. Both catalogues cover 34.3774 square degrees, or 123,758.64 square arcminutes, for density calculations.

### Full-catalogue measurements

The build took 83.93 seconds and the validation took 17.48 seconds on 2 December 2026. Both files passed checksum verification. The Flagship 2 file occupies 1,567,729,431 bytes and the Diffsky file occupies 912,379,205 bytes.

| Quantity | Flagship 2 | Diffsky |
| --- | ---: | ---: |
| Rows | 15,393,044 | 8,754,707 |
| Noiseless i < 24.1 | 2,736,497 | 2,228,537 |
| Median a_hl at 23.5 < i < 24.5 (arcsec) | 0.3728 | 0.3864 |
| Median second-moment radius (arcsec) | 0.4436 | 0.5671 |
| First three mag_i_obs | 25.0782, 25.9802, 26.1475 | 25.9616, 24.3575, 25.8803 |
| First three mag_i_err | 0.3786, 0.4773, 0.7526 | 0.7526, 0.2052, 0.4408 |
| First three snr | 3.1476, 4.0675, 1.8755 | 2.6182, 7.5422, 4.0871 |
| First three resolution | 0.9942, 0.1710, 1.4187 | 1.1436, 8.4884, 0.5432 |
| First three shape_noise | 1.3815, 1.8373, 2.2206 | 1.6637, 0.3755, 1.3073 |
| After observed i cut | 2,780,383 | 2,256,302 |
| After redshift cut | 2,780,383 | 2,234,624 |
| After snr cut | 2,486,690 | 2,025,588 |
| After resolution cut | 2,325,688 | 2,022,020 |
| After shape noise cut | 1,710,751 | 1,585,555 |
| Sample per square arcminute | 13.823 | 12.812 |
| Effective sample per square arcminute | 11.041 | 10.076 |
| Sample median z_true | 0.6056 | 0.7598 |
| Sample median snr | 34.15 | 30.22 |
| Sample median resolution | 1.813 | 2.183 |
| Sample median shape_noise | 0.1203 | 0.1294 |
| Missing observed magnitudes | 0 | 0 |
| Noiseless i < 25.3 | 6,701,641 | 4,872,010 |
| Median i error at noiseless 24.0 < i < 24.2 (mag) | 0.128834 | 0.132963 |

- The Diffsky sample contains one fewer galaxy than the 1,585,556 reference, within the 0.2% tolerance. All other primary reference values matched at the stated precision.
- The stored CosmoHub count at noiseless i < 24.1 and the count from the double-precision flux conversion were both 2,736,498. One raw magnitude of 24.09999949958631 rounds to the cut in the float32 catalogue, leaving 2,736,497.
- The model gave fabricated i errors of 0.0723931, 0.1453296 and 0.2310222 mag for a point source and the two extended size examples, respectively.
- Diffsky depth checks passed for steps 442, 392 and 300. Their bright floor-halo shares were 63.3134%, 1.3783% and 0.0000%, and the peak magnitude bins were 22.0–22.5, 24.5–25.0 and 26.5–27.0. All six throughput curves matched `lsst2023` over 8,500 samples per band. The maximum absolute differences in u, g, r, i, z and y were 1.51e-15, 4.19e-15, 2.24e-14, 6.12e-14, 1.53e-14 and 1.47e-14. Acquisition verification still reported complete.

### Comparison with the earlier selection code

Each comparison changes one setting at a time on the full catalogues.

| Choice | Reference preparation | Earlier code | Measured effect |
| --- | --- | --- | --- |
| Signal-to-noise from a magnitude error | `1 / (10**(0.4 * err) - 1)`, the inverse of the photometry model's relation | `1 / ((2.5 / ln(10)) * err)` | The earlier factor selects 1,528,539 Flagship 2 and 1,416,509 Diffsky galaxies. |
| Seeing for the lensing size ratio | The noise model's r and i seeing of 1.02 and 0.99 arcsec, from photerr 1.6.0 with the LSST v1.9 throughputs | 0.83 and 0.80 arcsec from Ivezić et al. (2019) | The earlier seeing selects 1,884,805 Flagship 2 and 1,710,424 Diffsky galaxies. |
| `absFlux` | Off. A negative flux is assigned the one-sigma magnitude limit. | On. A flux below minus one sigma becomes a detection with positive flux. | Every sample flag agreed. For observed i < 24.1, enabling it changed 40,423 of 2,780,943 Flagship 2 u magnitudes (1.45%) and 33,468 of 2,257,341 Diffsky u magnitudes (1.48%). |
| Faint cut | `cuts.year1_i = 24.1` | 24.05 | The earlier cut selects 1,707,794 Flagship 2 and 1,577,098 Diffsky galaxies. |
| Noise aperture size | Flux-weighted quadrature of the bulge and disk axes | Flux-weighted mean of the axes | The median per-galaxy increase in geometric half-light radius over all rows is 0.53% for Flagship 2 and 1.91% for Diffsky. For noiseless i < 24.1, the increases are 0.42% and 2.28%. |
| Lensing magnification | Intrinsic photometry and sizes | Sizes scaled by the square root of the magnification | No comparison was measured. |

- In the 1% probe, 27,748 Flagship 2 rows had observed i < 24.1. Of these, 21.83% were at their u-band one-sigma flux limit, 57.82% had u-band signal-to-noise below 3 and 78.21% were below 5.
- The Diffsky shape-noise count differs by one at both faint limits. A galaxy passing the earlier cuts has shape noise 0.25999998557 before rounding and the stored value equals the float32 representation of 0.26. The strict comparison at the stored precision excludes it.

## 2026-12-02 Repository layout, lock files and code conventions

- Git ignores all of `outputs/`, including generated data, figures and tables. Exploratory products belong in `scratch/`. The ignore rules for the former lecture folder and Node.js dependencies were removed.
- Manifest updates take an exclusive lock on the containing directory so concurrent writers keep every entry and leave no lock file behind. Combined catalogue builds publish atomically and concurrent builds of the same catalogue write identical bytes.
- Removed `environment.lock.yml`, the hand-generated snapshot of package versions from 25 November 2026. The project uses `environment.yml` as its recipe and records the relevant package versions in each manifest. The command `conda env export -n ManifoldConda --no-builds` can write the snapshot again.
- Removed `python-duckdb` from the recipe because the catalogue validation uses NumPy and pandas. The installed environment still has its original packages.
- Removed `--withhold` and `--folder` from the sample command because it now makes one full-column sample. A sample written with `--withhold` no longer verifies and is replaced by the full sample.
- The two-catalogue notebook now looks for the single sample folder by default. It still accepts the earlier sample without Flagship redshift columns.
- Removed the test cases for retired build and acquisition options. The remaining cases check invalid combinations of options the commands still define.
- Updated the package description and dependencies to cover both acquisition and preparation.
- Notebooks, scripts and tests mirror the package folders wherever they have content. The scripts use the names of the modules whose `main()` functions they call.
- The notebooks now contain `acquisition/two_catalogues.ipynb` and the catalogue series `catalogue/{harmonisation,noise,selection,validation}.ipynb` in reading order.
- The scripts now contain `acquisition/{fetch_flagship,fetch_diffsky,sample,status}.py` and `catalogue/{build,validate}.py`, with the environment check at the top level.
- Tests of configuration, logging and provenance moved to `tests/core/`, acquisition tests to `tests/acquisition/` and preparation and validation tests to `tests/catalogue/`.
- Raw manifests written before this date name the commands by their earlier paths; they record what was run and are not rewritten.
- Ruff applies the project's import order and checks syntax, undefined names and unused imports. EditorConfig preserves Python blank-line indentation, and markdownlint leaves long prose paragraphs intact.
- Applied the Python conventions to the package, including argument and return annotations, documentation of scientific units and methods, and line wrapping that preserves the executable syntax trees.
- Applied the conventions to scripts, tests and notebook code. Notebook JSON uses four-space indentation and stores every code cell without outputs or an execution count.
- The development guide records the repository layout and the Python conventions of the mentor's LensCloud project, including the editor settings and spelling policy.
- The spelling dictionary records reviewed project terms and file-specific tokens. It uses both US and UK English.
