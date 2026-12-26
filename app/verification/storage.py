"""Verification storage operations.

Provides persistence layer for credential verification results and history.
"""

import json
import sqlite3
from datetime import datetime

from ..verification.models import (
    CredentialIdentity,
    CredentialOccurrence,
    TriageResult,
    VerificationHistory,
    VerificationResult,
    VerificationSummary,
)


class VerificationStore:
    """Storage operations for credential verification."""

    def __init__(self, conn: sqlite3.Connection):
        """Initialize verification store.

        Args:
            conn: Database connection
        """
        self.conn = conn

    def save_credential(self, identity: CredentialIdentity) -> str:
        """Upsert credential metadata and return its stable database ID.

        Args:
            identity: Credential identity to save
        """
        now = datetime.now().isoformat()
        row = self.conn.execute(
            "SELECT credential_id, provider FROM credentials WHERE fingerprint = ?",
            (identity.fingerprint,),
        ).fetchone()
        if row:
            credential_id, existing_provider = row
            provider = existing_provider if existing_provider == identity.provider else None
            self.conn.execute(
                "UPDATE credentials SET provider = ?, secret_type = COALESCE(secret_type, ?) "
                "WHERE credential_id = ?",
                (provider, identity.secret_type, credential_id),
            )
            return credential_id

        self.conn.execute(
            """
            INSERT INTO credentials (
                credential_id, fingerprint, provider, secret_type,
                triage_result, triage_confidence,
                first_seen, last_seen, total_occurrences, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
            """,
            (
                identity.credential_id,
                identity.fingerprint,
                identity.provider,
                identity.secret_type,
                identity.triage_result.value,
                identity.triage_confidence,
                identity.first_seen.isoformat(),
                identity.last_seen.isoformat(),
                now,
            ),
        )
        return identity.credential_id

    def save_occurrence(self, occurrence: CredentialOccurrence, credential_id: str) -> None:
        """Save credential occurrence.

        Args:
            occurrence: Credential occurrence
            credential_id: Associated credential ID
        """
        now = datetime.now().isoformat()
        identity = self.conn.execute(
            "SELECT first_seen, last_seen FROM credentials WHERE credential_id = ?",
            (credential_id,),
        ).fetchone()
        if identity is None:
            raise ValueError("Credential identity must be saved before its occurrence")

        existing = self.conn.execute(
            """
            SELECT occurrence_id FROM credential_occurrences
            WHERE credential_id = ? AND repository = ? AND commit_sha = ?
              AND file_path = ? AND line_number IS ? AND line_type = ?
            """,
            (
                credential_id,
                occurrence.repository,
                occurrence.commit_sha,
                occurrence.file_path,
                occurrence.line_number,
                occurrence.line_type,
            ),
        ).fetchone()
        if existing:
            if occurrence.present_at_head is not None:
                self.conn.execute(
                    "UPDATE credential_occurrences SET present_at_head = ? WHERE occurrence_id = ?",
                    (int(occurrence.present_at_head), existing[0]),
                )
            return

        self.conn.execute(
            """
            INSERT INTO credential_occurrences (
                credential_id, repository, commit_sha, commit_url,
                commit_timestamp, file_path, line_number, line_type,
                detected_provider, detection_score, positive_evidence_json,
                present_at_head, finding_id, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                credential_id,
                occurrence.repository,
                occurrence.commit_sha,
                occurrence.commit_url,
                occurrence.commit_timestamp.isoformat(),
                occurrence.file_path,
                occurrence.line_number,
                occurrence.line_type,
                occurrence.detected_provider,
                occurrence.detection_score,
                json.dumps(occurrence.positive_evidence),
                1
                if occurrence.present_at_head
                else 0
                if occurrence.present_at_head is False
                else None,
                occurrence.finding_id,
                now,
            ),
        )
        occurrence_time = occurrence.commit_timestamp.isoformat()
        self.conn.execute(
            """
            UPDATE credentials SET
                first_seen = ?, last_seen = ?,
                total_occurrences = total_occurrences + 1
            WHERE credential_id = ?
            """,
            (
                min(identity[0], occurrence_time),
                max(identity[1], occurrence_time),
                credential_id,
            ),
        )

    def save_verification(self, result: VerificationResult) -> None:
        """Save verification result.

        Args:
            result: Verification result to save
        """
        now = datetime.now().isoformat()

        self.conn.execute(
            """
            INSERT INTO verifications (
                credential_id, provider, verification_timestamp,
                tested_endpoint, http_status, provider_error_code,
                status, explanation, raw_error_message,
                verification_method, request_timeout, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                result.credential_id,
                result.provider,
                result.verification_timestamp.isoformat(),
                result.tested_endpoint,
                result.http_status,
                result.provider_error_code,
                result.status.value,
                result.explanation,
                None,
                result.verification_method,
                1 if result.request_timeout else 0,
                now,
            ),
        )

    def save_verification_run(self, summary: VerificationSummary) -> None:
        """Save verification run summary.

        Args:
            summary: Verification summary
        """
        now = datetime.now().isoformat()

        self.conn.execute(
            """
            INSERT INTO verification_runs (
                run_id, scan_id, started_at, finished_at,
                total_commits_examined, total_extracted_findings,
                total_unique_credentials, total_duplicate_occurrences,
                total_locally_assessed, total_verification_requests,
                total_alive, total_revoked, total_restricted,
                total_expired, total_disabled, total_not_accepted,
                total_quota_or_billing_blocked, total_permission_restricted,
                total_api_or_project_restricted, total_rate_limited,
                total_network_error, total_unknown,
                provider_stats_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                summary.run_id,
                summary.scan_id,
                summary.started_at.isoformat(),
                summary.finished_at.isoformat() if summary.finished_at else None,
                summary.total_commits_examined,
                summary.total_extracted_findings,
                summary.total_unique_credentials,
                summary.total_duplicate_occurrences,
                summary.total_locally_assessed,
                summary.total_verification_requests,
                summary.total_alive,
                summary.total_revoked,
                summary.total_restricted,
                summary.total_expired,
                summary.total_disabled,
                summary.total_not_accepted,
                summary.total_quota_or_billing_blocked,
                summary.total_permission_restricted,
                summary.total_api_or_project_restricted,
                summary.total_rate_limited,
                summary.total_network_error,
                summary.total_unknown,
                json.dumps(summary.provider_stats),
                now,
            ),
        )

    def get_credential_by_fingerprint(self, fingerprint: str) -> CredentialIdentity | None:
        """Get credential identity by fingerprint.

        Args:
            fingerprint: Credential fingerprint

        Returns:
            CredentialIdentity or None
        """
        cursor = self.conn.execute(
            """
            SELECT credential_id, fingerprint, provider, secret_type,
                   triage_result, triage_confidence,
                   first_seen, last_seen, total_occurrences
            FROM credentials WHERE fingerprint = ?
            """,
            (fingerprint,),
        )

        row = cursor.fetchone()
        if not row:
            return None

        # Get occurrences
        occurrences = self._get_occurrences(row[0])

        return CredentialIdentity(
            credential_id=row[0],
            fingerprint=row[1],
            provider=row[2],
            secret_type=row[3],
            triage_result=TriageResult(row[4]),
            triage_confidence=row[5],
            first_seen=datetime.fromisoformat(row[6]),
            last_seen=datetime.fromisoformat(row[7]),
            total_occurrences=row[8],
            occurrences=occurrences,
        )

    def get_verification_history(self, credential_id: str) -> VerificationHistory:
        """Get verification history for a credential.

        Args:
            credential_id: Credential identifier

        Returns:
            VerificationHistory object
        """
        cursor = self.conn.execute(
            """
            SELECT credential_id, provider, verification_timestamp,
                   tested_endpoint, http_status, provider_error_code,
                   status, explanation, raw_error_message,
                   verification_method, request_timeout
            FROM verifications
            WHERE credential_id = ?
            ORDER BY verification_timestamp ASC
            """,
            (credential_id,),
        )

        attempts = []
        for row in cursor.fetchall():
            attempts.append(
                VerificationResult(
                    credential_id=row[0],
                    provider=row[1],
                    verification_timestamp=datetime.fromisoformat(row[2]),
                    tested_endpoint=row[3],
                    http_status=row[4],
                    provider_error_code=row[5],
                    status=row[6],
                    explanation=row[7],
                    raw_error_message=row[8],
                    verification_method=row[9],
                    request_timeout=bool(row[10]),
                )
            )

        return VerificationHistory(
            credential_id=credential_id,
            attempts=attempts,
        )

    def get_latest_verification(self, credential_id: str) -> VerificationResult | None:
        """Get most recent verification result.

        Args:
            credential_id: Credential identifier

        Returns:
            VerificationResult or None
        """
        cursor = self.conn.execute(
            """
            SELECT credential_id, provider, verification_timestamp,
                   tested_endpoint, http_status, provider_error_code,
                   status, explanation, raw_error_message,
                   verification_method, request_timeout
            FROM verifications
            WHERE credential_id = ?
            ORDER BY verification_timestamp DESC
            LIMIT 1
            """,
            (credential_id,),
        )

        row = cursor.fetchone()
        if not row:
            return None

        return VerificationResult(
            credential_id=row[0],
            provider=row[1],
            verification_timestamp=datetime.fromisoformat(row[2]),
            tested_endpoint=row[3],
            http_status=row[4],
            provider_error_code=row[5],
            status=row[6],
            explanation=row[7],
            raw_error_message=row[8],
            verification_method=row[9],
            request_timeout=bool(row[10]),
        )

    def _get_occurrences(self, credential_id: str) -> list[CredentialOccurrence]:
        """Get all occurrences for a credential.

        Args:
            credential_id: Credential identifier

        Returns:
            List of occurrences
        """
        cursor = self.conn.execute(
            """
            SELECT repository, commit_sha, commit_url, commit_timestamp,
                   file_path, line_number, line_type, detected_provider,
                   detection_score, positive_evidence_json, present_at_head,
                   finding_id
            FROM credential_occurrences
            WHERE credential_id = ?
            ORDER BY commit_timestamp ASC
            """,
            (credential_id,),
        )

        occurrences = []
        for row in cursor.fetchall():
            occurrences.append(
                CredentialOccurrence(
                    repository=row[0],
                    commit_sha=row[1],
                    commit_url=row[2],
                    commit_timestamp=datetime.fromisoformat(row[3]),
                    file_path=row[4],
                    line_number=row[5],
                    line_type=row[6],
                    detected_provider=row[7],
                    detection_score=row[8],
                    positive_evidence=json.loads(row[9]) if row[9] else [],
                    present_at_head=bool(row[10]) if row[10] is not None else None,
                    finding_id=row[11],
                )
            )

        return occurrences

    def list_credentials(
        self,
        provider: str | None = None,
        triage_result: TriageResult | None = None,
        limit: int | None = None,
    ) -> list[CredentialIdentity]:
        """List stored credentials with filters.

        Args:
            provider: Filter by provider
            triage_result: Filter by triage result
            limit: Maximum results to return

        Returns:
            List of credentials
        """
        query = "SELECT credential_id FROM credentials WHERE 1=1"
        params = []

        if provider:
            query += " AND provider = ?"
            params.append(provider)

        if triage_result:
            query += " AND triage_result = ?"
            params.append(triage_result.value)

        query += " ORDER BY first_seen DESC"

        if limit:
            query += " LIMIT ?"
            params.append(limit)

        cursor = self.conn.execute(query, params)

        credentials = []
        for row in cursor.fetchall():
            cred = self.get_credential_by_id(row[0])
            if cred:
                credentials.append(cred)

        return credentials

    def get_credential_by_id(self, credential_id: str) -> CredentialIdentity | None:
        """Get credential by ID.

        Args:
            credential_id: Credential identifier

        Returns:
            CredentialIdentity or None
        """
        cursor = self.conn.execute(
            """
            SELECT credential_id, fingerprint, provider, secret_type,
                   triage_result, triage_confidence,
                   first_seen, last_seen, total_occurrences
            FROM credentials WHERE credential_id = ?
            """,
            (credential_id,),
        )

        row = cursor.fetchone()
        if not row:
            return None

        occurrences = self._get_occurrences(row[0])

        return CredentialIdentity(
            credential_id=row[0],
            fingerprint=row[1],
            provider=row[2],
            secret_type=row[3],
            triage_result=TriageResult(row[4]),
            triage_confidence=row[5],
            first_seen=datetime.fromisoformat(row[6]),
            last_seen=datetime.fromisoformat(row[7]),
            total_occurrences=row[8],
            occurrences=occurrences,
        )
