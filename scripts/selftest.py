"""离线自检：不连数据库、不访问网络，直接跑核心规则。

用法：python scripts/selftest.py
输出每个断言的 PASS 行与一行汇总，全部通过时退出码 0。
"""

from __future__ import annotations

import os
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 默认密钥只用于本机离线自检，真实部署必须由环境变量提供
os.environ.setdefault("IAM_JWT_SECRET", "offline-selftest-secret-not-used")

from pydantic import ValidationError  # noqa: E402

from app.api.ops_jobs import can_view  # noqa: E402
from app.models import OpsGenerationJob  # noqa: E402
from app.schemas.event_plan import EventPlanGenerateRequest  # noqa: E402
from app.security.iam import Principal  # noqa: E402
from app.services.gateway import StubModelGateway  # noqa: E402
from app.services.pipeline import PlanPipeline  # noqa: E402
from app.services.plan_context import PlanContext  # noqa: E402

ORG = uuid.UUID("11111111-1111-4111-8111-111111111111")
SITE = uuid.UUID("22222222-2222-4222-8222-222222222222")
PASSED = 0
FAILED = 0


def check(name: str, condition: bool) -> None:
    global PASSED, FAILED
    if condition:
        PASSED += 1
        print(f"[PASS] {name}")
    else:
        FAILED += 1
        print(f"[FAIL] {name}")


def manual(**over: object) -> dict:
    base = {
        "event_title": "春季产业对接沙龙（虚构）",
        "event_type": "industry_salon",
        "start_at": "2026-03-12T09:30:00+08:00",
        "end_at": "2026-03-12T12:00:00+08:00",
        "venue_name": "会员空间 A 厅",
        "expected_attendees": 80,
        "speakers": ["嘉宾甲（虚构）"],
    }
    base.update(over)
    return base


def rejected(**payload: object) -> bool:
    try:
        EventPlanGenerateRequest(**payload)
    except ValidationError:
        return True
    return False


def main() -> int:
    check("两个来源都不传 -> 拒绝", rejected(goal="只有目标"))
    check(
        "两个来源同时给 -> 通过（按 event_id 取值）",
        not rejected(event_id=str(uuid.uuid4()), manual_inputs=manual()),
    )
    check("end_at 早于 start_at -> 拒绝", rejected(manual_inputs=manual(end_at="2026-03-12T09:00:00+08:00")))
    check(
        "end_at 等于 start_at -> 拒绝（必须晚于）",
        rejected(manual_inputs=manual(end_at="2026-03-12T09:30:00+08:00")),
    )
    check("时长 12 小时 + 1 秒 -> 拒绝", rejected(manual_inputs=manual(end_at="2026-03-12T21:30:01+08:00")))
    check("时长恰好 12 小时 -> 通过", not rejected(manual_inputs=manual(end_at="2026-03-12T21:30:00+08:00")))
    check("人数 0 -> 拒绝", rejected(manual_inputs=manual(expected_attendees=0)))
    check("人数 1001 -> 拒绝", rejected(manual_inputs=manual(expected_attendees=1001)))
    check("人数 1 -> 通过", not rejected(manual_inputs=manual(expected_attendees=1)))
    check("event_type 枚举外 -> 拒绝", rejected(manual_inputs=manual(event_type="product_launch")))
    check("constraints 301 字 -> 拒绝", rejected(manual_inputs=manual(), constraints="约" * 301))
    check("constraints 300 字 -> 通过", not rejected(manual_inputs=manual(), constraints="约" * 300))
    check("goal 301 字 -> 拒绝", rejected(manual_inputs=manual(), goal="约" * 301))
    check("target_audience 301 字 -> 拒绝", rejected(manual_inputs=manual(), target_audience="约" * 301))
    naive = manual(start_at="2026-03-12T09:30:00", end_at="2026-03-12T12:00:00")
    check("时间不带时区 -> 拒绝", rejected(manual_inputs=naive))
    check("嘉宾 21 人 -> 拒绝", rejected(manual_inputs=manual(speakers=[f"嘉宾{i}" for i in range(21)])))

    perms = frozenset({"ops.use"})
    owner = Principal(user_id="u-owner", org_id=ORG, site_id=SITE, permissions=perms)
    colleague = Principal(user_id="u-mate", org_id=ORG, site_id=SITE, permissions=perms)
    supervisor = Principal(
        user_id="u-boss", org_id=ORG, site_id=SITE, roles=("site_manager",), permissions=perms
    )
    other_site = Principal(
        user_id="u-far", org_id=ORG, site_id=uuid.uuid4(), roles=("site_manager",), permissions=perms
    )
    job = OpsGenerationJob(
        org_id=ORG,
        site_id=SITE,
        created_by="u-owner",
        kind="manual",
        request_payload={},
        status="queued",
    )
    check("本人可见自己的任务", can_view(job, owner) is True)
    check("同站点普通同事不可见 -> 404", can_view(job, colleague) is False)
    check("同站点主管可见", can_view(job, supervisor) is True)
    check("异站点主管不可见 -> 404", can_view(job, other_site) is False)

    guard = PlanPipeline()
    try:
        guard.assert_no_money_fields({"plan": {"费用": 1}})
        money_blocked = False
    except Exception:
        money_blocked = True
    check("草稿含金额键名 -> 被拦截", money_blocked)

    context = PlanContext(
        kind="manual",
        event_id=None,
        event_title="春季产业对接沙龙（虚构）",
        event_type="industry_salon",
        start_at=datetime(2026, 3, 12, 9, 30, tzinfo=UTC),
        end_at=datetime(2026, 3, 12, 12, 0, tzinfo=UTC),
        venue_name="会员空间 A 厅",
        expected_attendees=80,
        goal="让 30 家会员企业与 8 家资源方完成一轮高效对接",
        target_audience="会员企业负责人与产业资源方",
        constraints="场地只有半天",
    )
    draft = StubModelGateway().generate_event_plan(context)
    check("goal 进入 objective", draft.plan["objective"] == context.goal)
    check(
        "target_audience 进入 audience_strategy", draft.plan["audience_strategy"] == context.target_audience
    )
    check("议程 4 段覆盖完整窗口", len(draft.plan["agenda"]) == 4)
    again = StubModelGateway().generate_event_plan(context)
    check("桩网关确定性（同输入同输出）", draft.plan == again.plan)

    print("-" * 60)
    print(f"selftest: passed={PASSED} failed={FAILED}")
    return 0 if FAILED == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
