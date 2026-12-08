"""数据库引擎、会话与会话依赖。"""

from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import MetaData, create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from starlette.requests import Request

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def build_engine(database_url: str, echo: bool = False) -> Engine:
    """按 URL 建引擎；SQLite 需要放开线程检查以便 FastAPI 线程池使用。"""
    kwargs: dict[str, object] = {"echo": echo, "pool_pre_ping": True, "future": True}
    if database_url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    return create_engine(database_url, **kwargs)


def build_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)


def get_session(request: Request) -> Iterator[Session]:
    """FastAPI 依赖：从应用容器取会话工厂，请求结束即关闭。"""
    factory = request.app.state.container.session_factory
    session = factory()
    try:
        yield session
    finally:
        session.close()
