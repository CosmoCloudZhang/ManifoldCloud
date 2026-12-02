"""Make and verify raw catalogue samples with python scripts/acquisition/sample.py.

The command reads verified local raw catalogues and writes the two sample Parquet files, a README and a manifest under sample/ in the data root.
"""

from manifoldcloud.acquisition.sample import main

if __name__ == "__main__":
    main()
