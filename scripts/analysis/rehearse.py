"""Reproduce the Diffsky baseline and run the three development controls.

Read verified catalogues and the published validation summary. Save the selected Diffsky rows, scalers and control predictions in a fresh directory.

    python scripts/analysis/rehearse.py --output scratch/runs/example/rehearsal
"""

from manifoldcloud.analysis.rehearse import main

if __name__ == "__main__":
    main()
