"""Select one algorithm checkout at process start. Switching requires restart."""
import os
from pathlib import Path
import sys

ALGORITHM_ROOT = Path(os.environ.get('DEALPILOT_ALGORITHM_DIR',
    str(Path(__file__).resolve().parent.parent / 'DealPilot-Algorithm'))).expanduser().resolve()
if not (ALGORITHM_ROOT / 'dealpilot_algorithm' / 'workflow.py').is_file():
    raise RuntimeError('Algorithm checkout not found: %s; set --algorithm-dir' % ALGORITHM_ROOT)
sys.path.insert(0, str(ALGORITHM_ROOT))
from dealpilot_algorithm.contracts import API_VERSION
if API_VERSION != 1:
    raise RuntimeError('Unsupported algorithm API version: %s; backend requires version 1' % API_VERSION)
