"""Exposure tracking for V4 history investigation.

Pure logic for tracking value exposures across commit history.
No I/O - all data passed in via method calls.
"""

import hmac
import os
from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256


@dataclass(frozen=True)
class ExposureResult:
    """Result of exposure analysis for a unique value."""

    state: str
    first_seen_commit: str | None
    first_seen_is_lower_bound: bool
    last_seen_commit: str | None
    present_at_head: bool
    head_path: str | None
    head_line: int | None
    locations: int
    max_level: str

    def __repr__(self):
        """Repr that omits sensitive data."""
        return f"ExposureResult(state={self.state}, locations={self.locations})"


class ExposureTracker:
    """Tracks exposures of unique values across history."""

    def __init__(self, salt: bytes | None = None):
        """Initialize tracker.

        Args:
            salt: 32-byte salt for HMAC (generated if None)
        """
        self.salt = salt if salt is not None else os.urandom(32)
        self._observations = defaultdict(list)
        self._head_observations = {}

    def _digest(self, value: str) -> bytes:
        """Compute HMAC digest of value."""
        return hmac.new(self.salt, value.encode("utf-8"), sha256).digest()

    def observe_history(
        self,
        order_index: int,
        commit_sha: str,
        path: str,
        line_start: int,
        line_end: int,
        value: str,
        level: str,
    ) -> None:
        """Record observation in history.

        Args:
            order_index: Commit order (0 = newest)
            commit_sha: Commit SHA
            path: File path
            line_start: Start line
            line_end: End line
            value: Secret value (hashed internally)
            level: Finding level
        """
        digest = self._digest(value)
        self._observations[digest].append(
            {
                "order_index": order_index,
                "commit_sha": commit_sha,
                "path": path,
                "line_start": line_start,
                "line_end": line_end,
                "level": level,
            }
        )

    def observe_head(
        self, path: str, line_start: int, line_end: int, value: str, level: str
    ) -> None:
        """Record observation at head.

        Args:
            path: File path
            line_start: Start line
            line_end: End line
            value: Secret value (hashed internally)
            level: Finding level
        """
        digest = self._digest(value)
        self._head_observations[digest] = {
            "path": path,
            "line_start": line_start,
            "line_end": line_end,
            "level": level,
        }

    def finalize(
        self,
        reached_root: bool,
        is_shallow: bool,
        head_scan_truncated: bool,
        head_unscanned_paths: set[str],
        head_sha: str,
    ) -> tuple[list[ExposureResult], dict]:
        """Finalize and compute exposure states.

        Args:
            reached_root: Whether scan reached repository root
            is_shallow: Whether repository is shallow
            head_scan_truncated: Whether head scan was truncated
            head_unscanned_paths: Paths not scanned at head
            head_sha: Head commit SHA

        Returns:
            Tuple of (exposure_results, observation_key_map)
        """
        results = []
        key_map = {}

        for digest, history_obs in self._observations.items():
            # Sort by order_index (descending = oldest first for processing)
            history_obs.sort(key=lambda x: x["order_index"], reverse=True)

            # Check if present at head
            head_obs = self._head_observations.get(digest)
            present_at_head = head_obs is not None

            # Determine state
            if present_at_head:
                state = "currently_exposed"
            else:
                # Check if any observed path is unscanned at head
                observed_paths = {obs["path"] for obs in history_obs}
                if head_scan_truncated or any(p in head_unscanned_paths for p in observed_paths):
                    state = "unknown"
                else:
                    state = "historically_exposed"

            # First/last seen
            oldest_obs = history_obs[0]  # Oldest (highest order_index)
            newest_obs = history_obs[-1]  # Newest (lowest order_index)

            first_seen_commit = oldest_obs["commit_sha"]
            last_seen_commit = head_sha if present_at_head else newest_obs["commit_sha"]

            # First seen is lower bound if:
            # - Oldest scanned commit AND (NOT reached root OR is shallow)
            first_seen_is_lower_bound = oldest_obs["order_index"] == max(
                obs["order_index"] for obs in history_obs
            ) and not (reached_root and not is_shallow)

            # Count unique locations
            locations = len(
                {
                    (obs["commit_sha"], obs["path"], obs["line_start"], obs["line_end"])
                    for obs in history_obs
                }
            )
            if head_obs:
                locations += 1

            # Max level
            all_levels = [obs["level"] for obs in history_obs]
            if head_obs:
                all_levels.append(head_obs["level"])
            max_level = self._max_level(all_levels)

            result = ExposureResult(
                state=state,
                first_seen_commit=first_seen_commit,
                first_seen_is_lower_bound=first_seen_is_lower_bound,
                last_seen_commit=last_seen_commit,
                present_at_head=present_at_head,
                head_path=head_obs["path"] if head_obs else None,
                head_line=head_obs["line_start"] if head_obs else None,
                locations=locations,
                max_level=max_level,
            )

            results.append(result)

            # Build key map
            result_keys = []
            for obs in history_obs:
                key = (obs["commit_sha"], obs["path"], obs["line_start"], obs["line_end"])
                result_keys.append(key)
            key_map[result] = result_keys

        # Handle head-only observations
        for digest, head_obs in self._head_observations.items():
            if digest not in self._observations:
                result = ExposureResult(
                    state="currently_exposed",
                    first_seen_commit=None,
                    first_seen_is_lower_bound=True,
                    last_seen_commit=head_sha,
                    present_at_head=True,
                    head_path=head_obs["path"],
                    head_line=head_obs["line_start"],
                    locations=1,
                    max_level=head_obs["level"],
                )
                results.append(result)
                key_map[result] = []

        return results, key_map

    def _max_level(self, levels: list[str]) -> str:
        """Get maximum level from list."""
        if not levels:
            return "LOW"
        # Normalize to uppercase
        levels_upper = [str(lvl).upper() for lvl in levels]
        priority = {"HIGH": 3, "MEDIUM": 2, "LOW": 1}
        max_priority = max(priority.get(lvl, 1) for lvl in levels_upper)
        for level, pri in priority.items():
            if pri == max_priority:
                return level
        return "LOW"
