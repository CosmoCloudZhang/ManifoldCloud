# Comparing maps interactively on Diffsky

Open the [experiment notebook](../notebooks/analysis/experiments.ipynb) in the ManifoldConda environment from the repository root.

```bash
conda activate ManifoldConda
jupyter lab notebooks/analysis/experiments.ipynb
```

Choose **Run All**. In laptop mode, the notebook opens the saved UMAPs for one block, displays an interactive map and evaluates 35-neighbour predictions. A new block with no saved map loads the prepared catalogue and waits for a training button. For the original small SOM and direct-neighbour comparison, change `mode` to `"quick"` in section 1. Run from that cell to the end after changing mode or block.

## Laptop UMAP

**Use 300,000 unlabelled Diffsky gold galaxies for one fit.** The same 277,112 calibration galaxies and 50,000 validation galaxies are placed afterwards. Three disjoint training blocks use offsets 0, 300,000 and 600,000 in the ordered development pool. Each draws from both patches and keeps the original sampling density. Fit a new scaler on each block. Avoid adding extra rare galaxies to the main sample, as oversampling changes the local neighbourhoods that UMAP learns.

| Goal | How to proceed |
|---|---|
| Learn the controls | Switch to quick mode for a 20,000-galaxy trial. Treat comparisons within that mode separately because the labelled samples are smaller. |
| Explore the reference map | Use laptop mode and block 0. Start with 3D. Select a pair of components and colour the view by density, photometry or labelled redshift. Switch to 2D for a paired comparison. |
| Adjust prediction resolution | Use section 4. Try 4,096 and 8,192 k-means cells or 15, 35 and 70 nearest calibration galaxies. A 3D prediction uses all three coordinates regardless of the visible pair. |
| Check sensitivity to the fit sample | Repeat the same configuration in blocks 1 and 2. Use the example in section 6 to compare scores on identical validation galaxies with one common sparse mask. Map axes can rotate or rearrange between fits. |
| Change graph settings | Use the UMAP button in section 3 or the command below. Re-run the explorer and resolution dropdown after adding a fit. The notebook keeps each set of coordinates. |

### Why this size?

For an unbiased sample of 300,000, a population occurring once per 10,000 has about 30 expected members. At one per 100,000 the expectation falls to three. Under independent draws the chance of missing the latter is about 5%. An exact calculation for a finite catalogue uses sampling without replacement. Even when present, three examples give little information about a population's internal variation.

Check representativeness against the **eligible training pool**, excluding calibration, validation and confirmation galaxies. Compare patch fractions, all 27 marginal distributions, detection patterns and both tails of the magnitude and colour distributions. Also compare distances from fixed, disjoint photometric probes to the closest training examples. For these checks use one common scaling across sizes. Evaluate the redshift predictions separately. Data from three blocks of the same two patches cannot measure variation between skies or establish coverage of Flagship.

### Training outside Jupyter

Use one command at a time in ManifoldConda. A separate process releases the graph and optimisation workspace when it exits. These settings use 30 Euclidean graph neighbours, minimum distance 0.1, a start from the first principal components, 200 epochs, seed 3 and the anchored placement convention in 50,000-row batches. For a first check of another setting, use `--n-neighbors`, `--min-dist`, `--metric` or `--seed`. Larger neighbourhoods can need considerably more memory.

```bash
python scripts/analysis/train_umap.py --block 0 --dimensions 3
python scripts/analysis/train_umap.py --block 0 --dimensions 2
python scripts/analysis/train_umap.py --block 1 --dimensions 3
python scripts/analysis/train_umap.py --block 2 --dimensions 3
```

[The laptop helper](../manifoldcloud/analysis/laptop.py) writes private arrays under `scratch/notebook/umap/block-0/` and similarly for the other blocks. Keep the whole folder together. One shared `sample.npz` contains ordered IDs, photometry, scaling and the two labelled redshift arrays. Each `umap-*.npz` contains settings, original timings, the native training coordinates and the two disjoint transforms. There are no training redshifts. At these sizes the shared sample occupies about 136 MiB and each additional map about 5 MiB in 2D or 7 MiB in 3D. The notebook can reopen them without reading the source catalogue or loading a pickled model.

```python
from manifoldcloud.analysis.laptop import laptop_directory, open_umaps
from manifoldcloud.analysis.diagnostics import plot_umap

maps = open_umaps(laptop_directory(0))
print(list(maps))
positions = next(iter(maps.values()))
plot_umap(positions, population="fit", colour="g-r")
```

The loader checks the shared sample and its correspondence to each map. Source or library changes can trigger a fresh fit when training is requested explicitly. Opening the folder only reads the saved results. Choose a separate folder for new inputs. To place galaxies from a new catalogue, save the fitted model and its scaler in a dedicated training run using the model API below.

## Start with a question

| Question | Change | Hold fixed | Inspect |
|---|---|---|---|
| Did the SOM settle? | 10, 20, 30, 40, 50 epochs, each from the same PCA start | Fit rows, map size, topology, initial and final radius | Paired score changes, prototype distance, adjacency error and training time |
| Did the extra coordinate help? | UMAP 2D and 3D | Fit and placement settings, calibration IDs, two or more partitions and a fixed neighbour count | Per-galaxy differences overall and for the same rare photometry |
| How fine can this projection be? | K from 1,024 to 32,768 and independently k from 15 to 70 | A single projection and the labelled pool | Occupied and effective cells, calibration counts seen by validation galaxies, coverage and score |
| Does more photometry help? | Nested fit prefixes, then disjoint blocks | Calibration and validation IDs, input features, algorithm settings | Same validation score and sparse mask at each size |
| Are the labels the limiting factor? | Calibration count on the same fit | Validation IDs, fixed cell boundaries for a pure label test | Missing support, singleton fraction and error in the tails |
| Does placement blur local structure? | t-SNE placement perplexity and iterations | Fit perplexity, dimensions, solver, seeds, training IDs | Score on new galaxies and neighbour overlap in original feature space |

For **fixed cell boundaries**, use a single trial's `reference_labels` and `target_labels`. Evaluate prefixes of the reference labels and corresponding calibration redshifts using `metrics.evaluate`. Changing calibration size in the loader and refitting k-means also changes the partition. For UMAP the transform batch composition can matter as well.

## Which rows enter a fit?

[development.py](../manifoldcloud/analysis/development.py) selects Diffsky gold by the stored sampling index, breaking ties by signed galaxy ID. The fit starts at 0.01 and ends before 0.80. Above that boundary we reserve a confirmation sample. The original, separately permuted calibration and validation samples below 0.008 and in [0.008, 0.01) supply the first labelled rows. Extra labels come from alternate ranks at the high end of the remaining fit pool. The loader rejects overlapping requests. It reads redshifts only for the two labelled sets. The fit scaler is recomputed for each training block.

Use these sizes as starting points. Large examples require the original two-patch files. A student can change one count at a time subject to disjoint membership.

| Use | Fit | Calibration | Validation |
|---|---:|---:|---:|
| Notebook controls | 20,000 | 34,639 | 8,698 |
| First comparison of December | 50,000 | 34,639 | 8,698 |
| Compare map capacity | 50,000 or 200,000 | 277,112 | 50,000 |
| Laptop UMAP, per block | 300,000 | 277,112 | 50,000 |
| Half of Diffsky gold | 2,167,386 | 277,112 | 50,000 |

The half-sample design makes it possible to measure placement on new galaxies. Fitting every gold galaxy would include calibration and validation photometry and consume the reserve. For a final full-reference fit, lock the development choices first and specify which coordinates to use for galaxies seen during training. If measuring behaviour on unseen galaxies is still required, use external validation or held-out folds. Treat in-sample embedding coordinates and out-of-sample transforms as distinct placement rules.

A small random sample can miss a rare population. If exactly four members occur in the full catalogue, a random half misses all four with probability close to 1/16. Doubling a fit helps only if the population exists in Diffsky. Before transfer, separately check overlap using photometry and retain an explicit unsupported category. A Diffsky-only score cannot measure a difference between the catalogues' conditional redshift distributions.

## Three operations in Python

```python
from manifoldcloud.analysis.development import load_development
from manifoldcloud.analysis.experiments import compare, project, score_cells, score_neighbours
from manifoldcloud.analysis.maps import UMAPConfig
from manifoldcloud.core.config import REPOSITORY, resolve_data_root

data = load_development(resolve_data_root() / "catalogue" / "diffsky.hdf5")
config = UMAPConfig(n_components=3, n_neighbors=30, min_dist=0.1, anchor=True)
xy = project(data, config, cache=REPOSITORY / "scratch" / "notebook" / "positions")
trials = {
    "K=1024": score_cells(xy, 1024, algorithm="tree"),
    "K=4096": score_cells(xy, 4096, algorithm="tree"),
    "35-NN": score_neighbours(xy, k=35),
}
table = compare(trials, baseline="K=1024")
```

1. **Load.** Choose `all` for six observed magnitudes, six errors and 15 pairwise colours. These 27 columns contain redundant information. Try `adjacent`, `i+adjacent` and `i+relative` to change the weight of brightness, colours and errors. Standardisation rescales each column using only the fit sample. Compare raw and standardised colours separately. See the [SOM literature review](som_literature.md).
2. **Project.** [maps.py](../manifoldcloud/analysis/maps.py) stores the fitted model and the placement convention. [experiments.py](../manifoldcloud/analysis/experiments.py) caches the positions under a digest of ordered IDs, photometry, scaling, feature names, configuration, batch size, source and library versions. Labels are excluded. The cache includes SOM prototypes for distance checks. For deployment, use `fit_map` and `save_map` separately and keep the scaler, feature names and order. Load only trusted model files.
3. **Predict.** A SOM uses native cells. Continuous maps accept k-means or a uniform empirical distribution from k neighbours. Direct kNN uses Euclidean distance in the feature space. The projection metric affects learning and placement. The downstream rule uses Euclidean distance in the coordinates. Repartitioning calls no manifold trainer.

### SOM

Start with the original 32 × 32 rectangular planar map as a control. Compare 64 × 64 with enough calibrators, then consider 96 × 96 and 128 × 128. Use the same linear schedule from a radius of half the side to one. The Gaussian width coefficient is 0.5. Somoclu uses complete batch epochs. A 10-epoch checkpoint inside a 50-epoch schedule has a different radius from a completed 10-epoch run. Compare complete schedules. A larger catalogue increases the work per epoch and can reduce sampling variation. It need not increase the number of prototype updates needed.

For a rectangular map, `distance, disconnected = som_geometry(projection)` gives two diagnostics per validation galaxy. Mean distance is quantisation error. The disconnected fraction measures how often the first two winners fail to share an edge or corner, counting wrapped neighbours on a toroid. Both can change independently of redshift loss. Keep the feature scaling fixed for distance comparisons.

**Hexagonal caveat.** The installed Somoclu 1.7.6 neighbourhood does not always match the adjacent cells on a regular staggered diagram. Its [C++ distance code](https://github.com/peterwittek/somoclu/blob/master/src/mapDistanceFunctions.cpp#L50-L75) applies a half-cell shift to an unsigned horizontal separation. A small basis-vector probe gave asymmetric adjacent rows. The plot is a schematic of cell indices. The notebook permits exploratory hexagonal fits and reports their predictive scores. It withholds the rectangular adjacency diagnostic. Verify the geometry independently before interpreting a topology comparison.

### UMAP

Keep the original control at `n_neighbors=30`, `min_dist=0.1`, Euclidean, 200 epochs, spread one, learning rate one, fit seed 3 and transform seed 42. For a dimension test use the same graph settings, input IDs and batch protocol in 2D and 3D. Set `anchor=True` to append the first fit row to each transform, then discard its output. This stabilises the maximum weight in the transform graph. Approximate neighbour searches can still vary. Use `anchor=False` to reproduce the first fits of December.

Try (30, 0) and (70, 0) in that order to separate packing from neighbourhood size. Change the metric in its own comparison. [Ashmead et al., Appendix A](https://arxiv.org/html/2512.09032v2) motivate a 3D Manhattan experiment with 70 neighbours and zero minimum distance. Their inputs include infrared bands, their embedding used all photometric sources and they predict a point redshift from 15 nearby labels. Our six-band transfer problem uses a distribution and places new galaxies. The literature result supplies a hypothesis to test.

Large graph fits need a separate memory budget. At 2,167,386 rows, 27 float32 columns alone take 223 MiB. A dense table of 30 32-bit neighbour IDs and 30 float32 distances adds 496 MiB. At 70 neighbours it adds 1,158 MiB. Full gold doubles those figures. They exclude the input loader, search index, graph symmetrisation, optimiser, temporary copies and the rest of the Python process. Measure peak usage before increasing the fit size. Keep graph and query caches private.

### t-SNE

The original 2D openTSNE control uses PCA, perplexity 30, early exaggeration 12 for 250 iterations, then 500 ordinary iterations and seed 5. Automatic learning rates are the fit count divided by each phase's exaggeration. Placement uses a median start, perplexity 5, 250 steps at 0.1 and exaggeration 1.5. Changing placement perplexity can also change the number of points used in the median start. Inspect `projection.settings["resolved"]`. Compare 2D and 3D with Barnes–Hut in both if isolating dimensionality. The automatic wrapper uses FFT in 2D and Barnes–Hut in 3D. Re-run a shortlisted map with another seed before trusting small differences.

### Reading a comparison

- **Conditional loss** averages squared CDF errors within each validation galaxy across 59 interior thresholds, then averages over galaxies. Smaller values are better. The baseline difference and standard error use matched rows. They describe only validation-row variation conditional on the trained map, labels and partition. Independent fit blocks, partition seeds, calibration resamples and new skies test different sources of uncertainty.
- **Population error** uses all reference redshifts with their predicted weights. Inspect the signed mean bias and the maximum and integrated CDF gaps in `trial.summary`. These can be small even when errors for individual galaxies are large.
- **Resolution** has several meanings. Compare equal nominal cell counts for a control. Also examine a freely chosen range of K, the effective number of occupied cells (reciprocal sum of squared occupancy fractions), support quantiles and the fraction of targets with zero or one label. If any target lacks support, full scores stay unavailable. Fixed k lookup provides a second control over label count.
- **Fast k-means** uses one seeded random start and exact tree assignment at each Lloyd step. Empty centres remain at their last location. Both samples are reassigned to the final centres. A positive `last_changed_fraction` means assignments were still moving at the iteration cap. Recheck with a higher cap and different seeds. For small K `algorithm="lloyd"` uses three k-means++ starts and seed 42.
- **Tails** use the largest tenth-neighbour distances in the original chosen photometry among a fixed 10,000 calibration galaxies. Define the mask once and reuse it across methods. Also examine magnitude, detection patterns, redshift tails on validation only and each sky patch. Sparse photometry is an imperfect indicator of rare spectral types.
