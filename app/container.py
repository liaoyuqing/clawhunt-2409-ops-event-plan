"""应用容器：把配置、引擎、服务装配在一起，测试可按需替换端口实现。"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.clock import Clock, SystemClock
from app.config import Settings
from app.db import Base, build_engine, build_session_factory
from app.security.iam import HmacTokenVerifier, TokenVerifier
from app.services.gateway import ModelGatewayPort, StubModelGateway
from app.services.jobs import JobService
from app.services.outbound import OutboundChannel, RecordingOutboundChannel
from app.services.pipeline import PlanPipeline
from app.services.quota import DailyQuotaService


@dataclass(slots=True)
class Container:
    """一次应用实例的全部依赖。"""

    settings: Settings
    engine: Engine
    session_factory: sessionmaker[Session]
    verifier: TokenVerifier
    clock: Clock
    gateway: ModelGatewayPort
    pipeline: PlanPipeline
    quota: DailyQuotaService
    jobs: JobService
    outbound: OutboundChannel


def build_container(
    settings: Settings,
    *,
    gateway: ModelGatewayPort | None = None,
    clock: Clock | None = None,
    outbound: OutboundChannel | None = None,
) -> Container:
    """按配置装配容器；三个可选端口用于测试与故障演练替换。"""
    engine = build_engine(settings.database_url, settings.sql_echo)
    session_factory = build_session_factory(engine)
    pipeline = PlanPipeline()
    gateway = gateway or StubModelGateway()
    clock = clock or SystemClock()
    quota = DailyQuotaService(
        limit=settings.ops_daily_limit,
        tz=settings.quota_tz,
        clock=clock,
    )
    jobs = JobService(
        session_factory=session_factory,
        pipeline=pipeline,
        gateway=gateway,
        clock=clock,
    )
    verifier = HmacTokenVerifier(
        secret=settings.iam_jwt_secret,
        issuer=settings.iam_jwt_issuer,
        audience=settings.iam_jwt_audience,
        leeway_seconds=settings.iam_jwt_leeway_seconds,
    )
    return Container(
        settings=settings,
        engine=engine,
        session_factory=session_factory,
        verifier=verifier,
        clock=clock,
        gateway=gateway,
        pipeline=pipeline,
        quota=quota,
        jobs=jobs,
        outbound=outbound or RecordingOutboundChannel(),
    )


def create_schema(engine: Engine) -> None:
    """本地开发/测试建表。生产走 Alembic 迁移（migrations/）。"""
    from app import models  # noqa: F401  确保模型已注册到 Base.metadata

    Base.metadata.create_all(engine)
