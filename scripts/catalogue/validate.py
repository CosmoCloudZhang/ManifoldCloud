"""Validate the combined HDF5 catalogues with python scripts/catalogue/validate.py.

The command reads the combined files and the Diffsky depth and filter inputs, then writes a JSON summary and diagnostic figures to outputs/ or to the folder named by --outputs.
"""

from manifoldcloud.catalogue.validate import main

if __name__ == "__main__":
    main()
