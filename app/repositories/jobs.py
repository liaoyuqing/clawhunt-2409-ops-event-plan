"""ops_generation_job 数据访问。"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.constants import CODE_JOB_TIMEOUT, JOB_FAILED, JOB_QUEUED, JOB_RUNNING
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


def claim_queued(session: Session, *, job_id: uuid.UUID, now: datetime) -> bool:
    """queued -> running 的条件更新抢占；返回 True 表示本次执行拥有该任务。

    用 WHERE status == queued 做闸门，而不是「先 SELECT 判状态再写」：两个执行进程（后台任务
    重复排队、重试、多副本）同时拿到同一个 job 时，只有 rowcount=1 的那个会真正跑管线，
    另一次直接返回，因此不会出现同一任务被重复生成、覆盖草稿或重复计费。
    """
    hit = session.execute(
        update(OpsGenerationJob)
        .where(
            OpsGenerationJob.id == job_id,
            OpsGenerationJob.status == JOB_QUEUED,
            OpsGenerationJob.deleted_at.is_(None),
        )
        .values(
            status=JOB_RUNNING,
            started_at=now,
            updated_at=now,
            attempt_count=OpsGenerationJob.attempt_count + 1,
        )
        # 不走 ORM 的会话内评测（SQLite 会把时区丢掉，评测里比较 naive/aware 会报错）；
        # 条件里已有 status/started_at 的原子性保证，回读时从库里重新取即可。
        .execution_options(synchronize_session=False)
    )
    return hit.rowcount == 1


def claim_stale(session: Session, *, cutoff: datetime, now: datetime) -> list[uuid.UUID]:
    """把所有超时 running 任务用**条件更新**改成 failed，返回本事务真正抢到的 id。

    WHERE 里重复 status == running 与 started_at < cutoff：多个副本同时巡检时只有 rowcount=1 的
    那个是抢占者，其余副本写不到任何行，因此不会出现「两个进程都宣告失败/重复推进状态」。
    """
    claimed: list[uuid.UUID] = []
    for job in list_stale_running(session, cutoff=cutoff):
        hit = session.execute(
            update(OpsGenerationJob)
            .where(
                OpsGenerationJob.id == job.id,
                OpsGenerationJob.status == JOB_RUNNING,      # 抢占条件
                OpsGenerationJob.started_at < cutoff,
            )
            .values(
                status=JOB_FAILED,
                error_code=CODE_JOB_TIMEOUT,
                error_message="生成任务超时未完成（执行进程中断），请重新提交生成请求",
                finished_at=now,
                updated_at=now,
            )
            .execution_options(synchronize_session=False)
        )
        if hit.rowcount == 1:
            claimed.append(job.id)
    return claimed
