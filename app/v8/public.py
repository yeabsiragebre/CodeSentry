"""Public, privacy-preserving aggregate endpoints for the V8 dashboard.

This router intentionally exposes counts only. Repository names, scan IDs,
paths, commit references, masked contexts, fingerprints, owner contacts, and
credential metadata belong behind an authenticated and verified owner surface.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Query

from app.v8.deps import DB

router = APIRouter(prefix="/api/v1/public", tags=["public"])
MIN_PUBLIC_GROUP_SIZE = 10


def _coarsen(value: int) -> int:
    """Suppress small groups and round larger groups down to tens."""
    return 0 if value < MIN_PUBLIC_GROUP_SIZE else value // MIN_PUBLIC_GROUP_SIZE * 10


def _scan_summary(db: Any, requested_run_id: int | None = None) -> dict[str, Any] | None:
    """Build a dashboard-safe summary from one persisted scan run."""
    query = """SELECT run_id, started_at, finished_at, status, repos_discovered,
                  requests_sent, stop_reason, config_json,
                  (SELECT COUNT(*) FROM findings f WHERE f.last_seen_run=r.run_id),
                  (SELECT COUNT(DISTINCT commit_sha) FROM run_commits c WHERE c.run_id=r.run_id)
           FROM scan_runs r WHERE source='github_search' AND status <> 'RUNNING'
             """
    params: tuple[int, ...] = ()
    if requested_run_id is not None:
        query += " AND run_id = ?"
        params = (requested_run_id,)
    query += " ORDER BY started_at DESC, run_id DESC LIMIT 1"
    row = db.execute(query, params).fetchone()
    if row is None:
        return None
    (
        run_id,
        started,
        finished,
        status,
        repos,
        requests,
        stop_reason,
        raw_config,
        findings,
        commits,
    ) = row
    try:
        config = json.loads(raw_config or "{}")
    except (TypeError, ValueError):
        config = {}
    task_counts = {
        str(state).lower(): int(count)
        for state, count in db.execute(
            "SELECT status, COUNT(*) FROM commit_search_tasks WHERE run_id=? GROUP BY status",
            (run_id,),
        ).fetchall()
    }
    try:
        start_time = datetime.fromisoformat(str(started).replace("Z", "+00:00"))
        finish_time = datetime.fromisoformat(str(finished).replace("Z", "+00:00"))
        duration = max(0, int((finish_time - start_time).total_seconds()))
    except (TypeError, ValueError):
        duration = 0

    def config_int(key: str, maximum: int) -> int | None:
        value = config.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        number = int(value)
        return number if 0 <= number <= maximum else None

    hours = config.get("hours")
    return {
        "status": str(status),
        "started_at": started,
        "finished_at": finished,
        "duration_seconds": duration,
        "workers": config_int("workers", 256),
        "lookback_hours": (
            hours if isinstance(hours, (int, float)) and not isinstance(hours, bool) else None
        ),
        "results_per_page": config_int("per_page", 100),
        "repositories_scanned": _coarsen(int(repos or 0)),
        "commits_inspected": _coarsen(int(commits or 0)),
        "candidate_findings": _coarsen(int(findings or 0)),
        "requests_sent": _coarsen(int(requests or 0)),
        "pages": {
            key: _coarsen(task_counts.get(key, 0))
            for key in ("completed", "incomplete", "deferred", "failed")
        },
        "stop_reason": str(stop_reason) if stop_reason else None,
    }


def _latest_scan(db: Any) -> dict[str, Any] | None:
    return _scan_summary(db)


@router.get("/stats", response_model=dict[str, Any])
def public_stats(db: DB) -> dict[str, Any]:
    """Return a small, fixed-shape snapshot with coarsened aggregate counts."""
    total_scans = db.execute(
        "SELECT COUNT(*) FROM scan_runs WHERE source='github_search'"
    ).fetchone()[0]
    total_repositories = db.execute(
        "SELECT COUNT(*) FROM repositories WHERE source_type='github_public'"
    ).fetchone()[0]
    total_findings = db.execute(
        "SELECT COUNT(*) FROM findings f "
        "JOIN scan_runs r ON r.run_id=f.first_seen_run "
        "WHERE r.source='github_search'"
    ).fetchone()[0]
    recent_cutoff = (datetime.now(UTC) - timedelta(days=1)).isoformat().replace("+00:00", "Z")
    recent_scans = db.execute(
        "SELECT COUNT(*) FROM scan_runs WHERE source='github_search' AND started_at >= ?",
        (recent_cutoff,),
    ).fetchone()[0]
    recent_findings = db.execute(
        "SELECT COUNT(*) FROM findings f "
        "JOIN scan_runs r ON r.run_id=f.first_seen_run "
        "WHERE r.source='github_search' "
        "AND f.created_at >= ?",
        (recent_cutoff,),
    ).fetchone()[0]
    return {
        "total_scans": _coarsen(total_scans),
        "total_repositories": _coarsen(total_repositories),
        "total_findings": _coarsen(total_findings),
        "recent_scans": _coarsen(recent_scans),
        "recent_findings": _coarsen(recent_findings),
        "latest_scan": _latest_scan(db),
        "generated_at": datetime.now(UTC).isoformat(),
    }


@router.get("/scans", response_model=dict[str, Any])
def public_scan_history(
    db: DB,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """Return paginated aggregate summaries for all historical public scans."""
    total = int(
        db.execute(
            "SELECT COUNT(*) FROM scan_runs WHERE source='github_search' AND status <> 'RUNNING'"
        ).fetchone()[0]
    )
    run_ids = db.execute(
        "SELECT run_id FROM scan_runs WHERE source='github_search' AND status <> 'RUNNING' "
        "ORDER BY started_at DESC, run_id DESC LIMIT ? OFFSET ?",
        (limit, offset),
    ).fetchall()
    scans = [summary for (run_id,) in run_ids if (summary := _scan_summary(db, int(run_id)))]
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "scans": scans,
        "generated_at": datetime.now(UTC).isoformat(),
    }


@router.get("/findings-trend", response_model=list[dict[str, Any]])
def public_findings_trend(db: DB) -> list[dict[str, Any]]:
    """Return a fixed seven-day trend; omit days with fewer than ten findings."""
    rows = db.execute(
        """
        SELECT SUBSTR(created_at, 1, 10) AS day, COUNT(*) AS count
        FROM findings
        WHERE created_at >= ?
        GROUP BY SUBSTR(created_at, 1, 10)
        ORDER BY day ASC
        """,
        ((datetime.now(UTC) - timedelta(days=7)).isoformat().replace("+00:00", "Z"),),
    ).fetchall()
    return [{"day": row[0], "count": _coarsen(row[1])} for row in rows if row[1] >= 10]


@router.get("/metrics", response_model=list[dict[str, Any]])
def public_metrics(db: DB) -> list[dict[str, int | str]]:
    """A small allowlisted set of coarse, non-identifying totals."""
    values = (
        ("high_severity_findings", "SELECT COUNT(*) FROM findings WHERE level = 'HIGH'"),
        ("medium_severity_findings", "SELECT COUNT(*) FROM findings WHERE level = 'MEDIUM'"),
        ("low_severity_findings", "SELECT COUNT(*) FROM findings WHERE level = 'LOW'"),
        ("completed_scans", "SELECT COUNT(*) FROM scan_runs WHERE status = 'COMPLETED'"),
    )
    return [
        {"name": name, "value": _coarsen(db.execute(query).fetchone()[0])} for name, query in values
    ]


@router.get("/health", response_model=dict[str, str])
def public_health() -> dict[str, str]:
    """Report only whether the web process answered; no operational state."""
    return {"status": "ok", "service": "codesentry-v8"}
