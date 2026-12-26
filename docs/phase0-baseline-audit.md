# Phase 0 — Repository Baseline and Safety Audit

**Date:** 2026-12-08
**Status:** Phase 0 baseline reconciliation complete; not a release sign-off
**Scope:** Initial inspection was read-only. Subsequent containment changes and focused tests are recorded below. No live provider credential checks were run. An earlier version of the `verify_pilot.py` test attempted a live GH Archive fetch and timed out; the test now uses a local synthetic archive and mocked GitHub transport.

**Current workflow decision (2026-12-14, reconciled):** The findings below describe the repository at the time of the audit. The supported user-facing scanner is `scan-complete.ps1`, backed by the persistent 0.1.0 Python commit-search runner. It searches commit messages by keyword and inspects matching added and removed patches. Provider-format matching and strict generic assignment checks feed masked-only reports; 0.1.0 supplies bounded workers, shared request/rate controls, checkpoints, recovery, and coverage telemetry. `scripts/scan_recent.py` remains optional repository-activity discovery and is not invoked by the primary scanner. The current quality-gate integration has not been test-run or live-scanned in this reconciliation. See the current README and project master plan for supported usage.

This audit records the observed repository state for the Phase 0 gate in [project-master-plan.md](project-master-plan.md). “Present” means files or code paths were observed; it does not mean they are tested, safe for production, or fully integrated. The audit closes the baseline/documentation gate only; it does not authorize production deployment, public exposure, or live provider verification.

## 1. Immediate assessment

The repository has a substantial detector and scanning foundation, plus a large set of uncommitted 0.0.3 verification changes and a local dashboard prototype. The current working tree is not a clean baseline. This task changed the public-verification safety boundary, targeted verification tests, this audit, root guidance, and the 11 CSV artifacts described below. Other uncommitted files and generated outputs were left untouched; nothing was staged.

The initial review found that the uncommitted `--verify` integration could send credentials found during public discovery to provider APIs. Fail-closed containment now rejects verification flags in public scan commands, public runner requests, shared adapter/orchestrator calls, the curl boundary, and the direct HTTP helper functions in the two legacy verifier scripts. Focused mocked tests exercise these boundaries. This is an interim safety block, not an owner-verification feature; no live provider credential requests were made.

Credential fingerprints now use keyed HMAC-SHA256 with a configured 32-byte minimum key and a version label. New verification writes discard raw provider error messages, and JSON/CSV exports and terminal reports omit raw error text. The checked-in workspace has no active application database; it does contain a legacy `data/pilot.db.bak` artifact, whose schema and masked-context column were reviewed without displaying values. Verification remains intentionally fail-closed, and the local dashboard remains distinct from the planned owner/public web application.

## 2. Working-tree state observed

At audit time, Git reported modified tracked files:

- `app/monitor/runner.py`
- `app/storage/db.py`
- `scripts/scan_recent.py`
- `docs/project-master-plan.md` (this roadmap)

The current working tree also contains numerous untracked files/directories. By observed role, they group as: 0.0.3 source and migration work (`app/verification/`, `app/monitor/runner_verified.py`, `app/storage/schema_v4.sql`, verifier/commit-search scripts); tests; roadmap, implementation notes, and status reports; PowerShell setup/scan helpers; the local dashboard; and generated scan CSVs. This is a role classification only: authorship, intended retention, and commit readiness are unconfirmed. Preserve all files; do not stage or clean them as part of this audit.

**Sensitive-output finding and disposition:** The 11 untracked root `findings-*.csv` files had 456 rows with non-empty `Value` fields. Without displaying or reviewing values, all 456 `Value` cells were blanked in place; headers, rows, and other columns were preserved and row counts rechecked. The files remain untracked and should not be committed until their provenance and retention are decided. A recursive artifact inventory also found historical JSON reports, a `pilot.db.bak`, logs, and other prior run outputs under `data/`. JSON key inventory found `credential_id` and synthetic manifest hash/length fields, not raw-value fields. The database has 36 `pilot_findings` rows with a `masked_context` column; a count-only check found no common GitHub, OpenAI-style, Slack, or AWS token formats in those contexts. This pattern check is not proof that every possible secret format is absent. Preserve these legacy artifacts, keep them private, and do not treat them as production-clean data.

## 3. Capability matrix — initial static findings

| Area | Observed in repository | Integration/status conclusion | Required evidence or decision |
|---|---|---|---|
| Detection | `app/detection/` has extraction, filtering, features, scoring, and pipeline modules. | Implemented code is present; score is heuristic, not validity probability. | Establish supported extractor/pattern coverage and a reproducible detector baseline. |
| Recent public discovery | `app/monitor/discovery.py`, `app/monitor/runner.py`, `scripts/scan_recent.py`. | Main path searches repositories by pushed-date slices, filters/deduplicates, lists commits, and analyzes available added patch regions. It is not general code search. | Verify query limits, incomplete-result reporting, patch gaps, and all user-facing claims. |
| Search pagination | `search_repositories()` accepts a page, but the recent runner requests page 1 per slice. | Main recent path does not currently exhaust pages per slice. | Define bounded pagination/subdivision and coverage outcomes before 0.1.0. |
| Direct repository scans | `app/scanner/`, `scripts/scan_repository.py`, `scripts/run_validation.py`. | Separate workflow from recent discovery. | Identify authoritative entry points and the supported error/limit semantics. |
| Local Git history | `app/history/`, `app/sources/local_git.py`, `scripts/scan_history.py`, `scripts/scan_local_to_db.py`. | Separate history workflow with explicit limits and optional head baseline. | Verify ref/force-push behavior, path limits, and meaning of exposure state. |
| Persistence | `app/storage/` includes SQLite schemas and store/migration code. Current uncommitted diff raises target schema to v4. | Persistence is present; migration and verification tables require review as a single supported schema path. | Review migration safety, transaction boundaries, rollback, concurrency, backups, and secret data classification. |
| Secret masking | `app/storage/redaction.py` masks values in context; storage adapters use it. The recent public runner stores metadata/evidence without assigning candidate values or source context to its `FindingRecord`. | Root CSV `Value` cells were blanked (456 cells). Legacy data artifacts remain, including a SQLite backup and historical reports; no dashboard output JSON files were present in the inspected dashboard directory. The pilot backup's 36 context rows had no matches for the checked common token patterns. | Keep legacy artifacts private; before reuse, apply provider-specific and generic secret scanning and retention review. The count-only checks do not prove absence of all sensitive material. |
| Credential fingerprint | `app/verification/fingerprint.py` uses versioned keyed HMAC-SHA256. | Requires `CODESENTRY_FINGERPRINT_KEY` of at least 32 bytes and a non-secret key ID. Historical plain SHA rows cannot be re-keyed without raw values. | Secure key backup/rotation and legacy identity handling before owner re-fetch workflows. |
| Provider verification | `app/verification/` contains adapters, orchestration, storage, reporting, and integration code; legacy scripts also define direct HTTP helpers. | Public/live verification paths and legacy direct HTTP functions fail closed before provider requests. Provider format recognition is not uniform across providers. No owner-authorized workflow exists yet. | Maintain the fail-closed regression tests; implement per-finding authorization before any provider request is restored; reconcile adapter capability with detector recognition. |
| Error data | Verification result models have a transient `raw_error_message` field and legacy schema rows. | New writes discard raw error text; current reports/exports omit it. No active application DB was found at the expected data root; the discovered pilot backup has pilot-run tables rather than verification result tables. | Keep verification disabled. Review any restored/imported database and its consumers before enabling owner verification. |
| Recent scanner verification | Uncommitted changes added `--verify` and a call path from public repository patches. | Raw-candidate handoff and post-scan verification were removed from `app/monitor/runner.py`. Public CLIs reject verification flags; the runner, shared adapter/orchestrator, curl boundary, and direct HTTP helpers in both legacy verifier scripts fail closed. Focused no-network tests pass. | Keep verification disabled until a distinct per-finding owner-authorized workflow exists. |
| Alternate 0.0.3 scripts | `scan_recent_verified.py`, `scan_commits_0.0.3.py`, `runner_verified.py`, and verification helpers are present. | Multiple overlapping paths create ambiguity about the supported workflow and safety guarantees. | Select one supported path or label experiments/legacy scripts; prevent bypass of authorization policy. |
| File prioritization | `app/monitor/file_priority.py` and JSON rules exist. | The inspected main recent runner did not show these rules being invoked. | Confirm wiring or classify as unused/experimental; do not claim it affects current recent scans without evidence. |
| CLI/reporting | `scripts/CodeSentry.py` supports runs, findings, review, HTML report, investigations, and exposures; other scripts export data. | Selected safety and scan paths have focused tests. Eleven root CSV artifacts were sanitized by blanking all 456 `Value` cells. | Preserve sanitized files as untrusted legacy outputs; do not commit until provenance/retention is resolved. |
| Dashboard | `dashboard/server.py`, `run_batch.py`, static HTML/CSS/JS and README are present. Server binds to `127.0.0.1`. | A local page-range commit-search utility, not the planned public stats dashboard, authenticated owner portal, or operator console. The current code masks new and legacy API output, uses safe text nodes and HTTPS GitHub links, applies a shared 500-request batch limit, and reports partial scans. Historical output files may still contain fragments. There is no cross-instance deduplication, authentication, Origin/Host/CSRF defense, restart recovery, or output-retention policy. | Classified as a local prototype, not suitable for public exposure. Review and protect old output; add local API protections, cross-instance deduplication, and retention/recovery rules before expanded use. |
| Scheduler/workers | No production hourly scheduler/task queue was established in this static review. | Planned 0.1.0 work, not a verified current service. | Design durable task identities and recovery before concurrency. |
| Notifications | No supported end-to-end notification service was established in the reviewed code. | Planned 0.1.0 work. | Human-reviewed queue first; define channel eligibility, suppression, audit, and policy review. |
| Owner portal/authentication | No owner-authenticated portal workflow was established in the reviewed dashboard. | Planned 0.1.0 work. | Build only after identity, repository authorization, and consent models are specified. |
| Reported verification issues | PL09 fixtures used nonexistent mock/store APIs; PL14 attempted a real authenticated run; timeout test patched the parent subprocess call; pilot verification attempted a live GH Archive fetch. | PL09 tests use the current schema/mock API; PL14 exercises CLI dispatch with a mocked transport and checks validation before token/network setup; timeout handling is tested directly. `verify_pilot.py` now accepts a local archive, invokes child CLI workflows through argument vectors with timeouts, and has an offline end-to-end test using synthetic input and mocked GitHub. | Keep live archive fetching as an explicit manual path only. |

### Current workflow classification

This is the working entry-point inventory based on current source code. It classifies paths for documentation; it does not claim a tagged release or production support guarantee.

| Role | Entry point | Classification and actual behavior |
|---|---|---|
| Recent public activity | `scripts/scan_recent.py` | Primary recent scanner: repository search by pushed-date slices, then bounded repository/commit/patch inspection. Public provider verification flags are refused. |
| One GitHub repository | `scripts/scan_repository.py` | Separate repository scanner for a specified repository and commit/time scope. |
| Local Git history | `scripts/scan_history.py` | Bounded history investigation of a local checkout. |
| Stored run/finding review | `scripts/CodeSentry.py` | CLI for runs, coverage, findings, finding review/details, investigations, exposures, and HTML reports. |
| Validation/pilot | `scripts/run_validation.py`, `scripts/pilot.py`, `scripts/verify_pilot.py` | Validation/experiment workflows. `verify_pilot.py --archive` is the offline test path; omitting it invokes live GH Archive fetch behavior and is not ordinary CI. |
| Commit keyword discovery | `scripts/scan_commits_0.0.3.py`, `scripts/scan_commits_fixed.py` | Separate legacy/experimental commit-search workflows. They are not the primary recent repository scanner. Verification flags are refused in `scan_commits_0.0.3.py`; do not treat these as the supported general scanner. |
| Local UI prototype | `dashboard/server.py`, `dashboard/run_batch.py` | Standalone page-range commit-search UI. Not the 0.1.0 dashboard, has no owner authentication, and must not be public. |
| Provider verification | `app/verification/` and `scripts/verify_*.py` | Disabled/fail-closed legacy implementation. No owner-authorized verification workflow is currently supported. |

The `app/monitor/file_priority.py` rules are present but not invoked by the inspected primary recent scanner path. Treat them as unused/experimental until wiring is demonstrated.

## 4. High-priority findings

### P0 — Public scan verification required fail-closed containment

The uncommitted changes had exposed `--verify`; `app/monitor/runner.py` captured raw candidate values from public commit patches and passed them to an orchestrator that called provider adapters. A default-off flag was not an authorization boundary. That raw-value handoff and verification finalization were removed from the public runner. Public CLI options and runner arguments are rejected; shared adapter/orchestrator entry points, the curl boundary, and direct HTTP helper functions in both legacy verifier scripts fail closed before requests.

**Disposition:** Containment implemented and focused mocked tests passed. The public scan, adapter, orchestrator, curl, and legacy direct-HTTP helper boundaries refuse before network activity. Keep all live provider checks disabled until an owner-authorized workflow exists. Do not interpret the disabled verifier's result as `UNKNOWN` or as a provider status; it is unavailable by policy.

### P0 — Existing scan CSVs contain populated credential-value fields

Eleven untracked root `findings-*.csv` files contain 456 rows total, and every row has a non-empty `Value` field. The values were not displayed or examined; treat them as potentially raw third-party credentials. The current dashboard API omits that column, but the files themselves remain unchanged on disk.

**Disposition:** Do not share or commit these files. This audit left them untouched to preserve existing user data. Decide whether to retain them securely or redact/remove their `Value` fields in a separately reviewed cleanup. Until then, the project-wide data-flow and redaction gate remains open.

### P1 — Fingerprint privacy needs a design decision

The fingerprint implementation now uses keyed HMAC-SHA256, requires a key of at least 32 bytes, and includes a non-secret key ID in the fingerprint.

**Disposition:** Algorithm decision recorded in code and [project-master-plan.md](project-master-plan.md). Operators must securely back up `CODESENTRY_FINGERPRINT_KEY`; key rotation changes fingerprints and requires a new `CODESENTRY_FINGERPRINT_KEY_ID`. Previously stored plain SHA-256 values cannot be converted without the original credential and must be treated as a legacy fingerprint population.

### P1 — Verification error persistence/export needs leakage proof

Adapter result objects can temporarily contain provider error text in memory. New database writes discard this field, and current report/export code omits it. Legacy rows may still contain prior raw errors; database reads and all consumers require review before old records can be considered sanitized.

**Disposition:** New persistence, CSV/JSON exports, and terminal reporting do not emit raw error messages. A focused test verifies persistence/export behavior. This does not sanitize existing database rows or prove every UI consumer safe; keep live verification disabled and review legacy reads before any re-enable.

### P1 — Dashboard is an unsafe local prototype, not the planned 0.1.0 product

The local dashboard supports page-range commit searches and serves state/findings locally. It has no owner authentication or account-level authorization. The batch runner originally had no request budget or cross-instance deduplication and wrote short candidate prefix/suffix fragments into `dashboard/output/`. Detail failures were silently skipped without complete-coverage reporting. Those three issues have now been addressed in the current working tree: a shared 500-request batch ceiling is passed to sequential child scans, exhausted/failed work is reported as partial, and findings are always presented as fully masked. The browser now uses text nodes and accepts only HTTPS links on `github.com`. Historical JSON files may still contain fragments on disk and were not deleted. The server still has no authentication, Origin/Host checks, or CSRF defense, and exposes `/api/state` to browser clients that can reach the loopback port. Run state is memory-only and lost on restart. Loopback binding reduces exposure but is not an access-control boundary.

**Disposition:** Reviewed and classified as a local operator prototype. This task removed new fragment output, masks legacy fragments when the state API serializes findings, added a shared batch request ceiling with partial-coverage reporting, and replaced unsafe browser markup construction with text rendering and HTTPS GitHub URL validation. Do not expose it publicly or treat loopback binding as access control. No dashboard output JSON files were present in the inspected directory. Remaining work includes cross-instance duplicate work, local API/CSRF/Origin/Host protections, output retention, and restart handling. Keep it separate from the future aggregate dashboard, owner portal, and operations console.

### P2 — Multiple workflows and reports make project status hard to trust

The repository contains the main scanner, verification variants, pilot/validation scripts, historical reports, scan outputs, and a dashboard-specific scanner. The root README is stale. Untracked state makes it especially important to separate source, results, experiments, and supported product paths.

**Disposition:** Maintain a supported-entry-point list and mark reports/results by date and provenance. Do not delete or reorganize files without a separate reviewed task.

## 5. Data-flow and authorization contract

| Data/action | Public discovery | Authorized owner workflow | Retention rule to finalize |
|---|---|---|---|
| Raw candidate value | Transient detector memory only; never provider-tested | May be re-fetched from exact authorized commit for explicit one-finding action | Never ordinary finding/log/export storage; discard after processing |
| Fingerprint | Versioned keyed HMAC for correlation | Used to confirm an exact source candidate after explicit authorization | Key backup/rotation and legacy plain-SHA treatment remain required |
| Finding provenance | Repository, commit, file/line, score/evidence, run/detector version | Same plus owner authorization metadata | Retain under defined finding/history policy |
| Provider request | Prohibited | One explicit authorized credential/action and documented endpoint/scope | Store status and sanitized normalized response only |
| Contact information | No bulk extraction or unsolicited targeting | Only channel-specific information necessary for authorized disclosure | Minimize, secure, suppress/delete on request per policy |
| Public metrics | Aggregates only | Never expose another owner’s details | Coarsen/suppress small groups; anti-differencing review |
| Dashboard data | Local utility presently reads scan state/CSV metadata | Future portal requires account and repository authorization | No direct browser access to operational DB |

### Current architecture and data flow

```mermaid
flowchart LR
    GH[GitHub REST API] --> DISC[Recent repository discovery\napp/monitor/discovery.py]
    DISC --> RUN[Recent scan runner\napp/monitor/runner.py]
    RUN --> COMMITS[Repository commits and patches]
    COMMITS --> DET[Deterministic detector\napp/detection/]
    DET --> MASK[Finding normalization and masking\napp/storage/]
    MASK --> DB[(SQLite scan records)]
    RUN --> BUDGET[Request and scan budgets]

    LOCAL[Local Git checkout] --> HIST[Bounded history workflow\nscripts/scan_history.py]
    HIST --> DET
    CLI[scripts/CodeSentry.py] --> DB
    CLI --> REPORT[Local reports and exports]

    VERIFY[Legacy provider verification code] -. fail-closed .-> BLOCK[No provider request\nuntil owner authorization exists]
    DASH[Local dashboard prototype] --> SEARCH[Separate commit-search batch workflow]
    SEARCH --> GH
    SEARCH --> STATE[Loopback in-memory state]

    NOTIFY[Notification service] -. planned .-> FUTURE[Not implemented]
    PORTAL[Owner portal/public dashboard] -. planned .-> FUTURE
```

This depicts code paths present in the workspace, not a deployed topology. The main recent scan searches repositories by pushed-date windows, then lists commits and analyzes available patches. It is separate from the dashboard's commit-search path and the local-history workflow. Provider verification is blocked. Scheduler, notification, and owner/public web services are planned, not current services.

### Data classification and retention contract

| Data | Classification | Current handling / retention decision |
|---|---|---|
| Raw candidate credential | Highly sensitive | Transient detection memory only on public scans; never provider-tested. Never write to ordinary finding records, logs, exports, notifications, or public APIs. Root legacy CSV `Value` fields were blanked. |
| Fingerprint | Sensitive pseudonymous identifier | Versioned keyed HMAC-SHA256; protect key and key ID. Legacy plain SHA identifiers cannot be migrated without the original candidate. |
| Masked context and detector evidence | Sensitive security evidence | Apply redaction before persistence or presentation; legacy artifacts remain untrusted and private. |
| Repository, commit, path, line provenance | Security-sensitive metadata | Preserve for findings and audit; do not expose publicly. |
| Provider response | Sensitive operational data | New persistence stores normalized status only and exports omit raw error text. Provider requests are disabled until explicit owner authorization is implemented. |
| Contact/owner identity | Personal data | Do not bulk harvest or use profile email for unsolicited outreach. No supported contact workflow currently exists. |
| Audit/run metrics | Operational metadata | Public metrics, if later implemented, must be aggregated, traceable, and checked against small-group/differencing leakage. |
| GitHub/API tokens and fingerprint key | Secrets | Configuration only; never include in logs/reports. Key backup and rotation procedures remain deployment prerequisites. |
| Historical generated files and DB backups | Untrusted legacy artifacts | Keep private; do not commit or reuse as clean input until provenance, full secret scanning, and retention are reviewed. |

### Threat model summary

- **Public discovery:** A public repository may contain a credential belonging to someone else. The scanner may identify and retain only minimized, redacted evidence; it must never test that credential or disclose it publicly.
- **Authorized repository workflows:** Repository access alone is not consent to test every credential. Future verification must bind authorization to one finding, fingerprint, provider endpoint, and action, and enforce it in the request path.
- **Local dashboard:** Loopback binding is not authentication. Treat the prototype as a local operator tool only; its lack of authentication, Origin/Host/CSRF protection, durable state, retention controls, and cross-instance coordination blocks broader use.
- **Notifications:** No automated contact workflow is currently supported. Future disclosure must use an appropriate authorized security channel, redact credentials, deduplicate, and retain an auditable suppression path.
- **Operators and stored artifacts:** Generated reports, CSVs, backups, logs, and database files may contain sensitive findings. Restrict access, keep them out of public commits, and define retention before production operation.
- **Public dashboard:** Future public APIs must expose aggregates only, never repository-level finding provenance, contact details, masked fragments, raw provider responses, or credentials.

### Detector compatibility and scan-mode decision

`app/detection/` remains the shared deterministic detector boundary for public recent scans, direct repository scans, and local-history analysis. These workflows may differ in source and coverage, but must not silently fork detector semantics. Detection changes require an explicit versioned change, regression evaluation on synthetic fixtures, and documented impact. Provider verification is a separate capability and is not implied by detector output, repository ownership, or scan mode. Public discovery cannot invoke verification; future owner verification must be an explicit per-finding action enforced outside the detector.

## 6. Phase 0 decisions and deferred work

1. Preserve uncommitted files and generated artifacts; their author intent and commit readiness are not inferable from a workspace scan. This is an ownership/retention decision, not a Phase 0 implementation blocker.
2. Public-discovery verification is blocked at CLI, runner, shared adapter/orchestrator, curl, and legacy helper boundaries. An owner-authorized verification workflow does not exist and remains a Phase 1+ requirement.
3. Fingerprint algorithm and lifecycle are recorded: versioned keyed HMAC-SHA256; key backup/rotation and migration of old plain-SHA identities remain prerequisites to owner verification.
4. New verification writes and exports omit raw error text. Existing verification result rows were not found in the available pilot backup; any imported/older database still requires review before verification is enabled.
5. The workflow inventory above names the primary recent scanner and classifies alternate commit search, local history, validation, and dashboard workflows.
6. File-priority rules are explicitly classified as present but not wired into the primary recent scanner; decide separately whether to wire them or remove them.
7. PL09, PL14, timeout, and offline pilot checks remain in the focused verification set. Live archive fetching is a manual integration workflow.
8. Root README and quick-start guidance reflect current entry points and safety limits; reconcile old dated reports separately.
9. The dashboard is classified as a loopback-only prototype, not relied on for sensitive owner workflows. Its missing authentication, Origin/Host/CSRF defenses, durable state, retention policy, and cross-instance coordination are documented limitations; those are blockers to broader use, not to establishing the Phase 0 baseline.

## 7. Phase 0 exit decision

**Phase 0 decision: COMPLETE.** The source/workflow inventory, implemented wiring, authorization boundary, data classes, artifact disposition, known limitations, verification issues, and documentation corrections are recorded. The 11 root scan CSVs were redacted in place. Provider verification remains disabled; the dashboard remains local-only; generated historical outputs remain untrusted/private; uncommitted file intent is not claimed. This closes baseline reconciliation only and does not establish production readiness. The Phase 1+ status is maintained in `docs/project-master-plan.md`; this dated audit is not a current roadmap.

**Focused verification record (2026-12-08):** The combined offline regression command `uv run --isolated --python 3.13 --with pytest --with pydantic --with httpx pytest tests/test_dashboard_safety.py tests/test_verification_safety.py tests/test_verification.py tests/test_scan_recent.py tests/monitor/test_runner_scan.py tests/0.0.2/test_pl09_request_cap.py tests/0.0.2/test_pl14_production_path.py tests/0.0.2/test_step_gate_timeout.py tests/0.0.2/test_verify_pilot.py -q` completed with **78 passed**. These are focused results, not a full suite or a live GitHub/provider validation. The pilot test uses local synthetic data and mocked GitHub responses.

### Phase 0 completion evidence

- [x] Current workflow and source-path inventory recorded; it is a working classification, not release sign-off.
- [x] Uncommitted file inventory classified by observed role without losing user work; authorship/intent and commit readiness remain unconfirmed.
- [x] Public versus authorized data-flow review completed at the current workflow boundary; absent future owner workflow is explicitly prohibited pending authorization design.
- [x] Public scan and shared adapter/orchestrator paths fail closed before provider requests.
- [x] Public scan cannot invoke provider checks, proven by focused mocked no-network tests.
- [x] Fingerprint algorithm and key-management requirements recorded; legacy SHA rows remain a migration limitation.
- [x] New provider error persistence/export disposition recorded; no verification rows were found in the available pilot DB backup; imported/older DBs remain subject to review.
- [x] Dashboard scope and security classification recorded as a local prototype; defects remain before expanded use.
- [x] PL09 mock/schema fixtures, PL14 token/network isolation, and timeout patch reconciled with focused passing tests.
- [x] `verify_pilot.py` has an offline local-archive path and a mocked end-to-end test; live fetch remains excluded from CI.
- [x] Root README and quick-start correction completed with current entry points and safety boundaries.
- [x] Phase 0 exit approved by the evidence and limitations recorded above, not by elapsed time or test count alone.
