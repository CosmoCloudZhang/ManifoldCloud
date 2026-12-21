# Comparing algorithms on Diffsky

This guide defines how k-means, the SOM, UMAP and t-SNE are compared: which galaxies each step uses, how a redshift is predicted and what every metric means.

## Three parts of Diffsky

The 4,334,772 gold galaxies of Diffsky are ranked by `random_index`, with `gal_id` breaking ties, and cut at 25% and 50% ([split.py](../manifoldcloud/analysis/split.py)).

| Part | Galaxies | Use |
|---|---:|---|
| Training | 1,083,693 | An algorithm is fitted on these. |
| Validation | 1,083,693 | These are grouped by the fitted algorithm. They supply the redshifts of the groups and are scored, in five folds. |
| Held out | 2,167,386 | Not used on Diffsky alone. Later they supply the redshifts of the groups when Flagship 2 is scored. |

A trial takes the first 100,000 training and 300,000 validation galaxies. A larger trial contains the smaller one, and each galaxy keeps its fold.

## From a group to a redshift

1. The algorithm puts every validation galaxy in a group, from its 27 photometric features. Supervised UMAP also uses the redshifts of the training galaxies while it is fitted.
2. A galaxy takes the redshifts of the labelled galaxies in its group. They come from the other four folds, so a galaxy never contributes to its own prediction. These redshifts, with equal weight, form its p(z).
3. The point estimate z_p is their median.
4. The predicted n(z) of the sample is the average of all p(z).

k-means and the SOM make their own groups. For UMAP and t-SNE the groups are k-means cells on the coordinates of the validation galaxies.

## Metrics

Δ = (z_p − z_true) / (1 + z_true) is the scaled error of one galaxy. A positive value means that the redshift is overestimated.

| Metric | Definition | Best value |
|---|---|---|
| Median bias | Median of Δ | 0 |
| Mean bias | Mean of Δ | 0 |
| σ_NMAD | 1.4826 × median of \|Δ − median(Δ)\| | 0 |
| Outliers | Share of galaxies with \|Δ\| > 0.15 | 0 |
| CRPS | Mean over galaxies of ∫ (F(t) − H(t))² dt. F is the cumulative p(z), and H steps from 0 to 1 at z_true. In units of redshift | 0 |
| CDE loss | Mean over galaxies of ∫ p(z)² dz − 2 p(z_true), with p(z) in bins of 0.05 from 0 to 3 | Lower, so more negative |
| PIT distance | PIT is the share of p(z) below z_true. The metric is the largest gap between its distribution and a uniform one | 0 |
| Inside 68% | Share of galaxies with a PIT between 0.16 and 0.84 | 0.68 |
| n(z) mean difference | Mean of the predicted n(z) minus the mean true redshift | 0 |
| n(z) gap | Largest gap between the cumulative predicted and true n(z) | 0 |

For labels x, CRPS is the mean of \|x − z_true\| minus half the mean of \|x − x′\| over all pairs of labels. Labels 0.4, 0.5 and 0.9 with z_true = 0.5 give 0.056.

The median bias and σ_NMAD are computed by RAIL's library `qp`. RAIL's outlier rate uses another cut, the larger of 0.06 and three times its quartile scatter, so its values differ from the share beyond 0.15.

**What can rank algorithms.** Inside Diffsky the labelled and the scored galaxies come from the same population. The median bias, the PIT and the n(z) are then right for any grouping, even for one group that holds every galaxy. They catch mistakes, such as labels from galaxies that a supervised fit has already seen, but they cannot say which algorithm is better. CRPS, σ_NMAD, outliers and CDE loss can. On another simulation all of them carry information.

## Run a trial

```bash
python scripts/analysis/trial.py kmeans --groups 1024
python scripts/analysis/trial.py som --side 32 --epochs 30
python scripts/analysis/trial.py umap --dimensions 2 --neighbours 30 --min-dist 0.1
python scripts/analysis/trial.py umap --dimensions 2 --label-weight 0.5
python scripts/analysis/trial.py tsne --dimensions 2 --perplexity 30
```

Each command prints the metrics and adds a row to `scratch/trials/trial_sheet.csv`. Write what you expect before the run with `--expected "…"`. UMAP and t-SNE are scored with 1,024 to 16,384 groups, and the row records the count with the lowest CRPS. `--full` uses the whole training and validation parts.

The same steps in Python:

```python
from manifoldcloud.analysis.maps import UMAPConfig
from manifoldcloud.analysis.split import load_split
from manifoldcloud.analysis.trials import record, run_trial
from manifoldcloud.core.config import resolve_data_root

split = load_split(resolve_data_root() / "catalogue" / "diffsky.hdf5")
trial = run_trial(split, UMAPConfig(min_dist=0))
print(trial.table)
record(trial, expected="Tighter clumps, less scatter", learned="")
```

## Keep a fit

A large fit can take more than an hour, so save it. The file holds the fitted algorithm together with its settings and the scaling of its features:

```python
from manifoldcloud.analysis.fits import fit_algorithm, load_fit, save_fit

fit = fit_algorithm(split, UMAPConfig(min_dist=0))
save_fit(fit, "umap.pkl")
trial = run_trial(split, UMAPConfig(min_dist=0), fit=load_fit("umap.pkl"))
```

New galaxies from any catalogue are placed with `fit.place(fit.scale(features))`, where `features` come from `build_features`. The scaling is that of the training galaxies. Open only files that you saved yourself, with the same package versions.

## Older samples

The [experiment notebook](../notebooks/analysis/experiments.ipynb) and its [guide](experiments.md) use the samples of December 2026, which were chosen before this split. Use them to explore a saved UMAP, and the trial command for any number that enters the comparison.
