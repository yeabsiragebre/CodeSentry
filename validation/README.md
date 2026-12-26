# Validation Framework

This directory contains the controlled real-world validation infrastructure for the CodeSentry.

## Purpose

Evaluate scanner behavior on a **controlled, explicit set** of real GitHub repositories.

This is **measurement and validation**, not feature development.

## Directory Structure

```
validation/
â”œâ”€â”€ repositories.json    # Explicit repository allowlist
â”œâ”€â”€ results/            # Per-repository scan results
â”œâ”€â”€ review.csv         # Manual review workflow
â””â”€â”€ README.md          # This file
```

## Safety Boundaries

This validation phase:

- âœ“ Scans public and authorized repositories
- âœ“ Uses existing scanner and V0 detector (frozen)
- âœ“ Stores finding metadata (location, score, evidence)
- âœ“ Enables human review of findings

This validation phase does NOT:

- âœ— Test whether discovered credentials work
- âœ— Authenticate using discovered credentials
- âœ— Store live third-party credential values in results
- âœ— Commit discovered credentials to repository
- âœ— Create searchable credential database
- âœ— Automatically discover repositories
- âœ— Crawl GitHub-wide
- âœ— Use GitHub Search for discovery

## Repository Selection

The `repositories.json` file contains an **explicit allowlist** of repositories to scan.

Repositories are NOT discovered automatically.

Selection criteria are diverse and deliberate:
- Multiple programming languages
- Mix of applications, libraries, CLI tools, web projects
- Various ages and activity levels
- Different configuration styles (.env, JSON, YAML, TOML, etc.)

Repositories are NOT selected because they are known to contain credentials.

## Scan Configuration

Each repository is scanned with bounded history:
- Configurable time window (e.g., recent 7-30 days)
- Configurable commit limit (e.g., max 100 commits)
- Configurable file size limits

## Manual Review

HIGH findings and representative samples of MEDIUM/LOW findings require human review.

Review labels:
- `LIKELY_REAL_SECRET` - Appears to be genuine credential
- `LIKELY_FALSE_POSITIVE` - Not a real credential
- `PLACEHOLDER` - Placeholder/example value
- `TEST_VALUE` - Test fixture or mock value
- `DOCUMENTATION` - Documentation example
- `RANDOM_IDENTIFIER` - Random ID, not a credential
- `UNKNOWN` - Cannot determine from context

Labels do NOT indicate whether a credential is live/working (credentials are never tested).

## Running Validation

### Setting GitHub Token (PowerShell)

```powershell
# Set token (use placeholder, not real token in examples)
$env:GITHUB_TOKEN = "<your_token_here>"

# Small pilot (5 repositories)
python scripts/run_validation.py --limit 5

# Medium pilot (10 repositories)
python scripts/run_validation.py --limit 10

# Full validation set
python scripts/run_validation.py

# Clean up token when done
Remove-Item Env:GITHUB_TOKEN
```

**Security Note:** Tokens typed in PowerShell may persist in PSReadLine history. Consider using a secure method to set environment variables or clearing history after use.

## Results

Per-repository results are stored in `results/` as JSON files.

Results contain:
- Scan statistics (commits, files, candidates)
- Finding summaries (location, score, evidence)
- Error/failure information
- Version tracking

Results do NOT contain raw credential values for third-party repositories.

## Reproducibility

Each validation run is identified by:
- Run ID (e.g., `validation-run-2026-09-23-01`)
- Timestamp
- Scanner version
- Detector version
- Scorer version
- Repository list version
- Scan configuration

## Limitations

This validation:
- Tests a controlled sample, not all of GitHub
- Does not validate whether credentials are live
- Does not provide GitHub-wide accuracy estimates
- May encounter rate limits
- May have partial coverage for some repositories

## Next Steps

After validation:
1. Analyze results
2. Identify patterns
3. Document weaknesses
4. Make informed engineering decisions

Do NOT immediately tune the detector based on individual findings.
