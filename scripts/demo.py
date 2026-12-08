"""本地演示：手工输入生成、活动快照生成、额度耗尽与越权查询。"""

from __future__ import annotations

import os
import secrets
import sys
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("IAM_JWT_SECRET", secrets.token_urlsafe(36))

from fastapi.testclient import TestClient  # noqa: E402

from app.config import Settings  # noqa: E402
from app.container import build_container, create_schema  # noqa: E402
from app.main import create_app  # noqa: E402
from app.repositories import events as events_repo  # noqa: E402
from app.security.iam import issue_token  # noqa: E402

ORG = uuid.UUID("11111111-1111-4111-8111-111111111111")
SITE = uuid.UUID("22222222-2222-4222-8222-222222222222")


def _token(settings: Settings, user_id: str) -> str:
    return issue_token(
        secret=settings.iam_jwt_secret,
        user_id=user_id,
        org_id=ORG,
        site_id=SITE,
        permissions=("ops.use",),
        issuer=settings.iam_jwt_issuer,
        audience=settings.iam_jwt_audience,
    )


def main() -> int:
    workdir = Path(tempfile.mkdtemp(prefix="ops-demo-"))
    settings = Settings(
        database_url=f"sqlite+pysqlite:///{(workdir / 'demo.db').as_posix()}",
        iam_jwt_secret=os.environ["IAM_JWT_SECRET"],
        ops_job_execution_mode="inline",
    )
    container = build_container(settings)
    create_schema(container.engine)
    app = create_app(settings, container=container)
    owner = {"Authorization": f"Bearer {_token(settings, 'user-demo-owner')}"}
    peer = {"Authorization": f"Bearer {_token(settings, 'user-demo-peer')}"}

    with container.session_factory() as session:
        event = events_repo.create_event(
            session,
            org_id=ORG,
            site_id=SITE,
            title="年度会员峰会（虚构）",
            event_type="annual_summit",
            start_at=datetime(2026, 5, 20, 1, 0, tzinfo=UTC),
            end_at=datetime(2026, 5, 20, 5, 0, tzinfo=UTC),
            venue_name="会员空间主会场",
            expected_attendees=120,
            speakers=["嘉宾丙（虚构）"],
            created_by="user-demo-owner",
            created_at=datetime.now(UTC),
        )
        session.commit()
        event_id = str(event.id)

    manual_body = {
        "manual_inputs": {
            "event_title": "春季产业对接沙龙（虚构）",
            "event_type": "industry_salon",
            "start_at": "2026-03-12T09:30:00+08:00",
            "end_at": "2026-03-12T12:00:00+08:00",
            "venue_name": "会员空间 A 厅",
            "expected_attendees": 80,
            "speakers": ["嘉宾甲（虚构）"],
        },
        "goal": "让 30 家会员企业与 8 家资源方完成一轮高效对接",
        "target_audience": "会员企业负责人与产业资源方",
        "constraints": "场地只有半天，议程不得晚于 12:30 结束",
    }

    with TestClient(app) as client:
        created = client.post("/api/ops/event-plans/generate", json=manual_body, headers=owner)
        job_id = created.json()["job_id"]
        print(f"[1] 手工输入提交 -> {created.status_code} status={created.json()['status']} job={job_id}")
        print(f"    剩余额度响应头 X-Ops-Quota-Remaining={created.headers['X-Ops-Quota-Remaining']}")
        detail = client.get(f"/api/ops/jobs/{job_id}", headers=owner).json()
        print(f"[2] 轮询任务 -> status={detail['status']} draft_id={detail['draft_id']}")
        event_job = client.post(
            "/api/ops/event-plans/generate", json={"event_id": event_id}, headers=owner
        ).json()
        event_detail = client.get(f"/api/ops/jobs/{event_job['job_id']}", headers=owner).json()
        print(
            f"[3] 活动快照生成 -> status={event_detail['status']} "
            f"missing_fields={event_detail['missing_fields']}"
        )
        forbidden = client.get(f"/api/ops/jobs/{job_id}", headers=peer)
        print(f"[4] 其他员工查询他人任务 -> {forbidden.status_code} code={forbidden.json()['error']['code']}")
        for _ in range(18):
            client.post("/api/ops/event-plans/generate", json=manual_body, headers=owner)
        limited = client.post("/api/ops/event-plans/generate", json=manual_body, headers=owner)
        print(
            f"[5] 当日第 21 次提交 -> {limited.status_code} "
            f"code={limited.json()['error']['code']} Retry-After={limited.headers['Retry-After']}s"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
