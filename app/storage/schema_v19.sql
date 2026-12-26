-- Schema v19: one-time opt-in delivery state for owner verification results.
ALTER TABLE v8_verification_attempts
    ADD COLUMN result_email_state TEXT NOT NULL DEFAULT 'NOT_REQUESTED'
        CHECK(result_email_state IN ('NOT_REQUESTED', 'SENDING', 'SENT', 'FAILED', 'UNCERTAIN'));
ALTER TABLE v8_verification_attempts ADD COLUMN result_email_sent_at TEXT;
