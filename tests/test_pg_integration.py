"""真实 PostgreSQL 16 集成测试（需要 OPS_TEST_PG_URL，缺省跳过）。"""

from __future__ import annotations

import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.config import Settings
from app.container import build_container, create_schema
from app.db import Base, build_engine
from app.main import create_app
from app.repositories import quota as quota_repo
from tests.conftest import manual_body, post_generate

pytestmark = pytest.mark.pg


SCHEMA = os.environ.get("OPS_TEST_PG_SCHEMA", "clawhunt_2409")


def _url() -> str:
    url = os.environ.get("OPS_TEST_PG_URL")
    if not url:
        pytest.skip("未设置 OPS_TEST_PG_URL，跳过真实 PostgreSQL 用例")
    return url


@pytest.fixture(scope="module")
def pg() -> Settings:
    """在真实 PG 上建表，结束后清理。"""
    settings = Settings(
        database_url=_url(),
        iam_jwt_secret=os.environ["IAM_JWT_SECRET"],
        ops_job_execution_mode="inline",
    )
    engine = build_engine(settings.database_url)
    with engine.begin() as conn:
        conn.execute(text("create schema if not exists " + SCHEMA))
        conn.execute(text("set search_path to " + SCHEMA))
    Base.metadata.drop_all(engine)
    create_schema(engine)
    yield settings
    Base.metadata.drop_all(engine)
    engine.dispose()


def test_audit_columns_and_jsonb(pg: Settings):
    """审计列齐全，jsonb 生效。"""
    engine = build_engine(pg.database_url)
    try:
        with engine.connect() as conn:
            columns = {
                row[0]
                for row in conn.execute(
                    text(
                        "select column_name from information_schema.columns "
                        "where table_name = 'ops_generation_job' and table_schema = '" + SCHEMA + "'"
                    )
                )
            }
            assert {"id", "org_id", "site_id", "created_at", "created_by", "updated_at", "deleted_at"} <= columns
            kind = conn.execute(
                text(
                    "select data_type from information_schema.columns "
                    "where table_name = 'ops_event_plan_draft' "
                    "and column_name = 'plan' and table_schema = '" + SCHEMA + "'"
                )
            ).scalar_one()
            assert kind == "jsonb"
            version = conn.execute(text("select version()")).scalar_one()
            assert version.startswith("PostgreSQL 16")
    finally:
        engine.dispose()


def test_full_flow_on_postgres(pg: Settings, employees):
    """真实 PG 上跑完整链路：202 -> 草稿 -> succeeded。"""
    container = build_container(pg)
    app = create_app(pg, container=container)
    with TestClient(app) as client:
        resp = post_generate(client, employees["owner"], manual_body())
        assert resp.status_code == 202
        job_id = resp.json()["job_id"]
        status = client.get(f"/api/ops/jobs/{job_id}", headers=employees["owner"].headers).json()
    assert status["status"] == "succeeded"
    with container.session_factory() as session:
        row = session.execute(
            text("select review_status, jsonb_typeof(plan) from ops_event_plan_draft where job_id = :job"),
            {"job": job_id},
        ).one()
    assert row[0] == "pending_review"
    assert row[1] == "object"


def test_quota_last_slot_concurrency_on_postgres(pg: Settings):
    """真实 PG 并发抢最后 1 个额度：只允许一个成功（条件更新保证）。"""
    engine = build_engine(pg.database_url)
    org = uuid.UUID("11111111-1111-4111-8111-111111111111")
    day = datetime(2026, 3, 12, tzinfo=UTC).date()
    user = "user-concurrency"
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "insert into ops_daily_quota (id, org_id, site_id, created_at, created_by, updated_at, "
                    "user_id, quota_date, used_count, limit_snapshot) "
                    "values (:id, :org, null, now(), :user, now(), :user, :day, 19, 20)"
                ),
                {"id": str(uuid.uuid4()), "org": str(org), "user": user, "day": day},
            )
        from sqlalchemy.orm import sessionmaker

        factory = sessionmaker(bind=engine, expire_on_commit=False)

        def attempt() -> bool:
            session = factory()
            try:
                state = quota_repo.consume(
                    session,
                    org_id=org,
                    site_id=None,
                    user_id=user,
                    quota_date=day,
                    limit=20,
                    now=datetime.now(UTC),
                    resets_at=datetime(2026, 3, 13, tzinfo=UTC),
                )
                session.commit()
                return state.allowed
            finally:
                session.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [future.result() for future in [pool.submit(attempt), pool.submit(attempt)]]
        assert sorted(results) == [False, True]
        with engine.connect() as conn:
            used = conn.execute(
                text("select used_count from ops_daily_quota where user_id = :user and quota_date = :day"),
                {"user": user, "day": day},
            ).scalar_one()
        assert used == 20
    finally:
        engine.dispose()


def test_quota_admits_exactly_limit_under_21_threads(pg: Settings):
    """真实 PG 上 21 个线程同时抢 20 个额度：恰好 20 个成功、1 个被拒，used_count 停在 20。"""
    engine = build_engine(pg.database_url)
    org = uuid.UUID("22222222-2222-4222-8222-222222222222")
    day = datetime(2026, 3, 13, tzinfo=UTC).date()
    user = "user-21-threads"
    try:
        from sqlalchemy.orm import sessionmaker

        factory = sessionmaker(bind=engine, expire_on_commit=False)

        def attempt() -> bool:
            session = factory()
            try:
                state = quota_repo.consume(
                    session,
                    org_id=org,
                    site_id=None,
                    user_id=user,
                    quota_date=day,
                    limit=20,
                    now=datetime.now(UTC),
                    resets_at=datetime(2026, 3, 14, tzinfo=UTC),
                )
                session.commit()
                return state.allowed
            finally:
                session.close()

        with ThreadPoolExecutor(max_workers=21) as pool:
            futures = [pool.submit(attempt) for _ in range(21)]
            results = [future.result() for future in futures]
        assert results.count(True) == 20
        assert results.count(False) == 1
        with engine.connect() as conn:
            used = conn.execute(
                text("select used_count from ops_daily_quota where user_id = :user and quota_date = :day"),
                {"user": user, "day": day},
            ).scalar_one()
        assert used == 20
        with engine.connect() as conn:
            rows = conn.execute(
                text("select count(*) from ops_daily_quota where user_id = :user"),
                {"user": user},
            ).scalar_one()
        assert rows == 1
    finally:
        engine.dispose()

def test_claim_queued_allows_single_executor_on_postgres(pg: Settings):
    """真实 PG 上 8 个执行进程同时抢同一个 queued 任务：只有 1 个拿到执行权，attempt_count 为 1。"""
    engine = build_engine(pg.database_url)
    org = uuid.UUID("11111111-1111-4111-8111-111111111111")
    try:
        from sqlalchemy.orm import sessionmaker

        from app.repositories import jobs as jobs_repo

        factory = sessionmaker(bind=engine, expire_on_commit=False)
        with factory() as session:
            job = jobs_repo.create_job(
                session,
                org_id=org,
                site_id=None,
                created_by="user-claim",
                kind="manual",
                event_id=None,
                request_payload={"goal": "抢执行权"},
                now=datetime.now(UTC),
            )
            job_id = job.id
            session.commit()

        def attempt() -> bool:
            session = factory()
            try:
                won = jobs_repo.claim_queued(session, job_id=job_id, now=datetime.now(UTC))
                session.commit()
                return won
            finally:
                session.close()

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = [future.result() for future in [pool.submit(attempt) for _ in range(8)]]
        assert results.count(True) == 1                     # 只有一个执行者
        with factory() as session:
            row = jobs_repo.get_job(session, job_id)
            assert row.status == "running"
            assert row.attempt_count == 1
    finally:
        engine.dispose()
