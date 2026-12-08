"""生成管线：上下文解析、缺失字段、金额字段守卫、草稿落库前的校验。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from app.constants import CODE_EVENT_NOT_FOUND
from app.models import OpsGenerationJob
from app.repositories import events as events_repo
from app.services.plan_context import PlanContext

# 建议补全但不阻断生成的输入
RECOMMENDED_FIELDS: tuple[str, ...] = ("goal", "target_audience", "constraints", "speakers", "venue_name")
# 缺失则无法生成的字段（仅限 event_id 分支，来自活动快照）
REQUIRED_EVENT_FIELDS: tuple[str, ...] = ("title", "event_type", "start_at", "end_at")

# 「AI 不计算金额」：草稿里出现这些键名即视为越界
MONEY_KEY_PATTERN = re.compile(
    r"(amount|price|cost|fee|money|budget|金额|费用|预算|单价|总价|报价)", re.IGNORECASE
)


class PlanGuardError(Exception):
    """草稿违反业务约束（当前用于金额字段）。"""


@dataclass(frozen=True, slots=True)
class ContextResolution:
    """上下文解析结果：三种出口（正常 / 缺字段 / 致命错误）。"""

    context: PlanContext | None = None
    blocking_missing: tuple[str, ...] = ()
    recommended_missing: tuple[str, ...] = ()
    error_code: str | None = None
    error_message: str | None = None

    @property
    def missing_fields(self) -> list[str]:
        return list(self.blocking_missing) + list(self.recommended_missing)


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed


def _blank(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, tuple, dict, set)):
        return len(value) == 0
    return False


class PlanPipeline:
    """一次生成的领域逻辑，不含 HTTP 与 SQL 细节。"""

    def build_context(self, session: Session, job: OpsGenerationJob) -> ContextResolution:
        """把任务行还原成 PlanContext，并算出缺哪些字段。"""
        if job.kind == "manual":
            payload = job.request_payload or {}
            manual = payload.get("manual_inputs") or {}
            try:
                title = str(manual["event_title"])
                event_type = str(manual["event_type"])
                start_at = _parse_dt(manual.get("start_at"))
                end_at = _parse_dt(manual.get("end_at"))
            except (KeyError, ValueError, TypeError):
                return ContextResolution(
                    error_code=CODE_EVENT_NOT_FOUND,
                    error_message="任务输入已损坏，缺少活动标题或时间，请重新提交生成请求",
                )
            speakers = tuple(manual.get("speakers") or ())
            recommended = tuple(
                name
                for name in RECOMMENDED_FIELDS
                if _blank(
                    speakers if name == "speakers" else manual.get(name) if name == "venue_name" else payload.get(name)
                )
            )
            return ContextResolution(
                context=PlanContext(
                    kind="manual",
                    event_id=None,
                    event_title=title,
                    event_type=event_type,
                    start_at=start_at,
                    end_at=end_at,
                    venue_name=manual.get("venue_name"),
                    expected_attendees=manual.get("expected_attendees"),
                    speakers=speakers,
                    goal=payload.get("goal"),
                    target_audience=payload.get("target_audience"),
                    constraints=payload.get("constraints"),
                ),
                recommended_missing=recommended,
            )

        if job.event_id is None:
            return ContextResolution(
                error_code=CODE_EVENT_NOT_FOUND,
                error_message="任务没有关联活动，无法生成方案",
            )
        event = events_repo.get_event(session, job.event_id, org_id=job.org_id, site_id=job.site_id)
        if event is None:
            return ContextResolution(
                error_code=CODE_EVENT_NOT_FOUND,
                error_message="关联活动已不存在或已删除，无法生成方案，请改用手工输入",
            )
        blocking = tuple(name for name in REQUIRED_EVENT_FIELDS if _blank(getattr(event, name, None)))
        payload = job.request_payload or {}
        speakers = tuple(event.speakers or ())
        recommended = tuple(
            name
            for name in RECOMMENDED_FIELDS
            if _blank(
                speakers
                if name == "speakers"
                else getattr(event, name, None)
                if name == "venue_name"
                else payload.get(name)
            )
        )
        return ContextResolution(
            context=PlanContext(
                kind="event",
                event_id=event.id,
                event_title=event.title,
                event_type=event.event_type,
                start_at=event.start_at,
                end_at=event.end_at,
                venue_name=event.venue_name,
                expected_attendees=event.expected_attendees,
                speakers=speakers,
                goal=payload.get("goal"),
                target_audience=payload.get("target_audience"),
                constraints=payload.get("constraints"),
            ),
            blocking_missing=blocking,
            recommended_missing=recommended,
        )

    def assert_no_money_fields(self, plan: dict[str, Any]) -> None:
        """草稿里不允许出现金额类字段。"""
        hits = sorted(_money_keys(plan))
        if hits:
            raise PlanGuardError(
                "生成结果包含金额类字段（"
                + "、".join(hits)
                + "），已按「AI 不计算金额」约束拦截，未进入复核队列，请检查模型网关输出"
            )

    def decorate(self, plan: dict[str, Any], missing: list[str]) -> dict[str, Any]:
        """把缺失字段补进草稿，便于复核人一眼看到待补信息。"""
        plan = dict(plan)
        plan["missing_fields"] = list(missing)
        return plan


def _money_keys(node: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(node, dict):
        for key, value in node.items():
            if isinstance(key, str) and MONEY_KEY_PATTERN.search(key):
                found.add(key)
            found |= _money_keys(value)
    elif isinstance(node, list):
        for item in node:
            found |= _money_keys(item)
    return found
