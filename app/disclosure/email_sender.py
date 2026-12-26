"""Bounded TLS SMTP delivery with sanitized per-recipient outcomes."""

from __future__ import annotations

import queue
import re
import smtplib
import ssl
import threading
import time
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formataddr

_EMAIL = re.compile(r"^[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+$")


@dataclass(frozen=True)
class SendResult:
    """Sanitized outcome for one destination; errors never contain server text."""

    recipient: str
    status: str
    error: str | None = None
    attempt_count: int = 1


class _SmtpConnectionPool:
    """A bounded pool that waits for a slot without holding its state lock."""

    def __init__(
        self,
        host: str,
        port: int,
        username: str,
        password: str,
        max_connections: int,
        timeout: float,
    ) -> None:
        self._host = host
        self._port = port
        self._username = username
        self._password = password
        self._timeout = timeout
        self._slots = threading.BoundedSemaphore(max_connections)
        self._idle: queue.LifoQueue[smtplib.SMTP] = queue.LifoQueue(max_connections)
        self._state_lock = threading.Lock()
        self._closed = False

    def _create_connection(self) -> smtplib.SMTP:
        server: smtplib.SMTP | None = None
        try:
            if self._port == 465:
                server = smtplib.SMTP_SSL(
                    self._host,
                    self._port,
                    timeout=self._timeout,
                    context=ssl.create_default_context(),
                )
            else:
                server = smtplib.SMTP(self._host, self._port, timeout=self._timeout)
                server.ehlo()
                server.starttls(context=ssl.create_default_context())
                server.ehlo()
            server.login(self._username, self._password)
        except Exception:
            if server is not None:
                self._close_connection(server)
            raise
        return server

    @staticmethod
    def _close_connection(server: smtplib.SMTP) -> None:
        try:
            server.quit()
        except Exception:
            try:
                server.close()
            except Exception:
                pass

    def acquire(self) -> smtplib.SMTP:
        if not self._slots.acquire(timeout=self._timeout):
            raise TimeoutError("SMTP connection slot timed out")

        try:
            with self._state_lock:
                if self._closed:
                    raise RuntimeError("SMTP connection pool is closed")

            while True:
                try:
                    server = self._idle.get_nowait()
                except queue.Empty:
                    return self._create_connection()
                try:
                    server.noop()
                    return server
                except Exception:
                    self._close_connection(server)
        except Exception:
            self._slots.release()
            raise

    def release(self, server: smtplib.SMTP, *, reusable: bool) -> None:
        with self._state_lock:
            closed = self._closed
        if reusable and not closed:
            try:
                server.noop()
                self._idle.put_nowait(server)
            except Exception:
                self._close_connection(server)
        else:
            self._close_connection(server)
        self._slots.release()

    def close_all(self) -> None:
        with self._state_lock:
            self._closed = True
        while True:
            try:
                server = self._idle.get_nowait()
            except queue.Empty:
                break
            self._close_connection(server)


class SmtpSender:
    """Send a bounded batch over TLS, reusing connections between recipients.

    SMTP cannot guarantee exactly-once delivery when a connection drops after
    message submission begins. Such outcomes are reported as uncertain and
    are not retried automatically to avoid sending duplicates.
    """

    def __init__(
        self,
        host: str,
        port: int,
        username: str,
        password: str,
        sender_email: str,
        sender_name: str = "CodeSentry",
        max_connections: int = 4,
        max_workers: int = 4,
        timeout: float = 20.0,
        max_retries: int = 2,
        retry_delay: float = 0.5,
    ) -> None:
        if not host or not username or not password:
            raise ValueError("SMTP host and credentials are required")
        if not 1 <= port <= 65535:
            raise ValueError("SMTP port must be between 1 and 65535")
        if not _EMAIL.fullmatch(sender_email):
            raise ValueError("SMTP sender address is invalid")
        if "\r" in sender_name or "\n" in sender_name:
            raise ValueError("SMTP sender name contains invalid header characters")
        if max_connections < 1 or max_workers < 1 or timeout <= 0:
            raise ValueError("SMTP pool, worker, and timeout values must be positive")
        if max_retries < 1 or retry_delay < 0:
            raise ValueError("SMTP retry settings are invalid")

        self._sender_email = sender_email
        self._sender_name = sender_name
        self._max_connections = max_connections
        self._max_workers = min(max_workers, max_connections)
        self._timeout = timeout
        self._max_retries = max_retries
        self._retry_delay = retry_delay
        self._pool = _SmtpConnectionPool(host, port, username, password, max_connections, timeout)

    def send_batch(
        self,
        recipients: Iterable[str],
        subject: str,
        body: str,
        reply_to: str,
    ) -> dict[str, object]:
        """Submit one message per distinct valid address, with no silent drops."""
        recipient_list = list(recipients)
        invalid_recipients = any(
            not isinstance(item, str) or not _EMAIL.fullmatch(item.strip())
            for item in recipient_list
        )
        if invalid_recipients:
            raise ValueError("one or more recipient email addresses are invalid")
        unique: dict[str, str] = {}
        for item in recipient_list:
            normalized = item.strip()
            unique.setdefault(normalized.casefold(), normalized)
        recipients_list = list(unique.values())
        if not recipients_list:
            return {"sent": 0, "failed": 0, "results": []}
        if not _EMAIL.fullmatch(reply_to):
            raise ValueError("Reply-To email address is invalid")
        if "\r" in subject or "\n" in subject:
            raise ValueError("email subject contains invalid header characters")

        results: list[SendResult] = []
        with ThreadPoolExecutor(
            max_workers=min(len(recipients_list), self._max_workers)
        ) as executor:
            futures = {
                executor.submit(self._send_single, recipient, subject, body, reply_to): recipient
                for recipient in recipients_list
            }
            for future in as_completed(futures):
                try:
                    results.append(future.result())
                except Exception:
                    results.append(
                        SendResult(
                            recipient=futures[future],
                            status="failed",
                            error="unexpected delivery worker failure",
                        )
                    )

        sent = sum(result.status == "sent" for result in results)
        failed = len(results) - sent
        return {"sent": sent, "failed": failed, "results": results}

    def _send_single(self, recipient: str, subject: str, body: str, reply_to: str) -> SendResult:
        for attempt in range(1, self._max_retries + 1):
            server: smtplib.SMTP | None = None
            submission_started = False
            reusable = False
            try:
                server = self._pool.acquire()
                message = EmailMessage()
                message["From"] = formataddr((self._sender_name, self._sender_email))
                message["To"] = recipient
                message["Reply-To"] = reply_to
                message["Subject"] = subject
                message.set_content(body)
                submission_started = True
                server.send_message(message)
                reusable = True
                return SendResult(recipient, "sent", attempt_count=attempt)
            except smtplib.SMTPAuthenticationError:
                return SendResult(recipient, "failed", "SMTP authentication failed", attempt)
            except smtplib.SMTPRecipientsRefused:
                reusable = server is not None
                return SendResult(recipient, "failed", "recipient was refused", attempt)
            except Exception:
                if submission_started:
                    return SendResult(
                        recipient,
                        "failed",
                        "SMTP submission outcome uncertain; manual review required",
                        attempt,
                    )
                if attempt == self._max_retries:
                    return SendResult(recipient, "failed", "SMTP connection failed", attempt)
                time.sleep(self._retry_delay * attempt)
            finally:
                if server is not None:
                    self._pool.release(server, reusable=reusable)

        return SendResult(recipient, "failed", "SMTP connection failed", self._max_retries)

    def close(self) -> None:
        self._pool.close_all()

    def __enter__(self) -> SmtpSender:
        return self

    def __exit__(self, exc_type: object, exc_val: object, exc_tb: object) -> None:
        self.close()
