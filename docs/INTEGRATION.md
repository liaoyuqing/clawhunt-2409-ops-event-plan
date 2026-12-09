# 对接说明（S2-IAM / S5-GW / 外发通道）

本仓库把外部依赖收敛成三个端口，全部可在装配时替换，业务代码不感知具体实现（见 `app/container.py`）。

## 1. S2-IAM：身份、角色与数据范围

### 令牌契约

服务只做验签与声明解析，令牌由 S2-IAM 下发。当前实现 `app/security/iam.py::HmacTokenVerifier` 用 HMAC-SHA256 校验，声明字段：

| 声明 | 说明 |
| --- | --- |
| `sub` | 员工 id（字符串，写入 `created_by`） |
| `org_id` | 组织 id（UUID），所有查询按它隔离 |
| `site_id` | 站点 id（UUID，可空），数据范围到站点 |
| `roles` | 角色列表，`site_manager` / `site_admin` 视为站点主管 |
| `permissions` | 权限列表。`POST /api/ops/event-plans/generate`（发起生成）要求 `ops.use`；`GET /api/ops/jobs/{job_id}`（查询任务）只要求已登录，可见性由数据范围决定，不校验 `ops.use` |
| `iss` / `aud` | 分别是 `IAM_JWT_ISSUER`（默认 `s2-iam`）与 `IAM_JWT_AUDIENCE`（默认 `member-space-ops`） |
| `exp` / `nbf` | 过期与生效时间，允许 `IAM_JWT_LEEWAY_SECONDS`（默认 30 秒）时钟偏差 |

### 替换点

实现 `TokenVerifier` 协议的 `verify(token) -> Principal` 即可换成 S2-IAM 的 JWKS/RSA 验签：

```python
class JwksTokenVerifier:
    def __init__(self, jwks_url: str) -> None: ...

    def verify(self, token: str) -> Principal:
        # 1) 取 kid 对应公钥并验签；2) 校验 iss/aud/exp；3) 组装 Principal
        ...
```

在 `build_container` 里把 `verifier=HmacTokenVerifier(...)` 换成新实现即可，路由与仓储层无需改动。

### 数据范围口径

- 写：`org_id` / `site_id` 一律取自令牌，不接受请求体传入。
- 读：本人可读自己的任务；同 org + 同 site 且角色为主管时可读本站点任务；其他一律 404（不区分「不存在」与「无权」）。查询端点不校验 `ops.use`——该权限只约束「发起生成」，因此没有 `ops.use` 的站点主管仍可查看本站任务。

## 2. S5-GW：模型网关与复核队列

### 生成端口

`app/services/gateway.py::ModelGatewayPort` 只有一个方法：

```python
def generate_event_plan(self, context: PlanContext) -> GatewayDraft: ...
```

`PlanContext` 字段：`kind`（event/manual）、`event_id`、`event_title`、`event_type`、`start_at`、`end_at`、`venue_name`、`expected_attendees`、`speakers`、`goal`、`target_audience`、`constraints`。`GatewayDraft` 字段：`plan`（dict）、`model`（模型标识，写入草稿）、`usage`（token 用量，可选）。

生产替换时建议：

1. 用 `MODEL_GATEWAY_BASE_URL` 与 `MODEL_GATEWAY_TIMEOUT_SECONDS` 组装 HTTP 客户端，超时与限流都抛 `GatewayError`；
2. 网关返回的 JSON 直接放进 `GatewayDraft.plan`，不要在这里做字段裁剪——金额守卫在管线里统一执行；
3. 失败一律抛异常，`JobService.run` 会转成任务 `failed` + `OPS_JOB_FAILED`，不向调用方泄漏堆栈。

### 复核队列

本服务只写草稿表 `ops_event_plan_draft`（`review_status = pending_review`，`model_name` 记录产出模型），不实现「通过/驳回」。S5-GW 复核台按以下方式取件：

```sql
SELECT id, job_id, org_id, site_id, plan, model_name, created_by, created_at
FROM ops_event_plan_draft
WHERE review_status = 'pending_review' AND deleted_at IS NULL
ORDER BY created_at
LIMIT 50;
```

复核结果回写 `review_status`（`approved` / `rejected`）与 `review_note`。

### 金额约束

需求要求「AI 不计算金额」。管线用键名守卫实现：草稿里任何层级出现 `amount/price/cost/fee/money/budget/金额/费用/预算/单价/总价/报价` 等键名，任务即 `failed`（`PLAN_MONEY_FIELD_REJECTED`），草稿不入库。生产网关若无法保证不返回金额，可在此处扩展为字段白名单。

## 3. 外发通道：保留但零调用

`app/services/outbound.py` 定义了 `OutboundChannel` 与只记录不发送的 `RecordingOutboundChannel`。生成链路里没有任何调用点，测试 `test_nothing_is_sent_outbound` 断言调用次数为 0；以后若要接短信/邮件，应在复核通过后由 S5-GW 复核台触发，而不是在生成链路里发送。

## 4. PostgreSQL 与 pgvector

生产库为 PostgreSQL 16（已启 pgvector 0.8.7）。本单的 JSON 字段使用 `JSONB`（SQLite 下自动降级为 `JSON`，便于本地测试）；pgvector 预留给后续「历史方案相似检索」，当前没有向量列，迁移里也不创建扩展。

## 5. 环境变量

| 变量 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- |
| `IAM_JWT_SECRET` | 是 | — | 本地验签密钥，≥16 位；接入 S2-IAM 后可移至 KMS |
| `IAM_JWT_ISSUER` / `IAM_JWT_AUDIENCE` | 否 | `s2-iam` / `member-space-ops` | 令牌签发方与受众 |
| `IAM_JWT_LEEWAY_SECONDS` | 否 | `30` | 时钟偏差容差 |
| `DATABASE_URL` | 否 | `sqlite+pysqlite:///./var/ops.db` | 生产指向 PostgreSQL 16 |
| `OPS_DAILY_LIMIT` | 否 | `20` | 每人每日生成上限 |
| `OPS_QUOTA_TIMEZONE` | 否 | `Asia/Shanghai` | 额度自然日所在时区 |
| `OPS_JOB_EXECUTION_MODE` | 否 | `background` | `background` 或 `inline`（本地调试） |
| `MODEL_GATEWAY_BASE_URL` | 否 | 空 | S5-GW 地址，桩实现下不使用 |
| `MODEL_GATEWAY_TIMEOUT_SECONDS` | 否 | `20` | 网关超时 |
| `SQL_ECHO` | 否 | `false` | 打印 SQL |

所有密钥只从环境变量读取；仓库内不含任何真实密钥、口令或连接串。
