"""任务编排：创建任务、驱动生成管线、写回状态。"""

from __future__ import annotations

import logging
import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from app.clock import Clock
from app.constants import (
    CODE_JOB_FAILED,
    CODE_JOB_TIMEOUT,
    CODE_MONEY_FIELD,
    JOB_FAILED,
    JOB_NEEDS_INPUT,
    JOB_QUEUED,
    JOB_RUNNING,
    JOB_STALE_SECONDS,
    JOB_SUCCEEDED,
)
from app.models import OpsGenerationJob
from app.repositories import drafts as drafts_repo
from app.repositories import jobs as jobs_repo
from app.security.iam import Principal
from app.services.gateway import ModelGatewayPort
from app.services.pipeline import PlanGuardError, PlanPipeline

logger = logging.getLogger(__name__)


class JobService:
    """生成任务的生命周期。任务执行与请求线程解耦，独立会话提交。"""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        pipeline: PlanPipeline,
        gateway: ModelGatewayPort,
        clock: Clock,
    ) -> None:
        self.session_factory = session_factory
        self.pipeline = pipeline
        self.gateway = gateway
        self.clock = clock

    def submit(
        self,
        session: Session,
        *,
        principal: Principal,
        kind: str,
        event_id: uuid.UUID | None,
        request_payload: dict[str, Any],
    ) -> OpsGenerationJob:
        """在调用方事务内建任务行（与额度占用同一事务提交）。"""
        return jobs_repo.create_job(
            session,
            org_id=principal.org_id,
            site_id=principal.site_id,
            created_by=principal.user_id,
            kind=kind,
            event_id=event_id,
            request_payload=request_payload,
            now=self.clock.now(),
        )

    def run(self, job_id: uuid.UUID) -> None:
        """执行一次生成；任何分支都会把状态写回任务行。"""
        session = self.session_factory()
        try:
            job = jobs_repo.get_job(session, job_id)
            if job is None or job.status != JOB_QUEUED:
                return
            now = self.clock.now()
            job.status = JOB_RUNNING
            job.started_at = now
            job.updated_at = now
            job.attempt_count = (job.attempt_count or 0) + 1
            session.commit()

            try:
                self._execute(session, job)
            except Exception:  # 任何未预期异常都必须落成终态，避免任务永久停在 running
                # 细节只进服务端日志；返回给调用方的文案不含异常类名与堆栈
                logger.exception("生成任务异常中断 job_id=%s", job_id)
                self._fail(session, job, CODE_JOB_FAILED, "生成任务异常中断，未产出草稿，请重新提交")
        finally:
            session.close()

    def _execute(self, session: Session, job: OpsGenerationJob) -> None:
        """把 queued 任务推进到终态；异常由 run() 兜底成 failed。"""

        resolution = self.pipeline.build_context(session, job)
        if resolution.error_code:
            self._fail(session, job, resolution.error_code, resolution.error_message or "生成失败")
            return
        if resolution.blocking_missing:
            finished = self.clock.now()
            job.status = JOB_NEEDS_INPUT
            job.missing_fields = resolution.missing_fields
            job.error_code = None
            job.error_message = (
                "活动缺少关键信息（" + "、".join(resolution.blocking_missing) + "），补全后可重新提交生成"
            )
            job.finished_at = finished
            job.updated_at = finished
            session.commit()
            return

        assert resolution.context is not None
        try:
            draft = self.gateway.generate_event_plan(resolution.context)
        except Exception as exc:  # 网关异常统一转成任务失败，不向调用方泄漏堆栈
            self._fail(
                session,
                job,
                CODE_JOB_FAILED,
                f"生成服务调用失败（{type(exc).__name__}），未产出草稿，请稍后重试",
            )
            return

        try:
            self.pipeline.assert_no_money_fields(draft.plan)
        except PlanGuardError as exc:
            self._fail(session, job, CODE_MONEY_FIELD, str(exc))
            return

        finished = self.clock.now()
        plan = self.pipeline.decorate(draft.plan, resolution.missing_fields)
        row = drafts_repo.add_draft(
            session,
            job_id=job.id,
            org_id=job.org_id,
            site_id=job.site_id,
            created_by=job.created_by,
            plan=plan,
            model_name=draft.model,
            now=finished,
        )
        job.draft_id = row.id
        job.status = JOB_SUCCEEDED
        job.missing_fields = resolution.missing_fields
        job.error_code = None
        job.error_message = None
        job.finished_at = finished
        job.updated_at = finished
        session.commit()

    def reap_stale(self, *, stale_seconds: int = JOB_STALE_SECONDS) -> int:
        """回收执行进程中断留下的 running 任务，返回被回收的行数。"""
        session = self.session_factory()
        try:
            cutoff = self.clock.now() - timedelta(seconds=stale_seconds)
            stale = jobs_repo.list_stale_running(session, cutoff=cutoff)
            for job in stale:
                job.status = JOB_FAILED
                job.error_code = CODE_JOB_TIMEOUT
                job.error_message = "生成任务超时未完成（执行进程中断），请重新提交生成请求"
                job.finished_at = self.clock.now()
                job.updated_at = job.finished_at
            session.commit()
            return len(stale)
        finally:
            session.close()

    def _fail(self, session: Session, job: OpsGenerationJob, code: str, message: str) -> None:
        finished = self.clock.now()
        job.status = JOB_FAILED
        job.error_code = code
        job.error_message = message
        job.finished_at = finished
        job.updated_at = finished
        session.commit()
