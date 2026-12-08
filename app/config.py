"""运行配置：全部来自环境变量，代码中不保存任何密钥或连接串。"""

from __future__ import annotations

from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """服务配置。

    字段名与环境变量同名（不区分大小写）；IAM_JWT_SECRET 必填，缺失即启动失败。
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "member-space-ops-api"
    database_url: str = "sqlite+pysqlite:///./var/ops.db"
    sql_echo: bool = False
    # 本地/测试环境可直接建表；生产由 Alembic 迁移，保持默认关闭
    auto_create_schema: bool = False

    # S2-IAM：本地桩用 HMAC-SHA256 签发/验签的 Bearer 令牌。
    iam_jwt_secret: str
    iam_jwt_issuer: str = "s2-iam"
    iam_jwt_audience: str = "member-space-ops"
    iam_jwt_leeway_seconds: int = 30

    # 每人每日生成上限（需求默认 20 次）
    ops_daily_limit: int = Field(default=20, ge=1, le=1000)
    ops_quota_timezone: str = "Asia/Shanghai"

    # 生成任务执行方式：background 走 FastAPI 后台任务，inline 在响应组装后同步跑
    ops_job_execution_mode: Literal["background", "inline"] = "background"

    # S5-GW 模型网关对接点（当前为内置桩实现，见 docs/INTEGRATION.md）
    model_gateway_base_url: str | None = None
    model_gateway_timeout_seconds: float = 20.0

    @field_validator("iam_jwt_secret")
    @classmethod
    def _check_secret(cls, value: str) -> str:
        if len(value) < 16:
            raise ValueError("IAM_JWT_SECRET 长度至少 16 个字符")
        return value

    @property
    def quota_tz(self) -> ZoneInfo:
        return ZoneInfo(self.ops_quota_timezone)


def load_settings() -> Settings:
    """读取环境变量构造配置对象（唯一入口）。"""
    return Settings()
