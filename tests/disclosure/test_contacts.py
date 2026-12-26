"""Tests for narrowly scoped security-contact discovery."""

import base64
from types import SimpleNamespace

import pytest

from app.disclosure import email as email_module
from app.disclosure.contacts import (
    clear_contact_cache,
    discover_repository_security_emails,
    discover_security_emails,
)
from app.disclosure.email import send_operator_report, send_security_notice
from app.github.errors import GitHubNotFoundError


def test_security_txt_contact_field_is_discovered():
    contacts = discover_security_emails(
        security_txt="Contact: mailto:security@example.org\nExpires: 2030-01-01T00:00:00Z"
    )
    assert [(item.email, item.source) for item in contacts] == [
        ("security@example.org", "security.txt")
    ]


def test_security_md_only_extracts_from_security_section():
    contacts = discover_security_emails(
        security_md=(
            "# General contact\nhelp@example.org\n\n"
            "## Reporting a security issue\n"
            "Email [security@example.org](mailto:security@example.org).\n"
            "## Support\nsupport@example.org\n"
        )
    )
    assert [(item.email, item.source) for item in contacts] == [
        ("security@example.org", "SECURITY.md")
    ]


def test_duplicate_and_non_email_security_routes_are_not_misreported():
    contacts = discover_security_emails(
        security_txt=(
            "Contact: mailto:security@example.org\nContact: https://example.org/security-report\n"
        ),
        security_md="## Security\nContact security@example.org for reports.\n",
    )
    assert len(contacts) == 1
    assert contacts[0].email == "security@example.org"
    assert contacts[0].source == "security.txt"


def test_no_arbitrary_repository_email_scraping():
    contacts = discover_security_emails(
        security_txt="Contact: https://example.org/report\n",
        security_md="# About\nmaintainer@example.org\n",
    )
    assert contacts == []


def test_email_transport_stays_off_unless_explicitly_enabled(monkeypatch):
    monkeypatch.setenv("CODESENTRY_DISCLOSURE_EMAIL_ENABLED", "false")
    with pytest.raises(ValueError, match="delivery is disabled"):
        send_security_notice(
            recipient="security@example.org",
            subject="Potential exposure",
            body="Redacted notice",
            reply_to="project@example.org",
            human_approved=True,
            security_contact_confirmed=True,
        )


def test_repository_fetch_checks_only_known_policy_paths():
    clear_contact_cache()
    calls = []
    content = "## Reporting a security issue\nsecurity@example.org\n"

    class FakeClient:
        def get_file(self, owner, repo, path):
            calls.append(path)
            if path != ".github/SECURITY.md":
                raise GitHubNotFoundError("missing")
            return SimpleNamespace(
                size=len(content),
                encoding="base64",
                content=base64.b64encode(content.encode()).decode(),
            )

    results = discover_repository_security_emails(FakeClient(), "owner", "repo")
    assert [(item.email, item.source) for item in results] == [
        ("security@example.org", ".github/SECURITY.md")
    ]
    assert calls == [
        "SECURITY.md",
        ".github/SECURITY.md",
        "docs/SECURITY.md",
        ".well-known/security.txt",
        "security.txt",
    ]


def test_security_email_uses_shared_sender_and_codesentry_identity(monkeypatch):
    for key, value in {
        "CODESENTRY_DISCLOSURE_EMAIL_ENABLED": "true",
        "CODESENTRY_SMTP_HOST": "smtp.example.net",
        "CODESENTRY_SMTP_PORT": "587",
        "CODESENTRY_SMTP_USERNAME": "project@example.net",
        "CODESENTRY_SMTP_PASSWORD": "synthetic-password",
        "CODESENTRY_SMTP_FROM": "project@example.net",
        "CODESENTRY_SMTP_FROM_NAME": "CodeSentry",
    }.items():
        monkeypatch.setenv(key, value)
    calls = []

    class FakeSender:
        def __init__(self, **kwargs):
            calls.append(("sender", kwargs))

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def send_batch(self, recipients, subject, body, reply_to):
            calls.append(("send", recipients, subject, body, reply_to))
            return {"sent": 1, "failed": 0, "results": []}

    monkeypatch.setattr(email_module, "SmtpSender", FakeSender)
    send_security_notice(
        recipient="security@example.org",
        subject="Potential exposure",
        body="Redacted notice",
        reply_to="project@example.net",
        human_approved=True,
        security_contact_confirmed=True,
    )
    assert calls[0][0] == "sender"
    assert calls[0][1]["sender_name"] == "CodeSentry"
    assert calls[0][1]["username"] == "project@example.net"
    assert calls[1][0] == "send"
    assert calls[1][1:] == (
        ["security@example.org"],
        "Potential exposure",
        "Redacted notice",
        "project@example.net",
    )


def test_operator_digest_is_disabled_by_default(monkeypatch):
    monkeypatch.setenv("CODESENTRY_OPERATOR_REPORT_EMAIL_ENABLED", "false")
    with pytest.raises(ValueError, match="delivery is disabled"):
        send_operator_report(
            subject="Daily summary",
            body="Aggregate counts only",
            reply_to="project@example.net",
        )
