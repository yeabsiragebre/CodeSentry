# 0.1.0 responsible disclosure and notification workflow

<img src="CodeSentry logo.png" alt="CodeSentry logo" width="120" align="right"/>

0.1.0 provides redacted drafts, repository-declared security-email discovery, bounded SMTP workers, delivery history and an aggregate operator email report. There are two paths: reviewed manual delivery, and a separately gated automatic policy worker. Current defaults enable email and automatic policy delivery, with per-draft human approval disabled. The automatic worker still sends only eligible current local-review `PASS` findings with valid provenance and an allowed contact. Contacts published in the affected repository's security files are preferred; if those files publish no email, the owner's public GitHub profile email is the fallback. When a security-file email exists, the profile email is added as another recipient. Commit-author emails and contacts from unrelated repositories are not used by this recipient flow.

## Qualification and redaction

Only findings that are HIGH (score at least 70), already reviewed as `likely_true_positive`, backed by positive evidence, tied to a completed public commit inspection, and have valid repository, commit, file and line provenance can be queued. Suppressed repositories and repositories with another unresolved active draft are excluded. Scores are heuristic suspicion, not probabilities or proof of credential validity.

Drafts include repository, commit, location, score, uncertainty and remediation guidance. They never include the value, fragments, code excerpts, private URLs or detector evidence. The configured `CODESENTRY_DISCLOSURE_CONTACT_EMAIL` is included as the project reply contact; it is not a recipient.

## Repository security-contact discovery

The contact command fetches only conventional security-policy paths using the shared GitHub client, request accounting and rate-limit handling:

- `SECURITY.md`
- `.github/SECURITY.md`
- `docs/SECURITY.md`
- `security.txt` and `.well-known/security.txt` in the repository

It extracts repository contacts only from a security-designated section or a `Contact: mailto:` field. The delivery worker can also read the repository owner's public email field from GitHub's user profile API. It uses that address as a fallback when no email is published in the affected repository's security files, or as an additional recipient when policy-file emails exist. Missing or private profile email fields are ignored. Commit-author, README, general repository contact emails, and non-email URLs are not used by the SMTP worker.

GitHub policy restricts using information collected from GitHub for spam, including unsolicited email, and says personal information should only be used for its authorized purpose. Keep delivery opt-in, bounded, and limited to responsible disclosure. The workflow uses a public profile email only for a security notice about the affected owner's repository; review GitHub's [Acceptable Use Policies](https://docs.github.com/en/site-policy/acceptable-use-policies/github-acceptable-use-policies) before deployment.

### Multi-repository security-contact discovery

Scan all public repositories owned by a user or organization for `SECURITY.md` / `security.txt` files and collect every explicitly published security-contact email:

```powershell
python scripts/CodeSentry.py --db data/CodeSentry.db disclosure discover-contacts yeabsiragebre
```

This reads every public repository returned by the owner's paginated GitHub repository list and checks only its security-policy files. Automatic notices use the affected repository's contact first; if none is published there, they can use a contact published by another public repository owned by the same user or organization. It does not read profile emails, commit-author emails, or general-purpose repository contact details. Results are displayed locally; addresses are not persisted. GitHub rate limits and per-file size limits apply. Use `--max-repos` only when you intentionally want to limit coverage.

## Operator workflow

From the project root:

```powershell
python scripts/CodeSentry.py --db data/CodeSentry.db disclosure queue
python scripts/CodeSentry.py --db data/CodeSentry.db disclosure list --status DRAFT
python scripts/CodeSentry.py --db data/CodeSentry.db disclosure show 1
python scripts/CodeSentry.py --db data/CodeSentry.db disclosure contacts 1
python scripts/CodeSentry.py --db data/CodeSentry.db disclosure review 1 --decision approve --reviewer operator --rationale "Reviewed the evidence and security reporting route." --channel SECURITY_POLICY
```

After SMTP settings are configured and delivery is enabled, the reviewed manual path can send one notice directly:

```powershell
python scripts/CodeSentry.py --db data/CodeSentry.db disclosure send 1 --recipient security@example.org --operator operator --confirm-send
```

Or run the bounded worker on already-approved drafts:

```powershell
python scripts/CodeSentry.py --db data/CodeSentry.db disclosure worker --operator operator --limit 10 --confirm-delivery
```

The reviewed worker processes approved `SECURITY_POLICY`, `SECURITY_TXT`, or `AUTHORIZED_SECURITY_CONTACT` drafts. It sends to all distinct contacts in the affected repository's security files, plus the owner's public GitHub profile email when those contacts exist. If the security files publish no email, it can use the public profile email as the fallback route. It processes at most 10 drafts per invocation, applies a seven-day per-repository successful-notice cooldown, and permits at most three attempts per draft.

### Automatic security-contact delivery

The automatic policy worker qualifies new findings, creates a redacted draft, and prefers distinct addresses found in the affected repository's `SECURITY.md`/`security.txt` files, adding the owner's public GitHub profile email when available. If neither security file publishes an email, it uses the public profile email as a fallback. It records policy approval and requires both delivery switches below. A finding is not sent when no contact can be found, the repository is suppressed, a duplicate draft exists, or request/delivery limits block it. The automatic worker never tests a discovered credential. Separately, a signed-in owner can request a one-at-a-time check for a specific finding after confirming they own or are authorized to test that credential and consenting to that provider request. The server re-fetches the exact source and requires a matching private HMAC fingerprint before sending it to an approved read-only endpoint. Any optional result email requires another explicit action and goes only to that owner's verified account email; it excludes the credential value.

The defaults enable the worker when the settings and SMTP configuration are present. Verify SMTP authentication separately with an address you control before relying on delivery. For Gmail, use `smtp.gmail.com`, port `587` with STARTTLS, the Gmail address for `CODESENTRY_SMTP_USERNAME` and `CODESENTRY_SMTP_FROM`, and a Google App Password in `CODESENTRY_SMTP_PASSWORD` (never your normal account password).

```dotenv
CODESENTRY_DISCLOSURE_EMAIL_ENABLED=true
CODESENTRY_DISCLOSURE_AUTO_SEND_ENABLED=true
```

Process up to 1,000 findings from one scan run with:

```powershell
python scripts/CodeSentry.py --db data/CodeSentry.db disclosure auto-worker --limit 1000 --run-id <run_id>
```

`scan-complete.ps1` invokes this worker after the configured page scope finishes without an operational stop when both switches are enabled. It processes up to 1,000 findings from the current run. The worker does not block scanning results: delivery failures are reported after the scan data is saved. If scans run through another entry point, schedule this command separately. Delivery attempts retain the per-draft retry limit, seven-day repository cooldown, suppression, and kill switches. Repositories with a successful notice in the cooldown period are skipped to prevent duplicate contact.

The automatic policy's approval is recorded as `CodeSentry-auto-policy-v1`, with its rationale in the audit table. It is not represented as a human review. The email states that the finding is automated and unverified.

SMTP acceptance is recorded per recipient as `SUBMITTED`; this does not prove inbox delivery or that a person read the notice. Delivery history now records each recipient address, its source (`SECURITY.md`, `security.txt`, or the owner's public GitHub profile), outcome, attempt count, and sanitized failure category. These addresses are personal data in the local database. Earlier attempts predate this recipient-level history and cannot be backfilled. If the process stops during an attempt, inspect `history` and use `recover-pending` before retrying. A network failure after SMTP acceptance but before the database update can result in a duplicate on a later retry; SMTP cannot guarantee exactly-once delivery.

## Mail configuration

Set these values only in ignored local `.env` or the process environment:

- `CODESENTRY_DISCLOSURE_EMAIL_ENABLED=true` enables security notices. Default is `true`.
- `CODESENTRY_DISCLOSURE_AUTO_SEND_ENABLED=true` enables automatic policy-based delivery. Default is `true`; it also requires `CODESENTRY_DISCLOSURE_EMAIL_ENABLED=true`.
- `CODESENTRY_DISCLOSURE_HUMAN_APPROVAL_REQUIRED=false` allows the policy worker to send eligible current local-review `PASS` findings without per-draft operator approval. Default is `false`.
- `CODESENTRY_OPERATOR_REPORT_EMAIL` is the project operator address; this project uses the address supplied by its operator.
- `CODESENTRY_OPERATOR_REPORT_EMAIL_ENABLED=true` enables the aggregate digest. Default is `false`.
- `CODESENTRY_SMTP_HOST`, `CODESENTRY_SMTP_PORT`, `CODESENTRY_SMTP_USERNAME`, `CODESENTRY_SMTP_PASSWORD`, and `CODESENTRY_SMTP_FROM` configure authenticated SMTP. `CODESENTRY_SMTP_FROM_NAME` sets the sender display name (defaults to `CodeSentry`). Port 587 uses STARTTLS; port 465 uses TLS from connection start. The From address must match the SMTP account.
- `CODESENTRY_DISCLOSURE_CONTACT_EMAIL` is the reply address shown in notices.

To send an operator digest, explicitly run:

```powershell
python scripts/CodeSentry.py --db data/CodeSentry.db disclosure report-email
```

The digest includes aggregate run, repository, finding, draft and delivery counts only. It excludes repository names, finding locations, recipient addresses and credential data. `scan-complete.ps1` sends it after a successful complete scan when `CODESENTRY_OPERATOR_REPORT_EMAIL_ENABLED=true`; it is not sent by the scheduler or other entry points.

## Suppression, audit and recovery

Review decisions are one-way per draft. A repository suppression blocks new drafts and delivery and records an audit action. Draft creation is idempotent. Delivery records retain no recipient or message content. Use `disclosure history DRAFT_ID` to inspect attempts and `disclosure recover-pending DRAFT_ID --operator NAME` to mark an interrupted pending attempt failed before a deliberate retry. Do not place credentials or private contact details in review rationales.

## GitHub private vulnerability reporting

The project does not submit credential-exposure notices through GitHub's repository advisory API. That API's security-advisory schema requires an affected software package, which may not accurately describe an exposed credential. Use the repository's own declared instructions instead. See GitHub's [REST API documentation](https://docs.github.com/en/rest/security-advisories/repository-advisories).

## Operational limits

- The automatic worker only sends high-confidence, provider-identified findings with complete provenance.
- Published security-file emails are preferred; the owner's public GitHub profile email is used as a fallback or added as a secondary recipient. Commit-author emails are not used.
- Live SMTP delivery requires valid SMTP configuration; the feature switches default to enabled.
- No live message was sent while implementing or testing 0.1.0.
- Delivery service acceptance is not confirmed delivery.
