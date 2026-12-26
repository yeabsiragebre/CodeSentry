# Remote CodeSentry scans and Vercel

## Worker commands

`python main.py scan` runs one scan and its configured post-scan stages, then
exits. `python main.py schedule` runs one sequential, completion-driven loop:
start a scan, finish post-scan work, wait 30 minutes, and start the next scan.
It does not need a fixed three-hour cron. The scheduler command is a long-lived
worker process and must be supervised by its host. Use one instance only.

The completion-driven defaults are 16 scan workers, a 3-hour scanner timeout,
100 results per page over pages 1–10, a 15-minute overlap, a 4-hour maximum
lookback cap, and a 30-minute delay after the scan and post-scan stages finish.
The first scan uses the cap. Later scans start from the previous persisted
window end minus the overlap and end at the new planned time. A quicker scan
therefore produces a smaller next search window. If downtime or post-scan work
pushes the next window beyond the cap, the run records and prints a coverage
gap. Settings use the `CODESENTRY_SCAN_*` and `CODESENTRY_SCHEDULE_*` variables
documented in `.env.example`.

The scan timeout applies to scanner work. The host must allow additional time
for local review, disclosure/report work, and shutdown. A partial run remains
partial; exiting the scan process does not prove complete GitHub coverage.
Partial tasks stay in SQLite for audit. A new scheduled window does not mean
all failed detail requests from the previous window were repaired.

SQLite file locks prevent overlap only when processes share a filesystem. When
`DATABASE_URL` is configured, CodeSentry uses PostgreSQL advisory locks for the
scanner and scheduler so separate hosts coordinate against the same database.
Run exactly one scheduler under a supervisor as the normal operating shape;
the advisory locks provide a second guard against accidental duplicates.

## Storage and deployment boundary

SQLite remains the local default. Set the pooled Neon `DATABASE_URL` for
runtime web and worker processes; use `DATABASE_URL_UNPOOLED` for the one-time
data migration and PostgreSQL advisory locks. `scripts/migrate_sqlite_to_postgres.py`
copies the current schema-v19 SQLite database into an empty Neon database in
foreign-key order and verifies row counts. The migration is resumable, refuses
to merge into an already populated target by default, and does not modify its
SQLite source. A container's writable filesystem is not durable storage, and a
local SQLite file cannot be safely shared between a Vercel web deployment and a
separate scan worker. The Docker image is a repeatable runtime package, not
proof of a production cloud scan service. Cloud platforms should inject GitHub,
SMTP, and database credentials through their secret manager. Do not bake
tokens into the image or `.env` file.

Vercel should host the web interface and small API/trigger requests, not the
multi-hour scanner loop. Its schedule or API layer can enqueue durable work,
but the worker should run on a persistent service capable of staying alive
between cycles. If the platform only provides finite jobs, a durable workflow
must launch the next job after the previous job and its post-scan stages finish,
then wait 30 minutes. A fixed cron schedule cannot express exact
completion-relative timing.

## Recommended production shape

1. Run the Python scanner in a persistent worker service, with one active
   scheduler instance. Supervise restarts and alert on process exits.
2. Configure managed PostgreSQL for both worker and web services, run the
   SQLite-to-Neon migration once if local history should be retained, and
   confirm both services use the same database project and schema version.
3. Keep the worker's GitHub/SMTP secrets in its secret manager. Keep the Vercel
   frontend limited to public, privacy-reviewed aggregate data.
4. Preserve run status, task-level coverage, coverage gaps, logs, and post-scan
   failures in the operations view. Do not present a `PARTIAL` run as complete.
5. Deploy Vercel only after its authentication and data access are connected to
   the managed database through a narrow, sanitized API.

## What exists now

The repository has the one-shot Python worker, the completion-driven scheduler
command, a Dockerfile, SQLite and PostgreSQL persistence, and a local 0.1.0 API
prototype. It does not provision a cloud worker or configure a process
supervisor. Those remain deployment steps. `python main.py schedule` is ready
to run under a suitable persistent host, but starting it on a terminal still
ties it to that machine and process.

The Docker image defaults to the one-shot `scan` command. A container service
can override that command to `schedule` after durable storage and supervision
are configured.

## Platform references

- [Vercel Schedules](https://vercel.com/docs/schedules)
- [Vercel Function duration](https://vercel.com/docs/functions/configuring-functions/duration)
- [Vercel background workers and durable job options](https://domains.vercel.com/kb/guide/background-workers-on-vercel)
- [Cloud Run Jobs](https://docs.cloud.google.com/run/docs/execute/jobs-on-schedule?hl=en)
- [Cloud Run task timeout](https://docs.cloud.google.com/run/docs/configuring/task-timeout)
