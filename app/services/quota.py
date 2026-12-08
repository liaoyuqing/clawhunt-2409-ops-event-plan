"""每人每日生成额度：按配置时区的自然日计算，占用在事务内原子完成。"""

from __future__ import annotations

import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.clock import Clock, next_quota_reset, quota_day
from app.repositories import quota as quota_repo
from app.repositories.quota import QuotaState


class DailyQuotaService:
    """额度服务：limit 来自环境变量 OPS_DAILY_LIMIT（默认 20）。"""

    def __init__(self, limit: int, tz: ZoneInfo, clock: Clock) -> None:
        self.limit = limit
        self.tz = tz
        self.clock = clock

    def consume(
        self, session: Session, *, org_id: uuid.UUID, site_id: uuid.UUID | None, user_id: str
    ) -> QuotaState:
        """占用一次额度；并发安全由条件更新 + 唯一键保证。"""
        now = self.clock.now()
        day = quota_day(now, self.tz)
        return quota_repo.consume(
            session,
            org_id=org_id,
            site_id=site_id,
            user_id=user_id,
            quota_date=day,
            limit=self.limit,
            now=now,
            resets_at=next_quota_reset(now, self.tz),
        )


def quota_headers(state: QuotaState) -> dict[str, str]:
    """把额度状态放进响应头，前端不必额外请求即可展示剩余次数。"""
    return {
        "X-Ops-Quota-Limit": str(state.limit),
        "X-Ops-Quota-Remaining": str(state.remaining),
        "X-Ops-Quota-Reset": state.resets_at.isoformat(),
    }


def retry_after_seconds(state: QuotaState, now: datetime) -> str:
    """距额度重置的秒数，用作 429 的 Retry-After。"""
    delta = (state.resets_at - now).total_seconds()
    return str(max(1, int(delta)))
