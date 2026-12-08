"""GET /api/ops/jobs/{job_id}：任务状态查询与数据范围控制。"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_container, require_permission
from app.constants import CODE_JOB_NOT_FOUND, PERM_OPS_USE
from app.container import Container
from app.db import get_session
from app.errors import ApiError
from app.repositories import jobs as jobs_repo
from app.schemas.event_plan import ErrorEnvelope, JobStatusResponse
from app.security.iam import Principal

router = APIRouter(tags=["运营辅助 · 生成任务"])


def can_view(job, principal: Principal) -> bool:
    """本人可看；同 org、同 site 的主管可看；其余一律不可见。"""
    if job.created_by == principal.user_id and job.org_id == principal.org_id:
        return True
    return (
        job.org_id == principal.org_id
        and job.site_id is not None
        and job.site_id == principal.site_id
        and principal.is_site_supervisor
    )


@router.get(
    "/api/ops/jobs/{job_id}",
    response_model=JobStatusResponse,
    summary="查询生成任务状态",
    description=(
        "返回 status、draft_id、missing_fields 与中文 error_message。"
        "只能查询本人任务，或本人为同一 site 主管时查询本 site 任务；"
        "不可见的任务与不存在的任务返回同样的 404，避免泄露任务是否存在。"
    ),
    responses={
        401: {"model": ErrorEnvelope, "description": "未携带或无效的访问令牌"},
        403: {"model": ErrorEnvelope, "description": "缺少 ops.use 权限"},
        404: {"model": ErrorEnvelope, "description": "任务不存在或无权查看"},
    },
)
def get_job(
    job_id: uuid.UUID,
    session: Session = Depends(get_session),
    container: Container = Depends(get_container),
    principal: Principal = Depends(require_permission(PERM_OPS_USE)),
) -> JobStatusResponse:
    """按数据范围返回任务状态。"""
    container.jobs.reap_stale()
    job = jobs_repo.get_job(session, job_id)
    if job is None or job.deleted_at is not None or not can_view(job, principal):
        raise ApiError(404, CODE_JOB_NOT_FOUND, "任务不存在或无权查看")
    return JobStatusResponse(
        job_id=job.id,
        status=job.status,
        draft_id=job.draft_id,
        missing_fields=list(job.missing_fields or []),
        error_message=job.error_message,
        error_code=job.error_code,
        kind=job.kind,
        event_id=job.event_id,
        created_at=job.created_at,
        updated_at=job.updated_at,
        finished_at=job.finished_at,
    )
