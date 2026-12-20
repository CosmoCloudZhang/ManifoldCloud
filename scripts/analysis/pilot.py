"""Run one map fit and its Diffsky placement checks.

Read a completed rehearsal. Save a fitted map, holdout predictions and repeated placements of the same queries in a fresh directory.

    python scripts/analysis/pilot.py --rehearsal scratch/runs/example/rehearsal --method umap --fit-size 20000 --output scratch/runs/example/fit20000/umap
"""

from manifoldcloud.analysis.pilot import main

if __name__ == "__main__":
    main()
