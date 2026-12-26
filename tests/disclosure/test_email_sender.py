"""Mocked SMTP sender tests; these never open a network connection."""

from __future__ import annotations

import threading
import time

from app.disclosure import email_sender
from app.disclosure.email_sender import SmtpSender


class FakeSMTP:
    created = 0
    sent: list[str] = []
    active_sends = 0
    peak_active_sends = 0
    fail_send = False
    lock = threading.Lock()

    def __init__(self, host, port, timeout):
        type(self).created += 1
        self.closed = False

    def ehlo(self):
        return 250, b"ok"

    def starttls(self, context):
        assert context.check_hostname
        return 220, b"ready"

    def login(self, username, password):
        assert username == "sender@example.test"
        assert password == "test-secret"

    def noop(self):
        return 250, b"ok"

    def send_message(self, message):
        with self.lock:
            type(self).active_sends += 1
            type(self).peak_active_sends = max(
                type(self).peak_active_sends, type(self).active_sends
            )
        try:
            time.sleep(0.02)
            if self.fail_send:
                raise OSError("private SMTP details")
            type(self).sent.append(message["To"])
            return {}
        finally:
            with self.lock:
                type(self).active_sends -= 1

    def quit(self):
        self.closed = True

    def close(self):
        self.closed = True


def _sender(**overrides):
    config = {
        "host": "smtp.example.test",
        "port": 587,
        "username": "sender@example.test",
        "password": "test-secret",
        "sender_email": "sender@example.test",
        "max_connections": 1,
        "max_workers": 2,
        "timeout": 1.0,
        "max_retries": 2,
    }
    config.update(overrides)
    return SmtpSender(**config)


def _reset_fake() -> None:
    FakeSMTP.created = 0
    FakeSMTP.sent = []
    FakeSMTP.active_sends = 0
    FakeSMTP.peak_active_sends = 0
    FakeSMTP.fail_send = False


def test_batch_deduplicates_and_bounds_connections_without_deadlock(monkeypatch):
    _reset_fake()
    monkeypatch.setattr(email_sender.smtplib, "SMTP", FakeSMTP)
    with _sender() as sender:
        outcome = sender.send_batch(
            ["team@example.test", "TEAM@example.test", "other@example.test"],
            "Notice",
            "Redacted body",
            "reply@example.test",
        )

    assert outcome["sent"] == 2
    assert outcome["failed"] == 0
    assert sorted(FakeSMTP.sent) == ["other@example.test", "team@example.test"]
    assert FakeSMTP.created == 1
    assert FakeSMTP.peak_active_sends == 1


def test_send_failure_after_submission_starts_is_not_retried(monkeypatch):
    _reset_fake()
    FakeSMTP.fail_send = True
    monkeypatch.setattr(email_sender.smtplib, "SMTP", FakeSMTP)
    with _sender() as sender:
        outcome = sender.send_batch(
            ["team@example.test"], "Notice", "Redacted body", "reply@example.test"
        )

    assert outcome["sent"] == 0
    assert outcome["failed"] == 1
    result = outcome["results"][0]
    assert result.error == "SMTP submission outcome uncertain; manual review required"
    assert result.attempt_count == 1


def test_invalid_recipient_fails_before_opening_smtp(monkeypatch):
    _reset_fake()
    monkeypatch.setattr(email_sender.smtplib, "SMTP", FakeSMTP)
    with _sender() as sender:
        try:
            sender.send_batch(["not-an-email"], "Notice", "Redacted body", "reply@example.test")
        except ValueError as exc:
            assert "invalid" in str(exc)
        else:
            raise AssertionError("invalid address should be rejected")
    assert FakeSMTP.created == 0
