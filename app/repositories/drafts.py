"""ops_event_plan_draft：复核队列草稿（pending_review）。"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.constants import REVIEW_PENDING
from app.models import OpsEventPlanDraft


def add_draft(
    session: Session,
    *,
    job_id: uuid.UUID,
    org_id: uuid.UUID,
    site_id: uuid.UUID | None,
    created_by: str,
    plan: dict[str, Any],
    model_name: str,
    now: datetime,
) -> OpsEventPlanDraft:
    draft = OpsEventPlanDraft(
        org_id=org_id,
        site_id=site_id,
        created_by=created_by,
        created_at=now,
        updated_at=now,
        job_id=job_id,
        plan=plan,
        model_name=model_name,
        review_status=REVIEW_PENDING,
    )
    session.add(draft)
    session.flush()
    return draft


def get_by_job(session: Session, job_id: uuid.UUID) -> OpsEventPlanDraft | None:
    stmt = select(OpsEventPlanDraft).where(OpsEventPlanDraft.job_id == job_id)
    return session.execute(stmt).scalar_one_or_none()


def list_pending(session: Session, *, org_id: uuid.UUID, limit: int = 20) -> list[OpsEventPlanDraft]:
    """复核队列视图（供 S5-GW 复核台读取的对接点）。"""
    stmt = (
        select(OpsEventPlanDraft)
        .where(
            OpsEventPlanDraft.org_id == org_id,
            OpsEventPlanDraft.review_status == REVIEW_PENDING,
            OpsEventPlanDraft.deleted_at.is_(None),
        )
        .order_by(OpsEventPlanDraft.created_at.asc())
        .limit(limit)
    )
    return list(session.execute(stmt).scalars().all())
