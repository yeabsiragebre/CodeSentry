"""V8 operator console API.

Every route requires an operator identity. Mutations use the request-scoped DB
dependency and create an audit record with the authenticated actor.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field, model_validator

from app.storage.versions import DB_SCHEMA_VERSION
from app.v8.database import (
    audit_event,
    cleanup_expired_sessions,
    get_emergency_stop,
    get_scheduler_state,
    list_audit_events,
    set_emergency_stop,
    update_scheduler_state,
)
from app.v8.deps import DB, OperatorUser
from app.v8.models import AuditEvent, EmergencyStop, SchedulerConfig, SuccessResponse, SystemHealth

router = APIRouter(prefix="/api/v1/operator", tags=["operator"])


@router.get("/health", response_model=SystemHealth)
def operator_health(user: OperatorUser, db: DB) -> SystemHealth:
    stop = get_emergency_stop(db)
    scheduler = get_scheduler_state(db)
    return SystemHealth(
        database_version=DB_SCHEMA_VERSION,
        scheduler_enabled=bool(scheduler.get("enabled", 0)),
        emergency_stop_active=bool(stop.get("active", 0)),
        timestamp=datetime.now(),
    )


@router.get("/scheduler", response_model=SchedulerConfig)
def operator_scheduler_config(user: OperatorUser, db: DB) -> SchedulerConfig:
    state = get_scheduler_state(db)
    return SchedulerConfig(
        enabled=bool(state.get("enabled", 0)),
        interval_minutes=int(state.get("interval_minutes", 15)),
        hours_lookback=int(state.get("hours_lookback", 3)),
        max_seconds=int(state.get("max_seconds", 7200)),
        workers=int(state.get("workers", 16)),
        pages_start=int(state.get("pages_start", 1)),
        pages_end=int(state.get("pages_end", 10)),
        per_page=int(state.get("per_page", 100)),
        next_run_at=datetime.fromisoformat(state["next_run_at"])
        if state.get("next_run_at")
        else None,
        last_run_at=datetime.fromisoformat(state["last_run_at"])
        if state.get("last_run_at")
        else None,
    )


class SchedulerUpdate(BaseModel):
    enabled: bool | None = None
    interval_minutes: int | None = Field(default=None, ge=5, le=1440)
    hours_lookback: int | None = Field(default=None, ge=1, le=720)
    max_seconds: int | None = Field(default=None, ge=30, le=86400)
    workers: int | None = Field(default=None, ge=1, le=64)
    pages_start: int | None = Field(default=None, ge=1, le=50)
    pages_end: int | None = Field(default=None, ge=1, le=50)
    per_page: int | None = Field(default=None, ge=1, le=100)

    @model_validator(mode="after")
    def validate_page_range(self) -> SchedulerUpdate:
        if (
            self.pages_start is not None
            and self.pages_end is not None
            and self.pages_start > self.pages_end
        ):
            raise ValueError("pages_start must be less than or equal to pages_end")
        return self


@router.post("/scheduler", response_model=SuccessResponse)
def operator_update_scheduler(
    update: SchedulerUpdate,
    user: OperatorUser,
    db: DB,
) -> SuccessResponse:
    updates: dict[str, Any] = {
        key: value
        for key, value in update.model_dump(exclude={"enabled"}, exclude_none=True).items()
    }
    current = get_scheduler_state(db)
    start = updates.get("pages_start", current.get("pages_start", 1))
    end = updates.get("pages_end", current.get("pages_end", 10))
    if start > end:
        from fastapi import HTTPException

        raise HTTPException(status_code=422, detail="pages_start must not exceed pages_end")
    update_scheduler_state(db, enabled=update.enabled, **updates)
    audit_event(
        db,
        user_id=user["user_id"],
        actor=user["username"],
        action="update_scheduler",
        resource="v8:scheduler",
        details=str(updates),
    )
    return SuccessResponse(message="scheduler settings updated")


@router.get("/emergency-stop", response_model=EmergencyStop)
def operator_emergency_stop(user: OperatorUser, db: DB) -> EmergencyStop:
    state = get_emergency_stop(db)
    return EmergencyStop(
        active=bool(state.get("active", 0)),
        reason=state.get("reason"),
        activated_by=state.get("activated_by"),
        activated_at=datetime.fromisoformat(state["activated_at"])
        if state.get("activated_at")
        else None,
    )


class EmergencyStopUpdate(BaseModel):
    active: bool
    reason: str | None = Field(default=None, max_length=500)


@router.post("/emergency-stop", response_model=SuccessResponse)
def operator_set_emergency_stop(
    update: EmergencyStopUpdate,
    user: OperatorUser,
    db: DB,
) -> SuccessResponse:
    if update.active and not (update.reason and update.reason.strip()):
        from fastapi import HTTPException

        raise HTTPException(status_code=422, detail="a reason is required to activate the stop")
    set_emergency_stop(
        db,
        active=update.active,
        reason=update.reason.strip() if update.active and update.reason else None,
        activated_by=user["username"] if update.active else None,
        deactivated_by=user["username"] if not update.active else None,
    )
    audit_event(
        db,
        user_id=user["user_id"],
        actor=user["username"],
        action="emergency_stop",
        resource="v8:emergency_stop",
        details=f"active={update.active}",
    )
    return SuccessResponse(
        message="emergency stop activated" if update.active else "emergency stop deactivated"
    )


@router.get("/audit", response_model=list[AuditEvent])
def operator_audit_log(
    user: OperatorUser,
    db: DB,
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
) -> list[AuditEvent]:
    rows = list_audit_events(db, limit=limit, offset=offset)
    return [
        AuditEvent(
            event_id=row["event_id"],
            actor=row["actor"],
            action=row["action"],
            resource=row["resource"],
            details=row.get("details"),
            created_at=datetime.fromisoformat(row["created_at"]),
            ip_address=row.get("ip_address"),
        )
        for row in rows
    ]


@router.post("/maintenance/cleanup-sessions", response_model=SuccessResponse)
def operator_cleanup_sessions(user: OperatorUser, db: DB) -> SuccessResponse:
    removed = cleanup_expired_sessions(db)
    audit_event(
        db,
        user_id=user["user_id"],
        actor=user["username"],
        action="cleanup_sessions",
        resource="v8:sessions",
        details=f"removed={removed}",
    )
    return SuccessResponse(message=f"cleaned up {removed} sessions")
