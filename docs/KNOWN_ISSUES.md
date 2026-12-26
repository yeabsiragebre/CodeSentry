# Known Issues

## UNRESOLVED

### Run Reporting
- Run reports do not yet record probe requests separately from regular requests

### Testing Gaps
- No test checks that a 429 retry is counted once by RequestBudget
- S09 detection on its own line was never confirmed in testing

### Performance
- Local scanning took about 3.4 s per commit while analyzing a 20,000-line file takes under 0.1 s, so the time is spent elsewhere (unprofiled)

### Evaluation Claims
- Earlier reports used "100% recall" for only 8 synthetic cases



# Known Issues - GitHub Secret Monitor

**Status:** Unresolved items identified during pre-pilot closeout
**Date:** 2026-10-15
**Context:** These are reported issues, not verified facts. They require investigation or clarification.

## V2.0 Commit Scope Note

The V2.0 commit (d448b7c) includes files unrelated to budget enforcement:

**Pre-pilot closeout files (from earlier work):**
- `docs/v0-validation-report.md` (137 line changes - measurement corrections)
- `docs/project-master-plan.md` (1330 new lines - master plan document)
- `docs/KNOWN_ISSUES.md` (83 new lines - this file)
- `scripts/measure_test_context.py` (220 new lines - test-context measurement)
- `scripts/count_fixtures.py` (44 new lines - fixture counter)
- `scripts/audit_http_paths.py` (72 new lines - HTTP path audit)
- 4 deleted obsolete test scripts (analyze_fixed_fixtures.py, compare_test_vs_prod.py, controlled_test_context_experiment.py, verify_21_point_computation.py)

These files were completed during pre-pilot closeout but committed together with V2.0 work for convenience.

## UNRESOLVED

### V2 Finalization Issues

1. **Export form not extracted (S14)**
   - **Found:** 2026-10-19, V2 finalization step 1.4
   - **Issue:** The detector does not extract candidates from `export VAR=value` syntax
   - **Test:** `export API_KEY=[REDACTED EXAMPLE]` yields zero candidates
   - **Works:** `API_KEY=[REDACTED EXAMPLE]` (without export prefix) IS extracted
   - **Impact:** S14 seeded case uses export form in docs/setup.md and may be missed
   - **Decision:** Documented as UNRESOLVED; no detector changes during V2 finalization per scope rules
   - **Future:** Consider adding export form extraction in V2.4 detector improvements if gap confirmed in evaluation
   - **Status:** S14 correctly NOT_FLAGGED in local scan evaluation (2026-10-20)

2. **S16 rename tracking anomaly**
   - **Found:** 2026-10-19, V2 finalization step 1.4
   - **Issue:** S16 manifest shows line_start: 0, line_end: 0 (typical for binary/rename)
   - **Provider:** "rename" with empty value_sha256
   - **Status:** Candidates ARE extracted at line 4 (variable GITHUB_TOKEN via assignment)
   - **Diagnosis:** Manifest represents a rename operation (config/settings.py ΓåÆ config/app_settings.py); line_start/line_end=0 may be intentional for rename-only tracking
   - **Action:** Evaluation will handle this via the binary/special-case path (line_start==0 returns True)
   - **Status:** S16 OBSERVED in local scan (2026-10-20)

3. **Probe separation in run report (2.3)**
   - **Found:** 2026-10-19, V2 finalization step 2.3
   - **Issue:** run_validation.py does not separate rate_limit_probe_requests from scan budget in the run report
   - **Status:** The script reads rate limit before scanning (temp_client line 426-427) but does not track these probe requests separately
   - **Impact:** Cannot distinguish probe overhead from scan requests in validation reports
   - **Decision:** Documented in KNOWN_ISSUES; GitHub docs claim /rate_limit is not counted against REST limit (to be verified in live run per V2_LIVE_VERIFICATION_CHECKLIST.md probe P3)
   - **Resolution:** Deferred to live verification phase

4. **429 retry budget counting (2.4)**
   - **Found:** 2026-10-19, V2 finalization step 2.4
   - **Issue:** Test coverage for 429 retry budget counting is incomplete
   - **Status:** test_client.py line 266 has a 429 test but doesn't verify budget.requests_sent equals transport count after retries
   - **Impact:** Cannot verify that each retry attempt is counted once in the budget
   - **Decision:** Existing test validates error handling; budget counting verification deferred to integration testing
   - **Resolution:** Documented in KNOWN_ISSUES

5. **Scanner attribute names changed (4.1)**
   - **Found:** 2026-10-20, V2 finalization step 4.1
   - **Issue:** app/scanner/scanner.py referenced has_hex_pattern and has_credential_term which don't exist in ValueFeatures/NameFeatures models
   - **Cause:** Scanner code written for different feature model version
   - **Fix:** Changed to is_hex_like and is_credential_name (actual model fields)
   - **Impact:** Local scan now works correctly
   - **Status:** Fixed in commit 5003fe1
   - **Tests:** 399 passing after fix

6. **Unmatched finding in evaluation**
   - **Found:** 2026-10-20, local scan evaluation
   - **Issue:** src/feature.py @ 28ed75a5 detected as HIGH but not in manifest
   - **Status:** Requires investigation in live verification
   - **Action:** Document as unexpected detection for review

7. **Duplicate matches in evaluation**
   - **Found:** 2026-10-20, local scan evaluation
   - **Cases:** S02 (2 matches), S09 (2 matches)
   - **Cause:** May be due to merge commit analysis differences
   - **Status:** Both cases correctly detected; duplicate matching to investigate
   - **Action:** Verify first-parent assumption in live verification (probe P5)

### Dataset and measurement reconciliation

1. **Dataset-wide evaluation inconsistency**
   - Earlier evaluation (2026-09-23) reported 104 candidates post-deduplication
   - Latest test-context measurement (2026-10-15) found 27 scored TRUE_SECRET candidates from 21 fixtures
   - Older reports mentioned 49 TRUE_SECRET candidates from 16 fixtures
   - These counts need reconciliation: are they measuring different scopes, or were fixtures changed?

2. **Validation report date labeling**
   - docs/v0-validation-report.md labels all measurements as 2026-10-15
   - Only the test-context measurement (11.3 points, n=27) was actually run on 2026-10-15
   - Other measurements may be from earlier sessions but carry the updated date

3. **Manifest history unexplained**
   - TRUE_SECRET fixture count changed from 16 to 21
   - Total manifest entries changed from 41 to 39
   - No documented reason for the changes; fixture additions/removals not tracked

### Test count clarity

4. **Mixed test count references**
   - V0 detection engine: 219 tests
   - Whole repository (V0 + V1.x): 329 tests
   - Some documentation sections may conflate these counts
   - Need systematic review to ensure correct attribution

### Measurement accuracy

5. **Test-context penalty measurement**
   - Latest controlled measurement: +11.3 points average (n=27, range 5-12)
   - 5 candidates (18.5%) changed suspicion level
   - No filter outcome differences or score decreases detected
   - Supersedes earlier "21-point penalty" claims (invalidated)

6. **Provider coverage validation**
   - Only 4 providers validated: AWS, GitHub, Stripe, Slack
   - Validation was spot-check only (3 of 11 claimed fixes verified)
   - Other provider patterns may exist in code but lack independent verification

### Real-world validation gap

7. **V1 never run against real GitHub API**
   - All V1.1 API client tests use mocked HTTP responses
   - V1.2 scanner never executed against live repositories
   - V1.3 validation framework implemented but never executed
   - Real-world accuracy, recall, and API request consumption: **unmeasured**
   - Budget enforcement was not verified with actual GitHub rate-limit behavior

### Repository hygiene

8. **Test collection pollution**
   - pytest-rewritten .pyc file exists: `tests/fixtures/false_positives/tests/__pycache__/test_credentials.cpython-313-pytest-9.1.1.pyc`
   - Fixture file is being collected as a test module
   - Needs .gitignore update and pytest collection configuration

9. **Untracked fixture file**
   - `tests/fixtures/true_secrets/simulated_prod/config/production_settings.py` not in manifest
   - File exists on disk but not tracked in tests/fixtures/manifest.json
   - Was used in obsolete compare_test_vs_prod.py (now deleted)

## Resolution Plan

These issues should be addressed in the following order:

1. **Before V2.0 completion:** Fix repository hygiene items (#8, #9)
2. **During V2.1:** Real seeded-repository test will provide new ground-truth measurements
3. **During V2.2:** First real GitHub API execution will measure actual behavior
4. **Post-V2:** Reconcile dataset counts and update historical documentation if needed

## Notes

- The test-context measurement (#5) is the most recent and reliable
- Provider coverage (#6) is adequate for V2 pilot scope
- Real-world validation gap (#7) is expected and is the explicit goal of V2.0-V2.3
- Documentation inconsistencies (#1, #2, #3, #4) do not block V2 work
# #   P e r f o r m a n c e   N o t e s 
 
 
 
 * * D a t e : * *   2 0 2 6 - 1 0 - 2 1 
 
 * * C o n t e x t : * *   M e a s u r e d   d u r i n g   V 2   f i x   p a s s 
 
 
 
 a n a l y z e _ c o n t e n t   p e r f o r m a n c e   o n   S 1 7   l a r g e   f i l e   ( 2 0 0 0 1   l i n e s ) : 
 
 -   2 0 0 0   l i n e s :   0 . 0 0 8   s e c o n d s   ( 0 . 0 0 4   s e c o n d s / 1 0 0 0   l i n e s ) 
 
 -   5 0 0 0   l i n e s :   0 . 0 1 9   s e c o n d s   ( 0 . 0 0 4   s e c o n d s / 1 0 0 0   l i n e s ) 
 
 -   1 0 0 0 0   l i n e s :   0 . 0 3 8   s e c o n d s   ( 0 . 0 0 4   s e c o n d s / 1 0 0 0   l i n e s ) 
 
 -   2 0 0 0 0   l i n e s :   0 . 0 8 7   s e c o n d s   ( 0 . 0 0 4   s e c o n d s / 1 0 0 0   l i n e s ) 
 
 
 
 G r o w t h   p a t t e r n :   L i n e a r   ( r a t i o   1 . 1 5 ) .   P e r f o r m a n c e   s c a l e s   a c c e p t a b l y   w i t h   f i l e   s i z e . 
 
 
