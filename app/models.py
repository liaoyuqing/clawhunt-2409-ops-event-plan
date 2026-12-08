"""SQLAlchemy 2 模型。业务表统一含 id/org_id/site_id/created_at/created_by/updated_at/deleted_at。"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base

JsonType = JSON().with_variant(JSONB, "postgresql")


class AuditMixin:
    """统一审计列。"""

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    site_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_by: Mapped[str] = mapped_column(String(64), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class OpsEvent(AuditMixin, Base):
    """已有活动的只读快照（由活动模块维护，本单只读取）。"""

    __tablename__ = "ops_event"

    title: Mapped[str] = mapped_column(String(120), nullable=False)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    start_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    end_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    venue_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    expected_attendees: Mapped[int | None] = mapped_column(Integer, nullable=True)
    speakers: Mapped[list[str]] = mapped_column(JsonType, nullable=False, default=list)

    __table_args__ = (
        CheckConstraint(
            "expected_attendees is null or (expected_attendees >= 1 and expected_attendees <= 1000)",
            name="attendees_range",
        ),
    )


class OpsGenerationJob(AuditMixin, Base):
    """一次生成请求对应的任务；GET /api/ops/jobs/{job_id} 读它。"""

    __tablename__ = "ops_generation_job"

    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    event_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("ops_event.id", ondelete="SET NULL"), nullable=True
    )
    request_payload: Mapped[dict[str, Any]] = mapped_column(JsonType, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    draft_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    missing_fields: Mapped[list[str]] = mapped_column(JsonType, nullable=False, default=list)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "status in ('queued', 'running', 'succeeded', 'needs_input', 'failed')",
            name="status",
        ),
        Index("ix_ops_generation_job_owner_day", "org_id", "created_by", "created_at"),
    )


class OpsEventPlanDraft(AuditMixin, Base):
    """复核队列草稿：只入队供人工复核，不对外发送。"""

    __tablename__ = "ops_event_plan_draft"

    job_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("ops_generation_job.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    plan: Mapped[dict[str, Any]] = mapped_column(JsonType, nullable=False)
    model_name: Mapped[str] = mapped_column(String(64), nullable=False)
    review_status: Mapped[str] = mapped_column(String(24), nullable=False)
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        CheckConstraint("review_status in ('pending_review', 'approved', 'rejected')", name="review_status"),
    )


class OpsDailyQuota(AuditMixin, Base):
    """每人每日生成次数；唯一键保证跨进程并发下计数不重复。"""

    __tablename__ = "ops_daily_quota"

    user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    quota_date: Mapped[date] = mapped_column(Date, nullable=False)
    used_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    limit_snapshot: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    __table_args__ = (
        UniqueConstraint("org_id", "user_id", "quota_date", name="uq_ops_daily_quota_scope"),
        CheckConstraint("used_count >= 0", name="used_count_non_negative"),
    )
