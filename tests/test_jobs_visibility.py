"""任务查询的可见性（AC4）与响应契约。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select

from app.constants import CODE_JOB_NOT_FOUND
from app.models import OpsGenerationJob
from app.repositories import jobs as jobs_repo
from tests.conftest import error_code, job_status, manual_body, post_generate


def _create_job_row(container, employee) -> str:
    """绕过 HTTP，直接为指定员工写一行 queued 任务（用于不需要 ops.use 的查询用例）。"""
    with container.session_factory() as session:
        job = jobs_repo.create_job(
            session,
            org_id=employee.org_id,
            site_id=employee.site_id,
            created_by=employee.user_id,
            kind="manual",
            event_id=None,
            request_payload={"goal": "自查任务"},
            now=datetime.now(UTC),
        )
        session.commit()
        return str(job.id)


def _create_job(client, employee) -> str:
    """用指定员工建一个生成任务，返回 job_id。"""
    resp = post_generate(client, employee, manual_body())
    assert resp.status_code == 202, resp.text
    return resp.json()["job_id"]


def test_owner_can_read_job(client, employees):
    """本人可查，字段齐全。"""
    job_id = _create_job(client, employees["owner"])
    resp = job_status(client, employees["owner"], job_id)
    assert resp.status_code == 200
    payload = resp.json()
    assert set(payload) >= {
        "job_id",
        "status",
        "draft_id",
        "missing_fields",
        "error_message",
        "error_code",
        "kind",
        "event_id",
        "created_at",
        "updated_at",
        "finished_at",
    }
    assert payload["job_id"] == job_id


def test_ac4_other_employee_gets_404(client, employees):
    """AC4：其他员工（同站点同事）查询他人任务 -> 404。"""
    job_id = _create_job(client, employees["owner"])
    resp = job_status(client, employees["colleague"], job_id)
    assert resp.status_code == 404
    assert error_code(resp) == CODE_JOB_NOT_FOUND


def test_ac4_404_is_indistinguishable_from_missing_job(client, employees):
    """AC4 补充：无权查看与不存在返回完全相同的 404，避免探测任务是否存在。"""
    job_id = _create_job(client, employees["owner"])
    forbidden = job_status(client, employees["colleague"], job_id)
    missing = job_status(client, employees["colleague"], str(uuid.uuid4()))
    assert forbidden.status_code == missing.status_code == 404
    assert forbidden.json() == missing.json()
    assert forbidden.json()["error"]["message"] == "任务不存在或无权查看"


def test_malformed_job_id_returns_422(client, employees):
    """非 UUID 的 job_id 属于入参格式错误 -> 422（与「不存在」区分）。"""
    resp = client.get("/api/ops/jobs/not-a-uuid", headers=employees["owner"].headers)
    assert resp.status_code == 422
    assert error_code(resp) == "VALIDATION_ERROR"


def test_site_supervisor_can_read_job(client, employees):
    """同站点主管可查看本站点同事的任务。"""
    job_id = _create_job(client, employees["owner"])
    resp = job_status(client, employees["site_manager"], job_id)
    assert resp.status_code == 200


def test_other_site_supervisor_gets_404(client, employees):
    """异站点主管不可查看。"""
    job_id = _create_job(client, employees["owner"])
    resp = job_status(client, employees["other_site_manager"], job_id)
    assert resp.status_code == 404


def test_cross_org_supervisor_gets_404(client, employees):
    """异组织主管即使站点 ID 相同也不可查看。"""
    job_id = _create_job(client, employees["owner"])
    resp = job_status(client, employees["cross_org_manager"], job_id)
    assert resp.status_code == 404


def test_site_supervisor_without_ops_use_can_still_read_job(client, employees, container):
    """AC4 关键边界：站点主管即使没有 ops.use，也能查到本 site 的任务。

    ops.use 只决定能否「发起」生成；若把它加在查询端点上，没有该权限的站点主管
    就查不了自己站点的任务，与工单「本人或本站主管可见」的口径冲突。
    """
    job_id = _create_job_row(container, employees["owner"])
    supervisor = employees["site_manager_without_ops_use"]
    resp = job_status(client, supervisor, job_id)
    assert resp.status_code == 200
    assert resp.json()["job_id"] == job_id

    # 同一身份查同站普通同事的任务也允许（本站主管口径）
    peer_id = _create_job_row(container, employees["colleague"])
    assert job_status(client, supervisor, peer_id).status_code == 200

def test_query_does_not_require_ops_permission(client, employees, container):
    """AC4：查询端点只认数据范围，不校验 ops.use。

    `ops.use` 决定能否**发起**生成（POST）；没有该权限的员工查他人任务应得 404（数据范围），
    查自己的任务应 200，而不是被权限挡住一律 403。
    """
    job_id = _create_job(client, employees["owner"])
    other = job_status(client, employees["owner_without_ops_use"], job_id)
    assert other.status_code == 404 and error_code(other) == "JOB_NOT_FOUND"

    # 同一个人自己的任务：直接写一行任务记录（生成本身需要 ops.use，这里只验查询范围）
    own_id = _create_job_row(container, employees["owner_without_ops_use"])
    mine = job_status(client, employees["owner_without_ops_use"], own_id)
    assert mine.status_code == 200 and mine.json()["job_id"] == own_id


def test_unknown_error_code_falls_back_to_generic_chinese_message(client, employees, container):
    """白名单以外的错误码：统一回固定中文兜底话术，不透出库内原文。"""
    job_id = _create_job_row(container, employees["owner"])
    with container.session_factory() as session:
        job = session.get(OpsGenerationJob, uuid.UUID(job_id))
        job.status, job.error_code = "failed", "OPS_SOMETHING_NEW"
        job.error_message = "Traceback: connect to internal queue endpoint failed"
        session.commit()
    payload = job_status(client, employees["owner"], job_id).json()
    assert payload["error_code"] == "OPS_SOMETHING_NEW"
    assert payload["error_message"] == "生成未完成，请稍后重试"
    assert "Traceback" not in payload["error_message"]

def test_error_message_is_never_the_raw_internal_text(client, employees, container):
    """失败任务的 error_message 只回白名单文案，不把库里原文透给调用方。"""
    job_id = _create_job_row(container, employees["owner"])
    with container.session_factory() as session:
        job = session.get(OpsGenerationJob, uuid.UUID(job_id))
        job.status, job.error_code = "failed", "OPS_JOB_FAILED"
        job.error_message = "psycopg.OperationalError: password authentication failed for user \"ops\""
        session.commit()
    payload = job_status(client, employees["owner"], job_id).json()
    assert payload["error_code"] == "OPS_JOB_FAILED"
    assert "password" not in payload["error_message"] and "psycopg" not in payload["error_message"]
    assert payload["error_message"] == "生成任务失败，未产出草稿，请稍后重试"


def test_job_query_requires_token(client, employees):
    """不带令牌 -> 401。"""
    job_id = _create_job(client, employees["owner"])
    resp = client.get(f"/api/ops/jobs/{job_id}")
    assert resp.status_code == 401


def test_soft_deleted_job_returns_404(client, employees, container):
    """软删除的任务按不存在处理。"""
    job_id = _create_job(client, employees["owner"])
    with container.session_factory() as session:
        job = session.execute(
            select(OpsGenerationJob).where(OpsGenerationJob.id == uuid.UUID(job_id))
        ).scalar_one()
        job.deleted_at = datetime.now(UTC)
        session.commit()
    resp = job_status(client, employees["owner"], job_id)
    assert resp.status_code == 404
    assert error_code(resp) == CODE_JOB_NOT_FOUND


def test_needs_input_job_reports_missing_fields(client, employees, seed_event):
    """活动缺关键信息时任务为 needs_input，并给出缺失字段与中文提示。"""
    event_id = seed_event(title="")
    resp = post_generate(client, employees["owner"], {"event_id": str(event_id)})
    assert resp.status_code == 202
    job_id = resp.json()["job_id"]
    payload = job_status(client, employees["owner"], job_id).json()
    assert payload["status"] == "needs_input"
    assert "title" in payload["missing_fields"]
    assert payload["draft_id"] is None
    # error_message 走白名单固定文案：缺哪些字段由 missing_fields 给出，不回显内部细节
    assert payload["error_message"] == "输入信息不完整，请按 missing_fields 补全后重新提交"
    assert "title" not in payload["error_message"]
