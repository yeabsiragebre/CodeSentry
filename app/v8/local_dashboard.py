"""Loopback-only scan history and finding views for the local dashboard.

These endpoints expose operational metadata and already-masked finding context.
They are deliberately unavailable when the server is configured for a non-local
bind, and they reject requests whose direct peer is not a loopback address.
"""

from __future__ import annotations

import ipaddress
import json
import os
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from app.v8.deps import DB

router = APIRouter(prefix="/api/v1/local", tags=["local dashboard"])
_CONFIG_KEYS = (
    "strategy",
    "keyword_set_version",
    "hours",
    "slice_minutes",
    "min_slice_minutes",
    "start_page",
    "max_pages_per_query",
    "per_page",
    "workers",
    "max_seconds",
    "max_commits",
    "max_requests",
    "keywords",
)


def _local_inspection_allowed(request: Request) -> bool:
    """Require both a local server bind policy and a loopback request peer."""
    host = os.environ.get("CODESENTRY_V8_HOST", "127.0.0.1").strip("[]").lower()
    configured = os.environ.get("CODESENTRY_LOCAL_INSPECT_ENABLED")
    enabled = (
        configured == "true"
        if configured is not None
        else host in {"127.0.0.1", "::1", "localhost"}
    )
    peer = request.client.host if request.client else ""
    try:
        peer_is_local = ipaddress.ip_address(peer).is_loopback
    except ValueError:
        peer_is_local = False
    return enabled and peer_is_local


def _require_local(request: Request) -> None:
    if not _local_inspection_allowed(request):
        raise HTTPException(status_code=404, detail="local scan inspection is unavailable")


def _dict_rows(cursor: Any) -> list[dict[str, Any]]:
    names = [column[0] for column in cursor.description]
    return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]


def _table_exists(db: Any, table_name: str) -> bool:
    """Check a table through the active backend's catalog."""
    if getattr(db, "backend", "sqlite") == "postgres":
        row = db.execute(
            """SELECT 1 FROM information_schema.tables
               WHERE table_schema = current_schema() AND table_name = ?
                 AND table_type = 'BASE TABLE'""",
            (table_name,),
        ).fetchone()
    else:
        row = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name = ?",
            (table_name,),
        ).fetchone()
    return row is not None


def _safe_config(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return {}
    if not isinstance(parsed, dict):
        return {}
    return {key: parsed[key] for key in _CONFIG_KEYS if key in parsed}


@router.get("/runs")
def local_scan_runs(
    request: Request,
    db: DB,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    """List local scan runs with lifecycle, coverage and detection counts."""
    _require_local(request)
    rows = _dict_rows(
        db.execute(
            """SELECT r.run_id, r.started_at, r.finished_at, r.source, r.status,
                      r.window_start, r.window_end, r.repos_discovered,
                      r.budget_cap, r.requests_sent, r.probe_requests,
                      r.stop_reason, r.rule_version, r.strategy_version, r.config_json,
                      (SELECT COUNT(*) FROM findings f
                       WHERE f.last_seen_run = r.run_id) AS finding_count,
                      (SELECT COUNT(*) FROM local_finding_reviews l
                       WHERE l.run_id = r.run_id AND l.decision = 'PASS') AS review_pass,
                      (SELECT COUNT(*) FROM local_finding_reviews l
                       WHERE l.run_id = r.run_id AND l.decision = 'FAIL') AS review_fail,
                      (SELECT COUNT(*) FROM local_finding_reviews l
                       WHERE l.run_id = r.run_id AND l.decision = 'UNSURE') AS review_unsure
               FROM scan_runs r ORDER BY r.run_id DESC LIMIT ? OFFSET ?""",
            (limit, offset),
        )
    )
    total = int(db.execute("SELECT COUNT(*) FROM scan_runs").fetchone()[0])
    for row in rows:
        row["config"] = _safe_config(row.pop("config_json", None))
    return {"total": total, "limit": limit, "offset": offset, "runs": rows}


@router.get("/runs/{run_id}")
def local_scan_run_detail(
    run_id: int,
    request: Request,
    db: DB,
    finding_limit: int = Query(500, ge=1, le=500),
    finding_offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    """Return safe per-run configuration, task coverage, repos and findings."""
    _require_local(request)
    cursor = db.execute(
        """SELECT run_id, started_at, finished_at, source, status, window_start,
                  window_end, repos_discovered, budget_cap, requests_sent,
                  probe_requests, stop_reason, detector_hash, rule_version,
                  strategy_version, config_json
           FROM scan_runs WHERE run_id = ?""",
        (run_id,),
    )
    rows = _dict_rows(cursor)
    if not rows:
        raise HTTPException(status_code=404, detail="scan run not found")
    run = rows[0]
    run["config"] = _safe_config(run.pop("config_json", None))
    run["task_status"] = (
        {
            str(row[0]): int(row[1])
            for row in db.execute(
                "SELECT status, COUNT(*) FROM commit_search_tasks WHERE run_id = ? GROUP BY status",
                (run_id,),
            ).fetchall()
        }
        if _table_exists(db, "commit_search_tasks")
        else {}
    )
    if run["task_status"]:
        run["tasks"] = _dict_rows(
            db.execute(
                """SELECT keyword, window_start, window_end, page, per_page, status,
                          attempt_count, total_count, response_count, incomplete_results,
                          result_window_truncated, last_error_class, started_at, finished_at
                   FROM commit_search_tasks WHERE run_id = ?
                   ORDER BY keyword, window_start, page""",
                (run_id,),
            )
        )
    else:
        run["tasks"] = []
    run["repositories"] = _dict_rows(
        db.execute(
            """SELECT rr.repo_id, COALESCE(rr.full_name_at_scan, r.full_name) AS full_name,
                      rr.status, rr.outcome, rr.reason, rr.commits_planned,
                      rr.commits_inspected, rr.commits_skipped_known, rr.requests_used,
                      rr.pass_reached, rr.discovery_source, rr.ref_name
               FROM run_repositories rr LEFT JOIN repositories r ON r.repo_id = rr.repo_id
               WHERE rr.run_id = ? ORDER BY full_name""",
            (run_id,),
        )
    )
    run["disclosure"] = {
        "drafts": {},
        "delivery_attempts": {},
    }
    if _table_exists(db, "disclosure_drafts"):
        for status, count in db.execute(
            """SELECT d.status, COUNT(*) FROM disclosure_drafts d
               JOIN findings f ON f.finding_id = d.finding_id
               WHERE f.last_seen_run = ? GROUP BY d.status""",
            (run_id,),
        ).fetchall():
            run["disclosure"]["drafts"][str(status)] = int(count)
        if _table_exists(db, "disclosure_delivery_attempts"):
            for status, count in db.execute(
                """SELECT a.status, COUNT(*) FROM disclosure_delivery_attempts a
                   JOIN disclosure_drafts d ON d.draft_id = a.draft_id
                   JOIN findings f ON f.finding_id = d.finding_id
                   WHERE f.last_seen_run = ? GROUP BY a.status""",
                (run_id,),
            ).fetchall():
                run["disclosure"]["delivery_attempts"][str(status)] = int(count)
    run["findings_total"] = int(
        db.execute(
            "SELECT COUNT(*) FROM findings WHERE last_seen_run = ?",
            (run_id,),
        ).fetchone()[0]
    )
    run["findings_offset"] = finding_offset
    run["findings"] = _dict_rows(
        db.execute(
            """SELECT f.finding_id, r.full_name AS repository, f.commit_sha,
                      f.path, f.previous_path, f.line_start, f.line_end,
                      f.variable_name, f.extraction_method, f.origin, f.ref_name,
                      f.source_kind, f.level, f.score, f.status,
                      f.masked_context, f.rule_version, f.created_at,
                      f.discovered_at, f.scanned_at, f.first_seen_run, f.last_seen_run,
                      l.decision AS local_review, l.reason_code AS review_reason,
                      d.status AS disclosure_status
               FROM findings f JOIN repositories r ON r.repo_id = f.repo_id
               LEFT JOIN local_finding_reviews l ON l.finding_id = f.finding_id AND l.run_id = ?
               LEFT JOIN disclosure_drafts d ON d.finding_id = f.finding_id
               WHERE f.last_seen_run = ? ORDER BY f.finding_id LIMIT ? OFFSET ?""",
            (run_id, run_id, finding_limit, finding_offset),
        )
    )
    return run
