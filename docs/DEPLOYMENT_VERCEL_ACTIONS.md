# Vercel web app and GitHub Actions scanner

This deployment shape keeps the web app and long-running scanner in separate
processes:

```text
Browser ──HTTPS──> Vercel FastAPI function ──pooled connection──> Neon
                                      GitHub OAuth and owner portal

GitHub Actions ──16-worker scan + disclosure work──> Neon
       └── waits 30 minutes after the cycle, then dispatches the next cycle
```

Vercel is for HTTP requests. The scanner is a separate GitHub Actions job with
a 3-hour scan bound and a 350-minute overall job timeout. The workflow uses
Neon as its database **while the scan runs**. GitHub-hosted runners are
disposable, so the workflow uses direct PostgreSQL mode instead of rebuilding
the full SQLite worker cache on every cycle. Neon latency can affect scan
throughput; compare the first cloud run's request timing with local SQLite
before deciding whether to move the worker to a persistent-volume host.

## 1. Merge this branch before configuring production

The workflow can be started with `workflow_dispatch` after this change is
merged into the repository's default branch (`main`). The workflow requests
`actions: write` only so its GitHub token can dispatch its next run. It does not
push source changes or alter repository settings.

## 2. Prepare the Neon database

Use one Neon project and database for the Vercel app and Actions worker. Store
both Neon connection strings as secrets:

- `CODESENTRY_DATABASE_URL`: pooled connection string for application queries.
- `CODESENTRY_DATABASE_URL_UNPOOLED`: direct connection string for the worker's
  PostgreSQL advisory lock and migration utilities.

Keep SSL enabled in both strings. The application applies its supported schema
migrations on startup. If importing local SQLite history, first use the
documented migration command against an empty target and verify its row counts;
never point that one-time copy tool at an already populated production database.

## 3. Create the GitHub Actions environment and secrets

In GitHub, open **Settings → Environments → New environment** and create an
environment named exactly `production`. Add these environment secrets:

| Secret | Required | Purpose |
|---|---:|---|
| `CODESENTRY_GITHUB_TOKENS` | yes | Comma-separated PAT pool used by the scanner and owner API. |
| `CODESENTRY_DATABASE_URL` or `DATABASE_URL` | yes | Neon pooled URL. The workflow accepts either secret name. |
| `CODESENTRY_DATABASE_URL_UNPOOLED` or `DATABASE_URL_UNPOOLED` | yes | Neon direct URL for PostgreSQL lock coordination. The workflow accepts either secret name. |
| `CODESENTRY_FINGERPRINT_KEY` | yes | Stable private key shared with Vercel. Use at least 32 characters. |
| `CODESENTRY_SMTP_HOST` | yes | SMTP server host. |
| `CODESENTRY_SMTP_USERNAME` | yes | SMTP login. |
| `CODESENTRY_SMTP_PASSWORD` | yes | SMTP app password or provider credential. |
| `CODESENTRY_SMTP_FROM` | yes | Sender address accepted by the SMTP account. |
| `CODESENTRY_DISCLOSURE_CONTACT_EMAIL` | yes | Monitored project reply-to address used by disclosure delivery. |
| `CODESENTRY_SMTP_PORT` | no | Defaults to `587` when blank. |

Add these optional **environment variables** (not secrets) to the same
`production` environment:

- `CODESENTRY_OWNER_PORTAL_URL`: production HTTPS owner route. Set it to
  `https://codesentryproject.vercel.app/owner`; this is the private dashboard
  route and is separate from the public landing page.
- `CODESENTRY_SMTP_FROM_NAME`: sender display name; defaults to `CodeSentry`.

The workflow enables disclosure email and automatic delivery. The application
still applies its finding eligibility, provenance, contact, suppression,
deduplication, cooldown, and retry rules. SMTP delivery is not proof that a
recipient accepted or read a message; inspect run output and delivery records.
If a scan fails after its database run is created, its run ID is already in the
workflow output; the configured 30-minute wait and next-cycle dispatch still
run. Failures before a persistent run is created stop the chain so a broken
secret or unavailable database does not cause an endless retry loop.

Do not add required reviewers to the `production` environment if the scan loop
must run unattended. Environment protection rules can pause every new job until
a reviewer approves it.

## 4. Configure Vercel

Import the repository as a Vercel project, use the repository root, and add the
following variables to **Production**. Add equivalent values to Preview only
if preview deployments should have working owner sign-in and database access.

| Vercel variable | Value |
|---|---|
| `CODESENTRY_DATABASE_URL` | Same Neon pooled URL as the Actions secret. (`DATABASE_URL` is also accepted by the app.) |
| `CODESENTRY_DATABASE_URL_UNPOOLED` | Same Neon direct URL; useful for supported maintenance operations. (`DATABASE_URL_UNPOOLED` is also accepted.) |
| `CODESENTRY_V8_BASE_URL` | Canonical public HTTPS origin, with no trailing slash. |
| `CODESENTRY_V8_JWT_SECRET` | Private random secret, at least 32 characters. |
| `CODESENTRY_GITHUB_CLIENT_ID` | GitHub OAuth App client ID. |
| `CODESENTRY_GITHUB_CLIENT_SECRET` | GitHub OAuth App client secret. |
| `CODESENTRY_GITHUB_TOKENS` | Same controlled token pool used by the worker. |
| `CODESENTRY_FINGERPRINT_KEY` | Exactly the same stable secret used in Actions. |
| `CODESENTRY_SMTP_HOST` | SMTP host for owner-result mail. |
| `CODESENTRY_SMTP_USERNAME` | SMTP account. |
| `CODESENTRY_SMTP_PASSWORD` | SMTP password/app password. |
| `CODESENTRY_SMTP_FROM` | Verified sender address. |
| `CODESENTRY_SMTP_PORT` | Optional; defaults to `587`. |
| `CODESENTRY_DB_POOL_SIZE` | Optional; start at `4` for serverless instances. |

The project includes `index.py`, `.python-version`, and `vercel.json`. Vercel
serves the FastAPI app from that entry point with a 60-second function cap.
That cap is for web requests and does not change the separate Actions scan
timeout.

In the GitHub OAuth App, set **Authorization callback URL** to:

```text
https://YOUR-PRODUCTION-DOMAIN/api/v1/auth/callback
```

Replace the host with the exact value configured in
`CODESENTRY_V8_BASE_URL`. OAuth compares this callback literally, so scheme,
host, and path must match. Keep the GitHub App's homepage URL pointed at the
same production origin.

## 5. Start and stop scans

After merging to `main`, open **Actions → CodeSentry scheduled scan → Run
workflow**. Leave `continue_scanning` enabled to create a completion-driven
loop. The first cycle begins immediately. Each later cycle is queued after the
previous scan and post-scan work finish, followed by a 30-minute wait. The
workflow runs one cycle per Actions job, so it does not keep a single runner
alive indefinitely.

Turn `continue_scanning` off for a one-cycle smoke run. To stop the loop, cancel
the active run. If it already queued the next run, cancel that queued run too.
The shared PostgreSQL advisory lock is a second guard against overlapping
workers.

The scan uses direct PostgreSQL mode, 16 workers, 100 results per page, pages 1–10, no unique-commit
cap, a 3-hour scan timeout, and a 15-minute overlap. Timeouts, rate limits, and
GitHub search coverage limits can still produce a `PARTIAL` run. Partial data
is retained and published to the shared database; the dashboard must display
its coverage state rather than label it complete.

## 6. First deployment checks

1. Deploy Vercel and open `/api/v1/health`; confirm it returns `status: ok`.
2. Open `/` and `/owner`; confirm static assets load and the public snapshot is
   populated from Neon.
3. Check `/api/v1/version` and confirm the expected schema version.
4. Start one Actions run with `continue_scanning` disabled. Confirm the run
   summary includes a persisted run ID and Neon contains that run, including if
   its coverage is partial.
5. Confirm post-scan review and disclosure worker summaries appear. Check the
   stored delivery-attempt state before concluding a message was delivered.
6. Test GitHub sign-in and confirm the OAuth callback returns to the owner
   portal.
7. Only then start the recurring loop.

Never print or paste secret values into job logs or issue comments. GitHub
Actions and Vercel use different secret stores; adding a secret to one does not
make it available to the other.
