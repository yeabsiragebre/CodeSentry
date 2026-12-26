"""Baseline scanning for V4 history investigation.

Scans the head tree to detect currently exposed secrets.
"""

from app.detection.pipeline import analyze_content
from app.storage.adapters import analysis_result_to_finding


def scan_head_tree(
    source,
    head_sha: str,
    limits: dict,
    paths: list[str] | None = None,
    observer=None,
    detector_hash: str = "",
):
    """Scan head tree for baseline findings.

    Args:
        source: LocalGitSource instance
        head_sha: Head commit SHA
        limits: Dict with max_file_kb, max_tree_files
        paths: Optional list of paths to restrict scan
        observer: Optional callback(path, line_start, line_end, value, level)
        detector_hash: Detector hash for findings

    Returns:
        Tuple of (stats_dict, findings_list)
    """
    max_file_kb = limits.get("max_file_kb", 512)
    max_tree_files = limits.get("max_tree_files", 5000)

    stats = {
        "files_scanned": 0,
        "skipped_size": 0,
        "skipped_binary": 0,
        "skipped_other": 0,
        "head_scan_truncated": 0,
        "head_unscanned_paths": set(),
    }

    findings = []
    files_processed = 0

    # List tree
    for mode, obj_type, object_sha, size_str, path in source.list_tree(head_sha):
        # Check file limit
        if files_processed >= max_tree_files:
            stats["head_scan_truncated"] = 1
            break

        # Filter by paths if specified
        if paths and not any(path.startswith(p) for p in paths):
            continue

        # Skip submodules (160000) and symlinks (120000)
        if mode in ("160000", "120000"):
            stats["skipped_other"] += 1
            continue

        # Check size
        if size_str != "-":
            try:
                size_bytes = int(size_str)
                if size_bytes > max_file_kb * 1024:
                    stats["skipped_size"] += 1
                    stats["head_unscanned_paths"].add(path)
                    continue
            except ValueError:
                pass

        files_processed += 1

        # Read blob
        blobs = source.read_blobs([object_sha])
        if object_sha not in blobs:
            continue

        content_bytes = blobs[object_sha]

        # Check for binary (NUL byte in first 8000 bytes)
        if b"\x00" in content_bytes[:8000]:
            stats["skipped_binary"] += 1
            continue

        # Decode UTF-8
        try:
            content = content_bytes.decode("utf-8")
        except UnicodeDecodeError:
            stats["skipped_binary"] += 1
            continue

        results = analyze_content(content, path)

        # Convert to findings
        for result in results:
            if result.score:
                # Observe for tracker
                if observer:
                    observer(
                        path,
                        result.candidate.start_line,
                        result.candidate.end_line,
                        result.candidate.value,
                        str(result.score.level).upper(),
                    )

                import json

                # Extract evidence from the result properly
                extraction_method = result.candidate.extraction_method
                evidence = {
                    "extraction_method": (
                        extraction_method.value
                        if hasattr(extraction_method, "value")
                        else str(extraction_method)
                    ),
                    "variable_name": result.candidate.variable_name,
                }
                finding = analysis_result_to_finding(
                    result, f"local:{head_sha[:8]}", head_sha, detector_hash, json.dumps(evidence)
                )
                finding.origin = "baseline"
                findings.append(finding)

        stats["files_scanned"] += 1

    return stats, findings
