"""Unified diff parser for extracting added content from Git patches.

Parses unified diff format and extracts only added lines with correct
new-file line numbers for V0 detection.
"""

import re
from dataclasses import dataclass


@dataclass
class AddedRegion:
    """A region of added content from a diff."""

    content: str
    """Added source content (lines joined with newlines)"""

    line_start: int
    """Starting line number in new file"""

    line_end: int
    """Ending line number in new file (inclusive)"""


@dataclass
class DiffParseResult:
    """Result of parsing a unified diff."""

    added_regions: list[AddedRegion]
    """Regions of added content"""

    is_binary: bool = False
    """Whether file is binary (no text patch)"""

    is_deleted: bool = False
    """Whether file was deleted"""

    is_renamed: bool = False
    """Whether file was renamed"""

    old_path: str | None = None
    """Old path if renamed"""

    new_path: str | None = None
    """New path"""


# Hunk header regex: @@ -10,5 +15,7 @@ optional context
HUNK_HEADER_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def parse_unified_diff(patch: str, file_path: str) -> DiffParseResult:
    """Parse unified diff and extract added content with line numbers.

    Args:
        patch: Unified diff content
        file_path: File path for context

    Returns:
        DiffParseResult with added regions and metadata
    """
    if not patch or not patch.strip():
        return DiffParseResult(added_regions=[])

    lines = patch.split("\n")

    # Check for binary file marker
    if any("Binary files" in line for line in lines[:10]):
        return DiffParseResult(added_regions=[], is_binary=True)

    # Extract file paths from headers
    old_path = None
    new_path = None
    for line in lines[:20]:  # Check first 20 lines for headers
        if line.startswith("--- a/"):
            old_path = line[6:]
        elif line.startswith("+++ b/"):
            new_path = line[6:]
        elif line.startswith("--- /dev/null"):
            old_path = None  # New file
        elif line.startswith("+++ /dev/null"):
            new_path = None  # Deleted file

    # Check if deleted
    is_deleted = new_path is None or new_path == "/dev/null"
    if is_deleted:
        return DiffParseResult(added_regions=[], is_deleted=True, old_path=old_path, new_path=None)

    # Check if renamed (different paths)
    is_renamed = old_path is not None and new_path is not None and old_path != new_path

    # Parse hunks
    added_regions = []
    current_new_line = 0
    current_added_lines = []
    region_start_line = None

    for line in lines:
        # Skip file headers
        if line.startswith("---") or line.startswith("+++") or line.startswith("diff "):
            continue

        # Check for hunk header
        match = HUNK_HEADER_RE.match(line)
        if match:
            # Save previous region if exists
            if current_added_lines and region_start_line is not None:
                content = "\n".join(current_added_lines)
                added_regions.append(
                    AddedRegion(
                        content=content,
                        line_start=region_start_line,
                        line_end=current_new_line - 1,
                    )
                )
                current_added_lines = []
                region_start_line = None

            # Parse new hunk header
            # Format: @@ -old_start,old_count +new_start,new_count @@
            new_start = int(match.group(3))
            current_new_line = new_start
            continue

        # Process hunk content
        if line.startswith("+") and not line.startswith("+++"):
            # Added line
            if region_start_line is None:
                region_start_line = current_new_line
            current_added_lines.append(line[1:])  # Remove '+' prefix
            current_new_line += 1
        elif line.startswith("-") and not line.startswith("---"):
            # Removed line (don't increment new line counter)
            # If we had added lines, close region before removed line
            if current_added_lines and region_start_line is not None:
                content = "\n".join(current_added_lines)
                added_regions.append(
                    AddedRegion(
                        content=content,
                        line_start=region_start_line,
                        line_end=current_new_line - 1,
                    )
                )
                current_added_lines = []
                region_start_line = None
        elif line.startswith(" "):
            # Context line (present in both old and new)
            # Close current added region if exists
            if current_added_lines and region_start_line is not None:
                content = "\n".join(current_added_lines)
                added_regions.append(
                    AddedRegion(
                        content=content,
                        line_start=region_start_line,
                        line_end=current_new_line - 1,
                    )
                )
                current_added_lines = []
                region_start_line = None
            current_new_line += 1
        elif line.startswith("\\"):
            # "\ No newline at end of file" - skip
            continue

    # Save final region if exists
    if current_added_lines and region_start_line is not None:
        content = "\n".join(current_added_lines)
        added_regions.append(
            AddedRegion(
                content=content,
                line_start=region_start_line,
                line_end=current_new_line - 1,
            )
        )

    return DiffParseResult(
        added_regions=added_regions,
        is_binary=False,
        is_deleted=is_deleted,
        is_renamed=is_renamed,
        old_path=old_path,
        new_path=new_path,
    )


def extract_removed_regions(patch: str) -> list[AddedRegion]:
    """Extract deleted patch lines with their old-file line numbers.

    GitHub commit search supplies patches rather than full file contents. This
    helper exposes removed text for historical-exposure detection without
    changing the existing added-line parser or the V0 detector.
    """
    if not patch or not patch.strip():
        return []
    removed: list[AddedRegion] = []
    current: list[str] = []
    start_line: int | None = None
    old_line = 0
    in_hunk = False

    def flush() -> None:
        nonlocal current, start_line
        if current and start_line is not None:
            removed.append(
                AddedRegion(
                    content="\n".join(current),
                    line_start=start_line,
                    line_end=start_line + len(current) - 1,
                )
            )
        current = []
        start_line = None

    for line in patch.splitlines():
        header = HUNK_HEADER_RE.match(line)
        if header:
            flush()
            old_line = int(header.group(1))
            in_hunk = True
            continue
        if line.startswith("diff ") or (
            not in_hunk and (line.startswith("---") or line.startswith("+++"))
        ):
            continue
        if line.startswith("-"):
            if start_line is None:
                start_line = old_line
            current.append(line[1:])
            old_line += 1
        elif line.startswith("+"):
            flush()
        elif line.startswith(" "):
            flush()
            old_line += 1
        elif line.startswith("\\"):
            continue
        else:
            flush()
    flush()
    return removed


def extract_added_content(patch: str, file_path: str) -> list[tuple[str, int, int]]:
    """Extract added content from unified diff with line numbers.

    Convenience function that returns simple tuples.

    Args:
        patch: Unified diff content
        file_path: File path for context

    Returns:
        List of (content, line_start, line_end) tuples
    """
    result = parse_unified_diff(patch, file_path)
    return [(r.content, r.line_start, r.line_end) for r in result.added_regions]
