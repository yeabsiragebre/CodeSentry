"""Test suite for validating the test dataset.

This module validates the test fixture dataset without implementing
the actual secret detection logic. It ensures:
- Manifest validity
- Label correctness
- Dataset coverage
- No real credentials
"""

import json
import sys
from pathlib import Path

import pytest

# Add project root to path for imports
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

# Constants
FIXTURES_DIR = Path(__file__).parent / "fixtures"
MANIFEST_PATH = FIXTURES_DIR / "manifest.json"

VALID_LABELS = {
    "TRUE_SECRET",
    "PLACEHOLDER",
    "DOCUMENTATION",
    "TEST_VALUE",
    "RANDOM_STRING",
    "STRUCTURAL_FALSE_POSITIVE",
}


@pytest.fixture
def manifest():
    """Load and return the fixture manifest."""
    with open(MANIFEST_PATH) as f:
        return json.load(f)


def test_manifest_exists():
    """Verify that the manifest file exists."""
    assert MANIFEST_PATH.exists(), "Manifest file does not exist"


def test_manifest_is_valid_json(manifest):
    """Verify that the manifest is valid JSON."""
    assert isinstance(manifest, list), "Manifest should be a list"
    assert len(manifest) > 0, "Manifest should not be empty"


def test_all_fixtures_exist(manifest):
    """Verify that every fixture file referenced in the manifest exists."""
    missing_files = []
    for entry in manifest:
        file_path = FIXTURES_DIR / entry["file"]
        if not file_path.exists():
            missing_files.append(entry["file"])

    assert len(missing_files) == 0, f"Missing fixture files: {missing_files}"


def test_all_labels_are_valid(manifest):
    """Verify that all labels are from the approved set."""
    invalid_entries = []
    for entry in manifest:
        if entry["label"] not in VALID_LABELS:
            invalid_entries.append(f"{entry['file']}: {entry['label']}")

    assert len(invalid_entries) == 0, f"Invalid labels: {invalid_entries}"


def test_all_entries_have_required_fields(manifest):
    """Verify that all manifest entries have required fields."""
    required_fields = {"file", "label", "category", "description"}
    invalid_entries = []

    for idx, entry in enumerate(manifest):
        missing = required_fields - entry.keys()
        if missing:
            invalid_entries.append(f"Entry {idx} ({entry.get('file', 'unknown')}): {missing}")

    assert len(invalid_entries) == 0, f"Entries missing required fields: {invalid_entries}"


def test_minimum_true_secret_count(manifest):
    """Verify that there are at least 10 true secret fixtures."""
    true_secrets = [e for e in manifest if e["label"] == "TRUE_SECRET"]
    assert len(true_secrets) >= 10, f"Expected at least 10 true secrets, got {len(true_secrets)}"


def test_minimum_false_positive_count(manifest):
    """Verify that there are at least 10 false positive fixtures."""
    false_positives = [
        e
        for e in manifest
        if e["label"]
        in {
            "PLACEHOLDER",
            "DOCUMENTATION",
            "TEST_VALUE",
            "RANDOM_STRING",
            "STRUCTURAL_FALSE_POSITIVE",
        }
    ]
    assert len(false_positives) >= 10, (
        f"Expected at least 10 false positives, got {len(false_positives)}"
    )


def test_minimum_multiline_count(manifest):
    """Verify that there are at least 3 multiline fixtures."""
    multiline = [e for e in manifest if e.get("multiline", False)]
    assert len(multiline) >= 3, f"Expected at least 3 multiline fixtures, got {len(multiline)}"


def test_minimum_structured_count(manifest):
    """Verify that there are at least 3 structured fixtures."""
    structured = [e for e in manifest if e.get("structured", False)]
    assert len(structured) >= 3, f"Expected at least 3 structured fixtures, got {len(structured)}"


def test_minimum_random_string_count(manifest):
    """Verify that there are at least 3 random string false positives."""
    random_strings = [e for e in manifest if e["label"] == "RANDOM_STRING"]
    assert len(random_strings) >= 3, (
        f"Expected at least 3 random strings, got {len(random_strings)}"
    )


def test_multiple_file_types(manifest):
    """Verify that the dataset includes multiple file types."""
    file_extensions = set()
    for entry in manifest:
        file_path = Path(entry["file"])
        ext = file_path.suffix or ".none"
        file_extensions.add(ext)

    # Should have at least .py, .json, .yaml, and others
    assert len(file_extensions) >= 4, f"Expected at least 4 file types, got {file_extensions}"


def test_no_duplicate_files(manifest):
    """Verify that no fixture file is listed multiple times."""
    file_paths = [e["file"] for e in manifest]
    duplicates = [f for f in file_paths if file_paths.count(f) > 1]

    assert len(duplicates) == 0, f"Duplicate files in manifest: {set(duplicates)}"


def test_synthetic_credentials_only():
    """Verify that all true secret fixtures contain clearly synthetic values."""
    # This is a structural check - we verify that credentials contain
    # indicators that they are synthetic (like "SYNTHETIC", "FAKE", "DO_NOT_USE")
    suspicious_patterns = []

    for file_path in FIXTURES_DIR.rglob("true_secrets/**/*"):
        if file_path.is_file():
            content = file_path.read_text(encoding="utf-8", errors="ignore")

            # Check for synthetic indicators
            has_synthetic_marker = any(
                marker in content.upper()
                for marker in ["SYNTHETIC", "FAKE", "DO_NOT_USE", "TEST_DATA_ONLY"]
            )

            if not has_synthetic_marker:
                suspicious_patterns.append(file_path.relative_to(FIXTURES_DIR))

    assert len(suspicious_patterns) == 0, (
        f"True secret fixtures should contain synthetic markers: {suspicious_patterns}"
    )


def test_dataset_coverage_by_category():
    """Verify that the dataset covers diverse categories."""
    with open(MANIFEST_PATH) as f:
        manifest = json.load(f)

    categories = {e["category"] for e in manifest}

    # Should have at least 10 different categories to ensure diversity
    assert len(categories) >= 10, f"Expected at least 10 categories, got {len(categories)}"


def test_label_distribution(manifest):
    """Verify that the dataset has a reasonable distribution of labels."""
    label_counts = {}
    for entry in manifest:
        label = entry["label"]
        label_counts[label] = label_counts.get(label, 0) + 1

    # Check that we have both true secrets and false positives
    assert label_counts.get("TRUE_SECRET", 0) > 0, "No TRUE_SECRET fixtures"
    assert (
        sum(
            label_counts.get(label, 0)
            for label in [
                "PLACEHOLDER",
                "DOCUMENTATION",
                "TEST_VALUE",
                "RANDOM_STRING",
                "STRUCTURAL_FALSE_POSITIVE",
            ]
        )
        > 0
    ), "No false positive fixtures"
