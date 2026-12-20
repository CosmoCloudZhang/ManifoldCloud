"""Run one algorithm on Diffsky with python scripts/analysis/trial.py and one of kmeans, som, umap or tsne.

The command fits the algorithm on the training galaxies, groups and scores the validation galaxies, prints the metrics and adds a row to the trial sheet. Add --help after the algorithm to see its settings.
"""

from manifoldcloud.analysis.trials import main

if __name__ == "__main__":
    main()
