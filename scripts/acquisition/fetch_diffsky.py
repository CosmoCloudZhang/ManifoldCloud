"""Acquire and verify the Diffsky shells with python scripts/acquisition/fetch_diffsky.py.

The command reads the configured local or remote shells and writes Parquet files, filter curves and checksums to the data root. Verification checks those products offline.
"""

from manifoldcloud.acquisition.fetch_diffsky import main

if __name__ == "__main__":
    main()
