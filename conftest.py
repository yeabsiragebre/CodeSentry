"""Root conftest.py to ensure project root is in sys.path for pytest."""

import sys
from pathlib import Path

# Add project root to sys.path for both pytest and python -m pytest
project_root = Path(__file__).parent
if str(project_root) not in sys.path:
    sys.path.insert(0, str(project_root))
