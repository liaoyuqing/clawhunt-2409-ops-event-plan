"""GET /api/ops/jobs/{job_id}：任务状态查询与数据范围控制。"""

from __future__ import annotations

import uuid
from typing import Final

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_container, get_principal
from app.constants import (
    CODE_JOB_FAILED,
    CODE_JOB_NOT_FOUND,
    CODE_JOB_TIMEOUT,
    CODE_MONEY_FIELD,
    JOB_NEEDS_INPUT,
)
from app.container import Container
from app.db import get_session
from app.errors import ApiError
from app.repositories import jobs as jobs_repo
from app.schemas.event_plan import ErrorEnvelope, JobStatusResponse
from app.security.iam import Principal

router = APIRouter(tags=["运营辅助 · 生成任务"])

# 对外文案白名单：库里存的原文（可能含网关异常类名、连接串片段）绝不进响应
PUBLIC_ERROR_MESSAGES: Final[dict[str, str]] = {
    CODE_JOB_FAILED: "生成任务失败，未产出草稿，请稍后重试",
    CODE_JOB_TIMEOUT: "生成超时，未产出草稿，请重新提交",
    CODE_MONEY_FIELD: "方案内容未通过校验，未产出草稿",
}
# 需要补全输入（不是失败）：同样只给固定文案，具体缺哪些字段由 missing_fields 列出
NEEDS_INPUT_MESSAGE: Final[str] = "输入信息不完整，请按 missing_fields 补全后重新提交"


def client_safe_message(job) -> str | None:
    """对外只回固定中文文案，内部原因只在服务端日志里。"""
    if job.error_code is None:
        if job.status == JOB_NEEDS_INPUT:
            return NEEDS_INPUT_MESSAGE
        return None
    return PUBLIC_ERROR_MESSAGES.get(job.error_code, "生成未完成，请稍后重试")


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
        "本端点只校验登录态，不校验 ops.use：该权限只决定能否发起生成（POST）。"
        "只能查询本人任务，或本人为同一 site 主管时查询本 site 任务；"
        "不可见的任务与不存在的任务返回同样的 404，避免泄露任务是否存在。"
    ),
    responses={
        401: {"model": ErrorEnvelope, "description": "未携带或无效的访问令牌"},
        404: {"model": ErrorEnvelope, "description": "任务不存在或无权查看"},
    },
)
def get_job(
    job_id: uuid.UUID,
    session: Session = Depends(get_session),
    container: Container = Depends(get_container),
    principal: Principal = Depends(get_principal),
) -> JobStatusResponse:
    """按数据范围返回任务状态。

    本端点只要求已认证身份，不校验 `ops.use`：该权限只决定能否**发起**生成
    （POST /api/ops/event-plans/generate）。能否查看某个任务由数据范围决定，
    见 `can_view`。
    """
    container.jobs.reap_stale()
    job = jobs_repo.get_job(session, job_id)
    if job is None or job.deleted_at is not None or not can_view(job, principal):
        raise ApiError(404, CODE_JOB_NOT_FOUND, "任务不存在或无权查看")
    return JobStatusResponse(
        job_id=job.id,
        status=job.status,
        draft_id=job.draft_id,
        missing_fields=list(job.missing_fields or []),
        error_message=client_safe_message(job),
        error_code=job.error_code,
        kind=job.kind,
        event_id=job.event_id,
        created_at=job.created_at,
        updated_at=job.updated_at,
        finished_at=job.finished_at,
    )
