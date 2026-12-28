# CodeSentry

<p align="center">
  <img src="app/frontend/logo.png" width="150" alt="CodeSentry logo">
</p>

<p align="center">
  <strong>Find credential-shaped material in public GitHub commits. Keep the review careful, private, and owner-led.</strong>
</p>

<p align="center">
  Python · GitHub commit search · local candidate review · SQLite / Neon PostgreSQL · FastAPI
</p>

**Repository:** [`https://github.com/yeabsiragebre/CodeSentry`](https://github.com/yeabsiragebre/CodeSentry) · **Current project version:** `0.1.0` · **Status:** local SQLite and shared PostgreSQL backends are supported; production cloud hosting and worker supervision still require deployment setup.

CodeSentry searches **public GitHub commit messages** for credential-related phrases, inspects the matching commit patches, and stores potential exposures with scan coverage and provenance. It is intended to help maintainers notice accidental public commits and review them responsibly.

> [!IMPORTANT]
> A finding is a heuristic candidate. It is not proof that a credential is real, active, exploitable, or owned by the repository owner. GitHub indexing, selected search pages, patch availability, rate limits, and time bounds can leave commits uninspected. Public scanning never tests a discovered credential.

## Contents

- [What CodeSentry does](#what-codesentry-does)
- [Architecture](#architecture)
- [Scan pipeline](#scan-pipeline)
- [Owner workflow and provider checks](#owner-workflow-and-provider-checks)
- [Repository layout](#repository-layout)
- [Requirements and local setup](#requirements-and-local-setup)
- [Configuration](#configuration)
- [Run a scan](#run-a-scan)
- [Read scan results](#read-scan-results)
- [Run the local web app](#run-the-local-web-app)
- [Cloud deployment](#cloud-deployment)
- [Disclosure and email](#disclosure-and-email)
- [Coverage, limits, and known boundaries](#coverage-limits-and-known-boundaries)
- [Testing and code quality](#testing-and-code-quality)
- [Contributing](#contributing)
- [Security and privacy](#security-and-privacy)
- [License](#license)

## What CodeSentry does

| Area | Current behavior |
|---|---|
| Discovery | Searches GitHub commit messages using a versioned set of phrases and a UTC time window. |
| Patch inspection | Fetches matching commit details and examines the returned added and removed patch regions. |
| Candidate detection | Combines provider-shaped patterns, assignment/context signals, and generic secret checks. |
| Placeholder review | Applies deterministic local rules for templates, masks, sequences, repeated text, and dummy markers. |
| Review outcomes | Records `PASS`, `FAIL`, `UNSURE`, or an operational review error; `UNSURE` is left for people. |
| Persistence | Uses SQLite for local development or shared Neon/PostgreSQL for worker and web deployments. Scan state, page progress, masked finding context, and review metadata use the same store interface. |
| Reporting | Shows run summaries and coverage; exports can be configured and should be treated as private. |
| Disclosure | Supports contact discovery, drafts, human review, and SMTP delivery. Email and automatic policy delivery are enabled by default; automatic sends remain limited to eligible local-review `PASS` findings. |
| Owner portal | Provides authenticated repository and finding views plus separately confirmed owner-authorized provider checks. |
| Public dashboard | Serves coarse aggregate counts and a local prototype UI. It is not a production Vercel deployment. |

The project also contains a **separate recent-repository discovery mode** (`scripts/scan_recent.py`). It is not the primary commit-message search and does not silently replace it.

## Architecture

The scanner, web app, and owner actions share the application and database code, but they have different trust boundaries. The scan worker discovers and reviews candidates. The public API exposes only coarse aggregates. The owner portal requires authentication and ownership checks before exposing masked finding metadata or offering an individual provider check.

```mermaid
flowchart TB
    subgraph Worker[Scanner and scheduler]
        Entry[main.py scan or main.py schedule]
        Plan[Commit-search planner<br/>keyword × time slice × page]
        Pool[Shared worker pool<br/>default 16 concurrent tasks]
        GH[GitHub client<br/>timeouts · rate tracking · account rotation]
        Detect[Patch parsing and candidate detection]
        Review[Deterministic local review<br/>PASS · FAIL · UNSURE]
        Entry --> Plan --> Pool --> GH
        GH -->|search results and commit patches| Detect --> Review
    end

    subgraph Data[Shared persistence]
        DB[(SQLite locally / Neon PostgreSQL remotely<br/>runs · tasks · repositories · findings<br/>reviews · disclosure state)]
        Reports[Masked summaries and optional exports]
        Review --> DB
        Plan --> DB
        DB --> Reports
    end

    subgraph Web[FastAPI and frontend prototype]
        PublicAPI[Public aggregate API<br/>coarsened counts]
        PublicUI[Public dashboard]
        OAuth[GitHub OAuth session]
        OwnerAPI[Owner API<br/>identity and repository authorization]
        OwnerUI[Owner portal]
        DB --> PublicAPI --> PublicUI
        OAuth --> OwnerAPI --> OwnerUI
        DB --> OwnerAPI
    end

    subgraph Notice[Optional responsible disclosure]
        Contacts[SECURITY.md / security.txt<br/>plus permitted public profile fallback]
        Human[Human review and approval]
        SMTP[SMTP submission]
        DB --> Contacts --> Human --> SMTP
    end
```

The scheduler is a **persistent process**, not a cloud service included in this repository. `python main.py schedule` runs one scan cycle, completes configured post-scan work, waits, and starts another cycle. Run one scheduler instance under a supervisor. Neon/PostgreSQL is the shared cloud backend; SQLite remains the local default when no database URL is configured. PostgreSQL advisory locks coordinate scan and scheduler instances across hosts.

### Component map

| Component | Responsibility |
|---|---|
| `app/monitor/commit_search.py` | Search keywords, UTC windows, page tasks, and scan configuration. |
| `app/monitor/commit_search_runner.py` | Coordinates search/detail work, shared workers, persistence, coverage, limits, and run summary. |
| `app/monitor/local_review.py` and `app/monitor/precision.py` | Local candidate review, placeholder rules, provider signals, and review reason codes. |
| `app/github/` | GitHub REST transport, request accounting, rate-limit state, budgets, and multi-account rotation. |
| `app/scanner/` | Parses returned commit patches and extracts source regions for analysis. |
| `app/detection/` | Candidate extraction, evidence, filters, and severity/scoring helpers. |
| `app/storage/` | SQLite schema versions, a PostgreSQL schema snapshot, pooled connections, transaction helpers, redaction, and store operations. |
| `app/disclosure/` | Security contact discovery, eligibility, draft/review/send workflow, and SMTP handling. |
| `app/verification/` | Fixed provider adapters used only by the explicit owner-authorized workflow. |
| `app/v8/` | FastAPI routes for public aggregates, auth, owner operations, local history, and operator controls. |
| `app/frontend/` | Active public dashboard and owner portal assets served by the FastAPI application. |
| `scripts/` | Python scan, reporting, audit, benchmark, and development tools. |
| `tests/` | Mocked service tests and explicitly synthetic credential fixtures. |
| `docs/` | Current operator and architecture guides, plus labeled historical records. |

## Scan pipeline

```mermaid
sequenceDiagram
    autonumber
    participant S as main.py / scheduler
    participant R as Commit-search runner
    participant W as Shared workers
    participant G as GitHub API
    participant D as Detector and local reviewer
    participant DB as SQLite store
    participant P as Post-scan stages

    S->>R: Start a bounded scan window
    R->>DB: Create run and persist planned page tasks
    loop While work and limits allow
        R->>W: Lease distinct keyword / slice / page tasks
        W->>G: Search commit messages
        G-->>W: Indexed commits plus rate-limit headers
        W->>G: Fetch commit detail for eligible results
        G-->>W: Commit patches (some may be unavailable)
        W->>D: Analyze returned patch text locally
        D-->>W: Candidate evidence and local review outcome
        W->>DB: Save repository, commit, finding, and task state
        W-->>R: Coverage and request counters
    end
    R->>DB: Persist final status, stop reason, and summary
    R-->>S: Return run ID and exit state
    S->>P: Run enabled post-scan stages
    P->>DB: Record reports, reviews, or disclosure attempts
```

### Worker and search defaults

| Setting | Current default / behavior |
|---|---|
| Workers | 16 concurrent tasks. This is not the number of GitHub accounts. |
| Search pages | Pages 1–10. |
| Results per page | 100, giving a maximum configured 1,000 indexed results per keyword/time slice. |
| One-shot lookback | 3.25 hours (`CODESENTRY_SCAN_HOURS`). |
| One-shot wall-clock cap | 7,200 seconds (`CODESENTRY_SCAN_MAX_SECONDS`). |
| Unique commit cap | Disabled by default (`CODESENTRY_SCAN_MAX_COMMITS=0`). |
| Scheduled scan cap | 10,800 seconds / 3 hours per scan. |
| Schedule delay | 1,800 seconds / 30 minutes after scan and post-scan work finish. |
| Window overlap | 15 minutes, with a 4-hour maximum lookback cap. |
| Rate limits | Headers and account state are tracked; rotation does not bypass search-resource or secondary limits. |

Results can change between runs because GitHub search indexing and API response conditions change. A `PARTIAL` run can still contain useful findings; it means the recorded work did not establish complete coverage for its configured scope. `FINISHED_WITHIN_CONFIGURED_BOUNDS` means the configured work ended, not that every matching commit was inspected.

## Owner workflow and provider checks

The owner UI is for a person signed in through GitHub. A repository must be in CodeSentry's scanned repository data, and the repository owner namespace must match the signed-in GitHub identity before the personal repository can be authorized. Organization ownership is not supported by the current personal-account proof.

```mermaid
flowchart LR
    Login[GitHub sign-in] --> Identity[Resolve linked GitHub identity]
    Identity --> Repo[Select or enter a scanned personal repo]
    Repo --> Proof{Repo namespace matches identity?}
    Proof -->|No| Deny[Fail closed]
    Proof -->|Yes| Masked[Authorize repo and show masked findings]
    Masked --> Check{Owner requests one finding check?}
    Check -->|No| Review[Continue ordinary review]
    Check -->|Yes| Consent[Confirm authority and provider request]
    Consent --> Fetch[Re-fetch exact public commit]
    Fetch --> Fingerprint[Verify recorded coordinates and HMAC fingerprint]
    Fingerprint --> Adapter[One fixed allowlisted HTTPS GET adapter]
    Adapter --> Result[Show provider response status]
    Result --> Email{Owner separately requests result email?}
    Email -->|Yes| SafeEmail[Email safe status and link only]
    Email -->|No| Review
```

Provider checks are opt-in and run one finding at a time. Each request needs explicit confirmation that the person is authorized to test that credential and consent to the specific provider request. The backend re-fetches the public source patch, validates finding coordinates and a keyed HMAC fingerprint, then uses a fixed allowlisted HTTPS GET endpoint with redirects disabled. Raw material is transient in memory for that request; it is not returned to the browser, persisted, logged, exported, or emailed. An inconclusive provider response is not proof either way.

For an unknown provider, the UI may offer a fixed list. Only providers with an approved adapter are enabled. A wrong provider choice can be inconclusive. Arbitrary URLs, methods, payloads, and user-provided cURL commands are not accepted.

Current fixed adapters cover Anthropic, Cloudflare user tokens, DeepSeek, Google, GitHub, Groq, Hugging Face, Mistral, OpenAI, OpenRouter, Replicate, Stripe, and Together AI. AWS, Azure OpenAI, Cohere, Perplexity, Slack, Supabase, and xAI are listed as unavailable until a safe provider-specific check is implemented and reviewed. A generic secret may not have a suitable adapter at all.

### API surfaces

| Route group | Examples | Exposure |
|---|---|---|
| Public aggregate | `GET /api/v1/public/stats`, `/scans`, `/findings-trend`, `/metrics`, `/health` | Fixed-shape and coarsened counters; no repository or finding-level records. |
| Authentication | `POST /api/v1/auth/login`, `GET /callback`, `GET /me`, `POST /logout` | OAuth and session lifecycle. |
| Owner | `/api/v1/owner/repositories`, `/repositories/findings`, `/activity` | Authenticated, repository-scoped, masked metadata. |
| Owner verification | `POST /api/v1/owner/repositories/findings/{id}/verify` | One explicitly confirmed fixed-adapter check per finding. |
| Owner result email | `POST /api/v1/owner/verification-attempts/{id}/email-result` | Separate owner action; sends safe result metadata only. |
| Operator | `/api/v1/operator/health`, `/scheduler`, `/emergency-stop`, `/audit` | Restricted operational controls; these APIs do not create a cloud worker. |
| Local scan history | `/api/v1/local/runs`, `/runs/{id}` | Loopback-only local inspection routes; disabled for non-loopback binds. |

The API route list is not a promise that every deployment setting is configured. OAuth callbacks, owner sessions, SMTP and database persistence each need local or deployment configuration.

## Candidate review semantics

Candidate extraction and candidate review are distinct stages. Provider-format matches and high-signal generic assignments produce candidates from patch content; local review then looks for concrete placeholder evidence and credential-like structure.

| Outcome | Meaning | Disclosure consequence |
|---|---|---|
| `PASS` | Current deterministic rules found enough credential-like evidence to retain the candidate. | Does not prove validity. Human approval and other delivery policy still apply. |
| `FAIL` | Evidence identifies a template, mask, known dummy marker, repeated filler, sequence, or comparable non-credential pattern. | Not eligible for automatic disclosure. |
| `UNSURE` | Rules cannot safely decide. | Keep for human review; do not treat as an automatic-send pass. |
| `ERROR` | Review could not finish or persist a decision. | Operational failure; never treat as a pass. |

The local rules inspect template/mask markers, repetition, sequences and keyboard patterns, dummy words, and suspicious dummy text joined to a realistic-looking token edge. A short common word or character run inside an otherwise opaque value is not enough by itself to reject a candidate. The current scan path is deterministic and offline: historical AI-review documents describe earlier experiments, not a live model call on each scan. Synthetic corpora are useful regression fixtures but are not proof of real-world accuracy.

## Repository layout

```text
.
├── app/
│   ├── config/          # Runtime settings
│   ├── detection/       # Candidate extraction, evidence, filtering, scoring
│   ├── disclosure/      # Contacts, drafts, review, email delivery
│   ├── frontend/        # Served public and owner UI assets
│   ├── github/          # GitHub API, transport, rate limits, rotation
│   ├── history/         # Exposure and baseline analysis
│   ├── monitor/         # Search, workers, scheduler, local review
│   ├── scanner/         # Commit patch parsing and extraction
│   ├── storage/         # SQLite schema, migrations, persistence
│   ├── verification/    # Owner-authorized provider adapters
│   └── v8/              # FastAPI application and route modules
├── data/                # Local databases and evaluations; keep private
├── docs/                # Current guides and historical implementation records
├── scripts/             # Supported CLIs and engineering tools
├── tests/               # Mocked tests and synthetic fixtures
├── main.py              # scan, schedule, serve, health, and config commands
├── scan-complete.ps1    # Interactive Windows scan wrapper
├── Dockerfile           # Non-root Python worker / service image
├── requirements.txt
└── .env.example
```

## Cloud deployment

The repository includes a Vercel entry point for the FastAPI web app and a
manually started, completion-driven GitHub Actions scan workflow. Vercel serves
the public and owner web routes; GitHub Actions runs the long scan as a separate
worker. The worker uses the shared Neon PostgreSQL database directly during the
scan. It does not scan into temporary SQLite and copy a finished run afterward.

See [the cloud deployment guide](docs/DEPLOYMENT_VERCEL_ACTIONS.md) before
deploying. The guide lists the exact GitHub Environment secrets, Vercel
variables, OAuth callback, one-time database setup, start/stop behavior, and
smoke checks. A production deployment is not complete until those external
settings are entered and verified.

## Requirements and local setup

- Python 3.13 or newer
- Git
- PowerShell 5.1 or PowerShell 7 for the interactive Windows wrapper
- Optional: Docker for building the container image

```powershell
git clone https://github.com/yeabsiragebre/CodeSentry.git
cd CodeSentry
py -3.13 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

On macOS or Linux, create and activate the virtual environment with `python3.13 -m venv .venv` and `source .venv/bin/activate`.

Never commit `.env`. Put only local development values there. `main.py` loads simple `.env` entries without overriding values already set in the process environment. A deployed service should inject secrets from its platform secret manager; do not bake secrets into the image.

## Configuration

Start from `.env.example`. Important settings include:

| Variable | Purpose |
|---|---|
| `CODESENTRY_GITHUB_TOKEN` | One GitHub API token. The old `GITHUB_TOKEN` name remains a local compatibility alias. |
| `CODESENTRY_GITHUB_TOKENS` | Comma-separated tokens for account rotation. The old `GITHUB_TOKENS` name remains a compatibility alias. Use only accounts and tokens you control. |
| `CODESENTRY_DATABASE_URL` | Pooled PostgreSQL URL for shared runtime storage. When absent, local SQLite is used. `DATABASE_URL` remains a compatibility alias. |
| `CODESENTRY_DATABASE_URL_UNPOOLED` | Direct PostgreSQL URL used for migration and session-level advisory locks. Keep private. `DATABASE_URL_UNPOOLED` remains a compatibility alias. |
| `CODESENTRY_DB_POOL_SIZE` | Maximum pooled PostgreSQL connections per process; default `8`. |
| `CODESENTRY_DB_PATH` | Local SQLite path; defaults to `data/CodeSentry.db`. Ignored when a PostgreSQL URL is configured. |
| `CODESENTRY_SCAN_HOURS` | One-shot scan lookback; default `3.25`. |
| `CODESENTRY_SCAN_START_PAGE` / `CODESENTRY_SCAN_END_PAGE` | One-shot page range; defaults `1` and `10`. |
| `CODESENTRY_SCAN_PER_PAGE` | GitHub result count per page; default `100`. |
| `CODESENTRY_SCAN_WORKERS` | One-shot worker count; default `16`. |
| `CODESENTRY_SCAN_MAX_COMMITS` | Unique commit cap; `0` disables this cap. |
| `CODESENTRY_SCAN_MAX_SECONDS` | One-shot maximum runtime in seconds; default `7200`. |
| `CODESENTRY_SCHEDULE_DELAY_SECONDS` | Wait after a scheduled cycle; default `1800`. |
| `CODESENTRY_SCHEDULE_MAX_SCAN_SECONDS` | Scheduled scan time cap; default `10800`. |
| `CODESENTRY_SCHEDULE_OVERLAP_MINUTES` | Overlap between successive windows; default `15`. |
| `CODESENTRY_SCHEDULE_LOOKBACK_CAP_HOURS` | Maximum scheduler lookback; default `4`. |
| `CODESENTRY_LOCAL_REVIEW_ENABLED` | Enables deterministic post-scan local review; default `true`. |
| `CODESENTRY_FINGERPRINT_KEY` | Private stable HMAC key required for owner-authorized provider checks. Use the same secret for scanner and web processes; rotating it disables checks for prior reviews. |
| `CODESENTRY_V8_JWT_SECRET` | Secret used to sign owner-session tokens. Set a strong private value before enabling owner sign-in. |
| `CODESENTRY_GITHUB_CLIENT_ID` / `CODESENTRY_GITHUB_CLIENT_SECRET` | GitHub OAuth application credentials for owner sign-in. The old `GITHUB_CLIENT_*` names remain compatibility aliases. |
| `CODESENTRY_V8_BASE_URL` | Public base URL used for OAuth callbacks and owner links; keep the local default for local development. |
| `CODESENTRY_V8_HOST` / `CODESENTRY_V8_PORT` | Optional server bind settings. `PORT` takes precedence when supplied by a host. |
| `CODESENTRY_DISCLOSURE_EMAIL_ENABLED` | Enables SMTP delivery plumbing; default `true`. |
| `CODESENTRY_DISCLOSURE_AUTO_SEND_ENABLED` | Enables automatic disclosure mode; default `true`. |
| `CODESENTRY_DISCLOSURE_HUMAN_APPROVAL_REQUIRED` | Requires a human to approve each draft; default `false`. Automatic sends are restricted to current local-review `PASS` findings. |
| `CODESENTRY_SMTP_*` | SMTP host, port, credentials, sender, and display name. |
| `CODESENTRY_OWNER_PORTAL_URL` | Optional HTTPS base URL for safe owner-dashboard links in notices. |

GitHub token rotation can distribute requests among configured tokens. It does not multiply every GitHub limit and cannot bypass secondary or search-resource limits. More workers can increase contention rather than throughput; 16 is the current default based on a limited local comparison, not a universal optimum.

## Run a scan

### Interactive Windows scan

```powershell
.\scan-complete.ps1
```

The wrapper prompts for a lookback and page range when arguments are not supplied. Example:

```powershell
.\scan-complete.ps1 -Hours 3 -StartPage 1 -EndPage 10 -PerPage 100 -Workers 16 -MaxCommits 0
```

### One-shot Python worker

```powershell
python main.py scan
python main.py scan --help
```

`python main.py scan` runs one scan and exits after its configured post-scan stages. Disclosure processing runs only when its enablement settings permit it. The aggregate operator report has a separate switch. Exit code `3` means a later post-scan stage failed; the scan record is still saved.

### Completion-driven scheduler

```powershell
python main.py schedule
```

The local scheduler starts immediately, runs scanning and enabled post-scan work, waits 30 minutes, then begins another dynamically windowed scan. Keep exactly one process running under a supervisor. Do not start copies on a repeating timer. Use `--max-cycles N` for a finite controlled run. The cloud deployment guide describes the separate GitHub Actions loop; do not run the local scheduler at the same time as that cloud loop.

### Other commands

```powershell
python main.py serve
python main.py health
python main.py config
python scripts/scan_commits_v6.py --help
python scripts/scan_recent.py --help
python scripts/codesentry.py --help
python check_api_credits.py
```

`main.py serve` starts the local FastAPI prototype on `http://127.0.0.1:8766` by default. If that port is already in use, stop the existing server or set `CODESENTRY_V8_PORT` (or the hosting platform's `PORT`). `main.py config` prints safe non-secret settings; it must not print `.env` values.

## Read scan results

The default database is `data/CodeSentry.db`. Keep the database, CSV exports, and logs private. Masked context still exposes repository, commit, and file provenance.

```powershell
python scripts/codesentry.py --db data/CodeSentry.db runs
python scripts/codesentry.py --db data/CodeSentry.db findings
python scripts/codesentry.py --db data/CodeSentry.db coverage --run RUN_ID
python scripts/codesentry.py --db data/CodeSentry.db report --html report.html
```

For safe local candidate and notification-state auditing:

```powershell
python scripts/audit_finding_reviews.py --db data/CodeSentry.db --run-id RUN_ID --summary
python scripts/audit_finding_reviews.py --db data/CodeSentry.db --run-id RUN_ID --csv data/run-audit.csv
```

The audit avoids reading or printing raw credential values and recipient addresses. Its CSV still contains provenance and must be kept private.

## Run the local web app

```powershell
python main.py serve
```

Open:

- Public dashboard: `http://127.0.0.1:8766/`
- Owner dashboard: `http://127.0.0.1:8766/owner`
- API health: `http://127.0.0.1:8766/api/v1/public/health`

The public dashboard reads allowlisted aggregate endpoints. Counts are coarsened to groups of ten and small trend groups are hidden. It does not expose repository names, finding coordinates, recipients, or credential values. Its latest scan panel is an aggregate summary.

The owner portal uses GitHub OAuth and owner-scoped APIs for personal repositories that CodeSentry has indexed. It shows masked findings, account activity, and access state. Its filters operate on the findings currently loaded. Each provider check requires a separate owner action and confirmation. Result email is another opt-in action and contains only safe status and finding-link information. Provider checks also require a configured `CODESENTRY_FINGERPRINT_KEY`; when that key or the required provenance is missing, the check fails closed. Reviews created before the key was configured have no saved fingerprint and remain unavailable for checking; configuring the key does not backfill them. New reviews store a keyed fingerprint for later source re-fetch verification.

The Vercel entry point and production configuration checks are included, but Vercel, OAuth, Neon, SMTP, and GitHub Environment settings still need to be configured and smoke-tested. Both the web app and scanner use `CODESENTRY_DATABASE_URL` (or its compatibility alias `DATABASE_URL`) when present, so they share durable Neon state; do not point an ephemeral Vercel filesystem at SQLite. PostgreSQL migrations are fail-closed: a database with unknown application tables is not adopted automatically.

### Move local scan history to Neon

The migration copies the current local SQLite tables and rows, preserves IDs and scan provenance, and leaves the source file untouched. First take a Neon backup/snapshot and verify that the connection variables in the ignored local `.env` point to the intended project. The command refuses a populated target unless `--resume` is explicitly supplied.

```powershell
$env:CODESENTRY_MIGRATION_CONFIRM = 'CODESENTRY_NEON'
& .\.venv\Scripts\python.exe scripts\migrate_sqlite_to_postgres.py
& .\.venv\Scripts\python.exe scripts\migrate_sqlite_to_postgres.py --apply
Remove-Item Env:CODESENTRY_MIGRATION_CONFIRM
```

The first command is a read-only source preflight. The second initializes an empty target if needed, copies tables in foreign-key order in resumable batches, restores generated-ID sequences, and checks every final table count. It does not print database URLs or row contents. If an interrupted copy must be resumed against that exact target, rerun with `--apply --resume`; do not use resume to merge unrelated databases.

## Disclosure and email

Disclosure is separate from finding detection. The intended contact order is:

1. Addresses published in the affected repository's `SECURITY.md` or `security.txt`.
2. The repository owner's public GitHub profile email as an additional recipient when a security-file contact exists, or as a fallback when no security-file email is published.
3. Never use commit-author addresses or email addresses found in unrelated repositories as disclosure recipients.

Email and automatic delivery are enabled by default. The automatic worker only proceeds for findings with a current local-review `PASS`, valid public commit provenance, and a discovered `SECURITY.md`/`security.txt` email or public GitHub profile email. It deduplicates by finding and repository, observes active repository suppressions and a seven-day repository cooldown, and caps retries at three. Ambiguous or failed reviews are not sent automatically. SMTP `SUBMITTED` means the SMTP server accepted the message; it does not prove inbox delivery. Messages must never include raw credential values. Set `CODESENTRY_DISCLOSURE_EMAIL_ENABLED=false` and `CODESENTRY_DISCLOSURE_AUTO_SEND_ENABLED=false` to pause automatic notices.

The CLI supports a controlled draft/review/send workflow:

```powershell
python scripts/codesentry.py --db data/CodeSentry.db disclosure queue
python scripts/codesentry.py --db data/CodeSentry.db disclosure list --status DRAFT
```

Use the help for the exact review/send arguments in the installed project version. Do not treat a pattern match or provider-check result as permission to automatically notify a third party.

## Coverage, limits, and known boundaries

- GitHub commit-message search exposes a maximum 1,000 indexed results per keyword/time query when using 100 results × 10 pages. This is a search-result window, not a claim that only 1,000 commits exist.
- A page may be incomplete when GitHub returns fewer inspectable details than requested, when detail requests fail, or when a response is explicitly incomplete. Read the persisted task counts and stop reason.
- The scanner examines only patch content GitHub returns. Removed, unavailable, oversized, or binary content may not be inspectable.
- A time limit, request/rate limit, configured page range, API error, or interrupted process can leave deferred or incomplete tasks. Resume behavior depends on the recorded run/task state.
- High concurrency can raise latency and rate pressure. The worker count is concurrent tasks, not a rate-limit multiplier.
- Local review is deterministic and offline; it cannot establish whether a provider accepts a key. `PASS` means credential-like evidence met local rules, not that the key is active. `UNSURE` is intentionally unresolved.
- The synthetic evaluation data is nonfunctional and cannot prove real-world accuracy. False positives and false negatives remain possible.
- The owner portal supports personal-account repository ownership proof. Organization ownership needs a separate reviewed integration.
- Approved provider adapters cover only a subset of the displayed provider choices. Unsupported providers remain unavailable; generic secrets may have no safe adapter.
- Multi-hour scheduling is implemented as a local Python process. Cloud scheduling, production database migration, distributed leases, and deployment configuration are still outside the configured product.
- A production Vercel deployment is not included. The web app and local SQLite prototype should not be represented as production-ready.

Read [scan efficiency](docs/SCAN_EFFICIENCY.md), [remote scheduling](docs/REMOTE_SCHEDULING.md), [responsible disclosure](docs/RESPONSIBLE_DISCLOSURE.md), and the [architecture deep dive](docs/ARCHITECTURE_DEEP_DIVE.md) for more detail.

## Testing and code quality

Set up the development dependencies from `requirements.txt`, then run:

```powershell
ruff check .
ruff format --check .
python -m pytest tests/ -q
```

Tests should use mocked GitHub, SMTP, and provider clients. Do not use live public scanning or provider verification as a test. Synthetic credential fixtures must remain clearly synthetic and nonfunctional. A green test suite does not certify detection accuracy or production security.

For a local production-path replay without public GitHub requests:

```powershell
python scripts/replay_commit_search.py --workers 16
```

## Contributing

Contributions are welcome. Small, reviewable changes make it easier to preserve the safety properties of the scanner.

1. **Find the owner of the change.** Detection belongs in `app/detection/` or `app/monitor/precision.py`; scan planning and work coordination belong in `app/monitor/`; persistence belongs in `app/storage/`; UI work belongs in `app/frontend/`; owner provider checks belong in `app/verification/` and `app/v8/owner.py`.
2. **Open an issue or discussion** describing the behavior, evidence, and expected result before a broad change. For a small typo or isolated test fix, a concise pull request description is enough.
3. **Create a topic branch** from the current default branch and keep the patch focused. Do not include `.env`, databases, scan exports, local logs, tokens, or real credential material.
4. **Add or update mocked tests** for changed behavior. Include both positive and negative cases for detection, filtering, authorization, and error handling where applicable.
5. **Run the quality checks** above and report the exact commands and results. Never claim tests passed unless you ran them.
6. **Explain the risk and migration impact** in the pull request. Call out schema changes, endpoint behavior, configuration changes, and any change to candidate decisions or disclosure policy.
7. **Submit a pull request** with a clear summary, test evidence, and screenshots for visible UI changes. Keep raw findings and recipient data out of screenshots and logs.

### Areas where contributors can help

- More representative, clearly synthetic precision/recall evaluation cases.
- Better page/task coverage observability and reproducible scan benchmarks.
- Mocked API and OAuth lifecycle tests, especially denial and recovery cases.
- Accessible keyboard and screen-reader behavior in both dashboards.
- Production-ready storage and deployment designs, reviewed before implementation.
- Documentation cleanup that preserves useful historical worker and architecture records.

### Changes that need extra care

- Do not silently replace commit-message search with repository search.
- Do not widen public API responses to include repository or finding-level details.
- Do not send discovered credentials to an AI endpoint or provider as part of normal scanning.
- Do not add arbitrary URL, HTTP method, cURL command, or payload execution to owner checks.
- Do not weaken owner identity, per-finding consent, source re-fetch, fingerprint, or audit checks.
- Keep automatic disclosure limited to current local-review `PASS` findings with valid provenance and published recipient contacts. Preserve deduplication, suppression, cooldown, retry limits, and the operator kill switches; never include raw credential values in notices.

See [AGENTS.md](AGENTS.md) for contributor instructions and stricter security invariants. Historical reports in `docs/` are records of older project snapshots; current behavior is defined by source, current guides, and reproducible tests.

## Security and privacy

- Use only GitHub API tokens you control and comply with GitHub's terms and rate limits.
- Do not use findings from repositories you do not own to access, test, or exploit credentials.
- Ordinary reports, logs, exports, dashboard APIs, and email must not include raw values.
- Keep databases and masked exports private; masked context can still expose sensitive repository and commit provenance.
- Owner provider checks require individual explicit consent, an owner identity match, source re-fetch, HMAC fingerprint verification, and a fixed approved adapter.
- Provider responses describe endpoint behavior, not proof of ownership, authorization, or impact.
- If a token or password is exposed, revoke it and replace it. Removing it from a working file does not remove it from Git history.
- A clean scan does not prove that no secret exists.

Report vulnerabilities through the repository's private security reporting channel after it is configured. Until then, avoid opening public issues containing exploit details, secrets, or personal contact data.

## License

CodeSentry is released under the [MIT License](LICENSE).
