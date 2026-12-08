"""任务查询的可见性（AC4）与响应契约。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select

from app.constants import CODE_JOB_NOT_FOUND
from app.models import OpsGenerationJob
from tests.conftest import error_code, job_status, manual_body, post_generate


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


def test_employee_without_ops_permission_gets_404_not_403(client, employees):
    """查自己的任务只要求登录：无 ops.use 的员工查他人任务仍是 404（保持 AC4 口径）。"""
    job_id = _create_job(client, employees["owner"])
    resp = job_status(client, employees["no_permission"], job_id)
    assert resp.status_code == 404
    assert error_code(resp) == CODE_JOB_NOT_FOUND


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
    assert "补全后可重新提交生成" in payload["error_message"]
