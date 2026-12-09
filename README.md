# 运营辅助 · 活动方案生成接口

会员空间平台运营侧的两个接口：提交活动方案生成任务，以及轮询任务状态。

- `POST /api/ops/event-plans/generate`：校验入参、占用当日额度、创建生成任务，返回 `202 {job_id, status}`
- `GET /api/ops/jobs/{job_id}`：返回 `status`、`draft_id`、`missing_fields`、中文 `error_message`，按数据范围控制可见性

生成结果只写入人工复核队列（`ops_event_plan_draft.review_status = pending_review`），**不对外发送**；草稿里不允许出现任何金额字段。

## 技术栈

Python 3.11 / FastAPI / Pydantic v2 / SQLAlchemy 2 / Alembic / PostgreSQL 16（已启 pgvector，本单未用向量列）/ SQLite（仅本地与测试）。

## 目录结构

```
app/
  api/            # 两个接口的路由与依赖（鉴权、权限）
  schemas/        # 请求/响应 Pydantic 模型（校验规则与需求一一对应）
  models.py       # 4 张业务表，统一审计列 id/org_id/site_id/created_at/created_by/updated_at/deleted_at
  repositories/   # 数据访问：活动、任务、草稿、每日额度
  services/       # 生成管线、模型网关端口与桩、任务编排、额度、外发端口（零调用）
  security/iam.py # S2-IAM 本地验签桩（HS256，标准库实现）
migrations/       # Alembic 迁移（连接串只从 DATABASE_URL 读取）
scripts/          # OpenAPI 导出、本地演示
tests/            # pytest：校验、可见性、额度、管线分支、令牌、OpenAPI、真实 PG
```

## 快速开始

```bash
python -m venv .venv
.venv/Scripts/pip install -r requirements-dev.txt        # Windows；Linux/macOS 用 .venv/bin/pip
cp .env.example .env                                      # 填入 IAM_JWT_SECRET（>=16 位）
.venv/Scripts/uvicorn app.asgi:app --reload --port 8000      # 端口 8000，可用 --port 调整
```

首次本地运行可用 `DATABASE_URL=sqlite+pysqlite:///./var/ops.db`（目录需先存在），或在 Python 里调用 `app.container.create_schema(engine)` 建表；生产环境请用 Alembic：

```bash
export DATABASE_URL='postgresql+psycopg://<user>:<password>@<host>:5432/<db>'
.venv/Scripts/alembic upgrade head
.venv/Scripts/alembic check        # 期望输出 No new upgrade operations detected.
```

接口文档：启动后访问 `/docs`（Swagger UI）或 `/openapi.json`；仓库内 `openapi.json` 为导出快照（`python scripts/export_openapi.py` 可重新生成）。

## 调用示例

两个接口都要在请求里带认证头。**认证头的名称与认证方案由部署环境的约定决定，令牌从环境变量读取**；仓库与本文档都不写出认证头名与固定取值，只给出拼接方式。

```bash
# BASE 指向本服务监听地址（默认端口 8000），示例：BASE=http://<本机或网关地址>:8000
# AUTH_SCHEME 是认证方案名，TOKEN 是从环境变量读到的令牌；两者拼成完整认证头
export AUTH_HEADER="$AUTH_SCHEME $TOKEN"

curl -s -X POST "$BASE/api/ops/event-plans/generate" \
  -H "$AUTH_HEADER" -H "Content-Type: application/json" \
  -d '{"manual_inputs":{"event_title":"春季产业对接沙龙（虚构）","event_type":"industry_salon",
       "start_at":"2026-03-12T09:30:00+08:00","end_at":"2026-03-12T12:00:00+08:00",
       "venue_name":"会员空间 A 厅","expected_attendees":80,"speakers":["嘉宾甲（虚构）"]},
       "goal":"让 30 家会员企业与 8 家资源方完成一轮高效对接",
       "target_audience":"会员企业负责人与产业资源方","constraints":"场地只有半天"}'

curl -s "$BASE/api/ops/jobs/<job_id>" -H "$AUTH_HEADER"
```

响应体（成功）：`{"job_id": "...", "status": "queued"}`，并带额度响应头 `X-Ops-Quota-Limit / X-Ops-Quota-Remaining / X-Ops-Quota-Reset`。

## 校验与错误码

所有非 2xx 响应统一为 `{"error": {"code", "message", "details"}}`，`message` 为中文。

| 场景 | 状态码 | error.code |
| --- | --- | --- |
| 未带/无效/过期令牌 | 401 | `UNAUTHENTICATED` |
| 缺少 `ops.use` 权限 | 403 | `OPS_PERMISSION_DENIED` |
| `event_id` 与 `manual_inputs` 都没给，或其他校验失败 | 422 | `VALIDATION_ERROR` |
| `event_id` 不存在、已删除、不在本站点 | 404 | `EVENT_NOT_FOUND` |
| 当日生成次数超限 | 429 | `OPS_DAILY_LIMIT` |
| 任务不存在、已软删、无权查看 | 404 | `JOB_NOT_FOUND` |
| 模型网关返回含金额字段的草稿 | 任务 `failed` | `PLAN_MONEY_FIELD_REJECTED` |
| 模型网关调用失败或生成过程异常中断 | 任务 `failed` | `OPS_JOB_FAILED` |
| 执行进程中断、任务超过 15 分钟仍停在 `running` | 任务 `failed` | `OPS_JOB_TIMEOUT` |

校验规则：`event_id` 与 `manual_inputs` 至少给一个（AC1 只要求「至少」，两个都给属合法请求，按 `event_id` 优先取值、`manual_inputs` 仅入任务快照）；`end_at` 必须严格晚于 `start_at`（早于或等于都 422）且时长 ≤ 12 小时（时间必须带时区）；`expected_attendees` ∈ [1, 1000]；`event_type` 为 5 种枚举之一；`constraints` ≤ 300 字；`speakers` ≤ 20 人；未知字段直接拒绝。

## 任务状态

`queued → running → succeeded`，另有 `needs_input`（活动快照缺标题/类型/时间等关键信息）与 `failed`（网关异常或金额守卫拦截）。`needs_input` / `failed` 都通过 `error_message` 给出中文原因，`missing_fields` 列出待补字段。

`run()` 是同步函数，Starlette 会把它放到线程池执行，不占事件循环；执行体内任何未预期异常都由 `run()` 兜底写回 `failed`（`OPS_JOB_FAILED`），不会出现「已返回 202 但状态永远停在 `running`」。另外每次提交与每次查询都会顺手回收僵尸任务：`started_at` 早于 900 秒（`JOB_STALE_SECONDS`）仍在 `running` 的行会被置成 `failed` / `OPS_JOB_TIMEOUT`，回收是幂等的 UPDATE。

## 数据可见性

`POST /api/ops/event-plans/generate` 要求 `ops.use`（缺失即 403 `OPS_PERMISSION_DENIED`），因为它是「发起」类动作；`GET /api/ops/jobs/{job_id}` 只要求已认证，**不再校验 `ops.use`**，能否查看完全由数据范围决定：任务只能被「本人」或「同 org、同 site 且具备 `site_manager` / `site_admin` 角色」的主管查看，其余情况（含任务不存在、已软删除）一律返回同样的 `404 JOB_NOT_FOUND`，避免探测任务是否存在。

失败任务的 `error_message` 走白名单文案（`PUBLIC_ERROR_MESSAGES`），网关异常类名、连接串片段与堆栈只写服务端日志，不进响应；白名单之外的错误码统一回兜底话术「生成未完成，请稍后重试」。`needs_input`（缺信息待补全）同样只回固定文案，具体缺哪些字段由 `missing_fields` 列出。

## 每日额度

额度按「每人 + 自然日（`OPS_QUOTA_TIMEZONE`，默认 Asia/Shanghai）」计数，存于 `ops_daily_quota`，上限由 `OPS_DAILY_LIMIT` 控制（默认 20）。占用通过 `UPDATE ... WHERE used_count < limit` 完成，行不存在时在 SAVEPOINT 内插入并回退重试，多副本并发下不会超发（真实 PostgreSQL 并发用例见 `tests/test_pg_integration.py`）。超限返回 429，带 `Retry-After` 与剩余次数响应头。

## 测试

不需要数据库与网络的离线自检（25 项断言，覆盖校验规则、可见性、金额守卫、网关确定性）：

```bash
.venv/Scripts/python scripts/selftest.py        # selftest: passed=25 failed=0
```

```bash
.venv/Scripts/python -m pytest -m "not pg"      # 默认：SQLite，86 passed
OPS_TEST_PG_URL='postgresql+psycopg://...' OPS_TEST_PG_SCHEMA=clawhunt_2409 \
  .venv/Scripts/python -m pytest -m pg           # 真实 PostgreSQL 16：jsonb、审计列、链路、并发额度、执行权抢占
.venv/Scripts/ruff check .
```

本轮实测的依赖版本（`requirements*.txt` 给区间，便于私有化部署锁补丁版）：fastapi 0.124.4 / pydantic 2.14.4 / pydantic-settings 2.16.4 / SQLAlchemy 2.0.59 / alembic 1.20.1 / psycopg 3.3.10 / uvicorn 0.39.0 / pytest 8.4.2 / httpx 0.28.1；纯 wheel，装依赖之外不需要任何系统级组件。

覆盖：AC1/AC2/AC3/AC4 各有独立用例（AC4 含「无 `ops.use` 的普通同事查他人任务 404、查自己任务 200」、以及「**无 `ops.use` 的站点主管仍可查本站任务 200**」）（见 `docs/AC-EVIDENCE.md`），另有 12 小时与 300 字边界、人数上下界、5 种枚举、naive 时间、越权与软删除、令牌签名/过期/alg=none、OpenAPI 契约等。

## 与外部系统对接

见 `docs/INTEGRATION.md`：S2-IAM 令牌验签替换点、S5-GW 模型网关与复核队列对接点、外发通道零调用约束、pgvector 预留说明。

## 已知限制

- `StubModelGateway` 是确定性的本地桩（无网络、无大模型调用），生产需替换为 S5-GW 客户端；接口与管线无需改动。
- 生成任务执行使用 FastAPI `BackgroundTasks`（单进程内）；多副本部署时应改为消费 S5-GW 的任务队列，`ops_job_execution_mode` 已预留切换点（`inline` 模式在响应组装后同步执行，便于本地演示与故障演练）。执行权不依赖部署形态：`JobService.run` 先用 `jobs_repo.claim_queued`（`UPDATE ... WHERE id = :id AND status = 'queued'`，`attempt_count` 自增）抢占，抢不到直接返回，因此同一任务重复排队或多副本并发时只有一处会真正跑管线；超时回收用 `claim_stale` 的同类条件更新，并发巡检只有一个副本推进状态。
- 活动快照表 `ops_event` 由活动模块维护，本服务只读；联调时可先用 `tests/conftest.py` 的 `seed_event` 或 `scripts/demo.py` 造数。
- 未接入 Redis：额度与任务状态都以业务库为准；若后续需要秒级限流或缓存，可在 `app/services/quota.py` 外加一层缓存而不改接口契约。
- 复核队列的「通过/驳回」动作属 S5-GW 复核台，本仓库只负责写入 `pending_review` 草稿。
