"""Statistics tracking for repository scanning."""

from app.scanner.models import FailureCategory, ScanStatistics


class StatisticsTracker:
    """Tracks statistics during a repository scan."""

    def __init__(self):
        """Initialize statistics tracker."""
        self.stats = ScanStatistics()

    def record_commit_discovered(self):
        """Record a commit was discovered."""
        self.stats.commits_discovered += 1

    def record_commit_processed(self):
        """Record a commit was processed successfully."""
        self.stats.commits_processed += 1

    def record_commit_skipped(self):
        """Record a commit was skipped."""
        self.stats.commits_skipped += 1

    def record_file_seen(self):
        """Record a changed file was seen."""
        self.stats.files_seen += 1

    def record_file_scanned(self):
        """Record a file was scanned."""
        self.stats.files_scanned += 1

    def record_file_skipped(self):
        """Record a file was skipped."""
        self.stats.files_skipped += 1

    def record_patch_available(self):
        """Record a patch was available."""
        self.stats.patches_available += 1

    def record_patch_missing(self):
        """Record a patch was missing."""
        self.stats.patches_missing += 1

    def record_full_file_escalation(self):
        """Record a full file retrieval was performed."""
        self.stats.full_file_escalations += 1

    def record_full_file_skipped(self):
        """Record a full file retrieval was skipped."""
        self.stats.full_file_skipped += 1

    def record_candidate_extracted(self):
        """Record a candidate was extracted."""
        self.stats.candidates_extracted += 1

    def record_candidate_rejected(self):
        """Record a candidate was rejected by filter."""
        self.stats.candidates_rejected += 1

    def record_candidate_scored(self):
        """Record a candidate was scored."""
        self.stats.candidates_scored += 1

    def record_finding(self, level: str):
        """Record a finding by risk level.

        Args:
            level: Risk level (HIGH, MEDIUM, LOW)
        """
        level_upper = level.upper()
        if level_upper == "HIGH":
            self.stats.high_findings += 1
        elif level_upper == "MEDIUM":
            self.stats.medium_findings += 1
        elif level_upper == "LOW":
            self.stats.low_findings += 1

    def record_error(self, category: FailureCategory):
        """Record an error by category.

        Args:
            category: Error category
        """
        self.stats.record_error(category)

    def get_statistics(self) -> ScanStatistics:
        """Get current statistics.

        Returns:
            Current scan statistics
        """
        return self.stats
