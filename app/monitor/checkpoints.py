"""Checkpoint management for V5.1."""

from dataclasses import dataclass


@dataclass
class CheckpointResult:
    """Result of checkpoint evaluation."""

    should_advance: bool
    new_checkpoint: str | None
    event_kind: str | None = None
    event_detail: str | None = None


class CheckpointManager:
    """Manages checkpoint advancement logic per D9."""

    def evaluate_checkpoint(
        self,
        repo_id: str,
        old_checkpoint: str | None,
        listed_head: str,
        range_fully_listed: bool,
        range_fully_covered: bool,
        is_ancestor: bool | None = None,
    ) -> CheckpointResult:
        """Evaluate whether to advance checkpoint.

        Args:
            repo_id: Repository ID
            old_checkpoint: Previous checkpoint SHA (None for new repo)
            listed_head: HEAD SHA returned by listing
            range_fully_listed: Whether range was fully listed
                (reached old checkpoint or exhausted window)
            range_fully_covered: Whether every commit in range was fully covered (no LIMIT skips)
            is_ancestor: Whether old checkpoint is ancestor of listed head (None if not checked)

        Returns:
            CheckpointResult with advancement decision and optional event
        """
        # New repo: advance if range fully listed and fully covered
        if old_checkpoint is None:
            if range_fully_listed and range_fully_covered:
                return CheckpointResult(should_advance=True, new_checkpoint=listed_head)
            else:
                return CheckpointResult(should_advance=False, new_checkpoint=None)

        # Existing checkpoint: check ancestry if range not fully listed
        if not range_fully_listed:
            # Listing stopped before reaching checkpoint
            if is_ancestor is False:
                # Rewrite detected
                return CheckpointResult(
                    should_advance=False,
                    new_checkpoint=None,
                    event_kind="REWRITE",
                    event_detail=(
                        f"Checkpoint {old_checkpoint[:8]} is not ancestor of head {listed_head[:8]}"
                    ),
                )
            else:
                # Deep backlog
                return CheckpointResult(
                    should_advance=False,
                    new_checkpoint=None,
                    event_kind="CHECKPOINT_NOT_REACHED",
                    event_detail=f"Listing stopped before reaching checkpoint {old_checkpoint[:8]}",
                )

        # Range fully listed: advance if fully covered
        if range_fully_covered:
            return CheckpointResult(should_advance=True, new_checkpoint=listed_head)
        else:
            # Some commits had LIMIT skips - don't advance
            return CheckpointResult(should_advance=False, new_checkpoint=None)
