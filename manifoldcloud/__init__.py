"""Tools for the ManifoldCloud photometric-redshift project.

core         settings, logging and provenance shared by every module
acquisition  retrieval of the Flagship 2 and Diffsky catalogues
catalogue    the mentor's reference preparation for both full catalogues

The catalogue package converts columns and units, models Rubin Year 1 photometry, applies the lensing selection, writes the combined HDF5 files and compares their contents.
"""
