"""Repository scanner for detecting secrets in GitHub repositories.

Integrates GitHub API client (V1.1) with V0 detection engine.
"""

import logging
from datetime import datetime

from app.detection import extract_candidates, extract_features, prefilter_candidate, score_candidate
from app.github import BudgetExhaustedError, GitHubClient
from app.github.errors import GitHubError, GitHubNotFoundError, GitHubRateLimitError
from app.scanner.diff import parse_unified_diff
from app.scanner.models import (
    FailureCategory,
    ScanConfig,
    ScanFinding,
    ScanRun,
    ScanStatus,
)
from app.scanner.statistics import StatisticsTracker

logger = logging.getLogger(__name__)


class RepositoryScanner:
    """Scans a GitHub repository for potential secrets."""

    def __init__(self, github_client: GitHubClient):
        """Initialize repository scanner.

        Args:
            github_client: Configured GitHub API client
        """
        self.client = github_client

    def scan_repository(self, config: ScanConfig) -> tuple[ScanRun, list[ScanFinding]]:
        """Scan a repository for secrets.

        Args:
            config: Scan configuration

        Returns:
            Tuple of (ScanRun, list of ScanFinding)
        """
        # Initialize scan run
        scan_run = ScanRun(
            repository=f"{config.owner}/{config.repo}",
            config=config,
            status=ScanStatus.RUNNING,
        )

        # Set repository context for budget tracking
        self.client.set_repository_context(config.owner, config.repo)

        # Initialize statistics tracker
        stats = StatisticsTracker()
        findings = []
        seen_commits = set()

        try:
            # Discover commits
            commits = self._discover_commits(config, stats)

            # Normalize to deterministic order (oldest → newest)
            commits = sorted(commits, key=lambda c: c.author.date)

            # Process each commit
            for commit in commits:
                # Skip if already seen
                if commit.sha in seen_commits:
                    stats.record_commit_skipped()
                    continue

                seen_commits.add(commit.sha)

                try:
                    # Process commit
                    commit_findings = self._process_commit(config, commit, stats)
                    findings.extend(commit_findings)
                    stats.record_commit_processed()

                except Exception as e:
                    logger.error(f"Error processing commit {commit.sha}: {e}")
                    stats.record_error(FailureCategory.UNEXPECTED_ERROR)
                    # Continue with next commit
                    continue

            # Scan completed successfully
            scan_run.status = ScanStatus.COMPLETED
            scan_run.finished_at = datetime.now()

        except BudgetExhaustedError as e:
            logger.warning(f"Budget exhausted: {e}")
            stats.record_error(FailureCategory.BUDGET_EXHAUSTED)
            scan_run.status = ScanStatus.BUDGET_EXHAUSTED
            scan_run.finished_at = datetime.now()

        except GitHubRateLimitError as e:
            logger.error(f"Rate limit exceeded: {e}")
            stats.record_error(FailureCategory.RATE_LIMIT)
            scan_run.status = ScanStatus.PARTIAL
            scan_run.finished_at = datetime.now()

        except GitHubError as e:
            logger.error(f"GitHub API error: {e}")
            stats.record_error(FailureCategory.API_ERROR)
            scan_run.status = ScanStatus.FAILED
            scan_run.finished_at = datetime.now()

        except Exception as e:
            logger.error(f"Unexpected error during scan: {e}")
            stats.record_error(FailureCategory.UNEXPECTED_ERROR)
            scan_run.status = ScanStatus.FAILED
            scan_run.finished_at = datetime.now()

        # Check if partial (had errors but some work completed)
        if scan_run.status == ScanStatus.COMPLETED and stats.stats.errors:
            scan_run.status = ScanStatus.PARTIAL

        return scan_run, findings

    def _discover_commits(self, config: ScanConfig, stats: StatisticsTracker):
        """Discover commits to scan.

        Args:
            config: Scan configuration
            stats: Statistics tracker

        Returns:
            List of commits to process
        """
        commits = []
        count = 0

        for commit in self.client.list_commits(
            config.owner,
            config.repo,
            sha=config.ref,
            since=config.since,
            until=config.until,
        ):
            commits.append(commit)
            stats.record_commit_discovered()
            count += 1

            if count >= config.max_commits:
                break

        return commits

    def _process_commit(
        self, config: ScanConfig, commit, stats: StatisticsTracker
    ) -> list[ScanFinding]:
        """Process a single commit.

        Args:
            config: Scan configuration
            commit: Commit object
            stats: Statistics tracker

        Returns:
            List of findings from this commit
        """
        findings = []

        # Get commit details with changed files
        _, changed_files = self.client.get_commit(config.owner, config.repo, commit.sha)

        # Limit files per commit
        changed_files = changed_files[: config.max_files_per_commit]

        for file in changed_files:
            stats.record_file_seen()

            # Handle deleted files
            if file.status == "removed":
                if not config.include_deleted:
                    stats.record_file_skipped()
                    continue

            # Process file
            try:
                file_findings = self._process_file(config, commit, file, stats)
                findings.extend(file_findings)
            except Exception as e:
                logger.error(f"Error processing file {file.filename}: {e}")
                stats.record_error(FailureCategory.UNEXPECTED_ERROR)
                continue

        return findings

    def _process_file(
        self, config: ScanConfig, commit, file, stats: StatisticsTracker
    ) -> list[ScanFinding]:
        """Process a single changed file.

        Args:
            config: Scan configuration
            commit: Commit object
            file: ChangedFile object
            stats: Statistics tracker

        Returns:
            List of findings from this file
        """
        findings = []

        # Check if patch available
        if not file.patch:
            stats.record_patch_missing()

            # Check for escalation needs
            if self._should_escalate_no_patch(file):
                # Attempt full file retrieval
                escalated_findings = self._escalate_to_full_file(config, commit, file, stats)
                findings.extend(escalated_findings)
            else:
                stats.record_file_skipped()

            return findings

        stats.record_patch_available()

        # Parse patch
        try:
            diff_result = parse_unified_diff(file.patch, file.filename)
        except Exception as e:
            logger.error(f"Error parsing diff for {file.filename}: {e}")
            stats.record_error(FailureCategory.INVALID_DIFF)
            stats.record_file_skipped()
            return findings

        # Handle binary files
        if diff_result.is_binary:
            stats.record_error(FailureCategory.BINARY_FILE)
            stats.record_file_skipped()
            return findings

        # Handle deleted files
        if diff_result.is_deleted:
            stats.record_file_skipped()
            return findings

        # Process added regions
        for region in diff_result.added_regions:
            stats.record_file_scanned()

            # Check for escalation needs
            if self._should_escalate_incomplete(region.content):
                # Attempt full file retrieval
                escalated_findings = self._escalate_to_full_file(config, commit, file, stats)
                findings.extend(escalated_findings)
                break  # Already processed full file

            # Extract candidates from added content
            region_findings = self._scan_content(
                config,
                commit,
                file,
                region.content,
                region.line_start,
                region.line_end,
                "patch",
                stats,
            )
            findings.extend(region_findings)

        return findings

    def _should_escalate_no_patch(self, file) -> bool:
        """Determine if file without patch should be escalated.

        Args:
            file: ChangedFile object

        Returns:
            True if should escalate to full file retrieval
        """
        # For now, don't escalate files without patches
        # Future: could escalate based on file extension or status
        return False

    def _should_escalate_incomplete(self, content: str) -> bool:
        """Determine if content appears incomplete and needs escalation.

        Args:
            content: Content to check

        Returns:
            True if should escalate to full file retrieval
        """
        # Check for incomplete PEM blocks
        if "BEGIN" in content and "PRIVATE KEY" in content:
            if "END" not in content or "PRIVATE KEY" not in content.split("END")[0]:
                return True

        # Check for incomplete certificate blocks
        if "BEGIN CERTIFICATE" in content and "END CERTIFICATE" not in content:
            return True

        # Future: Add more escalation triggers

        return False

    def _escalate_to_full_file(
        self, config: ScanConfig, commit, file, stats: StatisticsTracker
    ) -> list[ScanFinding]:
        """Escalate to full file retrieval.

        Args:
            config: Scan configuration
            commit: Commit object
            file: ChangedFile object
            stats: Statistics tracker

        Returns:
            List of findings from full file
        """
        # Check file size limit
        if hasattr(file, "size") and file.size and file.size > config.max_file_size:
            stats.record_full_file_skipped()
            stats.record_error(FailureCategory.FILE_TOO_LARGE)
            return []

        try:
            # Retrieve full file
            repo_file = self.client.get_file(
                config.owner, config.repo, file.filename, ref=commit.sha
            )

            # Check size again
            if repo_file.size > config.max_file_size:
                stats.record_full_file_skipped()
                stats.record_error(FailureCategory.FILE_TOO_LARGE)
                return []

            stats.record_full_file_escalation()

            # Decode content
            if repo_file.content and repo_file.encoding == "base64":
                import base64

                content = base64.b64decode(repo_file.content).decode("utf-8", errors="ignore")
            else:
                content = repo_file.content or ""

            # Scan full file
            return self._scan_content(
                config,
                commit,
                file,
                content,
                None,  # No specific line range
                None,
                "full_file",
                stats,
            )

        except GitHubNotFoundError:
            # File not found at this commit (possibly deleted)
            stats.record_file_skipped()
            return []
        except Exception as e:
            logger.error(f"Error retrieving full file {file.filename}: {e}")
            stats.record_error(FailureCategory.API_ERROR)
            return []

    def _scan_content(
        self,
        config: ScanConfig,
        commit,
        file,
        content: str,
        line_start: int | None,
        line_end: int | None,
        discovery_method: str,
        stats: StatisticsTracker,
    ) -> list[ScanFinding]:
        """Scan content for secrets using V0 pipeline.

        Args:
            config: Scan configuration
            commit: Commit object
            file: ChangedFile object
            content: Content to scan
            line_start: Starting line number (or None)
            line_end: Ending line number (or None)
            discovery_method: How content was discovered (patch, full_file)
            stats: Statistics tracker

        Returns:
            List of findings
        """
        findings = []

        # Extract candidates (V0.3)
        candidates = extract_candidates(content, file.filename)

        for candidate in candidates:
            stats.record_candidate_extracted()

            # Prefilter (V0.4)
            filter_result = prefilter_candidate(candidate)
            if not filter_result.accepted:
                stats.record_candidate_rejected()
                continue

            # Extract features (V0.5)
            features = extract_features(candidate)

            # Score (V0.6)
            score_result = score_candidate(features)
            stats.record_candidate_scored()

            # Adjust line numbers if from a region
            if line_start is not None and candidate.start_line is not None:
                adjusted_start = line_start + candidate.start_line - 1
                adjusted_end = (
                    line_start + candidate.end_line - 1 if candidate.end_line else adjusted_start
                )
            else:
                adjusted_start = candidate.start_line
                adjusted_end = candidate.end_line

            # Build structural evidence (no raw values)
            positive_evidence = self._build_structural_evidence(features, score_result)

            # Create finding
            finding = ScanFinding(
                repository=f"{config.owner}/{config.repo}",
                commit_sha=commit.sha,
                commit_timestamp=commit.author.date,
                file_path=file.filename,
                previous_file_path=file.previous_filename,
                line_start=adjusted_start,
                line_end=adjusted_end,
                provider=self._extract_provider(features),
                secret_type=self._extract_secret_type(features),
                score=score_result.score,
                level=score_result.level.value.upper(),
                positive_evidence=positive_evidence,
                negative_evidence=[],
                discovery_method=discovery_method,
            )

            findings.append(finding)
            stats.record_finding(finding.level)

        return findings

    def _build_structural_evidence(self, features, score_result) -> list[str]:
        """Build structural evidence from features.

        Args:
            features: FeatureSet from V0
            score_result: ScoreResult from V0

        Returns:
            List of structural evidence strings (no value excerpts)
        """
        evidence = []

        # Provider match
        if features.provider_features.has_provider_match:
            for match in features.provider_features.matches:
                if match.matched:
                    evidence.append(f"Provider pattern: {match.provider}/{match.secret_type}")

        # Structural patterns
        if features.value_features.is_hex_like:
            evidence.append("Hexadecimal pattern detected")

        if features.value_features.is_base64_like:
            evidence.append("Base64-like pattern detected")

        # Name features
        if features.name_features.is_credential_name:
            evidence.append("Credential-related variable name")

        # Context features
        if features.context_features.is_assignment:
            evidence.append("Assignment statement context")

        if features.context_features.has_production_context:
            evidence.append("Production context detected")

        # Entropy
        if features.value_features.shannon_entropy > 4.5:
            evidence.append("High entropy value")

        return evidence

    def _extract_provider(self, features) -> str | None:
        """Extract provider from features.

        Args:
            features: FeatureSet from V0

        Returns:
            Provider name or None
        """
        if features.provider_features.has_provider_match:
            for match in features.provider_features.matches:
                if match.matched:
                    return match.provider
        return None

    def _extract_secret_type(self, features) -> str | None:
        """Extract secret type from features.

        Args:
            features: FeatureSet from V0

        Returns:
            Secret type or None
        """
        if features.provider_features.has_provider_match:
            for match in features.provider_features.matches:
                if match.matched:
                    return match.secret_type
        return None
