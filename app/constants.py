"""跨模块共享的业务常量。

活动类型的 5 个枚举值、时长上限、人数区间由需求固定，其它模块只引用这里，
避免多处硬编码造成漂移。
"""

from __future__ import annotations

from typing import Final

# 需求规定的 5 种活动类型（code -> 中文名），接口只接受这些 code。
EVENT_TYPES: Final[dict[str, str]] = {
    "industry_salon": "行业沙龙",
    "investment_roadshow": "招商路演",
    "policy_briefing": "政策宣讲",
    "enterprise_visit": "企业走访",
    "annual_summit": "年度峰会",
}
EVENT_TYPE_CODES: Final[tuple[str, ...]] = tuple(EVENT_TYPES)

ATTENDEES_MIN: Final[int] = 1
ATTENDEES_MAX: Final[int] = 1000
CONSTRAINTS_MAX_CHARS: Final[int] = 300
MAX_EVENT_DURATION_HOURS: Final[int] = 12
SPEAKERS_MAX: Final[int] = 20

# 任务状态
JOB_QUEUED: Final[str] = "queued"
JOB_RUNNING: Final[str] = "running"
JOB_SUCCEEDED: Final[str] = "succeeded"
JOB_NEEDS_INPUT: Final[str] = "needs_input"
JOB_FAILED: Final[str] = "failed"
JOB_STATUSES: Final[tuple[str, ...]] = (
    JOB_QUEUED,
    JOB_RUNNING,
    JOB_SUCCEEDED,
    JOB_NEEDS_INPUT,
    JOB_FAILED,
)

# 草稿复核状态：本服务只把草稿放进复核队列，从不对外发送。
REVIEW_PENDING: Final[str] = "pending_review"

# 权限与角色（S2-IAM 计算后随令牌下发）
PERM_OPS_USE: Final[str] = "ops.use"
# 站点主管角色：可读取本 site 内他人任务
SITE_SUPERVISOR_ROLES: Final[frozenset[str]] = frozenset({"site_manager", "site_admin"})

# 错误码（同时用于 HTTP 响应体的 error.code）
CODE_UNAUTHENTICATED: Final[str] = "UNAUTHENTICATED"
CODE_FORBIDDEN: Final[str] = "OPS_PERMISSION_DENIED"
CODE_VALIDATION: Final[str] = "VALIDATION_ERROR"
CODE_SOURCE_REQUIRED: Final[str] = "EVENT_SOURCE_REQUIRED"
CODE_SOURCE_AMBIGUOUS: Final[str] = "EVENT_SOURCE_AMBIGUOUS"
CODE_EVENT_NOT_FOUND: Final[str] = "EVENT_NOT_FOUND"
CODE_JOB_NOT_FOUND: Final[str] = "JOB_NOT_FOUND"
CODE_DAILY_LIMIT: Final[str] = "OPS_DAILY_LIMIT"
CODE_MONEY_FIELD: Final[str] = "PLAN_MONEY_FIELD_REJECTED"
CODE_JOB_FAILED: Final[str] = "OPS_JOB_FAILED"
CODE_JOB_TIMEOUT: Final[str] = "OPS_JOB_TIMEOUT"

# 任务超过该秒数仍停在 running，视为执行进程已中断，查询时回收为 failed
JOB_STALE_SECONDS: Final[int] = 900
