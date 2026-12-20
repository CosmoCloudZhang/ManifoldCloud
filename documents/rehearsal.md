# Rehearse redshift calibration on Diffsky

Use the ManifoldConda environment from the repository root with both verified catalogues and the saved validation summary. These commands use the two-patch development design. The checks expect the original sample counts. They never require the individual Flagship 2 redshifts.

For interactive changes to sample sizes, feature sets, training schedules and prediction rules, use the [experiment notebook](../notebooks/analysis/experiments.ipynb) and [experiment guide](experiments.md). The commands here retain their original settings.

## Run the controls

Choose a new private run directory. The programs refuse to overwrite a run, including a failed one. Keep the saved arrays, fitted states and source snapshots local.

```bash
conda activate ManifoldConda
export OMP_NUM_THREADS=8 NUMBA_NUM_THREADS=1
export OPENBLAS_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 MKL_NUM_THREADS=1
run="scratch/runs/$(date +%Y%m%d_%H%M%S)_diffsky"
python -m pytest -q tests/analysis &&
python scripts/analysis/rehearse.py --output "$run/rehearsal"
```

Use `--data-root` to select another catalogue root and `--validation` for a different copy of the original validation summary beside its manifest. The program checks input identities, sample membership, column order, colour identities, rank and scaling. It then verifies the full Diffsky mean and empirical distribution under a single cell. The Flagship count determines the size of the comparison population. The Flagship photometry check uses only identifiers, the gold mask, patch, sampling index and the twelve observed magnitude and error columns.

All development samples come from gold galaxies. The provider key is `gal_id` for Diffsky and the pair `(halo_id, galaxy_id)` for Flagship 2. Break ties in the stored sampling index with these keys.

| Purpose | Selection in the sampling index | Rows |
|---|---|---:|
| Diffsky calibration and cell construction | Below 0.008 | 34,639 |
| Diffsky holdout | From 0.008 up to 0.01, excluding 0.01 | 8,698 |
| Diffsky map and scaler fit | First rows in [0.01, 0.80), ordered by index then ID | 20,000 or 50,000 |
| Separate Diffsky placement queries | Next 50,000 rows after reserving the first 200,000 in that pool | 50,000 |
| Flagship photometry check | Below 0.01 | 42,815 |

Each map size has one scaler learned from its own nested Diffsky fit rows. Every method at that size uses identical constants. Direct k-means uses the 20,000-row scaler. The development one-cell control and both direct k-means controls use the same calibration and holdout rows.

## Run a pilot

Continue after the controls pass. Each pilot reads the saved Diffsky inputs and its scaler, verifies their hashes and checks the fit IDs. Run one method at a time. This example stops at the first error.

```bash
(
    set -e
    for size in 20000 50000; do
        for method in umap opentsne somoclu; do
            python scripts/analysis/pilot.py --rehearsal "$run/rehearsal" \
                --output "$run/fit$size/$method" --method "$method" --fit-size "$size"
        done
    done
)
```

UMAP and openTSNE use 1,024 centres learned on the projected calibration sample. The SOM uses its 32 × 32 native prototypes. The holdout measures the effect of those choices within Diffsky. The conditional score averages squared cell CDF errors against the holdout indicator at 59 thresholds from 0.05 to 2.95. Smaller values indicate lower error. The population CDF gaps use every distinct redshift. The 60 histogram bins serve only for plots.

## Baseline configurations

The [map constructors](../manifoldcloud/analysis/maps.py) fit **Diffsky photometry only**. Each row has six observed magnitudes, their six errors and all fifteen earlier-minus-later colours. Standardise each column with its own Diffsky fit mean and population standard deviation in float64. Pass float32 features to the three map algorithms. Each method places the 34,639 calibration rows and the 8,698 validation rows in separate calls. Redshifts enter at calibration and evaluation.

| Method and version | Fit | Placement of new rows |
|---|---|---|
| Somoclu 1.7.6 | 32 × 32 rectangular planar grid without wrapping. PCA initialisation with seed 42. Gaussian neighbourhood without compact truncation, width coefficient 0.5. Ten epochs with radius 16 to 1 and scale arguments 0.1 to 0.01, both linear. CPU, eight threads. | Assign the nearest of 1,024 prototypes in 27-dimensional Euclidean distance. Keep the first row-major index in a tie. Grid coordinates play no part in this distance. |
| umap-learn 0.6.0 | Two dimensions, Euclidean input and output, 30 neighbours, minimum distance 0.1, spread 1, spectral start, 200 epochs, initial learning rate 1, five negative samples, fit seed 3. NNDescent, compatibility layout, one worker. | Transform seed 42. The explicit epoch count gives 66 projection epochs with initial learning rate 0.25. Save the exact order and batch lengths because each call uses its own maximum graph weight. |
| openTSNE 1.0.4 | Two dimensions, Euclidean distance, PCA start, perplexity 30, seed 5. Fit 250 iterations at exaggeration 12 and 500 at 1. FFT with eight workers. Annoy searches 90 neighbours using 50 trees built serially. | Centre the bounding box and prepare the FFT grid first. Transform with perplexity 5, median initialisation, 250 iterations, learning rate 0.1 and exaggeration 1.5. No early exaggeration during placement. |

The openTSNE fit uses automatic learning rates. In this version the rate equals the fit count divided by that phase’s exaggeration. The 20,000-row fit therefore uses 1,666.67 then 20,000, and the 50,000-row fit uses 4,166.67 then 50,000. The transform requests up to 25 neighbours for the median. At perplexity 5 the installed affinity implementation returns only 15, so the median uses 15. This initialises a position and does not select galaxies for redshift calibration.

The [partition routine](../manifoldcloud/analysis/records.py) uses float64 coordinates, k-means++ initialisation, Lloyd updates, three starts, seed 42 and one thread. The two projected maps have separate sets of 1,024 centres. Direct k-means uses 64 and 256 centres on the 27 standardised features. All three k-means partitions use calibration rows to learn centres. The native SOM learns prototypes from map-fit rows. This distinction matters when comparing how often a target lands in an empty calibration cell.

## Read the results

Each directory has a `manifest.json`. Use a run only when its status is `complete`. Check the recorded software versions and thread counts when replaying. The archive `source.zip` captures the local implementation including uncommitted changes. Only load a `state.pkl` produced by a trusted local run.

- `rehearsal/one_cell.npz` holds the full Diffsky control. The development controls live under `k1`, `k64` and `k256` in the rehearsal directory.
- `validation/summary.json` reports the paired Diffsky holdout scores for a pilot. The sibling `prediction.npz` contains the assignments, IDs, counts, weights and exact empirical CDF steps. Unsupported target IDs are saved explicitly. A positive uncovered fraction gives bounds on the population mean and prevents a full score.
- `stability.json` compares the same 50,000 queries in one call, after reloading the map, in five equal calls, with the last call split into 9,872 and 128, and in a new order restored to the original IDs. Both the calibration and the centres stay fixed. Differences in the population mean and CDF measure the impact of assignment changes.

These are engineering checks on one simulation. The results cannot establish transfer accuracy on Flagship 2 or a stable preference between methods.
