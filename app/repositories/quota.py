"""ops_daily_quota：每人每日生成次数的原子占用。"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import OpsDailyQuota


@dataclass(frozen=True, slots=True)
class QuotaState:
    allowed: bool
    used: int
    limit: int
    quota_date: date
    resets_at: datetime

    @property
    def remaining(self) -> int:
        return max(0, self.limit - self.used)


def consume(
    session: Session,
    *,
    org_id: uuid.UUID,
    site_id: uuid.UUID | None,
    user_id: str,
    quota_date: date,
    limit: int,
    now: datetime,
    resets_at: datetime,
) -> QuotaState:
    """尝试占用 1 次额度。

    先用条件更新做原子自增（used_count < limit 才命中），行不存在时在 SAVEPOINT 内插入；
    并发插入撞唯一键即回退到条件更新，因此多进程/多副本下不会超发。
    """
    condition = (
        OpsDailyQuota.org_id == org_id,
        OpsDailyQuota.user_id == user_id,
        OpsDailyQuota.quota_date == quota_date,
    )
    bump = (
        update(OpsDailyQuota)
        .where(*condition, OpsDailyQuota.used_count < limit)
        .values(used_count=OpsDailyQuota.used_count + 1, updated_at=now, limit_snapshot=limit)
    )
    if session.execute(bump).rowcount == 1:
        used = _current_usage(session, condition)
        return QuotaState(True, used, limit, quota_date, resets_at)

    existing = _current_usage(session, condition)
    if existing is None:
        try:
            with session.begin_nested():
                session.add(
                    OpsDailyQuota(
                        org_id=org_id,
                        site_id=site_id,
                        created_by=user_id,
                        created_at=now,
                        updated_at=now,
                        user_id=user_id,
                        quota_date=quota_date,
                        used_count=1,
                        limit_snapshot=limit,
                    )
                )
                session.flush()
            return QuotaState(True, 1, limit, quota_date, resets_at)
        except IntegrityError:
            # 并发下另一事务已插入当日行，回到条件更新重试一次。
            if session.execute(bump).rowcount == 1:
                used = _current_usage(session, condition)
                return QuotaState(True, used or 1, limit, quota_date, resets_at)
            existing = _current_usage(session, condition)
    used = existing if existing is not None else limit
    return QuotaState(False, used, limit, quota_date, resets_at)


def _current_usage(session: Session, condition: tuple) -> int | None:
    stmt = select(OpsDailyQuota.used_count).where(*condition)
    return session.execute(stmt).scalar_one_or_none()
