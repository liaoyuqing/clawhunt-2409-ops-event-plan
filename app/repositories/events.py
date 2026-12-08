"""ops_event 读取（活动模块维护该表，本服务只读）。"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import OpsEvent


def get_event(
    session: Session, event_id: uuid.UUID, *, org_id: uuid.UUID, site_id: uuid.UUID | None
) -> OpsEvent | None:
    """按 id 读取未删除的活动，并限制在调用者所属 org（及 site，若已确定）。"""
    stmt = select(OpsEvent).where(
        OpsEvent.id == event_id,
        OpsEvent.org_id == org_id,
        OpsEvent.deleted_at.is_(None),
    )
    if site_id is not None:
        stmt = stmt.where(OpsEvent.site_id == site_id)
    return session.execute(stmt).scalar_one_or_none()


def create_event(
    session: Session,
    *,
    org_id: uuid.UUID,
    site_id: uuid.UUID | None,
    title: str,
    event_type: str,
    start_at,
    end_at,
    venue_name: str | None,
    expected_attendees: int | None,
    speakers: list[str],
    created_by: str,
    created_at,
) -> OpsEvent:
    """写入活动快照（集成方由活动模块负责，本单用于测试夹具与联调）。"""
    event = OpsEvent(
        org_id=org_id,
        site_id=site_id,
        title=title,
        event_type=event_type,
        start_at=start_at,
        end_at=end_at,
        venue_name=venue_name,
        expected_attendees=expected_attendees,
        speakers=speakers,
        created_by=created_by,
        created_at=created_at,
        updated_at=created_at,
    )
    session.add(event)
    session.flush()
    return event
