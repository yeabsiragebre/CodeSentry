"""Detector version tracking."""

import hashlib
from pathlib import Path

DB_SCHEMA_VERSION = 19


def compute_detector_hash(detection_dir: Path | None = None) -> str:
    """Compute hash of all detection code for provenance tracking.

    Hashes the sorted relative paths and contents of all .py files under
    app/detection/, with CRLF normalized to LF so Windows autocrlf doesn't
    change the hash. Skips __pycache__.

    Args:
        detection_dir: Path to detection directory, or None for default

    Returns:
        SHA256 hex digest of detection code
    """
    if detection_dir is None:
        detection_dir = Path(__file__).parent.parent / "detection"

    hasher = hashlib.sha256()

    # Find all .py files, sorted
    py_files = sorted(detection_dir.rglob("*.py"))

    for py_file in py_files:
        # Skip __pycache__
        if "__pycache__" in py_file.parts:
            continue

        # Hash relative path
        rel_path = py_file.relative_to(detection_dir)
        hasher.update(str(rel_path).encode("utf-8"))
        hasher.update(b"\0")

        # Hash file content with CRLF -> LF normalization
        content = py_file.read_bytes()
        normalized = content.replace(b"\r\n", b"\n")
        hasher.update(normalized)
        hasher.update(b"\0")

    return hasher.hexdigest()
