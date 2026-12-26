-- Schema v18: bind owner-authorized provider checks to one scanner finding.
ALTER TABLE v8_verification_attempts ADD COLUMN finding_id INTEGER
    REFERENCES findings(finding_id) ON DELETE SET NULL;

CREATE INDEX idx_v8_verification_attempts_finding
    ON v8_verification_attempts(finding_id, created_at);
