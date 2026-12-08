"""应用工厂：错误处理、路由注册、健康检查。"""

from __future__ import annotations

from fastapi import FastAPI

from app.api import ops_event_plans, ops_jobs
from app.config import Settings, load_settings
from app.container import Container, build_container, create_schema
from app.errors import register_error_handlers


def create_app(settings: Settings | None = None, container: Container | None = None) -> FastAPI:
    """构造应用；测试可传入自定义配置或已经装配好的容器。"""
    settings = settings or load_settings()
    container = container or build_container(settings)
    if settings.auto_create_schema:
        create_schema(container.engine)

    app = FastAPI(
        title="会员空间平台 · 运营辅助接口",
        version="1.0.0",
        description=(
            "活动方案生成（POST /api/ops/event-plans/generate）与生成任务状态查询（GET /api/ops/jobs/{job_id}）。"
            "生成结果只进入人工复核队列，不对外发送；接口不计算任何金额。"
        ),
    )
    app.state.container = container
    register_error_handlers(app)
    app.include_router(ops_event_plans.router)
    app.include_router(ops_jobs.router)

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app
