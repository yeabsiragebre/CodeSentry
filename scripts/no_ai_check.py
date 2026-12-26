"""Check that no AI/LLM code exists in the codebase.

Per V5.1 D13 and V5.2 HARD LIMITS: NO AI/LLM of any kind.
This script verifies that forbidden patterns are absent.
"""

import re
import sys
from pathlib import Path

# Forbidden patterns (case-insensitive)
FORBIDDEN_PATTERNS = [
    r"\bopen\s*ai\b",
    r"\bopenai\b",
    r"\bgpt\b",
    r"\bclaude\b",
    r"\bllm\b",
    r"\bllama\b",
    r"\bgemini\b",
    r"\btransformer\b",
    r"\bhuggingface\b",
    r"\bhf_\w+",
    r"\btorch\b",
    r"\btensorflow\b",
    r"\bkeras\b",
]

# Positive controls (must exist for test validity)
POSITIVE_CONTROLS = [
    "FORBIDDEN_PATTERNS",
    "openai",  # In this file's patterns
]

# Paths to check
PATHS_TO_CHECK = ["app/", "scripts/"]

# Paths to exclude
EXCLUDE_PATTERNS = [
    "no_ai_check.py",  # This file
    "test_no_ai.py",  # Test for this file
    "__pycache__",
    ".pyc",
]


def should_exclude(path: Path) -> bool:
    """Check if path should be excluded."""
    path_str = str(path)
    return any(pattern in path_str for pattern in EXCLUDE_PATTERNS)


def check_file(path: Path) -> list[tuple[int, str]]:
    """Check a single file for forbidden patterns.

    Returns list of (line_number, matched_pattern) tuples.
    """
    try:
        content = path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return []

    violations = []
    for line_num, line in enumerate(content.split("\n"), 1):
        line_lower = line.lower()
        for pattern in FORBIDDEN_PATTERNS:
            if re.search(pattern, line_lower):
                violations.append((line_num, pattern))

    return violations


def main() -> int:
    """Run the no-AI check.

    Returns:
        0 if no violations found
        1 if violations found
    """
    project_root = Path(__file__).parent.parent

    # Check positive controls
    this_file = Path(__file__).read_text(encoding="utf-8")
    for control in POSITIVE_CONTROLS:
        if control not in this_file:
            print(f"ERROR: Positive control '{control}' not found in this file")
            print("The check itself may be broken")
            return 1

    # Scan codebase
    violations_found = False

    for path_str in PATHS_TO_CHECK:
        search_path = project_root / path_str
        if not search_path.exists():
            continue

        for py_file in search_path.rglob("*.py"):
            if should_exclude(py_file):
                continue

            violations = check_file(py_file)
            if violations:
                violations_found = True
                rel_path = py_file.relative_to(project_root)
                print(f"AI/LLM code found in {rel_path}:")
                for line_num, pattern in violations:
                    print(f"  Line {line_num}: matched pattern {pattern}")

    if violations_found:
        print("\nFAIL: AI/LLM code detected in codebase")
        return 1

    print("PASS: No AI/LLM code detected")
    return 0


if __name__ == "__main__":
    sys.exit(main())
