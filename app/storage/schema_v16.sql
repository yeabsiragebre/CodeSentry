-- Schema v16: deterministic local review outcomes for scan candidates.
CREATE TABLE local_finding_reviews (
    run_id INTEGER NOT NULL REFERENCES scan_runs(run_id),
    finding_id INTEGER NOT NULL REFERENCES findings(finding_id),
    decision TEXT NOT NULL CHECK(decision IN ('PASS', 'FAIL', 'UNSURE', 'ERROR')),
    reason_code TEXT NOT NULL CHECK(length(reason_code) BETWEEN 1 AND 64),
    rules_version TEXT NOT NULL CHECK(length(rules_version) BETWEEN 1 AND 80),
    value_fingerprint TEXT CHECK(value_fingerprint IS NULL OR length(value_fingerprint)=64),
    reviewed_at TEXT NOT NULL,
    PRIMARY KEY(run_id, finding_id)
);

CREATE INDEX idx_local_finding_reviews_decision
    ON local_finding_reviews(run_id, decision, finding_id);
