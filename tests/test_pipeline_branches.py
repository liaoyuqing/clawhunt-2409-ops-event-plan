"""生成管线分支：缺字段、网关异常、金额守卫、草稿落库与零发送。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.models import OpsEventPlanDraft
from app.repositories import drafts as drafts_repo
from app.services.gateway import FailingModelGateway, MoneyLeakingModelGateway, StubModelGateway
from app.services.outbound import RecordingOutboundChannel
from app.services.pipeline import PlanGuardError, PlanPipeline
from tests.conftest import job_status, manual_body, post_generate


def test_draft_goes_to_review_queue(client, employees, container):
    """成功生成后草稿处于待复核状态，且带上模型名。"""
    job_id = post_generate(client, employees["owner"], manual_body()).json()["job_id"]
    status = job_status(client, employees["owner"], job_id).json()
    assert status["status"] == "succeeded"
    with container.session_factory() as session:
        draft = drafts_repo.get_by_job(session, uuid.UUID(job_id))
    assert draft is not None
    assert draft.review_status == "pending_review"
    assert draft.model_name == "s5-gw-stub/plan-v1"
    assert str(draft.id) == status["draft_id"]
    assert draft.plan["plan_title"].endswith("活动执行方案")


def test_plan_has_no_money_fields(client, employees, container):
    """正常草稿不含金额类字段（递归检查键名）。"""
    job_id = post_generate(client, employees["owner"], manual_body()).json()["job_id"]
    with container.session_factory() as session:
        draft = drafts_repo.get_by_job(session, uuid.UUID(job_id))
    assert draft is not None
    PlanPipeline().assert_no_money_fields(draft.plan)


def test_recommended_missing_fields_are_reported(client, employees, seed_event):
    """只给 event_id 时，goal/target_audience/constraints 进入 missing_fields 但不阻断生成。"""
    event_id = seed_event()
    resp = post_generate(client, employees["owner"], {"event_id": str(event_id)})
    assert resp.status_code == 202
    payload = job_status(client, employees["owner"], resp.json()["job_id"]).json()
    assert payload["status"] == "succeeded"
    assert payload["missing_fields"] == ["goal", "target_audience", "constraints"]


def test_agenda_covers_full_window():
    """议程 4 段严格覆盖 09:30-12:00 的时间窗。"""
    from app.services.plan_context import PlanContext

    context = PlanContext(
        kind="manual",
        event_id=None,
        event_title="议程窗测试（虚构）",
        event_type="industry_salon",
        start_at=datetime(2026, 3, 12, 1, 30, tzinfo=UTC),
        end_at=datetime(2026, 3, 12, 4, 0, tzinfo=UTC),
        venue_name="会员空间 A 厅",
        expected_attendees=80,
        speakers=("嘉宾甲（虚构）",),
        goal=None,
        target_audience=None,
        constraints=None,
    )
    agenda = StubModelGateway().generate_event_plan(context).plan["agenda"]
    assert len(agenda) == 4
    assert agenda[0]["start_at"] == context.start_at.isoformat()
    assert agenda[-1]["end_at"] == context.end_at.isoformat()
    for previous, current in zip(agenda, agenda[1:], strict=False):
        assert previous["end_at"] == current["start_at"]
    assert agenda[1]["owner"] == "嘉宾甲（虚构）"


def test_gateway_failure_marks_job_failed(app_factory, employees):
    """网关异常 -> 任务 failed，错误码 OPS_JOB_FAILED，提示中文且不泄漏堆栈。"""
    with TestClient(app_factory(gateway=FailingModelGateway())) as scoped:
        job_id = post_generate(scoped, employees["owner"], manual_body()).json()["job_id"]
        payload = job_status(scoped, employees["owner"], job_id).json()
    assert payload["status"] == "failed"
    assert payload["error_code"] == "OPS_JOB_FAILED"
    assert payload["draft_id"] is None
    # 对外文案走白名单，异常类名与堆栈只留在服务端日志
    assert payload["error_message"] == "生成任务失败，未产出草稿，请稍后重试"
    assert "Traceback" not in payload["error_message"] and "RuntimeError" not in payload["error_message"]


def test_money_leaking_draft_is_blocked(app_factory, employees):
    """网关返回金额字段 -> 任务 failed + PLAN_MONEY_FIELD_REJECTED，不落草稿。"""
    with TestClient(app_factory(gateway=MoneyLeakingModelGateway())) as scoped:
        job_id = post_generate(scoped, employees["owner"], manual_body()).json()["job_id"]
        payload = job_status(scoped, employees["owner"], job_id).json()
    assert payload["status"] == "failed"
    assert payload["error_code"] == "PLAN_MONEY_FIELD_REJECTED"
    # 金额字段名与守卫原文不外泄，只给固定文案
    assert payload["error_message"] == "方案内容未通过校验，未产出草稿"
    assert "amount_cents" not in payload["error_message"]


@pytest.mark.parametrize(
    "plan",
    [
        {"objective": "ok", "budget": 1},
        {"objective": "ok", "nested": {"items": [{"费用": "100 元"}]}},
        {"objective": "ok", "quote": {"单价": 10}},
    ],
)
def test_money_guard_catches_nested_keys(plan):
    """金额守卫递归检查嵌套字典与列表。"""
    with pytest.raises(PlanGuardError):
        PlanPipeline().assert_no_money_fields(plan)


def test_clean_plan_passes_money_guard():
    """不含金额键名的方案通过守卫。"""
    PlanPipeline().assert_no_money_fields({"objective": "对接", "agenda": [{"topic": "分享"}]})


def test_nothing_is_sent_outbound(app_factory, employees):
    """全链路零外发：记录型通道调用次数必须为 0。"""
    recorder = RecordingOutboundChannel()
    with TestClient(app_factory(outbound=recorder)) as scoped:
        job_id = post_generate(scoped, employees["owner"], manual_body()).json()["job_id"]
        assert job_status(scoped, employees["owner"], job_id).json()["status"] == "succeeded"
    assert recorder.calls == []


def test_draft_is_single_per_job(client, employees, container):
    """重复执行同一任务不会产生第二份草稿（幂等保护）。"""
    from app.services.jobs import JobService

    job_id = post_generate(client, employees["owner"], manual_body()).json()["job_id"]
    service = JobService(
        container.session_factory,
        container.pipeline,
        container.gateway,
        container.clock,
    )
    service.run(uuid.UUID(job_id))
    with container.session_factory() as session:
        rows = session.execute(select(OpsEventPlanDraft)).scalars().all()
    assert len(rows) == 1


def test_unexpected_error_in_pipeline_still_lands_in_failed(client, employees, container, monkeypatch):
    """执行中抛未预期异常也必须落成终态，任务不能停在 running。"""

    def boom(session, job):
        raise RuntimeError("pipeline rebuilt")

    monkeypatch.setattr(container.pipeline, "build_context", boom)
    resp = post_generate(client, employees["owner"], manual_body())
    assert resp.status_code == 202
    payload = job_status(client, employees["owner"], resp.json()["job_id"]).json()
    assert payload["status"] == "failed"
    assert payload["error_code"] == "OPS_JOB_FAILED"
    assert payload["error_message"]


def test_stale_running_job_is_reaped_as_timeout(client, employees, container):
    """执行进程中断留下的 running 任务，查询时被回收为 OPS_JOB_TIMEOUT。"""
    from datetime import timedelta

    from app.repositories import jobs as jobs_repo

    job_id = post_generate(client, employees["owner"], manual_body()).json()["job_id"]
    with container.session_factory() as session:
        job = jobs_repo.get_job(session, uuid.UUID(job_id))
        job.status = "running"
        job.started_at = container.clock.now() - timedelta(hours=2)
        session.commit()

    assert container.jobs.reap_stale() == 1
    payload = job_status(client, employees["owner"], job_id).json()
    assert payload["status"] == "failed"
    assert payload["error_code"] == "OPS_JOB_TIMEOUT"


def test_reap_stale_is_idempotent_across_replicas(client, employees, container):
    """两个副本同时巡检：只有抢占者拿到 rowcount=1，第二次巡检回收 0 行、不覆盖已写终态。"""
    from datetime import timedelta

    from app.repositories import jobs as jobs_repo

    job_id = uuid.UUID(post_generate(client, employees["owner"], manual_body()).json()["job_id"])
    with container.session_factory() as session:
        job = jobs_repo.get_job(session, job_id)
        job.status = "running"
        job.started_at = container.clock.now() - timedelta(hours=2)
        session.commit()

    assert container.jobs.reap_stale() == 1                    # 副本 A 抢到
    with container.session_factory() as session:
        first_finished = jobs_repo.get_job(session, job_id).finished_at
    assert container.jobs.reap_stale() == 0                    # 副本 B 抢不到，行数 0
    with container.session_factory() as session:
        assert jobs_repo.get_job(session, job_id).finished_at == first_finished   # 终态未被改写

def test_scheduling_failure_falls_back_to_inline_run(app_factory, employees, monkeypatch):
    """后台排队失败时退化为同步执行：任务不会永远停在 queued。"""
    from starlette.background import BackgroundTasks

    app = app_factory()
    with TestClient(app) as scoped:
        box = app.state.container

        def broken_add_task(self, *args, **kwargs):
            raise RuntimeError("模拟排队失败")

        monkeypatch.setattr(BackgroundTasks, "add_task", broken_add_task)
        resp = post_generate(scoped, employees["owner"], manual_body())
        assert resp.status_code == 202
        payload = job_status(scoped, employees["owner"], resp.json()["job_id"]).json()
        assert payload["status"] == "succeeded"
        assert payload["draft_id"] is not None
        assert box is not None

