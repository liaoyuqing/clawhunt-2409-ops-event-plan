"""S5-GW 模型网关端口与本地桩实现。

端口只描述「给上下文、还一份方案草稿」这一件事；生产环境把 StubModelGateway 换成
真实网关客户端即可，生成管线与接口层无需改动（对接点见 docs/INTEGRATION.md）。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Protocol

from app.constants import EVENT_TYPES
from app.services.plan_context import PlanContext

SLOT_LAYOUT: tuple[tuple[float, float, str, str], ...] = (
    (0.00, 0.15, "签到与开场致辞", "主办方主持人"),
    (0.15, 0.55, "主题分享", "主讲嘉宾"),
    (0.55, 0.85, "圆桌对话", "全体嘉宾"),
    (0.85, 1.00, "自由交流与收尾", "主办方主持人"),
)


@dataclass(frozen=True, slots=True)
class GatewayDraft:
    """网关返回的方案草稿。"""

    plan: dict[str, Any]
    model: str
    usage: dict[str, int] = field(default_factory=dict)


class GatewayError(Exception):
    """网关调用失败（超时、限流、上游错误）。"""


class ModelGatewayPort(Protocol):
    def generate_event_plan(self, context: PlanContext) -> GatewayDraft:
        ...


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _agenda(context: PlanContext) -> list[dict[str, Any]]:
    """按活动时间窗切片生成议程骨架；没有时间窗时按 2 小时处理。"""
    start = context.start_at
    end = context.end_at
    if start is None or end is None:
        start = datetime(2026, 1, 1, 9, 30)
        end = start + timedelta(hours=2)
    total = (end - start).total_seconds()
    items: list[dict[str, Any]] = []
    first_speaker = context.speakers[0] if context.speakers else None
    for index, (lower, upper, topic, owner) in enumerate(SLOT_LAYOUT, start=1):
        slot_start = start + timedelta(seconds=total * lower)
        slot_end = end if index == len(SLOT_LAYOUT) else start + timedelta(seconds=total * upper)
        if index == 2 and first_speaker:
            owner = first_speaker
        items.append(
            {
                "seq": index,
                "start_at": _iso(slot_start),
                "end_at": _iso(slot_end),
                "topic": topic,
                "owner": owner,
            }
        )
    return items


class StubModelGateway:
    """确定性的本地桩：同样的输入永远产出同样的方案，便于测试断言。"""

    model_name = "s5-gw-stub/plan-v1"

    def __init__(self, model_name: str | None = None) -> None:
        self._model_name = model_name or self.model_name

    def generate_event_plan(self, context: PlanContext) -> GatewayDraft:
        """按上下文拼装方案草稿（纯函数，无网络调用）。"""
        label = EVENT_TYPES.get(context.event_type, "活动")
        attendees = context.expected_attendees or 30
        seats = -(-attendees * 110 // 100)
        digest = hashlib.sha256(
            (context.event_title + str(attendees)).encode("utf-8")
        ).hexdigest()[:8]
        goal = context.goal or (
            f"围绕{label}形成可执行的议程与资源配置：先让会员企业看清可对接的资源，再完成一对一引荐。"
        )
        audience = context.target_audience or (
            f"计划 {attendees} 位参会者，以会员企业负责人与产业资源方为主。"
        )
        plan: dict[str, Any] = {
            "plan_title": f"{context.event_title} · 活动执行方案",
            "event_type_label": label,
            "objective": goal,
            "audience_strategy": audience,
            "venue_plan": {
                "venue_name": context.venue_name,
                "expected_attendees": attendees,
                "seat_buffer": seats,
            },
            "agenda": _agenda(context),
            "resource_checklist": [
                f"签到台与桌牌 {seats} 套（含 10% 余量）",
                f"嘉宾席卡 {len(context.speakers) or 1} 套",
                "投屏与麦克风各 2 套，含备用电池",
                "会后资料与联系表（人工复核后发放）",
            ],
            "risk_notes": [
                "嘉宾档期变化：提前 48 小时确认，并准备 1 位备选分享人",
                "议程超时：每个环节设 5 分钟缓冲，主持人按节点提示",
                "隐私合规：只使用嘉宾与参会者授权的信息，不采集未授权联系方式",
            ],
            "review_checklist": [
                "方案仅生成草稿，须经运营复核队列确认后才可使用",
                "复核时核对场地、时间、嘉宾名单与参会人数",
                "方案不包含任何金额、报价或费用测算",
            ],
            "source_trace": {
                "kind": context.kind,
                "event_id": str(context.event_id) if context.event_id else None,
                "constraints": context.constraints,
                "stub_digest": digest,
            },
        }
        return GatewayDraft(
            plan=plan,
            model=self._model_name,
            usage={"prompt_tokens": 0, "completion_tokens": 0},
        )


class FailingModelGateway:
    """用于验证失败分支的网关桩（仅在测试与故障演练中装配）。"""

    model_name = "s5-gw-stub/failing"

    def generate_event_plan(self, context: PlanContext) -> GatewayDraft:
        raise GatewayError("upstream timeout after 20s")


class MoneyLeakingModelGateway:
    """故意违反「AI 不计算金额」约束的网关桩，用于反向对照测试。"""

    model_name = "s5-gw-stub/money-leak"

    def generate_event_plan(self, context: PlanContext) -> GatewayDraft:
        return GatewayDraft(
            plan={"plan_title": "含报价的方案", "budget_breakdown": [{"item": "场地", "amount_cents": 120000}]},
            model=self.model_name,
        )
