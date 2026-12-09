"""生成接口的入参校验（对应验收条款 1、2 及需求中的其余边界）。"""

from __future__ import annotations

import uuid

import pytest

from tests.conftest import error_code, job_status, manual_body, manual_inputs, post_generate

URL = "/api/ops/event-plans/generate"


def test_ac1_neither_source_returns_422(client, employees):
    """AC1：event_id 与 manual_inputs 都不传 -> 422。"""
    resp = client.post(URL, json={"goal": "只给了目标"}, headers=employees["owner"].headers)
    assert resp.status_code == 422
    assert error_code(resp) == "VALIDATION_ERROR"
    messages = " ".join(item["message"] for item in resp.json()["error"]["details"])
    assert "event_id" in messages and "manual_inputs" in messages


def test_both_sources_uses_event_id(client, employees, seed_event):
    """AC1 只要求「至少一个」：两个都给是合法请求，按 event_id 取值、manual_inputs 只入快照。"""
    event_id = seed_event()
    body = manual_body(event_id=str(event_id))
    resp = post_generate(client, employees["owner"], body)
    assert resp.status_code == 202
    payload = job_status(client, employees["owner"], resp.json()["job_id"]).json()
    assert payload["kind"] == "event"
    assert payload["event_id"] == str(event_id)


def test_ac2_end_at_before_start_returns_422(client, employees):
    """AC2 上半：end_at 早于 start_at -> 422。"""
    body = manual_body(manual_inputs=manual_inputs(end_at="2026-03-12T09:00:00+08:00"))
    resp = post_generate(client, employees["owner"], body)
    assert resp.status_code == 422
    assert "end_at 必须晚于 start_at" in " ".join(
        item["message"] for item in resp.json()["error"]["details"]
    )


def test_end_at_equals_start_at_returns_422(client, employees):
    """边界：本单范围要求「end_at 晚于 start_at」，等值（零时长）不满足「晚于」，同样 422。"""
    body = manual_body(manual_inputs=manual_inputs(end_at="2026-03-12T09:30:00+08:00"))
    resp = post_generate(client, employees["owner"], body)
    assert resp.status_code == 422
    assert "end_at 必须晚于 start_at" in " ".join(
        item["message"] for item in resp.json()["error"]["details"]
    )


def test_ac2_duration_over_twelve_hours_returns_422(client, employees):
    """AC2 下半：时长超过 12 小时（12:00:01）-> 422。"""
    body = manual_body(manual_inputs=manual_inputs(end_at="2026-03-12T21:30:01+08:00"))
    resp = post_generate(client, employees["owner"], body)
    assert resp.status_code == 422
    assert "不得超过 12 小时" in " ".join(
        item["message"] for item in resp.json()["error"]["details"]
    )


def test_duration_exactly_twelve_hours_is_accepted(client, employees):
    """边界：恰好 12 小时（09:30-21:30）应通过。"""
    body = manual_body(manual_inputs=manual_inputs(end_at="2026-03-12T21:30:00+08:00"))
    resp = post_generate(client, employees["owner"], body)
    assert resp.status_code == 202


@pytest.mark.parametrize("attendees", [0, 1001, -5])
def test_expected_attendees_out_of_range_returns_422(client, employees, attendees):
    """人数必须在 1-1000 之间。"""
    body = manual_body(manual_inputs=manual_inputs(expected_attendees=attendees))
    resp = post_generate(client, employees["owner"], body)
    assert resp.status_code == 422


@pytest.mark.parametrize("attendees", [1, 1000])
def test_expected_attendees_bounds_are_accepted(client, employees, attendees):
    """人数边界 1 与 1000 应通过。"""
    body = manual_body(manual_inputs=manual_inputs(expected_attendees=attendees))
    resp = post_generate(client, employees["owner"], body)
    assert resp.status_code == 202


def test_event_type_outside_enum_returns_422(client, employees):
    """event_type 只允许 5 种枚举。"""
    body = manual_body(manual_inputs=manual_inputs(event_type="product_launch"))
    resp = post_generate(client, employees["owner"], body)
    assert resp.status_code == 422
    message = " ".join(item["message"] for item in resp.json()["error"]["details"])
    assert "5 种枚举" in message
    for code in ("industry_salon", "investment_roadshow", "policy_briefing", "enterprise_visit", "annual_summit"):
        assert code in message


@pytest.mark.parametrize(
    "event_type",
    ["industry_salon", "investment_roadshow", "policy_briefing", "enterprise_visit", "annual_summit"],
)
def test_all_five_event_types_are_accepted(client, employees, event_type):
    """5 种枚举逐个验证可生成。"""
    body = manual_body(manual_inputs=manual_inputs(event_type=event_type))
    assert post_generate(client, employees["owner"], body).status_code == 202


def test_constraints_over_300_chars_returns_422(client, employees):
    """constraints 上限 300 字；301 字必须拒绝。"""
    body = manual_body(constraints="约" * 301)
    resp = post_generate(client, employees["owner"], body)
    assert resp.status_code == 422


def test_constraints_exactly_300_chars_is_accepted(client, employees):
    """边界：恰好 300 字应通过。"""
    body = manual_body(constraints="约" * 300)
    assert post_generate(client, employees["owner"], body).status_code == 202


def test_naive_datetime_returns_422(client, employees):
    """时间必须带时区，避免跨时区误判时长。"""
    body = manual_body(manual_inputs=manual_inputs(start_at="2026-03-12T09:30:00", end_at="2026-03-12T12:00:00"))
    resp = post_generate(client, employees["owner"], body)
    assert resp.status_code == 422


def test_too_many_speakers_returns_422(client, employees):
    """嘉宾名单上限 20 人。"""
    body = manual_body(manual_inputs=manual_inputs(speakers=[f"嘉宾{index}号" for index in range(21)]))
    resp = post_generate(client, employees["owner"], body)
    assert resp.status_code == 422


def test_unknown_field_in_manual_inputs_returns_422(client, employees):
    """未知字段直接拒绝，避免拼写错误被静默忽略。"""
    body = manual_body(manual_inputs=manual_inputs(venue_capacity=200))
    resp = post_generate(client, employees["owner"], body)
    assert resp.status_code == 422


def test_event_id_not_found_returns_404(client, employees):
    """event_id 不存在（或不属于本站点）时 404，不建任务。"""
    body = {"event_id": str(uuid.uuid4()), "goal": "资源对接"}
    resp = post_generate(client, employees["owner"], body)
    assert resp.status_code == 404
    assert error_code(resp) == "EVENT_NOT_FOUND"


def test_event_in_other_site_is_not_visible(client, employees, seed_event):
    """跨站点活动按不存在处理，避免越权读取。"""
    from tests.conftest import SITE_B

    event_id = seed_event(site_id=SITE_B)
    resp = post_generate(client, employees["owner"], {"event_id": str(event_id)})
    assert resp.status_code == 404
    assert error_code(resp) == "EVENT_NOT_FOUND"


def test_missing_ops_use_permission_returns_403(client, employees):
    """没有 ops.use 权限的员工不能调用。"""
    resp = post_generate(client, employees["no_permission"], manual_body())
    assert resp.status_code == 403
    assert error_code(resp) == "OPS_PERMISSION_DENIED"


def test_missing_token_returns_401(client):
    """不带头 -> 401。"""
    resp = client.post(URL, json=manual_body())
    assert resp.status_code == 401
    assert error_code(resp) == "UNAUTHENTICATED"


def test_tampered_token_returns_401(client, employees):
    """改签名首字符 -> 签名校验失败 -> 401。"""
    head, payload, signature = employees["owner"].token.split(".")
    tampered_signature = ("b" if signature[0] != "b" else "c") + signature[1:]
    tampered = ".".join([head, payload, tampered_signature])
    resp = client.post(URL, json=manual_body(), headers={"Authorization": f"Bearer {tampered}"})
    assert resp.status_code == 401
    assert error_code(resp) == "UNAUTHENTICATED"


def test_expired_token_returns_401(client, settings, employees):
    """过期令牌 -> 401。"""
    from app.security.iam import issue_token

    token = issue_token(
        secret=settings.iam_jwt_secret,
        user_id="user-expired",
        org_id=employees["owner"].org_id,
        site_id=employees["owner"].site_id,
        permissions=("ops.use",),
        issuer=settings.iam_jwt_issuer,
        audience=settings.iam_jwt_audience,
        ttl_seconds=-60,
    )
    resp = client.post(URL, json=manual_body(), headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 401


def test_valid_request_returns_202_with_quota_headers(client, employees):
    """合法请求 -> 202 {job_id, status}，并带额度响应头。"""
    resp = post_generate(client, employees["owner"], manual_body())
    assert resp.status_code == 202
    body = resp.json()
    assert set(body) == {"job_id", "status"}
    assert body["status"] == "queued"
    uuid.UUID(body["job_id"])
    assert resp.headers["X-Ops-Quota-Limit"] == "20"
    assert resp.headers["X-Ops-Quota-Remaining"] == "19"


def test_generated_job_reaches_succeeded(client, employees):
    """后台任务执行后状态变为 succeeded 并给出 draft_id。"""
    job_id = post_generate(client, employees["owner"], manual_body()).json()["job_id"]
    resp = client.get(f"/api/ops/jobs/{job_id}", headers=employees["owner"].headers)
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["status"] == "succeeded"
    assert payload["draft_id"] is not None
    assert payload["error_message"] is None
    assert payload["kind"] == "manual"


def test_event_based_request_uses_event_snapshot(client, employees, seed_event, container):
    """event_id 分支：方案标题取自活动快照。"""
    from app.repositories import drafts as drafts_repo

    event_id = seed_event()
    resp = post_generate(client, employees["owner"], {"event_id": str(event_id), "goal": "完成会员招募"})
    assert resp.status_code == 202
    job_id = resp.json()["job_id"]
    status = client.get(f"/api/ops/jobs/{job_id}", headers=employees["owner"].headers).json()
    assert status["kind"] == "event"
    assert status["status"] == "succeeded"
    import uuid as uuid_module

    with container.session_factory() as session:
        draft = drafts_repo.get_by_job(session, uuid_module.UUID(job_id))
        assert draft is not None
        assert draft.plan["plan_title"].startswith("年度会员峰会")
        assert draft.plan["objective"] == "完成会员招募"


@pytest.mark.parametrize("field", ["goal", "target_audience"])
def test_plan_text_field_over_300_chars_returns_422(client, employees, field):
    """goal / target_audience 与 constraints 同一上限：301 字必须拒绝。"""
    body = manual_body(**{field: "约" * 301})
    resp = post_generate(client, employees["owner"], body)
    assert resp.status_code == 422
    assert error_code(resp) == "VALIDATION_ERROR"


@pytest.mark.parametrize("field", ["goal", "target_audience"])
def test_plan_text_field_exactly_300_chars_is_accepted(client, employees, field):
    """边界：恰好 300 字应通过。"""
    body = manual_body(**{field: "约" * 300})
    resp = post_generate(client, employees["owner"], body)
    assert resp.status_code == 202
