"""ops_generation_job 数据访问。"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.constants import JOB_QUEUED, JOB_RUNNING
from app.models import OpsGenerationJob


def create_job(
    session: Session,
    *,
    org_id: uuid.UUID,
    site_id: uuid.UUID | None,
    created_by: str,
    kind: str,
    event_id: uuid.UUID | None,
    request_payload: dict[str, Any],
    now: datetime,
) -> OpsGenerationJob:
    job = OpsGenerationJob(
        org_id=org_id,
        site_id=site_id,
        created_by=created_by,
        created_at=now,
        updated_at=now,
        kind=kind,
        event_id=event_id,
        request_payload=request_payload,
        status=JOB_QUEUED,
        missing_fields=[],
        attempt_count=0,
    )
    session.add(job)
    session.flush()
    return job


def get_job(session: Session, job_id: uuid.UUID) -> OpsGenerationJob | None:
    stmt = select(OpsGenerationJob).where(OpsGenerationJob.id == job_id)
    return session.execute(stmt).scalar_one_or_none()


def count_for_user_on_day(
    session: Session, *, org_id: uuid.UUID, user_id: str, day_start: datetime, day_end: datetime
) -> int:
    """统计某人在给定时间窗内的任务数（巡检/对账用，不参与限流判定）。"""
    stmt = select(OpsGenerationJob.id).where(
        OpsGenerationJob.org_id == org_id,
        OpsGenerationJob.created_by == user_id,
        OpsGenerationJob.created_at >= day_start,
        OpsGenerationJob.created_at < day_end,
        OpsGenerationJob.deleted_at.is_(None),
    )
    return len(session.execute(stmt).scalars().all())


def list_stale_running(session: Session, *, cutoff: datetime) -> list[OpsGenerationJob]:
    """started_at 早于 cutoff 仍停在 running 的任务：执行进程已中断。"""
    stmt = select(OpsGenerationJob).where(
        OpsGenerationJob.status == JOB_RUNNING,
        OpsGenerationJob.started_at.is_not(None),
        OpsGenerationJob.started_at < cutoff,
    )
    return list(session.execute(stmt).scalars().all())
