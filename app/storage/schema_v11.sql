-- Schema v11: non-secret, run-scoped AI triage decisions.
CREATE TABLE ai_finding_reviews (
    run_id INTEGER NOT NULL REFERENCES scan_runs(run_id),
    finding_id INTEGER NOT NULL REFERENCES findings(finding_id),
    decision TEXT NOT NULL CHECK(decision IN ('PASS', 'FAIL', 'ERROR')),
    reason_code TEXT NOT NULL CHECK(reason_code IN (
        'provider_shape', 'placeholder_pattern', 'credential_assignment',
        'not_credential_like', 'unclear'
    )),
    model TEXT NOT NULL CHECK(length(model) BETWEEN 1 AND 160),
    prompt_version TEXT NOT NULL CHECK(length(prompt_version) BETWEEN 1 AND 80),
    value_fingerprint TEXT CHECK(value_fingerprint IS NULL OR length(value_fingerprint)=64),
    reviewed_at TEXT NOT NULL,
    PRIMARY KEY(run_id, finding_id)
);

CREATE INDEX idx_ai_finding_reviews_pass
    ON ai_finding_reviews(run_id, decision, finding_id);
