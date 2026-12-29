<div align="center">

<a href="https://codesentryproject.vercel.app">
  <img src="banner.png" width="100%" alt="CodeSentry: watching public commits for leaked secrets">
</a>

<br><br>

[![Live platform](https://img.shields.io/badge/live-platform-d4ff00?style=for-the-badge&logo=vercel&logoColor=black)](https://codesentryproject.vercel.app)
[![Star on GitHub](https://img.shields.io/badge/star-on%20GitHub-181717?style=for-the-badge&logo=github)](https://github.com/yeabsiragebre/CodeSentry)

[![CI](https://github.com/yeabsiragebre/CodeSentry/actions/workflows/ci.yml/badge.svg)](https://github.com/yeabsiragebre/CodeSentry/actions/workflows/ci.yml)
![Version](https://img.shields.io/badge/version-0.1.0-blue)
![Python](https://img.shields.io/badge/python-3.13%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![Database](https://img.shields.io/badge/SQLite%20%7C%20Neon-PostgreSQL-4169E1?logo=postgresql&logoColor=white)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

**Find credential-shaped material in public GitHub commits.<br>Keep the review careful, private, and owner-led.**

[Live platform](https://codesentryproject.vercel.app) · [Quick start](#quick-start) · [How it works](#how-it-works) · [Configuration](#configuration) · [Deploy](#deploy) · [Contributing](#contributing)

</div>

---

CodeSentry's primary discovery route is **GitHub commit search**: it searches public commit messages for credential-related phrases, inspects the matching commit patches, and stores potential exposures with scan coverage and provenance. It helps maintainers notice accidental public commits and review them responsibly.

> [!IMPORTANT]
> A finding is a heuristic candidate. It is not proof that a credential is real, active, exploitable, or owned by the repository owner. GitHub indexing, selected search pages, patch availability, rate limits, and time bounds can leave commits uninspected. Public scanning never tests a discovered credential.

## Live platform

**[codesentryproject.vercel.app](https://codesentryproject.vercel.app)**

| Explore | What you get |
|---|---|
| [**Overview**](https://codesentryproject.vercel.app/#overview) | Coarsened totals and the latest scan summary. |
| [**Activity**](https://codesentryproject.vercel.app/#activity) | Seven-day candidate activity with a table view and CSV download. |
| [**Pipeline**](https://codesentryproject.vercel.app/#how) | The path from commit to notice, stage by stage. |
| [**Pattern lab**](https://codesentryproject.vercel.app/#lab) | Simplified pattern-matching and placeholder rules. Never paste real secrets. |
| [**Protect**](https://codesentryproject.vercel.app/#protect) | A checklist for protecting your repository. |
| [**Public API**](https://codesentryproject.vercel.app/#api) | Read-only aggregate routes under `/api/v1/public`. |
| [**Owner portal**](https://codesentryproject.vercel.app/#owner-portal) | GitHub sign-in to review findings in your own personal repositories. |

> [!TIP]
> **Leaked a key?** Revoke it first, issue a new one, check provider logs, then clean the Git history. [Full steps](https://codesentryproject.vercel.app/#respond).

## Quick start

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
python main.py serve
```

Then open **http://127.0.0.1:8766**. On macOS or Linux, use `python3.13 -m venv .venv`, `source .venv/bin/activate`, and `cp .env.example .env`.

<details>
<summary><b>Secrets and GitHub Actions setup</b></summary>
<br>

Never commit `.env`. Put only local development values there. `main.py` loads simple `.env` entries without overriding values already set in the process environment. A deployed service should inject secrets from its platform secret manager; do not bake secrets into the image.

For GitHub Actions, create repository or environment secrets using the exact `CODESENTRY_GITHUB_*` names below, then map them into the job environment. The multi-token value is comma-separated. CodeSentry also accepts the older `GITHUB_*` token and OAuth names as compatibility fallbacks, but new setups should use the `CODESENTRY_` names.

For a workflow job that runs the scanner, map the secret explicitly:

```yaml
env:
  CODESENTRY_GITHUB_TOKENS: ${{ secrets.CODESENTRY_GITHUB_TOKENS }}
```

</details>

## What CodeSentry does

| Area | Current behavior |
|---|---|
| Discovery | Searches GitHub commit messages using a versioned set of phrases and a UTC time window. |
| Patch inspection | Fetches matching commit details and examines the returned added and removed patch regions. |
| Candidate detection | Combines provider-shaped patterns, assignment/context signals, and generic secret checks. |
| Precision and local review | Filters common non-secret references, then applies deterministic local rules for templates, masks, sequences, repeated text, and dummy markers. |
| Review outcomes | Records `PASS`, `FAIL`, `UNSURE`, or an operational review error; `UNSURE` is left for people. |
| Persistence | Local development defaults to SQLite. The current GitHub Actions workflow writes directly to Neon/PostgreSQL; an optional durable SQLite worker can publish completed or partial runs in retryable batches. |
| Reporting | Shows run summaries and coverage; exports can be configured and should be treated as private. |
| Disclosure | Resolves published security contacts, checks provenance and policy, deduplicates notices, and records SMTP outcomes. The current Actions workflow enables email and automatic delivery; a current local-review `PASS` and every eligibility gate are still required. A deployment can require human approval. |
| Owner portal | Provides authenticated repository and finding views plus separately confirmed owner-authorized provider checks. |
| Public dashboard | Live at [codesentryproject.vercel.app](https://codesentryproject.vercel.app). FastAPI serves coarse aggregate counts and the current frontend. |

The project also contains a **separate recent-repository discovery mode** (`scripts/scan_recent.py`). It is not the primary commit-message search and does not silently replace it.

## Architecture at a glance

The hosted system has two runtimes: GitHub Actions runs the long scan and its post-scan work; Vercel serves the dashboard and API. Both use Neon in the current hosted configuration. Local development defaults to SQLite. An optional SQLite-to-Neon worker mode is also supported when its SQLite file is on durable storage.

<p align="center">
  <img src="docs/images/codesentry-architecture.svg" alt="CodeSentry architecture: run control, commit search and patch inspection, candidate refinement, storage modes, and dashboard, owner, and disclosure paths" width="100%">
</p>

| Runtime | Scan and review storage | Shared dashboard storage | Notes |
|---|---|---|---|
| Local development | SQLite | SQLite, unless PostgreSQL is configured | `python main.py scan` and `python main.py serve` can share the local database. |
| Current GitHub Actions workflow | Neon PostgreSQL, direct writes | Neon PostgreSQL | The hosted job sets `CODESENTRY_SCAN_STORAGE_MODE=postgres` and uses a PostgreSQL advisory lock. |
| Optional persistent worker | Durable SQLite | Neon PostgreSQL | `CODESENTRY_SCAN_STORAGE_MODE=sqlite` batches and retries publication. The SQLite file must be on durable worker storage. |
| Vercel web/API | Reads PostgreSQL | Neon PostgreSQL | Vercel Functions do not hold scan state on their temporary filesystem. |

The direct PostgreSQL path is the one configured in `.github/workflows/codesentry-scan.yml` today. The SQLite hybrid path remains available for a persistent worker deployment; it is not the current GitHub-hosted Actions path.

## How it works

```mermaid
flowchart LR
    A[Search public commit messages] --> B[Fetch returned patches]
    B --> C[Extract credential-shaped candidates]
    C --> D[Precision filters]
    D --> E[Local review<br/>PASS · FAIL · UNSURE · ERROR]
    E --> F[(Configured store<br/>SQLite locally · Neon hosted)]
    F --> G[Public API<br/>coarsened aggregates]
    F --> H[Owner portal<br/>authenticated · masked]
    E --> I[Disclosure gate<br/>current PASS + provenance + policy]
    I --> J[Published security contact → SMTP]
```

### Review outcomes

Candidate extraction and candidate review are distinct stages. Provider-format matches and high-signal generic assignments produce candidates from patch content; local review then looks for concrete placeholder evidence and credential-like structure.

| Outcome | Meaning | Disclosure consequence |
|---|---|---|
| `PASS` | Current deterministic rules found enough credential-like evidence to retain the candidate. | Does not prove validity. Automatic delivery also requires current review, valid provenance, an approved contact route, and all repository policy checks. A deployment can require human approval. |
| `FAIL` | Evidence identifies a template, mask, known dummy marker, repeated filler, sequence, or comparable non-credential pattern. | Not eligible for automatic disclosure. |
| `UNSURE` | Rules cannot safely decide. | Keep for human review; do not treat as an automatic-send pass. |
| `ERROR` | Review could not finish or persist a decision. | Operational failure; never treat as a pass. |

The current local rules inspect template/mask markers, repetition, sequences and keyboard patterns, dummy words, and suspicious dummy text joined to a realistic-looking token edge. The precision gate also excludes common source references such as environment-variable lookups and URLs, empty values, AWS access-key identifiers without their secret key, and Google API keys in clearly identified Firebase web configuration. A short common word or character run inside an otherwise opaque value is not enough by itself to reject a candidate. Rules are deterministic and offline; historical AI-review documents describe earlier experiments, not a live model call on each scan. Synthetic corpora are useful regression fixtures but are not proof of real-world accuracy.

<p align="center">
  <img src="docs/images/finding-refinery.svg" alt="Four-stage finding refinery: patch signal, precision filters, versioned local review, and a separate disclosure eligibility gate" width="100%">
</p>

Automatic disclosure uses the current local-review rules version. Old `PASS` records do not carry forward when the rules change, and an already queued automatic draft must still pass the current-version gate before it can be sent. `FAIL`, `UNSURE`, and review errors are not automatic-send approvals. A provider-shaped value is never tested during public scanning.

<details>
<summary><b>Full architecture and component map</b></summary>
<br>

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

    subgraph Data[Configured scan store]
        Local[(Local SQLite<br/>default for development)]
        Neon[(Neon PostgreSQL<br/>current hosted Actions path)]
        WorkerDB[(Optional durable worker SQLite)]
        Publisher[Retryable batch publisher]
        Review -->|local default| Local
        Plan -->|local default| Local
        Review -->|hosted direct mode| Neon
        Plan -->|hosted direct mode| Neon
        Review -->|optional hybrid mode| WorkerDB
        Plan -->|optional hybrid mode| WorkerDB
        WorkerDB --> Publisher -->|finished or partial runs| Neon
    end

    subgraph Web[Vercel FastAPI web application]
        PublicAPI[Public aggregate API<br/>coarsened counts]
        PublicUI[Public dashboard]
        OAuth[GitHub OAuth session]
        OwnerAPI[Owner API<br/>identity and repository authorization]
        OwnerUI[Owner portal]
        Neon --> PublicAPI --> PublicUI
        OAuth --> OwnerAPI --> OwnerUI
        Neon --> OwnerAPI
    end

    subgraph Notice[Optional responsible disclosure]
        Contacts[SECURITY.md / security.txt<br/>plus permitted public profile fallback]
        Gate[Current PASS · provenance<br/>contact · policy · dedupe · cooldown]
        Human[Human approval when configured]
        SMTP[SMTP submission]
        Local --> Gate
        Neon --> Gate
        Contacts --> Gate
        Gate -->|if approval is configured| Human --> SMTP
        Gate -->|otherwise, when eligible| SMTP
        SMTP --> Local
        SMTP --> Neon
    end
```

The local scheduler is a **persistent process**, not a long-running Vercel Function. `python main.py schedule` runs one scan cycle, completes enabled post-scan work, waits, and starts another cycle. Its default local database is SQLite. The hosted scheduler is the GitHub Actions workflow: it runs one bounded scan, persists scan and disclosure work to Neon PostgreSQL, waits 30 minutes after the cycle, and dispatches the next job only when a run ID was persisted. A concurrency group prevents overlapping workflow chains. Vercel serves the web/API and reads the same Neon database; it does not run the long scanner. If you deploy the optional SQLite hybrid worker, mount durable storage at `CODESENTRY_SCAN_DB_PATH`; the worker hydrates state from Neon and publishes finished or partial results in retryable batches.

#### Component map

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

</details>

<details>
<summary><b>Scan pipeline and worker defaults</b></summary>
<br>

```mermaid
sequenceDiagram
    autonumber
    participant S as main.py / scheduler
    participant R as Commit-search runner
    participant W as Shared workers
    participant G as GitHub API
    participant D as Detector and local reviewer
    participant DB as Configured scan store
    participant N as Neon PostgreSQL
    participant B as Optional hybrid publisher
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
    S->>P: Run enabled post-scan and email stages on the configured store
    P->>DB: Record drafts and delivery outcomes
    opt CODESENTRY_SCAN_STORAGE_MODE=sqlite
        S->>B: Publish scan and delivery history
        B->>N: Batch upsert finished run and disclosures
    end
```

#### Worker and search defaults

| Setting | Current default / behavior |
|---|---|
| Workers | 16 concurrent tasks. This is not the number of GitHub accounts. |
| Search pages | Pages 1–10. |
| Results per page | 100, giving a maximum configured 1,000 indexed results per keyword/time slice. |
| One-shot lookback | 9 hours (`CODESENTRY_SCAN_HOURS`). |
| Initial time-slice size | 540 minutes (`CODESENTRY_SCAN_SLICE_MINUTES`). |
| One-shot wall-clock cap | 7,200 seconds / 2 hours (`CODESENTRY_SCAN_MAX_SECONDS`). |
| Unique commit cap | Disabled by default (`CODESENTRY_SCAN_MAX_COMMITS=0`). |
| Hosted scan cap | 10,800 seconds / 3 hours per GitHub Actions scan job. |
| Schedule delay | 1,800 seconds / 30 minutes after scan and post-scan work finish. |
| Window overlap | 15 minutes, with a 4-hour maximum lookback cap. |
| Rate limits | Headers and account state are tracked; rotation does not bypass search-resource or secondary limits. |

Results can change between runs because GitHub search indexing and API response conditions change. A `PARTIAL` run can still contain useful findings; it means the recorded work did not establish complete coverage for its configured scope. `FINISHED_WITHIN_CONFIGURED_BOUNDS` means the configured work ended, not that every matching commit was inspected.

</details>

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

The scheduler starts immediately, runs scanning and enabled post-scan work, waits 30 minutes, then begins another dynamically windowed scan. Keep exactly one process running under a supervisor. Do not start copies on a repeating timer. Use `--max-cycles N` for a finite controlled run. For hosted scans, use the GitHub Actions workflow documented below. It waits 30 minutes and queues the next one-shot job when the current cycle has persisted a scan run, even if a later scan-summary or post-scan stage fails. A failure before the run is persisted stops the chain so configuration or database outages do not create an endless retry loop.

<details>
<summary><b>Other commands</b></summary>
<br>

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

</details>

<details>
<summary><b>Read scan results</b></summary>
<br>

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

</details>

<details>
<summary><b>Local web app</b></summary>
<br>

```powershell
python main.py serve
```

Open:

- Public dashboard: `http://127.0.0.1:8766/`
- Owner dashboard: `http://127.0.0.1:8766/owner`
- API health: `http://127.0.0.1:8766/api/v1/public/health`

The public dashboard reads allowlisted aggregate endpoints. Counts are coarsened to groups of ten and small trend groups are hidden. It does not expose repository names, finding coordinates, recipients, or credential values. Its latest scan panel is an aggregate summary.

The owner portal uses GitHub OAuth and owner-scoped APIs for personal repositories that CodeSentry has indexed. It shows masked findings, account activity, and access state. Its filters operate on the findings currently loaded. Each provider check requires a separate owner action and confirmation. Result email is another opt-in action and contains only safe status and finding-link information. Provider checks also require a configured `CODESENTRY_FINGERPRINT_KEY`; when that key or the required provenance is missing, the check fails closed. Reviews created before the key was configured have no saved fingerprint and remain unavailable for checking; configuring the key does not backfill them. New reviews store a keyed fingerprint for later source re-fetch verification.

</details>

## Configuration

Start from `.env.example`.

<details>
<summary><b>All environment variables</b></summary>
<br>

| Variable | Purpose |
|---|---|
| `CODESENTRY_GITHUB_TOKEN` | One GitHub API token. |
| `CODESENTRY_GITHUB_TOKENS` | Comma-separated tokens for account rotation. Use only accounts and tokens you control. |
| `CODESENTRY_GITHUB_USERNAMES` | Optional names associated with configured accounts for reporting. |
| `DATABASE_URL` | Optional pooled PostgreSQL URL for shared runtime storage. When absent, local SQLite is used. |
| `DATABASE_URL_UNPOOLED` | Direct PostgreSQL URL used for migration and session-level advisory locks. Keep private. |
| `CODESENTRY_DB_POOL_SIZE` | Maximum pooled PostgreSQL connections per process; default `8`. |
| `CODESENTRY_DB_PATH` | Local SQLite path; defaults to `data/CodeSentry.db`. Ignored when a PostgreSQL URL is configured. |
| `CODESENTRY_SCAN_STORAGE_MODE` | `sqlite` (default) keeps scanner writes local and publishes to Neon when configured; `postgres` is the direct-write compatibility mode. |
| `CODESENTRY_SCAN_DB_PATH` | SQLite scan cache used by `main.py scan`, `main.py schedule`, and the PowerShell wrapper. Hybrid SQLite/Neon mode defaults to `data/CodeSentry-worker.db` so legacy local run IDs do not collide with Neon history. Mount a durable worker volume here in cloud. |
| `CODESENTRY_SCAN_HOURS` | One-shot scan lookback; default `9`. |
| `CODESENTRY_SCAN_SLICE_MINUTES` | Maximum initial time-slice size; default `540`. |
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
| `CODESENTRY_GITHUB_CLIENT_ID` / `CODESENTRY_GITHUB_CLIENT_SECRET` | GitHub OAuth application credentials for owner sign-in. Configure matching local callback URLs. |
| `CODESENTRY_V8_BASE_URL` | Public base URL used for OAuth callbacks and owner links; keep the local default for local development. |
| `CODESENTRY_V8_HOST` / `CODESENTRY_V8_PORT` | Optional server bind settings. `PORT` takes precedence when supplied by a host. |
| `CODESENTRY_DISCLOSURE_EMAIL_ENABLED` | Enables SMTP delivery plumbing; default `true`. |
| `CODESENTRY_DISCLOSURE_AUTO_SEND_ENABLED` | Enables automatic disclosure mode; default `true`. |
| `CODESENTRY_DISCLOSURE_HUMAN_APPROVAL_REQUIRED` | Requires a human to approve each draft; default `false`. Automatic sends are restricted to current local-review `PASS` findings. |
| `CODESENTRY_SMTP_*` | SMTP host, port, credentials, sender, and display name. |
| `CODESENTRY_OWNER_PORTAL_URL` | Optional HTTPS owner-portal URL; defaults to `https://codesentryproject.vercel.app/owner`. |

</details>

GitHub token rotation can distribute requests among configured tokens. It does not multiply every GitHub limit and cannot bypass secondary or search-resource limits. More workers can increase contention rather than throughput; 16 is the current default based on a limited local comparison, not a universal optimum.

## Owner workflow and provider checks

The owner UI is for a person signed in through GitHub. A repository must be in CodeSentry's scanned repository data, and the repository owner namespace must match the signed-in GitHub identity before the personal repository can be authorized. Organization ownership is not supported by the current personal-account proof.

Provider checks are opt-in and run one finding at a time. Each request needs explicit confirmation that the person is authorized to test that credential and consent to the specific provider request. The backend re-fetches the public source patch, validates finding coordinates and a keyed HMAC fingerprint, then uses a fixed allowlisted HTTPS GET endpoint with redirects disabled. Raw material is transient in memory for that request; it is not returned to the browser, persisted, logged, exported, or emailed. An inconclusive provider response is not proof either way.

For an unknown provider, the UI may offer a fixed list. Only providers with an approved adapter are enabled. A wrong provider choice can be inconclusive. Arbitrary URLs, methods, payloads, and user-provided cURL commands are not accepted.

Current fixed adapters cover Anthropic, Cloudflare user tokens, DeepSeek, Google, GitHub, Groq, Hugging Face, Mistral, OpenAI, OpenRouter, Replicate, Stripe, and Together AI. AWS, Azure OpenAI, Cohere, Perplexity, Slack, Supabase, and xAI are listed as unavailable until a safe provider-specific check is implemented and reviewed. A generic secret may not have a suitable adapter at all.

<details>
<summary><b>Owner flow diagram</b></summary>
<br>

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

</details>

<details>
<summary><b>API surfaces</b></summary>
<br>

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

</details>

## Deploy

The repository includes a Vercel FastAPI entrypoint and a manually started
GitHub Actions scan chain. Vercel serves the dashboard/API and reads Neon;
GitHub Actions runs the long scan and post-scan work against Neon. Add
the required secrets to both platforms as described in
[`docs/DEPLOYMENT_VERCEL_ACTIONS.md`](docs/DEPLOYMENT_VERCEL_ACTIONS.md). Start
the Actions chain once from the Actions tab. Once a scan run has been persisted,
it dispatches another run 30 minutes after the cycle, including when a later
summary or post-scan stage fails. A failure before run creation does not chain.
The hosted platform is at
[codesentryproject.vercel.app](https://codesentryproject.vercel.app). For your own deployment, configure
the Vercel project/domain, platform environment variables and GitHub OAuth
callback URL, then complete a staging run.

For your own deployment, the web app and scan workflow both need platform configuration and a staging verification. The current GitHub Actions job uses the `postgres` scan-storage mode, so scan, review, and delivery records are written to Neon during the run. The Vercel web/API process reads that shared PostgreSQL database. The workflow runner is disposable, but it does not depend on a local SQLite file for scan state. Vercel Functions must not hold the scanner SQLite file: their writable filesystem is temporary and isolated per instance. PostgreSQL migrations are fail-closed: a database with unknown application tables is not adopted automatically.

The alternative `sqlite` scan-storage mode is intended for a persistent worker with durable disk. In that mode, the worker scans and completes local post-scan work in SQLite, then publishes finished or partial run data to Neon in retryable batches. Do not enable that mode on an ephemeral runner unless you also provide durable SQLite storage and preserve the worker's hydration/publication lifecycle.

<details>
<summary><b>Move local scan history to Neon</b></summary>
<br>

The migration copies the current local SQLite tables and rows, preserves IDs and scan provenance, and leaves the source file untouched. First take a Neon backup/snapshot and verify that the connection variables in the ignored local `.env` point to the intended project. The command refuses a populated target unless `--resume` is explicitly supplied.

```powershell
$env:CODESENTRY_MIGRATION_CONFIRM = 'CODESENTRY_NEON'
& .\.venv\Scripts\python.exe scripts\migrate_sqlite_to_postgres.py
& .\.venv\Scripts\python.exe scripts\migrate_sqlite_to_postgres.py --apply
Remove-Item Env:CODESENTRY_MIGRATION_CONFIRM
```

The first command is a read-only source preflight. The second initializes an empty target if needed, copies tables in foreign-key order in resumable batches, restores generated-ID sequences, and checks every final table count. It does not print database URLs or row contents. If an interrupted copy must be resumed against that exact target, rerun with `--apply --resume`; do not use resume to merge unrelated databases.

</details>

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
- `python main.py schedule` is a local Python process. Hosted scans use the manually started GitHub Actions chain described above.
- The hosted dashboard is live at https://codesentryproject.vercel.app. A self-hosted deployment needs its own platform secrets, domain/OAuth setup, and verification.

Read [scan efficiency](docs/SCAN_EFFICIENCY.md), [remote scheduling](docs/REMOTE_SCHEDULING.md), [responsible disclosure](docs/RESPONSIBLE_DISCLOSURE.md), and the [architecture deep dive](docs/ARCHITECTURE_DEEP_DIVE.md) for more detail.

## Project layout

<details>
<summary><b>Repository tree</b></summary>
<br>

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
│   └── images/          # README architecture and finding-refinery diagrams
├── scripts/             # Supported CLIs and engineering tools
├── tests/               # Mocked tests and synthetic fixtures
├── main.py              # scan, schedule, serve, health, and config commands
├── scan-complete.ps1    # Interactive Windows scan wrapper
├── Dockerfile           # Non-root Python worker / service image
├── requirements.txt
└── .env.example
```

</details>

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

---

<div align="center">

**CodeSentry** · [Live platform](https://codesentryproject.vercel.app) · [GitHub](https://github.com/yeabsiragebre/CodeSentry)

If this project helps you, give it a star.

</div>
