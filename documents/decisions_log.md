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

## 2026-12-03 Catalogue stage comparisons and the lensing resolution cut

### Resolution and the lensing sample

The sole change to the preparation settings is `selection.resolution_min = 0.5`. The selection sets `sample` for galaxies with finite lensing measurements satisfying `16 < mag_i_obs < 24.1`, `0 < z_true < 3`, `snr > 10`, `resolution > 0.5` and `shape_noise < 0.26`. [Catalogue settings](../config/default.toml)

The resolution is R = r_gal² / r_PSF², the squared galaxy radius before seeing divided by the squared point-spread-function radius, as in equation 15 of Chang et al. (2013, MNRAS 434, 2121). Both radii are light-weighted second moments without an additional weight function. The radius is 1.46 times the half-light radius for an exponential disc and 4.66 times it for a de Vaucouleurs bulge. For a Gaussian point-spread function it is about 0.60 times the seeing full width at half maximum. The noise model gives 1.02 arcsec in r and 0.99 arcsec in i.

Chang et al. use a shape-noise cut of 0.26 as their fiducial case in equation 19 and fit the shape-noise formula over 0.2 ≤ R ≤ 43. The earlier floor of 0.1 came from the mentor's `OBSERVE.py`. At R = 0.1, the shape-noise cut requires a signal-to-noise above 34. Among rows in the observed window passing the signal-to-noise cut, 6.5% of Flagship 2 and 0.2% of Diffsky have R below 0.1. The HSC cut corresponds approximately to R ≥ 0.43 and the DES cut to R > 0.5, with those surveys using weighted sizes. The chosen floor of 0.5 lies inside the fitted range, removes the larger Flagship 2 tail of very small galaxies, and keeps both effective densities near the Rubin Year 1 reference of 10 per square arcminute. A floor of 1.0 takes the effective densities down to about 7.5 and 7.8. The comparisons use Mandelbaum et al. (2018, PASJ 70, S25), Zuntz et al. (2018, MNRAS 481, 1149), Gatti et al. (2021, MNRAS 504, 4312) and the LSST DESC Science Requirements Document (2018, arXiv:1809.01669).

For the same half-light radius, a pure bulge has 3.2 times the second-moment radius of a pure disc and roughly ten times its resolution. In the observed Flagship 2 window, median R is 0.9 for bulge fractions below 0.25 and 4.0 for pure bulges. Resolution scales with the inverse square of seeing, so changing the seeing from 0.99 to 0.80 arcsec would multiply R by 1.53 for the same galaxy.

| Resolution limit | Pure disc half-light radius in i (arcsec) | Signal-to-noise needed at the shape-noise limit | Flagship 2 removed by this cut alone | Diffsky removed by this cut alone |
|---:|---:|---:|---:|---:|
| 0.1 | 0.13 | 34 | 52,470 | 847 |
| 0.5 | 0.29 | 21 | 357,260 | 128,642 |
| 1.0 | 0.41 | 17.5 | 630,020 | 383,294 |

### Catalogue composition

Flagship 2 stores centrals as `kind = 0` and satellites as `kind = 1`. Its query retains both, and the 31,872,074 rows in the source box already satisfy the rule. The combined column `is_central` records this distinction. According to the Euclid data product description, the higher codes in the broader True Universe catalogues include quasars, high-redshift galaxies, strong lenses and globular clusters. The Flagship 2 paper describes how centrals and satellites populate their haloes (Euclid Collaboration, Castander et al. 2025, A&A 697, A5).

Diffsky's `is_synthetic` flags centrals added in haloes drawn down to about 10^10.5 solar masses, below Last Journey's resolution of about 10^11.6 solar masses. These rows have modelled photometry, sizes and lensing shear, with random positions inside the patch. Keeping them maintains completeness at faint magnitudes for the colour and redshift study. This follows the Diffsky documentation and the use of added faint galaxies in cosmoDC2 (Korytov et al. 2019, ApJS 245, 26, section 5.1.3).

Diffsky stores `p_merge` as zero for satellites that still exist and near one for satellites merged into their central. The central receives the merged light and mass, and the satellite row becomes about 15 magnitudes fainter. The noiseless i < 26.5 acquisition limit leaves every stored Diffsky `p_merge` at zero, so a separate cut would keep the same rows. Flagship 2 has no synthetic rows and its combined `p_merge` is missing.

### The comparison window and standard figures

Every comparison uses the strict window `selection.i_min < i < cuts.year1_i` and `selection.z_min < z_true < selection.z_max`, or 16 < i < 24.1 and 0 < z < 3. The noiseless comparison applies it to noiseless i and draws noiseless photometry. The observed comparison applies it to observed i and draws observed photometry. The sample uses the stored `sample` flag and observed photometry. Both catalogues cover 34.3774 square degrees, or 123,758.64 square arcminutes.

The mentor confirmed the bright limit of 16, which also appears in `OBSERVE.py`. Below it, Diffsky can have over twenty times as many galaxies in a magnitude bin. From i = 16 through the bins shown below, Flagship 2 has about 1.2 to 1.6 times as many. Moving the bright limit to 18 would remove another 0.5% and 0.4% of the lensing samples and shift their mean redshifts by about 0.003. The acquisition continues to keep the bright rows.

| Noiseless i interval | Flagship 2 | Diffsky | Flagship 2 / Diffsky |
|---|---:|---:|---:|
| 12 to 13 | 2 | 41 | 0.05 |
| 13 to 14 | 9 | 118 | 0.08 |
| 14 to 15 | 93 | 270 | 0.34 |
| 15 to 16 | 457 | 594 | 0.77 |
| 16 to 17 | 1,909 | 1,560 | 1.22 |
| 17 to 18 | 6,830 | 4,626 | 1.48 |
| 18 to 19 | 20,737 | 13,037 | 1.59 |
| 19 to 20 | 56,770 | 37,139 | 1.53 |

Shared figures use the same plotting functions at each stage. The numbers figure shows galaxies per square arcminute per unit redshift over bins of 0.05, and galaxies per square degree per magnitude over i bins of 0.25 on a log scale. Corners use unit-area 60-bin diagonals and 60 by 60 density grids smoothed by a one-cell Gaussian below the diagonal. Each catalogue's contours enclose 25%, 50% and 75% of the density within range, with line widths 1.6, 1.1 and 0.7. Up to 8,000 galaxies of each catalogue are sampled without replacement with random seed 0. Each panel draws points inside both ranges and outside their own catalogue's 75% contour. The two sets of points are shuffled together and drawn under the contours.

Comparisons cover true redshift, i magnitude, five adjacent colours, logarithmic major half-light radius in arcseconds, and axis ratio. Bulge fraction and stellar mass are excluded from comparisons. Tables give the median of each catalogue, Flagship 2 minus Diffsky, and the Kolmogorov–Smirnov distance. The latter is the largest separation between the two cumulative distributions. Later stages also give the previous distances and the changes. Stage-change plots show normalised before-and-after distributions in 40 bins. Share-kept plots divide the after count by the before count and leave bins with fewer than 50 before empty.

| Quantity | Final plotting range |
|---|---|
| True redshift | 0 to 3 |
| i | 16 to 24.1 |
| u − g | −1.5 to 3.0 |
| g − r | −0.5 to 2.5 |
| r − i | −0.5 to 1.8 |
| i − z | −0.5 to 1.3 |
| z − y | −1.0 to 1.25 |
| log₁₀ major half-light radius in arcsec | −1.3 to 0.6 |
| Axis ratio | 0 to 1 |

All three stages fit these ranges under the 2% exclusion threshold. The largest exclusions for i − z, z − y, size and u − g were 1.558382%, 1.152990%, 0.731962% and 0.428752% respectively.

### Notebook structure and figure style

The acquisition notebook is now `notebooks/acquisition/dataset.ipynb`. It reads the full raw catalogues, explains the rows, converts their photometry to a common form, applies the window, and compares the catalogues in one and two dimensions. The old 1% input, the `SAMPLE_FOLDER` and `FLAGSHIP_REDSHIFT` settings, the sky map and the separate single-catalogue figures were removed. [Dataset notebook](../notebooks/acquisition/dataset.ipynb)

Harmonisation, noise and selection use six sections in order. **Aim** gives the inputs, rule and elapsed time. **What the stage does** moves from worked examples to measurements on both catalogues. **What it changes in each catalogue** gives before-and-after tables and figures where the values or membership change. **The two catalogues after the stage** uses the shared figures and comparison statistics. **In numbers** gathers the main measurements. **Try it yourself** gives exercises. Validation sets the three stages side by side, measures the samples against Rubin Year 1, and varies the resolution limit and the synthetic-galaxy membership. [Notebook guide](../notebooks/README.md)

The figure settings follow the mentor's LensCloud project. They specify Times-like serif text and STIX mathematics, with body text at 13 pt, axis labels and titles at 14 pt, ticks at 12 pt, legends at 11 pt and figure titles at 16 pt. Standard panels are 5.6 by 4.4 inches, corners use 2.4-inch square panels and change panels are 4.2 by 3.6 inches. Display resolution is 256 dpi. Inward ticks appear on four sides with minor ticks, axes have width 1.0, legends are frameless, and the grid is off. Histograms and bars are unfilled, and maps use log-scaled viridis with empty cells left white. Flagship 2 is `#0072B2`, Diffsky is `#D55E00`, stage comparisons use `#7F7F7F`, `#56B4E9` and `#009E73`, and external reference curves use black. LaTeX, dvipng and Ghostscript were absent on this host, so the settings use `use_tex = false`. [Figure settings](../config/figures.toml)

Commands draw inside `plot_style()` and use `save_pdf()`, with data layers rasterised at 512 dpi and text and axes retained as vectors. The notebooks apply the same style to inline figures. The validation command replaces the eight PNG figures with ten PDFs. The files are `noiseless_numbers`, `noiseless_corner`, `noiseless_structure`, `observed_numbers`, `observed_corner`, `sample_numbers`, `sample_corner`, `sample_structure`, `mismatch` and `sample_redshift_reference`. The summary gains `comparison`, `composition`, `sensitivity` and `reference`. A single-catalogue run writes its own summary only. [Development guide](development.md)

### Build files and execution measurements

The full build took 78.80 seconds. Both files retained their row counts, and the 79 non-sample column digests matched the baseline. The two `sample` arrays are the only changed columns.

| Catalogue | Stored rows | Sample rows | File size (bytes) | SHA-256 |
|---|---:|---:|---:|---|
| Flagship 2 | 15,393,044 | 1,405,961 | 1,567,577,708 | `f35e9a1062798c61136f765c299882c2ee0f419ddf5d2eb95a91277e336ab584` |
| Diffsky | 8,754,707 | 1,457,760 | 912,356,226 | `361eb8c080b0e86190d9688a5927a744c8cad6a7f49fe8469ec6852845aa0f9e` |

| Notebook | Elapsed (s) | Peak kernel resident memory (MiB) | Distinct figures |
|---|---:|---:|---:|
| Dataset | 14.58 | 2,868.3 | 2 |
| Harmonisation | 15.55 | 3,093.5 | 5 |
| Noise | 51.57 | 2,751.3 | 7 |
| Selection | 27.02 | 2,791.5 | 9 |
| Validation | 21.23 | 2,189.8 | 4 |

The full test suite passed 146 cases with two deselected after adding eight figure-style cases, twelve comparison cases and seven validation cases. The new validation cases cover stage windows, a worked KS distance, catalogue composition, sensitivity without file mutation, the Rubin reference integral, ten verified PDFs, and the single-catalogue invocation for Diffsky. The existing single-catalogue Flagship 2 case now checks summary-only output.

### Measured comparisons and catalogue composition

| Stage and catalogue | Rows | Galaxies per arcmin² | Mean redshift |
|---|---:|---:|---:|
| Noiseless Flagship 2 | 2,735,936 | 22.107030 | 0.761520 |
| Noiseless Diffsky | 2,207,558 | 17.837607 | 0.900909 |
| Observed Flagship 2 | 2,780,383 | 22.466173 | 0.767589 |
| Observed Diffsky | 2,234,624 | 18.056307 | 0.908303 |
| Sample Flagship 2 | 1,405,961 | 11.360508 | 0.666985 |
| Sample Diffsky | 1,457,760 | 11.779056 | 0.863803 |

Each stage gives the two medians in Flagship 2 and Diffsky order, their difference, and the KS distance.

| Quantity | Noiseless | Observed | Sample |
|---|---:|---:|---:|
| True redshift | 0.694539, 0.818505, -0.123966, 0.117349 | 0.698215, 0.823065, -0.124850, 0.116607 | 0.600822, 0.760856, -0.160034, 0.161041 |
| i magnitude | 23.211403, 23.226265, -0.014862, 0.022406 | 23.226366, 23.235806, -0.009439, 0.021251 | 22.582296, 22.797652, -0.215356, 0.083510 |
| u − g | 0.398615, 0.278488, 0.120127, 0.129984 | 0.311329, 0.225552, 0.085777, 0.081240 | 0.434038, 0.289957, 0.144081, 0.123640 |
| g − r | 0.619925, 0.458332, 0.161592, 0.169035 | 0.615103, 0.454456, 0.160646, 0.149458 | 0.725100, 0.489342, 0.235758, 0.220596 |
| r − i | 0.460541, 0.431541, 0.028999, 0.097808 | 0.483267, 0.444576, 0.038691, 0.084842 | 0.477100, 0.425232, 0.051868, 0.114335 |
| i − z | 0.239073, 0.284454, -0.045382, 0.115433 | 0.252598, 0.279819, -0.027222, 0.048085 | 0.255440, 0.282503, -0.027063, 0.052915 |
| z − y | 0.163607, 0.208601, -0.044994, 0.147839 | 0.197968, 0.206793, -0.008825, 0.038335 | 0.192434, 0.202806, -0.010372, 0.050496 |
| log₁₀ major half-light radius | -0.350805, -0.330830, -0.019975, 0.100430 | -0.349635, -0.330846, -0.018788, 0.099021 | -0.276171, -0.316035, 0.039864, 0.074667 |
| Axis ratio | 0.571675, 0.566422, 0.005253, 0.064455 | 0.572406, 0.566585, 0.005821, 0.065408 | 0.601590, 0.584563, 0.017027, 0.070943 |

| Stage and catalogue | Centrals | Satellites | Synthetic | Satellites (%) | Synthetic (%) | Largest p_merge |
|---|---:|---:|---:|---:|---:|---:|
| All rows Flagship 2 | 9,922,045 | 5,470,999 | 0 | 35.542021 | 0.000000 | — |
| All rows Diffsky | 7,879,821 | 874,886 | 4,276,878 | 9.993321 | 48.852326 | 0.000000 |
| Noiseless Flagship 2 | 1,760,055 | 975,881 | 0 | 35.669000 | 0.000000 | — |
| Noiseless Diffsky | 1,880,056 | 327,502 | 566,137 | 14.835488 | 25.645396 | 0.000000 |
| Observed Flagship 2 | 1,788,843 | 991,540 | 0 | 35.661993 | 0.000000 | — |
| Observed Diffsky | 1,904,188 | 330,436 | 576,465 | 14.787096 | 25.796957 | 0.000000 |
| Sample Flagship 2 | 898,282 | 507,679 | 0 | 36.109039 | 0.000000 | — |
| Sample Diffsky | 1,244,568 | 213,192 | 287,938 | 14.624630 | 19.752085 | 0.000000 |

The noiseless Diffsky window has the following synthetic-galaxy shares.

| Redshift bin | Synthetic (%) |
|---|---:|
| 0.00–0.25 | 71.172220 |
| 0.25–0.50 | 49.533976 |
| 0.50–0.75 | 35.379621 |
| 0.75–1.00 | 21.081045 |
| 1.00–1.25 | 8.333333 |
| 1.25–1.50 | 2.624482 |
| 1.50–1.75 | 0.514612 |
| 1.75–2.00 | 0.068848 |
| 2.00–2.25 | 0.011156 |
| 2.25–2.50 | 0.008319 |
| 2.50–2.75 | 0.017396 |
| 2.75–3.00 | 0.000000 |

### Measurements in the full dataset and harmonisation notebooks

| Cumulative noiseless cut | Flagship 2 | Diffsky |
|---|---:|---:|
| All rows | 15,393,044 | 8,754,707 |
| i > 16 | 15,392,483 | 8,753,674 |
| i < 24.1 | 2,735,936 | 2,227,504 |
| 0 < z < 3 | 2,735,936 | 2,207,558 |

Harmonisation kept all rows. The strict noiseless window and its seven photometric medians agree between the raw-derived and harmonised tables when both use the stored precision. The largest raw-to-stored magnitude differences were `1.90492e-6` mag for Flagship 2 and `1.90734e-6` mag for Diffsky. The per-band Diffsky comparison at original provider precision counted 8,754,707 rounded values per band.

| Band | Flagship 2 largest formula difference (mag) | Diffsky values different at provider precision |
|---|---:|---:|
| u | 1.90491593e-06 | 8,754,707 |
| g | 9.53674267e-07 | 8,754,707 |
| r | 9.53674295e-07 | 8,754,707 |
| i | 9.53674153e-07 | 8,754,707 |
| z | 9.53674153e-07 | 8,754,707 |
| y | 9.53674252e-07 | 8,754,707 |

| Harmonisation measurement in the noiseless window | Flagship 2 | Diffsky |
|---|---:|---:|
| Median a_hl at 22 ≤ i < 23 (arcsec) | 0.471157 | 0.495812 |
| Median a_hl at 0.9 ≤ z < 1.1 (arcsec) | 0.422303 | 0.440290 |
| Pure bulges (%) | 11.287289 | 0.000000 |
| Median ratio to the flux-weighted size | 1.003891 | 1.022596 |
| Difference above 10% (%) | 0.640878 | 17.295854 |

### Measured noise and changes to the window

| Band | Point-source 5σ limiting magnitude | Flagship 2 residual half-range | Diffsky residual half-range |
|---|---:|---:|---:|
| u | 24.447360 | 0.442278 | 0.410396 |
| g | 25.665862 | 0.122408 | 0.110086 |
| r | 25.811506 | 0.063781 | 0.064077 |
| i | 25.257963 | 0.069165 | 0.071482 |
| z | 24.524916 | 0.097830 | 0.102182 |
| y | 23.605643 | 0.188391 | 0.198082 |

The residual half-range is half the distance from the 16th to the 84th percentile in the observed window.

| Window measurement | Flagship 2 | Diffsky |
|---|---:|---:|
| Rows in the noiseless window | 2,735,936 | 2,207,558 |
| Rows in the observed window | 2,780,383 | 2,234,624 |
| Rows in both windows | 2,623,776 | 2,118,838 |
| Scattered in | 156,607 | 115,786 |
| Scattered out | 112,160 | 88,720 |
| Net change (%) | 1.624563 | 1.226061 |
| Observed window with noiseless i above 24.1 (%) | 5.632318 | 5.181319 |
| Mean redshift before noise | 0.761520 | 0.900909 |
| Mean redshift after noise | 0.767589 | 0.908303 |
| Median i error for 23.9 < noiseless i < 24.1 | 0.119396 | 0.123071 |

| Colour | Flagship 2 noiseless, observed half-range | Diffsky noiseless, observed half-range |
|---|---:|---:|
| u − g | 0.420603, 0.543618 | 0.343389, 0.470091 |
| g − r | 0.403288, 0.446406 | 0.411231, 0.429825 |
| r − i | 0.335397, 0.357302 | 0.290522, 0.310462 |
| i − z | 0.230295, 0.269092 | 0.206211, 0.253372 |
| z − y | 0.131475, 0.277405 | 0.171138, 0.301066 |

The detection shares use the observed window.

| Catalogue and band | At the 1σ limit (%) | Signal-to-noise < 3 (%) | Signal-to-noise < 5 (%) |
|---|---:|---:|---:|
| Flagship 2 u | 21.930899 | 58.133178 | 78.455882 |
| Flagship 2 g | 1.606901 | 9.205171 | 21.918419 |
| Flagship 2 r | 0.132751 | 1.083268 | 4.314370 |
| Flagship 2 i | 0.021220 | 0.352218 | 3.147696 |
| Flagship 2 z | 0.526438 | 4.325303 | 13.975808 |
| Flagship 2 y | 3.812173 | 20.846337 | 41.717922 |
| Diffsky u | 18.885772 | 50.094647 | 71.574771 |
| Diffsky g | 2.323165 | 9.093655 | 18.781191 |
| Diffsky r | 0.130671 | 1.088192 | 4.021348 |
| Diffsky i | 0.000134 | 0.158505 | 2.226325 |
| Diffsky z | 0.286491 | 3.115423 | 12.436678 |
| Diffsky y | 2.933335 | 19.723497 | 43.576324 |

### Measured selection and Rubin Year 1 comparison

| Cut measurement | Flagship 2 | Diffsky |
|---|---:|---:|
| After 16 < observed i < 24.1 | 2,780,383 | 2,256,302 |
| After 0 < true redshift < 3 | 2,780,383 | 2,234,624 |
| After Signal-to-noise > 10 | 2,486,690 | 2,025,588 |
| After Resolution > 0.5 | 1,759,308 | 1,778,301 |
| After Shape noise < 0.26 | 1,405,961 | 1,457,760 |
| Passing signal-to-noise alone | 2,486,690 | 2,025,588 |
| Passing resolution alone | 2,050,336 | 1,986,669 |
| Passing shape noise alone | 1,773,438 | 1,592,311 |
| Removed by signal-to-noise only | 10,217 | 5,909 |
| Removed by resolution only | 357,260 | 128,642 |
| Removed by shape noise only | 353,347 | 320,541 |

| Selection change | Flagship 2 | Diffsky |
|---|---:|---:|
| Share kept (%) | 50.567170 | 65.235136 |
| Share kept with z < 1 (%) | 55.668970 | 68.550945 |
| Share kept with z ≥ 1 (%) | 34.664114 | 59.111102 |
| Share kept with observed i < 22 (%) | 87.735791 | 98.318752 |
| Share kept with 23.5 < observed i < 24.1 (%) | 14.517027 | 29.231615 |
| Sample mean redshift | 0.666985 | 0.863803 |
| Sample median redshift | 0.600822 | 0.760856 |
| Median observed i before | 23.226366 | 23.235806 |
| Median observed i after | 22.582296 | 22.797652 |
| Median a_hl before (arcsec) | 0.447059 | 0.466824 |
| Median a_hl after (arcsec) | 0.529455 | 0.483020 |
| Median axis ratio before | 0.572406 | 0.566585 |
| Median axis ratio after | 0.601590 | 0.584563 |
| Median g−r before | 0.615103 | 0.454456 |
| Median g−r after | 0.725100 | 0.489342 |

The Rubin reference has redshift density proportional to z² exp[−(z / 0.13)^0.78], normalised to 10 per square arcminute over 0 ≤ z ≤ 3. The sample curves weight each galaxy by 0.26² / (0.26² + shape_noise²), using equation 9 of Chang et al. (2013).

| Weighted distribution | Effective density per arcmin² | Mean redshift | Median redshift |
|---|---:|---:|---:|
| Flagship 2 | 9.199765 | 0.637117 | 0.576919 |
| Diffsky | 9.351711 | 0.825427 | 0.722721 |
| Rubin Year 1 reference | 10.000000 | 0.757024 | 0.650775 |

| Resolution limit and catalogue | Rows | Density per arcmin² | Effective density per arcmin² | Mean redshift | Median redshift |
|---|---:|---:|---:|---:|---:|
| 0.1 Flagship 2 | 1,710,751 | 13.823285 | 11.041021 | 0.675660 | 0.605558 |
| 0.1 Diffsky | 1,585,555 | 12.811671 | 10.076182 | 0.861761 | 0.759774 |
| 0.5 Flagship 2 | 1,405,961 | 11.360508 | 9.199765 | 0.666985 | 0.600822 |
| 0.5 Diffsky | 1,457,760 | 11.779056 | 9.351711 | 0.863803 | 0.760856 |
| 1.0 Flagship 2 | 1,133,201 | 9.156541 | 7.513658 | 0.655209 | 0.592873 |
| 1.0 Diffsky | 1,203,108 | 9.721406 | 7.843973 | 0.862164 | 0.756180 |

At the configured limit, Diffsky without synthetic galaxies has 1,169,822 rows, 9.452447 galaxies and 7.611812 effective galaxies per square arcminute. Its mean redshift is 0.962124 and its median is 0.861337.

## 2026-12-03 Review of the dataset notebook and the corner figure

The mentor reviewed `notebooks/acquisition/dataset.ipynb` and asked for changes to its labels, wording and corner figure. The corner figure, the labels and the colours are shared, so the changes reach every notebook and the validation figures. This entry replaces the description of the corner figure, the catalogue colours and the figure titles in the entry above. No stored column and no measured value changed. [Dataset notebook](../notebooks/acquisition/dataset.ipynb) · [Shared comparison module](../manifoldcloud/core/comparison.py)

### Redshift labels and wording

The letter z named both the redshift and the z band in the same figure. The mentor proposed a subscript for every redshift, and the true redshift is now z_true in labels, titles and printed tables. That is also the name of the stored column. The names z_spec and z_phot are kept for spectroscopic and photometric redshifts. A z without a subscript is the band, and a band letter on its own comes with the word “magnitude” or “band” or sits in a colour. The labels come from `LABELS` in the comparison module.

The comparison tables hold the redshift in a column called `z_true` where they had `z`. The validation summary therefore records the redshift distances under `comparison.<stage>.mismatch.z_true`.

The mentor found the phrase “noiseless window” awkward. A figure title now gives the cuts themselves, written by `cuts_label()`, as in 16 < i < 24.1, 0 < z_true < 3. The stage figures are titled “Noiseless” and “Observed” followed by the cuts, and “Lensing sample”. The function `in_window` is now `passes_cuts`. The harmonisation, noise and selection notebooks still say “window” in their text, which waits for the review of each notebook.

### Colours and text size

Flagship 2 is drawn in `darkcyan` and Diffsky in `darkorange`, which the mentor chose for their contrast. The stage colours and the black reference are unchanged.

The seven-quantity corner is 16.8 inches wide, and a notebook shrinks it to the width of a cell, so its 14 pt labels read at about a third of their size. Text and line widths in a corner are now multiplied by the figure width divided by 11.2 inches, the width of two standard panels, and never by less than one. The seven-quantity corner uses 21 pt labels, 18 pt ticks, a 16.5 pt legend and a 24 pt title. The four-quantity structure corner is 9.6 inches wide and keeps the standard sizes.

### Galaxies outside the 75% contour

The corner drew up to 8,000 randomly chosen galaxies of each catalogue outside its 75% contour. The mentor compared 8,000, 30,000 and 100,000 drawn galaxies with all of them and chose all, because the blended colour of the overlapping points shows how the two distributions compare.

Drawing every galaxy as a point took 15.3 s for six panels, which is about a minute for the 21 panels of the seven-quantity corner. The corner now counts each catalogue's outer galaxies in 240 cells along each axis of a panel and colours each cell by the two counts. The colour is the mean of the catalogue colours weighted by the counts. The opacity of a cell with n galaxies is 1 − 0.7ⁿ, which is the opacity of n overlapping points of opacity 0.3. A single galaxy stays visible and a cell is nearly opaque from about ten. This is the picture that the overlapping points converge to, and the two versions agreed when drawn side by side. The seven-quantity corner is built in 0.8 s. No random draw is involved, so the `points` and `seed` arguments were removed and a figure is the same on every run.

Both catalogues cover the same area of sky, so the colour of a cell shows which catalogue has more galaxies per unit area there. The density that defines the contours is interpolated to the colour cells, so the coloured region ends at the drawn 75% contour.

### Contour line styles

The three contours were solid lines of widths 1.6, 1.1 and 0.7 pt, which the mentor found hard to tell apart. Each level now has its own line style. The 75% contour is solid because it borders the outer galaxies, where a broken line is lost.

| Contour | Style | Width in the seven-quantity corner | Pattern |
|---|---|---:|---|
| 75% | Solid | 1.65 pt | None |
| 50% | Dashed | 1.65 pt | 7.4 pt dashes and 3.3 pt gaps |
| 25% | Round dots | 2.4 pt | Discs 2.4 pt across, 4.1 pt apart |

A first version drew the 25% contour with 1.5 pt dots, which the mentor found hard to see at the size of a notebook cell. Dots of 2.8 pt crowded the small contours. Short dashes and a dash-dot pattern were too close to the 50% dashes, and a white edging added clutter. Filled bands were set aside because they turn grey-brown where the two catalogues overlap.

### Checks

The full test suite passed 152 cases with two deselected. Six cases are new and cover the redshift labels, the blended colours, the galaxies kept outside the 75% contour, the line styles, the text sizes and the catalogue colours. Ruff reported no finding and the style report kept its 53 long code lines.

All five notebooks ran to the end on the full catalogues. Every printed number agreed with the run before the change, apart from the renamed redshift rows and the removed lines that printed the number of drawn galaxies. The validation summary agreed in all 1,642 values once its 12 redshift keys were renamed.

| Notebook | Elapsed before (s) | Elapsed now (s) |
|---|---:|---:|
| Dataset | 14.58 | 11.58 |
| Harmonisation | 15.55 | 15.41 |
| Noise | 51.57 | 48.53 |
| Selection | 27.02 | 24.02 |
| Validation | 21.23 | 21.43 |

The corner PDFs are smaller because each panel holds one image where it held thousands of points.

| Validation figure | Size before (bytes) | Size now (bytes) |
|---|---:|---:|
| `noiseless_corner.pdf` | 6,482,550 | 2,681,353 |
| `observed_corner.pdf` | 7,966,695 | 3,963,459 |
| `sample_corner.pdf` | 7,794,691 | 3,695,801 |
| `noiseless_structure.pdf` | 2,207,058 | 1,029,498 |
| `sample_structure.pdf` | 2,202,394 | 1,012,005 |

The cSpell and markdownlint checks need Node.js, which this Mac lacks, so they remain for the editor. Ten words were added to `cspell.json` for the new code and labels.

## 2026-12-03 Gold-sample limit, size cut, stage name and figure format

The mentor reviewed the faint limit, the plotting format of the catalogue notebooks and the lensing cuts, and decided each point over four rounds of an editing plan. This entry replaces the reasoning for a size limit of 0.5, the sample numbers, the stage colours and the name of the first stage in the two entries above. The stored columns other than `sample` are unchanged. [Default settings](../config/default.toml) · [Shared comparison module](../manifoldcloud/core/comparison.py) · [Plotting module](../manifoldcloud/core/plotting.py)

### The two limits in i

The mentor asked whether the faint limit should become 24.05, the value of Zhang et al. (2026), and then kept 24.1. The two sources print different numbers. The LSST DESC Science Requirements Document, version 1.0.2, gives i = 24.1 for its Year 1 gold sample in Appendices J1.1 and L1, one magnitude brighter than the median i-band depth of 25.13 after one year, and 24.05 appears nowhere in its text. Zhang et al. (2026) use 24.05 in Section 3.1.1 and Table 1. The project follows the document. [LSST DESC Science Requirements Document](https://arxiv.org/abs/1809.01669)

The mentor asked that the two limits be told apart everywhere. The acquisition limit, original i < 26.5, decides which rows the raw catalogues hold. The gold-sample limit, i < 24.1, defines the galaxies that are compared and selected. The settings, the reproduction guide and the notebooks now use these two names.

The Diffsky fetch read the gold-sample setting to count bright galaxies in the smallest haloes for its depth check. The reference shares of that check were measured at 24.1, so the fetch now has its own constant, `DEPTH_CUT = 24.1`. With a setting of 24.05, shell 442 would have given 60.92% against the reference of 63.0% with a tolerance of 2.0 points, and a fresh fetch would have failed validation. [Diffsky fetch](../manifoldcloud/acquisition/fetch_diffsky.py)

### The size cut returns to 0.1

The mentor proposed changing `selection.resolution_min` from 0.5 to 0.1 and asked for a recommendation. The measurements below led to 0.1, which the mentor adopted. Each column is Flagship 2, then Diffsky.

| Limit on η | Sample rows | Effective density per arcmin² | Removed by this cut acting last | Mean KS distance between the samples |
|---:|---:|---:|---:|---:|
| 0.1 | 1,710,751; 1,585,555 | 11.041; 10.076 | 52,470; 847 | 0.102 |
| 0.2 | 1,631,111; 1,574,322 | 10.565; 10.015 | 132,110; 12,080 | 0.101 |
| 0.5 | 1,405,961; 1,457,760 | 9.200; 9.352 | 357,260; 128,642 | 0.106 |

- The limit of 0.1 is the criterion of Zhang et al. (2026), so the three lensing cuts now match that paper.
- The Rubin Year 1 target is 10 effective galaxies per square arcminute. Diffsky, the reference catalogue, is within 1% of it at 0.1.
- The shear-noise cut already selects on size. At η = 0.1 it requires a signal-to-noise ratio above 34.
- A limit of 0.5 selects on the bulge fraction, which the mentor regards as strongly model-dependent. The galaxies with η between 0.1 and 0.5 that pass the other cuts have median bulge fractions of 0.08 and 0.12. The galaxies kept at 0.5 have 0.28 and 0.71.
- The mean distance is taken over the nine compared quantities. The size distance alone is 0.055 at 0.1 and 0.075 at 0.5.

Two points qualify the choice. At 0.1, 4.7% of the Flagship 2 sample and 0.7% of the Diffsky sample have η below 0.2, the lower end of the range over which Chang et al. (2013) fitted the shear-noise formula. The shear catalogues of HSC and DES use limits of about 0.43 and 0.5 in these units.

### The name of the first stage

The mentor found “noiseless” awkward and suggested “original”. The stage before the noise is now the original stage, and its magnitudes are the original magnitudes. The change reaches the stage key, the summary keys under `comparison.original`, the three figure files `original_numbers.pdf`, `original_corner.pdf` and `original_structure.pdf`, the titles, the notebook text and the guides. The acquisition messages name the acquisition limit. The word “window” remains in the text of the harmonisation, noise and selection notebooks and waits for the review of each notebook.

### The symbols of the lensing quantities

The mentor asked for the symbols of Zhang et al. (2026), which were confirmed in Section 3.1.1 and in the shear-noise equation of Section 4 of that paper.

| Quantity | Symbol | Stored column | Earlier notation |
|---|---|---|---|
| Signal-to-noise ratio of the combined r and i photometry | μ | `snr` | ν |
| Squared ratio of galaxy size to point-spread function size | η | `resolution` | R |
| Shear noise | σ_γ | `shape_noise` | σ_m |
| Intrinsic shape noise | σ_ε | none | σ_SN |
| Coefficients of the shear-noise formula | a, b, c | none | A, B, C |

The axis labels come from `LABELS`. The stored columns and the setting names are unchanged, so code that reads them still works.

### Figure format

The mentor asked that the plotting format of the dataset notebook be carried to the catalogue notebooks. All 27 figures of the five notebooks were drawn on the full catalogues and looked at.

- **Width.** Five figures were 16.8 or 21 inches wide. A notebook shrinks them to the width of a cell, so their text read at two thirds and at half the size of the dataset notebook's. No figure but the corner is now wider than the 11.2 inches of two standard panels. `figure_size()` gives a grid of three or more columns that width and keeps the shape of its panels. A change or share-kept figure wraps into rows of three panels. `change_size()` and its two settings were removed.
- **Stage colours.** The original, observed and sample stages are drawn in `darkblue`, `olive` and `darkred`, in pipeline order. The distance bars compare the catalogues, so they need neither catalogue colour. A first proposal of light grey, dark grey and black was set aside as confusing. The mentor then chose `darkmagenta` for the observed stage and replaced it after seeing the figure, because a mixture of the two end colours looked odd between them. Olive is yellow at half brightness. It stays clear of darkorange for colour-blind readers and has a contrast of 4.2 on white, enough for a thin outline. Gold has a contrast of 1.4 and is too pale, and yellows of middle lightness are too close to darkorange.
- **Labels of the bar charts.** The chart of the distances at the three stages and the chart of the galaxies left after each cut carry one label for each group of bars. The labels were turned and ended at their ticks, so each one sat to the left of its bars. The mentor asked that each label be centred on what it names. The labels are now level and centred under their groups, and the size label of the distance chart takes two lines to fit.
- **Titles.** A hand-drawn figure of galaxies now has a title that says which galaxies it draws: the stage with its cuts, the redshift interval, or “Lensing sample”.
- **Labels and ranges.** Hand-drawn figures take their labels from `LABELS`. The histogram of the disc, bulge and combined sizes uses the size range of the standard figures and prints the share of each distribution outside it, at most 3.2%.
- **Shear-noise boundary.** The map of mean shear noise drew the limit as a contour of the binned means. The contour was broken because its label was placed before the axes became logarithmic, and it stopped where the data stop. The mentor asked for the boundary from the formula across the whole range. The line is μ = (a/σ_ε)[1 + (b/η)^c] and is exact for a galaxy equally bright in r and i. In the observed window no galaxy to the right of the line fails the cut. To its left, 57,293 Flagship 2 and 43,280 Diffsky galaxies pass, 2.06% and 1.94% of the rows.
- **Point-source reference.** The reference curve in the six error panels came from a random draw and was jagged. It is now the model's expected error at each magnitude, limited to the error at the one-sigma limit, 0.7526 mag. Each panel ends one magnitude beyond the one-sigma limit of a point source.
- **Notebook files.** The notebooks are saved with sorted keys, the form the mentor's editor writes, so that saving a notebook without running it changes nothing.

### Measured comparisons at the new limit

Both catalogues were rebuilt at η > 0.1 and validated. Each stage uses 16 < i < 24.1 and 0 < z_true < 3.

| Stage | Catalogue | Rows | Per arcmin² | Mean z_true |
|---|---|---:|---:|---:|
| Original | Flagship 2 | 2,735,936 | 22.107030 | 0.761520 |
| Original | Diffsky | 2,207,558 | 17.837607 | 0.900909 |
| Observed | Flagship 2 | 2,780,383 | 22.466173 | 0.767589 |
| Observed | Diffsky | 2,234,624 | 18.056307 | 0.908303 |
| Sample | Flagship 2 | 1,710,751 | 13.823285 | 0.675660 |
| Sample | Diffsky | 1,585,555 | 12.811671 | 0.861761 |

| Cut, applied in order | Flagship 2 | Diffsky |
|---|---:|---:|
| 16 < observed i < 24.1 | 2,780,383 | 2,256,302 |
| 0 < z_true < 3 | 2,780,383 | 2,234,624 |
| μ > 10 | 2,486,690 | 2,025,588 |
| η > 0.1 | 2,325,688 | 2,022,020 |
| σ_γ < 0.26 | 1,710,751 | 1,585,555 |

The original and observed distances are unchanged. Only the sample column differs from the entry above.

| Quantity | Original KS distance | Observed KS distance | Sample KS distance |
|---|---:|---:|---:|
| z_true | 0.117349 | 0.116607 | 0.153889 |
| i | 0.022406 | 0.021251 | 0.079018 |
| u − g | 0.129984 | 0.081240 | 0.124302 |
| g − r | 0.169035 | 0.149458 | 0.215033 |
| r − i | 0.097808 | 0.084842 | 0.112419 |
| i − z | 0.115433 | 0.048085 | 0.056336 |
| z − y | 0.147839 | 0.038335 | 0.057844 |
| log₁₀(a/arcsec) | 0.100430 | 0.099021 | 0.055375 |
| b/a | 0.064455 | 0.065408 | 0.061791 |

| Sample | Effective per arcmin² | Weighted mean z_true | Weighted median z_true |
|---|---:|---:|---:|
| Flagship 2 | 11.041021 | 0.645712 | 0.580893 |
| Diffsky | 10.076182 | 0.824949 | 0.723422 |
| Rubin Year 1 reference | 10 | 0.757024 | 0.650775 |

Diffsky without synthetic galaxies has 1,249,793 rows, 10.098632 galaxies and 8.075707 effective galaxies per square arcminute. Its mean redshift is 0.964775 and its median is 0.865932. Synthetic galaxies are 21.18% of the Diffsky sample.

### Checks

The full test suite passed 155 cases with two deselected. Three cases are new and cover the symbols in the labels, the wrapping of change figures and the stage colours. Two fixtures no longer depend on the default size limit. Ruff reported no finding and the style report kept its 53 long code lines.

The rebuild was first made in a scratch folder that links the raw catalogues, and then in `outputs/` once the change had reached the main folder. The two builds gave byte-identical files. Of the 81 stored columns, 79 have the byte digests of the previous build, and the two `sample` arrays are the only ones that differ. Validation passed both times, including the Diffsky depth check with shares of 63.3134%, 1.3783% and 0.0000%.

| Catalogue | Stored rows | Sample rows | File size (bytes) | SHA-256 |
|---|---:|---:|---:|---|
| Flagship 2 | 15,393,044 | 1,710,751 | 1,567,729,431 | `9ab2edcead0dd7d5e52d2a9e228abd48c692341eacef278924a946b8892527b0` |
| Diffsky | 8,754,707 | 1,585,555 | 912,379,205 | `97733a46f7dd5ba0d0a859db6acee242563b9267c7acdd18fd0820aa835102c4` |

All five notebooks ran to the end on the rebuilt catalogues, and every figure was looked at. Six sentences that read the figures were rewritten for the new limit. Their run times were not measured again. The Mac was using 7 of its 8 GB of swap space during the runs, and the unchanged dataset notebook took 21.7 s against 11.6 s earlier in the day. The notebooks do the same work as before, apart from one cell in the selection notebook that counts the galaxies on each side of the boundary. Run from the main folder on the production files in the same state, they took 22.88, 30.38, 102.13, 49.64 and 44.71 s and printed the same 1,126 lines as the scratch runs.

The cSpell and markdownlint checks need Node.js, so they remain for the editor. Three colour names were added to `cspell.json`.

## 2026-12-05 Diffsky DP2 and a common footprint

The mentor decided that Flagship 2 stays the application sample and that Diffsky stays the reference sample in its latest build, `lsst_dp2_10_22_2026`. Both catalogues now cover the same box of sky. This entry replaces the build, the patch, the area, the Flagship 2 box and every measured number in the entries above. The settings for the cuts, the noise and the selection are unchanged. [Default settings](../config/default.toml) · [Diffsky reader](../manifoldcloud/acquisition/diffsky.py) · [Diffsky fetch](../manifoldcloud/acquisition/fetch_diffsky.py)

### The decision

A pilot on 4 December compared three mocks with two benchmarks, COSMOS2020 and pop-cosmos, in the Rubin bands at 21 < i < 24.1. The measures and the rule were fixed before the run. The primary measure is the difference in the median colours at given redshift, in magnitudes.

| Pair | COSMOS2020 | pop-cosmos | Outcome by the rule |
|---|---|---|---|
| Flagship 2 and the September Diffsky build | Flagship 2 is closer | Flagship 2 is closer | Flagship 2 is closer |
| Flagship 2 and Diffsky DP2 | No clear difference | No clear difference, not stable | No clear difference |
| Diffsky DP2 and the September build | No clear difference | No clear difference | No clear difference |

In the primary measure Flagship 2 and DP2 lie 0.0816 and 0.0879 from COSMOS2020 and 0.0872 and 0.0981 from pop-cosmos. For COSMOS2020 the uncertainty from the handling of the bands is 0.0136, more than the difference itself. Most of it comes from the choice between the two u filters of COSMOS2020. The pilot therefore gives no reason to change the roles. It does not show that Flagship 2 is closer to the benchmarks than DP2.

The mentor kept Flagship 2 as the application sample because it was built for Euclid. A transfer from Diffsky to Flagship 2 that works would support the same transfer from Flagship 2 to Euclid data. In the primary measure DP2 lies 0.118 from Flagship 2, farther than Flagship 2 lies from either benchmark. The pilot measured the Rubin bands only and says nothing about the Euclid bands. The plan and the report of the pilot are kept outside the repository.

### The new build

The build is read from its author's folder on the NERSC portal, which needs no account. It is a working folder and has not been announced as a release, so its files can change. The checks of the fetch would report a change.

| Item | September build | DP2 |
|---|---|---|
| Name | `c260710_09_02_2026` | `lsst_dp2_10_22_2026` |
| Patch | 843 of 1,200 | 14 of 1,280 |
| Area of a patch | 34.3774 deg² | 32.2289 deg² |
| Source files of a shell | One, with two groups | Two, one for resolved haloes and one for synthetic haloes |
| Compression | Blosc2 | None |
| Magnitudes | Columns of the group | The group `unlensed_magnitudes` |
| Positions | `ra`, `dec` | `ra_nfw`, `dec_nfw` |
| Source size of the patch | 116,531,444,695 bytes in 67 files | 109,599,166,088 bytes in 134 files |

The reader translates the names, so the stored shells keep the column names of the settings. It sets `is_synthetic` from the file a row came from and checks the version label of each file before it reads a column. The verification also checks that every row carries the number of the patch. The reader for the September layout is removed. The package no longer imports `hdf5plugin`, which stays in the environment recipe for now.

The source row counts of the four reference shells, the bright count of step 300, the source size and the three depth references of the validation were measured on patch 14. The depth references give, for each of three shells, the magnitude bin where the counts peak and the share of the galaxies in the smallest haloes that are brighter than the gold-sample limit. They are 22.5 to 23.0 and 71.2% for step 442, 24.5 to 25.0 and 2.9% for step 392, and 26.5 to 27.0 and 0.1% for step 300. [Catalogue validation](../manifoldcloud/catalogue/validate.py)

The halo masses of the stored rows agree with the description in the reproduction guide. The synthetic galaxies lie between 10^10.5 and 10^11.5 solar masses and are all centrals, and every stored `p_merge` is zero.

### The common footprint

Patch 14 covers right ascension 180° to 210° and declination 75.6385° to 80.9313°. It lies inside the Flagship 2 octant, so the Flagship 2 box is now the same piece of sky. Before, the box was the September patch reflected in declination, with the same area and another place. The Flagship 2 raw files are stored under `patch_14`. [Flagship fetch](../manifoldcloud/acquisition/fetch_flagship.py)

### Acquisition

The Diffsky rows were read on 4 December by a pilot tool that took three shells at a time. It needed 71 minutes and transferred 13.7 GB. On 5 December the package reader read steps 487, 442 and 475 from the server and gave the same files, byte for byte. The 67 shells, the curves and the manifest were then copied into the production folder, where the verification passed with 9,906,507 rows and 159,195 galaxies per deg² at i < 25.3. A run of all 67 shells with the package, which reads one shell at a time, has not been timed.

The mentor ran the two Flagship 2 queries on 5 December. The count query, number 28315, gave the row below. The data query and its download of 1,441,309,826 bytes took about twelve minutes, and the verification passed.

| Count | All rows | `kind` 0 or 1 |
|---|---:|---:|
| In the box | 29,818,857 | 29,818,857 |
| i < 26.5 | 14,324,734 | 14,324,734 |
| i < 25.5 | 7,159,918 | 7,159,918 |
| i < 25.3 | 6,199,161 | 6,199,161 |
| i < 24.5 | 3,419,208 | 3,419,208 |
| i < 24.1 | 2,513,218 | 2,513,218 |

The density at i < 25.3 is 192,348 per deg², 0.2% below the reference of 192,700. The 1% samples hold 142,502 Flagship 2 rows and 99,005 Diffsky rows.

### Composition

| Rows | Catalogue | Centrals | Satellites | Synthetic |
|---|---|---:|---:|---:|
| All | Flagship 2 | 9,284,477 | 5,040,257 (35.19%) | 0 |
| All | Diffsky | 9,268,719 | 637,788 (6.44%) | 6,088,243 (61.46%) |
| Original | Flagship 2 | 1,633,594 | 879,177 (34.99%) | 0 |
| Original | Diffsky | 2,075,378 | 236,366 (10.22%) | 975,767 (42.21%) |
| Observed | Flagship 2 | 1,660,227 | 893,369 (34.98%) | 0 |
| Observed | Diffsky | 2,103,312 | 238,659 (10.19%) | 991,084 (42.32%) |
| Sample | Flagship 2 | 1,019,516 | 550,341 (35.06%) | 0 |
| Sample | Diffsky | 1,525,644 | 178,192 (10.46%) | 657,665 (38.60%) |

### Measured comparisons on the new catalogues

Each stage uses 16 < i < 24.1 and 0 < z_true < 3, and each catalogue covers 32.2289 deg².

| Stage | Catalogue | Rows | Per arcmin² | Mean z_true |
|---|---|---:|---:|---:|
| Original | Flagship 2 | 2,512,771 | 21.657331 | 0.767905 |
| Original | Diffsky | 2,311,744 | 19.924698 | 0.835193 |
| Observed | Flagship 2 | 2,553,596 | 22.009197 | 0.773939 |
| Observed | Diffsky | 2,341,971 | 20.185222 | 0.843253 |
| Sample | Flagship 2 | 1,569,857 | 13.530446 | 0.680801 |
| Sample | Diffsky | 1,703,836 | 14.685198 | 0.790214 |

| Cut, applied in order | Flagship 2 | Diffsky |
|---|---:|---:|
| 16 < observed i < 24.1 | 2,553,596 | 2,351,031 |
| 0 < z_true < 3 | 2,553,596 | 2,341,971 |
| μ > 10 | 2,284,764 | 2,147,079 |
| η > 0.1 | 2,136,809 | 2,143,017 |
| σ_γ < 0.26 | 1,569,857 | 1,703,836 |

Acting after the other cuts, the limit on η removes 48,231 Flagship 2 and 1,056 Diffsky galaxies. In the samples, 4.7% of the Flagship 2 galaxies and 0.7% of the Diffsky galaxies have η below 0.2.

| Quantity | Original KS distance | Observed KS distance | Sample KS distance |
|---|---:|---:|---:|
| z_true | 0.090385 | 0.090635 | 0.127185 |
| i | 0.028605 | 0.029466 | 0.050429 |
| u − g | 0.114152 | 0.050031 | 0.035410 |
| g − r | 0.088097 | 0.076491 | 0.117279 |
| r − i | 0.097539 | 0.087839 | 0.104385 |
| i − z | 0.085966 | 0.043924 | 0.045621 |
| z − y | 0.122036 | 0.041090 | 0.058981 |
| log₁₀(a/arcsec) | 0.111408 | 0.109809 | 0.068005 |
| b/a | 0.068446 | 0.069133 | 0.066018 |

| Sample | Effective per arcmin² | Weighted mean z_true | Weighted median z_true |
|---|---:|---:|---:|
| Flagship 2 | 10.799272 | 0.650416 | 0.578958 |
| Diffsky | 11.686357 | 0.755760 | 0.687284 |
| Rubin Year 1 reference | 10 | 0.757024 | 0.650775 |

| Limit on η | Sample rows, Flagship 2; Diffsky | Effective per arcmin² | Mean z_true |
|---|---:|---:|---:|
| 0.1 | 1,569,857; 1,703,836 | 10.799; 11.686 | 0.6808; 0.7902 |
| 0.5 | 1,289,748; 1,568,973 | 8.997; 10.868 | 0.6717; 0.7882 |
| 1.0 | 1,037,831; 1,296,510 | 7.337; 9.137 | 0.6595; 0.7815 |

Diffsky without synthetic galaxies has 1,046,171 rows, 9.016847 galaxies and 7.348146 effective galaxies per square arcminute. Its mean redshift is 0.894750 and its median is 0.835559. Synthetic galaxies are 38.60% of the Diffsky sample.

The entry of 3 December used the September build and the old Flagship 2 box. Against it, the two catalogues are closer at every stage in z_true, u − g, g − r and i − z. The sample distance in g − r falls from 0.215 to 0.117 and that in z_true from 0.154 to 0.127. The distances in r − i and z − y are lower at the original stage and within 0.01 of the earlier values after noise. The distances in size and axis ratio are higher by up to 0.013, and that in i is higher by 0.006 and 0.008 at the first two stages and lower by 0.029 in the sample. The Diffsky sample is now the larger one, and its weighted mean redshift is within 0.002 of that of the Rubin Year 1 reference.

### Sentences of the notebooks that were rewritten

All five notebooks ran to the end on the new catalogues, and every figure was looked at. The sentences below read the old catalogues. They were reported to the mentor, who asked the same afternoon for them to be rewritten. The table gives the old wording and what the new catalogues show, which is what the notebooks now say.

| Notebook | Sentence | What the new catalogues give |
|---|---|---|
| Dataset | "The largest distances are for g − r and z − y." | z − y (0.122) and u − g (0.114); g − r is 0.088 |
| Noise | "The distance falls for every quantity here. The largest drops are in z − y and i − z." | It falls for the five colours and rises by less than 0.001 for z_true and i. The largest drops are in z − y and u − g |
| Selection | "Flagship 2 has the larger count at every step." | Diffsky is larger after the cut on η and after the cut on σ_γ |
| Selection | The cut on the shear noise "brings the two counts closer together." | The counts differ by 6,208 before that cut and by 133,979 after it |
| Selection | "The redshift curves peak in the same bin, and the Flagship 2 peak is higher." | Flagship 2 peaks at 0.55 to 0.60 with 16.53, Diffsky at 0.45 to 0.50 with 16.61 |
| Selection | "The distance grows for redshift, i magnitude and all five colours, with the largest increases in g − r and i magnitude." | The distance in u − g falls. The largest increases are in g − r and z_true |
| Validation | "The sample's g − r bar is the tallest." | The sample's z_true bar is the tallest |
| Validation | Noise: "the largest decreases in z − y and i − z." Lensing cuts: "They also increase all five colour distances." | The largest decreases are in z − y and u − g. The cuts lower the distance in u − g |
| Validation | "The effective count of the Diffsky sample is very close to the reference, and that of the Flagship 2 sample is about a tenth higher." | Flagship 2 is 8% above the reference and Diffsky 17% above |

In the chart of the distances at the three stages, the legend lay over the sample bar of z_true, which has become the tallest bar. The chart is drawn by `plot_mismatch` of the shared comparison module, for the validation notebook and for `mismatch.pdf`. At the mentor's word the legend now sits in one row above the panel, where no bar can reach it, and its test checks that. [Shared comparison module](../manifoldcloud/core/comparison.py)

### Checks

The full test suite passed 172 cases with two deselected. Seventeen cases are new and cover the layout of the new build. Ruff reported no finding.

The build took 79.75 seconds and the validation 49.73 seconds. The three depth shells passed with shares of 71.1910%, 2.8512% and 0.0749%, and the six transmission curves equal those of `lsst2023`. Validation wrote its ten figures.

| Catalogue | Stored rows | Sample rows | File size (bytes) | SHA-256 |
|---|---:|---:|---:|---|
| Flagship 2 | 14,324,734 | 1,569,857 | 1,461,953,873 | `160af9bfe410840afca5d6827d17caca3d179efaae903235e5b94f6e9e38c29a` |
| Diffsky | 9,906,507 | 1,703,836 | 1,039,139,017 | `cd3a4360022ee835987267f977d25444c1096affadfbf63489d60929c5137e89` |

Run one after another from the main folder, the notebooks took 10.77, 14.20, 46.19, 23.03 and 21.06 s. The table of the notebook guide holds these times. The first cell of each notebook still gives the earlier time in whole seconds, which differs by at most three seconds.

### Left open

- The mentor has not yet decided whether the author's folder is an acceptable source for the student's project, or whether to ask the author or DESC first.
- The lesson files for 5 and 12 December quote numbers of the September catalogues.
- Nothing is pushed. A student who syncs must fetch both catalogues again.
- The package fetch of the new build reads one shell at a time. Reading three at a time is a possible addition.
- `hdf5plugin` is still in the environment recipe and its check.
- The raw files of the September build and of the old Flagship 2 box stay in place until the mentor asks for their removal.

## 2026-12-05 Production run of the acquisition

On 5 December 2026 the mentor asked for the production to be finalised: the pilot stage is over, the stored Diffsky rows should come from the package's own command, and the pilot material and the September catalogues can go. No setting changed, and no measured number of the entry of 5 December changed. [Diffsky fetch](../manifoldcloud/acquisition/fetch_diffsky.py) · [Environment recipe](../environment.yml) · [Environment check](../scripts/check_environment.py)

### Three shells at a time

The fetch reads the shells of the server three at a time, each in a process of its own, as the pilot tool of 4 December did. A local folder is still read one shell at a time. A shell that fails after its three attempts no longer ends the run: the other shells are read, the run names the failed steps, and the same command reads them again. A worker reports its error as text, because some errors of the HTTP client cannot pass from one process to another. On 5 December 2026 the new code read eight shells from the server in 68 seconds, and they were the stored files, byte for byte.

### The Blosc2 plug-in

The September build stored its columns with the Blosc2 filter of `hdf5plugin`. The present build has no compression. The plug-in left the environment recipe, the package's dependencies, the versions recorded in the manifests and the environment check, which now round-trips an uncompressed HDF5 file.

### The production fetch

On 5 December 2026 the command `python scripts/acquisition/fetch_diffsky.py --fetch` read all 67 shells and the transmission curves into an empty folder. It took 78 minutes and transferred 13.6 GB in 76,361 range requests. The verification passed with 9,906,507 rows and 159,195 galaxies per deg² at i < 25.3. All 68 files have the SHA-256 of the files that the pilot tool stored on 4 December. The new folder replaced the old one under `outputs/data/raw/diffsky/lsst_dp2_10_22_2026/`, so every entry of its manifest records the package's command.

### The products

The samples, the combined catalogues and the validation were made again from the new folder. Each file has the SHA-256 that it had on 5 December.

| File | SHA-256 |
|---|---|
| `flagship_sample.parquet` | `89c80337233e170cef4a2513d93656ec64c0e2df89e8535dd4edf968fa32778d` |
| `diffsky_sample.parquet` | `a759c9593426cfafb92c76909a3dbba66d2be70d0199f83d0257c136e6101318` |
| `flagship.hdf5` | `160af9bfe410840afca5d6827d17caca3d179efaae903235e5b94f6e9e38c29a` |
| `diffsky.hdf5` | `cd3a4360022ee835987267f977d25444c1096affadfbf63489d60929c5137e89` |
| `data_validation_summary.json` | `4ed774dda102fdf0a243bf46aafbbf994f866f3860faf8103eddeca6210377be` |

The ten validation figures are unchanged as well, byte for byte. All five notebooks ran to the end, and their printed text and figures are those of 5 December.

### Checks

The full test suite passed 177 cases with two deselected. Five cases are new: two start worker processes on local files, one checks the text of a worker's error, and two check that the fetch gives the server three workers and a local folder one and names the failed shells. Ruff reported no finding and the style report counted 62 long code lines.

### Removed

At the mentor's word the following went to the Trash.

- The raw files of the September build, `outputs/data/raw/diffsky/c260710_09_02_2026/`, and of the old Flagship 2 box, `outputs/data/raw/flagship2/mirror_843/`.
- The data folders of the two pilots of 4 December. Their figures, tables and logs stay beside the reports that point to them.
- The six pilot scripts.
- The folder that the production fetch replaced, and the copy of the products made before they were built again.

### Left open

- The mentor has not yet decided whether the author's folder is an acceptable source for the student's project, or whether to ask the author or DESC first.
- Nothing is pushed. A student who syncs must fetch both catalogues again.
- The lesson files for 12 December quote numbers of the September catalogues.
- `hdf5plugin` is still installed in the mentor's environment. `conda env update -n ManifoldConda -f environment.yml --prune` removes it.
- 897 Diffsky rows, 420 of them in the lensing sample, lie up to 6.5 arcmin outside the box of the settings. The guides do not say so.

## 2026-12-06 Main branch, environment and consistency checks

On 6 December 2026 the mentor asked for a review of the whole project against the present strategy: Flagship 2 as the application catalogue, Diffsky `lsst_dp2_10_22_2026` as the reference catalogue, and the common footprint of 32.2289 deg². Outside this log, no tracked file of the branch `comparison-plots` still named the September build, patch 843, the old area, the old box or the Globus address. Three things did not agree with the strategy: `main` still held the September settings, the mentor's environment held two packages that the recipe had dropped, and four places tied nothing to the settings. The mentor asked for the branch to be merged, for the environment to be updated in place and for the four places to be fixed. No setting changed, no row of either catalogue changed, and no measured number of the entries of 5 December changed. [Catalogue build](../manifoldcloud/catalogue/build.py) · [Flagship fetch](../manifoldcloud/acquisition/fetch_flagship.py) · [Diffsky fetch](../manifoldcloud/acquisition/fetch_diffsky.py) · [Reproduction guide](reproduce_data.md)

### The branch

`main` moved by fast-forward from `e9a22dd` to `ff82f61`, the tip of `comparison-plots`, and the project folder works on `main` from this entry on. The commits of this entry follow `ff82f61` on `main`.

### The environment

The mentor's environment was brought to the recipe in place, and no new environment was made. It was updated with `conda env update -n ManifoldConda -f environment.yml --prune`, the command of the README, which the mentor chose over removing the two packages by name. The change removed hdf5plugin 7.1.0, openjph 0.33.0, python-duckdb 2.0.1 and moved jupyterlab from 4.6.6 to 4.6.7, pandas from 3.1.1 to 3.1.2, pip from 26.2.2 to 26.3, qp-prob from 1.1.1 to 1.1.2. It replaced the build of scipy 1.18.1. The recipe did not change. `hdf5plugin` and `python-duckdb`, which the recipe had dropped, are no longer installed. The environment check and the full test suite passed afterwards.

### Stored files are checked against the settings

A combined catalogue and a sample keep their paths when the settings change, while the folders of the raw files are renamed. A copy that still held the combined files or the samples of the September build would have read them as the present ones, with the present area. The validation and the four catalogue notebooks now call `check_catalogue` before they read a combined file. The file must match the checksum in its manifest, its recorded sources must be the raw files that the settings name, and its recorded settings for the noise, the seed, the selection and the area must equal the present ones. `sample.py --verify` compares the recorded source of each sample with the present raw folders and needs no raw file for it. The check reads the manifest, so the HDF5 files did not change.

### The footprint is written once

The folder of the raw Flagship 2 files is named after `diffsky.patch`, and the sample README takes the build, the patch and the area from the settings. The Flagship 2 fetch, the build and the validation stop if the area of the box differs from `diffsky.area_deg2` by more than 0.001 deg². The bounds of the box give 32.228892 deg², against 32.2289 in the settings. The reference values of the Diffsky fetch and the depth references of the validation stay in the code as measurements of `lsst_dp2_10_22_2026`, patch 14, and a test fails if the default settings name another build or patch.

### The rows outside the box

The Flagship 2 query keeps a galaxy whose own position lies in the box. Diffsky stores a patch as a whole, and its stored positions place the satellites around their halo.

| Diffsky rows | Outside the box | Of |
|---|---:|---:|
| Stored | 897 | 9,906,507 |
| Original stage | 512 | 2,311,744 |
| Observed stage | 513 | 2,341,971 |
| Lensing sample | 420 | 1,703,836 |

Of the 897 rows, 686 are satellites and 211 are centrals. Half of them lie within 0.16 arcmin of the box and the farthest lies 6.45 arcmin from it. The catalogues keep these rows, and both keep the one area of the settings. `fetch_diffsky.py --verify` prints their number and does not judge it. In the combined Flagship 2 file, 21 rows lie up to 0.013 arcsec outside the box, within the rounding of the 32-bit positions that CosmoHub returns.

### The roles

The README, the reproduction guide and the settings now say that Diffsky is the reference catalogue and Flagship 2 the application catalogue. The README also tells the reference catalogue apart from the mentor's reference preparation and from the Rubin Year 1 reference. The notebooks do not state the roles.

### Checks

The full test suite passed 185 cases with two deselected. Eight cases are new: three for the check of stored files, four for the footprint and one for the tie between the reference values and the settings. Ruff reported no finding and the style report counted 61 long code lines.

In that environment and with the new code, the samples, the combined catalogues and the validation were made again, and each file has the SHA-256 that it had on 5 December.

| File | SHA-256 |
|---|---|
| `flagship_sample.parquet` | `89c80337233e170cef4a2513d93656ec64c0e2df89e8535dd4edf968fa32778d` |
| `diffsky_sample.parquet` | `a759c9593426cfafb92c76909a3dbba66d2be70d0199f83d0257c136e6101318` |
| `flagship.hdf5` | `160af9bfe410840afca5d6827d17caca3d179efaae903235e5b94f6e9e38c29a` |
| `diffsky.hdf5` | `cd3a4360022ee835987267f977d25444c1096affadfbf63489d60929c5137e89` |
| `data_validation_summary.json` | `4ed774dda102fdf0a243bf46aafbbf994f866f3860faf8103eddeca6210377be` |

The ten validation figures are unchanged as well, byte for byte. All five notebooks ran to the end, and their printed text and figures are those of 5 December.

### Left open

- The mentor has not yet decided whether the author's folder is an acceptable source for the student's project, or whether to ask the author or DESC first.
- A student who syncs with `main` must update the environment with `conda env update -n ManifoldConda -f environment.yml --prune` and fetch both catalogues again. The new checks name any sample or combined file that is left from the September catalogues.
- The lesson files for 12 December quote numbers of the September catalogues.
- Several packages of the recipe carry no version, among them `matplotlib`, `fsspec`, `aiohttp` and `requests`, so a later update of the environment can move them.
- Rows of the neighbouring Diffsky patches can lie inside the box. They are not in the files of patch 14 and have not been counted.
- The notebooks do not state the roles of the two catalogues.

## 2026-12-07 Patch 13 joins patch 14

On 6 December the mentor said, “Yes, add patch 13 first and validate gold sample selection on both patch 13 & 14”. Patch 13 covers 32.2289 deg² from right ascension 150° to 180° and declination 75.6385° to 80.9313°. Together with patch 14 it gives both catalogues a footprint of 64.4578 deg², from right ascension 150° to 210°. [Default settings](../config/default.toml) · [Reproduction guide](reproduce_data.md)

### Measurements before the fetch

The inspected rows carried `lc_patch` 13 and ranged from right ascension 149.59° to 180.32°. The server listed 134 Diffsky source files totalling 109,915,690,108 bytes for patch 13. The sampled low-redshift shells showed the following differences.

| Measure | Patch 14 | Patch 13 |
|---|---:|---:|
| Rows in the 21 shells below z = 0.66 | 1,726,938 | 1,717,172 |
| Rows with original 16 < i < 24.1 and z from 0 to 0.1 | 10,936 | 11,357 |
| Rows with original 16 < i < 24.1 and z from 0.1 to 0.2 | 55,796 | 57,174 |
| Rows with original 16 < i < 24.1 and z from 0.2 to 0.3 | 102,123 | 109,017 |
| Galaxies in resolved haloes at z < 0.3 | 38,249 | 46,588 |
| Rows inside the other patch's box, in shells below z = 0.5 | 36 | 52 |

Patch 13 had 22% more galaxies in resolved haloes at z < 0.3 in that comparison. On patch 14, the pre-fetch gold-sample calculation gave 307,185 Flagship 2 and 163,693 Diffsky galaxies below z = 0.3, with 77% of the Diffsky galaxies synthetic. The one-patch build reached 8.2 GB on the 16 GB test Mac. In the trial with doubled rows, the validation took 87 s against 51 s, and the noise, selection and validation notebooks took 94, 44 and 41 s against 46, 23 and 21 s.

### Acquisition

The mentor's Flagship 2 count query for patch 13 gave the same counts with or without the restriction to `kind` 0 or 1. Its density at original i < 25.3 was 190,442 galaxies per deg², 1.2% below the reference of 192,700 and within the 10% tolerance. The data query saved all 14,148,660 predicted rows and verification passed. The manifest intervals from SQL registration to result registration were 104.44 s for the count and 688.90 s for the fetch, after sign-in. [Flagship fetch](../manifoldcloud/acquisition/fetch_flagship.py)

| Flagship 2 patch 13 count | Rows |
|---|---:|
| All rows | 29,407,328 |
| i < 26.5 | 14,148,660 |
| i < 25.5 | 7,084,604 |
| i < 25.3 | 6,137,732 |
| i < 24.5 | 3,400,013 |
| i < 24.1 | 2,508,275 |

Diffsky patch 13 verified all 67 shells and the transmission curves. The stored shells contain 10,011,313 galaxies, of which 915 lie outside the box of their patch, and give 161,752 galaxies per deg² at original i < 25.3. The four reference shells matched, including the 130,533 bright, unmerged rows before the acquisition cut in step 300. The fetch transferred 13,693,589,928 payload bytes in 4,713.57 s. Acquisition status then confirmed that both patches of both catalogues were complete. [Diffsky fetch](../manifoldcloud/acquisition/fetch_diffsky.py)

### Layout and build

The settings list patches 14 and 13 in order and give each its own Flagship 2 box and seeds. Each catalogue stores its raw files and their manifests in a separate folder for each patch. The fetch commands accept `--patch`, while status and sampling cover all configured patches. The build harmonises, observes and selects one patch at a time, appends it before reading the next, writes a 16-bit `patch` column after `id` and numbers `id` across each combined catalogue. The HDF5 attributes give patch statistics over 32.2289 deg² per patch and combined statistics over 64.4578 deg². [Combined catalogue build](../manifoldcloud/catalogue/build.py)

```text
Flagship 2
  patch 14: 14,324,734 rows, 1,569,857 sample rows
  patch 13: 14,148,660 rows, 1,573,981 sample rows
Diffsky
  patch 14: 9,906,507 rows, 1,703,836 sample rows
  patch 13: 10,011,313 rows, 1,744,294 sample rows
```

The combined build took 172.01 s and peaked at 9,298,043,568 bytes. The two files hold 28,473,394 Flagship 2 and 19,917,820 Diffsky rows.

### Rows outside the footprint

The independent count on the combined files found 897 Diffsky rows outside the box of patch 14 and 915 outside the box of patch 13, the same counts as raw verification. It found 1,487 Diffsky rows outside the union of the boxes, or 0.007% of the stored rows. Of those, 1,099 are satellites and 388 are centrals, with 100 synthetic rows. Half lie within 0.15 arcmin of the footprint and the farthest is 5.75 arcmin away. In Flagship 2, 38 rows lie up to 0.013 arcsec outside the footprint, within the rounding of the 32-bit coordinates.

| Diffsky rows | Outside the footprint | Of |
|---|---:|---:|
| Stored | 1,487 | 19,917,820 |
| Original stage | 850 | 4,680,880 |
| Observed stage | 845 | 4,740,698 |
| Lensing sample | 681 | 3,448,130 |

### Checks

The raw sample verification passed for 283,817 Flagship 2 rows and 199,087 Diffsky rows. The independent catalogue check matched every earlier value in all 41 Flagship 2 and 40 Diffsky columns, the flag `sample` included, and matched patch 14's five cumulative counts and both densities exactly. It found patch 14 followed by patch 13 in both files and finite shear noise on every row. The validation passed all six depth checks and produced the summary and ten figures. All five notebooks ran to the end with zero errors, and each patch's i-band noise replay matched its stored measurements.

### Left open

- The catalogue stage is compared in the entry on the gold sample.
- The halo-mass floor of Diffsky sets the low-redshift ratio between the two catalogues.

## 2026-12-07 The gold sample replaces the lensing sample

On 6 December 2026 the mentor asked for the staging of the SOM workflow of Zhang et al. (2026): a gold sample with simple cuts on the signal-to-noise ratio and the size ratio, photometric redshift point estimates on the gold sample, and the shear-noise cut only later, when the lens and source samples are defined. Until then the catalogue stage flagged the weak-lensing shear sample directly. The change was made after patch 13 had joined patch 14 and was validated on both patches. The harmonisation, the noise and the three lensing quantities did not change. [Default settings](../config/default.toml) · [Selection](../manifoldcloud/catalogue/selection.py) · [Catalogue validation](../manifoldcloud/catalogue/validate.py)

### The definition

A galaxy belongs to the gold sample if 16 < observed i < 24.1, 0 < z_true < 3, μ > 10 and η > 0.1, each as a strict inequality. No cut on the shear noise σ_γ belongs to it. The column `gold` replaces the column `sample`, and `shape_noise` still holds σ_γ for every row. The limit σ_γ < σ_ε = 0.26 moved from `[selection]` to the new table `[source]` of the settings. The thresholds on μ and η and the bright limit are those of the mentor's `OBSERVE.py`. That script uses a faint limit of 24.05, and this project keeps 24.1, the decision of 3 December.

### The point-spread function behind η

η assumes a circular Gaussian point-spread function with a full width at half maximum of 1.02 arcsec in r and 0.99 arcsec in i, the seeing of the `photerr` model that also draws the photometric errors. Its second-moment radius is the width divided by 2√(ln 2). The two bands are combined with the inverse variances of the flux errors. `OBSERVE.py` uses 0.83 and 0.80 arcsec. On patch 14 those widths would make η larger by a factor of 1.515 and the gold samples larger by 55,034 Flagship 2 and 3,208 Diffsky galaxies.

### What comes later

The gold sample is the input of the photometric redshift point estimates and of the redshift calibration. In the mentor's `TARGET.py` the source sample is 0.05 ≤ z_phot < 2.95 with σ_γ < 0.26, and the lens sample is 0.2 ≤ z_phot < 1.2 with i < 4 z_phot + 18. Neither is built yet.

### Measured on both patches

Flagship 2 holds 28,473,394 rows and Diffsky 19,917,820, over 64.4578 deg².

| Cut, applied in order | Flagship 2 | Diffsky |
|---|---:|---:|
| 16 < observed i < 24.1 | 5,101,472 | 4,759,131 |
| 0 < z_true < 3 | 5,101,472 | 4,740,698 |
| μ > 10 | 4,566,197 | 4,342,977 |
| η > 0.1: the gold sample | 4,271,262 | 4,334,772 |

| Gold sample | Flagship 2 | Diffsky |
|---|---:|---:|
| Per arcmin² | 18.406797 | 18.680491 |
| Mean z_true | 0.745411 | 0.827437 |
| Median z_true | 0.661010 | 0.771656 |
| At z_true < 0.3 | 619,576 | 336,129 |
| Centrals | 2,772,539 | 3,890,549 |
| Satellites | 1,498,723 (35.09%) | 444,223 (10.25%) |
| Synthetic | 0 (0.00%) | 1,841,446 (42.48%) |
| With σ_γ < 0.26 | 3,143,838 | 3,448,130 |
| Effective per arcmin² of those | 10.826829 | 11.823276 |

| Catalogue | Patch | Rows | Gold rows | Gold per arcmin² | Mean z_true | Gold at z_true < 0.3 |
|---|---:|---:|---:|---:|---:|---:|
| Flagship 2 | 14 | 14,324,734 | 2,136,809 | 18.416950 | 0.748722 | 307,185 |
| Flagship 2 | 13 | 14,148,660 | 2,134,453 | 18.396644 | 0.742096 | 312,391 |
| Diffsky | 14 | 9,906,507 | 2,143,017 | 18.470457 | 0.826485 | 163,693 |
| Diffsky | 13 | 10,011,313 | 2,191,755 | 18.890525 | 0.828369 | 172,436 |

| Quantity | Original KS distance | Observed KS distance | Gold KS distance |
|---|---:|---:|---:|
| z_true | 0.096241 | 0.096267 | 0.107226 |
| i | 0.026253 | 0.027376 | 0.018048 |
| u − g | 0.113477 | 0.047868 | 0.045529 |
| g − r | 0.087508 | 0.076580 | 0.097274 |
| r − i | 0.097149 | 0.087455 | 0.096971 |
| i − z | 0.091913 | 0.040820 | 0.048851 |
| z − y | 0.122161 | 0.040872 | 0.048820 |
| log₁₀(a/arcsec) | 0.111148 | 0.109598 | 0.076021 |
| b/a | 0.068264 | 0.068935 | 0.065274 |

With a limit on η of 0.5 the gold samples hold 3,232,385 and 3,830,076 galaxies, and with 1.0 they hold 2,447,016 and 3,004,146. The Diffsky gold sample without synthetic galaxies holds 2,493,326 galaxies with a mean z_true of 0.9431.

### Checks

Every column of the files of Part K is unchanged, value for value, on both patches, and the gold galaxies with σ_γ < 0.26 are the earlier lensing sample, row for row. The comparisons of the original and the observed stage, the depth check, the filter curves and the comparison with Rubin Year 1 have the numbers they had before the change. An independent calculation of the gold sample from its definition, made without the package's selection, agrees with the stored flag, with the attributes and with every count, density, mean redshift and distance of the summary for each patch. For patch 14 it also gives the values measured on 6 December before patch 13 was added: 2,136,809 Flagship 2 and 2,143,017 Diffsky gold galaxies. The full test suite passed 218 cases with two deselected. `flagship.hdf5` has 2,903,866,770 bytes and the SHA-256 `4d29352e665dd201cc529aa5ecc391742e47f4e95842ad7e26088604dec375cb`, and `diffsky.hdf5` has 2,092,509,748 bytes and `354adebe85e7ac5bcc8265b860c1f2a12d25e85f523c9c52a6fb931f38c914bd`. The dataset, harmonisation and noise notebooks print and draw what they did before the change, and 60 sentences of the notebooks were rewritten.

### Left open

- The seeing behind η is that of the noise model. Whether to use the 0.83 and 0.80 arcsec of `OBSERVE.py` is the mentor's choice.
- The source and lens samples wait for the photometric redshifts.
- The Diffsky gold sample holds fewer galaxies at z_true < 0.3 than the Flagship 2 gold sample in each patch. The difference comes from the halo-mass floor of Diffsky.

## 2026-12-07 Three corrections after the code review of 7 December

A review of the whole project on 7 December 2026, made after patch 13 had joined patch 14, found three weaknesses outside the gold sample. The mentor asked for them to be corrected in the same part of the work. Each has a commit of its own, made before the gold sample was defined. [Catalogue build](../manifoldcloud/catalogue/build.py) · [Catalogue validation](../manifoldcloud/catalogue/validate.py) · [Flagship 2 fetch](../manifoldcloud/acquisition/fetch_flagship.py)

### The record of a combined catalogue

`check_catalogue` compared the noise model, the seeds, the selection and the area of a stored catalogue with the present settings. It accepted the stored file after a change of `flagship.h`, `diffsky.h0`, `diffsky.omega_m`, `cuts.preselection_i` or `flagship.table`, and after a Flagship 2 box was moved at the same area. The first three change stored masses and Diffsky sizes. The record of a catalogue now holds two further keys. `acquisition` holds the acquisition limit and, for Flagship 2, the table and the boxes. `conversion` holds `flagship.h` for Flagship 2 and `diffsky.h0` and `diffsky.omega_m` for Diffsky. The check names either key when it differs. On the catalogues of this entry each of the seven changes, made to a copy of the settings in memory, is refused. On the catalogues of the entry before, all seven were accepted.

### The output folder of the validation

`validate.py` wrote its summary and its figures to `outputs/` whatever the data root, so a trial run on another data root replaced the production files. It now takes `--outputs`. With a data root other than the one of the settings it stops unless that option names a folder. A run with `--outputs` on the production data root wrote a summary that is byte for byte the one under `outputs/`.

### The sign-in of the Flagship 2 fetch

`fetch_flagship.py` signed in again for each patch, so a run over both patches waited at a second prompt after the first download. It now signs in once, before the first patch that needs CosmoHub, and keeps that session for the others. The e-mail and the password are still discarded after the sign-in.

### Left open

- The record states the acquisition settings as they were at the build. The build does not compare the raw files with them. `fetch_flagship.py --verify` compares the stored Flagship 2 query with the settings. A Diffsky shell does not record the limit it was fetched with, and `fetch_diffsky.py --verify` requires only that no stored row is fainter than the limit of the settings.
- Whether CosmoHub keeps one session for the whole fetch of both patches has not been tried. If it does not, the command stops after the first patch is stored and the same command continues with the second.
- The review also listed, at lower priority and unchanged here: values written out in more than one place (25.3, the count cuts of the Flagship 2 query, the magnitude window of the error check, 0.26), manifests that record the package version and no commit, conversion facts whose source no tracked file gives (that the Diffsky radii are physical and not comoving kiloparsecs, and where `flagship.h`, `diffsky.h0` and `diffsky.omega_m` come from), Ruff outside the environment recipe, three commands without the `__main__` guard, seven acquired columns that nothing reads, and two definitions of the count below the gold-sample limit in the validation summary.

## 2026-12-08 Nine corrections after the second code review

A second review of the whole project on 7 December 2026, at the pushed commit `e148319`, ranked sixteen issues. The mentor asked for a plan for the code items 1 and 3 to 10. Each has a commit of its own. No setting, formula, seed or stored column changed, and the build and the validation of that day gave the combined files, the summary and the ten figures the bytes they had before. [Catalogue build](../manifoldcloud/catalogue/build.py) · [Diffsky fetch](../manifoldcloud/acquisition/fetch_diffsky.py) · [Flagship 2 fetch](../manifoldcloud/acquisition/fetch_flagship.py)

### The tests

The tests loaded `config/local.toml` with the settings. With the one-patch override that `config/local.example.toml` suggests, 16 tests failed and one, without an HTTP mock, went on to a sign-in at CosmoHub. The tests now set `MANIFOLDCLOUD_DEFAULTS_ONLY`, with which `load()` reads `config/default.toml` alone, and a connection from a test to another machine is refused unless the test is marked `network`. Two one-line faults had passed the suite: every patch observed with the seed of the first, and `flagship.h` ignored. Tests now compare the stored photometry of each patch with the noise of its own seed and the masses with the h of the settings. The byte-range reader of Diffsky has three tests against a server on this machine. The suite has 239 cases.

### Stored files and the settings

The record of a combined catalogue holds the SHA-256 of every raw file, 2 for Flagship 2 and 134 for Diffsky, and the check compares them with the raw manifests. A raw file stored again at the same path is therefore noticed, also when its rows are the same and only its bytes differ. The Diffsky verification of a complete patch requires that its faintest row lie within 0.01 mag of the acquisition limit; the stored patches 14 and 13 end 6.2e-10 and 4.8e-07 mag from it, and under a limit of 27.0 both are refused. The Flagship 2 verification refuses a result older than its SQL, the state that a failed query leaves after a change of the settings. The count query adds the acquisition limit of the settings to its five fixed limits when it is not among them; at 26.5 the SQL is unchanged and the stored counts stay valid.

### The environment, the notebooks and the validation

Every package of `environment.yml` is pinned to its installed minor release, and pandas to 3.1.2, because pandas writes its version into every Parquet file. The installed environment did not change. The notebooks call `resolve_data_root` and use no name with a leading underscore; the two relations of `photerr` that have no public name are called in one place, `noise_to_signal` and `limiting_magnitude` of `noise.py`. The five notebooks print and draw what they did before. A validation of one catalogue stops unless `--outputs` names a folder.

### Left open

- The size ratio treats every bulge as a de Vaucouleurs profile, and Flagship 2 gives each bulge its own Sérsic index in `bulge_nsersic`, from 0.5 to 6 with a median of 1.9. With each bulge's own index the Flagship 2 gold sample would lose 137,240 galaxies, 3.2%, and 14% at a limit of 0.5 on η. Whether to use the index is the mentor's decision.
- The three column meanings of step 1.1 of the reproduction guide have not been recorded as checked.
- `--fetch` of Diffsky still reuses a stored shell on its checksum, and the build does not run the limit check; `--verify` is the check.
- The review's lower-priority points are unchanged: values keyed by patch in the code, repeated literals, `--resume` with any query id, the version without a commit in the manifests, and stale sentences in `noise.py`, the harmonisation notebook and `report/README.md`.

## 2026-12-08 The bulge profile stays de Vaucouleurs in both catalogues

The second review of 7 December 2026 found that the size ratio treats every bulge as a de Vaucouleurs profile, while Flagship 2 gives each bulge a Sérsic index of its own. On 8 December 2026 the mentor decided to keep the present method if the index is available for Flagship 2 only, so that the two catalogues are treated alike. It is available for Flagship 2 only. No code changed. [Lensing quantities](../manifoldcloud/catalogue/selection.py) · [Reproduction guide](reproduce_data.md)

- Flagship 2 has `bulge_nsersic`, from 0.5 to 6 with a median of 1.9. The column is acquired and nothing reads it.
- Diffsky has no Sérsic index. The header of `lc_cores-487.14.diffsky_gals.hdf5` of `lsst_dp2_10_22_2026`, read on 8 December 2026, lists 269 datasets, and none has the word in its name or its description. The file gives a bulge by its half-mass radius `r50_bulge_2d`, its projected axes `alpha_bulge` and `beta_bulge` and the axis ratios of an ellipsoid, so the profile of a Diffsky bulge is an assumption of this project in any case.
- The factors between the half-light radius and the second-moment radius therefore stay 1.46 for every disk and 4.66 for every bulge.
- The cost is known. With each bulge's own index the Flagship 2 gold sample would lose 137,240 galaxies, 3.2%, at the present limit η > 0.1, and 14% at a limit of 0.5. A stricter limit on η would reopen the decision.

## 2026-12-08 The whole pipeline, run again in a fresh copy

Before the corrections of 8 December 2026 were pushed, the pipeline was run from the network to the notebooks in a place that held nothing but the repository: a fresh clone of `main` at `848941e`, an environment made from its `environment.yml`, and a data root of its own. The stored files of the project were the reference and were not written. [Reproduction guide](reproduce_data.md) · [Environment recipe](../environment.yml)

### What ran

- `conda env create` made the environment from the clone. `check_environment.py` ended with `The environment is ready.` and the 239 tests passed in it. It holds 336 conda packages. Against the installed environment, 38 of them came in another version, 0 of these named in the recipe.
- The 67 shells of each Diffsky patch were read from the server again, patch 14 in 65 minutes and patch 13 in 65 minutes.
- The mentor ran the count query and the data query of both Flagship 2 patches again.
- The sample, the build, the validation and the five notebooks ran with the commands of the guides.

### What came out

- Flagship 2, patch 14: 14,324,734 rows, the same values in the same order; only the bytes of the file differ. Patch 13: 14,148,660 rows, the same values in the same order; only the bytes of the file differ. Both count queries gave the stored counts.
- Diffsky, patch 14: 67 of 67 shells hold the stored rows; 0 identical in bytes, 67 with another footer (pandas 3.1.2 wrote the rerun, pandas 3.1.1 the stored files). Patch 13: 67 of 67 shells hold the stored rows; 67 identical in bytes, 0 with another footer. pandas writes its version into the footer of a Parquet file, and the stored shells of patch 14 date from 5 December 2026, before the environment went from pandas 3.1.1 to 3.1.2.
- The three sample files, both combined catalogues and the validation summary have the stored bytes. The SHA-256 of `flagship.hdf5` is `4d29352e665dd201cc529aa5ecc391742e47f4e95842ad7e26088604dec375cb` and that of `diffsky.hdf5` is `354adebe85e7ac5bcc8265b860c1f2a12d25e85f523c9c52a6fb931f38c914bd`.
- The ten figures: 10 of 10 figures draw the same; 0 identical in bytes, 10 differ only in the font programs they embed. A PDF figure embeds the part of each font that it uses, cut out by a package of the environment that the recipe does not name, so the bytes of a figure can differ between two environments while its drawing does not.
- The five notebooks ran without an error and printed the text of the executed copies of 7 December 2026. They drew the same figures byte for byte.

### The order of the Flagship 2 rows

The build draws the noise of a patch in row order with one generator, and the Flagship 2 query names no order. Until this run, no two results of the same query had been compared. They hold the same rows in the same order, which is why `flagship.hdf5` kept its bytes. The package does not sort the rows. If CosmoHub returns another order one day, the same galaxies receive other noise: the counts of the gold sample then differ from those of the guides by the scatter of the noise, and the checksum above tells the two cases apart.

### The three column meanings

`fetch_flagship.py --columns` ran against CosmoHub for the first time and stored the catalogue's metadata as `catalog_metadata.json`. It gives these descriptions, copied as stored.

- `lsst_i_el_model3_ext`: `{"comment": "observed flux from the continuum and the emission lines including internal attenuation (using Pozzetti model 3 for the emission lines) in LSST i-band", "db_name": "cosmohub", "kind": 1, "max": 1.4709133570909005e-23, "min": 4.688999325766473e-35, "name": "lsst_i_el_model3_ext", "type": "float"}`
- `bulge_r50`: `{"comment": "half light radius of the bulge [arcsec]", "db_name": "cosmohub", "kind": 1, "max": 22.143674850463867, "min": 9.43110790103674e-05, "name": "bulge_r50", "type": "float"}`
- `disk_r50`: `{"comment": "half light radius of the disk for an exponential profile (or Sersic profile with index n=1); disk_r50 = disk_scalelength * 1.678 [arcsec]", "db_name": "cosmohub", "kind": 1, "max": 10.392842292785645, "min": 0.0, "name": "disk_r50", "type": "float"}`
- `bulge_fraction`: `{"comment": "ratio of the flux in the bulge component to the total flux (often written B/T)", "db_name": "cosmohub", "kind": 1, "max": 1.0, "min": 1.090617440108188e-11, "name": "bulge_fraction", "type": "float"}`
- `bulge_nsersic`: `{"comment": "Sersic index of the bulge component", "db_name": "cosmohub", "kind": 1, "max": 6.0, "min": 0.5, "name": "bulge_nsersic", "type": "float"}`

Whether they settle step 1.1 of the reproduction guide is for the mentor to read.

### Not covered

- Another machine. The clone, the environment and the stored files were on the same Mac.
- A sign-in other than the mentor's.
- The servers on another day. Diffsky is read from its author's folder at NERSC, which is not a release.

## 2026-12-08 The three column meanings of Flagship 2

Step 1.1 of the reproduction guide asked for three meanings to be confirmed at CosmoHub and for the outcome to be recorded here. The descriptions that `fetch_flagship.py --columns` stored on 8 December 2026 for catalogue 353, release 1.1, are copied in the entry before this one. They settle two meanings and part of the third. Step 1.1 now states the outcome in place of the instruction. [Reproduction guide](reproduce_data.md) · [Harmonisation](../manifoldcloud/catalogue/harmonise.py)

- The fluxes: confirmed. A flux ending `_el_model3_ext` holds the continuum and the emission lines with internal attenuation. The variant ending `_el_model3_ext_odonnell_ext` adds the extinction of the Milky Way, and the package does not read it.
- The bulge fraction: confirmed. `bulge_fraction` is the flux of the bulge divided by the total flux.
- The sizes: confirmed in part. `bulge_r50` and `disk_r50` are half-light radii in arcseconds, and `disk_r50` is 1.678 times the scale length of the exponential disk. No description says that a radius is measured along the major axis, which the conversion assumes when it takes each radius as the major half-light axis and multiplies it by the axis ratio for the minor one. Two descriptions point that way without settling it: `median_major_axis` is described as a scale length of the semi-major axis, and the axis ratios are those of the projected semi-axes.
- What the open part is worth. If both radii were circularised, the square root of the product of the two axes, the squared size ratio of a gold galaxy would have a median of 2.25 in place of 1.30, and the Flagship 2 gold sample would hold 4,432,744 galaxies in place of 4,271,262, 3.8% more; at a limit of 0.5 on η, 17% more. The estimate keeps the stored photometry, and larger galaxies would also be noisier. For comparison, the bulge-profile choice recorded the same day is worth 3.2% in the other direction.
- Two more descriptions agree with the conversion: `log_stellar_mass` is in solar masses divided by h², and `bulge_nsersic` runs from 0.5 to 6.
- The section on shapes and sizes of the catalogue's paper, Euclid Collaboration: Castander et al. (2025), has not been read for this point.

## 2026-12-09 Finalisation: raw files bound to their settings, consistent upper limits and a fixed row order

On 8 December 2026 a review of the pushed commit `6733836` ranked three high, six medium and two lower issues. None of them made a stored file wrong. The mentor asked for a plan that corrects the scripts and runs the pipeline again before the class of 12 December 2026, chose to take the absolute value of negative fluxes in the noise model and to fix the order of the Flagship 2 rows, and asked why a rerun seemed to fetch Flagship 2 and not Diffsky. Ten commits changed the code. The Diffsky shells of both patches were then read again from the server, and the sample, the two combined catalogues, the summary and the ten figures were made again. [Diffsky fetch](../manifoldcloud/acquisition/fetch_diffsky.py) · [Acquisition status](../manifoldcloud/acquisition/status.py) · [Noise model](../manifoldcloud/catalogue/noise.py) · [Reproduction guide](reproduce_data.md)

### Raw files and the settings they were fetched with

- The record of a Diffsky shell now names the acquisition limit and the columns it was read with. `--fetch` reuses a stored shell only when these are the present settings and reads it again otherwise; `--verify`, `status.py`, the build and the sample refuse such a shell. For Flagship 2 the build, `status.py` and the sample require that the stored SQL is the data query of the present settings. Before, raw files of an earlier acquisition limit passed every checksum, and a catalogue built from them recorded the new limit.
- Both fetch commands skip what is already stored and intact, and no setting or line of code skips the Diffsky step. In the fresh copy of 8 December 2026 both were fetched in full, Diffsky by Codex and Flagship 2 by the mentor, who holds the sign-in. With every file stored, the Diffsky `--fetch` still asked the server for the sizes of its 134 source files; it now prints one sentence and asks nothing, as the Flagship 2 fetch does. The shells stored before this entry had no such record, so the corrected `--fetch` read all 134 again.
- The record of a sample names the settings it was made with and the SHA-256 of every raw file it read, and `--verify` compares them.
- The reference values of the Diffsky fetch and validation apply to the build `lsst_dp2_10_22_2026` alone, and its recorded source size to the 67 shells of the settings. The Flagship 2 verification leaves out the density at i < 25.3 when the acquisition limit is brighter. The footprint check refuses two boxes that overlap, and the Diffsky verification refuses a complete patch with more than 1% of its rows outside its box; the stored patches have 0.009%.
- The settings are checked for their ranges when they are loaded, and every manifest record names the commit of the code that wrote the file.
- Validation compares the stored `gold` flag of every row with the cuts of the present settings, checks the transmission curves of every Diffsky patch, judges the depth check before it draws, and writes nothing until the summary and every figure are ready. A validation of one catalogue refuses a folder that holds a validation of both. The window of the median i error follows `cuts.year1_i`, and at 24.1 it holds the same rows as before.

### Upper limits in the photometry

With `absFlux=False`, a negative observed flux received the magnitude of its one-sigma limit and the error of its absolute value, so a limit could look like a measurement. In the gold samples 4,332 Flagship 2 and 3,613 Diffsky u magnitudes at their limit carried errors that implied a signal-to-noise ratio above 2. The noise model now takes the absolute value of a negative flux, as the mentor's `SOMZCloud` code does, and a magnitude at its limit always has the error of the limit, 2.5 log10(2) = 0.7526 mag. In both new files no magnitude at its limit has another error.

- Diffsky shows the change alone, because its noise is drawn as before. No error and no gold flag changed. 1,144,510 u magnitudes changed, 39,816 of them in the gold sample, and every changed magnitude had been a negative flux put at its limit; g, r, i, z and y changed in the same way.
- A negative flux of more than one sigma is now a faint detection. For a few large galaxies, whose limits are bright, it lies below i = 24.1: 4,759,207 Diffsky galaxies have 16 < observed i < 24.1 in place of 4,759,131, and the observed stage, which also applies the redshift range, holds 4,740,761 in place of 4,740,698. None of the added galaxies passes the cut on μ, and the Diffsky gold sample keeps its 4,334,772 galaxies.
- In the gold samples, 17.5% of the Flagship 2 and 14.9% of the Diffsky u magnitudes are upper limits, 0.6% of the g magnitudes, 1.7% and 1.5% of the y magnitudes, and none of the r and i magnitudes. The reproduction guide says how to recognise them.

### The order of the Flagship 2 rows

The data query names no order, and the noise of a patch is drawn in row order, so the photometry depended on the order in which CosmoHub returned the rows. The build and the sample now sort the rows of each patch by `halo_id` and then `galaxy_id`, and the record of a combined catalogue names the order. Diffsky keeps the order of its files.

- The same 28,473,394 galaxies have the same values in every column taken from the raw rows, and a new draw of their noise. The gold sample holds 4,270,875 galaxies in place of 4,271,262, and 4,043,942 galaxies are gold in both draws. The effective density of the shear check is 10.828 per square arcminute in place of 10.827.
- The Flagship 2 sample holds the same 283,817 rows in the new order; the Diffsky sample kept its bytes.

### The sizes, read again

Step 1.1 of the reproduction guide leaves open whether the radii follow the major axis. On 9 December 2026 two sources were read; no code changed.

- Flagship 2. Section 5.5 of Euclid Collaboration: Castander et al. (2025) never says "major axis". It renders the disk of a two-component galaxy with the inclined-disk model of GalSim and derives its axis ratio from the inclination, so the stored disk radius is that of the disk seen face on, the major axis of its image. The section gives no comparable argument for a bulge.
- Diffsky. In `lc_mock.py` of version 0.3.11, `r50_disk_2d` and `r50_bulge_2d` are 0.765 times `alpha_disk` and `alpha_bulge`, the larger axis of the projected ellipse, with the comment that this is the half-light radius of a Gaussian profile. In shell 300 of patch 14 the ratio is 0.765000 for all 191,133 rows. The metadata of the same version call both radii half-mass radii.
- Both catalogues therefore give, or are best read as giving, a radius along the major axis, which is what the conversion assumes.

### The rerun

- All 134 Diffsky shells read again hold the stored rows. The Flagship 2 files were not fetched again.
- The SHA-256 of `flagship.hdf5` is `1e25d83948e4821ff4126ec7f13ef2865f26a65899f1ed09c44bd47cb1d564b1`, and that of `diffsky.hdf5` is `58177dbdecfa14eefe7413f97b0c3bcc08399e425cb8a17984d5993cdf165bec`. Both equal the files of the rehearsal of the plan, made from clones of the raw files.
- The five notebooks ran without an error and printed what the rehearsal printed.

### Left open

- The validation computes the same full-catalogue distances for the summary and for a figure.
- Three raw columns have no reader: `inclination_angle` and `log_sfr` of Flagship 2 and `logssfr_obs` of Diffsky. Removing them would change both queries and need a new acquisition.
- `--resume` of the Flagship 2 fetch accepts a query id without checking that it belongs to the stored SQL.
- Diffsky is read from its author's working folder at NERSC, which is not a release.

## 2026-12-14 Simplification: retired features, unused options and work done twice

On 12 December 2026 the mentor asked why the 1% sample belonged to the acquisition module, and then for a list of ways to simplify the code while preserving the scientific objectives. On 13 December 2026 the mentor chose the first group of that list: the changes that leave every stored file and every printed number as it was. The package went from 9,611 to 8,578 lines, the tests from 8,735 to 7,937 lines and from 305 to 277 tests, and the code cells of the notebooks from 2,121 to 1,959 lines. [Reproduction guide](reproduce_data.md) · [Development guide](development.md)

### Removed

- The 1% raw sample: `manifoldcloud/acquisition/sample.py`, its script and its tests. It was written on 28 November 2026 so that a student could open real rows before the full catalogues were fetched, and nothing in the pipeline read it. It was never the gold sample, which the build defines after the noise. The rows of a combined catalogue with `random_index` below 0.01 are the same galaxies in the same order, with their observed photometry and their `gold` flag: 283,817 Flagship 2 rows, 42,815 of them gold, and 199,087 Diffsky rows, 43,337 of them gold. The reproduction guide gives the filter. `core/sampling.py` stays, because the build gives each Diffsky galaxy its `random_index` with it.
- `--columns` of the Flagship 2 fetch. The entry of 26 November 2026 kept it until it had run once against CosmoHub, which it did on 8 December 2026. The file `catalog_metadata.json` that it stored stays in the raw folder of patch 14, and the entry of 8 December 2026 holds its descriptions. The settings key `flagship.catalogue` had no other reader and is removed.
- `--resume` of the Flagship 2 fetch. A query that was interrupted is submitted again, which costs about twelve minutes for a data query. The open point of 9 December 2026, that the option accepted any query id, is closed with it.
- `--poll-interval` of the Flagship 2 fetch and `--steps` of the Diffsky commands, which only the tests used. The tests now set a constant and load settings that hold one shell.
- The validation of one catalogue, `--catalogue` of `validate.py`, with the two refusals that existed for it, and `--curve-file`. `build.py` keeps `--catalogue`.
- The allowances for settings other than the defaults, added on 8 and 9 December 2026. The Diffsky commands and the depth check of the validation apply the recorded reference values whatever the settings name, the Flagship 2 verification always compares the density at i < 25.3, and the count query measures its five fixed limits. The test that ties the reference values to the default settings stays. A patch without recorded reference values is refused in one sentence.
- The check that the faintest row of a complete Diffsky patch lies within 0.01 mag of the acquisition limit. Since 9 December 2026 the record of every shell names its limit, and the verification refuses a shell that was fetched with another.
- Three figure settings without effect, `use_tex`, `format` and `grid_alpha`, and the settings path that eight functions passed on. The other figure settings follow LensCloud as before.
- Arguments and branches that nothing used: a sky box given as a mapping, the session, the time limit and the context manager of the CosmoHub client, a default Hubble parameter, a corner figure of one quantity, and the reference curve as an argument.

### Done once

- The Flagship 2 verification computes the checksum of each file once. On the stored files it takes 2 s in place of 4 s.
- One function, `stored_shell`, holds the rule that a Diffsky shell matches its checksum and was fetched with the present settings. The fetch, the verification and the status report use it.
- The validation measures the distances between the catalogues once, for the summary and for the figure, and reads the weighted gold galaxies once. This closes the open point of 9 December 2026. On the stored catalogues the validation takes 68 s in place of 93 s.
- `save_pdf` writes a PDF to a path of any suffix, so the validation renders into its temporary files without renaming them.

### Shared between the notebooks

Cells that several notebooks repeated now call one function of the package: `stage_summary` for the table of rows, density and mean redshift, `MISMATCH_LABELS` for the headings of a table of distances, `cuts_text` for the cuts in a printed line, `binned_percentiles` for a profile in bins, `check_raw_files` for the presence of the raw files, `stage_tables` for the tables of chosen stages, and `sort_flagship_rows` for the order of the Flagship 2 rows, which `read_raw` uses too. The noise notebook lost the cell that defined the binned percentiles, and one sentence of the selection notebook changed with its cell. The table of the selection notebook that explains the division by the area still shows the calculation.

### Left as it was

- The branches of the CosmoHub client for other shapes of a reply. Which shapes the server sends can only be learnt with a sign-in.
- The transfer limit of the Diffsky reader, which caps the two tests that read from the server.
- Three small calculations that are written twice, the cuts, the bin edges and the shear weights. Merging them would change the order of floating-point operations.
- The status report, the log filter of the sign-in, the per-machine settings file with its range checks, the first statistics of the validation summary, and the place of the depth and curve checks. They were on the list and outside the chosen group.

### Checked

- Every offline command was run with the code before and after the change, on clones of the stored raw files and catalogues. `status.py`, both `--verify` steps, the build and the validation printed the same text. The build gave both combined files the SHA-256 of the entry of 9 December 2026. The validation summary and the ten figures have the bytes of the stored ones. The five notebooks ran without an error, and every code cell printed and drew the same.
- The SQL of the count query and of the data query of both patches equals the stored files byte for byte, so no query has to be sent again.
- 277 tests pass with the network blocked, and Ruff reports nothing.
- Not run: a sign-in to CosmoHub, a query, and a read from the Diffsky server. Only the tests with fabricated replies cover those calls after the change.

## 2026-12-14 Checks before reuse and publication

The Diffsky reference measurements apply to `lsst_dp2_10_22_2026` and the complete 67 shells of each selected patch. A shorter list could pass verification and borrow depth evidence from other files in the same folder. The commands now require each shell once, and validation uses only the steps checked against the combined catalogue's inputs. Either patch can still be used on its own with the corresponding area.

The [reproduction guide](reproduce_data.md) gives the supported acquisition limits, the checks of both Flagship queries and the rules for reusing a combined file. A bulge-only row with a contradictory flux fraction stops conversion for inspection. No fraction is inferred. The four raw Flagship Parquet files contain an account address in provider metadata and must stay private. A correction to the preceding inventory is that `catalog_metadata.json` is absent from both the patch 14 folder and its manifest. The column descriptions are recorded in the entry of 8 December.

A writer now hashes its own staged files and holds the destination locks through replacement of both files and records. A test interrupted a change of noise seed between the two replacements and recovered the original catalogue and record. A second test interrupted the final validation manifest and recovered the previous summary, figures and records.

Both offline acquisition verifiers passed. A separate full build and validation reproduced the SHA-256 digests of the two HDF5 files, the JSON summary and all ten PDFs. The new validation manifests record both catalogue digests. All 164 files under the original `outputs/`, including the original manifests, retained their checksums. The offline suite passed 328 tests with two live tests deselected.
