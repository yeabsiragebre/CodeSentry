"""Local review classification and persistence tests."""

from app.monitor.local_review import (
    LOCAL_REVIEW_RULES_VERSION,
    ReviewCandidate,
    classify_candidate,
    review_scan_candidates,
)
from app.storage.db import connect, migrate


def candidate(value: str, *, name: str = "API_KEY", context: str | None = None) -> ReviewCandidate:
    return ReviewCandidate(
        repo_id="123",
        commit_sha="a" * 40,
        path="src/config.py",
        line_start=8,
        line_end=8,
        provider="Unknown",
        variable_name=name,
        masked_context=context or f'{name} = "[REDACTED]"',
        value=value,
    )


def test_provider_shaped_credential_passes_without_network():
    assert classify_candidate(candidate("AIza" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r")) == (
        "PASS",
        "provider_shape",
    )


def test_strong_generic_assignment_passes_but_short_value_stays_unsure():
    strong = candidate(
        "aB9xQ2mN7pL4rT8vY1cD6fG3hJ0kW5sZ",
        context='service.api_key = "[REDACTED]"',
    )
    assert classify_candidate(strong) == ("PASS", "generic_assignment")
    assert classify_candidate(candidate("abc123", context='api_key = "[REDACTED]"'))[0] == "UNSURE"


def test_templates_masks_dummy_words_and_sequences_fail():
    examples = {
        "<YOUR_API_KEY>": "template_marker",
        "sk-proj-xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx": "mask_marker",
        "sk-proj-PACKTESTDUMMYPROVIDERKEY0123456789abcdefghij": "dummy_word",
        "abcdefghijklmnopqrstuvwx0123456789": "sequence_pattern",
        "sk-ant-oat01-AAAAAAAAAAAAAAAAAAAAAAAA": "repeat_pattern",
        "your google api key": "dummy_word",
        "sk-proj-aB9xQ2mN7pL4rT8vY1cD6fG3hJ0kW5sZ-example": "dummy_edge",
    }
    for value, reason in examples.items():
        decision, actual_reason = classify_candidate(candidate(value))
        assert decision == "FAIL", value
        assert actual_reason == reason, value


def test_provider_lookalikes_do_not_pass_the_disclosure_review():
    examples = (
        "sk-button-with-a-really-long-kebab-case-name",
        "GEMINI_API_KEY is not set",
        "API_KEY",
    )
    for value in examples:
        decision, _reason = classify_candidate(candidate(value))
        assert decision != "PASS", value

    assert classify_candidate(candidate("sk-ant-oat01-fixture-for-a-bot-sign-in")) == (
        "FAIL",
        "dummy_word",
    )
    assert classify_candidate(candidate("sk-ant-oat01-a8F2k9Lm4Qx7Vb3Nc6Rp1Ys5Tz0Wd8Hg")) == (
        "PASS",
        "provider_shape",
    )


def test_opaque_values_hashes_and_url_references_remain_unsure():
    assert (
        classify_candidate(candidate("xY9mQ2vB7nK4pL8sR1tW6cD3fG0hJ5aZ", name="CONFIG_VALUE"))[0]
        == "UNSURE"
    )
    assert classify_candidate(candidate("a" * 64))[0] == "FAIL"
    assert classify_candidate(
        candidate("2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824")
    )[0:2] == (
        "UNSURE",
        "ambiguous_identifier_shape",
    )
    assert classify_candidate(candidate("550e8400-e29b-41d4-a716-446655440000"))[0:2] == (
        "UNSURE",
        "ambiguous_identifier_shape",
    )
    assert (
        classify_candidate(candidate("https://example.invalid/token", name="API_URL"))[0]
        == "UNSURE"
    )


def test_local_review_persists_only_outcomes_and_keyed_fingerprint(monkeypatch):
    monkeypatch.setenv("CODESENTRY_LOCAL_REVIEW_ENABLED", "true")
    monkeypatch.setenv("CODESENTRY_FINGERPRINT_KEY", "local-test-fingerprint-key")
    conn = connect(None)
    migrate(conn)
    try:
        conn.execute(
            """INSERT INTO scan_runs(source,status,started_at,finished_at,stop_reason,
               detector_hash,schema_version)
               VALUES ('github_search','COMPLETED','2026-01-01T00:00:00Z',
                       '2026-01-01T00:00:01Z','PAGE_LIMIT','test-hash',16)"""
        )
        conn.execute(
            "INSERT INTO repositories(repo_id,full_name,source_type,first_seen_at,last_seen_at) "
            "VALUES ('123','owner/repo','github_public','2026-01-01T00:00:00Z',"
            "'2026-01-01T00:00:00Z')"
        )
        conn.execute(
            """INSERT INTO findings(repo_id,commit_sha,path,line_start,line_end,column_start,
               level,score,rule_version,detector_hash,evidence_json,first_seen_run,last_seen_run,created_at)
               VALUES ('123',?,'src/config.py',8,8,0,'HIGH',90,'r1','hash','{}',1,1,?)""",
            ("a" * 40, "2026-01-01T00:00:00Z"),
        )
        sample = candidate("sk-proj-aB9xQ2mN7pL4rT8vY1cD6fG3hJ0kW5sZ")
        result = review_scan_candidates(conn, 1, [sample])
        stored = conn.execute(
            "SELECT decision,reason_code,rules_version,value_fingerprint "
            "FROM local_finding_reviews WHERE run_id=1 AND finding_id=1"
        ).fetchone()
    finally:
        conn.close()

    assert result["pass"] == 1
    assert result["reviews_persisted"] == 1
    assert stored[0:3] == ("PASS", "provider_shape", LOCAL_REVIEW_RULES_VERSION)
    assert len(stored[3]) == 64
    assert sample.value not in repr(tuple(stored))
