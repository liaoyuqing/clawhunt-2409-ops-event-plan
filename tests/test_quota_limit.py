"""每日生成额度（AC3）：第 21 次返回 429 且 error.code 为 OPS_DAILY_LIMIT。"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.clock import FixedClock
from app.models import OpsDailyQuota
from tests.conftest import error_code, manual_body, post_generate

# 2026-03-12 02:00 UTC = 10:00 Asia/Shanghai，稳定落在同一额度自然日
DAY1 = datetime(2026, 3, 12, 2, 0, tzinfo=UTC)
DAY2 = datetime(2026, 3, 13, 2, 0, tzinfo=UTC)


def test_ac3_21st_generation_returns_429(client, employees, container):
    """AC3：同一员工当日前 20 次 202，第 21 次 429 + OPS_DAILY_LIMIT。"""
    for index in range(20):
        resp = post_generate(client, employees["owner"], manual_body())
        assert resp.status_code == 202, f"第 {index + 1} 次应通过，实际 {resp.status_code}: {resp.text}"
        assert resp.headers["X-Ops-Quota-Remaining"] == str(19 - index)
    blocked = post_generate(client, employees["owner"], manual_body())
    assert blocked.status_code == 429
    assert error_code(blocked) == "OPS_DAILY_LIMIT"
    assert blocked.headers["X-Ops-Quota-Remaining"] == "0"
    assert int(blocked.headers["Retry-After"]) > 0
    assert "上限" in blocked.json()["error"]["message"]
    with container.session_factory() as session:
        quota = session.execute(select(OpsDailyQuota)).scalars().one()
        assert quota.used_count == 20
        assert quota.limit_snapshot == 20


def test_rejected_request_does_not_create_job(client, employees, container):
    """被限流的请求不产生任务行。"""
    from app.models import OpsGenerationJob

    for _ in range(20):
        assert post_generate(client, employees["owner"], manual_body()).status_code == 202
    assert post_generate(client, employees["owner"], manual_body()).status_code == 429
    with container.session_factory() as session:
        assert len(session.execute(select(OpsGenerationJob)).scalars().all()) == 20


def test_quota_is_per_user(client, employees):
    """额度按人隔离：同事不受本人耗尽影响。"""
    for _ in range(20):
        assert post_generate(client, employees["owner"], manual_body()).status_code == 202
    assert post_generate(client, employees["owner"], manual_body()).status_code == 429
    assert post_generate(client, employees["colleague"], manual_body()).status_code == 202


def test_quota_resets_on_next_day(app_factory, employees):
    """跨自然日自动重置：次日首次调用恢复可用额度。"""
    with TestClient(app_factory(clock=FixedClock(DAY1))) as first:
        for _ in range(20):
            assert post_generate(first, employees["owner"], manual_body()).status_code == 202
        assert post_generate(first, employees["owner"], manual_body()).status_code == 429
    with TestClient(app_factory(clock=FixedClock(DAY2))) as second:
        resp = post_generate(second, employees["owner"], manual_body())
        assert resp.status_code == 202
        assert resp.headers["X-Ops-Quota-Remaining"] == "19"


def test_daily_limit_is_configurable(app_factory, employees):
    """限额来自配置：调成 3 后第 4 次即 429（验证不是硬编码）。"""
    with TestClient(app_factory(clock=FixedClock(DAY1), ops_daily_limit=3)) as scoped:
        for _ in range(3):
            assert post_generate(scoped, employees["owner"], manual_body()).status_code == 202
        blocked = post_generate(scoped, employees["owner"], manual_body())
        assert blocked.status_code == 429
        assert error_code(blocked) == "OPS_DAILY_LIMIT"
