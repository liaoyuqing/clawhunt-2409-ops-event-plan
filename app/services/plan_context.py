"""生成管线的输入上下文（与 HTTP 层解耦，便于单测与替换网关）。"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class PlanContext:
    """一次生成所需的全部输入。"""

    kind: str
    event_id: uuid.UUID | None
    event_title: str
    event_type: str
    start_at: datetime | None
    end_at: datetime | None
    venue_name: str | None
    expected_attendees: int | None
    speakers: tuple[str, ...] = ()
    goal: str | None = None
    target_audience: str | None = None
    constraints: str | None = None

    @property
    def has_time_window(self) -> bool:
        return self.start_at is not None and self.end_at is not None
