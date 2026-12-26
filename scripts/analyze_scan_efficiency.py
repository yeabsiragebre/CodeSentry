"""Compare commit-search runs using safe, normalized performance metadata."""

from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime
from pathlib import Path


def _seconds_between(start: str | None, end: str | None) -> float | None:
    if not start or not end:
        return None
    try:
        return max(
            0.0,
            (
                datetime.fromisoformat(end.replace("Z", "+00:00"))
                - datetime.fromisoformat(start.replace("Z", "+00:00"))
            ).total_seconds(),
        )
    except ValueError:
        return None


def analyze_database(db_path: Path) -> list[dict]:
    """Return one metadata-only normalized record per commit-search run."""
    if not db_path.is_file():
        raise FileNotFoundError(f"database not found: {db_path}")
    conn = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        tables = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        if not {"scan_runs", "run_stats"}.issubset(tables):
            raise ValueError("database does not contain scan run statistics")
        task_counts_by_run: dict[int, dict[str, int]] = {}
        task_reasons_by_run: dict[int, dict[str, int]] = {}
        if "commit_search_tasks" in tables:
            for task in conn.execute(
                "SELECT run_id,status,COUNT(*) AS n FROM commit_search_tasks GROUP BY run_id,status"
            ):
                task_counts_by_run.setdefault(int(task["run_id"]), {})[str(task["status"])] = int(
                    task["n"]
                )
            task_columns = {
                row[1] for row in conn.execute("PRAGMA table_info(commit_search_tasks)")
            }
            if "last_error_code" in task_columns:
                for task in conn.execute(
                    "SELECT run_id,last_error_code,COUNT(*) AS n FROM commit_search_tasks "
                    "WHERE last_error_code IS NOT NULL GROUP BY run_id,last_error_code"
                ):
                    task_reasons_by_run.setdefault(int(task["run_id"]), {})[
                        str(task["last_error_code"])
                    ] = int(task["n"])

        records = []
        for row in conn.execute(
            """SELECT s.run_id,s.started_at,s.finished_at,s.status,s.requests_sent,
                      s.stop_reason,s.config_json,rs.commits_discovered,
                      rs.commits_inspected,rs.commits_skipped,rs.commits_failed,
                      rs.rate_limit_events,rs.worker_peak,rs.commit_search_coverage_json
               FROM scan_runs s LEFT JOIN run_stats rs USING(run_id)
               WHERE s.source='github_search' ORDER BY s.started_at,s.run_id"""
        ):
            config = _safe_json(row["config_json"])
            coverage = _safe_json(row["commit_search_coverage_json"])
            elapsed = _seconds_between(row["started_at"], row["finished_at"])
            inspected = int(row["commits_inspected"] or 0)
            requests = int(row["requests_sent"] or 0)
            task_counts = task_counts_by_run.get(int(row["run_id"]), {})
            records.append(
                {
                    "run_id": int(row["run_id"]),
                    "started_at": row["started_at"],
                    "status": row["status"],
                    "stop_reason": row["stop_reason"],
                    "elapsed_seconds": elapsed,
                    "hours": _config_int(config, "hours"),
                    "per_page": _config_int(config, "per_page"),
                    "pages": _config_int(config, "max_pages_per_query"),
                    "workers": _config_int(config, "workers"),
                    "max_commits": _config_int(config, "max_commits"),
                    "worker_peak": int(row["worker_peak"] or 0),
                    "inspected": inspected,
                    "discovered": int(row["commits_discovered"] or 0),
                    "skipped_known": int(row["commits_skipped"] or 0),
                    "failed_commits": int(row["commits_failed"] or 0),
                    "requests": requests,
                    "rate_limits": int(row["rate_limit_events"] or 0),
                    "inspected_per_minute": (
                        inspected * 60 / elapsed if elapsed and elapsed > 0 else None
                    ),
                    "requests_per_inspected": requests / inspected if inspected else None,
                    "task_counts": task_counts,
                    "task_reason_codes": task_reasons_by_run.get(int(row["run_id"]), {}),
                    "incomplete_response_pages": int(
                        coverage.get("search_responses_incomplete", 0)
                    ),
                    "truncated_response_pages": int(coverage.get("search_responses_truncated", 0)),
                    "performance": coverage.get("performance", {}),
                }
            )
        return records
    finally:
        conn.close()


def _safe_json(value: str | None) -> dict:
    try:
        parsed = json.loads(value or "{}")
    except (TypeError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _config_int(config: dict, key: str) -> int | None:
    value = config.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _format(value, digits: int = 1) -> str:
    return "-" if value is None else f"{value:.{digits}f}"


def _request_means(performance: dict) -> tuple[str, str]:
    metrics = performance.get("request_latency", {})
    if not isinstance(metrics, dict):
        return "-", "-"
    means = []
    for resource in ("search", "core"):
        metric = metrics.get(resource, {})
        mean = metric.get("mean_seconds") if isinstance(metric, dict) else None
        means.append(_format(mean * 1000, 0) if isinstance(mean, (int, float)) else "-")
    return means[0], means[1]


def _request_percentiles(performance: dict) -> tuple[str, str, str, str]:
    metrics = performance.get("request_latency", {})
    if not isinstance(metrics, dict):
        return "-", "-", "-", "-"
    result = []
    for resource in ("search", "core"):
        metric = metrics.get(resource, {})
        for percentile in ("p50_seconds", "p95_seconds"):
            value = metric.get(percentile) if isinstance(metric, dict) else None
            result.append(_format(value * 1000, 0) if isinstance(value, (int, float)) else "-")
    return tuple(result)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path("data/CodeSentry.db"))
    args = parser.parse_args()
    try:
        records = analyze_database(args.db)
    except (OSError, sqlite3.Error, ValueError) as exc:
        parser.error(str(exc))
    if not records:
        print("No commit-search runs are recorded in this database.")
        return 0

    print(
        "run start_utc status scope_h pages workers peak elapsed_min "
        "inspected/min inspected skipped failed req/inspected inc_resp trunc_resp "
        "limits search_mean_ms search_p50/p95_ms core_mean_ms core_p50/p95_ms "
        "slot_wait_s pace_wait_s tasks stop"
    )
    for item in records:
        search_ms, core_ms = _request_means(item["performance"])
        search_p50, search_p95, core_p50, core_p95 = _request_percentiles(item["performance"])
        task_summary = (
            ",".join(f"{status}:{count}" for status, count in sorted(item["task_counts"].items()))
            or "-"
        )
        print(
            f"{item['run_id']} {item['started_at']} {item['status']} "
            f"{item['hours'] or '-'}h/{item['per_page'] or '-'}x{item['pages'] or '-'} "
            f"{item['workers'] or '-'} {item['worker_peak']} "
            f"{_format(item['elapsed_seconds'] / 60 if item['elapsed_seconds'] else None)} "
            f"{_format(item['inspected_per_minute'])} {item['inspected']} "
            f"{item['skipped_known']} {item['failed_commits']} "
            f"{_format(item['requests_per_inspected'], 2)} "
            f"{item['incomplete_response_pages']} {item['truncated_response_pages']} "
            f"{item['rate_limits']} {search_ms} {search_p50}/{search_p95} "
            f"{core_ms} {core_p50}/{core_p95} "
            f"{_format(item['performance'].get('slot_wait_seconds'))} "
            f"{_format(item['performance'].get('pacing_wait_seconds'))} "
            f"{task_summary} {json.dumps(item['task_reason_codes'], sort_keys=True)} "
            f"{item['stop_reason'] or '-'}"
        )
    print("\nRuns have different scopes and stop conditions; compare matched scopes only.")
    print("Request timing is available for runs recorded after performance telemetry was added.")
    print("Only aggregate metadata is read. Finding values and credentials are not accessed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
