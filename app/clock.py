"""可注入的时钟：额度的「每日」边界由它决定，测试可用固定时钟验证跨日重置。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo


def utcnow() -> datetime:
    """统一以 UTC 存储时间戳。"""
    return datetime.now(UTC)


class Clock:
    """时钟端口。"""

    def now(self) -> datetime:
        raise NotImplementedError


@dataclass(frozen=True, slots=True)
class SystemClock(Clock):
    def now(self) -> datetime:
        return utcnow()


@dataclass(frozen=True, slots=True)
class FixedClock(Clock):
    """测试用固定时钟。"""

    instant: datetime

    def now(self) -> datetime:
        return self.instant


def quota_day(instant: datetime, tz: ZoneInfo) -> date:
    """把瞬间换算成额度所在自然日。"""
    return instant.astimezone(tz).date()


def next_quota_reset(instant: datetime, tz: ZoneInfo) -> datetime:
    """额度重置时刻：额度所在自然日的次日零点。"""
    local = instant.astimezone(tz)
    tomorrow = local.date() + timedelta(days=1)
    return datetime.combine(tomorrow, time(0, 0), tzinfo=tz)
