"""Tests for leak checker."""

import json

from scripts.seeded_repo.leak_check import load_canaries, scan_file


def test_full_value_hit(tmp_path):
    """Full-value hit is detected."""
    canaries = {"TEST01": "secret_value_12345"}
    manifest = {"TEST01": {"provider": "generic"}}

    test_file = tmp_path / "test.txt"
    test_file.write_text("This file contains secret_value_12345 in it.")

    hits = scan_file(test_file, canaries, manifest)

    assert len(hits) == 1
    assert hits[0]["case_id"] == "TEST01"
    assert hits[0]["match_type"] == "full"


def test_prefix_12_hit(tmp_path):
    """12-character prefix hit is detected."""
    canaries = {"TEST01": "secret_value_12345"}
    manifest = {"TEST01": {"provider": "generic"}}

    test_file = tmp_path / "test.txt"
    test_file.write_text("This file contains secret_value prefix.")

    hits = scan_file(test_file, canaries, manifest)

    assert len(hits) == 1
    assert hits[0]["case_id"] == "TEST01"
    assert hits[0]["match_type"] == "prefix_12"


def test_suffix_12_hit(tmp_path):
    """12-character suffix hit is detected."""
    canaries = {"TEST01": "secret_value_12345"}
    manifest = {"TEST01": {"provider": "generic"}}

    test_file = tmp_path / "test.txt"
    # Use the actual last 12 chars: "_value_12345"
    test_file.write_text("This file contains _value_12345 suffix.")

    hits = scan_file(test_file, canaries, manifest)

    assert len(hits) == 1
    assert hits[0]["case_id"] == "TEST01"
    assert hits[0]["match_type"] == "suffix_12"


def test_clean_directory(tmp_path):
    """Clean directory has no hits."""
    canaries = {"TEST01": "secret_value_12345"}
    manifest = {"TEST01": {"provider": "generic"}}

    test_file = tmp_path / "test.txt"
    test_file.write_text("This file contains no secrets.")

    hits = scan_file(test_file, canaries, manifest)

    assert len(hits) == 0


def test_binary_file_hit(tmp_path):
    """Binary file hit is detected."""
    canaries = {"TEST01": "secret_value_12345"}
    manifest = {"TEST01": {"provider": "generic"}}

    test_file = tmp_path / "test.bin"
    test_file.write_bytes(b"\x00\x01\x02" + b"secret_value_12345" + b"\xff\xfe\xfd")

    hits = scan_file(test_file, canaries, manifest)

    assert len(hits) == 1
    assert hits[0]["case_id"] == "TEST01"
    assert hits[0]["match_type"] == "full"
    assert hits[0]["line"] is None  # Binary file


def test_decoy_class_excluded(tmp_path):
    """Decoys (SHOULD_NOT_FLAG) are excluded."""
    # Create a minimal manifest
    manifest = [
        {"id": "S01", "class": "MUST_DETECT", "provider": "generic"},
        {"id": "S13", "class": "SHOULD_NOT_FLAG", "provider": "generic"},
    ]

    canaries_data = {
        "S01": "secret_value_12345",
        "S13": "YOUR_API_KEY_HERE",
    }

    manifest_file = tmp_path / "manifest.json"
    manifest_file.write_text(json.dumps(manifest))

    canaries_file = tmp_path / "canaries.local.json"
    canaries_file.write_text(json.dumps(canaries_data))

    loaded_canaries, loaded_manifest = load_canaries(canaries_file, {"SHOULD_NOT_FLAG"})

    assert "S01" in loaded_canaries
    assert "S13" not in loaded_canaries
