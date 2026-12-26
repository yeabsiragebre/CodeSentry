"""Initial test suite for CodeSentry.

This test suite verifies the basic project setup and module imports.
Actual secret detection tests will be added in future versions.
"""

import sys
from pathlib import Path

# Add project root to path for imports
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))


def test_project_imports():
    """Verify that the main application modules can be imported."""
    import app
    import app.detection
    from app.detection import candidates, features, scorer

    assert app is not None
    assert app.detection is not None
    assert candidates is not None
    assert features is not None
    assert scorer is not None


def test_placeholder():
    """Placeholder test to verify pytest is working correctly."""
    assert True
    assert 1 + 1 == 2
