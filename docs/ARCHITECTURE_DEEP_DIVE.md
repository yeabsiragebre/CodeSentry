# CodeSentry architecture deep dive

This document describes the source visible in the current repository snapshot. It distinguishes current local behavior from the future remote/Vercel design. It is not a security certification, and the project is not yet a production cloud deployment.

## 1. System purpose and boundaries

CodeSentry searches public GitHub commit messages for a versioned set of phrases, asks GitHub for matching commit details, parses returned patch data locally, extracts potential credential candidates, stores redacted evidence and counters in SQLite, optionally requests a metadata-only AI triage decision, and can create disclosure drafts for review.

Its result is a candidate. The scanner does not prove a credential works, test it against its provider, or establish who owns it. Search results are limited by GitHub indexing, the per-query result window, selected page range, time/request/commit limits, returned patch availability, rate controls, and network/API errors.

## 2. Entrypoints and process lifecycle

### `scan-complete.ps1`

The interactive Windows wrapper gathers or accepts scope, page size/range, concurrency, and safety limits. It loads supported local `.env` settings, starts the Python scanner, captures scanner output, extracts the run identity and result, then performs configured post-scan reporting/review workflow. It does not make a multi-hour scan complete merely because the requested command returned: the Python result, process exit, run ID, stop reason, and final database status all matter.

### `python main.py schedule`

This is the supported completion-driven scheduler process. It performs one scan and its configured post-scan work, waits 30 minutes, then starts the next dynamically windowed scan. Keep exactly one instance under a process supervisor. Windows Task Scheduler can start that process once at logon or startup; a repeated trigger is unnecessary and risks overlapping copies. This local SQLite process is not a production cloud scheduler.

### `scripts/scan_commits_v6.py`

The primary Python CLI parses/validates scan options, builds the GitHub client and store, runs the commit search coordinator, reports summary and exit state, and handles optional post-scan review. Direct invocations may require the environment to be loaded separately; the PowerShell wrapper has its own `.env` loading path.

### `scripts/CodeSentry.py`

Operator CLI for listing runs/findings/coverage, reports, and disclosure queue/review/send actions. A database run status and the wrapper's user-facing “finished configured scope” outcome are related but distinct facts.

## 3. Commit-search planning

The current keyword set is version `v4` in `app/monitor/commit_search.py`, with 19 phrases. `DEFAULT_PER_PAGE` is 100 and `SEARCH_RESULT_WINDOW` is 1,000. Thus, a query can expose at most ten full pages at 100 results per page in the configured search window; this does not mean only ten commits exist.

`CommitSearchConfig` validates positive time/window bounds, per-page range 1–100, accessible page range, worker count, optional request cap, commit cap, and time cap. Current Python default is 16 workers, ten pages, 100/page, no unique-commit cap (`max_commits=0`), a one-hour direct CLI time limit, and configured search pacing. The PowerShell wrapper can pass different bounds; always read the run's recorded `config_json` for the actual values.

The requested UTC time interval is split into consecutive slices. A logical page task is identified by keyword, time slice, page number, page size, and keyword-set version. Search tasks are persisted so progress can be represented as pending, leased, completed, incomplete, failed, or deferred. Search-index changes and overlapping windows can still cause duplicates; commit identities and database uniqueness/deduplication prevent repeated findings from becoming separate logical commits.

## 4. Worker pool and API path

Workers claim distinct queued search-page tasks. They are not assigned one keyword each, and every worker does not repeat every page. Work distribution is dynamic: a worker that becomes free can claim another queued task. Search and commit-detail work share the configured concurrency/rate controls, so the configured number is a ceiling for concurrent tasks rather than a promise that all workers remain active.

The GitHub layer wraps HTTP transport, token/account rotation, per-account budget/rate tracking, retry handling, and request metrics. Rotation can select another configured token after account-specific limits; it cannot bypass global/search resource or secondary limits. Relevant response/request data is summarized as counters and timings. The system should not equate “zero primary rate-limit events” with “all pages complete.”

Per page, the scanner receives commit summaries and then fetches details needed to inspect patches. Some commits are unavailable (for example, a 404 after search indexing); transient errors can be retried, while permanent unavailable details should be counted and the run should continue. Coverage tracks completed/incomplete/failed/deferred pages, discovered/inspected/skipped/failed commits, requests, retries, rate limits, stop reason, and elapsed time. Run status may be `PARTIAL` even when the selected task range is finished, because the provider response itself may be incomplete or work may have been deferred.

Resume is intended to use saved task progress and re-fetch unfinished work while persistence prevents duplicate commit findings. Resume compatibility is constrained by detector/keyword version and task parameters. A code/config change can require a fresh run rather than resuming old tasks. The scheduler architecture still needs a carefully designed automatic resume/reconciliation policy before it can guarantee recurring coverage.

## 5. Patch parsing and local credential detection

### Diff handling

Returned commit patches are parsed into changed regions. Added and removed lines can be treated differently so a credential removed by a remediation commit is still visible as historical exposure evidence. File path, line range, commit SHA, repository identity, detector/rule versions, and safe evidence are retained for audit. A commit without a usable patch or detail response must not be counted as fully inspected.

### Extraction and deterministic filtering

Candidate extraction finds likely assignments and provider-shaped strings using local patterns. Assignment context includes common secret/key/token/password/auth fields and structured source formats. The pre-filter layer removes obvious empty values, references/sentinels, placeholders, test/mock values, documentation examples, low-information/repetitive strings, and other known non-secret patterns. The precision layer adds provider-specific shape and high-signal generic assignment/context checks. Scoring/evidence code computes rule-based support and reports a candidate type/status; it remains heuristic.

False-positive filtering has a tradeoff: aggressive generic rejection lowers noise but can suppress unusual real keys. The right measure is a labeled fixture set with known expected outcomes by provider and context. This is why the new 500-row corpus is deliberately labeled `placeholder` or `credential_shaped_synthetic`; the latter is a format fixture, not a real secret or proof of a true positive.

### Candidate persistence and redaction

The intended storage boundary persists masked context, structured provenance, scores/status, and keyed fingerprints rather than raw candidate values in ordinary finding fields. Raw candidates can still exist transiently in scanner memory while the current post-scan review stage runs; the request boundary must be enforced before network transmission and references should be discarded after processing. Database, reports, and exports still need private handling because they contain repository and commit provenance.

## 6. AI review in detail

### Trigger and inputs

AI review is optional and disabled by default. When enabled, candidates collected for the run are batched. Each request currently contains an index, bounded provider-pattern label, syntactically validated field name, safe file extension, value length, and booleans describing letters/digits/symbols. It does not include the value, a masked fragment, source context, entropy, repository identity, commit SHA, or contact data.

The default model is `openai/gpt-oss-120b` via the Groq OpenAI-compatible chat-completions endpoint. Model and endpoint can be configured through `CODESENTRY_AI_REVIEW_MODEL` and `CODESENTRY_AI_REVIEW_ENDPOINT`; API key comes from `GROQ_API_KEY`. Batch size and timeout are bounded by settings. Requests use deterministic temperature and request JSON output.

### Response validation and persistence

The response must contain one result per submitted index, with no duplicate/out-of-range indices, supported `PASS`/`FAIL` decision, and an allowed reason code. Unsupported output or schema mismatch becomes an error rather than a permissive pass. `PASS` is further constrained to reason codes that indicate provider shape or credential assignment. Review rows record run/finding identity, decision, categorical reason, model, prompt version, review timestamp, and optional keyed fingerprint. The raw candidate is not written by this stage as a normal value field.

### Failure handling

Each batch has bounded retries with increasing waits. Final errors are categorized without response text: timeout, HTTP status, transport, malformed JSON, invalid schema, missing response fields, or unexpected error. These categories help separate provider outage from prompt/schema mismatch. A failed or missing review is not evidence of a placeholder and should not be silently converted into a successful review.

### What AI can and cannot establish

Metadata-only review protects candidate values from the AI vendor, but it gives the model less evidence. It can estimate whether the *shape and field metadata* resemble a credential. It cannot inspect exact entropy, look for embedded placeholder words, confirm a token prefix/length combination in the raw value, or establish whether a value is real/active. A `PASS` is not a validity check, and an `ERROR` is a system failure/unknown outcome, not a negative credential label.

The historical database has many `ERROR` rows and no detailed old error class. This prevents retrospective diagnosis. The 500-row synthetic corpus provides a repeatable offline baseline, but its credential-shaped fixtures are explicitly nonfunctional. Evaluation should report confusion matrix, precision, recall, false-positive rate, false-negative rate, and error rate separately. Do not use synthetic strings to query provider APIs. Human review remains required for disclosure.

## 7. SQLite persistence and schema responsibilities

The local database is `data/CodeSentry.db`. Migrations in `app/storage/` create and evolve tables while `Store` and adapters centralize persistence. Core logical records include:

- `scan_runs`: scope, configuration/version metadata, start/end/status/stop reason and aggregate counters.
- `commit_search_tasks`: idempotent search page state, lease/progress and task outcome.
- `run_commits`: per-run repository/commit inspection status.
- `repositories`: repository identity and source classification.
- `findings`: redacted finding provenance, evidence, type/status/score and first/last run identity.
- `run_stats` and coverage metadata: normalized totals, request/worker metrics, incomplete/truncated/deferred coverage.
- `ai_finding_reviews`: categorical model decision, reason, model/prompt version, timestamp and optional keyed value fingerprint.
- disclosure draft, suppression, contact/delivery-attempt tables: approval and notice workflow state.

Exact columns evolve by migration; use the current schema and CLI rather than treating old reports as schema specifications. SQLite is suitable for local single-machine operations. It is not the shared job database for multiple cloud workers.

## 8. Contact discovery and disclosure workflow

The disclosure service resolves email addresses using contacts published by the affected repository in `SECURITY.md`/`security.txt`, with the owner's publicly exposed GitHub profile email as an additional recipient or fallback when available. It must not use commit-author emails or unrelated repositories' addresses. Discovery can involve GitHub API and repository-content calls, cache results, and encounter unavailable/rate-limited endpoints.

The service applies evidence/provenance and suppression/deduplication rules, then queues a draft. Repo-level grouping means one notice can represent several findings in the same repository; finding count and draft count are not equal. Draft content omits the candidate value and links to the public commit/file location. A human reviews and explicitly approves/rejects/suppresses before sending under the default policy.

SMTP has bounded retry/error handling and stores attempts/status. `SUBMITTED` means SMTP accepted a message for processing; it does not prove inbox delivery. Retry policy must balance transient failure recovery against duplicates, and all future remote delivery should be idempotent per repository/draft/recipient while protecting addresses in logs and reports.

## 9. Reporting and audit tools

The scanner's final summary should be read as an operational report: requested scope, start/end, elapsed time, worker ceiling/peak, requests/retries/rate limits, inspected/skipped/failed commits, page/task outcomes, findings, and stop reason. It must clearly distinguish `finished within configured bounds` from complete provider coverage.

`scripts/analyze_scan_efficiency.py` opens SQLite read-only and prints aggregate run configuration, throughput, failures, request ratios, coverage response counts, and available request/wait telemetry. It does not read candidate values.

`scripts/audit_finding_reviews.py` opens SQLite read-only and shows finding provenance plus AI and notice status. Its `--summary` mode counts AI decisions, notice states, and findings with accepted SMTP submission without exposing recipient addresses or credential values. CSV output contains these same safe fields and must remain private.

## 10. Configuration and secrets

Project settings use the `CODESENTRY_` prefix. GitHub tokens, Groq API key, and SMTP credentials belong in local `.env`/deployment secret stores and must not be logged or committed. `scan-complete.ps1` has a dotenv-loading path; Python modules otherwise read process environment, with disclosure settings also supporting local `.env` parsing. Avoid printing settings for diagnostics. If a token is accidentally exposed, revoke and replace it.

Relevant AI settings include enable flag, model, endpoint, timeout, and batch size. Disclosure has separate email-enabled, auto-send-enabled, and human-approval-required controls. Safe defaults should remain conservative. Changing an environment variable must be reflected in the process that executes the scanner; editing `.env` after a long-running process starts will not change that process's current environment.

## 11. Deployment target: Vercel plus persistent worker

Vercel is appropriate for a public web frontend and short API requests, not the current multi-hour scanner. A future design should separate:

1. Vercel frontend: authenticated operator pages and sanitized public aggregate pages.
2. Narrow API: explicit allowlisted aggregate responses; no raw finding, email, token, patch, or operational table access.
3. Persistent Python worker: scan, detail retrieval, local detection, review stages and report generation.
4. Managed PostgreSQL: durable run/task state, leases, idempotency and multi-worker coordination.
5. External durable scheduler/queue: trigger, missed-run reconciliation, retry and single-active-scope policy.
6. Secret manager: GitHub/Groq/SMTP values scoped to the worker, never shipped to browser code.

The existing SQLite file should not be mounted into ephemeral Vercel functions as a database. Before remote schedules, implement durable task leases, run-window watermarks, resume compatibility, overlap handling, missed-run repair, stop signals, migrations/backups, and operational alerts. Start the Vercel UI with synthetic/sample data and read-only aggregate endpoints; do not publish the current dashboard as-is.

## 12. Synthetic evaluation corpus

`scripts/generate_synthetic_eval.py` writes `data/evaluation/synthetic-credential-corpus.csv` with exactly 500 rows: 250 placeholder cases and 250 credential-shaped synthetic cases, distributed across ten provider families, varied field names, and context labels. Every credential-shaped value contains a conspicuous `SYNTHETIC` marker and is unusable. The second label means “looks like a credential-shaped detector input,” not “genuine credential.”

Regenerate it with:

```powershell
.\.venv\Scripts\python.exe scripts\generate_synthetic_eval.py
```

This is currently a labeled data artifact, not yet a full evaluation runner. The next useful implementation is a local harness that loads each row, invokes extraction/filtering/scoring, compares output with the expected class, and emits safe confusion-matrix results. AI evaluation must use synthetic values only and preserve the metadata-only API payload boundary. The corpus intentionally includes low-information sequences, templates, unset values, provider-like prefixes, environment placeholders, JSON/YAML fields, and varied formats; it does not claim exhaustive coverage of all providers or language grammars.

## 13. Current limitations and non-claims

- Detection is heuristic and may both miss real credentials and flag false positives.
- Metadata-only AI review cannot judge the actual value and has a historically high error rate.
- GitHub search is indexed and bounded; selected pages are not exhaustive public GitHub coverage.
- Search response `incomplete_results`, unavailable commit details, deferred tasks, and time limits reduce coverage.
- A large token pool does not bypass shared/secondary GitHub limits.
- Local Task Scheduler still depends on the workstation being powered on and available.
- The local dashboard is not a hardened public web app.
- SQLite is not a remote multi-worker coordination layer.
- SMTP acceptance does not establish inbox delivery.
- No license has been selected.
- Compilation/lint checks do not establish production readiness; tests and deployment acceptance checks remain necessary.

## 14. Function-level execution trace: primary commit search

This section follows the actual orchestration order and the principal functions that participate. Private helper names are included because they explain where state and failures move.

### 14.1 Plan and create the run

1. `CommitSearchConfig.__post_init__` rejects invalid hours, slice sizes, page size, inaccessible page range, negative commit/request limits, invalid worker counts, bad pacing, or an empty keyword list. It does not claim the scope can finish inside the time budget.
2. `build_commit_query` validates a single-line keyword and timezone-aware interval, normalizes both ends to UTC, and constructs the provider search query.
3. `split_time_window` divides the requested interval into contiguous, non-overlapping UTC intervals no longer than `slice_minutes`.
4. `make_search_pages` validates and creates one `SearchPage` object per requested page with keyword, window, page number, page size, and keyword-set version.
5. `run_commit_search` calculates detector/precision hashes, obtains or builds a `RequestBudget`, builds all initial tasks, and asks `Store.start_run` to persist the run and those tasks before API work begins. That persistence is the recovery anchor.

If a run is resumed, `run_commit_search` loads its source, detector hash, saved tasks, run commits and request count. It refuses incompatible detector/page-size/keyword-set state. It reconstructs pending/failed/deferred/incomplete/abandoned-leased work, uses the saved run identity, and relies on finding/commit uniqueness to avoid duplicate persistence. A resumed run is not simply a new query with an old label.

### 14.2 Claim, execute, and finish a page

`run_commit_search` defines local task helpers:

- `queue(page)` makes sure the task exists in SQLite before adding it to the in-memory deque.
- `make_task(page)` persists and attempts to lease the task. A task already claimed elsewhere is not duplicated by that worker.
- `defer(page)` records a task as deferred when the time/budget/stop condition prevents work.
- `fetch(endpoint, is_search=...)` routes through the configured GitHub client's `_request`; request accounting, token/rate behavior, retries and error mapping live below this wrapper.

The runner keeps a bounded executor and a set/map of futures. The main thread schedules work only while the configured worker capacity and global stop conditions permit. Worker completion is consumed by the coordinator; writes to SQLite happen in the controlled coordinator path rather than arbitrary worker threads. This minimizes concurrent DB writes while HTTP work overlaps.

A search response yields commit summaries and page metadata. The runner checks response completeness/truncation and records page counters. It arranges detail fetches for candidate commits, with enough task linkage that a page is not marked completed until its returned items have been accounted for. `total_count` is provider search metadata, not the number of commits inspected in this local run.

### 14.3 Deduplicate and inspect a commit

`inspect_commit(item, prefetched_detail=...)`:

1. Extracts repo ID/name, SHA, HTML URL, and API URL. Invalid/missing identity is a failed item.
2. Uses `(repo_id, sha)` for per-run duplicate suppression. Previously completed or known commits can be skipped.
3. Upserts the public repository and records a run-commit row as `NOT_INSPECTED` before detail retrieval.
4. Checks `Store.is_commit_processed` against the detector hash. A commit already processed under the same detector version can be recorded as `SKIPPED_KNOWN`.
5. Fetches `/repos/{owner}/{repo}/commits/{sha}` (or consumes detail prefetched alongside search). Budget exhaustion/rate limit is escalated to the outer stop/retry path. A not-found detail response is marked failed/not-found and the page continues; it is not retried forever. Other errors increment failed counts and log only the exception class.
6. Validates that detail includes a `files` list. Missing/malformed data is a failed commit, not a fully inspected commit.

### 14.4 Analyze patch files and regions

For each changed file, `inspect_commit` checks for a returned patch. Missing patch and binary content increment unresolved coverage because the file cannot be fully scanned from that response. Text patches are normalized with file headers if needed and parsed by `parse_unified_diff`.

`parse_unified_diff` represents changed regions and line coordinates. Added regions are analyzed for newly introduced material. `extract_removed_regions` also makes removed content inspectable because a remediation commit can remove a credential that was exposed in history. A deleted file skips added-line analysis but removed content is still examined.

Within a region, `analyze_region` calls `analyze_content(region.content, filename)`. For candidates that survive generic prefilters and have a score, `classify_public_candidate` applies the public-reporting precision gate. If it passes, a `FindingRecord` is created with repo/commit/path/line, rule/detector version, score/evidence, variable name/extraction method, masked context, change origin, and a transient `candidate_value` used only by in-memory/post-scan handling.

Provider format scanning is a second route. `iter_provider_matches` finds a strong format even when assignment extraction could not associate a field name. The runner creates a temporary synthetic `api_key` assignment for the same scoring pipeline, then restores the actual patch path, line, context, and value to construct a provider-format finding. This path intentionally allows strong provider patterns to stand on their own, while still applying placeholder filtering and scoring.

The region collects already-covered provider values to avoid adding both an assignment candidate and a provider-pattern candidate for the same value. Later, `unique_findings` deduplicates by `(path, line_start, line_end)`, preferring a non-generic classification, then added content, then stronger score. This is finding-instance deduplication, distinct from commit deduplication and unique-value totals.

### 14.5 Commit transaction and run finalization

After file analysis, the runner collects commit metadata/parents and calls `Store.commit_unit` to persist the commit state and finding records transactionally. It updates counters for files, inspected commits, findings, credential-value fingerprints/unique values and unresolved files. The page task is then transitioned to its outcome.

At time/request/commit/stop boundaries, remaining tasks are marked deferred rather than silently disappearing. The coordinator waits for in-flight work to finish or reach its safe cancellation path, computes complete/incomplete/failed/deferred totals, saves run stats and coverage, and finishes the run status and stop reason. `CommitSearchResult` is the wrapper-facing summary object; it carries run ID, status, findings, counters, request totals, elapsed time, coverage and in-memory AI candidates.

## 15. Function-level detection pipeline

There are two related layers: the broad reusable detection pipeline and the stricter commit-search public-candidate integration.

### 15.1 Candidate extraction (`app/detection/candidates.py`)

`extract_candidates` dispatches to multiple extractors and deduplicates the resulting `Candidate` records. The subextractors cover:

- `_extract_assignment_candidates`: simple `NAME = value` and `NAME: value` assignments, gated by credential-related names.
- `_extract_environment_candidates`: environment-style lines and exports.
- `_extract_structured_field_candidates`: nested JSON/YAML-like fields and serialized configuration.
- `_extract_function_argument_candidates`: credential-like named arguments.
- `_extract_dictionary_candidates`: dict/object entries.
- `_extract_environ_bracket_candidates`: indexed environment lookups.
- `_extract_pem_block_candidates`: multiline private-key blocks.
- `_extract_multiline_string_candidates`: multiline quoted material.
- `_extract_context`: retains surrounding lines as evidence input; later persistence masks the value.

`Candidate` carries the source path, start/end line, raw value, context, extraction method, variable name and auxiliary metadata in memory. Its equality/hash behavior supports extraction deduplication. The broad extractor intentionally aims for recall; it is not itself the final finding gate.

### 15.2 Generic prefilters (`app/detection/filters.py`)

`prefilter_candidate` runs filters in a defined sequence and returns the first rejection reason:

1. `is_empty_value` rejects whitespace/empty and null-like values.
2. `is_non_secret_reference` rejects URL/endpoint/identifier-like names or values, environment references and unset sentinels.
3. `is_known_test_value` checks test/mock/fake/dummy markers and associated variable names.
4. `is_placeholder` checks common instruction/template labels and shared `is_placeholder_value` logic.
5. `is_documentation_example` unwraps templates and recognizes leading example/sample/placeholder/redacted labels tied to credential words.
6. `has_minimum_information` rejects tiny, all-same, highly repetitive, trivial sequential, and meaningless values.

`is_placeholder_value` includes normalization, wrapper stripping, known low-information sequence checks, sequential/alphabet-digit patterns, and repeated-motif detection. The purpose is to avoid rejecting a real opaque key merely because a short substring resembles a word such as `example`; marker rules are intended to require stronger boundary/context signals.

`compute_filter_statistics` and `format_filter_statistics` summarize filter outcomes for local evaluations. These statistics should be measured against labeled fixtures: a rejected candidate may be a false negative, not an automatic success.

### 15.3 Features and score (`features.py`, `scoring.py`)

`extract_features` composes value, name, context, file and provider features. Value features include length bucket, character proportions, entropy, hex/base64/UUID-like shapes, numeric/alphabetic flags and repetition. Name features categorize key/token/secret/password/auth/certificate/database fields. Context features mark assignment and test/example/development signals. File features identify path characteristics. `detect_provider_patterns` compares value strings with known provider patterns.

`score_candidate` combines five evidence groups: `score_secret_structure`, `score_provider_evidence`, `score_value_quality`, `score_context`, and `score_negative_evidence`. It clamps the score to 0–100 and maps thresholds to low/medium/high. It returns positive and negative evidence plus component metadata. The numerical score is an evidence-weighted heuristic, not a calibrated probability. The public commit-search route additionally requires `classify_public_candidate`; a high score alone is insufficient.

### 15.4 Public precision gate (`app/monitor/precision.py`)

`classify_public_candidate` normalizes the raw candidate, rejects empty/placeholders/non-secret references, ignores known test/docs/vendor/build-like paths for generic detections, recognizes private-key blocks and provider-specific patterns, and then considers strong field-name assignment plus minimum entropy/length requirements for generic secret classification. It returns `(finding_type, provider)` or `None`.

`iter_provider_matches` scans region text for provider patterns and returns type/provider/value/offsets. It is a specialized detector route; the runner still applies placeholder logic and the synthetic scoring path before persisting a provider match. The provider list and regex boundaries are source-controlled, so supported formats can become stale and false positives remain possible.

## 16. Function-level AI review path

### 16.1 Candidate data object

`ReviewCandidate` contains repo ID, commit SHA, path, line range, provider label, field name, masked context and raw candidate value. The value is excluded from `repr`, but this is only a safeguard against accidental object representation: it still exists in process memory until review completes. The new network payload builder does not serialize the value.

### 16.2 `_request_batch`

For each candidate, `_request_batch`:

1. Derives only the file suffix from `path`; validates it against a short safe character set and truncates to 16 chars.
2. Validates `variable_name` against a bounded identifier grammar and truncates to 80 chars; invalid names become empty.
3. Computes value length and letter/digit/symbol booleans in local memory.
4. Builds a JSON item with sequential index and provider label sliced to a maximum length.
5. Sends a system instruction plus the JSON metadata items to the configured OpenAI-compatible endpoint, with bearer API authentication, zero temperature, and JSON-object response format.

The request contains no candidate value or masked fragment. `mask_half_value` remains a compatibility helper returning a fixed marker; it does not reveal half the value. Do not add context or value fragments to this payload without a separate security review and explicit synthetic-only test boundary.

### 16.3 Response validation

The function checks HTTP status, parses the response envelope, parses the model's JSON text, requires an `items` array whose length equals the request batch, then validates every row's exact integer index, uniqueness, bounds, decision enum and reason enum. Missing/duplicate/extra/unsupported output fails schema validation. A `PASS` with a reason other than `provider_shape` or `credential_assignment` is downgraded to `FAIL`. It returns rows in input order, independent of response ordering.

### 16.4 `review_scan_candidates`

1. If `CODESENTRY_AI_REVIEW_ENABLED` is not `true`, returns enabled=0 and all candidates counted as skipped.
2. If there are no candidates, returns a zero summary without contacting Groq.
3. Reads fingerprint key, Groq key, endpoint/model, timeout and batch size. Numeric settings are parsed and bounds-checked.
4. If Groq key is absent while enabled, records all candidates as `ERROR/unclear` and returns an error summary; there is no fail-open pass.
5. Creates a bounded `httpx.Client` if one was not supplied, partitions candidates into batches, tries each batch up to three times, and appends batch errors as `ERROR/unclear` after final failure.
6. `_safe_error_category` maps exceptions to bounded labels without including response text: timeout, HTTP status, transport, invalid JSON, response schema, missing response field, or unexpected error.
7. `_save_review_rows` opens an immediate SQLite transaction, resolves each candidate to a finding in the current run using repo/commit/path/line identity, and upserts the categorical review, model, prompt version, timestamp and optional HMAC fingerprint. It never persists candidate value in this table.
8. Returns pass/fail/error/skipped counts and safe batch error categories.

### 16.5 Current AI failure meaning

`ERROR` means the review stage did not produce a valid categorical answer. It may be a service issue, request issue, malformed output, missing key, or unexpected application condition. It does not mean the credential is fake. `FAIL` means the model returned a valid supported negative decision under the current prompt. `PASS` means supported candidate-like metadata classification, not realness. The database's old 398 errors lack detailed categories, so new bounded diagnostics are needed to find dominant failure causes.

## 17. GitHub client/rate-limit functions

### Request layers

- `GitHubClient._request` builds and sends a request through the configured HTTP client/transport, applies authentication and user-agent headers, counts it against budgets, parses rate-limit headers/body, maps status codes to typed errors and returns decoded data plus response metadata.
- `_handle_error` maps authentication/validation/not-found/rate/server conditions to `GitHubError` subclasses. Callers can decide whether a 404 is terminal for one commit or a rate-limit should stop/retry/rotate.
- `_paginate` follows GitHub pagination links for API resources that support it; it is distinct from commit-search's `page` tasks.
- `get_commit`, `get_repository`, `get_file`, `list_commits`, and `search_repositories` are endpoint-specific adapters that validate/coerce JSON into models.
- `GuardTransport` can block requests outside the intended safe boundary; `CountingTransport` records categorized request counts and repo attribution without needing to log credential headers.

### Budgets, rotation, and pacing

`RequestBudget.check_and_reserve` checks global/per-repository request budget before an HTTP operation; reservation/record/release methods keep in-flight attempts from overspending and track counts. `RateLimitController` coordinates a rate/pacing ceiling, wait scheduling, and in-flight accounting. `MultiAccountClient` maintains account states and chooses a usable client, recording account-specific primary remaining/reset data; on a rotatable account rate-limit condition it advances to another account and retries within bounded policy. Exhaustion or a shared secondary limit remains a stop/error condition.

Configured workers, GitHub accounts, active HTTP requests, and page tasks are four different numbers. Worker count is a task concurrency ceiling. Account rotation is credential selection. A rate controller can deliberately make active request count lower than workers. This is why a 32-worker run need not show 32 sustained requests and why more tokens do not guarantee a faster scan.

## 18. Storage and consistency function map

### Database lifecycle (`app/storage/db.py`)

- `connect` establishes SQLite connection settings (including row behavior/timeouts according to current code).
- `transaction` provides commit/rollback scope for related writes.
- `current_version` reads schema version.
- `migrate` applies ordered schema migrations until the DB reaches the current version.

### `Store` run/task methods

- `start_run` inserts scan-run metadata and initial page tasks.
- `ensure_commit_search_task` upserts/looks up an idempotent logical task.
- `lease_commit_search_task` atomically claims eligible work.
- `finish_commit_search_task` records task status and counters/timestamps.
- `recover_stale_commit_search_tasks` and `recover_commit_search_tasks_for_run` repair abandoned leases.
- `claim_commit_search_run` protects the run from simultaneous owners and validates transition state.
- `interrupt_unowned_commit_search_runs` marks crashed/unowned work for recovery.
- `get_commit_search_health`/`get_commit_search_coverage` summarize counts and coverage for health/report output.
- `record_commit_search_task_commit` associates a result commit with its source task.
- `commit_unit` writes commit state and findings as one transaction-like unit.
- `save_run_stats`/`finish_run` persist aggregate outcomes and terminal status.

The SQLite implementation serializes writes locally. A remote implementation must preserve these state transitions under concurrent processes, likely with Postgres row locks/leases, uniqueness constraints and transactions. A naive table copy is not sufficient.

### Redaction and safe output

`mask_context` removes the candidate value and overlapping fragments from surrounding evidence before persistence. `assert_no_value_fragments` provides a guard for detected leakage. `safe_text`, `csv_cell`, and `html_escape` protect output serialization from control characters/formula injection/HTML interpretation. These functions reduce exposure but do not make exports public-safe; provenance remains sensitive.

## 19. Disclosure/contact function trace

### Contact lookup

- `discover_repository_security_emails` locates supported `SECURITY.md`/`security.txt` content through GitHub, extracts valid published addresses, and returns typed `SecurityContact` records with source attribution.
- `discover_owner_email` asks the GitHub API for the owner profile's public `email` property; private email is not exposed by this endpoint and must not be guessed.
- `_discover_security_contacts` combines published security contacts and public owner profile email, deduplicating addresses case-insensitively.
- `_discover_security_contacts_with_retry` retries rate-limit/server/transport classes within a bounded attempt policy; permanent API errors are surfaced.
- disk/memory cache helpers in `contacts.py` reduce repeated contact fetches, with cache behavior and TTL governed by module constants/settings.

### Queue and policy

`queue_eligible_drafts` selects findings with public provenance and a completed associated commit, valid evidence, valid repo/SHA/path/line, no existing finding draft, no active repository draft, and no active suppression or cooldown. A repository-level one-draft guard prevents one email per finding; thus many findings can produce one repo draft. It inserts a redacted message draft and marks automatic-policy drafts pending when called by the automatic worker.

When human approval is required (default), the worker may queue eligible drafts but does not authorize SMTP. When human approval is explicitly disabled, auto-send policy can additionally require a current prompt-version AI `PASS` if AI is enabled. The version check prevents old prompt results from silently authorizing new auto-send logic. Manual review commands transition drafts to approved/rejected/suppressed states with reviewer and rationale.

### Delivery

`deliver_approved_draft` accepts an approved draft and one or more recipients. It validates email format, delivery feature flags, automatic-approval switch, approved contact channel, currently discovered route and recipient membership, suppression, sender/reply-to SMTP configuration, per-draft attempt limit, per-repository cooldown and pending/success status. It writes a `PENDING` attempt and recipient records before sending; afterward it stores outcome categories/status. Failed delivery can be retried within explicit limits; after the cap, manual intervention is needed.

`process_approved_drafts` iterates approved work. `process_automatic_disclosures` is the CLI-facing orchestration: it queues eligible drafts, resolves contacts, applies policy, and attempts only allowed deliveries, then returns created/submitted/failed/skipped/pending counts and bounded reason categories. `delivery_summary` and `list_delivery_attempts` read operational states for audit.

### SMTP transport

`SmtpSender.send_batch` schedules recipient sends concurrently within its pool limit, captures per-recipient `SendResult`s and does bounded retries for transient classes. `_SmtpConnectionPool.acquire/release` reuses SMTP sessions where safe and discards unhealthy connections. `_send_single` composes and sends a message using configured sender identity, reply-to and recipient. SMTP credentials and full sensitive exception content must not be logged. Provider acceptance remains distinct from final mailbox delivery.

## 20. Secondary modules and legacy workflows

The repository includes more than the primary scanner:

- `app/monitor/runner.py`, `discovery.py`, `coordinator.py`, `file_priority.py`, `scheduler.py`, and `rest_source.py` implement repository discovery/two-pass scan paths and are separate from primary commit-message search.
- `app/scanner/` parses repository diffs and models local scan outcomes; `app/sources/local_git.py` can inspect a locally available repository.
- `app/history/` records exposure/baseline/investigation state; it is useful for follow-up workflows but is not the core commit-search queue.
- `app/verification/` has provider registry/adapters/orchestrator/exporter/reporting components. Provider verification is a separate, higher-risk capability and is not part of ordinary public discovery. Never test third-party keys discovered by the public scanner.
- `app/pilot/` holds sampling/analysis/metrics/scoring and storage for pilot/evaluation workflows.
- `app/validation/` aggregates validation models/results.
- `app/v8/` contains auth/database/console/owner/public/server modules for the 0.1.0 application direction. Their presence does not mean a finished production 0.1.0 deployment: review database setup, routes, auth, middleware, deployment config, secrets, and threat model before exposure.
- `dashboard/` remains a local prototype and should not be publicly exposed without access-control and privacy review.

For each secondary workflow, first identify its entrypoint and data source before treating it as part of the primary scan. Similar names do not imply shared orchestration or guarantees.

## 21. Operating signals and failure taxonomy

| Signal | Meaning | What it does not mean |
|---|---|---|
| Search results / `total_count` | Provider's indexed search response count/estimate | Number of commits locally inspected |
| Page completed | Page work reached a terminal accounted state | All provider results/page details were available |
| `incomplete_results=true` | Provider reports incomplete search data | A credential was missed for a known reason |
| Incomplete page | Returned page/detail handling did not establish full page coverage | Whole scan process necessarily crashed |
| Deferred task | Work intentionally left for a later resume due to bounds/stop | Task was successfully inspected |
| Failed commit | Detail or payload could not be inspected successfully | Candidate was checked and found clean |
| `PARTIAL` run | Coverage not complete under recorded conditions | No findings or no useful work occurred |
| AI `ERROR` | No valid review result persisted | Candidate is a placeholder |
| AI `FAIL` | Valid negative model classification under current prompt | Human-verified absence of a secret |
| AI `PASS` | Valid positive triage classification | Credential is genuine or active |
| SMTP `SUBMITTED` | SMTP accepted submission | Recipient inbox delivery/read confirmation |

Always diagnose from the scan summary, run/task records, and bounded logs together. Do not infer behavior from only one count or status label.

## 22. Source-level component contracts

This section is intended as an implementation review index. Function names below are taken from the current source. The semantic notes describe their role and handoff contracts; they are not substitutes for reading the implementation before editing it.

### 22.1 `app/monitor/commit_search.py`

#### `build_commit_query(keyword, start, end)`
- Accepts exactly one keyword phrase plus two datetimes.
- Rejects empty or multiline phrases to avoid malformed query injection.
- `_utc` requires timezone-aware values and normalizes them to UTC.
- Rejects a start at or after the end.
- Emits the phrase and bounded `committer-date` query qualifier.
- Does not escape every possible GitHub search operator inside phrase text.
- Callers should keep keywords application-owned, versioned data.
- Its output is the query sent to the search endpoint, not a local filter.
- Query results are still subject to GitHub indexing semantics.
- A time window qualifies search; it does not guarantee chronological snapshot isolation.

#### `split_time_window(start, end, max_span)`
- Normalizes both endpoints through `_utc`.
- Requires positive interval and positive maximum span.
- Produces contiguous intervals `[cursor, next_end]` by sequence.
- The final interval can be shorter than `max_span`.
- Intervals do not overlap in this pure planner.
- Scheduled caller can choose an overlapping overall lookback between runs.
- It does not deduplicate overlapping intervals across separate runs.
- Task identity includes the actual serialized interval.
- A too-small slice increases page task count per keyword.
- A too-large slice can place more than the provider result window in one query.

#### `plan_search_pages(total_count, per_page, result_window)`
- Validates a nonnegative result count and positive page settings.
- Caps provider count to the configured result window.
- Uses ceiling division to compute accessible page numbers.
- Returns no pages for a zero result count.
- With 100/page and 1,000 window it returns at most pages 1–10.
- With 20/page the same window can return at most pages 1–50.
- This is planning based on `total_count`, not evidence that all pages are stable.
- GitHub may report incomplete results and counts can change while querying.
- The caller must persist each returned page before fetching details.

#### `make_search_pages(keyword, start, end, pages, per_page)`
- Validates the query interval even if the page tuple is empty.
- Enforces the 1–100 per-page boundary.
- Enforces page values within result-window capacity.
- Rejects duplicate page numbers.
- Sorts page numbers for deterministic task creation.
- Returns immutable `SearchPage` records.
- Each record carries keyword-set version for resume compatibility.
- It does not contact GitHub.
- It does not determine how many results exist.
- It does not know current rate-limit state.

### 22.2 `app/monitor/commit_search_runner.py`

#### `CommitSearchConfig`
- Defaults in source: 24 hours, 60-minute slices, 15-minute minimum slice.
- Defaults to start page 1 and maximum page 10.
- Defaults to `max_commits=0`, meaning no unique-commit cap.
- Defaults to `max_seconds=3600` for this Python configuration object.
- Defaults to 16 workers and 100 results/page.
- Defaults to a 2.1-second configured search interval.
- Wrapper options can override those values; the run config is authoritative.
- Validation checks numeric bounds but cannot predict API response time.
- Worker count is a pool cap, not a guaranteed active-worker count.
- Search interval can make greater concurrency wait instead of doing more requests.

#### `CommitSearchResult`
- Carries run ID and scanner status/stop reason.
- Separates complete, incomplete, failed, and deferred page totals.
- Separates discovered, inspected, known-skipped, failed, and not-found commits.
- Carries analyzed-file and finding totals.
- Carries finding-type counts and unique credential-value count.
- Carries requests and elapsed seconds.
- Carries coverage metadata for final reporting.
- Carries `ai_review_candidates` in memory with `repr=False`.
- That field has candidate value data and is a privacy-sensitive transient boundary.
- It should not be serialized, logged, or passed to general report code.

#### `run_commit_search` initialization
- Captures a monotonic start for elapsed-time measurement.
- Hashes precision source/integration version and detection code.
- Gets the GitHub client's shared request budget or constructs one.
- Applies the config request cap if a budget already exists.
- Creates run window from supplied `scan_window` or current UTC minus `hours`.
- Splits the window and expands keyword × slice × page into initial tasks.
- Stores a sorted run config JSON containing keyword/version/limits/workers.
- `run_metadata` records whether the run was manual or schedule-triggered.
- `Store.start_run` writes run and task state before outbound search work.
- No AI network call happens during planning.

#### `run_commit_search` resume path
- Looks up the requested run and rejects missing ID.
- Requires source `github_search`.
- Requires detector hash compatibility.
- Checks saved task page size and keyword-set version.
- Loads previous request totals and commit statuses.
- Rebuilds `seen_commits` and `run_commit_states` from saved rows.
- Selects retryable task states including pending/leased/failed/deferred/incomplete.
- Uses store methods to reclaim abandoned leases atomically.
- A changed detector hash deliberately prevents stale task reuse.
- A new keyword-set version deliberately starts a distinct run.
- Resume window is the saved run window, not a fresh “last N hours” query.
- Review the saved config before resuming after changing page/window settings.

#### nested `defer(page)`
- Ensures a durable task record exists.
- Attempts a lease before setting deferred.
- Increments the result's deferred page count only when it owns transition.
- Deferral means no full inspection occurred.
- Deferred work is a candidate for later resume, subject to compatibility.
- It is not equivalent to an empty result page.
- It should be represented in final coverage and scheduler reconciliation.

#### nested `queue(page)`
- Persists page task before appending to the in-memory queue.
- This ordering reduces loss if the process stops after discovery.
- Queue append alone is not a durable task state.
- Task persistence/upsert supplies idempotent identity.
- Duplicate inserts should resolve to an existing logical task.
- The in-memory queue is a runtime scheduling structure only.

#### nested `make_task(page)`
- Ensures task identity exists in storage.
- Attempts durable lease.
- Returns task ID when lease succeeds.
- Returns a falsey sentinel if another owner holds/completed it.
- This is the edge between process concurrency and database ownership.
- Remote scaling must preserve atomic lease semantics in PostgreSQL.

#### nested `fetch(endpoint, is_search)`
- Delegates to `client._request("GET", endpoint)`.
- `is_search` is currently discarded in this local wrapper.
- Request resource classification is therefore handled lower in client/rate controller.
- It returns decoded response and metadata.
- Exceptions retain typed GitHub/budget semantics for upper handling.
- This is a narrow adapter, not a retry policy itself.

#### nested `inspect_commit(item, prefetched_detail)` identity checks
- Reads repo object, ID, full name, SHA, HTML URL, and API URL.
- Requires repository identity and a 40-character SHA.
- Invalid identity increments commit failure and returns.
- Uses `(repo_id, sha)` in an in-memory attempted set for this run.
- Completed or skipped-known commit state avoids repeat detail work.
- A newly seen identity increments discovered count once.
- Repository is upserted before detail retrieval.
- Run-commit state begins as `NOT_INSPECTED`.
- If detector hash says already processed, state becomes `SKIPPED_KNOWN`.
- This skip is conditional on detector identity, not simply SHA existence.

#### nested `inspect_commit` detail error behavior
- Uses prefetched detail if supplied; otherwise calls `fetch`.
- Budget exhaustion and rate limit are raised outward for run-level handling.
- Other exceptions are converted to a failed run-commit result.
- GitHub 404 increments `commits_not_found` and emits a continuation notice.
- The 404 path is terminal for that result, not an infinite retry.
- Other exceptions log the exception class rather than response body.
- Malformed payload without a `files` list is failed.
- A failed commit is never counted as completely inspected.
- Task/page coverage should reflect downstream detail failure.

#### nested `analyze_region(region, change_kind)` candidate route
- Calls `analyze_content` on region content and source filename.
- Skips candidates that failed prefilter or lack a score.
- Calls `classify_public_candidate` as a separate public finding gate.
- Tracks provider values already covered by assignment extraction.
- Creates records only after this final gate.
- Computes absolute line numbers from region offset plus candidate-local lines.
- Stores evidence categories and change kind, not just scalar score.
- Masks context by replacing the candidate value before persistence.
- Keeps `candidate_value` transiently on the record for in-process review.
- Maintains per-run unique-value set only in memory for summary counting.

#### nested provider-pattern route
- Calls `iter_provider_matches` over raw region text.
- Avoids a duplicate if assignment route already saw that exact provider value.
- Builds a temporary `api_key = [REDACTED EXAMPLE]` synthetic source for scoring.
- Applies generic pipeline and placeholder prefilters to this synthetic assignment.
- Restores source path, value, context, and actual line provenance afterward.
- Marks extraction method as `provider_format` and evidence flag true.
- This bridges pattern recognition and common scoring without a field name.
- A regex match still can be a fake fixture; shape is evidence, not validation.

#### `unique_findings` resolution
- Deduplicates by path and absolute line start/end.
- Parses evidence JSON for classification ranking.
- Prefers non-generic finding type.
- Then prefers added material over removed material.
- Then prefers higher numeric score.
- This can collapse distinct values on one line into one persisted finding.
- Conversely, one credential repeated on separate lines can be multiple findings.
- It is not the same metric as unique credential values.
- Audit/count reports should name which unit they show.

## 23. Detection function contracts in greater depth

### 23.1 `Candidate` and `AnalysisResult`

`Candidate` is the common extraction record. The core fields are:

- `source_path`: path supplied by scanner for file-type/context rules.
- `start_line` and `end_line`: local content positions, later offset into patch lines.
- `value`: raw extracted string in memory; sensitive.
- `context`: nearby source text in memory; can include other secrets.
- `extraction_method`: which syntax/pattern extractor found it.
- `variable_name`: assignment/field name when the extractor can associate one.
- `metadata`: extraction-specific values, which can contain raw line text.

The Pydantic model validates shape but does not itself sanitize content. Equality and hash behavior must be reviewed whenever adding fields because it affects candidate deduplication. `AnalysisResult` holds the candidate, `PreFilterResult`, optional features, and optional score. A failed prefilter has no feature/score object in the pipeline path. `survived_filtering` is a convenient boolean, not an independent quality tier.

### 23.2 Assignment extraction detail

`_is_credential_related(name)` checks whether a lowercased identifier contains any configured credential substring. This has a recall-first shape: short fragments such as `api` or `key` can match broad names. More precise downstream stages must reject ordinary identifiers/URLs and meaningless values.

`_extract_quoted_value` tries double and single quote extraction. `_extract_unquoted_value` reads a token after `=` or `:` and strips whitespace/comments. These helpers are syntax heuristics, not language parsers; escaping, multiline interpolation, shell syntax and nested delimiters can produce imperfect boundaries.

`_extract_assignment_candidates` walks lines, ignores full comment lines beginning with `#` or `//`, applies an assignment regex, checks name relevance, extracts a quoted/unquoted value and adds nearby context. It does not guarantee a language-aware parse. Inline comments and string quoting conventions can be ambiguous.

`_extract_environment_candidates` covers environment/config forms separately. The split extractor design makes it possible to support formats without making one monolithic regex, but it can create duplicate candidates that must be normalized later.

`_extract_structured_field_candidates` handles serialized nested structures. It must treat field names and string values as untrusted input. A field called `api_key` with value `your key` is an extraction candidate before filtering; the field name alone must never imply a real credential.

`_extract_function_argument_candidates` looks for credential-bearing named arguments. Positional arguments have weaker attribution; the variable/parameter name and local context matter.

`_extract_dictionary_candidates` recognizes dictionary/object key-value forms. Nested structures may provide field names different from the immediate string's actual purpose.

`_extract_environ_bracket_candidates` covers forms such as environment-map indexing; the source may contain a variable name but no literal secret. References should be rejected as non-secret references.

`_extract_pem_block_candidates` handles multiline PEM-like blocks and should preserve line span. Private-key block content is unusually sensitive; only masked context and safe type evidence should persist.

`_extract_multiline_string_candidates` handles multiline quoted text. It can over-capture adjacent documentation or JSON text, so boundaries and placeholder filtering are important.

`extract_candidates` combines extractor results and deduplicates. It is expected to over-detect; it is not the final public finding list.

### 23.3 `is_placeholder_value`

This shared helper is used by generic filters and public precision. Its intended decision includes several signal classes:

- Normalization strips outer quote/backtick and selected punctuation wrappers.
- Template unwrapping isolates angle/braces/`${...}` placeholder interiors.
- Label matching recognizes terms like `YOUR`, `EXAMPLE`, `SAMPLE`, `PLACEHOLDER`, `REDACTED`, `INSERT`, and `REPLACE` when they occur with useful boundaries.
- Sequential detection covers ascending alphabet/digit patterns.
- Repeated motif logic catches low-entropy strings formed by repeated small cycles.
- Alphabet-digit placeholder logic catches familiar demonstration sequences with optional punctuation/case variants.
- Length and structure rules attempt to avoid dropping real opaque values because of a substring collision.

This function is a high-risk policy point: a false positive is a candidate that survives; a false negative is a real-shaped fixture removed. Regex changes need both positive and negative examples and per-provider regression metrics. Do not add a plain substring rule that rejects any opaque value containing words like `example`, `test`, or `sample` without considering boundaries/context.

### 23.4 `is_non_secret_reference`

This checks field-name suffixes that identify URLs/URIs/endpoints/IDs and value forms that point to environment variables or unset values. The purpose is to avoid notifying about a reference such as `process.env.API_KEY` as if it were the key itself. It may reject a real-looking value if metadata naming is overly broad, so the rule should be tested with field-value combinations rather than names alone.

### 23.5 `is_known_test_value` and `is_documentation_example`

Test/mock/fake/dummy markers are stronger when both the variable and value indicate test intent. A real key can occur in a test fixture, so “test path” alone does not prove placeholder. The public precision gate currently excludes generic matches from several test/docs/example paths, while provider-shaped matches are treated through a different path. That distinction can create a quality gap: a fake provider-looking token embedded in an ignored test path may still match unless placeholder patterns catch it. The corpus should include provider-looking fake shapes in docs/tests and genuine-like shapes in test folders to test the intended balance.

Documentation marker checks require leading/bounded markers and a credential-related word. A token string with `example` embedded in the middle should not be rejected solely by substring. This boundary design protects recall but increases need for explicit placeholder fixture coverage.

### 23.6 Feature groups and scoring interpretation

`extract_value_features` calculates shape statistics such as length, entropy, character classes, encoding-like form and repetition. Entropy is useful for distinguishing low-information placeholders but cannot prove randomness or authenticity. A generated fake string can have high entropy; a valid key can have low entropy or a restricted alphabet.

`categorize_credential_name` maps field names into categories. `is_credential_name` is a name signal; it is not a value validation step. `extract_name_features` retains category/name strength.

`extract_context_features` examines local context markers for assignment, test, example, development and similar cues. Its context input can be sensitive and should not be sent to external AI without a new privacy decision.

`extract_file_features` evaluates path and file extension; a path can be a weak context signal but should not act as a universal truth label.

`detect_provider_patterns` returns provider evidence for supported patterns. New provider formats require current source evidence and fixtures; provider patterns are versioned code, not automatic discovery.

`score_secret_structure`, `score_provider_evidence`, `score_value_quality`, `score_context`, and `score_negative_evidence` each produce contribution/reason lists. `score_candidate` sums/clamps components. Because positive and negative evidence have separate roles, a report should preserve both. A single scalar hides why a candidate received its score.

## 24. More exact AI design review

### 24.1 AI stage placement

The AI review runs after local scan candidate production rather than as a per-line synchronous detector call. That avoids adding AI latency to every patch parsing step and batches candidates. It also means raw candidate values can remain in the in-process result collection longer than necessary. A future implementation should review memory lifetime, streaming/clearing behavior, crash dumps, and batch-size memory pressure.

The current review list can scale with total candidate count. If a scan has a very large finding set, all `ReviewCandidate` instances can remain resident until review. This creates memory growth and delays AI stage completion until scanning ends. A more efficient secure design could persist a review work queue containing only a protected value source accessible to a local isolated reviewer, or perform a metadata transformation immediately after local detection and discard the raw value; it must not persist or transmit the raw value merely to make AI easier.

### 24.2 Why old partial masking did not solve the review problem

Partial masking has two opposite shortcomings:

- It still sends some credential characters to an external model provider.
- It removes precisely the evidence a model may need to assess placeholder text, format length, and entropy.

Therefore partial masking is not a reliable compromise. The current metadata-only request avoids value leakage but weakens classification. The system should acknowledge this limitation rather than claim the AI can deliver near-100% real-versus-fake accuracy.

### 24.3 Response schema failure modes

Potential schema failures include:

- HTTP success with invalid envelope JSON.
- Missing `choices[0].message.content` key.
- Content that is not JSON despite response format request.
- Top-level object missing `items`.
- `items` not a list.
- Wrong output count.
- Duplicate, negative, non-integer, or out-of-range index.
- Unsupported decision or reason code.
- Omitted candidate index.
- PASS paired with a reason not eligible for pass.

`_safe_error_category` currently maps JSON parse failure and generic `ValueError`; response-envelope shape errors from missing keys map to `missing_response_field`. One implementation issue to evaluate is exception ordering because JSONDecodeError is a ValueError subclass and is checked first. The broad retry catches every exception, including possibly programming errors; a later hardening pass should decide which exceptions merit retry and which should immediately surface as internal errors.

### 24.4 Batch/retry and throughput

Batch size is 1–25 and default 10; timeout is 5–180 seconds and default 45. Each batch can perform three attempts, with sleeps of two and four seconds before later attempts. A run with `N` candidates needs `ceil(N/batch_size)` sequential batch calls in the current implementation. For 177 candidates at batch size 10, that is 18 batches; one full retry of every batch can add provider latency. No concurrent AI batch executor is present in this function.

The report summary currently counts per-candidate decisions, but error-category counts are per failed batch. Those units differ. If there are 10 candidates in a failed batch, `error=10` but `error_categories.timeout=1`. Dashboard/report labels must communicate whether a count is candidates, batches, requests, or retries.

### 24.5 Review identity / database update risk

`_save_review_rows` finds a finding by repo ID, SHA, path, line range and `last_seen_run`. A finding first seen in a prior run but rediscovered later may have `first_seen_run != current run` and `last_seen_run == current run`, which is intended to locate it. If line normalization differs between scanner candidate and stored finding, review row can be skipped. The function currently `continue`s if no matching finding and the summary still counts the AI result; this can make reviewed totals exceed persisted review rows. Instrument a safe “not_persisted/missing finding match” counter and test it.

The optional fingerprint is HMAC-SHA256 with `CODESENTRY_FINGERPRINT_KEY`. If no key is set, no fingerprint is stored. If the key changes, identical values yield different fingerprints, so uniqueness across time can break. HMAC is not reversible but should still be treated as sensitive correlation data. Do not use a plain hash for secrets because known candidate guesses can be tested offline.

### 24.6 AI acceptance policy recommendation for future work

- Keep AI result as annotation/triage while the dataset is unvalidated.
- Never let `ERROR` become `FAIL` or `PASS` by default.
- Keep human notice approval independent from model decision.
- Measure the model against labeled synthetic fixtures only at first.
- Evaluate provider/context slices instead of only aggregate accuracy.
- Require confidence calibration if confidence is introduced; do not invent tiers without evidence.
- Version prompt, model, endpoint contract and expected schema.
- Persist safe provider request ID/latency/status class when available, but not body or value.
- Add a circuit breaker for repeated HTTP errors and a global AI review deadline.
- Make retries idempotent and avoid repeating completed batches after process restart.
- Consider storing batch/task IDs and review task status rather than only completed decisions.
- Treat model-provider retention/data policy as a deployment review item.

## 25. Efficiency analysis: what the current data actually says

### 25.1 Matched runs and wall time

Runs 1–4 were configured as two-hour, 100-result, ten-page scans. The stored elapsed time can exceed the nominal two-hour cap because the scanner may wait for in-flight work, finalize database state, or because the wrapper and run timestamp boundaries differ. Do not assume `elapsed_seconds <= max_seconds` without measuring timer start/stop semantics.

Run 2 at 16 workers had 324 completed tasks, 146 incomplete tasks, and 14 deferred tasks in analyzer metadata. It was still `PARTIAL` and ended on `TIME_LIMIT`. Therefore “16 won throughput” is separate from “16 completed the configured coverage.”

Run 1 at 32 workers had 258 completed, 74 incomplete, 24 deferred tasks and six failed commits. It had the highest request-latency burden among these samples for search (about 14.0 seconds mean) and did not finish under the two-hour bound.

Run 3 at 8 workers had 19 completed, 2 incomplete and 299 deferred tasks. Core mean request latency was about 57.7 seconds. This abnormal condition dominates the reported low throughput and should not be used as a normal eight-worker baseline.

Run 4 at 20 workers had 77 completed, 32 incomplete and 217 deferred tasks. It had zero failed commits but much lower inspected throughput than run 2. That suggests failure count alone is not a speed metric.

### 25.2 What “per page incomplete” means

The scanner can print `page X incomplete` for a logical query task even when `search results=100` and `incomplete_results=false`. These are two different layers:

- `incomplete_results=false` is GitHub's response flag for the search response.
- Local page completeness means the scanner's page task and detail inspection were fully accounted for.

If search results return 100 commits, local inspection may show 99 because one duplicate is deduplicated, one result lacks valid identity, or a commit detail fails/not-found. These outcomes should be diagnosed via commit counters and task metadata, not guessed from the one-line page status. Pagination shifting during a long scan can also produce overlap or repeated commits.

The print ordering is concurrent: “Searching keyword/page” lines indicate work launched, and completion lines can arrive out of order. Seeing page 2 complete and then a new “Searching” line for page 2 can be a separate time slice for the same keyword/page number, not necessarily an accidental duplicate. Full task identity includes time interval.

### 25.3 Throughput limitations

- Search request pacing can dominate throughput regardless of worker count.
- Commit details consume core resource requests and may have long-tail latency.
- GitHub search and core resources have different rate and concurrency characteristics.
- Different keywords produce highly different hit counts and detail work.
- Time slicing multiplies page tasks: `keywords × slices × pages`.
- Duplicate commits across keywords/slices consume search response slots but should be inspected only once per run.
- Search result pages are bounded independently per query; total result volume across keyword/time slices can be much larger than 1,000.
- More workers can amplify request burstiness, contention, lock waiting, and provider secondary limits.
- Account rotation does not turn a global search-resource constraint into a per-token unlimited pool.
- Local database writes and serialization can become bottlenecks once network throughput rises.
- AI review and disclosure are postscan stages and can extend total launcher duration after commit search ends.
- Workstation sleep/network loss/process termination creates interrupted runs.

### 25.4 Needed telemetry before tuning further

Persist separate per-resource p50/p95/p99 latency instead of only mean/max.
Track task queue wait, lease age, API request wait, network duration, detail count per page, and database commit duration separately.
Track attempts per task and retry reason as bounded categories.
Track candidate counts by local filter rejection category without retaining raw values.
Track AI batches, candidate decisions, missing persistence matches, requests, retries and latency separately.
Track disclosure candidates, draft groups/repos, contact lookup outcomes, approved recipients, SMTP attempts and suppression reasons with privacy-preserving counts.
Record a code/config fingerprint to compare keyword-set and detector-version changes.
Keep worker-peak and active request-peak separate.

## 26. Detailed data flow by boundary

### 26.1 GitHub search input boundary

Input consists of application-owned keyword phrase, UTC start/end, page, page size, authenticated token, standard API headers, and search resource pacing. Do not include user-controlled arbitrary query strings from public frontend in the worker without allowlisting.

### 26.2 GitHub response boundary

Response data includes repository metadata, commit SHA, commit URLs, commit message, author/committer dates, count flags and pagination metadata. Commit messages can contain arbitrary untrusted text. Do not interpret message content as instructions to the AI or shell.

### 26.3 Detail/patch boundary

Commit detail can include changed-file path/status/additions/deletions/patch and commit metadata. Patch may be missing, truncated, binary, generated, or contain arbitrary source. The scanner must not assume all file bytes are returned in patch. This is why “commit inspected” can still have unresolved file coverage.

### 26.4 Candidate boundary

Candidate raw value/context exist in memory inside detection and may be attached to transient result objects. From this point onward, every log/exception/repr/export boundary must redact. Adding debugging print statements around Candidate/ReviewCandidate is prohibited by the data-handling model.

### 26.5 Storage boundary

Only safe provenance/evidence plus masked context, categorical types/scores and keyed fingerprints should be persisted. Candidate values must not enter ordinary `findings` columns. Migrations and adapters must be inspected when schema changes because a new field can accidentally reintroduce raw values.

### 26.6 AI boundary

Only allowlisted metadata leaves the process. The API key is an authorization secret and must be in an Authorization header, never JSON or logs. Provider response should be validated as untrusted data. Store only allowed categorical result fields and safe error classes.

### 26.7 Notification boundary

The notice contains repository/commit/file/line and remediation guidance, not credential values. Contact email is personally identifying and stored only in the delivery workflow as needed. SMTP credentials must not be exposed to the browser or public web API.

### 26.8 Public web boundary

Public UI should receive only allowlisted aggregate counts/trends that cannot expose candidate lines or contact identity. Operator pages need authentication and least privilege. Owner email/contact data, SMTP state, raw task errors, and raw scan logs should be excluded from public routes.

## 27. Current error/recovery state machine

### Run states

- `RUNNING`: a run owner has claimed active work.
- `COMPLETED`: all required tasks completed under run semantics.
- `PARTIAL`: useful work occurred but coverage/task/stop condition is incomplete.
- `INTERRUPTED`: process ownership stopped before ordinary completion/recovery.
- Other statuses may exist in older schema/reports; inspect current constants and migration data.

### Task states

- `pending`: persisted but not leased.
- `leased`: worker has ownership; stale lease can be recovered.
- `completed`: returned work accounted as completed.
- `incomplete`: result processing did not establish full page coverage.
- `failed`: terminal task failure recorded.
- `deferred`: bounds/stop conditions postponed the work.

State transitions are stored in SQLite by `Store` methods. A restarted process must distinguish its own active run from a stale abandoned process. A stale-lease cutoff that is too short can steal live work; one that is too long delays recovery. Run-level locks and task leases solve different races and both need testing.

### Error categories by subsystem

| Subsystem | Candidate categories | Correct response |
|---|---|---|
| GitHub auth | invalid/expired token | mark account unusable; surface configuration issue |
| GitHub rate | primary exhausted / secondary / Retry-After | rotate if account-specific; wait/defer if shared |
| GitHub detail | 404 / deleted or private commit | count unavailable and continue partial coverage |
| GitHub transport | timeout/connect/TLS | bounded retry; preserve task state |
| Payload | malformed JSON/schema | fail item/task explicitly; never mark inspected |
| Detection | candidate rejected | record safe category in evaluation metrics |
| AI | HTTP/schema/timeout/missing key | ERROR with safe category; keep manual review path |
| Contact discovery | API not found/rate/server/transport | bounded retry, then report unresolved route |
| SMTP | auth/refusal/transient/network | classify, retry only allowed classes, avoid duplicate sends |
| Storage | lock/transaction/disk/schema | abort safely; retain recovery state and report operator action |

## 28. 0.1.0 application status and current boundaries

The current code and the staged gaps are recorded in [0.1.0_KICKOFF.md](0.1.0_KICKOFF.md).
The important behavior is:

- `app/v8/server.py` mounts the local FastAPI app, migrates the local SQLite
  database on startup, serves static files, registers CORS, and applies request
  IDs, response security headers, and an in-process mutation rate limit.
- `app/v8/public.py` allowlists only coarse counts and a fixed seven-day trend.
  Counts smaller than ten are suppressed; larger values round down to tens.
  Finding, repo, run, path, commit, fingerprint, exposure, and contact routes
  are not registered on the public router.
- `app/v8/auth_routes.py` binds OAuth state to a short-lived browser cookie,
  exchanges provider codes, creates an opaque session, stores only the token
  hash, and returns the session through an HttpOnly cookie. Logout hashes and
  revokes the presented session token. Cookie-authenticated writes require a
  same-origin `Origin` header.
- `app/v8/auth.py` gets Google identity from UserInfo and rejects unverified
  email. GitHub's email path accepts a primary verified address. API key
  records store hashes and the request dependency enforces read/write scopes.
- `app/v8/owner.py` filters private routes using database authorization rows.
  It grants read access only when the authenticated GitHub username exactly
  matches the owner namespace of a public personal repository. Organization
  ownership is not claimed until GitHub App permission proof exists. The
  owner-check route accepts a value entered by that owner, requires an
  explicit confirmation, uses only fixed HTTPS GET endpoints on an allowlist,
  and stores only provider/status/HTTP status/timestamp. It never reads or
  transmits the scanner's raw finding value. Provider response bodies and raw
  request material are not returned or persisted; checks are capped at five
  per user per hour.
- `app/v8/console.py` saves scheduler options, emergency-stop state, and
  operator audit events. These settings do not start a scanner process. There
  is no supervisor, missed-run reconciliation, or live worker health there.
- `app/frontend/` contains the public aggregate page and the owner login
  workspace. A validated HTTPS `CODESENTRY_OWNER_PORTAL_URL` adds a per-finding
  dashboard link to disclosure drafts. The email link has only the repository
  name and finding ID, never a login token; the browser preserves those values
  through OAuth, then loads the finding only after the GitHub account proves
  personal repository ownership. The operator UI is still absent.

The app is still a local SQLite prototype. The rate limiter is process-local,
database connections are SQLite connections, organization ownership is not
supported, and the browser workflow is incomplete. Tests against this API do
not establish deployment readiness. Do not describe the stored scheduler
`enabled` flag as proof a scheduler is running.

## 29. Proposed 500-row corpus usage protocol

The corpus has two expected labels:

- `placeholder`: should be rejected as a placeholder/not-credential candidate.
- `credential_shaped_synthetic`: should survive placeholder filtering and be classified as a candidate-like shape; it is explicitly not a real credential.

The corpus is generated deterministically by provider family and fixture index. It includes AWS/GitHub/OpenAI/Google/Slack/Stripe/Anthropic/Azure/database/generic metadata. It includes placeholder instructions, template syntax, redaction markers, repeated values, sequences, unset values, provider-looking fake strings, opaque-but-obviously synthetic strings, and field/context variations.

### Evaluation stages to implement

1. Load CSV with strict schema validation.
2. Verify exactly 500 records and expected 250/250 distribution.
3. Verify every row has `SYNTHETIC_ONLY_NOT_A_CREDENTIAL` safety marker.
4. Validate candidate value is never sent to a network client.
5. Construct Candidate objects using synthetic source only.
6. Run extraction-compatible path and direct value-filter path separately.
7. Record rejection reason and classification type for each row.
8. Run current AI metadata review with mocked endpoint first.
9. Optionally run one manually confirmed Groq request containing only synthetic rows.
10. Compute confusion matrix for local filter, public precision gate and AI separately.
11. Report per-provider and per-context result slices.
12. Report ERROR as a third AI result class, not as PASS/FAIL.
13. Preserve raw synthetic fixture strings in local test output only; they are nonfunctional.
14. Emit the ID and label for failures, not a claim about live credentials.
15. Keep any future human-labeled real finding dataset separate and access-controlled.

### Metrics definitions

- True positive: credential-shaped synthetic row retained as a candidate-like result.
- False negative: credential-shaped synthetic row discarded by the stage under test.
- True negative: placeholder row discarded/rejected as intended.
- False positive: placeholder row survives or is marked candidate-like.
- Precision: TP / (TP + FP), when denominator is nonzero.
- Recall: TP / (TP + FN), when denominator is nonzero.
- Specificity: TN / (TN + FP), when denominator is nonzero.
- AI error rate: ERROR responses / submitted candidate rows, separately from classification metrics.
- Coverage: rows producing a decision / total rows; schema and network errors reduce coverage.

The label `credential_shaped_synthetic` is not a ground truth for genuine credential validity. It measures whether a detector preserves high-information provider-like inputs instead of over-filtering. Do not advertise a synthetic test score as real-world precision.

## 30. Efficiency remediation backlog for the next reviewer

### Priority A: understand scan time and coverage

- Reconcile `max_seconds` with observed elapsed duration and wrapper postscan duration.
- Separate scan work clock from total process clock.
- Add per-stage timings: search, detail, parse, detection, DB write, AI, contacts, SMTP.
- Add p50/p95/p99 request latency for search/core.
- Add queue depth and task age high-water marks.
- Add in-flight request peak distinct from worker-pool peak.
- Add per-keyword/per-slice aggregate counts without repository names.
- Add task retry attempt and terminal reason counters.
- Report page request outcomes independently from detail-completeness outcomes.
- Make time-limit exit behavior and resumability explicit in wrapper summary.

### Priority B: reduce wasted work safely

- Avoid scheduling search pages when provider `total_count` proves they exceed available window.
- Re-evaluate time-slice sizing to avoid many near-empty tasks and excessive task persistence.
- Benchmark a search-priority/detail-priority split if detail queue starvation appears.
- Batch/deduplicate repository/commit details where API endpoint permits.
- Cache completed commit detail keyed by SHA/detector version only if freshness/privacy semantics are clear.
- Avoid rereading known unchanged commit patches across overlapping scheduled windows.
- Ensure duplicate keyword hits do not spawn redundant detail requests under concurrent races.
- Measure connection reuse and HTTP pool capacity against 16 worker default.
- Keep request pacing adaptive to headers and errors, with bounded state and observability.
- Do not increase concurrency based only on configured worker count.

### Priority C: durable scheduled work

- Define global per-scope lease and owner identity.
- Persist scheduled window start/end watermark.
- Use an overlap for indexing delay and reconcile late commits.
- Store each task's retry count, next-attempt time and last safe error category.
- Resume compatible pages on next scheduled trigger.
- Prevent two runs from scanning the same logical scope simultaneously.
- Handle DST/timezone through UTC scheduling only.
- Decide whether backlog drains before new windows or recent windows take priority.
- Bound backlog growth and expose backlog age.
- Verify backup/restore and migration rollback before cloud use.

### Priority D: AI quality and failure reduction

- Add client-level connect/read timeout split and request correlation ID.
- Record HTTP status class, latency, attempt number and model identifier without sensitive body.
- Retry only transient errors; surface programming/schema errors distinctly.
- Validate response IDs and exact index coverage.
- Persist batch-level state to resume partial postscan review.
- Count result persistence skips.
- Use circuit breaker and total AI-stage deadline.
- Test model/endpoint compatibility with synthetic JSON fixture cases.
- Compare metadata model performance against deterministic filters, not against assumed 100% ground truth.
- Keep auto-send disabled until human-reviewed fixture and live controlled pilot thresholds are met.

### Priority E: public product architecture

- Define public and operator data contracts separately.
- Add authentication and authorization threat model.
- Design Vercel app routes using allowlisted aggregate DTOs.
- Define server-to-worker API authentication and replay protection.
- Keep worker secrets out of frontend environment variables.
- Add abuse controls, request limits, audit trail and export policy.
- Create deployment and database migrations from clean state.
- Add health/readiness endpoints that do not reveal secrets or repo-level findings.
- Use synthetic data for staging and public frontend previews.
- Add rollback and incident response procedure.

## 31. Questions an architecture reviewer must answer before changing code

1. What is the system's unit of work: keyword/page/window, commit, file, finding, review batch, repository draft, or recipient attempt?
2. Which unit is persisted before each external request?
3. Which operation is idempotent and which can duplicate after a crash?
4. What does “complete” mean at scanner, task, run, wrapper, AI, draft, and SMTP layers?
5. Where can raw candidate values exist, and for how long?
6. Are exception strings ever logged from providers or SMTP libraries?
7. How are provider search and core API budgets independently tracked?
8. Can a shared secondary limit affect every configured token simultaneously?
9. What exact event causes a worker to rotate account versus pause/defer the whole run?
10. Does the runner stop launching work at the deadline but allow in-flight work to finish?
11. What happens to a leased task if the process exits while HTTP is blocked?
12. How is stale lease age chosen and monitored?
13. Can one finding match more than one task and be reviewed twice?
14. Can a finding persist but its AI review not match due line offset/identity mismatch?
15. Does any dashboard API serialize full ORM/database objects by accident?
16. Which routes expose repo names, file paths, owner addresses or findings?
17. Does local SQLite WAL produce backup consistency issues?
18. How do migrations run across multiple worker instances?
19. How does scheduler distinguish a missed run from an actively running long job?
20. How are incomplete provider results surfaced to operators?
21. How is the 1000-result per-query window represented in UI so users understand truncation?
22. Which keywords are high-yield, and what is the denominator for “yield”?
23. Are removed keywords reducing query requests enough to change throughput materially?
24. Are low-yield terms actually low-yield or just poorly scoped by current time filters?
25. Does a new keyword version invalidate only resume, or also prior dedup state?
26. Is detector hash stable across docs/format-only changes?
27. Does prompt version include schema, system prompt, model family and payload contract?
28. How does AI output map to findings if multiple values share one line?
29. What is the desired error policy if AI service is unavailable for hours?
30. Which errors should be retried, and what maximum user-visible delay is acceptable?
31. How will the false-positive corpus evolve without accidentally introducing usable keys?
32. How will false negatives be measured without exposing third-party credentials?
33. Does one repo-level notice disclose multiple finding paths and how are those selected?
34. What is the re-notice/cooldown policy and how can an operator safely override it?
35. Does contact discovery include profile email only when publicly returned by API?
36. What evidence proves a contact was published by the affected repository?
37. How are owner emails cached, expired and invalidated?
38. How can an operator see why a repo was skipped without seeing recipient address?
39. What does “submitted” mean in product language and how is bounce delivery observed?
40. What is the minimum public information the homepage needs to provide value?

## 32. Recommended order for implementation after review

1. Freeze current local schema and capture a safe baseline report.
2. Implement the synthetic corpus runner and test deterministic detector metrics.
3. Classify AI errors by safe category on fresh controlled synthetic runs.
4. Fix deterministic filter false positives/negatives based on labeled cases.
5. Fix AI transport/schema failure causes separately from classifier quality.
6. Add human adjudication workflow with safe labels/reasons and provenance.
7. Re-run matched worker experiments after keyword/config changes.
8. Add task-level timing and recovery information before tuning more concurrency.
9. Design PostgreSQL schema/lease semantics and migration test plan.
10. Implement remote worker image/job runner with secrets and stop controls.
11. Prove resume, overlap, crash, retry, duplicate and missed schedule behavior.
12. Build Vercel read-only aggregate frontend with synthetic data.
13. Complete security review of auth, privacy, logs and deployment.
14. Run a limited private pilot with email disabled.
15. Review all notices manually before any externally visible delivery pilot.
16. Add explicit release criteria and rollback plan.

## 33. Handoff instructions for an external model/reviewer

Use this document as context, then inspect the current files before proposing edits. Do not assume every statement in historical docs is current. Verify actual function bodies, migration version, command-line flags, `.env.example`, tests and the latest database analyzer output.

Prioritize root causes over broad rewrites. Keep commit-message search as the primary public-discovery route. Do not replace it with repository search without an explicit product decision. Do not fetch or validate third-party credential values. Do not propose sending raw credentials to any AI endpoint. Do not enable automatic email merely because a model returned `PASS`.

For each proposed change, provide:

- The specific observed defect or performance bottleneck.
- The source modules/functions affected and why.
- A design that preserves current safe-data boundaries.
- Migration, restart, retry, and rollback behavior.
- Mocked/synthetic tests and expected metrics.
- How throughput and completeness will be measured in matched runs.
- How false-positive and false-negative costs will be evaluated.
- What state/data is new or removed and how it is protected.
- Which claims are measured versus hypotheses.
- A staged rollout that keeps notifications manually approved.

Do not call an architecture “perfect,” “bulletproof,” or “production ready” based only on code review, successful imports, or a single scan. State remaining uncertainties and the evidence required to close them.

## 34. Module-by-module responsibility register

This register names the current source modules so a reviewer can navigate without mistaking the primary path for the entire repository.

### 34.1 Detection package

| Module | Current responsibility | Inputs | Outputs/state | Review focus |
|---|---|---|---|---|
| `detection/models.py` | Candidate and prefilter result data models | Parsed source and metadata | Pydantic records | Raw value lifetime and equality semantics |
| `detection/candidates.py` | High-recall extraction helpers | Patch/source text and path | In-memory `Candidate` values | Regex boundaries, multiline handling, duplicates |
| `detection/filters.py` | Deterministic placeholder/reference/test/low-info rejection | Candidate value, name, path/context | accepted/rejected plus reason | False-positive vs false-negative balance |
| `detection/features.py` | Character, length, name, context, file, provider features | Candidate | FeatureSet | Entropy is heuristic, context privacy |
| `detection/scoring.py` | Evidence weighting and suspicion score | FeatureSet | 0–100 score and reasons | Calibration, thresholds and explainability |
| `detection/pipeline.py` | Connect extraction, filtering, features and score | Content and path | AnalysisResult list | Shared behavior across legacy routes |
| `detection/scorer.py` | Compatibility/older score surface in repository | Depends on current body | Must inspect references | Avoid assuming unused/duplicate implementation |

### 34.2 GitHub package

| Module | Current responsibility | Main boundary |
|---|---|---|
| `github/client.py` | One-token HTTP client and endpoint adapters | Request/response parsing and typed errors |
| `github/multi_account.py` | Select among configured per-account clients | Account availability and rotation |
| `github/rate_controller.py` | Concurrency slots, pacing, pause and request telemetry | Shared local request admission |
| `github/budget.py` | Application-level global/per-repo request reservations | Budget before request send |
| `github/rate_limit.py` | Parse and represent provider rate headers/state | Primary limit snapshots |
| `github/errors.py` | Typed error hierarchy | Caller's retry/stop classification |
| `github/transport.py` | Transport composition and client construction | Connection reuse and timeout behavior |
| `github/guard.py` | Guarded transport request boundary | Allow/deny and fail closed |
| `github/counting.py` | Count requests by category/repo | Aggregate telemetry without header logging |
| `github/search.py` | Search-specific models/response helpers | Search endpoint semantics |
| `github/models.py` | Pydantic API response models | Validation/coercion of GitHub JSON |
| `github/run_summary.py` | Reporting data/formatting helpers | Safe run-level output |

### 34.3 Monitor package

| Module | Current responsibility | Relationship to primary commit search |
|---|---|---|
| `monitor/commit_search.py` | Keyword/query/slice/page planning | Primary search planner |
| `monitor/commit_search_runner.py` | Concurrent task execution, patch inspection, finding persistence | Primary scan coordinator |
| `monitor/commit_search_lock.py` | Run-level exclusion | Protects local run ownership |
| `monitor/ai_review.py` | Optional metadata-only Groq triage | Postscan candidate annotation |
| `monitor/precision.py` | Public finding type/provider precision rules | Final gate inside commit scan |
| `monitor/checkpoints.py` | Checkpoint data/helper support | Other/recent monitoring routes |
| `monitor/content_source.py` | Protocol/models for commit/file sources | Abstraction used by alternate scanner paths |
| `monitor/rest_source.py` | REST-backed ContentSource adapter | Repository-oriented scan mode |
| `monitor/discovery.py` | Recent discovery argument/window/query selection | Separate repository-discovery path |
| `monitor/coordinator.py` | Two-pass/repository task queue support | Alternate discovery workflow |
| `monitor/file_priority.py` | Prioritize changed files | Alternate repository scanner |
| `monitor/funnel.py` | Funnel/bottleneck formatting | Operational diagnostics |
| `monitor/outcomes.py` | Derive outcome/next action | Alternate runner outcomes |
| `monitor/runner.py` | Recent-repository scan orchestration | Not the primary commit-search runner |
| `monitor/runner_verified.py` | Verification-integrated scan helper | Higher-risk separate mode |
| `monitor/scheduler.py` | Hourly window calculation/orchestration | Local runner scheduling support, not cloud queue |
| `monitor/lock.py` | General file lock/stale lock handling | Local process coordination |

### 34.4 Storage package

| Module | Current responsibility | Data risk |
|---|---|---|
| `storage/db.py` | SQLite connect, transaction, schema migration | Database file and WAL need protection |
| `storage/store.py` | Run/task/repository/commit/finding/checkpoint persistence | Central persistence contract |
| `storage/adapters.py` | Convert detection output to finding records | Must not copy raw values to persisted fields |
| `storage/redaction.py` | Context masking, evidence construction, fragment assertions | Guard against raw-value leakage |
| `storage/safe.py` | Safe text/CSV/HTML output helpers | Injection/control-character protection |
| `storage/versions.py` | Schema/detector version hashing | Reproducibility and resume compatibility |

### 34.5 Disclosure package

| Module | Current responsibility | Boundary |
|---|---|---|
| `disclosure/config.py` | Read process or local dotenv settings | Secrets should never be printed |
| `disclosure/contacts.py` | Parse repo security files and owner profile email, cache results | Published contact provenance |
| `disclosure/owner_harvester.py` | Aggregate owners from DB/findings and public email lookup | Avoid synthetic recipients/author email |
| `disclosure/service.py` | Queue, policy, review, contact route, send, retry, summarize | Human approval and dedupe correctness |
| `disclosure/email_sender.py` | SMTP pooling, bounded parallel delivery and result objects | SMTP auth, retry duplication, no secret logging |
| `disclosure/email.py` | Older/simple email helpers and operator report path | Check for overlap and actual callsites |

### 34.6 Other package families

| Package | Likely scope in current tree | Must not be assumed |
|---|---|---|
| `scanner/` | Diff parsing, local scan models and statistics | Not necessarily used by 0.1.0 search runner |
| `sources/` | Local Git source adapters | Does not scan public GitHub itself |
| `history/` | Baseline/exposure/investigation workflows | Not equivalent to search task checkpointing |
| `verification/` | Provider registry/adapters/orchestration/reporting | Not ordinary scan; never validate third-party values |
| `pilot/` | Sampling, inspection, metrics, scoring, persistence | Pilot outputs may use different data contracts |
| `validation/` | Aggregation and result models | Not the candidate extraction pipeline |
| `v8/` | App/auth/public/operator modules for 0.1.0 direction | Files existing is not production deployment |

## 35. Configuration resolution and runtime environment

### 35.1 Environment ownership

The project has two relevant configuration readers. `app.config.settings.setting` reads only `os.environ`. `app.disclosure.config.disclosure_setting` first checks the process environment and then reads a local `.env` file relative to the project root. The PowerShell wrapper also has its own parsing/loading behavior. These can produce different results if one is changed without the others.

### 35.2 Precedence and process lifetime

For settings that call `disclosure_setting`, a process environment value wins over `.env`. A process that starts with a value continues using that environment even if `.env` changes later. Task Scheduler starts a fresh process for each run, but direct interactive Python shells may retain old environment variables. Debug configuration by printing only whether a setting is present or which safe category is configured, not its value.

### 35.3 Secret families

- GitHub single-token or comma-separated multi-token settings authorize API requests.
- Groq key authorizes AI metadata review.
- Fingerprint HMAC key stabilizes privacy-preserving cross-run correlation.
- SMTP username/password/from/contact settings authorize and identify notice delivery.
- DB paths and export paths are not secrets but point to sensitive local data.

### 35.4 Deployment-specific setting review

Before moving a setting to cloud, define which service needs it and whether it is build-time, runtime, or operator-only. Frontend public environment variables must never contain GitHub/Groq/SMTP secrets. Worker environment should use a secret manager and least-privilege service identity. Rotate access and invalidate old secrets if any credential was pasted into logs, source, or chat.

## 36. Request and task accounting examples

### 36.1 One logical keyword/page task

For one keyword and one time slice at page 1, the search request may return 100 commit summaries. The scanner then may perform up to one detail request for each newly discovered, not-already-known commit, subject to dedupe and failures. If 20 are duplicate/known and one detail is 404, the result-page count can still say 100 search results while detail inspection count is lower. Search requests and core requests must be counted separately.

### 36.2 Same page number across slices

For a three-hour range with 45-minute slices, a keyword can have four tasks called page 1. They differ by window start/end, so the log's `page 1` label alone is not a unique task identifier. Page 1 of each slice can produce different results; page number is local to one query window.

### 36.3 Same commit across keywords

One commit message can match several keywords. Each keyword search result consumes a search result slot. The scanner's per-run `(repo_id, sha)` tracking avoids re-inspecting a commit already completed in that run, but the corresponding search page tasks still need their own completion accounting. The report must distinguish search results, unique commits, commits attempted, and commits inspected.

### 36.4 Existing finding across scan runs

The database can recognize a commit already processed for a detector hash and skip it. If detector hash changes, the same commit can need rescanning. A finding identity may be updated with last-seen run, while first-seen provenance remains unchanged. Reports should specify whether they filter first-seen run, last-seen run, or current run association.

### 36.5 AI batch error

If one batch contains ten candidates and the final HTTP response is 429, the candidate result count can be ten `ERROR` while the failed batch/error-category count is one. A report saying “one AI error” could therefore mean one batch or one candidate. Label the unit explicitly.

### 36.6 Repo-level draft group

If a repository has eight findings, queue logic can create one repo-level draft rather than eight separate messages. This reduces spam but creates a need to include multiple safe file/commit references or select a representative one. A report should distinguish findings eligible, repositories grouped, drafts created, contacts discovered, recipients selected, and sends accepted.

## 37. Efficiency hypotheses versus measured facts

### Measured in current DB

- The 16-worker two-hour run has the highest inspected-per-minute result in the 32/16/8/20 matched group.
- That run remains partial and has incomplete/deferred tasks.
- The 8-worker run has anomalously high core latency and should be repeated before interpretation.
- Later 16-worker scans have higher throughput but different time windows and task results.
- Run 15 has a large incomplete-response-page count and one recorded rate-limit event.
- Historical AI result storage has 398 `ERROR` rows out of 696.

### Plausible but not yet proven

- Higher worker count may increase contention or secondary-limit risk.
- Keyword reduction may reduce search requests and workload.
- Search pacing may cap throughput before worker count does.
- Commit detail may dominate long-tail latency.
- Database writes may become a bottleneck after HTTP gains.
- Metadata-only AI may classify less accurately than a value-aware local classifier.
- A durable resume queue may improve scheduled coverage without reducing individual scan latency.

Each hypothesis needs telemetry or controlled experiments. Do not present one as a measured cause without evidence.

## 38. Release-quality gates for architecture changes

### Functional gate

- Primary entrypoint starts with documented defaults.
- Invalid arguments fail before opening external requests.
- A complete synthetic task set reaches final status deterministically.
- Process interruption leaves recoverable leases.
- Resume does not duplicate persisted findings or notices.

### Coverage gate

- Search page outcome and detail outcome are separately represented.
- Every scheduled task is terminal or visibly deferred/retryable.
- Stop reason is consistent across Python output, wrapper output, database and logs.
- `PARTIAL` includes a reason and actionable resume path.
- No report calls a bounded run fully complete when tasks remain incomplete.

### Privacy gate

- Candidate values are absent from logs, CSV, exception messages, AI payload and email body.
- Contact email is absent from public output and ordinary logs.
- Test fixture strings cannot be interpreted as provider-valid secrets.
- New DB columns have reviewed classification and retention policy.
- Report artifacts are kept local/private unless scrubbed and approved.

### AI gate

- Request payload is allowlisted and snapshot-tested with synthetic inputs.
- Each expected candidate maps to at most one persisted review per run.
- Batch and candidate counts have explicit units.
- All response-schema failure paths have synthetic mocked cases.
- Error category and retry count are visible without provider body leakage.
- Auto-notice remains blocked by default and never depends on AI alone.

### Disclosure gate

- Contact source is tied to affected repository or its owner public profile.
- Suppression/cooldown behavior is explicit and auditable.
- Duplicate sends are prevented across retries/restarts.
- Manual approval identity/rationale is recorded.
- SMTP acceptance is described accurately.
- Operator can see why each repo was skipped without exposing address data.

### Performance gate

- Benchmarks share exact config/code/keyword version and have repeated runs.
- Report includes median and tail latency, not only a best throughput point.
- Increased throughput does not worsen failure/incomplete rates beyond threshold.
- Time-budget semantics include postscan stages or report those separately.
- Resource use (memory, DB size, network, API budget) is measured.

### Deployment gate

- Cloud worker and frontend have separate identities/secrets.
- PostgreSQL migration and rollback are rehearsed from a clean DB.
- Scheduler missed-run recovery and single-run lease are proven.
- Vercel route auth, CSRF, CORS, caching and public DTOs are reviewed.
- Observability uses safe IDs and categories only.
- Backups, retention, restore and incident response are documented.

## 39. “Current implementation” claims that require source re-check

Because this repository has many legacy/experimental routes, an external reviewer should re-run `rg`/call-site inspection before asserting any of these:

- Which scan wrapper is the actual scheduled task action.
- Whether `.env` settings are loaded by direct CLI, wrapper, both, or neither for a specific key.
- Whether recent repository scan shares the same client/worker/rate limiter as commit search.
- Whether 0.1.0 routes are mounted or merely implemented in modules.
- Whether verification modules are reachable from a public command.
- Whether a schema migration is applied automatically at each entrypoint.
- Whether AI candidate list is cleared from memory after completion/error.
- Whether human approval is enforced consistently in every CLI/automatic path.
- Whether disclosure contacts are re-fetched on delivery or accepted from a cache.
- Whether SMTP recipient results are stored individually for partial multi-recipient success.
- Whether weekly cooldown is still active in the exact path under review.
- Whether old delivery attempts are idempotently retried after restart.
- Whether project-level `.env` parsing respects comments/export syntax/escaped values.
- Whether all reports use safe serialization helpers.
- Whether run timestamps are UTC and compare consistently across old schema versions.

Do not rely solely on this narrative when changing behavior; confirm the active call graph and tests for the exact code revision.

## 40. External review output template

The next architecture review should return a structured response with these sections:

### A. Verified current-state map

- Entrypoints and call chains verified from source.
- Storage and schema version verified from code and local DB metadata.
- AI exact request/response path verified from source and mocked traces.
- Delivery policy and contact route verified from every send entrypoint.
- 0.1.0 route exposure and authentication verified from server registration.

### B. Defect and bottleneck register

For each item, include severity, reproducibility, evidence, affected data, exact modules/functions, impact, and whether it is confirmed or suspected.

### C. Target architecture

Define process boundaries, data ownership, queues/leases, DB consistency, provider clients, AI stages, human policy, frontend API, deployment environments, observability and recovery.

### D. Migration design

Map each existing SQLite entity to target PostgreSQL entity. Explain IDs, uniqueness, lock semantics, timestamps, JSON fields, retention, backfill, compatibility, rollback and dual-write avoidance.

### E. Performance plan

Use measured 16-worker baseline, identify missing telemetry, propose matched experiments, target service-level objectives and acceptance criteria. Do not promise speedup without a model and observed results.

### F. AI quality plan

Separate transport reliability from classifier accuracy. Define test corpus, labeling and metrics, prompt/model versioning, schema validation, safe payload, retry/circuit breaker and manual fallback.

### G. Safety/privacy plan

Threat model credentials, contact addresses, logs, exports, public API, worker secrets, prompt injection via source text and email side effects.

### H. Phased PR plan

Small reviewable changes, source files, migrations, tests, rollout order, rollback, and explicit “not included” scope for each phase.

### I. Unresolved questions

List any uncertainty that cannot be resolved from current source or database; do not fill gaps with assumptions.
