"""Repository scanner for GitHub secret detection.

This package provides repository scanning functionality that integrates
the GitHub API client (V1.1) with the V0 detection engine.
"""

from app.scanner.models import (
    FailureCategory,
    ScanConfig,
    ScanFinding,
    ScanRun,
    ScanStatistics,
    ScanStatus,
)
from app.scanner.scanner import RepositoryScanner

__all__ = [
    "RepositoryScanner",
    "ScanConfig",
    "ScanRun",
    "ScanFinding",
    "ScanStatistics",
    "ScanStatus",
    "FailureCategory",
]
