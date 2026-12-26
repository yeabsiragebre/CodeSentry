"""Policy checks and shared TLS transport for disclosure and operator email."""

from __future__ import annotations

import re

from app.disclosure.config import disclosure_setting
from app.disclosure.email_sender import SmtpSender

_EMAIL = re.compile(r"^[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+$")


def _send_email(*, recipient: str, subject: str, body: str, reply_to: str) -> None:
    if not _EMAIL.fullmatch(recipient) or not _EMAIL.fullmatch(reply_to):
        raise ValueError("recipient and reply-to must be valid email addresses")
    host = disclosure_setting("CODESENTRY_SMTP_HOST")
    username = disclosure_setting("CODESENTRY_SMTP_USERNAME")
    password = disclosure_setting("CODESENTRY_SMTP_PASSWORD")
    sender = disclosure_setting("CODESENTRY_SMTP_FROM")
    sender_name = disclosure_setting("CODESENTRY_SMTP_FROM_NAME", "CodeSentry").strip()
    if not host or not username or not password or not sender:
        raise ValueError("SMTP configuration is incomplete")
    if not _EMAIL.fullmatch(sender):
        raise ValueError("CODESENTRY_SMTP_FROM must be a valid email address")
    if sender.casefold() != username.casefold():
        raise ValueError("CODESENTRY_SMTP_FROM must match the authenticated SMTP account")
    if not sender_name or len(sender_name) > 100 or any(c in sender_name for c in "\r\n"):
        raise ValueError(
            "CODESENTRY_SMTP_FROM_NAME must be a safe display name of at most 100 characters"
        )
    try:
        port = int(disclosure_setting("CODESENTRY_SMTP_PORT", "587"))
    except ValueError:
        raise ValueError("CODESENTRY_SMTP_PORT must be an integer") from None
    if not 1 <= port <= 65535:
        raise ValueError("CODESENTRY_SMTP_PORT is out of range")
    if "\r" in subject or "\n" in subject:
        raise ValueError("subject must be a single line")

    try:
        with SmtpSender(
            host=host,
            port=port,
            username=username,
            password=password,
            sender_email=sender,
            sender_name=sender_name,
            max_connections=1,
            max_workers=1,
            max_retries=2,
        ) as smtp_sender:
            outcome = smtp_sender.send_batch([recipient], subject, body, reply_to)
    except Exception:
        raise RuntimeError("SMTP transport failed; details were suppressed") from None
    if outcome["sent"] != 1 or outcome["failed"]:
        raise RuntimeError(
            "SMTP delivery failed or is uncertain; inspect mail logs before retrying"
        )


def send_security_notice(
    *,
    recipient: str,
    subject: str,
    body: str,
    reply_to: str,
    human_approved: bool = False,
    automated_policy_authorized: bool = False,
    security_contact_confirmed: bool,
) -> None:
    """Send one redacted notice after the caller confirms its policy route."""
    if not (human_approved or automated_policy_authorized):
        raise ValueError(
            "delivery requires human approval or explicit automatic-policy authorization"
        )
    if (
        automated_policy_authorized
        and disclosure_setting("CODESENTRY_DISCLOSURE_AUTO_SEND_ENABLED", "true").lower() != "true"
    ):
        raise ValueError("automatic disclosure delivery is disabled")
    if not security_contact_confirmed:
        raise ValueError("recipient must be confirmed through the approved contact route")
    if disclosure_setting("CODESENTRY_DISCLOSURE_EMAIL_ENABLED", "true").lower() != "true":
        raise ValueError("disclosure email delivery is disabled")
    _send_email(recipient=recipient, subject=subject, body=body, reply_to=reply_to)


def send_operator_report(*, subject: str, body: str, reply_to: str) -> None:
    """Send an aggregate-only report to the one configured project operator."""
    if disclosure_setting("CODESENTRY_OPERATOR_REPORT_EMAIL_ENABLED", "false").lower() != "true":
        raise ValueError("operator report email delivery is disabled")
    recipient = disclosure_setting("CODESENTRY_OPERATOR_REPORT_EMAIL")
    if not recipient or not _EMAIL.fullmatch(recipient):
        raise ValueError("CODESENTRY_OPERATOR_REPORT_EMAIL must be configured")
    _send_email(recipient=recipient, subject=subject, body=body, reply_to=reply_to)
