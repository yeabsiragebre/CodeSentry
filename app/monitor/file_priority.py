"""File prioritization rules for V5.1."""

import json
from dataclasses import dataclass
from pathlib import Path


@dataclass
class FilePriority:
    """File priority result."""

    path: str
    change_type: str
    tier: int
    reasons: list[str]
    skip_class: str | None = None
    skip_reason: str | None = None

    def sort_key(self) -> tuple:
        """Return sort key for ordering files."""
        status_rank = {
            "added": 0,
            "modified": 1,
            "renamed": 2,
            "copied": 3,
            "changed": 4,
            "removed": 9,
        }.get(self.change_type, 5)

        return (self.tier, status_rank, self.path)


def load_rules(rules_path: str | None = None) -> list[dict]:
    """Load prioritization rules from JSON.

    Args:
        rules_path: Path to rules file, or None for default

    Returns:
        List of rule dicts
    """
    if rules_path is None:
        rules_path = Path(__file__).parent / "file_priority_rules.json"
    else:
        rules_path = Path(rules_path)

    with open(rules_path, encoding="utf-8") as f:
        data = json.load(f)

    return data["rules"]


def prioritize_file(path: str, change_type: str, rules: list[dict]) -> FilePriority:
    """Prioritize a file per D7.

    Args:
        path: File path
        change_type: Change type (added, modified, removed, etc.)
        rules: List of rule dicts

    Returns:
        FilePriority with tier, reasons, and skip classification
    """
    # Removed files are always skipped
    if change_type == "removed":
        return FilePriority(
            path=path,
            change_type=change_type,
            tier=5,
            reasons=["change:removed"],
            skip_class="POLICY",
            skip_reason="REMOVED_FILE",
        )

    basename = Path(path).name.lower()
    path_lower = path.lower()

    # Find matching rules
    matched_rules = []
    for rule in rules:
        if match_rule(rule, path, basename, path_lower):
            matched_rules.append(rule)

    # Tier is lowest-numbered tier among matches
    if matched_rules:
        tier = min(r["tier"] for r in matched_rules)
        reasons = sorted(r["name"] for r in matched_rules)
    else:
        tier = 5
        reasons = []

    reasons.append(f"change:{change_type}")

    # Check skip conditions
    skip_class = None
    skip_reason = None

    # Vendor/generated only applies to tier >= 4
    if tier >= 4:
        if any(
            seg in path_lower
            for seg in ["node_modules/", "vendor/", "third_party/", "dist/", "__pycache__/"]
        ):
            skip_class = "POLICY"
            skip_reason = "VENDOR_OR_GENERATED"
        elif path_lower.endswith((".min.js", ".min.css")):
            skip_class = "POLICY"
            skip_reason = "VENDOR_OR_GENERATED"

    return FilePriority(
        path=path,
        change_type=change_type,
        tier=tier,
        reasons=reasons,
        skip_class=skip_class,
        skip_reason=skip_reason,
    )


def match_rule(rule: dict, path: str, basename: str, path_lower: str) -> bool:
    """Check if file matches a rule.

    Args:
        rule: Rule dict
        path: File path
        basename: Lowercased basename
        path_lower: Lowercased full path

    Returns:
        True if file matches rule
    """
    rule_type = rule.get("type")

    if rule_type == "basename":
        patterns = rule.get("patterns", [])
        for pattern in patterns:
            if basename == pattern.lower():
                return True
            if "*" in pattern:
                # Simple glob matching
                import fnmatch

                if fnmatch.fnmatch(basename, pattern.lower()):
                    return True

    elif rule_type == "extension":
        extensions = rule.get("extensions", [])
        for ext in extensions:
            if basename.endswith(ext.lower()):
                return True

    elif rule_type == "path_segment":
        segments = rule.get("segments", [])
        for seg in segments:
            if seg.lower() in path_lower:
                return True

    elif rule_type == "basename_contains":
        keywords = rule.get("keywords", [])
        for kw in keywords:
            if kw.lower() in basename:
                return True

    return False
