# Agent and contributor guidance

## Project purpose

CodeSentry's primary workflow searches public GitHub **commit messages** for credential-related phrases, inspects returned commit patches, detects potential credentials, and records findings and coverage in SQLite. Repository discovery (`scripts/scan_recent.py`) is a separate mode. Detection results are heuristic candidates, not proof that a credential is genuine or active.

## Directory map

- `app/detection/` — candidate extraction, filtering, evidence, and scoring.
- `app/github/` — REST client, rate control, budgets, and account rotation.
- `app/monitor/` — commit search, repository monitoring, and scheduling.
- `app/storage/` — SQLite schema, migrations, and persistence.
- `app/disclosure/` — published security-contact discovery and notices.
- `scripts/` — supported command-line entry points.
- `main.py` — one-shot scan worker and web server entry point.
- `Dockerfile` — runtime image for a scheduled container job or web process.
- `tests/` — synthetic fixtures and mocked service tests.
- `docs/` — current guides and historical implementation records.

## Setup and secrets

Use Python 3.13+, Git, and either Windows PowerShell 5.1 or PowerShell 7.

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Never print, commit, or paste `.env` values. If a token or SMTP secret is exposed, revoke it and replace it.

### Explicit owner-authorized provider checks

- Public scanning and automatic disclosure workflows must never test a discovered credential.
- The authenticated owner portal may offer a one-at-a-time provider check for a finding only after the signed-in GitHub identity matches the personal repository owner and the owner explicitly confirms both the provider request and that they own or are authorized to test that specific credential.
- Re-fetch the exact public commit at the recorded finding coordinates and require an HMAC fingerprint match before use. If provenance, fingerprint, owner identity, provider identity, or source patch cannot be confirmed, fail closed.
- Only fixed, allowlisted HTTPS GET endpoints with redirects disabled may be called. Do not run arbitrary cURL commands, user-provided URLs, request methods, or provider payloads. Keep a per-user attempt limit and audit the action without credential material.
- The raw value may exist only transiently in memory for the single authorized request. Never return it to the browser, store it, log it, export it, or include it in email. The owner may separately request a result email containing provider/status and a safe finding link only.
- Repository ownership alone does not prove ownership of a credential. The explicit credential-authority confirmation is required for every individual check; no batch or background checks are allowed.
- Provider checks are tests of provider response behavior, not definitive proof that a credential is exploitable or belongs to the repository owner. Report ambiguous outcomes as inconclusive.
- If provider detection is unknown, the owner portal may show a provider chooser. Offer only fixed provider names; enable an option only when its adapter and endpoint have been explicitly approved. Do not infer the provider, accept a URL/command, or send a credential to a provider that has no approved check. Explain that a wrong provider choice can be inconclusive.

## Source-of-truth commands

| Work | Command |
|---|---|
| One-shot Python scan worker | `python main.py scan` |
| Completion-driven scan scheduler | `python main.py schedule` |
| Start local web application | `python main.py serve` |
| Safe worker configuration | `python main.py config` |
| Primary commit-message scan | `.\scan-complete.ps1` |
| Direct commit-search scan options | `python scripts/scan_commits_v6.py --help` |
| Recent public repository mode | `python scripts/scan_recent.py --help` |
| Findings and disclosure CLI | `python scripts/CodeSentry.py --help` |
| Rate-limit snapshot | `python check_api_credits.py` |

`main.py` loads simple `.env` entries for local use without overriding environment variables. Cloud platforms should inject secrets through their secret manager. `python main.py scan` runs one scan. `python main.py schedule` is the completion-driven single-instance loop: it starts a scan immediately, waits 30 minutes after its scan and post-scan work finish, and starts the next dynamic window. Each scheduled scan defaults to 16 internal workers, pages 1–10 at 100 results per page, a 3-hour timeout, no unique-commit cap, a 15-minute overlap, and a 4-hour maximum window cap. A process supervisor must keep exactly one scheduler instance running. The scheduler and worker image exist, but shared PostgreSQL storage and a production cloud deployment do not. SQLite on an ephemeral container filesystem is not production persistence. Worker count means concurrent tasks, not GitHub accounts. Account rotation cannot bypass search-resource or secondary limits. Preserve rate-limit headers and report incomplete coverage clearly.

## Responsible disclosure rules

- Use contacts published in the affected repository's `SECURITY.md` or `security.txt`; if neither file publishes an email, fall back to the owner's public GitHub profile email when available.
- When a security-file contact exists, include the owner's public profile email as an additional recipient. Never use commit-author emails or addresses from unrelated repositories.
- Email and automatic policy delivery default to enabled by operator configuration. Automatic sends must remain gated by the reviewed eligibility, valid provenance, approved contact discovery, deduplication, cooldown, retry, and repository-suppression rules.
- Never include raw credential values in email, logs, reports, exports, or ordinary database fields.

## Quality checks

```powershell
ruff check .
ruff format --check .
python -m pytest tests/ -q
```

Prefer focused tests with mocked GitHub/SMTP clients. Do not run public scans or provider verification as tests. Do not claim a suite passed unless the command and final result were observed. Do not make broad formatting or cleanup changes unrelated to the task.

## Change discipline

- Keep commit-message search as the primary public-discovery route; do not silently replace it with repository search.
- Preserve existing detection behavior unless a demonstrated defect justifies a scoped change.
- Keep generated findings, databases, and exports private; never delete them as part of routine cleanup.
- Treat version reports and old planning documents as historical unless current source and reproducible checks confirm their claims.
- Do not claim production readiness based on compilation or a single live scan.
