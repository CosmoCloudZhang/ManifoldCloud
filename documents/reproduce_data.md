# Acquire and reproduce the ManifoldCloud data

The catalogues are Euclid Flagship 2, release 1.1 (CosmoHub catalogue 353), and Diffsky `lsst_dp2_10_22_2026`, patches 14 and 13. Both cover the same 64.4578 deg² of sky, at right ascension 150° to 210° and declination 75.6385° to 80.9313°. Patch 14 covers right ascension 180° to 210°, and patch 13 covers 150° to 180°. Diffsky is the reference catalogue of the project and Flagship 2 is the application catalogue. Every command of this guide treats the two in the same way, and the roles matter only for the analysis that follows.

Sections 1 to 3 cover the acquisition, which is complete and tested. Both catalogues were acquired this way for patch 14 on 5 December 2026 and for patch 13 on 6–7 December 2026. The Diffsky shells of both patches were read again for the finalisation plan of 9 December 2026, so that their records name the settings they were fetched with. Section 4 makes a sample of the raw rows. Section 5 runs the mentor's reference preparation on the full catalogues. Students write their own conversion and check it against the reference.

## Before you start

Create and check the environment as described in the [README](../README.md), then work from the repository root with `ManifoldConda` active.

The settings list the patches and their total area under `[diffsky]` and give the corresponding Flagship 2 box for each patch. The Flagship 2 fetch, the build and the validation check that each box covers one patch (32.2289 deg² in the default settings) and that the boxes together cover `diffsky.area_deg2`, with a tolerance of 0.001 deg² for each comparison, and they refuse two boxes that overlap. The raw folders and the sample README take the patch numbers from the settings, and the sample README also names the Diffsky build and total area. The reference values of the Diffsky fetch and validation were measured on patches 14 and 13 of `lsst_dp2_10_22_2026`. A test checks that these match the build and patches in the default settings. Under another build they are not applied, and the recorded size of the source files is compared only for the 67 shells of the settings. [Default settings](../config/default.toml)

Git ignores all of `outputs/`, including generated figures and tables. The default data folder, `outputs/data/`, is created on first use. To keep the data elsewhere, choose an existing folder in one of three ways; the first that is set wins:

1. `--data-root /path/to/folder` on a command.
2. The environment variable `MANIFOLDCLOUD_DATA_ROOT`.
3. `data_root` in `config/local.toml` (copy `config/local.example.toml`).

The acquired files take about 7.3 GB across both patches, with 2.9 GB for Flagship 2 and 4.4 GB for Diffsky. The combined HDF5 files take an additional 2,789,009,662 bytes for Flagship 2 and 2,092,583,152 bytes for Diffsky.

## The same three steps for both catalogues

| Step | Option | Flagship 2 | Diffsky |
|---|---|---|---|
| 1. Check the route | `--check` | A small count query for each box | The sizes of the 134 source files per patch |
| 2. Fetch | `--fetch` | The data query and its download for each box | The extraction of the 67 shells per patch |
| 3. Verify | `--verify` | Offline check of the stored rows | Offline check of the stored rows |

Only the sign-in differs. Flagship needs a CosmoHub account, so its first two steps ask for an e-mail and a password. Diffsky needs no account.

The examples below select patch 14. Use `--patch 13` instead for the other patch, or omit `--patch` to process both patches in settings order, patch 14 followed by patch 13.

Both fetch steps skip what is already stored, intact and fetched with the present settings, so the same command can be run again after an interruption. For Flagship 2 the SQL stored beside a result must be the query that the settings describe. For Diffsky the record of each shell must name the acquisition limit and the columns of the settings. When everything is stored, each command says so in one sentence and asks nothing of the server. Add `--refresh` to fetch again anyway.

Both catalogues are fetched to the same faint limit, original i < 26.5. This guide calls it the acquisition limit. The original magnitude is the one the provider gives, before any noise is added. The comparisons and the gold sample of section 5 use a brighter limit, the gold-sample limit of i < 24.1.

## 1. Flagship 2

Use your CosmoHub account to acquire Flagship 2. The script signs in through CosmoHub's web API and asks for the e-mail and password at a prompt. The password is not shown, and neither is stored. A command that covers several patches asks once and keeps the session for the later patches. The script reads `COSMOHUB_EMAIL` and `COSMOHUB_PASSWORD` from the environment where they are set and asks only for what is missing. Keep the password out of commands and files.

CosmoHub publishes no documentation for this API. The script makes the same calls as the CosmoHub website, and both queries ran this way on 26 November 2026 and again for patch 14 on 5 December and patch 13 on 6 December. If CosmoHub changes the API, the script stops and names the step that failed.

### 1.1 Three column meanings

The conversion relies on three meanings of Flagship 2 columns. They were read on 8 December 2026 in the descriptions that CosmoHub stores for catalogue 353, release 1.1. [Decisions log](decisions_log.md)

- The `_el_model3_ext` fluxes hold the continuum and the emission lines, with the galaxy's internal attenuation and without the extinction of the Milky Way. Confirmed.
- `bulge_fraction` is the flux of the bulge divided by the total flux. Confirmed.
- `bulge_r50` and `disk_r50` are half-light radii in arcseconds. Confirmed. That they are measured along the major axis is not stated; the conversion assumes it. The catalogue's paper renders each disk as an inclined disk whose radius is that of the face-on disk, the major axis of its image, and gives no such argument for a bulge.

After a new release of the catalogue, read the descriptions again with the command of "Checking the column names" below. If one differs, change `config/default.toml` or the conversion before querying.

### 1.2 Check: run the count query

The count query is small and tests the whole route before the large download.

```bash
python scripts/acquisition/fetch_flagship.py --check --patch 14
```

The command prints the query ID, waits for CosmoHub and stores `counts.parquet` beside the SQL it sent as `count_query.sql`. The folders are `outputs/data/raw/flagship2/patch_14/` and `outputs/data/raw/flagship2/patch_13/`. The command then prints the counts, the number of rows the data query will return, and the density at i < 25.3 against the reference. Record the counts in the decisions log. If the density differs by more than 10%, review the box and the selection before going on. The count query measures the limits 26.5, 25.5, 25.3, 24.5 and 24.1, and the acquisition limit of the settings too if it is not one of them.

### 1.3 Fetch: run the data query

```bash
caffeinate -i python scripts/acquisition/fetch_flagship.py --fetch --patch 14
```

`caffeinate -i` keeps the Mac awake until the command ends. The result is stored as `flagship.parquet`, beside `query.sql` in the folder of the patch. The timings below run from registration of the SQL to registration of the result, after sign-in. The density is for i < 25.3 and the percentage compares it with the reference of 192,700 galaxies per deg².

| Patch | Stored rows | Galaxies per deg² | Count query | Data query and download | Raw folder bytes |
|---|---:|---:|---:|---:|---:|
| 14 | 14,324,734 | 192,348 (−0.2%) | 96.11 s | 734.37 s | 1,441,320,420 |
| 13 | 14,148,660 | 190,442 (−1.2%) | 104.44 s | 688.90 s | 1,428,569,489 |

If the run is interrupted, continue with the patch and query ID that were printed. This waits for the same query and downloads its result without submitting again.

```bash
python scripts/acquisition/fetch_flagship.py --fetch --patch 14 --resume ID
```

Use `--check --patch 14 --resume ID` for a count query on patch 14. With several patches configured, `--resume` requires `--patch`. The script waits up to two hours for a query. After a timeout, continue with `--resume` in the same way.

If the result of the present query is already stored and matches its checksum, `--check` and `--fetch` say so and do not sign in.

### 1.4 Verify the stored rows

```bash
python scripts/acquisition/fetch_flagship.py --verify --patch 14
```

The check is offline. For each requested patch it recomputes the checksums and reads the catalogue in batches to confirm the following.

- every row lies inside the box at the precision of the stored positions;
- every row is a galaxy (`kind` 0 or 1);
- every row has a positive i-band flux and passes the acquisition limit, original i < 26.5;
- the row count equals the count query;
- the density at i < 25.3 is within 10% of 192,700 per deg², unless the acquisition limit is brighter than 25.3;
- the SQL stored beside the results is the query that the settings describe now, and no result is older than its SQL, so a query that failed after a change of the settings cannot pass with the earlier result.

### Checking the column names

`python scripts/acquisition/fetch_flagship.py --columns --patch 14` signs in, compares the requested column names with the catalogue's metadata and stores the metadata, with the description of every column, as `catalog_metadata.json` in the folder of the patch. It ran against CosmoHub for the first time on 8 December 2026 and found all 26 requested columns among the 399 of the catalogue. The script already asks CosmoHub to check each query before submitting it, so this step is optional.

## 2. Diffsky

Diffsky is read from a public HTTPS server and needs no account. Each patch has 67 shells with two source files per shell, one for the galaxies in resolved haloes and one for the synthetic galaxies. The two patches have 268 source files. The reader requests only the byte ranges that hold the 27 needed columns.

### 2.1 Check: list the source files

```bash
python scripts/acquisition/fetch_diffsky.py --check --patch 14
```

This transfers no catalogue data. It asks the server for the size of each source file and compares the total for each patch with its recorded source size.

### 2.2 Fetch: extract the shells

```bash
caffeinate -i python scripts/acquisition/fetch_diffsky.py --fetch --patch 14
```

What to expect:

- **Duration:** the command reads three shells at a time, each in a process of its own. The table gives the measured transfer and time for each patch.
- **Restarting:** run the same command again. Shells whose files match their recorded checksums and whose records name the present acquisition limit and columns are skipped. A shell stored under other settings, or before its record named them, is read again.
- **Outages:** a shell that fails is tried again after 30 s and after 120 s. If it still fails, the other shells are read to the end, the run names the failed steps, and the same command reads them again.
- **Output:** `shell_<step>.parquet` for each shell, a copy of the filter transmission curves and `manifest.json`. The folders are `outputs/data/raw/diffsky/lsst_dp2_10_22_2026/patch_14/` and `outputs/data/raw/diffsky/lsst_dp2_10_22_2026/patch_13/`. Each shell keeps the rows within the acquisition limit, original i < 26.5.

| Patch | Source bytes | Transferred | Fetch time | Stored rows | Raw folder bytes |
|---|---:|---:|---:|---:|---:|
| 14 | 109,599,166,088 | 13.6 GB | 78 min | 9,906,507 | 2,188,866,857 |
| 13 | 109,915,690,108 | 13,693,589,928 bytes | 78 min 33.57 s | 10,011,313 | 2,208,759,700 |

If you hold a local copy of the Diffsky files, add `--location /path/to/folder` to `--check` and `--fetch` to read them from disk.

### 2.3 Verify the stored rows

```bash
python scripts/acquisition/fetch_diffsky.py --verify --patch 14
```

The check is offline. For each requested patch it recomputes every checksum and reads each shell to confirm the following.

- all 67 shells and the transmission curves are present and unchanged;
- the record of every shell names the catalogue, the patch, the acquisition limit and the columns of the settings;
- every shell has the needed columns and the row count in its manifest record;
- every row carries the step of its shell and the number of the patch, and passes the acquisition limit, original i < 26.5;
- the faintest row of a complete patch lies within 0.01 mag of the acquisition limit, so shells fetched with a brighter limit than the settings name now are refused;
- the four reference shells (steps 487, 442, 392 and 300) have the source row counts recorded in the package;
- a shell without rows occurs only at the highest redshifts.

It also prints the density at original i < 25.3, which is 159,195 galaxies per deg² for patch 14 and 161,752 for patch 13. Diffsky has no reference density.

The check also counts the rows outside each patch's Flagship 2 box, 897 of 9,906,507 for patch 14 and 915 of 10,011,313 for patch 13. It refuses a complete patch with more than 1% of its rows outside, which would mean a box in another place than the patch. Section 3 explains these rows.

## 3. Check what has been acquired

```bash
python scripts/acquisition/status.py
```

The report is offline and lists every patch of both catalogues. It recomputes the checksum of every stored file and lists what is missing or changed. It ends with `Acquisition complete.` once the 67 shells, their transmission curves and the four Flagship files verify for each patch, every shell was fetched with the present settings and every stored Flagship 2 data query is the query of the settings. Shells stored under other settings are listed under `fetched with other settings`.

### What the rows are

In Flagship 2, `kind` 0 marks the central galaxy of a dark-matter halo and `kind` 1 marks a satellite orbiting inside it. The query keeps both kinds and removes no row by this rule in either box. According to the Euclid data product description, higher values in its True Universe catalogues include 2 for quasars, 3 for high-redshift galaxies, 4 for strong lenses and 5 for globular clusters. The harmonised `is_central` flag is true for `kind == 0`. [Castander et al. (2025), A&A 697, A5](https://arxiv.org/abs/2405.13495)

In Diffsky, `is_synthetic` marks a central galaxy added to a halo below the Last Journey simulation's mass resolution. The simulation resolves haloes above about 10^11.6 solar masses, and Diffsky adds haloes drawn from the halo mass function down to about 10^10.5 solar masses. The synthetic galaxies have modelled photometry, redshifts, sizes and lensing shear, with random positions inside the patch. Each shell keeps them in a file of their own, and the fetch sets the flag from the file a row came from. Keeping them makes the sample complete to fainter magnitudes. Korytov et al. (2019), ApJS 245, 26, section 5.1.3, describes the corresponding approach in cosmoDC2. [Diffsky magnitude completeness](https://github.com/ArgonneCPAC/diffsky/pull/486)

Diffsky stores the drawn merger outcome in `p_merge`. A value of 0 marks an existing galaxy, and a value near 1 marks a merged satellite whose light and mass have moved to its central. The merged row is about 15 magnitudes fainter, so the acquisition limit removed these rows. Every stored Diffsky row has `p_merge` equal to 0, and a cut on it would keep the same rows. The Diffsky demonstration `docs/source/demo_diffsky_recompute_from_mock_opencosmo.ipynb` uses `p_merge < 0.5` on its input. Flagship 2 stores `NaN` for this column. [Diffsky source repository](https://github.com/ArgonneCPAC/diffsky)

| Measure | Flagship 2 patch 14 | Flagship 2 patch 13 | Diffsky patch 14 | Diffsky patch 13 |
|---|---:|---:|---:|---:|
| Stored rows | 14,324,734 | 14,148,660 | 9,906,507 | 10,011,313 |
| Centrals | 9,284,477 | 9,168,334 | 9,268,719 | 9,339,407 |
| Satellites | 5,040,257 (35.19%) | 4,980,326 (35.20%) | 637,788 (6.44%) | 671,906 (6.71%) |
| Synthetic galaxies | 0 | 0 | 6,088,243 (61.46%), all centrals | 6,087,188 (60.80%), all centrals |
| Largest `p_merge` | — | — | 0 | 0 |

### Where the rows lie

The two catalogues are cut to the footprint in different ways. The Flagship 2 query keeps a galaxy when its own position lies inside the box of the patch, so every stored row is inside it. Diffsky stores a patch as a whole, with each row labelled by `lc_patch`, and its positions are not cut at the box of the patch. The stored positions are `ra_nfw` and `dec_nfw`, which place the satellites around their halo.

| Diffsky rows | Outside the footprint | Of |
|---|---:|---:|
| Stored | 1,487 | 19,917,820 |
| Original stage | 850 | 4,680,880 |
| Observed stage | 845 | 4,740,761 |
| Gold sample | 785 | 4,334,772 |

The footprint is the two boxes together, right ascension 150° to 210°. Of the 1,487 stored rows outside it, 1,099 are satellites and 388 are centrals, 100 of them synthetic. Half of them lie within 0.15 arcmin of the footprint and the farthest lies 5.75 arcmin from it. They are 0.007% of the stored rows. Counted against the box of its own patch, as `fetch_diffsky.py --verify` counts, 897 of 9,906,507 rows of patch 14 and 915 of 10,011,313 rows of patch 13 lie outside. Together these are more than the rows outside the footprint, because a row along the edge that the patches share can lie in the box of the other patch. By the same rule, rows of the patches around the footprint can lie inside it. They are not in the stored files and have not been counted.

The combined catalogues keep these rows, as they keep every raw row, and every density divides by 64.4578 deg² for both catalogues. The stages and the cuts are those of section 5.

In the combined Flagship 2 file, 38 rows lie up to 0.013 arcsec outside the footprint. CosmoHub returns the positions as 32-bit numbers, and these rows sit on an edge within the rounding of that precision.

## 4. A sample of the raw catalogues

```bash
python scripts/acquisition/sample.py --make
python scripts/acquisition/sample.py --verify
```

The command works offline with verified raw files and writes the samples to `outputs/data/sample/`. At the default fraction of 0.01, Flagship 2 keeps rows where `random_index < fraction` and Diffsky keeps rows where `uniform_from_id(gal_id) < fraction`.

| Sample | Patch 14 | Patch 13 | Total rows | File bytes |
|---|---:|---:|---:|---:|
| Flagship 2 | 142,502 | 141,315 | 283,817 | 34,107,414 |
| Diffsky | 99,005 | 100,082 | 199,087 | 40,164,407 |

`--make` first checks that the raw files of both catalogues were fetched with the present settings. It puts the Flagship 2 rows of each patch in the order of `halo_id` and `galaxy_id`, as in the combined file. The record of each sample names its raw sources, the settings it was made with and the SHA-256 of every raw file it read. The settings are the catalogue, the columns, the acquisition limit and the patches, with the table and the row order for Flagship 2 and the steps for Diffsky. `--verify` compares the sources and the settings with the present ones and, where the raw manifests are present, the SHA-256 with theirs. Verification works without the raw files. A sample that fails a check is written again by `--make`.

These files are for use within the project. Do not pass them on or publish them.

## 5. Catalogue preparation

Run both commands from the repository root with the verified raw catalogues in place.

```bash
python scripts/catalogue/build.py
python scripts/catalogue/validate.py
```

On 7 December 2026, the full build took 178 seconds. The build writes `flagship.hdf5`, `diffsky.hdf5` and their manifest to `outputs/data/catalogue/`. Both commands accept `--catalogue flagship` or `--catalogue diffsky` to process one catalogue and `--data-root` to locate the data. `validate.py` also takes `--outputs`, the folder for its summary and its figures. With the data root of the settings, which is `data_root` in `config/local.toml` or else `outputs/data/`, it writes to `outputs/` unless the option names another folder. With any other data root, from `--data-root` or `MANIFOLDCLOUD_DATA_ROOT`, it stops unless `--outputs` names a folder, so that a trial run cannot replace the files under `outputs/`. A validation of one catalogue stops in the same way unless `--outputs` names a folder, because it writes a summary without the comparison and no figures. It also refuses a folder that holds a validation of both catalogues, whose figures it would leave beside a summary of one.

| File | Total rows | Gold rows | Size in bytes |
|---|---:|---:|---:|
| `flagship.hdf5` | 28,473,394 | 4,270,875 | 2,789,009,662 |
| `diffsky.hdf5` | 19,917,820 | 4,334,772 | 2,092,583,152 |

A combined file keeps its path when the settings change. Validation and the notebooks therefore check each combined file before they read it. The file must match the checksum in its manifest, its recorded sources must be the raw files that the settings name now, with the checksums that the manifests of the raw folders hold now, and its recorded settings must equal the present ones: the acquisition limit, for Flagship 2 the table and the boxes, the constants of the conversion (`flagship.h`, `diffsky.h0` and `diffsky.omega_m`), the noise model, the patches and their seeds, the order of the rows, the limits of the gold sample and of the later shear-noise cut, and the area. The record states the acquisition settings as they were at the build, and the `--verify` step of each fetch is the check of the raw files themselves. The check reads the raw manifests and not the raw files, so a machine needs the raw folders to use a combined file. If one of these fails, the command names it and asks for `python scripts/catalogue/build.py`. The build itself refuses raw files fetched under other settings than the present ones, by the rule of section 3. [Catalogue build](../manifoldcloud/catalogue/build.py)

Validation writes its summary to `outputs/tables/data_validation_summary.json`. For both catalogues, it includes `comparison` for counts, densities, mean redshifts and distances at each stage, `composition` for the kinds of galaxy, `sensitivity` for how the limit on the squared size ratio and the synthetic galaxy population affect the gold sample, `reference` for the comparison with Rubin Year 1 that weights the gold galaxies below the shear-noise limit, and `patches` for the gold sample patch by patch. The count `i_lt_24_1` of `totals` holds every row with an original i below the gold-sample limit, without the bright limit and the redshift range of the stages, and `median_i_error` is measured within 0.1 mag of that limit. Validation compares the stored `gold` flag of every row with the cuts of the present settings, checks the transmission curves of every Diffsky patch and writes nothing until the summary and every figure are ready and the depth check of Diffsky has passed. With one catalogue and `--outputs`, validation writes the summary for that catalogue alone into the named folder and reports that the comparison requires both catalogues.

With both catalogues, validation writes ten PDFs and their manifest to `outputs/figures/data_validation/`.

| Comparison | Figure files |
|---|---|
| Original | `original_numbers.pdf`, `original_corner.pdf`, `original_structure.pdf` |
| Observed | `observed_numbers.pdf`, `observed_corner.pdf` |
| Gold sample | `gold_numbers.pdf`, `gold_corner.pdf`, `gold_structure.pdf` |
| All three stages | `mismatch.pdf` |
| Gold galaxies below the shear-noise limit and Rubin Year 1 | `gold_shear_reference.pdf` |

The cuts are the strict inequalities `selection.i_min < i < cuts.year1_i` and `selection.z_min < z_true < selection.z_max`. The defaults are 16 < i < 24.1 and 0 < z_true < 3. The faint limit of 24.1 is the gold-sample limit. The LSST DESC Science Requirements Document defines the gold sample of Rubin Year 1 by this cut, one magnitude brighter than the median i-band depth after one year. It is not the limit used to acquire the catalogues, which is the acquisition limit of 26.5. The original and observed stages use their own i magnitudes and colours. The gold sample uses observed photometry and the `gold` flag, which applies the cuts to the observed i magnitude and true redshift and then the two cuts on μ and η. [Default settings](../config/default.toml) · [LSST DESC Science Requirements Document](https://arxiv.org/abs/1809.01669)

### 5.1 Columns and units

Each file keeps every raw row, one patch after the other in settings order. Diffsky rows keep the order of their files, with the shells arranged by ascending step. The Flagship 2 rows of each patch are put in ascending order of `halo_id` and then `galaxy_id`. The data query names no order and the noise is drawn in row order, so the sorting keeps the photometry independent of the order in which CosmoHub returns the rows. An HDF5 dataset at the root holds each column, with byte shuffling and gzip level 4 compression in chunks of 262,144 rows. File attributes record the preparation settings and the selection results. Dictionary and list attributes are JSON text.

| Columns | Type | Meaning |
|---|---|---|
| `id` | 64-bit integer | Row number, starting at zero |
| `patch` | 16-bit integer | Diffsky patch of the row, 14 or 13 |
| `halo_id`, `galaxy_id` | 64-bit integer | Flagship 2 provider identifiers, unique as a pair |
| `gal_id` | 64-bit integer | Diffsky provider identifier |
| `ra`, `dec` | 64-bit float | Right ascension and declination in degrees |
| `z_true`, `z_obs` | 32-bit float | True and observed redshift |
| `mag_u`, `mag_g`, `mag_r`, `mag_i`, `mag_z`, `mag_y` | 32-bit float | Original AB magnitudes |
| `a_disk`, `b_disk`, `a_bulge`, `b_bulge`, `a_hl`, `b_hl` | 32-bit float | Half-light axes in arcseconds |
| `bulge_frac`, `log_mstar`, `p_merge`, `random_index` | 32-bit float | Bulge flux share, log stellar mass, drawn merger outcome and sampling index |
| `is_central`, `is_synthetic` | Boolean | Central and synthetic galaxy flags |
| `mag_u_obs` through `mag_y_obs` | 32-bit float | Observed AB magnitude in each band |
| `mag_u_err` through `mag_y_err` | 32-bit float | Magnitude error in each band |
| `snr`, `resolution`, `shape_noise` | 32-bit float | Signal-to-noise ratio μ, squared size ratio η and shear noise σ_γ from the observed r and i bands |
| `gold` | Boolean | Membership in the gold sample |

Harmonisation stops at a Flagship 2 row with a zero or negative flux in any band, an axis ratio above 1 for a contributing component, or a bulge fraction above 1 used for weighting. The acquired catalogue passed these checks.

### 5.2 Rubin Year 1 photometry

The `photerr.LsstErrorModel` uses `nYrObs=1`, `extendedType="auto"`, `majorCol="a_hl"`, `minorCol="b_hl"`, `sigLim=1`, `ndMode="sigLim"`, `absFlux=True` and `decorrelate=True`. The model's bands are renamed to `mag_u` through `mag_y`. The aperture axes use the flux-weighted quadrature of the disk and bulge half-light axes.

The seeds are 42 for Flagship 2 and 43 for Diffsky on patch 14, and 44 and 45 on patch 13, from the tables `[seeds.patch_14]` and `[seeds.patch_13]` of the settings. Each patch of a catalogue has a random generator of its own, which runs over consecutive batches of 250,000 rows of that patch in the stored row order. The model takes the absolute value of a negative flux. It puts a measurement below one sigma at the galaxy's own one-sigma limit for that band, with the error of the limit, 2.5 log10(2) = 0.7526 mag. A magnitude with that error is an upper limit, not a measurement. Measurements above the limit are kept as measured, and a negative flux of more than one sigma becomes a faint detection with the error of its absolute value. Both files have an observed magnitude for every row in every band. In the gold samples, 745,555 Flagship 2 and 643,945 Diffsky u magnitudes are at their limit, 17.5% and 14.9%, as are 27,539 and 24,175 in g, 963 and 1,114 in z, 72,950 and 64,950 in y, and none in r and i.

### 5.3 Lensing quantities and the gold sample

The calculation follows the mentor's `SOMZCloud/DATASET/Y1/OBSERVE.py` (Zhang et al. 2026), expressed in terms of the co-added photometry. It uses that paper's symbols: μ for the signal-to-noise ratio of the combined r and i photometry, η for the squared ratio of galaxy size to point-spread function size, and σ_γ for the shear noise. The three are stored in the columns `snr`, `resolution` and `shape_noise`. For an observed magnitude `m` with error `e`, the signal-to-noise ratio in one band is `s = 1 / (10**(0.4 * e) - 1)`. The corresponding flux and flux error in common units are `F = 10**(-0.4 * m)` and `E = F / s`. The point-spread function radius is `p = fwhm / (2 * sqrt(ln(2)))`, with full widths at half maximum of 1.02 arcsec in r and 0.99 arcsec in i from the noise model.

The galaxy's second-moment radius `R` is the flux-weighted quadrature of its disk and bulge second-moment radii. These are `1.46 * sqrt(a_disk * b_disk)` for the exponential disk and `4.66 * sqrt(a_bulge * b_bulge)` for the de Vaucouleurs bulge. Components with zero flux contribute zero. Flagship 2 gives each bulge a Sérsic index of its own in `bulge_nsersic`, and Diffsky gives none, so both catalogues use the de Vaucouleurs factor. [Decisions log](decisions_log.md)

The squared size ratio η is `r_gal**2 / r_PSF**2`, the square of the galaxy's second-moment radius before seeing divided by the square of the point-spread function's second-moment radius. Chang et al. (2013) call it the resolution. A second-moment radius is the root of the mean squared distance from the centre weighted by light. The r and i calculation uses an inverse flux-error variance weighted mean of the squared point-spread function radii. [Chang et al. (2013), equation 15](https://arxiv.org/abs/1305.0793)

Each sum below runs over r and i. The shear-noise coefficients a, b and c come from Chang et al. (2013), equation 13.

```text
snr         = sum(F / E**2) / sqrt(sum(1 / E**2))
resolution  = R**2 * sum(1 / E**2) / sum(p**2 / E**2)
shape_noise = 1.58 / sqrt(sum((s / (1 + (5.03 * p**2 / R**2)**0.39))**2))
```

The `gold` flag requires `16 < mag_i_obs < 24.1`, `0 < z_true < 3`, `snr > 10` and `resolution > 0.1`, with both lensing quantities finite. In symbols, the two cuts are μ > 10 and η > 0.1. The faint limit is the gold-sample limit, `cuts.year1_i`, and the other thresholds come from `selection` in `config/default.toml`. The flag has no cut on the shear noise. The staging follows the mentor's SOM workflow (Zhang et al. 2026): the gold sample is the input of the photometric redshift point estimates and of the redshift calibration, and the limit σ_γ < σ_ε = 0.26, `source.shape_noise_max`, is applied only later, when the source sample is defined from photometric redshifts. The column `shape_noise` holds σ_γ for every row for that step.

The limit of 0.1 on η guards against unresolved sources. Acting after the cut on μ, it removes 294,918 Flagship 2 and 8,205 Diffsky galaxies, and it leaves 4,270,875 and 4,334,772 galaxies in the two gold samples. Of these, 7.2% of the Flagship 2 galaxies and 1.4% of the Diffsky galaxies have η below 0.2, the lower end of the range of 0.2 to 43 over which Chang et al. fitted the shear-noise formula. The shear catalogues of real surveys use stricter limits, about 0.43 for HSC and 0.5 for DES in these units, with an approximate correspondence because those surveys use weighted size measurements (Mandelbaum et al. 2018, Zuntz et al. 2018 and Gatti et al. 2021).

As a check of the shear noise, the validation counts the gold galaxies with σ_γ < σ_ε. They number 3,144,525 in Flagship 2 and 3,448,130 in Diffsky. Their effective number density sums `0.26**2 / (0.26**2 + shape_noise**2)` and divides by the area in square arcminutes (Chang et al. 2013, equation 9). It is 10.828 and 11.823 per square arcminute, against the Rubin Year 1 target of 10. [LSST DESC Science Requirements Document](https://arxiv.org/abs/1809.01669)

The table gives the gold sample in each patch, with densities calculated over that patch's 32.2289 deg².

| Catalogue | Patch | Rows | Gold rows | Gold per arcmin² | Mean z_true | Gold at z_true < 0.3 |
|---|---:|---:|---:|---:|---:|---:|
| Flagship 2 | 14 | 14,324,734 | 2,136,720 | 18.416183 | 0.748727 | 307,046 |
| Flagship 2 | 13 | 14,148,660 | 2,134,155 | 18.394076 | 0.742088 | 312,340 |
| Diffsky | 14 | 9,906,507 | 2,143,017 | 18.470457 | 0.826485 | 163,693 |
| Diffsky | 13 | 10,011,313 | 2,191,755 | 18.890525 | 0.828369 | 172,436 |

The squared size ratio depends on the bulge fraction. For the same half-light radius, a pure bulge has a second-moment radius 3.2 times that of a pure disc, which gives about ten times the ratio. A stricter limit therefore selects on the bulge fraction, which differs strongly between the two catalogues. The ratio also varies as the inverse square of the seeing. The same galaxy has a ratio 1.53 times as large under the 0.80 arcsec seeing of `OBSERVE.py` as under the 0.99 arcsec i-band seeing used here.

### 5.4 Read the HDF5 files

Use the package to read the columns you need as a pandas table. Use `read_attributes` for the stored settings.

```python
import json

from manifoldcloud.catalogue.build import catalogue_path, read_attributes, read_catalogue
from manifoldcloud.core.config import resolve_data_root

path = catalogue_path(resolve_data_root(), "flagship")
columns = ["id", "z_true", "mag_i_obs", "gold"]
table = read_catalogue(path, columns=columns)
selection_settings = json.loads(read_attributes(path)["selection"])
```

With `h5py`, use the column names directly as dataset names.

```python
import h5py

with h5py.File(path, "r") as file:
    first_i_magnitudes = file["mag_i_obs"][:5]
```

With `tables_io`, request a pandas DataFrame and choose the columns and rows to load.

```python
import tables_io

first_rows = tables_io.read(
    str(path), tType="pandasDataFrame", keys=columns, slice_dict=slice(0, 5)
)
```

## Data terms

The project notes record that Flagship is distributed under CC BY-NC 3.0 IGO and asks users to cite the Flagship papers and CosmoHub. No redistribution licence has been identified for Diffsky. The Diffsky build used here is read from its author's working folder on the NERSC portal and has not been announced as a release, so its files can change. The checks of section 2 would report such a change. Check the providers' current terms before sharing any file derived from either catalogue.
