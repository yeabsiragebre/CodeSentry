# Scan efficiency measurement

CodeSentry records scan outcomes in SQLite. Compare throughput only between runs
with the same search window, page size, page range, keyword set, stop limits, and
similar database state. A run stopped by a commit cap is not directly comparable
to one stopped by its time limit.

## Read the existing run history

The analyzer opens the selected database in read-only mode and reads only run
configuration, aggregate counters, task states, coverage metadata, and timing
telemetry. It does not query findings, credential values, repository names,
tokens, or email addresses.

```powershell
python scripts/analyze_scan_efficiency.py --db data/CodeSentry.db
```

Use the database that contains the scans you want to compare. Older project
databases may still be named `data/gsm.db`:

```powershell
python scripts/analyze_scan_efficiency.py --db data/gsm.db
```

The report includes configured and observed peak workers, elapsed time,
inspected commits per minute, known commits skipped, requests per inspected
commit, rate-limit events, incomplete/truncated search responses, task states,
and—on runs made after telemetry was added—mean search/core request latency plus
time spent waiting for a worker slot or configured pacing.

## What the historic runs say

The current database has four two-hour runs with the same page size and page
range. They inspected about 34, 93, 4, and 31 new commits per minute at 32, 16,
8, and 20 workers respectively. The 16-worker run was the strongest sample in
that set. Later 16-worker runs recorded about 70-239 commits per minute across
3-, 6-, and 10-hour windows; these are not matched workloads, and one hit the
time limit. The records support 16 as the current default. They do not establish
a universal optimum or guarantee that a run will finish within two hours.

Four recent runs (11, 12, 13, and 15) recorded zero detected findings for
`deepseek api key`, `qwen api key`, `huggingface token`, and
`accidentally committed key`. `together ai` produced one finding in run 11 and
none in the next three. These five terms were removed from keyword set v4,
reducing the configured phrase count from 24 to 19. This trims low-yield search
work; it also reduces phrase-specific coverage for those terms. General key,
token, provider-pattern, and assignment detection remains active. Compare new
throughput with old runs cautiously because the keyword-set version changed.

Some newer runs were provided in terminal output but are not in the current
database. For example, a 32-worker 3-hour run with a three-page range inspected
1,828 commits in 1,254 seconds (about 88/minute), while a run capped at 5,000
commits inspected that many in about 1,113 seconds (about 269/minute). Keep
transcript-only measurements separate from database history, and do not treat
their run IDs as durable identifiers.

## Benchmark before changing concurrency

Use short, matched, non-overlapping windows and run each candidate more than
once. Keep the same 16-worker default as the normal scan configuration while testing
effective concurrency limits such as 8, 12, 16, 20, and 32. If evaluating 64, do so
as a controlled experiment; it is not presumed faster and may increase queueing,
secondary-limit risk, and incomplete responses. Compare the median of repeated
runs, not a single best result.

For each run, compare:

1. Inspected commits per minute and total elapsed time.
2. Search and core request latency, where available.
3. Slot wait versus pacing wait, which distinguishes worker contention from
   intentional rate control.
4. Rate-limit events, failed/incomplete pages, deferred tasks, and stop reason.
5. Requests per inspected commit, to expose workloads with expensive detail
   fetching or a high duplicate rate.

Choose the fastest concurrency that preserves acceptable coverage and does not
increase rate-limit or failure events. Do not optimize solely for the largest
`worker_peak`: GitHub search quotas and secondary limits are shared constraints,
and extra workers can add contention without increasing useful throughput.

## Telemetry added for new runs

New commit-search runs persist only aggregate performance fields inside the
existing coverage metadata. No schema migration is required. Request URLs,
headers, response bodies, and credentials are excluded. Historical runs keep
their original metadata, so request-latency and wait-time fields will be absent
for those runs; the analyzer reports dashes in that case.

Concurrency remains explicitly configured. Automatic worker adjustment should
only be considered after matched benchmarks show a repeatable improvement and
the policy has clear bounds for rate limits, coverage, and stop conditions.

## Reliability update (2026-12-24)

The efficiency prompt's original task-count expectation did not match the saved
run configurations. Runs 1-4 used keyword-set version v1 with 32 phrases and a
120-minute slice, so their initial task grid was 32 keyword/page-1 tasks, not
19 phrases x 2 slices x 10 pages = 380. Later tasks were added when a first page
proved that more pages were accessible or when GitHub's 1,000-result window
required splitting a time interval. Totals such as 356, 484, 320 and 326 differ
because those runs did not all create the same number of follow-on tasks.

Historical run 2 had 146 incomplete task rows, 8 provider responses with
`incomplete_results=true`, 56 responses marked truncated, and 5 failed commits.
Those counters use different units and overlap, so subtracting them to infer a
number of unexplained tasks is not valid. Historical rows did not record a
stable task reason code; they remain `unknown` in the analyzer. Schema v14 adds
bounded page reason codes for future work. It does not claim a retrospective
cause for old rows.

Initial work is now seeded with page 1 only. Later page tasks are created after
the response's `total_count` proves they are accessible and within the requested
page range. If the configured range starts after page 1, page 1 is a planning
request and its commits are not recorded or inspected. The run report counts
that planning request as completed work and shows later tasks separately.

Schema v15 adds a value-free `column_start` location to finding identity. This
prevents two different candidates on one line from collapsing into one finding.
Old findings retain their IDs and receive offset zero. AI review persistence
now reports matched and unmatched candidate counts so a missing finding row is
visible in the final summary.

The rate controller records request p50 and p95 alongside mean latency. These
quantiles and the new task reasons are available only for runs made with the
updated code. No public scan or provider verification was run to produce this
update.

## Deterministic production-path replay

Use the replay to verify scanner behavior after changes without spending GitHub
quota or contacting Groq, SMTP, or any other external service:

```powershell
.\.venv\Scripts\python.exe scripts\replay_commit_search.py --workers 16
```

The replay calls the normal commit-search runner, GitHub client, rate controller,
detector, and SQLite store. Its HTTPX transport serves fixed synthetic search
and commit-detail responses. The database is in memory, and the sample
credential-shaped values exist only in that test process. The default scenario
injects one HTTP 429 with `Retry-After`, then verifies retry and completion.
`--no-rate-limit` disables that injected response; `--commits-per-keyword` and
`--workers` change the workload. Output includes virtual retry delay, wall time,
request counts and latency, peak in-flight requests, coverage, and findings.

Replay throughput is a correctness signal, not a forecast of GitHub throughput:
the mock has no real network latency, provider indexing delay, public-IP
secondary-limit behavior, or account-specific quota. Use matched, approved
public scans for worker tuning; use replay to catch regressions in pagination,
retry handling, persistence, and measurement output.
