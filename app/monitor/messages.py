"""Messages for V5 public discovery."""

MSG_PARTIAL = "PARTIAL COVERAGE: this is a sample of public GitHub, not all of it."
MSG_BRANCH = "Only each repository's default branch is inspected."
MSG_LEADS = "UNVERIFIED LEADS: do not test any credential; see docs\\HANDLING_POLICY.md."
MSG_ZERO = "0 repositories inspected; this is not evidence that nothing is exposed."
MSG_SAMPLING = "Sampling: {mode}; discovered {discovered}, selected {selected}."
MSG_INTERVAL_WARN = (
    "WARNING: lookback ({hours}h) is less than twice the interval ({interval}h); "
    "a missed run can leave a gap."
)
