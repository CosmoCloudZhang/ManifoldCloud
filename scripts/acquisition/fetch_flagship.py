"""Acquire and verify Flagship with python scripts/acquisition/fetch_flagship.py.

The command uses the configured catalogue columns and sky box. Acquisition writes queries, Parquet results and a manifest to the data root. Verification checks the saved results offline.
"""

from manifoldcloud.acquisition.fetch_flagship import main

if __name__ == "__main__":
    main()
