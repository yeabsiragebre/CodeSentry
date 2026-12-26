"""Tests for detector version tracking."""

import tempfile
from pathlib import Path

from app.storage import versions


def test_same_content_same_hash():
    """Test same content gives same hash."""
    with tempfile.TemporaryDirectory() as tmpdir:
        detection_dir = Path(tmpdir) / "detection"
        detection_dir.mkdir()

        (detection_dir / "module.py").write_text("def func(): pass\n")

        hash1 = versions.compute_detector_hash(detection_dir)
        hash2 = versions.compute_detector_hash(detection_dir)

        assert hash1 == hash2


def test_different_content_different_hash():
    """Test one-byte change gives different hash."""
    with tempfile.TemporaryDirectory() as tmpdir:
        detection_dir = Path(tmpdir) / "detection"
        detection_dir.mkdir()

        (detection_dir / "module.py").write_text("def func(): pass\n")
        hash1 = versions.compute_detector_hash(detection_dir)

        (detection_dir / "module.py").write_text("def func(): fail\n")
        hash2 = versions.compute_detector_hash(detection_dir)

        assert hash1 != hash2


def test_crlf_lf_same_hash():
    """Test CRLF and LF give same hash."""
    with tempfile.TemporaryDirectory() as tmpdir:
        dir1 = Path(tmpdir) / "detection1"
        dir1.mkdir()
        dir2 = Path(tmpdir) / "detection2"
        dir2.mkdir()

        # LF version
        (dir1 / "module.py").write_bytes(b"def func():\n    pass\n")

        # CRLF version
        (dir2 / "module.py").write_bytes(b"def func():\r\n    pass\r\n")

        hash1 = versions.compute_detector_hash(dir1)
        hash2 = versions.compute_detector_hash(dir2)

        assert hash1 == hash2


def test_pycache_ignored():
    """Test __pycache__ files are ignored."""
    with tempfile.TemporaryDirectory() as tmpdir:
        detection_dir = Path(tmpdir) / "detection"
        detection_dir.mkdir()
        pycache = detection_dir / "__pycache__"
        pycache.mkdir()

        (detection_dir / "module.py").write_text("def func(): pass\n")
        hash1 = versions.compute_detector_hash(detection_dir)

        # Add pycache file
        (pycache / "module.cpython-313.pyc").write_bytes(b"fake bytecode")
        hash2 = versions.compute_detector_hash(detection_dir)

        assert hash1 == hash2


def test_real_detection_hash_stable():
    """Test running on real app/detection twice gives same hash."""
    hash1 = versions.compute_detector_hash()
    hash2 = versions.compute_detector_hash()

    assert hash1 == hash2
    assert len(hash1) == 64


def test_db_schema_version():
    """Test DB_SCHEMA_VERSION constant."""
    assert versions.DB_SCHEMA_VERSION == 19
