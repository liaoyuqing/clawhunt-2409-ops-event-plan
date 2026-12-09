"""测试夹具：每个用例独立 SQLite 库 + 独立容器，令牌在运行时随机生成签名密钥。"""

from __future__ import annotations

import os
import secrets
import sys
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# 测试用签名密钥在进程内随机生成，不写入仓库与日志。
os.environ.setdefault("IAM_JWT_SECRET", secrets.token_urlsafe(36))

from app.config import Settings  # noqa: E402
from app.container import Container, build_container, create_schema  # noqa: E402
from app.main import create_app  # noqa: E402
from app.repositories import events as events_repo  # noqa: E402
from app.security.iam import issue_token  # noqa: E402

ORG_A = uuid.UUID("11111111-1111-4111-8111-111111111111")
ORG_B = uuid.UUID("44444444-4444-4444-8444-444444444444")
SITE_A = uuid.UUID("22222222-2222-4222-8222-222222222222")
SITE_B = uuid.UUID("33333333-3333-4333-8333-333333333333")


@dataclass(frozen=True, slots=True)
class Employee:
    """测试员工：令牌 + 身份声明。"""

    user_id: str
    token: str
    org_id: uuid.UUID
    site_id: uuid.UUID | None
    roles: tuple[str, ...]
    permissions: frozenset[str]

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """默认配置：临时 SQLite 库、默认 20 次/日上限。"""
    db_path = (tmp_path / "ops-test.db").as_posix()
    return Settings(
        database_url=f"sqlite+pysqlite:///{db_path}",
        iam_jwt_secret=os.environ["IAM_JWT_SECRET"],
        ops_job_execution_mode="background",
    )


@pytest.fixture
def app_factory(settings: Settings) -> Iterator[Callable[..., Any]]:
    """按需构造应用（可替换网关/时钟/额度上限），用于特殊分支用例。"""
    containers: list[Container] = []

    def _make(*, gateway=None, clock=None, outbound=None, **overrides: Any):
        cfg = settings.model_copy(update=overrides) if overrides else settings
        container = build_container(cfg, gateway=gateway, clock=clock, outbound=outbound)
        create_schema(container.engine)
        application = create_app(cfg, container=container)
        containers.append(container)
        return application

    yield _make
    for container in containers:
        container.engine.dispose()


@pytest.fixture
def app(app_factory):
    return app_factory()


@pytest.fixture
def container(app) -> Container:
    return app.state.container


@pytest.fixture
def client(app) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def employees(settings: Settings) -> dict[str, Employee]:
    """常规员工矩阵：本人、同 site 同事、site 主管、异 site 主管、异 org 主管、无权限者。"""

    def mint(
        user_id: str,
        *,
        org_id: uuid.UUID = ORG_A,
        site_id: uuid.UUID | None = SITE_A,
        roles: tuple[str, ...] = ("staff",),
        permissions: tuple[str, ...] = ("ops.use",),
    ) -> Employee:
        token = issue_token(
            secret=settings.iam_jwt_secret,
            user_id=user_id,
            org_id=org_id,
            site_id=site_id,
            roles=roles,
            permissions=permissions,
            issuer=settings.iam_jwt_issuer,
            audience=settings.iam_jwt_audience,
        )
        return Employee(user_id, token, org_id, site_id, tuple(roles), frozenset(permissions))

    return {
        "owner": mint("user-owner"),
        "colleague": mint("user-colleague"),
        "site_manager": mint("user-site-manager", roles=("staff", "site_manager")),
        "other_site_manager": mint("user-other-site-manager", site_id=SITE_B, roles=("staff", "site_manager")),
        "cross_org_manager": mint("user-cross-org", org_id=ORG_B, roles=("site_manager",)),
        "no_permission": mint("user-no-permission", permissions=()),
        # 能查任务但不能发起生成：用于 AC4 的数据范围用例
        "owner_without_ops_use": mint("user-owner-no-ops", permissions=()),
        # 站点主管但没有 ops.use：查询端点不得因缺该权限而 403
        "site_manager_without_ops_use": mint(
            "user-site-manager-no-ops", roles=("staff", "site_manager"), permissions=()
        ),
    }


def manual_body(**overrides: Any) -> dict[str, Any]:
    """一份合法的 manual_inputs 请求体（虚构数据）。"""
    body: dict[str, Any] = {
        "manual_inputs": {
            "event_title": "春季产业对接沙龙（虚构）",
            "event_type": "industry_salon",
            "start_at": "2026-03-12T09:30:00+08:00",
            "end_at": "2026-03-12T12:00:00+08:00",
            "venue_name": "会员空间 A 厅",
            "expected_attendees": 80,
            "speakers": ["嘉宾甲（虚构）", "嘉宾乙（虚构）"],
        },
        "goal": "让 30 家会员企业与 8 家资源方完成一轮高效对接",
        "target_audience": "会员企业负责人与产业资源方",
        "constraints": "场地只有半天，议程不得晚于 12:30 结束",
    }
    body.update(overrides)
    return body


def manual_inputs(**overrides: Any) -> dict[str, Any]:
    """只覆盖 manual_inputs 内部字段。"""
    body = manual_body()["manual_inputs"]
    body = dict(body)
    body.update(overrides)
    return body


@pytest.fixture
def seed_event(container: Container) -> Callable[..., uuid.UUID]:
    """写入一条活动快照，返回 id。"""

    def _seed(
        *,
        org_id: uuid.UUID = ORG_A,
        site_id: uuid.UUID | None = SITE_A,
        title: str = "年度会员峰会（虚构）",
        event_type: str = "annual_summit",
        start_at: datetime | None = datetime(2026, 5, 20, 9, 0, tzinfo=UTC),
        end_at: datetime | None = datetime(2026, 5, 20, 12, 0, tzinfo=UTC),
        venue_name: str | None = "会员空间主会场",
        expected_attendees: int | None = 120,
        speakers: list[str] | None = None,
    ) -> uuid.UUID:
        now = datetime.now(UTC)
        with container.session_factory() as session:
            event = events_repo.create_event(
                session,
                org_id=org_id,
                site_id=site_id,
                title=title,
                event_type=event_type,
                start_at=start_at,
                end_at=end_at,
                venue_name=venue_name,
                expected_attendees=expected_attendees,
                speakers=speakers if speakers is not None else ["嘉宾丙（虚构）"],
                created_by="user-owner",
                created_at=now,
            )
            session.commit()
            return event.id

    return _seed


def post_generate(client: TestClient, employee: Employee, body: dict[str, Any]):
    """调用生成接口。"""
    return client.post("/api/ops/event-plans/generate", json=body, headers=employee.headers)


def error_code(response) -> str | None:
    """取响应体里的 error.code。"""
    payload = response.json()
    return (payload.get("error") or {}).get("code")


def job_status(client: TestClient, employee: Employee, job_id: str):
    """查询任务状态。"""
    return client.get(f"/api/ops/jobs/{job_id}", headers=employee.headers)
