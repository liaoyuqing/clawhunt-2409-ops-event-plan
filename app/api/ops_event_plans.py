"""POST /api/ops/event-plans/generate：校验、额度、建任务、异步生成。"""

from __future__ import annotations

import logging

from fastapi import APIRouter, BackgroundTasks, Depends
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.api.deps import get_container, require_permission
from app.constants import CODE_DAILY_LIMIT, CODE_EVENT_NOT_FOUND, JOB_QUEUED, PERM_OPS_USE
from app.container import Container
from app.db import get_session
from app.errors import ApiError
from app.repositories import events as events_repo
from app.schemas.event_plan import ErrorEnvelope, EventPlanGenerateRequest, GenerateAcceptedResponse
from app.security.iam import Principal
from app.services.quota import quota_headers, retry_after_seconds

router = APIRouter(tags=["运营辅助 · 活动方案生成"])
logger = logging.getLogger(__name__)

ERROR_RESPONSES = {
    401: {"model": ErrorEnvelope, "description": "未携带或无效的访问令牌"},
    403: {"model": ErrorEnvelope, "description": "缺少 ops.use 权限"},
    404: {"model": ErrorEnvelope, "description": "活动不存在或不在当前站点"},
    422: {
        "model": ErrorEnvelope,
        "description": "参数校验未通过（含 event_id/manual_inputs 二选一、时间窗、人数、类型、约束字数）",
    },
    429: {"model": ErrorEnvelope, "description": "当日生成次数已达上限，error.code 为 OPS_DAILY_LIMIT"},
}


@router.post(
    "/api/ops/event-plans/generate",
    status_code=202,
    response_model=GenerateAcceptedResponse,
    summary="提交活动方案生成任务",
    description=(
        "校验通过后创建生成任务并立即返回 202。"
        "event_id 与 manual_inputs 至少给一个（两个都给时以 event_id 为准）；"
        "manual_inputs 的 end_at 必须晚于 start_at 且时长不超过 12 小时；"
        "expected_attendees 取值 1-1000；event_type 限于 5 种枚举；constraints 不超过 300 字。"
        "调用本接口需要 ops.use 权限（缺失返回 403 OPS_PERMISSION_DENIED）；"
        "任务查询接口只校验登录态，可见性完全由数据范围决定。"
        "每人每日上限由 OPS_DAILY_LIMIT 控制（默认 20 次），超限返回 429 且 error.code 为 OPS_DAILY_LIMIT。"
        "接口只产生复核队列草稿，不对外发送，也不计算任何金额。"
    ),
    responses=ERROR_RESPONSES,
)
def generate_event_plan(
    payload: EventPlanGenerateRequest,
    background_tasks: BackgroundTasks,
    session: Session = Depends(get_session),
    container: Container = Depends(get_container),
    principal: Principal = Depends(require_permission(PERM_OPS_USE)),
) -> JSONResponse:
    """校验入参 -> 回收僵尸任务 -> 占用当日额度 -> 建任务 -> 触发异步生成。"""
    # 顺手回收上一次执行中断留下的 running 任务，避免状态永久卡住（幂等的 UPDATE）
    container.jobs.reap_stale()
    # 两个来源都给时以 event_id 为准：既有活动的快照是权威数据，manual_inputs 不参与取值
    event = None
    if payload.event_id is not None:
        event = events_repo.get_event(
            session,
            payload.event_id,
            org_id=principal.org_id,
            site_id=principal.site_id,
        )
        if event is None:
            raise ApiError(404, CODE_EVENT_NOT_FOUND, "活动不存在、已删除或不在当前站点范围内")

    quota = container.quota.consume(
        session,
        org_id=principal.org_id,
        site_id=principal.site_id,
        user_id=principal.user_id,
    )
    if not quota.allowed:
        session.rollback()
        headers = quota_headers(quota)
        headers["Retry-After"] = retry_after_seconds(quota, container.clock.now())
        raise ApiError(
            429,
            CODE_DAILY_LIMIT,
            f"今日生成次数已达上限（{quota.limit} 次），额度将在 {quota.resets_at:%Y-%m-%d %H:%M} 重置",
            headers=headers,
        )

    request_payload = {
        "goal": payload.goal,
        "target_audience": payload.target_audience,
        "constraints": payload.constraints,
    }
    if payload.manual_inputs is not None:
        request_payload["manual_inputs"] = payload.manual_inputs.model_dump(mode="json")
    kind = "event" if event is not None else "manual"

    try:
        job = container.jobs.submit(
            session,
            principal=principal,
            kind=kind,
            event_id=event.id if event is not None else None,
            request_payload=request_payload,
        )
        session.commit()
    except Exception:
        # 额度 +1 与本事务同生共死：建任务失败就整体回滚，不留下「扣了额度却没有任务」的记录
        session.rollback()
        raise
    job_id = job.id

    if container.settings.ops_job_execution_mode == "inline":
        container.jobs.run(job_id)
    else:
        # 排队失败也要保证任务被执行：退化为同步执行，绝不留一个永远 queued 的任务
        try:
            background_tasks.add_task(container.jobs.run, job_id)
        except Exception:
            logger.exception("后台任务排队失败，改为同步执行 job_id=%s", job_id)
            container.jobs.run(job_id)

    return JSONResponse(
        status_code=202,
        content={"job_id": str(job_id), "status": JOB_QUEUED},
        headers=quota_headers(quota),
    )