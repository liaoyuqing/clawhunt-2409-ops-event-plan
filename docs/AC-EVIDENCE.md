# 验收条款证据（AC1–AC4）

环境：Python 3.11.9 / pytest 8.4.2 / FastAPI 0.124.4 / SQLAlchemy 2.0.59；真实库 PostgreSQL 16.16（pgvector 0.8.7）。

```bash
python -m pytest -m "not pg"     # 88 passed, 5 deselected
OPS_TEST_PG_URL=... OPS_TEST_PG_SCHEMA=clawhunt_2409 python -m pytest -m pg   # 5 passed, 88 deselected
ruff check .                                # All checks passed!
python scripts/selftest.py                    # selftest: passed=25 failed=0
```

## 覆盖对照

| AC | 用例 | 断言要点 | 结果 |
| --- | --- | --- | --- |
| 1. `event_id` 与 `manual_inputs` 都不传 → 422 | `tests/test_generate_validation.py::test_ac1_neither_source_returns_422` | 状态 422；`error.code == "VALIDATION_ERROR"`；`details` 中同时提到 `event_id` 与 `manual_inputs` | PASSED |
| 2a. `end_at` 早于 `start_at` → 422 | `::test_ac2_end_at_before_start_returns_422` | 状态 422；提示含「end_at 必须晚于 start_at」 | PASSED |
| 2b. 时长超过 12 小时 → 422 | `::test_ac2_duration_over_twelve_hours_returns_422` | 09:30→21:30:01（12 小时零 1 秒）状态 422；提示含「不得超过 12 小时」 | PASSED |
| 3. 第 21 次生成 → 429 且 `error.code == OPS_DAILY_LIMIT` | `tests/test_quota_limit.py::test_ac3_21st_generation_returns_429` | 前 20 次均 202 且 `X-Ops-Quota-Remaining` 依次为 19…0；第 21 次 429、`code == "OPS_DAILY_LIMIT"`、`Retry-After > 0`；库内 `ops_daily_quota.used_count == 20`、`limit_snapshot == 20` | PASSED |
| 4. 其他员工查询他人任务 → 404 | `tests/test_jobs_visibility.py::test_ac4_other_employee_gets_404` | 同站点普通同事查询 404；`code == "JOB_NOT_FOUND"` | PASSED |

## 关键实现位置

- AC1：`app/schemas/event_plan.py::EventPlanGenerateRequest` 的 `model_validator` 只校验「至少给一个」，报错挂到 `manual_inputs` 字段上，因此 422 的 `details` 能同时定位两个字段。两个都给属合法请求（AC1 未禁止），由 `app/api/ops_event_plans.py` 按 `event_id` 优先取值，`manual_inputs` 仅存入任务快照；用例 `test_both_sources_uses_event_id` 断言 202 且任务 `kind=event`。
- AC2：`app/schemas/event_plan.py::ManualInputs` 的 `model_validator(mode="after")` 判 `end_at <= start_at` 即拒绝——本单范围写的是「`end_at` 晚于 `start_at`」，早于（AC2 上半）与等于（零时长，不满足「晚于」）一律 422，用例 `test_ac2_end_at_before_start_returns_422` 与 `test_end_at_equals_start_at_returns_422` 分别覆盖；再判 `end_at - start_at > 12h`；时间用 `AwareDatetime`，naive 时间直接 422。
- AC3：`app/services/quota.py::DailyQuotaService.consume` 走 `UPDATE ops_daily_quota SET used_count = used_count + 1 WHERE user_id = :u AND quota_date = :d AND used_count < limit`，行不存在时在 SAVEPOINT 内插入；未命中即抛 429，`Retry-After` 由 `retry_after_seconds` 算出。
- AC4：`app/api/ops_jobs.py::get_job` 只依赖 `get_principal`（已认证），**不校验 `ops.use`**——该权限只决定能否发起生成；能否查看由 `can_view`（本人，或同 org + 同 site 且角色为主管）决定，不可见与不存在都返回同一 `404 JOB_NOT_FOUND`（`message` 为「任务不存在或无权查看」）。用例 `test_query_does_not_require_ops_permission` 用无 `ops.use` 的普通员工验证：查他人任务 404、查自己任务 200；用例 `test_site_supervisor_without_ops_use_can_still_read_job` 验证**没有 `ops.use` 的站点主管仍能查本站任务 200**（若把该权限加在查询端点上，这批主管会全部查不到自己的站点任务）。
- 响应脱敏：`error_message` 不再回库内原文，改走 `PUBLIC_ERROR_MESSAGES` 白名单（`client_safe_message`），网关异常类名、连接串片段、堆栈只留在服务端日志（`test_error_message_is_never_the_raw_internal_text`、`test_gateway_failure_marks_job_failed`）。白名单外的错误码统一回兜底话术「生成未完成，请稍后重试」（`test_unknown_error_code_falls_back_to_generic_chinese_message`）；`needs_input` 也只回固定文案，缺哪些字段由 `missing_fields` 给出。

## 边界与反向证据

| 场景 | 用例 | 期望 |
| --- | --- | --- |
| 恰好 12 小时（09:30–21:30） | `::test_duration_exactly_twelve_hours_is_accepted` | 202 |
| 人数 0 / 1001 / -5 | `::test_expected_attendees_out_of_range_returns_422[...]` | 422（3 例） |
| 人数 1 / 1000 | `::test_expected_attendees_bounds_are_accepted[...]` | 202（2 例） |
| 5 种 `event_type` 全覆盖 | `::test_all_five_event_types_are_accepted[...]` | 202（5 例） |
| 枚举外取值 | `::test_event_type_outside_enum_returns_422` | 422 |
| `end_at` 等于 `start_at`（零时长） | `::test_end_at_equals_start_at_returns_422` | 422（本单范围要求「晚于」，等值同样拒绝） |
| `constraints` 300 / 301 字 | `::test_constraints_exactly_300_chars_is_accepted`、`::test_constraints_over_300_chars_returns_422` | 202 / 422 |
| 21 位嘉宾 | `::test_too_many_speakers_returns_422` | 422 |
| 未知字段 | `::test_unknown_field_in_manual_inputs_returns_422` | 422（`extra=forbid`） |
| 无时区时间 | `::test_naive_datetime_returns_422` | 422 |
| `event_id` 不存在 / 跨站点 | `::test_event_id_not_found_returns_404`、`::test_event_in_other_site_is_not_visible` | 404 `EVENT_NOT_FOUND` |
| 缺 `ops.use` | 生成 `::test_missing_ops_use_permission_returns_403` | 403 `OPS_PERMISSION_DENIED`（只有「发起生成」受该权限约束） |
| 无令牌 / 篡改签名 / 过期 | `::test_missing_token_returns_401`、`::test_tampered_token_returns_401`、`::test_expired_token_returns_401` | 401 `UNAUTHENTICATED` |
| 同一任务、不存在任务、非 UUID | `test_jobs_visibility.py` 中 4 例 | 前两者 404 且响应体完全一致；非 UUID 为 422 |
| 软删除任务 | `::test_soft_deleted_job_returns_404` | 404 |
| 第 21 次被拒后不落任务 | `test_quota_limit.py::test_rejected_request_does_not_create_job` | `ops_generation_job` 行数不变 |
| 建任务失败不吞额度 | `test_quota_limit.py::test_quota_is_released_when_job_creation_fails` | `submit` 抛异常 → 500；`ops_daily_quota` 无行或 `used_count == 0`；`ops_generation_job` 无行；恢复后下一次仍 202 且 `X-Ops-Quota-Remaining: 19` |
| 后台排队失败退化同步执行 | `test_pipeline_branches.py::test_scheduling_failure_falls_back_to_inline_run` | 打桩 `BackgroundTasks.add_task` 抛异常 → 仍 202 且任务终态 `succeeded`、`draft_id` 非空 |
| 额度按用户隔离、跨日重置、可配置 | `::test_quota_is_per_user`、`::test_quota_resets_on_next_day`、`::test_daily_limit_is_configurable` | 均 PASSED |
| 生成链路不对外发送 | `tests/test_pipeline_branches.py::test_nothing_is_sent_outbound` | 外发通道调用次数为 0 |
| 网关返回金额字段 | `::test_money_field_marks_job_failed` | 任务 `failed` + `PLAN_MONEY_FIELD_REJECTED`，草稿不入库 |
| 网关异常 | `::test_gateway_error_marks_job_failed` | 任务 `failed` + `OPS_JOB_FAILED`，`error_message` 中文 |

## 真实 PostgreSQL 证据

`tests/test_pg_integration.py`（`-m pg`，5 passed）：

1. `test_audit_columns_and_jsonb`：`information_schema.columns` 断言 4 张表都有 `id/org_id/site_id/created_at/created_by/updated_at/deleted_at`；`ops_event_plan_draft.plan` 的 `data_type` 为 `jsonb`；`SELECT version()` 以 `PostgreSQL 16` 开头。
2. `test_full_flow_on_postgres`：TestClient 提交 → 202 → 轮询 `succeeded` → `ops_event_plan_draft.review_status = 'pending_review'` 且 `jsonb_typeof(plan) = 'object'`。
3. `test_quota_last_slot_concurrency_on_postgres`：预置 `used_count = 19`，两个线程并发抢最后 1 个额度，结果 `sorted(results) == [False, True]` 且最终 `used_count == 20`（不超发）。
4. `test_quota_admits_exactly_limit_under_21_threads`：21 线程同时抢 20 个额度，恰好 20 个 `True` / 1 个 `False`，`used_count == 20`，额度行仍只有 1 行（唯一键未被打穿）。

## 迁移证据

```bash
alembic upgrade head      # 空 schema 下建 4 张表成功
alembic check             # No new upgrade operations detected.
alembic downgrade base    # 回滚成功
alembic upgrade head      # 再次升级成功
```

## OpenAPI 契约

`tests/test_openapi_contract.py` 断言 `/openapi.json` 含两个路径与 202/401/403/404/422/429 响应，`JobStatus` 200/401/404，`ManualInputs` 的枚举与人数边界出现在 schema 中；`/docs` 可访问。


## 附加证据：任务终态保证

- 用例 `tests/test_pipeline_branches.py::test_unexpected_error_in_pipeline_still_lands_in_failed`：执行体抛未预期异常后任务为 `failed`、`error_code = OPS_JOB_FAILED`，不会停在 `running`。
- 用例 `tests/test_pipeline_branches.py::test_stale_running_job_is_reaped_as_timeout`：把任务的 `started_at` 前推 2 小时后，`reap_stale()` 回收 1 条，查询返回 `failed` / `OPS_JOB_TIMEOUT`。
- 用例 `tests/test_pipeline_branches.py::test_reap_stale_is_idempotent_across_replicas`：连着跑两次 `reap_stale()`，第一次 1 条、第二次 0 条，且 `finished_at` 未被改写——回收走 `claim_stale` 的条件更新，多副本同时巡检只有抢占者推进状态。
- 用例 `tests/test_pg_integration.py::test_claim_queued_allows_single_executor_on_postgres`：真实 PostgreSQL 上 8 个执行进程同时 `claim_queued` 同一个 queued 任务，恰好 1 个返回 True，任务为 `running`、`attempt_count == 1`；执行入口 `JobService.run` 抢不到即返回，所以同一任务不会被重复生成。

### 额度原子性（并发不超发）

额度的占用不是「先查后判」，而是条件更新 `UPDATE ops_daily_quota SET used_count = used_count + 1 WHERE ... AND used_count < limit`，只认 `rowcount == 1` 才算占用成功；当日行不存在时在 SAVEPOINT 内插入，并发撞唯一键则回退到同一条条件更新重试。因此多进程/多副本下不会超发：真实 PostgreSQL 上 21 个线程同时抢 20 个额度，恰好 20 个 `True`、1 个 `False`，`used_count` 停在 20（`test_quota_admits_exactly_limit_under_21_threads`）；抢最后一个额度时 2 个并发线程恰好 1 个成功（`test_quota_last_slot_concurrency_on_postgres`）。占用与任务行同事务，`submit` 失败即整体回滚，不留「扣了额度却没有任务」的记录（`test_quota_is_released_when_job_creation_fails`）。

## 离线自检（不连库、不联网）

`python scripts/selftest.py` → `selftest: passed=25 failed=0`，退出码 0。覆盖：来源互斥、时间窗（早于拒绝/等于拒绝/超 12 小时拒绝/恰好 12 小时放行）、人数边界（0/1/1001）、枚举外类型、三字段 301 与 300 字、naive 时间、嘉宾 21 人、可见性四种身份（本人 / 同站点普通同事 / 同站点主管 / 异站点主管）、金额键名拦截、goal 与 target_audience 进入草稿、议程 4 段、桩网关确定性。
