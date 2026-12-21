"""The redshift calibration that every map and cell rule shares.

features.py builds the 27 photometric features and scales them with one set of constants.
split.py divides Diffsky into training, validation and held-out galaxies.
scoring.py predicts redshifts from groups and computes the metrics of the comparison.
fits.py fits an algorithm, places new galaxies and saves the fit with its feature scaling.
trials.py runs one configuration of an algorithm and records it in a trial sheet.
calibration.py turns cell assignments into the predicted redshift distribution of a target sample.
metrics.py evaluates a prediction against a Diffsky holdout when available.
maps.py fits and saves UMAP, openTSNE and Somoclu models.
records.py saves arrays and learns k-means cells.
development.py selects paired Diffsky samples and features for notebook experiments.
experiments.py separates map fitting from cell and neighbour predictions.
laptop.py saves a shared sample and reopens UMAP coordinates without refitting.
diagnostics.py displays map geometry, calibration support and paired scores.
"""
