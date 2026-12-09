"""活动方案生成的请求与响应模型（校验规则与需求逐条对应）。"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from app.constants import (
    ATTENDEES_MAX,
    ATTENDEES_MIN,
    CONSTRAINTS_MAX_CHARS,
    EVENT_TYPE_CODES,
    EVENT_TYPES,
    MAX_EVENT_DURATION_HOURS,
    SPEAKERS_MAX,
)

SpeakerName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]


class ManualInputs(BaseModel):
    """新建活动的输入。用于 event_id 缺失时的 manual_inputs 分支。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    event_title: str = Field(min_length=2, max_length=120, description="活动标题")
    event_type: str = Field(
        description="活动类型，5 种枚举之一：" + "、".join(EVENT_TYPE_CODES),
        json_schema_extra={"enum": list(EVENT_TYPE_CODES)},
    )
    start_at: AwareDatetime = Field(description="开始时间，必须带时区（如 2026-03-12T09:30:00+08:00）")
    end_at: AwareDatetime = Field(description="结束时间，必须带时区且晚于开始时间")
    venue_name: str = Field(min_length=2, max_length=120, description="场地名称")
    expected_attendees: int = Field(
        ge=ATTENDEES_MIN, le=ATTENDEES_MAX, description="预计参会人数，1-1000"
    )
    speakers: list[SpeakerName] = Field(
        default_factory=list, max_length=SPEAKERS_MAX, description="拟邀请嘉宾名单"
    )

    @field_validator("event_type")
    @classmethod
    def _validate_event_type(cls, value: str) -> str:
        if value not in EVENT_TYPE_CODES:
            allowed = "、".join(f"{code}（{EVENT_TYPES[code]}）" for code in EVENT_TYPE_CODES)
            raise ValueError(f"event_type 必须是 5 种枚举之一：{allowed}")
        return value

    @model_validator(mode="after")
    def _validate_window(self) -> ManualInputs:
        # 本单范围要求「end_at 晚于 start_at」：早于必须 422（AC2 上半）；
        # 等值（零时长）同样不满足「晚于」，一并拒绝；时长超过 12 小时按 AC2 下半拒绝。
        if self.end_at <= self.start_at:
            raise ValueError("end_at 必须晚于 start_at")
        duration_hours = (self.end_at - self.start_at).total_seconds() / 3600
        if duration_hours > MAX_EVENT_DURATION_HOURS:
            raise ValueError(
                f"活动时长不得超过 {MAX_EVENT_DURATION_HOURS} 小时（当前 {duration_hours:.2f} 小时）"
            )
        return self


class EventPlanGenerateRequest(BaseModel):
    """POST /api/ops/event-plans/generate 的请求体。

    event_id 与 manual_inputs 至少给一个；两个都给时以 event_id 为准（既有活动的快照是权威数据），
    manual_inputs 仍原样存入任务快照便于追溯，但不参与本次生成的取值。
    goal/target_audience/constraints 为方案目标语料，缺失不阻断生成，会通过 missing_fields 回传。
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    event_id: uuid.UUID | None = Field(default=None, description="已有活动 id（与 manual_inputs 二选一）")
    manual_inputs: ManualInputs | None = Field(default=None, description="新建活动的输入（与 event_id 二选一）")
    goal: str | None = Field(
        default=None, max_length=CONSTRAINTS_MAX_CHARS, description="本次活动的目标，不超过 300 字"
    )
    target_audience: str | None = Field(
        default=None, max_length=CONSTRAINTS_MAX_CHARS, description="目标受众画像，不超过 300 字"
    )
    constraints: str | None = Field(
        default=None, max_length=CONSTRAINTS_MAX_CHARS, description="约束条件，不超过 300 字"
    )

    @field_validator("goal", "target_audience", "constraints", mode="before")
    @classmethod
    def _empty_to_none(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @model_validator(mode="after")
    def _validate_source(self) -> EventPlanGenerateRequest:
        # AC1 只要求「至少一个」：两个都给不算非法请求，由路由按 event_id 优先取值。
        if self.event_id is None and self.manual_inputs is None:
            raise ValueError(
                "event_id 与 manual_inputs 必须提供其中一个：已有活动传 event_id，新建活动传 manual_inputs"
            )
        return self


class GenerateAcceptedResponse(BaseModel):
    """202 响应体：任务已受理。"""

    job_id: uuid.UUID = Field(description="任务 id，用于轮询状态")
    status: str = Field(description="任务状态，受理时为 queued")


class JobStatusResponse(BaseModel):
    """GET /api/ops/jobs/{job_id} 的响应体。"""

    job_id: uuid.UUID
    status: str = Field(description="queued/running/succeeded/needs_input/failed")
    draft_id: uuid.UUID | None = Field(default=None, description="复核队列草稿 id，未产出时为 null")
    missing_fields: list[str] = Field(
        default_factory=list, description="缺失或建议补全的输入字段（阻塞时为 needs_input 的依据）"
    )
    error_message: str | None = Field(default=None, description="失败原因（中文），成功时为 null")
    error_code: str | None = Field(default=None, description="失败错误码，成功时为 null")
    kind: str = Field(description="event（已有活动）或 manual（手工输入）")
    event_id: uuid.UUID | None = Field(default=None, description="关联活动 id")
    created_at: datetime
    updated_at: datetime
    finished_at: datetime | None = None


class ErrorBody(BaseModel):
    """错误对象。"""

    code: str = Field(description="机器可读错误码，如 OPS_DAILY_LIMIT")
    message: str = Field(description="中文提示")
    details: list[dict[str, Any]] | None = None


class ErrorEnvelope(BaseModel):
    """所有非 2xx 响应的统一结构。"""

    error: ErrorBody
