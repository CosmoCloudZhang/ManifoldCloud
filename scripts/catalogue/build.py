"""Build the combined HDF5 catalogues with python scripts/catalogue/build.py.

The command reads verified raw Parquet files, applies harmonisation, noise and selection, and writes the combined HDF5 files and a manifest in the data root.
"""

from manifoldcloud.catalogue.build import main

if __name__ == "__main__":
    main()
