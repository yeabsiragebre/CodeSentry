"""Tests for V4 ExposureTracker (Step 5)."""

import json
from dataclasses import asdict

from app.history.exposure import ExposureTracker


def test_seen_at_two_commits_absent_at_head_historically_exposed():
    """Test (a): seen at two commits, absent at head -> historically_exposed."""
    tracker = ExposureTracker()

    # Observe in history (order_index: larger = older)
    tracker.observe_history(0, "commit2", "file.py", 10, 10, "secret123", "HIGH")  # newest
    tracker.observe_history(1, "commit1", "file.py", 10, 10, "secret123", "HIGH")  # oldest

    # Not at head

    # Finalize
    results, key_map = tracker.finalize(
        reached_root=True,
        is_shallow=False,
        head_scan_truncated=False,
        head_unscanned_paths=set(),
        head_sha="head123",
    )

    assert len(results) == 1
    exp = results[0]
    assert exp.state == "historically_exposed"
    assert exp.first_seen_commit == "commit1"  # oldest
    assert exp.last_seen_commit == "commit2"  # newest
    assert not exp.first_seen_is_lower_bound
    assert not exp.present_at_head


def test_seen_in_history_and_at_head_different_path_currently_exposed():
    """Test (b): seen in history and at head under different path -> currently_exposed."""
    tracker = ExposureTracker()

    # Observe in history
    tracker.observe_history(0, "commit1", "old_path.py", 5, 5, "secret456", "MEDIUM")

    # Observe at head with different path
    tracker.observe_head("new_path.py", 10, 10, "secret456", "MEDIUM")

    # Finalize
    results, key_map = tracker.finalize(
        reached_root=True,
        is_shallow=False,
        head_scan_truncated=False,
        head_unscanned_paths=set(),
        head_sha="head123",
    )

    assert len(results) == 1
    exp = results[0]
    assert exp.state == "currently_exposed"
    assert exp.head_path == "new_path.py"
    assert exp.present_at_head


def test_head_only_currently_exposed():
    """Test (c): head-only -> currently_exposed with first_seen None."""
    tracker = ExposureTracker()

    # Only at head
    tracker.observe_head("file.py", 15, 15, "secret789", "LOW")

    # Finalize
    results, key_map = tracker.finalize(
        reached_root=True,
        is_shallow=False,
        head_scan_truncated=False,
        head_unscanned_paths=set(),
        head_sha="head123",
    )

    assert len(results) == 1
    exp = results[0]
    assert exp.state == "currently_exposed"
    assert exp.first_seen_commit is None
    assert exp.first_seen_is_lower_bound
    assert exp.present_at_head


def test_absent_at_head_with_truncated_scan_unknown():
    """Test (d): absent at head with head_scan_truncated -> unknown."""
    tracker = ExposureTracker()

    # Observe in history
    tracker.observe_history(0, "commit1", "file.py", 20, 20, "secretABC", "HIGH")

    # Not at head, but scan was truncated

    # Finalize
    results, key_map = tracker.finalize(
        reached_root=True,
        is_shallow=False,
        head_scan_truncated=True,
        head_unscanned_paths=set(),
        head_sha="head123",
    )

    assert len(results) == 1
    exp = results[0]
    assert exp.state == "unknown"


def test_absent_at_head_with_unscanned_path_unknown():
    """Test (e): absent at head but observed path in head_unscanned_paths -> unknown."""
    tracker = ExposureTracker()

    # Observe in history
    tracker.observe_history(0, "commit1", "large_file.py", 100, 100, "secretDEF", "MEDIUM")

    # Not at head, path was unscanned

    # Finalize
    results, key_map = tracker.finalize(
        reached_root=True,
        is_shallow=False,
        head_scan_truncated=False,
        head_unscanned_paths={"large_file.py"},
        head_sha="head123",
    )

    assert len(results) == 1
    exp = results[0]
    assert exp.state == "unknown"

    # Another value in a different file should still be historically_exposed
    tracker2 = ExposureTracker()
    tracker2.observe_history(0, "commit1", "small_file.py", 10, 10, "secretGHI", "HIGH")
    results2, _ = tracker2.finalize(
        reached_root=True,
        is_shallow=False,
        head_scan_truncated=False,
        head_unscanned_paths={"large_file.py"},
        head_sha="head123",
    )

    assert len(results2) == 1
    assert results2[0].state == "historically_exposed"


def test_lower_bound_rules():
    """Test (f): first_seen_is_lower_bound rules."""
    # Case 1: oldest scanned commit, NOT reached root
    tracker1 = ExposureTracker()
    tracker1.observe_history(2, "commit3", "file.py", 5, 5, "secret1", "HIGH")
    tracker1.observe_history(1, "commit2", "file.py", 5, 5, "secret1", "HIGH")
    tracker1.observe_history(0, "commit1", "file.py", 5, 5, "secret1", "HIGH")

    results1, _ = tracker1.finalize(
        reached_root=False,
        is_shallow=False,
        head_scan_truncated=False,
        head_unscanned_paths=set(),
        head_sha="head123",
    )

    assert results1[0].first_seen_is_lower_bound

    # Case 2: reached root and not shallow
    tracker2 = ExposureTracker()
    tracker2.observe_history(1, "commit2", "file.py", 5, 5, "secret2", "HIGH")
    tracker2.observe_history(0, "commit1", "file.py", 5, 5, "secret2", "HIGH")

    results2, _ = tracker2.finalize(
        reached_root=True,
        is_shallow=False,
        head_scan_truncated=False,
        head_unscanned_paths=set(),
        head_sha="head123",
    )

    assert not results2[0].first_seen_is_lower_bound

    # Case 3: is_shallow
    tracker3 = ExposureTracker()
    tracker3.observe_history(0, "commit1", "file.py", 5, 5, "secret3", "HIGH")

    results3, _ = tracker3.finalize(
        reached_root=False,
        is_shallow=True,
        head_scan_truncated=False,
        head_unscanned_paths=set(),
        head_sha="head123",
    )

    assert results3[0].first_seen_is_lower_bound


def test_two_different_values_two_exposures():
    """Test (g): two different values -> two exposures."""
    tracker = ExposureTracker()

    tracker.observe_history(0, "commit1", "file1.py", 10, 10, "secretA", "HIGH")
    tracker.observe_history(0, "commit1", "file2.py", 20, 20, "secretB", "MEDIUM")

    results, _ = tracker.finalize(
        reached_root=True,
        is_shallow=False,
        head_scan_truncated=False,
        head_unscanned_paths=set(),
        head_sha="head123",
    )

    assert len(results) == 2


def test_same_value_two_files_one_exposure_locations_2():
    """Test (g): same value in two files -> one exposure with locations 2."""
    tracker = ExposureTracker()

    tracker.observe_history(0, "commit1", "file1.py", 10, 10, "secretXYZ", "HIGH")
    tracker.observe_history(0, "commit1", "file2.py", 20, 20, "secretXYZ", "HIGH")

    results, _ = tracker.finalize(
        reached_root=True,
        is_shallow=False,
        head_scan_truncated=False,
        head_unscanned_paths=set(),
        head_sha="head123",
    )

    assert len(results) == 1
    assert results[0].locations == 2


def test_observation_mapping_correct():
    """Test (h): observation mapping is correct."""
    tracker = ExposureTracker()

    tracker.observe_history(0, "commit1", "file.py", 10, 15, "secret123", "HIGH")
    tracker.observe_history(1, "commit2", "file.py", 10, 15, "secret123", "HIGH")

    results, key_map = tracker.finalize(
        reached_root=True,
        is_shallow=False,
        head_scan_truncated=False,
        head_unscanned_paths=set(),
        head_sha="head123",
    )

    assert len(results) == 1
    exp = results[0]

    keys = key_map[exp]
    assert len(keys) == 2
    assert ("commit1", "file.py", 10, 15) in keys
    assert ("commit2", "file.py", 10, 15) in keys


def test_no_secret_leakage_in_repr_asdict_json():
    """Test (i): salt/digest/value absence in repr/asdict/json."""
    # Create tracker with known salt
    known_salt = b"A" * 32
    tracker = ExposureTracker(salt=known_salt)

    secret_value = "ghp_1234567890abcdefghijklmnopqrstuv"

    tracker.observe_history(0, "commit1", "file.py", 10, 10, secret_value, "HIGH")
    tracker.observe_head("file.py", 10, 10, secret_value, "HIGH")

    results, key_map = tracker.finalize(
        reached_root=True,
        is_shallow=False,
        head_scan_truncated=False,
        head_unscanned_paths=set(),
        head_sha="head123",
    )

    exp = results[0]

    # Check repr
    repr_str = repr(exp)
    assert secret_value not in repr_str
    assert secret_value[:12] not in repr_str  # 12-char window

    # Check asdict
    exp_dict = asdict(exp)
    exp_json = json.dumps(exp_dict)
    assert secret_value not in exp_json
    assert secret_value[:12] not in exp_json

    # Check salt not in output
    assert known_salt not in repr_str.encode()
    assert known_salt.hex() not in exp_json

    # Compute digest
    import hmac
    from hashlib import sha256

    digest = hmac.new(known_salt, secret_value.encode("utf-8"), sha256).digest()

    # Check digest not in output
    assert digest not in repr_str.encode()
    assert digest.hex() not in exp_json


def test_same_input_different_salt_same_states():
    """Test (j): same input with different salt gives same states."""
    salt1 = b"X" * 32
    salt2 = b"Y" * 32

    tracker1 = ExposureTracker(salt=salt1)
    tracker1.observe_history(0, "commit1", "file.py", 10, 10, "secret", "HIGH")

    tracker2 = ExposureTracker(salt=salt2)
    tracker2.observe_history(0, "commit1", "file.py", 10, 10, "secret", "HIGH")

    results1, _ = tracker1.finalize(True, False, False, set(), "head123")
    results2, _ = tracker2.finalize(True, False, False, set(), "head123")

    assert results1[0].state == results2[0].state
    assert results1[0].first_seen_commit == results2[0].first_seen_commit
    assert results1[0].locations == results2[0].locations


def test_max_level_is_highest():
    """Test (k): max_level is the highest level observed."""
    tracker = ExposureTracker()

    tracker.observe_history(0, "commit1", "file.py", 10, 10, "secret", "LOW")
    tracker.observe_history(1, "commit2", "file.py", 10, 10, "secret", "MEDIUM")
    tracker.observe_head("file.py", 10, 10, "secret", "HIGH")

    results, _ = tracker.finalize(
        reached_root=True,
        is_shallow=False,
        head_scan_truncated=False,
        head_unscanned_paths=set(),
        head_sha="head123",
    )

    assert len(results) == 1
    assert results[0].max_level == "HIGH"
