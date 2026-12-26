# Documentation map

## Current operating guides

- [Windows Task Scheduler](TASK_SCHEDULER.md) — one-shot launcher and 150-minute recurring trigger.
- [Remote scheduling](REMOTE_SCHEDULING.md) — persistent worker architecture for a future Vercel web application.
- [AI review audit](AI_REVIEW_AUDIT.md) — historical AI outcome counts and current value-safe review policy.
- [Scan efficiency](SCAN_EFFICIENCY.md) — recorded run comparisons and worker-count evidence.
- [Architecture deep dive](ARCHITECTURE_DEEP_DIVE.md) — source-level flow, function contracts, AI review, storage, disclosure, efficiency, and cloud architecture.
- [Project status and baseline](PROJECT_STATUS_AND_BASELINE.md) — measured worker history and AI-review totals.
- [Responsible disclosure](RESPONSIBLE_DISCLOSURE.md) — recipient policy and notice workflow.
- [Scheduling](SCHEDULING.md) — completion-driven scan cadence and operations.
- [Extended providers](EXTENDED_PROVIDERS.md) — detection/provider format notes.
- [Project master plan](project-master-plan.md) — roadmap; implementation status must be checked against current code.
- [0.1.0 verification report](0.1.0_VERIFICATION_REPORT.md) — treat as a dated report, not a live status page.
- [0.1.0 kickoff](0.1.0_KICKOFF.md) — staged scope, safety boundaries, and implementation gates for the separate web application.

## Historical implementation records

The 0.0.0–0.0.3 and phase-zero documents record earlier design, pilot, or implementation work. Their test counts, completion statements, and commands may be stale. Confirm claims against current source and rerun the stated checks before relying on them.

## Current product entry points

The root [README](../README.md) is the canonical setup and usage guide. The primary public-discovery scan searches **commit messages** and then inspects returned patches. Recent-repository discovery is a distinct optional workflow. Agent and contributor instructions live in [AGENTS.md](../AGENTS.md).

For an offline run through the real commit-search runner with synthetic HTTP and
in-memory SQLite, see the [deterministic replay guide](SCAN_EFFICIENCY.md#deterministic-production-path-replay).
# Documentation index

- [Project status and baseline report](PROJECT_STATUS_AND_BASELINE.md) — matched worker comparison, AI-review history, current limits, and next milestones.
- [Architecture deep dive](ARCHITECTURE_DEEP_DIVE.md) — current scan, detection, AI, persistence, disclosure, and deployment behavior.
- [Scan efficiency](SCAN_EFFICIENCY.md) — read-only benchmark commands and worker-comparison guidance.
- [AI review audit](AI_REVIEW_AUDIT.md) — Groq request boundary, historical outcomes, and safe finding audit.
- [Remote scheduling](REMOTE_SCHEDULING.md) — worker/database architecture for moving scans off a workstation.
- [Task Scheduler](TASK_SCHEDULER.md) — local Windows scheduled-run setup.
- [Responsible disclosure](RESPONSIBLE_DISCLOSURE.md) — contact policy, human review, and controlled SMTP workflow.
