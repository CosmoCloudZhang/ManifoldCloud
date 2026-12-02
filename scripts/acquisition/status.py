"""Report what has been acquired with python scripts/acquisition/status.py.

The command checks the raw catalogue files and manifests in the data root and prints the verification results.
"""

from manifoldcloud.acquisition.status import main

if __name__ == "__main__":
    main()
