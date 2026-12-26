# CodeSentry dashboard product and API brief

This brief is for the public dashboard and authenticated owner workspace. It
describes product features and data boundaries; it does not claim that the
current SQLite-backed 0.1.0 prototype is ready for public deployment.

## Product boundaries

- The public dashboard explains CodeSentry and reports privacy-safe aggregate
  activity only.
- The owner workspace shows findings only for repositories the signed-in
  identity is authorized to access.
- The owner may perform one provider check for one eligible finding only after
  authenticating, confirming ownership or authority, and consenting to that
  provider request. The scan and disclosure worker never test credentials.
- No screen, API response, browser storage, email, or telemetry may contain a
  raw credential value. A masked display is still sensitive and remains behind
  owner authorization.
- A detector result is a candidate, not proof that a credential works, is
  active, or belongs to the repository owner.

## Public dashboard

### Recommended page sections

1. **Clear introduction:** explain the commit-message search workflow and link
   to methodology, responsible disclosure, privacy, and project source.
2. **Service status:** show whether the public API is responding and when the
   aggregate snapshot was generated. Do not imply that API health means a scan
   completed successfully.
3. **Coarse activity cards:** total scan and candidate counts, with the
   existing minimum group size of ten and round-down behavior. Label them as
   candidates, not confirmed leaks.
4. **Seven-day activity trend:** show only days that meet the suppression
   threshold. Avoid arbitrary date filters that can enable differencing.
5. **Coarse category summary:** add only after the API applies the same
   suppression independently to each category. Combine or omit small groups.
6. **Coverage and limits:** explain keyword-based commit search, configured
   time/page bounds, GitHub indexing delay, unavailable commit details, and
   partial coverage. Never describe a bounded run as complete global coverage.
7. **Responsible disclosure explanation:** describe published security-file
   contacts, owner profile fallback, review/delivery states, and how an owner
   can request correction or suppression.
8. **Trust and methodology:** publish detector version, local-review version,
   update cadence, and known limitations only when those values come from
   trustworthy persisted run metadata.
9. **Owner entry point:** a distinct sign-in action with a short explanation
   that private repository findings are never public.

### Public data allowlist

Existing routes in `app/v8/public.py` are:

- `GET /api/v1/public/stats`
- `GET /api/v1/public/findings-trend`
- `GET /api/v1/public/metrics`
- `GET /api/v1/public/health`

Keep responses at aggregate level. Do not add repository names, owners,
contacts, scan IDs, commit hashes, file paths, finding IDs, masked contexts,
fingerprints, provider-check results, or candidate text. The current API reads
operational SQLite tables directly; before production, move this surface to a
shared managed database or publish a separately maintained aggregate snapshot
with a narrow read-only contract.

### Public UX states

- Loading state that does not flash fabricated zero values.
- Distinguish `0` from suppressed/insufficient data in explanatory copy.
- Stale snapshot state with its generated timestamp.
- API unavailable state that does not show old counts as current.
- Partial coverage explanation near scan activity, not hidden in a footer.
- Accessible chart text/table equivalent, keyboard support, reduced motion,
  and mobile layout.

## Authenticated owner workspace

### Recommended navigation

1. **Overview:** authorized repository count, open candidate count, unresolved
   owner actions, recent activity, and a plain-language explanation of what
   those counts mean.
2. **Repositories:** authorized repository list, authorization state, last
   observed scan timestamp where available, and the safe source link.
3. **Findings:** paginated/incremental table with repository, file and line,
   commit link, detector type/provider, change direction, local-review state,
   and a minimal masked context. Include filters for repo, provider, status,
   date, and added/removed lines, with stable pagination.
4. **Finding detail:** evidence and provenance, why it was flagged, what the
   local review concluded, and remediation guidance. Keep hidden credential
   characters hidden; do not add a reveal toggle.
5. **Provider check:** for an eligible individual finding, show the known
   provider or a fixed allowlisted provider chooser. Explain provider response
   limitations, ask for explicit authorization and confirmation, then perform
   one fixed safe GET request. Display `active-like`, `rejected`, or
   `inconclusive` response semantics with timestamp and provider. Never call
   arbitrary URLs or offer bulk checks.
6. **Account activity:** a paginated history of sign-ins, repository
   authorization changes, provider-check attempts, consent changes, and
   result-email requests. Show safe status and timestamp only.
7. **Notifications and privacy:** verified destination, notice status, consent
   history, revoke controls, and delivery failure state. Never display other
   recipients' addresses.
8. **Help and remediation:** rotate/revoke the provider credential, inspect
   repository history, replace hard-coded values with a secret manager, and
   contact the project for a false-positive review.

### Important owner flows

- **Sign-in and repository authorization:** make the identity and repository
  scope visible before showing any finding. Explain unsupported organization
  repositories until an approved GitHub App ownership proof exists.
- **Finding triage:** allow an owner to mark a candidate as acknowledged,
  remediated, or false positive with a short note that warns against entering
  secret values. Keep these states separate from provider response status.
- **Provider check:** show a confirmation summary with the finding, provider,
  fixed endpoint purpose, and exact one-time consent. After the request, show
  only a redacted status record. Handle revoked consent, expired provenance,
  source mismatch, fingerprint mismatch, timeout, rate limit, and unsupported
  provider as explicit safe outcomes.
- **Result email:** send only after a separate owner request to a verified
  account destination. Include a safe link and provider/status metadata only.
- **False-positive feedback:** capture a reason category and finding ID, never
  the credential value. Give a clear pending/accepted/rejected state.
- **History:** provide account-wide pagination and filters, not only current
  repository activity. The existing `GET /api/v1/owner/activity` route is the
  starting point.

### Owner data and access rules

- Treat every finding detail request as an authorization check, not just the
  initial repository list request.
- Enforce repository access on the server for every list, detail, provider
  check, history, and email action.
- Do not trust client-supplied owner names, provider names, fingerprints,
  findings, or scan state; re-derive them from persisted authorized records.
- Keep account activity and audit details allowlisted and redact IP/user-agent
  data from owner-facing responses unless a separately reviewed need exists.
- Use cursor or stable keyset pagination for findings and activity in the
  production database; do not load an owner's entire history at once.
- Return consistent request IDs and safe error codes so the UI can explain
  outcomes without exposing provider or database exception text.

## Operator experience (private, separate from both dashboards)

The operator API currently exposes health, stored schedule settings, emergency
stop, and audit routes, but it has no operator UI and does not launch a worker.
If an operator console is built later, it should include:

- Run history with status, start/end, elapsed time, coverage, retries, request
  counts, and a visible partial-coverage reason.
- A durable job queue view with queued/running/succeeded/failed states and
  retry controls that preserve idempotency.
- Notification reconciliation showing eligible, drafted, held for approval,
  suppressed, submitted-to-SMTP, and failed counts separately.
- Emergency stop status and a two-step audited action.
- Audit search by actor/action/time with no secret material or raw provider
  response bodies.
- Configuration validation for schedule, DB connectivity, SMTP readiness, and
  secret presence without ever returning secret values.

Do not expose operator controls through the public dashboard or owner account.

## API contracts still needed before production

- Replace direct SQLite request connections with a managed shared PostgreSQL
  connection strategy and production migrations.
- Make scanner, 0.1.0 API, and public aggregation use the same durable data model,
  or define an idempotent publisher that writes only sanitized aggregates.
- Add a schedule-trigger contract with authenticated invocation, idempotency
  key, one-active-run enforcement, durable run state, and missed-run recovery.
- Add public snapshot freshness and run-coverage fields without exposing run
  identifiers or small cohorts.
- Add owner-facing finding detail and remediation contracts with explicit
  schemas and field allowlists.
- Add acceptance coverage for auth isolation, CSRF, OAuth replay, rate limits,
  ownership checks, provider adapters, email idempotency, and data redaction.

## Suggested delivery order

1. Choose/finish the shared PostgreSQL schema and migrations.
2. Connect worker persistence and 0.1.0 APIs to that shared database.
3. Implement durable cloud job trigger, lock/lease, retries, and run telemetry.
4. Freeze public and owner API response models and add acceptance checks.
5. Build the public UI against sanitized sample data, then the live aggregate
   API.
6. Build the owner UI against authenticated sample responses; test access
   isolation before connecting real findings.
7. Run a production-like job with SMTP disabled, inspect coverage, then verify
   notification behavior in a controlled recipient environment.
