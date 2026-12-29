"""Offline tests for the human-reviewed disclosure draft workflow."""

from datetime import UTC, datetime

import pytest

from app.disclosure.email_sender import SendResult
from app.disclosure.service import (
    AUTO_POLICY_PENDING,
    _draft_text,
    deliver_approved_draft,
    get_draft,
    list_delivery_attempts,
    list_drafts,
    process_approved_drafts,
    process_automatic_disclosures,
    queue_eligible_drafts,
    review_draft,
    set_repository_suppression,
)
from app.monitor.local_review import (
    LOCAL_REVIEW_RULES_VERSION,
    ReviewCandidate,
    review_scan_candidates,
)
from app.storage.db import connect, migrate
from app.storage.store import FindingRecord, RepoInfo, Store


@pytest.fixture(autouse=True)
def disable_ai_review_for_offline_tests(monkeypatch):
    """Use local deterministic review in tests; never contact an AI provider."""
    monkeypatch.setenv("CODESENTRY_LOCAL_REVIEW_ENABLED", "true")


def _stub_smtp(monkeypatch, captured=None, error=None):
    for key, value in {
        "CODESENTRY_SMTP_HOST": "smtp.example.test",
        "CODESENTRY_SMTP_PORT": "587",
        "CODESENTRY_SMTP_USERNAME": "sender@example.test",
        "CODESENTRY_SMTP_PASSWORD": "synthetic-test-password",
        "CODESENTRY_SMTP_FROM": "sender@example.test",
        "CODESENTRY_SMTP_FROM_NAME": "CodeSentry",
    }.items():
        monkeypatch.setenv(key, value)

    class StubSender:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def send_batch(self, recipients, subject, body, reply_to):
            if captured is not None:
                captured.append(
                    {
                        "recipients": list(recipients),
                        "subject": subject,
                        "body": body,
                        "reply_to": reply_to,
                    }
                )
            if error is not None:
                raise error
            results = [SendResult(item, "sent") for item in recipients]
            return {"sent": len(results), "failed": 0, "results": results}

    monkeypatch.setattr("app.disclosure.service.SmtpSender", StubSender)


def test_disclosure_draft_uses_public_site_and_private_owner_route(monkeypatch):
    args = (
        "alice/project",
        "a" * 40,
        "src/config.py",
        12,
        0.9,
        None,
    )
    monkeypatch.delenv("CODESENTRY_OWNER_PORTAL_URL", raising=False)
    _, body = _draft_text(*args, finding_id=47)
    assert (
        "Open this finding: https://codesentryproject.vercel.app/owner?repo=alice%2Fproject&finding_id=47"
        in body
    )
    assert "Project website: https://codesentryproject.vercel.app" in body
    assert (
        "Open-source repository (star or contribute): https://github.com/yeabsiragebre/CodeSentry"
    ) in body
    assert "github.com/codder234/github-secret-monitor" not in body
    assert "confirm both your authority to test that credential" in body
    assert "supported read-only check" in body

    monkeypatch.setenv("CODESENTRY_OWNER_PORTAL_URL", "https://codesentry.example/owner/")
    _, configured_body = _draft_text(*args, finding_id=47)
    assert "https://codesentry.example/owner?repo=alice%2Fproject&finding_id=47" in configured_body

    monkeypatch.setenv("CODESENTRY_OWNER_PORTAL_URL", "https://codesentry.example/dashboard")
    _, invalid_path_body = _draft_text(*args, finding_id=47)
    assert "Open this finding: https://codesentryproject.vercel.app/owner?" not in invalid_path_body
    assert "The private owner portal is temporarily unavailable." in invalid_path_body

    monkeypatch.setenv("CODESENTRY_OWNER_PORTAL_URL", "http://localhost:8766")
    _, body = _draft_text(*args)
    assert "The private owner portal is temporarily unavailable." in body


@pytest.fixture
def disclosure_db():
    conn = connect(None)
    migrate(conn)
    store = Store(conn, clock=lambda: datetime(2026, 12, 13, tzinfo=UTC))
    store.upsert_repository(
        RepoInfo(
            repo_id="123",
            full_name="owner/public-repo",
            source_type="github_public",
            html_url="https://github.com/owner/public-repo",
        )
    )
    run_id = store.start_run("github_search", "a" * 64)
    sha = "b" * 40
    finding = FindingRecord(
        repo_id="123",
        commit_sha=sha,
        path="config/settings.py",
        line_start=17,
        line_end=17,
        level="HIGH",
        score=91.0,
        rule_version="test-v1",
        detector_hash="a" * 64,
        evidence_json='{"positive":["pattern match", "SYNTHETIC_RAW_VALUE_DO_NOT_COPY"]}',
        status="likely_true_positive",
    )
    store.commit_unit(
        run_id,
        "123",
        sha,
        [finding],
        "COMPLETED",
        commit_metadata={
            "commit_sha": sha,
            "status": "COMPLETED",
            "commit_url": f"https://github.com/owner/public-repo/commit/{sha}",
            "files_changed": 1,
            "files_inspected": 1,
            "fully_covered": 1,
        },
    )
    second_sha = "c" * 40
    second_finding = FindingRecord(
        repo_id="123",
        commit_sha=second_sha,
        path="config/worker.py",
        line_start=29,
        line_end=29,
        level="HIGH",
        score=82.0,
        rule_version="test-v1",
        detector_hash="a" * 64,
        evidence_json='{"positive":["provider pattern"]}',
        status="likely_true_positive",
    )
    store.commit_unit(
        run_id,
        "123",
        second_sha,
        [second_finding],
        "COMPLETED",
        commit_metadata={"commit_sha": second_sha, "status": "COMPLETED"},
    )
    finding_id = conn.execute(
        "SELECT finding_id FROM findings ORDER BY finding_id LIMIT 1"
    ).fetchone()[0]
    try:
        yield conn, finding_id
    finally:
        conn.close()


def test_queue_is_idempotent_and_draft_omits_evidence_values(disclosure_db):
    conn, finding_id = disclosure_db
    first = queue_eligible_drafts(conn)
    second = queue_eligible_drafts(conn)
    assert len(first["created"]) == 1
    assert second["created"] == []
    draft = get_draft(conn, first["created"][0])
    assert draft["finding_id"] == finding_id
    assert draft["status"] == "DRAFT"
    assert draft["channel_type"] == "UNRESOLVED"
    assert "SYNTHETIC_RAW_VALUE_DO_NOT_COPY" not in draft["body"]
    assert "config/settings.py:17" in draft["body"]
    assert "has not been independently verified" in draft["body"]


def test_run_scoped_queue_does_not_pick_up_older_findings(disclosure_db):
    conn, _ = disclosure_db
    run_id = conn.execute("SELECT first_seen_run FROM findings LIMIT 1").fetchone()[0]
    finding_id = conn.execute("SELECT finding_id FROM findings LIMIT 1").fetchone()[0]
    conn.execute(
        "INSERT INTO local_finding_reviews "
        "(run_id,finding_id,decision,reason_code,rules_version,reviewed_at) "
        "VALUES (?,?,?,?,?,'2026-12-13T00:00:00Z')",
        (run_id, finding_id, "PASS", "provider_shape", LOCAL_REVIEW_RULES_VERSION),
    )

    assert queue_eligible_drafts(conn, automatic=True, run_id=run_id + 100)["created"] == []
    assert queue_eligible_drafts(conn, automatic=True, run_id=run_id)["created"]


def test_ai_errors_do_not_hide_drafts_from_human_review(disclosure_db, monkeypatch):
    conn, finding_id = disclosure_db
    run_id = conn.execute(
        "SELECT first_seen_run FROM findings WHERE finding_id = ?", (finding_id,)
    ).fetchone()[0]
    monkeypatch.setenv("CODESENTRY_LOCAL_REVIEW_ENABLED", "true")

    assert len(queue_eligible_drafts(conn, run_id=run_id)["created"]) == 1


def test_local_review_persists_only_decision_and_fingerprint(disclosure_db, monkeypatch):
    conn, finding_id = disclosure_db
    run_id = conn.execute(
        "SELECT first_seen_run FROM findings WHERE finding_id = ?", (finding_id,)
    ).fetchone()[0]
    secret = "sk-proj-aB9xQ2mN7pL4rT8vY1cD6fG3hJ0kW5sZ"
    monkeypatch.setenv("CODESENTRY_LOCAL_REVIEW_ENABLED", "true")
    monkeypatch.setenv("CODESENTRY_FINGERPRINT_KEY", "synthetic-test-fingerprint-key")

    candidate = ReviewCandidate(
        repo_id="123",
        commit_sha="b" * 40,
        path="config/settings.py",
        line_start=17,
        line_end=17,
        provider="OpenAI key",
        variable_name="OPENAI_API_KEY",
        masked_context="OPENAI_API_KEY = [REDACTED]",
        value=secret,
    )
    summary = review_scan_candidates(conn, run_id, [candidate])

    assert summary["pass"] == 1
    assert summary["reviews_persisted"] == 1
    assert summary["reviews_unmatched"] == 0
    stored = conn.execute(
        "SELECT decision, value_fingerprint FROM local_finding_reviews WHERE finding_id = ?",
        (finding_id,),
    ).fetchone()
    assert stored[0] == "PASS"
    assert len(stored[1]) == 64
    assert secret not in repr(tuple(stored))


@pytest.mark.parametrize("decision", ["FAIL", "UNSURE", "ERROR"])
def test_automatic_queue_requires_current_local_pass(disclosure_db, monkeypatch, decision):
    from app.monitor.local_review import LOCAL_REVIEW_RULES_VERSION

    conn, finding_id = disclosure_db
    run_id = conn.execute(
        "SELECT first_seen_run FROM findings WHERE finding_id=?", (finding_id,)
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO local_finding_reviews "
        "(run_id,finding_id,decision,reason_code,rules_version,reviewed_at) "
        "VALUES (?,?,?,?,?,'2026-12-13T00:00:00Z')",
        (run_id, finding_id, decision, "insufficient_evidence", LOCAL_REVIEW_RULES_VERSION),
    )
    monkeypatch.setenv("CODESENTRY_DISCLOSURE_HUMAN_APPROVAL_REQUIRED", "false")
    monkeypatch.setenv("CODESENTRY_LOCAL_REVIEW_ENABLED", "true")

    assert queue_eligible_drafts(conn, automatic=True, run_id=run_id)["created"] == []


def test_automatic_queue_rejects_pass_from_previous_review_rules(disclosure_db, monkeypatch):
    conn, finding_id = disclosure_db
    run_id = conn.execute(
        "SELECT first_seen_run FROM findings WHERE finding_id=?", (finding_id,)
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO local_finding_reviews "
        "(run_id,finding_id,decision,reason_code,rules_version,reviewed_at) "
        "VALUES (?,?, 'PASS','provider_shape','codesentry-local-review-v2',"
        "'2026-12-13T00:00:00Z')",
        (run_id, finding_id),
    )
    monkeypatch.setenv("CODESENTRY_DISCLOSURE_HUMAN_APPROVAL_REQUIRED", "false")
    monkeypatch.setenv("CODESENTRY_LOCAL_REVIEW_ENABLED", "true")

    assert queue_eligible_drafts(conn, automatic=True, run_id=run_id)["created"] == []


def test_automatic_worker_does_not_send_an_existing_draft_with_stale_pass(
    disclosure_db, monkeypatch
):
    conn, finding_id = disclosure_db
    run_id = conn.execute(
        "SELECT first_seen_run FROM findings WHERE finding_id=?", (finding_id,)
    ).fetchone()[0]
    draft_id = queue_eligible_drafts(conn)["created"][0]
    conn.execute(
        "UPDATE disclosure_drafts SET reviewer=?, rationale=? WHERE draft_id=?",
        (AUTO_POLICY_PENDING, "Pending automatic policy checks.", draft_id),
    )
    conn.execute(
        "INSERT INTO local_finding_reviews "
        "(run_id,finding_id,decision,reason_code,rules_version,reviewed_at) "
        "VALUES (?,?, 'PASS','provider_shape','codesentry-local-review-v2',"
        "'2026-12-13T00:00:00Z')",
        (run_id, finding_id),
    )
    conn.commit()
    monkeypatch.setenv("CODESENTRY_DISCLOSURE_HUMAN_APPROVAL_REQUIRED", "false")
    monkeypatch.setenv("CODESENTRY_DISCLOSURE_EMAIL_ENABLED", "true")
    monkeypatch.setenv("CODESENTRY_DISCLOSURE_AUTO_SEND_ENABLED", "true")
    monkeypatch.setenv("CODESENTRY_DISCLOSURE_CONTACT_EMAIL", "codesentry@example.org")

    result = process_automatic_disclosures(conn, object(), limit=1, run_id=run_id)

    assert result["submitted"] == 0
    assert list_delivery_attempts(conn, draft_id) == []


def test_project_contact_is_included_without_becoming_a_recipient(disclosure_db):
    conn, _ = disclosure_db
    draft_id = queue_eligible_drafts(conn, contact_email="codesentry0@gmail.com")["created"][0]
    draft = get_draft(conn, draft_id)
    assert "Project contact: codesentry0@gmail.com" in draft["body"]
    assert draft["channel_type"] == "UNRESOLVED"
    assert "codesentry0@gmail.com" not in draft["subject"]


def test_invalid_contact_email_is_rejected(disclosure_db):
    conn, _ = disclosure_db
    with pytest.raises(ValueError, match="single valid email address"):
        queue_eligible_drafts(conn, contact_email="bad@example.com\nBcc: someone@example.net")


def test_approval_requires_specific_channel_and_writes_audit(disclosure_db):
    conn, _ = disclosure_db
    draft_id = queue_eligible_drafts(conn)["created"][0]
    with pytest.raises(ValueError, match="appropriate disclosure channel"):
        review_draft(
            conn,
            draft_id,
            decision="approve",
            reviewer="operator",
            rationale="Reviewed evidence.",
        )
    review_draft(
        conn,
        draft_id,
        decision="approve",
        reviewer="operator",
        rationale="Reviewed the public security policy and evidence.",
        channel_type="SECURITY_POLICY",
    )
    draft = get_draft(conn, draft_id)
    assert draft["status"] == "APPROVED"
    assert draft["reviewer"] == "operator"
    assert conn.execute(
        "SELECT decision, channel_type FROM disclosure_review_actions WHERE draft_id = ?",
        (draft_id,),
    ).fetchone() == ("APPROVED", "SECURITY_POLICY")
    with pytest.raises(ValueError, match="already approved"):
        review_draft(
            conn,
            draft_id,
            decision="reject",
            reviewer="operator",
            rationale="Attempt to change the completed decision.",
        )


def test_repository_suppression_closes_drafts_and_blocks_future_queue(disclosure_db):
    conn, _ = disclosure_db
    draft_id = queue_eligible_drafts(conn)["created"][0]
    affected = set_repository_suppression(
        conn, "123", active=True, actor="operator", reason="Repository opted out."
    )
    assert affected == 1
    assert get_draft(conn, draft_id)["status"] == "SUPPRESSED"
    assert queue_eligible_drafts(conn)["created"] == []
    assert list_drafts(conn, status="SUPPRESSED")[0]["draft_id"] == draft_id
    assert (
        set_repository_suppression(
            conn, "123", active=False, actor="operator", reason="Owner requested reconsideration."
        )
        == 0
    )
    actions = conn.execute(
        "SELECT action FROM disclosure_suppression_actions ORDER BY action_id"
    ).fetchall()
    assert actions == [("SUPPRESSED",), ("UNSUPPRESSED",)]


def test_repository_gets_one_active_draft_at_a_time(disclosure_db):
    conn, finding_id = disclosure_db
    first = queue_eligible_drafts(conn)["created"][0]
    review_draft(
        conn,
        first,
        decision="reject",
        reviewer="operator",
        rationale="Not appropriate to report after manual review.",
    )
    second = queue_eligible_drafts(conn)["created"]
    assert len(second) == 1
    assert get_draft(conn, second[0])["finding_id"] != finding_id


def test_positive_finding_with_complete_provenance_queues_without_old_score_or_status_gates(
    disclosure_db,
):
    conn, _ = disclosure_db
    conn.execute("UPDATE findings SET status = 'new', level = 'MEDIUM', evidence_json = '{}' ")
    rejected = queue_eligible_drafts(conn)
    assert rejected["created"] == []
    assert rejected["skipped_insufficient_evidence"] >= 1
    conn.execute(
        "UPDATE findings SET evidence_json = ?",
        ('{"positive":["synthetic provider pattern"]}',),
    )
    assert queue_eligible_drafts(conn)["created"]


def test_delivery_requires_approval_and_exact_published_contact(disclosure_db, monkeypatch):
    conn, _ = disclosure_db
    draft_id = queue_eligible_drafts(conn)["created"][0]
    monkeypatch.setenv("CODESENTRY_DISCLOSURE_CONTACT_EMAIL", "codesentry0@gmail.com")
    monkeypatch.setenv("CODESENTRY_DISCLOSURE_EMAIL_ENABLED", "true")
    with pytest.raises(ValueError, match="approved draft"):
        deliver_approved_draft(
            conn,
            object(),
            draft_id,
            recipient="security@example.org",
            operator="operator",
        )
    review_draft(
        conn,
        draft_id,
        decision="approve",
        reviewer="operator",
        rationale="Reviewed the repository security reporting instructions.",
        channel_type="SECURITY_POLICY",
    )
    monkeypatch.setattr(
        "app.disclosure.service.discover_repository_security_emails",
        lambda *_args: [
            type("Contact", (), {"email": "security@example.org", "source": "SECURITY.md"})()
        ],
    )
    monkeypatch.setattr("app.disclosure.service.discover_owner_email", lambda *_args: None)
    sent = []
    _stub_smtp(monkeypatch, sent)
    monkeypatch.setenv("CODESENTRY_OWNER_PORTAL_URL", "https://codesentry.example")
    conn.execute(
        "UPDATE disclosure_drafts SET subject = ?, body = ? WHERE draft_id = ?",
        ("Old subject", "Old dashboard and old repository URL", draft_id),
    )
    finding_id = conn.execute(
        "SELECT finding_id FROM disclosure_drafts WHERE draft_id = ?", (draft_id,)
    ).fetchone()[0]
    attempt_id = deliver_approved_draft(
        conn,
        object(),
        draft_id,
        recipient="security@example.org",
        operator="operator",
    )
    assert len(sent) == 1
    assert sent[0]["recipients"] == ["security@example.org"]
    assert "SYNTHETIC_RAW_VALUE_DO_NOT_COPY" not in sent[0]["body"]
    assert "Old dashboard and old repository URL" not in sent[0]["body"]
    assert "Project website: https://codesentryproject.vercel.app" in sent[0]["body"]
    assert "https://github.com/yeabsiragebre/CodeSentry" in sent[0]["body"]
    assert (
        f"Open this finding: https://codesentry.example/owner?repo=owner%2Fpublic-repo&finding_id={finding_id}"
        in sent[0]["body"]
    )
    history = list_delivery_attempts(conn, draft_id)
    assert history[0]["attempt_id"] == attempt_id
    assert history[0]["status"] == "SUBMITTED"
    assert "recipient" not in history[0]
    assert queue_eligible_drafts(conn)["created"] == []


def test_failed_delivery_is_redacted_and_retry_bounded(disclosure_db, monkeypatch):
    conn, _ = disclosure_db
    draft_id = queue_eligible_drafts(conn)["created"][0]
    review_draft(
        conn,
        draft_id,
        decision="approve",
        reviewer="operator",
        rationale="Reviewed the published security policy.",
        channel_type="SECURITY_POLICY",
    )
    monkeypatch.setenv("CODESENTRY_DISCLOSURE_CONTACT_EMAIL", "codesentry0@gmail.com")
    monkeypatch.setenv("CODESENTRY_DISCLOSURE_EMAIL_ENABLED", "true")
    monkeypatch.setattr(
        "app.disclosure.service.discover_repository_security_emails",
        lambda *_args: [
            type("Contact", (), {"email": "security@example.org", "source": "SECURITY.md"})()
        ],
    )
    monkeypatch.setattr("app.disclosure.service.discover_owner_email", lambda *_args: None)
    _stub_smtp(monkeypatch, error=OSError("private transport details"))
    for _ in range(3):
        with pytest.raises(RuntimeError, match="inspect the attempt before retrying"):
            deliver_approved_draft(
                conn,
                object(),
                draft_id,
                recipient="security@example.org",
                operator="operator",
            )
    assert [row["status"] for row in list_delivery_attempts(conn, draft_id)] == [
        "FAILED",
        "FAILED",
        "FAILED",
    ]
    assert all(
        row["failure_category"] == "OSError" for row in list_delivery_attempts(conn, draft_id)
    )
    with pytest.raises(ValueError, match="retry limit"):
        deliver_approved_draft(
            conn,
            object(),
            draft_id,
            recipient="security@example.org",
            operator="operator",
        )


def test_automatic_worker_uses_published_contact_and_records_submission(disclosure_db, monkeypatch):
    import base64

    from app.disclosure.service import list_delivery_attempts
    from app.github.errors import GitHubNotFoundError
    from app.github.models import RepositoryFile

    conn, finding_id = disclosure_db
    from app.monitor.local_review import LOCAL_REVIEW_RULES_VERSION

    run_id = conn.execute(
        "SELECT first_seen_run FROM findings WHERE finding_id=?", (finding_id,)
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO local_finding_reviews "
        "(run_id,finding_id,decision,reason_code,rules_version,reviewed_at) "
        "VALUES (?,?, 'PASS','provider_shape',?, '2026-12-13T00:00:00Z')",
        (run_id, finding_id, LOCAL_REVIEW_RULES_VERSION),
    )
    monkeypatch.setenv("CODESENTRY_DISCLOSURE_EMAIL_ENABLED", "true")
    monkeypatch.setenv("CODESENTRY_DISCLOSURE_AUTO_SEND_ENABLED", "true")
    monkeypatch.setenv("CODESENTRY_DISCLOSURE_HUMAN_APPROVAL_REQUIRED", "false")
    monkeypatch.setenv("CODESENTRY_DISCLOSURE_CONTACT_EMAIL", "codesentry0@gmail.com")
    conn.execute(
        "UPDATE findings SET evidence_json = ? WHERE finding_id = ?",
        (
            '{"positive":["provider pattern"],"public_match_provider":"OpenAI",'
            '"public_match_type":"OpenAI key"}',
            finding_id,
        ),
    )
    conn.commit()

    class FakeClient:
        def _request(self, *_args):
            return {}, {}

        def get_file(self, owner, repo, path):
            if path != "SECURITY.md":
                raise GitHubNotFoundError("missing policy file", status_code=404)
            content = b"# Security\nContact security@example.org for vulnerabilities.\n"
            return RepositoryFile(
                path=path,
                sha="d" * 40,
                size=len(content),
                encoding="base64",
                content=base64.b64encode(content).decode("ascii"),
                html_url=f"https://github.com/{owner}/{repo}/blob/main/{path}",
            )

    sent = []

    _stub_smtp(monkeypatch, sent)
    monkeypatch.setenv("CODESENTRY_DISCLOSURE_HUMAN_APPROVAL_REQUIRED", "false")
    result = process_automatic_disclosures(conn, FakeClient(), limit=1)

    assert result["submitted"] == 1
    assert result["failed"] == 0
    assert len(sent) == 1
    assert sent[0]["recipients"] == ["security@example.org"]
    assert "SYNTHETIC_RAW_VALUE_DO_NOT_COPY" not in sent[0]["body"]
    attempts = list_delivery_attempts(conn, 1)
    assert attempts[0]["status"] == "SUBMITTED"


def test_worker_only_sends_reviewed_drafts_and_obeys_route(disclosure_db, monkeypatch):
    conn, _ = disclosure_db
    draft_id = queue_eligible_drafts(conn)["created"][0]
    review_draft(
        conn,
        draft_id,
        decision="approve",
        reviewer="operator",
        rationale="Reviewed the published repository security instructions.",
        channel_type="SECURITY_POLICY",
    )
    monkeypatch.setenv("CODESENTRY_DISCLOSURE_CONTACT_EMAIL", "codesentry0@gmail.com")
    monkeypatch.setenv("CODESENTRY_DISCLOSURE_EMAIL_ENABLED", "true")
    monkeypatch.setattr(
        "app.disclosure.service.discover_repository_security_emails",
        lambda *_args: [
            type("Contact", (), {"email": "security@example.org", "source": "SECURITY.md"})()
        ],
    )
    monkeypatch.setattr("app.disclosure.service.discover_owner_email", lambda *_args: None)
    sent = []
    _stub_smtp(monkeypatch, sent)
    result = process_approved_drafts(conn, object(), operator="operator", limit=1)
    assert result == {"submitted": 1, "failed": 0, "skipped": 0}
    assert len(sent) == 1
    assert list_delivery_attempts(conn, draft_id)[0]["status"] == "SUBMITTED"


def test_automatic_worker_uses_owner_profile_email_when_policy_files_have_no_email(
    disclosure_db, monkeypatch
):
    from app.disclosure.service import list_delivery_attempts
    from app.monitor.local_review import LOCAL_REVIEW_RULES_VERSION

    conn, finding_id = disclosure_db
    run_id = conn.execute(
        "SELECT first_seen_run FROM findings WHERE finding_id=?", (finding_id,)
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO local_finding_reviews "
        "(run_id,finding_id,decision,reason_code,rules_version,reviewed_at) "
        "VALUES (?,?, 'PASS','provider_shape',?, '2026-12-13T00:00:00Z')",
        (run_id, finding_id, LOCAL_REVIEW_RULES_VERSION),
    )
    monkeypatch.setenv("CODESENTRY_DISCLOSURE_EMAIL_ENABLED", "true")
    monkeypatch.setenv("CODESENTRY_DISCLOSURE_AUTO_SEND_ENABLED", "true")
    monkeypatch.setenv("CODESENTRY_DISCLOSURE_HUMAN_APPROVAL_REQUIRED", "false")
    monkeypatch.setenv("CODESENTRY_DISCLOSURE_CONTACT_EMAIL", "codesentry0@gmail.com")
    conn.execute(
        "UPDATE findings SET evidence_json = ? WHERE finding_id = ?",
        ('{"positive":["synthetic provider pattern"]}', finding_id),
    )
    conn.commit()
    monkeypatch.setattr(
        "app.disclosure.service.discover_repository_security_emails", lambda *_args: []
    )

    class FakeClient:
        def _request(self, method, endpoint):
            assert method == "GET"
            assert endpoint == "/users/owner"
            return {"email": "owner@example.org"}, {}

    sent = []
    _stub_smtp(monkeypatch, sent)
    result = process_automatic_disclosures(conn, FakeClient(), limit=1)

    assert result["submitted"] == 1
    assert sent[0]["recipients"] == ["owner@example.org"]
    assert conn.execute(
        "SELECT channel_type FROM disclosure_drafts WHERE draft_id = ?", (1,)
    ).fetchone() == ("AUTHORIZED_SECURITY_CONTACT",)
    assert list_delivery_attempts(conn, 1)[0]["status"] == "SUBMITTED"


def test_profile_lookup_error_does_not_drop_security_file_contact(disclosure_db, monkeypatch):
    conn, finding_id = disclosure_db
    run_id = conn.execute(
        "SELECT first_seen_run FROM findings WHERE finding_id=?", (finding_id,)
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO local_finding_reviews "
        "(run_id,finding_id,decision,reason_code,rules_version,reviewed_at) "
        "VALUES (?,?, 'PASS','provider_shape',?, '2026-12-13T00:00:00Z')",
        (run_id, finding_id, LOCAL_REVIEW_RULES_VERSION),
    )
    conn.execute(
        "UPDATE findings SET evidence_json=? WHERE finding_id=?",
        ('{"positive":["synthetic provider pattern"]}', finding_id),
    )
    conn.commit()
    monkeypatch.setenv("CODESENTRY_DISCLOSURE_EMAIL_ENABLED", "true")
    monkeypatch.setenv("CODESENTRY_DISCLOSURE_AUTO_SEND_ENABLED", "true")
    monkeypatch.setenv("CODESENTRY_DISCLOSURE_HUMAN_APPROVAL_REQUIRED", "false")
    monkeypatch.setenv("CODESENTRY_DISCLOSURE_CONTACT_EMAIL", "codesentry@example.org")
    monkeypatch.setattr(
        "app.disclosure.service.discover_repository_security_emails",
        lambda *_args: [
            type("Contact", (), {"email": "security@example.org", "source": "SECURITY.md"})()
        ],
    )

    def profile_lookup_fails(*_args):
        raise RuntimeError("synthetic profile lookup failure")

    monkeypatch.setattr("app.disclosure.service.discover_owner_email", profile_lookup_fails)
    sent = []
    _stub_smtp(monkeypatch, sent)
    outcome = process_automatic_disclosures(conn, object(), limit=1, run_id=run_id)

    assert outcome["submitted"] == 1
    assert sent[0]["recipients"] == ["security@example.org"]
    assert outcome["contact_summary"]["owner_profile_lookup_errors"] == 1
    assert outcome["contact_diagnostics"]["owner/public-repo"]["selected_route"] == "SECURITY_FILE"


def test_partial_delivery_retries_only_failed_recipient(disclosure_db, monkeypatch):
    from app.disclosure.email_sender import SendResult
    from app.disclosure.service import deliver_approved_draft, review_draft

    conn, _ = disclosure_db
    draft_id = queue_eligible_drafts(conn)["created"][0]
    contacts = [
        type("Contact", (), {"email": "security@example.org", "source": "SECURITY.md"})(),
        type("Contact", (), {"email": "owner@example.org", "source": "github_api_owner_email"})(),
    ]
    review_draft(
        conn,
        draft_id,
        decision="approve",
        reviewer="operator",
        rationale="Synthetic delivery retry test.",
        channel_type="SECURITY_POLICY",
    )
    monkeypatch.setenv("CODESENTRY_DISCLOSURE_EMAIL_ENABLED", "true")
    monkeypatch.setenv("CODESENTRY_DISCLOSURE_CONTACT_EMAIL", "codesentry@example.org")
    for key, value in {
        "CODESENTRY_SMTP_HOST": "smtp.example.test",
        "CODESENTRY_SMTP_PORT": "587",
        "CODESENTRY_SMTP_USERNAME": "sender@example.test",
        "CODESENTRY_SMTP_PASSWORD": "synthetic-test-password",
        "CODESENTRY_SMTP_FROM": "sender@example.test",
    }.items():
        monkeypatch.setenv(key, value)
    calls = []

    class PartialThenSuccessSender:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def send_batch(self, recipients, *_args):
            calls.append(list(recipients))
            if len(calls) == 1:
                outcomes = [
                    SendResult("security@example.org", "sent"),
                    SendResult("owner@example.org", "failed", "smtp_rejected"),
                ]
                return {"sent": 1, "failed": 1, "results": outcomes}
            outcomes = [SendResult(item, "sent") for item in recipients]
            return {"sent": len(outcomes), "failed": 0, "results": outcomes}

    monkeypatch.setattr("app.disclosure.service.SmtpSender", PartialThenSuccessSender)
    with pytest.raises(RuntimeError, match="delivery did not complete cleanly"):
        deliver_approved_draft(
            conn,
            object(),
            draft_id,
            recipients=[item.email for item in contacts],
            operator="operator",
            _verified_contacts=contacts,
        )

    deliver_approved_draft(
        conn,
        object(),
        draft_id,
        recipients=[item.email for item in contacts],
        operator="operator",
        _verified_contacts=contacts,
        _retry_failed_only=True,
    )

    assert calls == [["security@example.org", "owner@example.org"], ["owner@example.org"]]
    rows = conn.execute(
        "SELECT email,status FROM disclosure_delivery_recipients ORDER BY recipient_id"
    ).fetchall()
    assert [(row[0], row[1]) for row in rows] == [
        ("security@example.org", "SUBMITTED"),
        ("owner@example.org", "FAILED"),
        ("owner@example.org", "SUBMITTED"),
    ]
