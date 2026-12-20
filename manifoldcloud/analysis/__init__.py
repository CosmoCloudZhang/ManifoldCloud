"""The redshift calibration that every map and cell rule shares.

features.py builds the 27 photometric features and scales them with one set of constants.
calibration.py turns cell assignments into the predicted redshift distribution of a target sample.
samples.py selects the development subsets by provider ID and sampling index.
metrics.py evaluates a prediction against a Diffsky holdout when available.
maps.py fits and saves UMAP, openTSNE and Somoclu models.
records.py keeps the inputs, settings and predictions for each run.
rehearse.py verifies the catalogues and runs the Diffsky controls.
pilot.py compares repeated placements on a fixed map.
development.py selects paired Diffsky samples and features for notebook experiments.
experiments.py separates map fitting from cell and neighbour predictions.
laptop.py saves a shared sample and reopens UMAP coordinates without refitting.
diagnostics.py displays map geometry, calibration support and paired scores.
"""
