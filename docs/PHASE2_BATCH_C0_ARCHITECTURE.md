# Batch C0 架构设计：身份认证、RBAC 与多租户

> 执行日期：2026-11-29
> 阶段性质：**只读代码审查 + 架构设计**。本阶段未修改任何业务代码、未执行任何数据库迁移、未在真实店铺执行任何操作。
> 审查对象：`xborder_ai` 当前工作树（Batch A / Batch B 已完成后的状态）。
> 上游依据：`docs/AUDIT_PHASE2.md`、`docs/PHASE2_BATCH_A_REPORT.md`、`docs/PHASE2_BATCH_B_REPORT.md`。
> 证据标准：每个结论标注真实文件行号或运行时命令输出，不凭文件名推断功能已实现。
> 目标库（只读连接取证）：PostgreSQL 16.15 `127.0.0.1:5433/xborder`，public schema 28 表（23 业务表 + alembic_version + 4 张 Celery/kombu 运行时表），`products=500` / `orders=2952`。

---

## 0. 先说清楚三件事

1. **本报告是设计，不是实现**。文中所有"新增表 / 加字段 / 挂依赖"都是待 C1 及后续批次执行的设计，当前代码里**都不存在**。任何一处都会被明确标注"待实现"。
2. **CORS 不是身份认证**。Batch A 已把 CORS 收紧为白名单并给模式切换加了生产闸门，但 `curl` / `requests` 不受 CORS 约束。本报告的安全模型不依赖 CORS，CORS 只作为浏览器侧的补充。
3. **任务书里的两个数字与运行时实测不一致，以实测为准**：
   - "22 张表"：审计时是 22 张；Batch B 新增 `inventory_reservations` 后，**当前 Base.metadata 是 23 张表**（`grep -c "__tablename__"` = 23，运行时 `len(Base.metadata.tables)` = 23）。本报告按 **23 张**逐表分类，并保留 22 张的历史标注。
   - "24 个工具"：运行时 `len(registry._tools)` = **23**（`app/agents/tools.py` 中 23 个 `@registry.tool`）。本报告按 23 个设计。
   - "13 个 Agent"：**成立**，但构成是 **12 个专业 Agent + 1 个 Master Agent**（审计文档写"12 个"指的是专业 Agent）。

---

## 1. 现状审查：九项取证

取证命令统一使用项目解释器 `/e/soft/miniconda/python.exe`，真实 PG 连接取自 `XBORDER_DB_URL`（只读 `select` / `information_schema`，未写任何业务表）。

### 1.1 35 个 API 路由的身份认证与权限

**实测数字**（`from app.api.main import app; list(app.routes)`）：

| 指标 | 审计文档 | 本次运行时实测 | 说明 |
|---|---|---|---|
| 路由对象 | 35 | **39** | 含 4 个 `HEAD` 自动路由（Starlette 给每个 GET 自动注册 HEAD） |
| 唯一路径 | 34 | **38** | `/docs` `/openapi.json` `/redoc` 等框架自带路径也在内；业务 `/api/*` 路径为 34 个 |
| 方法分布 | — | GET 32 / HEAD 4 / POST 7 | 与审计一致：7 个 POST 写接口 |
| 带 `Depends()` 的路由 | 0 | **0** | `r.dependant.dependencies` 全为空 |

**证据**：

- `app/api/main.py` 全文 381 行，**没有任何 `Depends(get_current_user)` / `security = HTTPBearer()` / `require_role`**。全文只有 1 个中间件（`main.py:68` `CORSMiddleware`），无认证中间件、无 `X-Request-ID` 中间件（`expose_headers` 只是声明跨域可暴露该头，并未生成它）。
- 7 个写接口（`app/api/main.py` 行号）：

| 接口 | 行号 | 当前保护 | 实际风险 |
|---|---|---|---|
| `POST /api/products/{id}/publish` | 131-139 | 仅 `confirm_simulated=true` 业务确认 | 任何人可改商品上下架状态 |
| `POST /api/agents/master/run` | 266-269 | 无 | 任何人可触发 13 Agent 协同 |
| `POST /api/agents/{name}/run` | 272-277 | 无 | 任何人可执行任意专业 Agent |
| `POST /api/data-sources/mode` | 310-323 | `XBORDER_ALLOW_MODE_SWITCH` 环境开关（`main.py:314`） | 开关是**进程级配置**，不识别调用者；开发环境默认放开（`settings.py:183-193`），任何直连请求可切模式 |
| `POST /api/business-flow/run` | 327-329 | 无 | 任何人可触发 13 步闭环写库 |
| `POST /api/tasks` | 350-358 | 无 | 任何人可提交 6 类后台任务，含 `seed_data`（重建数据） |
| `POST /api/tasks/{job_no}/cancel` | 374-381 | 无 | 任何人可撤销他人任务 |

- 读接口（32 个 GET）同样无身份校验：`/api/finance/pnl`、`/api/orders`、`/api/reconciliation` 等直接返回全库数据。
- `app/api/main.py:310-323` 的模式切换闸门是**唯一**接近权限判断的代码，但它的判定依据是环境变量，不是用户身份：

```python
# main.py:312-319（Batch A 现状，原样引用）
# P0-2 止血：该接口没有身份认证，生产环境默认关闭。
if not _settings.allow_mode_switch:
    raise HTTPException(403, "...生产环境默认关闭...")
```

**结论**：35 个业务路由中，**带身份认证的为 0 个**；生产环境只是一扇"全局关闭模式切换"的闸门，其余 34 个接口对能连到 8000 端口的任何人开放。

### 1.2 用户、会话、Token、API Key 实现

全项目 grep（排除 `__pycache__`）：

| 关键字 | 命中 | 说明 |
|---|---|---|
| `get_current_user` / `require_role` / `Depends(` | 0 | 无认证依赖 |
| `password` / `bcrypt` / `passlib` / `jwt` / `PyJWT` | 0 | 无密码存储与令牌实现 |
| `session[` / `SessionMiddleware` | 0 | 无会话管理 |
| `tenant_id` / `created_by` | 0 | 无租户字段 |
| `api_key` | 仅 `app/agents/llm.py:52`、`config/settings.py:222-286` | **全部是外部服务凭证**（LLM 供应商），不是系统的 API Key 认证 |

- `requirements.txt` 无 `passlib` / `bcrypt` / `PyJWT` / `python-jose` / `itsdangerous`，即认证所需的依赖**尚未引入**。
- `app/db/models.py` 的 23 张表中，**没有 users / sessions / api_keys / roles 任何一张**（表清单见 §1.3）。
- `config/settings.py:195-209` 定义了 8 个平台凭证字段（`SPAPI_CLIENT_ID/SECRET/REFRESH_TOKEN`、`SHOPIFY_*`、`EBAY_*`、`TIKTOK_*`），它们来自进程环境变量，是**全局单例**，与任何用户/租户无关。

**结论**：用户体系、会话、Token、API Key **完全不存在**（0 实现），不是"部分实现"。

### 1.3 22（实 23）张表关联关系

运行时 `Base.metadata.tables` 逐表外键（`FK=[子列→目标表.列]`）：

| # | 表 | 列数 | 外键 | 顶部唯一约束 |
|---|---|---|---|---|
| 1 | `suppliers` | 14 | 无 | `name` |
| 2 | `products` | 19 | `supplier_id → suppliers.id` | `sku`, `asin` |
| 3 | `competitors` | 12 | `tracked_product_id → products.id` | 无 |
| 4 | `reviews` | 12 | `product_id → products.id` | 无 |
| 5 | `customers` | 7 | 无 | `email` |
| 6 | `orders` | 17 | `customer_id → customers.id`, `ad_campaign_id → ad_campaigns.id` | `order_no` |
| 7 | `order_items` | 7 | `order_id → orders.id`, `product_id → products.id` | 无 |
| 8 | `inventory` | 9 | `product_id → products.id` | `uq_inventory_product_wh(product_id,warehouse)` |
| 9 | `inventory_reservations` | 8 | `product_id → products.id` | `uq_reservation_ref_line(ref_no,product_id,warehouse)` |
| 10 | `inventory_moves` | 8 | `product_id → products.id` | 无 |
| 11 | `shipments` | 13 | `order_id → orders.id` | `order_id`, `tracking_no` |
| 12 | `shipment_events` | 6 | `shipment_id → shipments.id` | 无 |
| 13 | `ad_campaigns` | 10 | `product_id → products.id` | `campaign_no` |
| 14 | `ad_metrics` | 8 | `campaign_id → ad_campaigns.id` | 无 |
| 15 | `purchase_orders` | 9 | `supplier_id → suppliers.id` | `po_no` |
| 16 | `purchase_items` | 6 | `po_id → purchase_orders.id`, `product_id → products.id` | 无 |
| 17 | `refunds` | 9 | `order_id → orders.id` | `refund_no` |
| 18 | `finance_txns` | 12 | 无 | `txn_no` |
| 19 | `fx_rates` | 4 | 无 | `uq_fx_date_pair(rate_date,pair)` |
| 20 | `agent_runs` | 11 | 无 | `run_no` |
| 21 | `data_source_config` | 4 | 无 | 无（进程全局单行） |
| 22 | `task_jobs` | 14 | 无 | `job_no` |
| 23 | `queue_workers` | 10 | 无 | `name` |

**关联图谱**（父 → 子）：

```
suppliers ──< products ──< competitors / reviews / inventory / inventory_moves
                        ├──< inventory_reservations (另带 ref_no = order_no)
                        ├──< ad_campaigns ──< ad_metrics
                        ├──< order_items >── orders ──< shipments ──< shipment_events
                        └──< purchase_items >── purchase_orders
customers ──< orders ──< refunds
（无 FK 的孤岛表）finance_txns / fx_rates / agent_runs / data_source_config / task_jobs / queue_workers
```

关键观察：`finance_txns` 有 `ref_type/ref_id`（`models.py:405-406`）指向其他表的 id，但**不是数据库外键**，是弱关联；`agent_runs.task_no`（`models.py:438`）同理。这两处是"租户归属靠推断而非约束"的风险点（见 §12）。

### 1.4 13 个 Agent 的执行入口

运行时 `len(SPECIALISTS)=12`、`len(INTENTS)=12`、`get_master()` 1 个 → 共 13。专业 Agent 清单（`app/agents/specialists.py:35-701`）：`market_research` / `product_selection` / `supplier` / `profit` / `listing` / `marketing` / `order` / `inventory` / `logistics` / `customer_service` / `finance` / `business_analyst`。

三个执行入口，**没有一个校验身份**：

| 入口 | 代码位置 | 调用形态 | 身份校验 |
|---|---|---|---|
| API 直接执行 | `app/api/main.py:272-277` | `agent = SPECIALISTS.get(name); agent.run(body.params)` | 无 |
| API Master | `app/api/main.py:266-269` → `app/agents/master.py:205-225` | `get_master().run(body.query)` | 无 |
| Celery | `app/queue/tasks.py:73-80` | `agent.run(params.get("params", {}))` | 无 |

基类 `app/agents/base.py:118-145` 的 `run(self, task: dict)` 签名里**没有 user/tenant/ctx 参数**；`call_tool()`（`base.py:96-106`）直接 `registry.call(name, **kwargs)`，没有任何权限检查。这是"Agent 可绕过权限直接执行工具"的结构性根因——权限上下文根本没有传递通道。

### 1.5 23（任务书称 24）个工具的注册与调用

`app/agents/tools.py`：

- `ToolRegistry`（`:59-96`）全局单例 `registry = ToolRegistry()`（`:99`）。
- 23 个 `@registry.tool` 装饰的函数（`:105-267`），覆盖经营/商品/供应商/订单/库存/广告/物流/竞品/评论等**只读查询**。
- `ToolSpec`（`:15-39`）字段仅 `name / description / func / params`，**没有 `required_permission` / `sensitive` / `scope` 任何权限属性**。
- `ToolSpec.call()`（`:37-39`）把 kwargs 直接交给 func；`registry.call()`（`:95-96`）无身份参数。

```python
# tools.py:95-96（现状，原样引用）
def call(self, name: str, **kwargs) -> Any:
    return self.get(name).call(**kwargs)
```

**好消息**：23 个工具当前全是读操作（没有 `publish` / `switch_mode` / `run_flow` 工具），所以"Agent 直接改数据"的路径暂时不存在。**坏消息**：注册表没有权限位，一旦以后加入写工具（例如"下单"/"改价"），默认就是任何 Agent、任何调用者都能执行——这正是任务书 §5 要求提前设计权限体系的原因。

### 1.6 Master Agent 的任务分发流程

`app/agents/master.py` 三节点 LangGraph（`classify → dispatch → synthesize`，`:227-240`）：

1. `classify()`（`:61-86`）：关键词打分，命中多个领域取前 3；`FLOW_KEYWORDS` 触发 5 Agent 全流程；无命中且有 LLM 时让模型分类；否则兜底 `business_analyst`。
2. `dispatch()`（`:126-147`）：`params` 从 query 正则抽取（`_extract_params`，`:88-109`，含 market/category/product_id/top_n/quantity），**全程没有任何权限或租户过滤**。
3. `_run()`（`:149-153`）：`SPECIALISTS.get(name).run(params)`，直接调用。

**风险点**：用户输入一句话即可决定"调哪些 Agent、查哪些 ID"。例如 `?product_id=999` 会直接传给 `get_product_detail(product_id=999)`；一旦引入多租户，若工具层不强制租户过滤，用户就能用 crafted query 读取别的租户商品（Agent 间接越权，见 §5）。

### 1.7 Celery 后台任务的执行上下文

`app/queue/dispatcher.py:40-65` `submit(kind, params)` → `jobstore.create_job()` 写 `task_jobs` → `TASK_MAP[kind].apply_async(args=[job_no, params])`。
`app/queue/tasks.py:23-49` `run_job(job_no, kind, params)` → `_dispatch(kind, params)`。

**证据**：

- 任务消息体只有 `[job_no, params]`（`dispatcher.py:59-61`）。
- `task_jobs` 表（`models.py:457-483`）字段为 `job_no/kind/status/params_json/result_json/celery_task_id/worker/...`，**没有 `user_id` / `tenant_id` / `role` / `request_id`**。
- `run_job()`（`tasks.py:23`）签名只有三个参数，worker 侧无法知道是谁提交的。
- `seed_data` 任务（`tasks.py:93-123`）可带 `reset=True` 调用 `reset_database_and_seed()`——**当前任何人提交该任务即可重建全库数据**（配合 §1.1 的无鉴权 `/api/tasks`，这是把无认证放大成"数据可清空"的路径）。
- `celery_app.py:43` `worker_pool="solo"` 写死（P1-09 遗留），worker 是单进程；`task_acks_late = broker_kind != "postgres"`。

**结论**：后台任务**完全丢失提交者身份与租户上下文**；加租户后，worker 跑到的是"无上下文"状态，RLS/ORM 过滤都会失效或直接报错。

### 1.8 文件、缓存、日志及第三方凭证的存储方式

| 类别 | 实现位置 | 现状 | 租户风险 |
|---|---|---|---|
| 演示状态文件 | `app/services/business_flow.py:54-55` `_DEMO_STATE` 模块级全局 dict + `data/demo_state.json` | 单进程全局，跨进程靠 json 边车 | 多租户下 A 的闭环清理会删 B 的单据（与 P1-06 同源） |
| SP-API 请求日志 | `app/adapters/sandbox_source.py:282-288` 追加写 `data/logs/spapi_requests.jsonl` | 单一全局文件 | 跨租户请求混在同一文件，无租户字段 |
| PUBLIC 数据集 | `app/adapters/public_source.py:46-48` `data/public/` | 全局目录 | 数据集本身无租户概念（可共享，但派生指标要隔离） |
| SQLite 迁移锁 | `app/db/bootstrap.py:141-147` `data/.migrate.lock` | 全局文件锁 | 多租户共享同一库时无影响，但不可作为租户隔离手段 |
| Agent 执行日志 | `agent_runs.input_json/output_json`（`models.py:440-441`）写完整 task 与摘要 | 无 tenant_id | 日志表无法按租户过滤，B 的 Agent 输入对 A 可见 |
| 第三方凭证 | `config/settings.py:195-209` 从 `os.getenv` 读，全局单例 | 全进程一套 SPAPI/Shopify/eBay/TikTok 凭证 | **多租户 SaaS 下所有租户共用一套店铺授权**——这是商业级 SaaS 的硬伤，必须设计"凭证按租户托管" |
| LLM 凭证 | `settings.py:217-286` `llm_channel()` 从环境变量读 | 全局一套 | LLM 调用无租户级配额/审计归属 |

补充：`app/agents/base.py:160-161` 的 `_log()` 仍 `except Exception: pass` 静默吞掉审计写失败（P1-10 遗留，Batch A/B 未处理），租户化后"审计丢失"会更难发现。

### 1.9 MOCK / PUBLIC / SANDBOX / LIVE 切换权限

- 模式定义：`app/adapters/base.py` 的 `SourceMode`；工厂 `app/adapters/factory.py:24-42`。
- 当前模式存于 `data_source_config` 表单行（`factory.py:45-53`），是**进程/全局单例**，不是 per-user 或 per-tenant。
- 切换入口 `set_mode()`（`factory.py:56-75`）**不接收任何身份参数**；唯一的闸门外挂在 API 层的 `XBORDER_ALLOW_MODE_SWITCH`（`main.py:314`）。
- LIVE 强制禁用：`app/adapters/live_source.py:54-74`，`status()` 返回"未启用"，`_require_config` 拒绝取数。这是**代码级保护**，与身份无关。
- SANDBOX 凭证同样来自全局环境变量（`sandbox_source.py:227-228`），且每个请求写全局 `spapi_requests.jsonl`（§1.8）。

**结论**：模式切换是"一个全局开关 + 一个环境闸门"，没有"谁能切"的概念；多租户下若不做租户级模式配置，A 租户切到 SANDBOX/LIVE 会影响所有租户。

---

## 2. 当前安全问题清单（按可利用性排序）

| 编号 | 问题 | 真实证据 | 影响 | 本设计如何应对 |
|---|---|---|---|---|
| S-01 | **零身份认证** | 0 个 `Depends`；`main.py` 全文无鉴权 | 任何可连 8000 端口者可调用全部 38 接口 | §3 认证架构 |
| S-02 | **零授权 / 默认允许** | 7 写接口无任何角色检查 |  PUBLIC/SANDBOX 数据被任意改写 | §4 RBAC 默认拒绝 |
| S-03 | **零租户隔离** | `tenant_id` 0 命中；23 表无租户字段 | 单租户数据对所有调用者可见 | §6 逐表租户归属 + RLS |
| S-04 | **无身份上下文传递** | `BaseAgent.run(task)` 无 ctx；`ToolSpec` 无权限位 | 无法阻止 Agent 间接越权 | §7 权限上下文链 |
| S-05 | **后台任务丢失身份** | `apply_async(args=[job_no, params])`；`task_jobs` 无 user/tenant | Worker 无上下文执行敏感任务；`seed_data` 可清库 | §8 Celery 上下文 |
| S-06 | **凭证全局共享** | `settings.py:195-209` 全局 SPAPI 等 | 多租户共用一套店铺授权，无法商业化 | §6.4 凭证按租户托管 |
| S-07 | **模式切换无身份闸门** | `set_mode()` 无身份参数；仅 env 开关 | 任意直连请求可切全局模式 | §4.4 模式切换权限 |
| S-08 | **审计日志无租户维度** | `agent_runs`/`task_jobs`/`spapi_requests.jsonl` 无 tenant_id | 无法追溯"谁在哪个租户做了什么" | §6.3 + §8 |
| S-09 | **弱关联无法约束租户** | `finance_txns.ref_id`、`agent_runs.task_no` 非 FK | 租户归属只能靠约定，易错配 | §6.3 显式冗余 tenant_id |
| S-10 | **全局演示状态文件** | `data/demo_state.json` 模块级 dict | 并发/多租户互相清理数据 | §8.4 + §12 残留风险 |
| S-11 | **CORS 缓解被误读为认证** | Batch A 报告明确"已缓解非已解决" | 安全水位被高估 | §0.2 + §12 残留风险 |

> 审计原文的 P0-2 在本设计中拆成 S-01～S-03 三块分别设计；CORS 部分视为已完成止血，不重复计入。

---

## 3. 身份认证架构

### 3.1 选型原则（结合当前 FastAPI 架构，不引入不必要服务）

当前栈：`FastAPI + SQLAlchemy 2.x + PostgreSQL 16.15 + Redis(broker) + Celery`。据此做如下取舍：

| 决策 | 选择 | 理由 |
|---|---|---|
| Token 方案 | **自签 JWT（Access + Refresh）**，不引入 Auth0 / Keycloak / Okta | 系统单机自部署、无外部 IdP 需求；引入完整 IdP 会新增一个必须高可用的外部依赖，与"不引入不必要服务"冲突 |
| JWT 库 | `PyJWT`（`requirements.txt` 新增 1 行） | 只需签发/校验 HS256，不需要 python-jose 的完整 JOSE 家族 |
| 密码哈希 | `argon2-cffi` 首选，`bcrypt` 可回退 | argon2 抗 GPU 破解；若部署环境 wheel 缺失则用 bcrypt |
| Refresh Token | **不透明随机串 + 库内 SHA-256 摘要**，不用 JWT | 便于即时撤销、可审计、可轮换检测 |
| 会话存储 | PostgreSQL `sessions` 表（不引入 Redis 会话） | Redis 当前是 Celery broker，混用会话会让 broker 重启影响登录态；PG 已是事实源 |
| 登录失败限制 | PG `login_attempts` 表 + 进程内滑动窗口兜底 | 单机/少实例场景够用；多实例时以 PG 计数为准 |
| 二次验证 | 预留 `mfa_secret` / `mfa_enabled` 字段与 `require_recent_auth` 依赖，**C0 不实现 TOTP 全流程** | 任务书要求"扩展能力"，不是本阶段实现 |
| API Key | 自建 `api_keys` 表（prefix + hash + scopes） | 供脚本/CI/第三方集成，与用户 JWT 并行 |

**不做的东西**（明确写出，避免范围蔓延）：不接 OAuth 第三方登录、不做 SSO/SAML、不做密码策略的复杂性规则（只做最小长度 + 常见弱口令黑名单）、不做设备指纹。

### 3.2 认证架构图

```
                  ┌──────────────────────────────────────────────────────────┐
                  │                    客户端 (React / Streamlit / 脚本)      │
                  └───────────────┬──────────────────────────────┬───────────┘
                                  │ ① POST /api/auth/login        │ ⑦ API Key: X-API-Key
                                  │    {email,password}           │
                                  ▼                              │
                  ┌───────────────────────────────┐              │
                  │  GET /api/auth/login (OAuth) │ ← 不做         │
                  │  login() 服务                 │              │
                  │   - 查 users(email)           │              │
                  │   - argon2.verify             │              │
                  │   - login_attempts 限流        │              │
                  └───────────────┬───────────────┘              │
                                  │ ② 签发                       │
                    ┌─────────────┴─────────────┐                │
                    ▼                           ▼                │
         ┌─────────────────────┐     ┌────────────────────────┐  │
         │ Access Token (JWT)  │     │ Refresh Token (随机串) │  │
         │ 15 min, HS256       │     │ 7 day, 仅存 SHA-256    │  │
         │ sub/tenant/role/    │     │ sessions.token_hash    │  │
         │ permissions/jti/    │     │ sessions.revoked       │  │
         │ request_id          │     └───────────┬────────────┘  │
         └──────────┬──────────┘                 │ ③ refresh      │
                    │ ④ Authorization: Bearer    │ /api/auth/refresh│
                    ▼                           ▼                │
         ┌──────────────────────────────────────────────────────┐ │
         │  FastAPI 依赖链（每个路由显式挂载，默认拒绝）          │ │
         │  get_current_user() ── jwt.decode / api_key.verify   │ │
         │       │                                              │ │
         │       ├─→ require_permission("order:read")            │ │
         │       ├─→ require_role("tenant_admin")                │ │
         │       ├─→ require_tenant_match(tenant_id)             │ │
         │       └─→ require_recent_auth(5min) ← 敏感操作扩展点   │ │
         │                    │                                  │ │
         │                    ▼                                  │ │
         │        AuthContext(user_id, tenant_id, role,           │ │
         │                   permissions, request_id)             │ │
         └─────────────────────┬────────────────────────────────┘ │
                               │ 注入                             │
              ┌────────────────┼────────────────┐                 │
              ▼                ▼                ▼                 ▼
      ┌───────────────┐ ┌─────────────┐ ┌──────────────┐ ┌──────────────┐
      │ 业务 Service  │ │ Master/     │ │ Celery submit│ │ RLS SET LOCAL│
      │ (tenant 过滤) │ │ Agent/Tool  │ │ (上下文快照) │ │ app.tenant_id│
      └───────────────┘ └─────────────┘ └──────────────┘ └──────────────┘

  ⑤ 登出: DELETE /api/auth/logout → sessions.revoked=True + access jti 入 denylist
  ⑥ 密码重置: POST /api/auth/forgot → password_resets(token_hash, 15min, used)
              POST /api/auth/reset  → 校验 token → argon2 新哈希 → 撤销全部 sessions
```

### 3.3 新增表设计（C1 实现，当前不存在）

| 表 | 关键字段 | 说明 |
|---|---|---|
| `users` | `id, tenant_id(FK), email(unique per tenant), password_hash, display_name, status(active/disabled), mfa_enabled, mfa_secret, failed_count, locked_until, created_at` | email 唯一约束改为 `(tenant_id, email)`，否则 A 租户注册过的邮箱 B 租户无法用 |
| `roles` | `id, name, is_system, description` | 6 个内建角色，seed 写入 |
| `permissions` | `id, code, description` | 权限点，如 `product:read` / `data_mode:switch` |
| `role_permissions` | `role_id, permission_id` (UQ) | 角色—权限多对多 |
| `user_roles` | `user_id, role_id` (UQ) | 用户—角色多对多（允许一人多角色，取权限并集） |
| `sessions` | `id, user_id, token_hash, refresh_hash, expires_at, revoked, created_at, user_agent` | Refresh 令牌与登出撤销 |
| `token_denylist` | `jti, expires_at` | Access Token 即时失效（登出/改密） |
| `api_keys` | `id, tenant_id, prefix, key_hash, scopes(JSON), created_by, revoked, expires_at` | 明文只在创建时返回一次 |
| `password_resets` | `id, user_id, token_hash, expires_at, used` | 一次性重置令牌 |
| `login_attempts` | `id, email, ip, ok, created_at` | 失败次数限流统计 |

### 3.4 关键流程设计

- **注册**：仅 `platform_admin` / `tenant_admin` 可创建用户（`POST /api/users`），**不开放公开自助注册**——商业 SaaS 的租户开通是运营动作，不是匿名接口。默认角色 `viewer`。
- **登录**：`argon2.verify` 恒定时间比较；失败累加 `login_attempts`，连续 5 次 / 15 分钟内锁定 15 分钟；成功清空计数并写 `sessions`。
- **Access Token**：HS256，15 分钟过期，claims = `{sub, tenant_id, role, permissions, jti, request_id, iat, exp}`。`permissions` 冗余进 token 以避免每次查库，但角色变更后需靠 `token_denylist` 强制旧 token 失效。
- **Refresh**：`POST /api/auth/refresh` 收不透明 token → 查 `sessions.refresh_hash` → 若命中已撤销记录则判定为**令牌重用**，撤销该用户全部会话；否则轮换新 refresh 并更新哈希。
- **退出登录**：`DELETE /api/auth/logout` → `sessions.revoked=True` + 当前 access `jti` 入 `token_denylist`。
- **密码重置**：`forgot` 生成 15 分钟一次性 token（当前项目无邮件服务，C1 阶段先由管理员读取一次性链接交付，邮件发送留到 C2 并明确标注）；`reset` 成功后撤销全部 sessions + denylist 所有未过期 jti。
- **API Key**：格式 `xb_<prefix>_<random>`，库内只存 `SHA-256(key)`；scope 与 RBAC 权限点共用一套编码；脚本/CI 用它，不复用用户密码。
- **二次验证扩展**：`require_recent_auth(max_age=300)` 依赖检查 token 的 `auth_time` claim；`mfa_enabled` 用户在高敏感操作前需额外校验 TOTP。C0 只落字段与依赖接口，不实现 TOTP 签发/校验。

---

## 4. RBAC 权限设计

### 4.1 角色体系与用户—角色关系

6 个角色（`roles` 表 seed，`is_system=true` 不可删除）：

| 角色 | code | 定位 |
|---|---|---|
| 平台超级管理员 | `platform_admin` | 跨所有租户、管理租户与全局配置；**唯一可切 LIVE / 管理凭证 / 建租户** |
| 租户管理员 | `tenant_admin` | 单一租户内全权，含成员管理与模式切换（SANDBOX 以下） |
| 普通管理员 | `admin` | 租户内业务配置与发布，不可管成员与凭证 |
| 运营人员 | `operator` | 日常经营：商品/订单/库存/广告/执行 Agent |
| 财务人员 | `finance` | 只读财务/损益/对账 + 导出财务数据，不可改业务 |
| 只读用户 | `viewer` | 所有 GET 只读，无任何写权限 |

关系：`users` ↔ `user_roles` ↔ `roles` ↔ `role_permissions` ↔ `permissions`（多对多，权限取并集）。平台超级管理员通过 `user.tenant_id = 0`（保留给平台）标识，配合 PG `BYPASSRLS` 角色或独立的 `platform_admin` RLS policy 跨租户访问。

### 4.2 权限点编码（默认拒绝）

命名规范 `资源:动作`，动作 ∈ `read / write / execute / switch / export / manage`。

| 资源域 | 权限点示例 | 对应代码 |
|---|---|---|
| 商品 | `product:read`, `product:write`, `product:publish` | `/api/products*`、`main.py:112-144` |
| 订单 | `order:read`, `order:write` | `/api/orders*`、`main.py:184-199` |
| 库存 | `inventory:read`, `inventory:write` | `/api/inventory/alerts`、`inventory_service.py` |
| 财务 | `finance:read`, `finance:export` | `/api/finance/pnl`、`reconciler.py` |
| Agent | `agent:execute`, `agent:view_runs` | `/api/agents*`、`master.py` |
| 任务 | `task:submit`, `task:cancel`, `task:seed` | `/api/tasks*`、`dispatcher.py` |
| 数据源 | `data_mode:switch`, `data_source:read` | `/api/data-sources*`、`factory.py` |
| 租户/用户 | `tenant:manage`, `user:manage`, `credential:manage` | 新增 `/api/admin/*` |
| 闭环 | `flow:run` | `/api/business-flow/run` |

**默认拒绝的三处落点**：

1. `require_permission(code)` 依赖：token 的 permissions 不含 code → 直接 `403`，不进入路由函数。
2. `ToolSpec.required_permission`：`registry.call(name, ctx, **kwargs)` 在调用 func 前校验；未声明权限的工具默认 `deny`（白名单制，不是黑名单）。
3. RLS：即使 API/Agent 两道都漏了，数据库层 `USING (tenant_id = current_setting(...))` 再挡一道（§6）。

### 4.3 RBAC 权限矩阵

图例：✅ 允许 · ⚠️ 允许但有附加条件 · ❌ 拒绝（`—` 表示该角色无业务租户上下文）

| 权限点 / 角色 | platform_admin | tenant_admin | admin | operator | finance | viewer |
|---|:---:|:---:|:---:|:---:|:---:|:---:|
| `product:read` | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| `product:write` | ✅ | ✅ | ✅ | ✅ | ❌ | ❌ |
| `product:publish` | ✅ | ✅ | ✅ | ⚠️ 需 `confirm_simulated` | ❌ | ❌ |
| `order:read` | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| `order:write` | ✅ | ✅ | ⚠️ 仅取消/退款 | ❌ | ❌ | ❌ |
| `inventory:read` | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| `inventory:write` | ✅ | ✅ | ✅ | ✅ | ❌ | ❌ |
| `finance:read` | ✅ | ✅ | ⚠️ 经营汇总，不含凭证 | ❌ | ✅ | ⚠️ 仅汇总 |
| `finance:export` | ✅ | ✅ | ❌ | ❌ | ✅ | ❌ |
| `agent:execute` (12 专业 Agent) | ✅ | ✅ | ✅ | ✅ | ⚠️ 仅 finance/business_analyst | ❌ |
| `agent:view_runs` | ✅ | ✅ 本租户 | ✅ 本租户 | ✅ 本租户 | ✅ 本租户 | ✅ 本租户 |
| `agent:execute` (Master) | ✅ | ✅ | ✅ | ✅ | ❌ | ❌ |
| `task:submit` | ✅ | ✅ | ✅ | ✅ 不含 `seed_data` | ❌ | ❌ |
| `task:cancel` | ✅ | ✅ 本租户任务 | ✅ 本租户任务 | ✅ 本租户任务 | ❌ | ❌ |
| `task:seed` (重建数据) | ✅ | ❌ | ❌ | ❌ | ❌ | ❌ |
| `data_mode:switch` → MOCK/PUBLIC | ✅ | ✅ | ❌ | ❌ | ❌ | ❌ |
| `data_mode:switch` → SANDBOX | ✅ | ⚠️ 需凭证已配置 + 二次验证 | ❌ | ❌ | ❌ | ❌ |
| `data_mode:switch` → LIVE | ✅ | ❌ | ❌ | ❌ | ❌ | ❌ |
| `flow:run` (13 步闭环) | ✅ | ✅ | ✅ | ✅ | ❌ | ❌ |
| `tenant:manage` | ✅ | ❌ | ❌ | ❌ | ❌ | ❌ |
| `user:manage` | ✅ | ✅ 本租户 | ❌ | ❌ | ❌ | ❌ |
| `credential:manage` (SPAPI 等) | ✅ | ❌ | ❌ | ❌ | ❌ | ❌ |
| `reconciliation:read` | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |

几点必须说明：

- **finance 角色不能执行写操作**：防止财务人员误改业务数据导致账实不符（Batch B 刚建立的 `on_hand == sum(moves)` 不变式）。
- **`task:seed` 只给 platform_admin**：对应 §1.7 的"任何人提交 seed_data 即可清库"风险。
- **LIVE 切换只给 platform_admin**：与 `live_source.py:54-74` 的"LIVE 强制禁用"是两道独立保护，权限层不允许不代表代码层可以放开。
- **`viewer` 能看 `agent:view_runs`**：审计日志对只读用户可见是合规要求，但受 RLS 限制只能看本租户。

### 4.4 模式切换权限的具体映射

当前 `switch_mode()` 仅检查环境变量（§1.9）。改造后：

```python
# 设计代码（C1/C3 实现，当前文件不修改）
@app.post("/api/data-sources/mode")
def switch_mode(body: ModeBody,
                ctx: AuthContext = Depends(require_permission("data_mode:switch"))):
    target = SourceMode(body.mode.upper())
    # 1) 角色 × 目标模式矩阵（见 4.3）
    if target == SourceMode.LIVE and not ctx.has_role("platform_admin"):
        raise HTTPException(403, "LIVE 模式仅平台超级管理员可切换")
    if target == SourceMode.SANDBOX:
        require_recent_auth(ctx, max_age=300)   # 二次验证扩展点
    # 2) 租户级配置，替代当前全局单行 data_source_config
    return set_mode(target, note=body.note, tenant_id=ctx.tenant_id, actor=ctx.user_id)
```

同时 `factory.set_mode()` / `get_current_mode()` 增加 `tenant_id` 参数，`data_source_config` 加 `tenant_id` 列（见 §6.3 的 D 类处理）。

---

## 5. Agent / Tool 权限上下文与传递链

### 5.1 统一权限上下文 AuthContext

```python
# 设计代码（C4 实现，当前不存在）
@dataclass(frozen=True)
class AuthContext:
    user_id: int
    tenant_id: int
    role: str                      # 主角色（用于展示）
    permissions: frozenset[str]    # 权限并集
    request_id: str
    auth_time: datetime            # 供 require_recent_auth 使用
    source: str = "jwt"            # jwt / api_key / system(内部任务)
```

传递载体用 `contextvars.ContextVar`（与 Batch A 修 P1-04 时已引入的 `_ACTIVE_CALLS` 同一机制，`app/agents/base.py:30-32` 已有先例），不改 `BaseAgent.run()` 的既有 `task` 参数语义——在 `run()` 内部 set/reset context，Celery worker 里同样 set 一次。这样 12 个 Agent 的 `execute()` 签名**无需逐个改**，降低改造面。

### 5.2 权限传递流程图

```
  HTTP 请求
     │  Authorization: Bearer <JWT>
     ▼
  ┌───────────────────────────────────────────────────────────┐
  │ FastAPI 依赖 get_current_user()                           │
  │   jwt.decode → AuthContext(user_id, tenant_id, role,      │
  │              permissions, request_id, auth_time)          │
  └──────────────────────┬────────────────────────────────────┘
                         │ request.state.ctx = ctx
          ┌──────────────┼───────────────┬──────────────────┐
          ▼              ▼               ▼                  ▼
   ┌────────────┐ ┌─────────────────┐ ┌──────────────┐ ┌────────────────┐
   │ 路由依赖    │ │ Master.run()    │ │ Service 查询 │ │ RLS            │
   │ require_    │ │  set ctx to     │ │ 全部 where   │ │ SET LOCAL      │
   │ permission  │ │  ContextVar     │ │ tenant_id=   │ │ app.tenant_id  │
   └─────┬──────┘ └────────┬────────┘ │ ctx.tenant   │ └────────────────┘
         │                 │          └──────────────┘
         ▼                 ▼
  ┌──────────────────────────────────────────────────────────────┐
  │ Master.dispatch() → SPECIALISTS[name].run(params)            │
  │   ContextVar 随调用链传递（同一线程/协程；Batch A 已验证机制） │
  │   ├─ classify(): 意图识别（不接触数据）                       │
  │   ├─ dispatch(): _run() 注入 task_no + ctx                   │
  │   └─ synthesize(): 汇总前再次校验每个 tool_call 的权限        │
  └──────────────────────┬───────────────────────────────────────┘
                         ▼
  ┌──────────────────────────────────────────────────────────────┐
  │ BaseAgent.call_tool(name, **kwargs)  (base.py:96-106 改造)    │
  │   spec = registry.get(name)                                  │
  │   if not ctx.allows(spec.required_permission): DENY          │
  │   result = spec.call(ctx=ctx, **kwargs)                       │
  └──────────────────────┬───────────────────────────────────────┘
                         ▼
  ┌──────────────────────────────────────────────────────────────┐
  │ ToolRegistry.call() (tools.py:95-96 改造)                    │
  │   1. required_permission 校验（白名单，未声明=拒绝）           │
  │   2. tenant_id 强制注入到 Service/Adapter 查询                │
  │   3. 写工具额外 require_recent_auth                           │
  │   4. 记录 tool_call 审计（含 ctx.request_id / tenant_id）      │
  └──────────────────────────────────────────────────────────────┘

  Celery 路径（见 §8）：submit(kind,params,ctx) → 快照入 task_jobs.auth_json
    → worker run_job() set ContextVar + SET LOCAL → 复用同一条 Tool 校验链
```

### 5.3 三条"不得绕过"的硬约束

1. **API 入口**：13 个 Agent 执行路由必须挂 `Depends(require_permission("agent:execute"))`，Master 单独挂 `agent:master_execute`；不存在"直接调 `SPECIALISTS[name].run()` 而不经过依赖"的路径（当前 `main.py:272-277` 就是这样，必须改）。
2. **Tool 层**：`registry.call()` 签名强制带 `ctx`；没有 ctx 的调用（旧脚本直接调 `registry.call(name, **kw)`）在 C1 兼容期内走 `system` 上下文但**只能读 MOCK 数据**、不可写，且打审计日志（§9.3 旧脚本兼容）。
3. **数据层**：Service / Adapter 的查询一律带 `tenant_id`；Agent 无法通过 crafted query（§1.6 的 `?product_id=999`）读到别的租户，因为 `get_product_detail` 内部是 `where(id=:id, tenant_id=:tid)`，命中不到就返回空。

### 5.4 六类敏感操作的额外闸门

| 敏感操作 | 当前位置 | 额外控制 |
|---|---|---|
| 数据模式切换 | `main.py:310-323` / `factory.py:56` | 角色矩阵（§4.4）+ SANDBOX 二次验证 + 租户级配置 |
| 订单操作 | 无下单接口；闭环在 `business_flow.py` | `order:write` + 闭环 `flow:run` 双权限；预留 `cancel_order()`（Batch B 已建、未暴露 API）暴露时必须挂 `order:write` |
| 库存操作 | `inventory_service.py` 四原语 | `inventory:write`；所有原子 UPDATE 的 WHERE 加 `tenant_id`（通过 join product 或冗余列） |
| 财务操作 | `analytics.pnl` / `reconciler` | `finance:read`；导出加 `finance:export` + 审计 |
| 第三方平台授权 | `settings.py:195-209` 环境变量 | `credential:manage`（仅 platform_admin）；C1 起凭证迁 `tenant_credentials` 表，环境变量退化为"平台级默认凭证" |
| 导出与批量查询 | 当前无导出接口 | 新增导出接口必须挂 `*:export`；`limit` 上限沿用 Batch A 的 `Query(ge=1,le=200)` 思路，导出走分页流式，禁止一次性全表 |

---

## 6. 多租户架构设计

### 6.1 23 张表逐表分类

分类口径（每张表只归一类，避免遗漏）：

- **A 类 · 必须加 `tenant_id`**：租户拥有的顶层实体，直接加列并在所有唯一约束里加入 `tenant_id`。
- **B 类 · 通过父级实体关联租户**：子表，本身不加 `tenant_id`，靠 FK 父行继承租户；但为 RLS 与查询性能考虑，**建议冗余 `tenant_id` 列**（见 6.3 说明）。
- **C 类 · 全局共享数据**：平台维护、跨租户相同，不加租户列。
- **D 类 · 平台内部数据**：系统运行表，不属于任何租户业务数据（其中带 actor 的表需冗余 actor_tenant_id 用于审计）。
- **E 类 · 暂时不适合多租户化**：模式/运行时单例，强行租户化会破坏现有语义。

| # | 表 | 分类 | 理由（依据真实字段/代码） |
|---|---|---|---|
| 1 | `suppliers` | **A** | `name` 全局唯一（`models.py:39`）；供应商是租户私有供应链 |
| 2 | `products` | **A** | `sku`/`asin` 全局唯一（`64-65`）；不同租户可有同 SKU |
| 3 | `competitors` | **A** | `tracked_product_id → products`（`98`）；跟随商品归属 |
| 4 | `reviews` | **A** | `product_id → products`（`106`）；评论是租户商品资产 |
| 5 | `customers` | **A** | `email` 全局唯一（`123`）；客户是租户私有 |
| 6 | `orders` | **A** | `order_no` 全局唯一（`144`）；订单必须归属租户 |
| 7 | `order_items` | **B** | `order_id → orders`（`171`）；随订单继承 |
| 8 | `inventory` | **A** | `uq_inventory_product_wh(product_id,warehouse)`（`195`）；库存是租户资产 |
| 9 | `inventory_reservations` | **B** | `product_id → products`（`244`）+ `ref_no`=订单号（`247`）；随商品/订单继承 |
| 10 | `inventory_moves` | **B** | `product_id → products`（`261`）；流水随商品继承 |
| 11 | `shipments` | **B** | `order_id → orders`（`279`）；随订单继承 |
| 12 | `shipment_events` | **B** | `shipment_id → shipments`（`297`）；随运单继承 |
| 13 | `ad_campaigns` | **A** | `campaign_no` 全局唯一（`311`）；广告账户是租户私有 |
| 14 | `ad_metrics` | **B** | `campaign_id → ad_campaigns`（`331`）；随活动继承 |
| 15 | `purchase_orders` | **A** | `po_no` 全局唯一（`348`）；采购单是租户私有 |
| 16 | `purchase_items` | **B** | `po_id → purchase_orders`（`367`）；随采购单继承 |
| 17 | `refunds` | **B** | `order_id → orders`（`384`）；随订单继承 |
| 18 | `finance_txns` | **A** | `txn_no` 全局唯一（`402`）；`ref_id` 是非 FK 弱关联（`406`），必须显式加 tenant_id |
| 19 | `fx_rates` | **C** | `uq_fx_date_pair(rate_date,pair)`（`418`）；汇率是市场公共数据，平台维护一份即可 |
| 20 | `agent_runs` | **D**（带 actor_tenant_id） | `task_no` 弱关联（`438`）；审计日志需按租户过滤，加 `tenant_id` 仅用于过滤，不参与业务 |
| 21 | `data_source_config` | **E** | 当前是全局单行（`factory.py:45-53`），模式是进程级语义；多租户下改为"平台默认 + 租户级覆盖表"两张，原表保留为平台默认 |
| 22 | `task_jobs` | **D**（带 tenant_id） | 任务必须携带提交者租户（§1.7）；加 `user_id/tenant_id/request_id/auth_json` |
| 23 | `queue_workers` | **E** | worker 心跳是基础设施（`models.py:485-503`），不属于任何租户 |

统计（逐表复核）：
- A 类 **10 张**：`suppliers, products, competitors, reviews, customers, orders, inventory, ad_campaigns, purchase_orders, finance_txns`（序号 1,2,3,4,5,6,8,13,15,18）
- B 类 **8 张**：`order_items, inventory_reservations, inventory_moves, shipments, shipment_events, ad_metrics, purchase_items, refunds`（序号 7,9,10,11,12,14,16,17）
- C 类 **1 张**：`fx_rates`（序号 19）
- D 类 **2 张**：`agent_runs, task_jobs`（序号 20,22）
- E 类 **2 张**：`data_source_config, queue_workers`（序号 21,23）

合计 10 + 8 + 1 + 2 + 2 = **23 张**，与 `Base.metadata.tables` 实测数一致 ✓

### 6.2 租户隔离的三道防线

| 防线 | 机制 | 失败模式 | 兜底 |
|---|---|---|---|
| 第一道：API 依赖 | `require_tenant_match()` 校验 JWT 的 `tenant_id` 与路径/查询参数一致 | 开发者忘记挂依赖 | 第二道 |
| 第二道：ORM 查询过滤 | 所有 Service / Tool 查询显式 `where(tenant_id = ctx.tenant_id)`；封装 `tenant_query(Model, ctx)` helper，禁止裸 `select(Model)` | 开发者忘记加条件 | 第三道 |
| 第三道：PostgreSQL RLS | 每张 A/B/D-tenant 表 `ENABLE ROW LEVEL SECURITY`，policy `USING (tenant_id = current_setting('app.current_tenant_id')::int)`；事务开始时 `SET LOCAL app.current_tenant_id = :tid` | 忘记设 current_setting → policy 拒绝（默认无行可见），fail-closed | 迁移/脚本显式设值 |

**关键设计决定**：B 类子表虽然可通过 FK 继承租户，仍**冗余 `tenant_id` 列**。理由：RLS policy 是逐表的，若子表没有 tenant_id 列，就要写 `EXISTS (SELECT 1 FROM orders WHERE ...)` 这样的子查询 policy，每层嵌套都要写一遍，易错且慢。冗余列 + FK 组合（`(tenant_id, order_id) → orders(tenant_id, id)`）能让所有 policy 统一成一行表达式，代价是每行多 4 字节。

### 6.3 PostgreSQL RLS 评估：值得采用

**结论：值得，且与 ORM 过滤组合使用，而不是二选一。**

采用理由（基于实测环境）：

1. 当前已是 **PostgreSQL 16.15**（`information_schema` 实测），RLS 是原生能力，不需要换库、不需要新增服务。
2. 隔离要求覆盖"Agent 间接访问""后台任务""导出结果"多条路径，应用层过滤只要在**任一**新代码路径漏写就泄露；RLS 是数据库层的最后一道，fail-closed。
3. 23 张表 + 未来新增表，靠代码审查保证"每张表都加条件"不可持续；RLS 一旦在表上启用，新表只要加 tenant_id 列就能复用同一 policy 模板。

与 ORM 过滤的组合方案：

```sql
-- C2 迁移执行per-table（设计，当前不执行）
ALTER TABLE products ENABLE ROW LEVEL SECURITY;
ALTER TABLE products FORCE ROW LEVEL SECURITY;   -- 连表owner也受策略约束
CREATE POLICY tenant_isolation ON products
    USING (tenant_id = current_setting('app.current_tenant_id', true)::int)
    WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true)::int);
-- 平台管理员专用：BYPASSRLS 角色 或 current_setting('app.is_platform_admin')='1' 分支
```

```python
# 与 app/db/session.py:71-82 的 session_scope() 结合（设计）
@contextmanager
def tenant_scope(tenant_id: int, *, platform_admin: bool = False):
    with session_scope() as s:
        s.execute(text("SELECT set_config('app.current_tenant_id', :tid, true)"), {"tid": str(tenant_id)})
        s.execute(text("SELECT set_config('app.is_platform_admin', :p, true)"), {"p": "1" if platform_admin else "0"})
        yield s
```

`SET LOCAL`（`set_config(..., true)`）只在事务内生效，与 `session_scope()` 的事务边界天然契合；事务结束自动失效，不会串到下一个请求。

**必须正视的 RLS 代价**（写进风险 §12）：

- **迁移与 seed 脚本**：`set_config` 未设置时 policy 返回 false，脚本会"看不到任何行"或插入被 `WITH CHECK` 拒绝。因此迁移脚本必须显式 `SET LOCAL app.current_tenant_id = 1`（默认租户）后再操作；`alembic` 迁移本身建议用 `BYPASSRLS` 角色执行。
- **性能**：子查询 policy 会拖慢；本设计统一用冗余列避免。
- **超级管理员**：PG 的 `BYPASSRLS` 属性是角色级，不能按请求切换；若不用独立角色，就靠 policy 里的 `app.is_platform_admin` 分支——这需要确保只有服务端能设置该 GUC，绝不能从前端参数传入。
- **C 类 `fx_rates` 不启用 RLS**：全局共享表若启用会挡住普通租户读取。

### 6.4 第三方凭证的租户化

当前 8 个凭证全是进程级环境变量（`settings.py:195-209`），这是 SaaS 化的硬阻塞。设计：

- 新增 `tenant_credentials` 表：`(tenant_id, platform, credential_json_encrypted, status, updated_by)`，唯一键 `(tenant_id, platform)`。
- `credential_json` 用 `cryptography.Fernet` 加密，主密钥来自环境变量 `XBORDER_CREDENTIAL_MASTER_KEY`（**不落库**）；读取时按 ctx.tenant_id 取行，绝无跨租户读取路径。
- `sandbox_source.py:227-228` 与 `live_source.py:43-49` 改为从 `tenant_credentials` 取，环境变量 Retained 为"平台默认凭证"，仅当租户未配置时回退且记审计。
- `spapi_requests.jsonl`（`sandbox_source.py:285`）改为结构化日志并带 `tenant_id` / `request_id`，文件路径可按租户分目录 `data/logs/tenant_<id>/spapi_requests.jsonl`。

---

## 7. API 安全改造清单

按当前 `app.routes` 的实际路径逐条列出目标依赖。图例：`pub`=无需认证（仅 3 个）、`auth`=需登录、`P:x`=需权限点、`tenant`=需租户匹配、`mfa`=二次验证扩展点。

### 7.1 基础与系统（4 条）

| 方法 路径 | 现状 | 目标依赖 | 备注 |
|---|---|---|---|
| GET `/api/health` | 无鉴权 | `pub`（受限信息） | 当前暴露 `cors_origins`/`bootstrap`/`llm` 详情（`main.py:84-98`），生产建议精简为 `{status, env, version}`，详细信息移入需认证的 `/api/admin/diagnostics` |
| GET `/docs` `/openapi.json` `/redoc` | 框架默认开放 | 生产环境关闭或挂 `platform_admin` | `app = FastAPI(...)` 未设 `docs_url=None`（`main.py:60-62`） |

### 7.2 经营 / 商品 / 供应商 / 利润（14 条）

| 方法 路径 | 行号 | 现状 | 目标依赖 |
|---|---|---|---|
| GET `/api/overview` | 101 | 无 | `auth + P:finance:read` |
| GET `/api/products` | 112 | 无 | `auth + P:product:read + tenant` |
| GET `/api/products/{id}` | 118 | 无 | `auth + P:product:read + tenant` |
| POST `/api/products/{id}/publish` | 131 | 业务确认 | `auth + P:product:publish + tenant + mfa` |
| GET `/api/products/{id}/listing-check` | 142 | 无 | `auth + P:product:read + tenant` |
| GET `/api/suppliers` | 148 | 无 | `auth + P:product:read + tenant` |
| GET `/api/suppliers/compare` | 153 | 无 | `auth + P:product:read + tenant` |
| GET `/api/suppliers/advice/{id}` | 158 | 无 | `auth + P:product:read + tenant` |
| GET `/api/profit/{id}` | 164 | 无 | `auth + P:finance:read + tenant` |
| GET `/api/profit` | 178 | 无 | `auth + P:finance:read + tenant` |
| GET `/api/orders` | 184 | 无 | `auth + P:order:read + tenant` |
| GET `/api/orders/{order_no}` | 189 | 无 | `auth + P:order:read + tenant` |
| GET `/api/orders-anomalies` | 197 | 无 | `auth + P:order:read + tenant` |
| GET `/api/inventory/alerts` | 202 | 无 | `auth + P:inventory:read + tenant` |

### 7.3 物流 / 财务 / 分析 / 对账（7 条）

| 方法 路径 | 行号 | 现状 | 目标依赖 |
|---|---|---|---|
| GET `/api/logistics/carriers` | 207 | 无 | `auth + P:order:read + tenant` |
| GET `/api/finance/pnl` | 225 | 无 | `auth + P:finance:read + tenant` |
| GET `/api/analytics/products` | 232 | 无 | `auth + P:finance:read + tenant` |
| GET `/api/analytics/ads` | 237 | 无 | `auth + P:finance:read + tenant` |
| GET `/api/analytics/suppliers` | 242 | 无 | `auth + P:finance:read + tenant` |
| GET `/api/reconciliation` | 247 | 无 | `auth + P:reconciliation:read + tenant` |

### 7.4 Agent / 数据源（6 条）

| 方法 路径 | 行号 | 现状 | 目标依赖 |
|---|---|---|---|
| GET `/api/agents` | 261 | 无 | `auth + P:agent:view_runs` |
| POST `/api/agents/master/run` | 266 | 无 | `auth + P:agent:master_execute + tenant` |
| POST `/api/agents/{name}/run` | 272 | 无 | `auth + P:agent:execute + tenant` |
| GET `/api/agents/runs` | 280 | 无 | `auth + P:agent:view_runs + tenant` |
| GET `/api/data-sources` | 300 | 无 | `auth + P:data_source:read + tenant` |
| GET `/api/data-sources/platforms` | 305 | 无 | `auth + P:data_source:read` |
| POST `/api/data-sources/mode` | 310 | env 开关 | `auth + P:data_mode:switch + tenant + mfa`；替换 env 闸门（保留 env 作为总开关的 and 条件） |

### 7.5 闭环 / 压测 / 队列（7 条）

| 方法 路径 | 行号 | 现状 | 目标依赖 |
|---|---|---|---|
| POST `/api/business-flow/run` | 327 | 无 | `auth + P:flow:run + tenant` |
| GET `/api/stress-test` | 332 | 无 | `auth + P:agent:execute + tenant` |
| GET `/api/queue/health` | 344 | 无 | `auth + P:task:read`；注意当前泄露 `redis_url`（`dispatcher.py:109`），生产应脱敏 |
| POST `/api/tasks` | 350 | 无 | `auth + P:task:submit + tenant` + kind 白名单（`seed_data` 需 `task:seed`） |
| GET `/api/tasks` | 361 | 无 | `auth + P:task:read + tenant`（只列本租户任务） |
| GET `/api/tasks/{job_no}` | 366 | 无 | `auth + P:task:read + tenant`（校验 job 的 tenant_id 与 ctx 一致） |
| POST `/api/tasks/{job_no}/cancel` | 374 | 无 | `auth + P:task:cancel + tenant`（同上校验） |

### 7.6 新增的认证管理接口（C1 实现）

`POST /api/auth/register`（管理员建用户，非公开）、`POST /api/auth/login`、`POST /api/auth/refresh`、`DELETE /api/auth/logout`、`POST /api/auth/forgot`、`POST /api/auth/reset`、`GET /api/auth/me`、`POST /api/auth/api-keys`、`DELETE /api/auth/api-keys/{id}`、`GET /api/admin/users`、`POST /api/admin/tenants`、`GET /api/admin/audit`。

### 7.7 前端配套（不允许只在前端做权限）

- `web/src/lib/api/client.ts:44-45` 当前请求头只有 `Content-Type`（实测），改造为统一注入 `Authorization: Bearer <access_token>`，refresh 401 自动续期一次。
- 路由守卫 + 按钮级禁用**只做体验优化**，不能作为安全边界；所有权限必须在后端 §7.1-7.6 的依赖里再次强制。
- Token 存 `httpOnly + Secure + SameSite=Strict` Cookie（配合 CSRF token）或内存 + 刷新 Cookie；避免 `localStorage` 长期存放 access token。CORS 的 `allow_credentials=False`（`main.py:71`）若改用 Cookie 需重新评估为 True + 严格白名单，二者只能选一，设计选 Cookie 方案时同步收紧 CSRF。

---

## 8. Celery 租户上下文设计

### 8.1 问题回顾（§1.7 证据）

`dispatcher.submit(kind, params)` 只把 `[job_no, params]` 放进 Celery 消息（`dispatcher.py:59-61`）；`task_jobs` 表无身份字段（`models.py:457-483`）；worker 的 `run_job()` 无从得知提交者。

### 8.2 上下文传递方案

```
API submit(kind, params, ctx=Depends(...))
  │
  ├─ jobstore.create_job(kind, params, queue,
  │       auth_json = {user_id, tenant_id, role, permissions, request_id, auth_time, source})
  │       ↑ 新增字段 task_jobs.auth_json（Text，JSON）
  │
  ├─ TASK_MAP[kind].apply_async(args=[job_no, params])   ← 消息体不变，避免凭证进 broker
  │
  ▼
Worker run_job(job_no, kind, params)
  ├─ auth = jobstore.get_auth(job_no)      ← 从 task_jobs.auth_json 读（唯一真相）
  ├─ ctx  = AuthContext(**auth)
  ├─ with tenant_scope(ctx.tenant_id):     ← SET LOCAL app.current_tenant_id
  │      set_current_context(ctx)          ← ContextVar，供 Agent/Tool 链复用
  │      result = _dispatch(kind, params, ctx)
  └─ mark_finished(...)
```

**为什么凭证/上下文不直接塞进 Celery 消息**：消息会落在 Redis / PG 队列表里（`celery_app.py` 的 broker），且 `result_expires=24h`；把完整 token 放进消息会扩大泄露面。只放不敏感的 `auth_json`（无 token 原文），敏感操作（切模式、导出）在 worker 侧**重新校验权限**且不允许执行需要 `mfa` 的操作——需要 mfa 的操作只能同步走 API，不能异步提交（写进设计约束）。

### 8.3 任务类型 × 权限映射（submit 时校验，worker 时复核）

| kind | 提交所需权限 | worker 侧复核 | 备注 |
|---|---|---|---|
| `business_flow` | `flow:run` | 复核 `flow:run` | 写库任务，必须带 tenant_scope |
| `stress_suite` | `agent:execute` | 只读，仍需 tenant 防止跨租户读数 | |
| `master_agent` | `agent:master_execute` | 复核 + 工具层逐次校验 | 禁止含 mfa 操作 |
| `specialist_agent` | `agent:execute` | 复核 + 工具层逐次校验 | params.agent 白名单 |
| `reconcile` | `reconciliation:read` | 只读对账 | 对账 SQL 全部加 tenant |
| `seed_data` | `task:seed`（仅 platform_admin） | 复核 + 强制 `tenant_id=1` | 当前 `reset=True` 可清库（§1.7），必须最高权限 |

### 8.4 任务撤销与结果读取的租户校验

- `cancel_job(job_no)`（`dispatcher.py:81-96`）：先 `get_job()`，比对 `job.tenant_id == ctx.tenant_id`，不符返回 404（不暴露任务存在性）。
- `job_status()` / `list_jobs()`：查询加 `where(tenant_id = ctx.tenant_id)`；`list_recent()` 当前只有 `limit/kind/status` 过滤（`jobstore.py:101-108`），改造后强制带 tenant。
- `task_jobs.result_json` 可能含业务数据（`jobstore.py:76-79`），读取时同样受租户校验；`GET /api/tasks/{job_no}?with_result=true`（`main.py:367`）是目前最直接的跨租户数据泄露面之一。
- 演示状态文件 `data/demo_state.json`（§1.8）：C4 把 `_DEMO_STATE` 改为按 `(tenant_id, batch_no)` 隔离，文件路径 `data/logs/tenant_<id>/demo_state.json`；与 P1-06 的"状态入表"合并考虑，长期方案是 `flow_batches` 表。

---

## 9. 数据迁移方案

### 9.1 总原则

- **不删除历史数据、不重建数据库、不清空业务库**；历史 2952 订单 / 500 商品 / 11898 流水全部保留。
- 所有结构变更通过 **Alembic**（当前 head 为 `0004_domain_check_constraints`，已实测确认），新增 `0005_auth_rbac` / `0006_tenant_columns` / `0007_rls_policies` 三个 revision，顺序执行。
- 每个 revision 的 `upgrade()` 幂等、`downgrade()` 可回滚；迁移前后做行数与金额指纹比对（复用 Batch B 的 `scripts/check_schema_drift.py` 与 `_pg_*_baseline.json` 取证方式）。

### 9.2 单租户历史数据归属默认租户

```
DEFAULT_TENANT_ID = 1   （默认租户 "default"，platform_admin 所属 tenant_id = 0）
```

- `0006_tenant_columns`：对 A 类 10 张表与 D 类 `agent_runs`/`task_jobs`、B 类 8 张子表统一 `ADD COLUMN tenant_id INTEGER NOT NULL DEFAULT 1`。
  - 对 A 类唯一约束：先 `DROP CONSTRAINT` 旧的（如 `products_sku_key`），再 `ADD CONSTRAINT uq_products_tenant_sku UNIQUE (tenant_id, sku)`；所有历史行 tenant_id=1，唯一性不变，不会冲突。
  - 对外键：B 类子表把 `(子列) REFERENCES 父` 改为 `(tenant_id, 子列) REFERENCES 父(tenant_id, id)`，需父表先加 `(tenant_id, id)` 唯一约束。
- `0005_auth_rbac`：建 §3.3 的 10 张认证表，seed 6 个角色 + 权限点 + platform_admin 用户（密码从环境变量 `XBORDER_BOOTSTRAP_ADMIN_PASSWORD` 读，不写死进迁移文件）。
- `0007_rls_policies`：按 §6.3 对 A/B/D-tenant 表 `ENABLE + FORCE RLS` 并建 policy；`fx_rates` / `data_source_config` / `queue_workers` 不启用。

### 9.3 迁移失败回滚

| 阶段 | 失败场景 | 回滚策略 |
|---|---|---|
| 加列 | 某表加列失败 | PG DDL 事务性，`0006` 整体回滚，无残留列 |
| 唯一约束重建 | 新唯一约束冲突（理论上不会，历史都 tenant=1） | 事务回滚，旧约束保持 |
| RLS 启用 | policy 语法错误 / `current_setting` 类型问题 | 事务回滚；**先在新库演练**，再上生产 |
| seed 管理员 | 密码环境变量缺失 | 迁移抛错中止，`0005` 整体回滚；不产生半初始化的用户体系 |
| 数据回填 | tenant_id 默认值不符预期 | 逐表 `UPDATE ... SET tenant_id=1 WHERE tenant_id IS NULL`（默认已填，仅兜底） |

演练要求（沿用 Batch B 已验证的模式）：独立临时 PG 库 `xborder_c0_verify` 做空库初始化 + 失败恢复；真实库升级前用 `pg_dump` 逻辑备份（**不删 volume、不重建**）；升级后跑 `validate_data.py` 13/13 + `check_schema_drift.py` + 金额指纹比对。

### 9.4 旧 API 兼容策略（渐进式，不搞大爆炸）

| 阶段 | 行为 | 退出条件 |
|---|---|---|
| C1 兼容期 | 未带 token 的请求映射到默认租户（`tenant_id=1`），走 `viewer`/`operator` 的只读权限；写接口返回 401 提示需登录 | 前端全部接入 token |
| C2 | 读接口未带 token 一律 401；写接口早已 401 | 所有脚本完成身份改造 |
| C3 | 移除兼容分支，`XBORDER_AUTH_DISABLED` 仅开发模式可用 | 生产环境常驻关闭 |

**环境变量兼容开关**：`XBORDER_AUTH_DISABLED=1` 仅在 `environment != production` 时生效（`settings.py:133,159` 已有 `is_production` 判定可复用），生产环境设置该变量直接报错退出，防止误配导致全站裸奔。

### 9.5 旧脚本如何获得合法执行身份

| 脚本 | 当前行为 | 改造后 |
|---|---|---|
| `scripts/init_db.py` | 直连库建表/seed | 属于运维脚本，用 `platform_admin` API Key + `tenant_id=0`，不经过 API 路由 |
| `scripts/validate_data.py` | 只读对账 | 用只读 API Key（scope=`reconciliation:read`），保持命令行可跑 |
| `scripts/check_schema_drift.py` | 直连 `information_schema` | 同上，库结构检查属于运维，走本机直连但记录审计 |
| `scripts/run_business_flow.py` / `demo_phase4.py` | 直接调 `run_full_flow()` | 改为通过 `POST /api/business-flow/run` 带 API Key；或本地直调用 `AuthContext(source="system", tenant_id=1)` 并打印审计 |
| `scripts/run_agents.py` / `run_stress.py` | 直接调 Agent | 同上，`system` 上下文 + 强制只读工具 |
| `scripts/run_worker.py` | 启动 worker | worker 从 `task_jobs.auth_json` 恢复身份，脚本本身不需要用户身份 |

统一约定：`system` 来源的上下文**不能**执行 `data_mode:switch` / `credential:manage` / `task:seed`，只能读写默认租户的演示数据。

### 9.6 MOCK 模式与本地开发

- MOCK / PUBLIC 数据适配器（`app/adapters/mock_source.py` / `public_source.py`）本身是只读数据源，租户化后按 `ctx.tenant_id` 过滤派生数据；MOCK 的 seed 逻辑（`generator.py`）默认灌入 `tenant_id=1`。
- 本地 `pytest`：`tests/conftest.py` 的 `isolated_db` fixture 继续用独立库/schema，新增 `auth_client` fixture 自动注入测试用户 JWT；已有 113 个测试不得因认证改造而删除或降低断言，只补依赖注入。
- `XBORDER_LLM_DISABLED=1` 的确定性测试约定保持不变。

### 9.7 平台超级管理员与租户管理员的边界

| 维度 | platform_admin (tenant_id=0) | tenant_admin (tenant_id≥1) |
|---|---|---|
| 可见数据 | 全部租户（BYPASSRLS 或 policy 分支） | 仅本租户（RLS 强制） |
| 建租户 | ✅ | ❌ |
| 管成员 | ✅ 全部 | ✅ 本租户 |
| 凭证管理 | ✅ 平台默认凭证 | ✅ 本租户凭证（不能看别的租户） |
| 模式切换 | 含 LIVE | 仅 MOCK/PUBLIC/SANDBOX |
| `task:seed` | ✅（tenant_id=1 默认租户） | ❌ |
| 审计日志 | 看全部 | 仅本租户 |

**硬边界**：`tenant_admin` 即使篡改 JWT 的 `tenant_id` claim 也无效——JWT 用服务端密钥签名，且 RLS 会对篡改后的值做 policy 校验；若把 `tenant_id` 改成不存在的租户，查不到任何行（fail-closed），不会串到别的租户。

---

## 10. 测试方案

分五组，全部为 C1+ 实施时的待执行方案；本阶段未执行任何新增测试。原有 113 个测试（`tests/` 下，Batch B 实测 `113 passed`）必须全部保持通过，不得删旧测试或降低断言。

### 10.1 认证测试（新文件 `tests/test_auth.py`）

| 用例 | 断言 |
|---|---|
| 注册/建用户 | 仅 `tenant_admin` 可建；普通用户调用 403 |
| 登录成功 | 返回 JWT + refresh；claims 含 sub/tenant_id/role/request_id |
| 密码错误 | argon2 verify 失败；`login_attempts` +1 |
| 登录失败限制 | 连续 5 次 → 第 6 次 423 + `locked_until` 非空 |
| Access 过期 | 伪造过期 token → 401，不进入路由 |
| Refresh 轮换 | refresh 成功后旧 refresh 失效 |
| Refresh 重用检测 | 用已撤销 refresh 再次请求 → 撤销该用户全部 sessions |
| 登出 | logout 后 access jti 命中 denylist → 401 |
| 密码重置 | 一次性 token 用第二次 → 400；重置后所有 sessions 失效 |
| API Key | 明文仅创建时返回；用 hash 比对；scope 不含的权限 403 |
| 二次验证扩展点 | `require_recent_auth(300)` 对 `auth_time` 超时的 token 返回 403 |

### 10.2 RBAC 矩阵测试（新文件 `tests/test_rbac.py`）

- 参数化遍历 §4.3 矩阵的每一行 × 6 角色：期望允许返回 2xx，期望拒绝返回 403；矩阵表作为测试常量，与文档同源。
- 默认拒绝测试：新建一个无 `required_permission` 的工具 → `registry.call()` 必须抛 `PermissionError`。
- 多角色并集：`user_roles` 配 `viewer + finance` → 有 `finance:read`、无 `product:write`。
- 跨角色提权：普通用户自建 `platform_admin` 角色 → 403。

### 10.3 租户隔离测试（新文件 `tests/test_tenant_isolation.py`，双租户 fixture）

必须证明的四件事（任务书 §4 的四条保证）：

| 保证 | 用例 | 断言 |
|---|---|---|
| A 不能读 B | A 的 token 查 `/api/orders/{B订单号}` | 404，不泄露存在性 |
| A 不能改 B | A 的 token `POST /api/products/{B商品}/publish` | 403/404，库内 B 商品状态未变 |
| A 不能经 Agent 间接读 B | A 的 token `POST /api/agents/product_selection/run` 带 `params.product_id=B商品ID` | 返回空/无该商品，日志无 B 数据 |
| 后台任务不丢上下文 | A 提交 `business_flow` → worker 执行 | `task_jobs.auth_json.tenant_id=A`；写出的订单 `tenant_id=A` |

补充用例：

- 23 张表逐表插入两租户同名记录（如同 SKU、同 email、同 order_no）→ 全部成功（唯一约束含 tenant_id）。
- RLS fail-closed：`SET LOCAL app.current_tenant_id` 未设置时，查询返回 0 行且插入被拒。
- `platform_admin` 跨租户读成功；`tenant_admin` 改 JWT tenant_id 后查不到数据。
- 文件/日志隔离：两个租户各跑一次 SANDBOX dry_run → 日志分别落在 `tenant_<id>/` 目录，且各文件只含自己的 request_id。
- 导出隔离：A 调 `finance:export` → 文件中无 B 的订单号。

### 10.4 迁移测试（新文件 `tests/test_c0_migrations.py`）

- 空库 `alembic upgrade head`：所有认证表 + tenant_id 列 + RLS policy 存在，行数 0。
- 现有库升级（`xborder` 副本）：2952 订单 / 500 商品 / 11898 流水数量与金额 md5 指纹不变；所有历史行 `tenant_id=1`。
- 重复升级幂等：第二次 `upgrade head` 无操作。
- downgrade 回滚：`0007 → 0006 → 0005 → 0004` 后 tenant_id 列与 policy 消失，原唯一约束恢复，13/13 对账仍通过。
- 失败恢复：临时库制造脏数据（如重复 email）→ 唯一约束重建失败 → 整条迁移回滚，版本不变。

### 10.5 回归与验收

```bash
PY=/e/soft/miniconda/python.exe
export XBORDER_DB_URL=postgresql+psycopg://postgres@127.0.0.1:5433/xborder
$PY -m pytest tests -q --no-header        # 原 113 + 新增用例，必须全绿
$PY scripts/validate_data.py              # 13/13
$PY scripts/check_schema_drift.py         # exit 0（ORM ↔ 库一致）
$PY -m alembic -c alembic.ini current     # head = 0007_...
```

重点回归 Batch A 的 P0-3 库存闸门 / P0-1 bootstrap / P1-04 Agent 隔离 / CORS 闸门，以及 Batch B 的 6 个 PG 并发用例、16 个生命周期用例、CHECK 约束、金额精度；每一组都要在"带 AuthContext"的新路径下重跑，证明权限改造没破坏数据正确性。

---

## 11. 实施顺序及风险评估

### 11.1 分批次实施顺序（C0 之后的批次建议）

| 批次 | 内容 | 依赖 | 关键交付 | 风险 |
|---|---|---|---|---|
| **C1** | 认证地基：`0005_auth_rbac` + 登录/令牌/登出/API Key + `AuthContext` 依赖原型 | C0 | 能登录、能识别用户；旧脚本用 API Key | 中：令牌失效语义易错 |
| **C2** | 租户列与 RLS：`0006_tenant_columns` + `0007_rls_policies` + `tenant_scope` | C1 | 23 表租户归属、历史数据归默认租户 | **高**：改唯一约束 + 启用 RLS 会影响全部查询 |
| **C3** | RBAC 全面挂载：38 路由逐条加依赖 + 矩阵测试 | C1、C2 | 默认拒绝生效 | 中：漏挂一个路由就是漏洞 |
| **C4** | Agent/Tool/Celery 权限链 + 凭证租户化 + 模式切换改造 | C2、C3 | Agent 不能越权、worker 带上下文 | **高**：ContextVar 传递与 Batch A 的 `_ACTIVE_CALLS` 机制叠加，需并发回归 |
| **C5** | 前端接入 + 旧脚本改造 + 兼容开关关闭 + 全量验收 | C1-C4 | 生产可关闭 `XBORDER_AUTH_DISABLED` | 中：前端 token 存储与刷新 |

**为什么 C2 在 C3 之前**：RLS 是兜底；先启用 RLS 再挂路由依赖，即便某个路由漏挂权限，数据库仍不泄露。反过来先挂依赖再启 RLS，中间窗口期是"看起来有权限、实际能跨租户读"。

### 11.2 风险登记

| 风险 | 等级 | 触发条件 | 缓解 |
|---|---|---|---|
| RLS 迁移导致现有查询全部返回空 | 高 | `current_setting` 未在事务内设置 | 迁移前在临时库演练；`tenant_scope` 封装所有 session；迁移期间脚本显式设值 |
| 唯一约束重建冲突 | 中 | 历史存在跨租户重复值 | 实测：历史全部 tenant=1，唯一键加 tenant_id 后不变；仍做预扫描 |
| JWT 密钥泄露 | 高 | 密钥进代码库/日志 | 环境变量 `XBORDER_JWT_SECRET`，不落库不进日志；定期轮换 + denylist |
| ContextVar 在线程池/多进程丢失 | 中 | FastAPI 同步路由跑在 AnyIO 线程池 | Batch A 已验证 ContextVar 在同线程内隔离；Celery 用 `task_jobs.auth_json` 显式恢复，不依赖跨进程传播 |
| 权限矩阵与代码不同步 | 中 | 新增路由未登记 | 测试常量与文档同源；CI 检查"路由数 == 矩阵行数" |
| 多租户下演示状态文件互相清理 | 中 | `_DEMO_STATE` 仍是模块全局 | C4 按 tenant+batch 分目录；长期入表 |
| 二次验证被跳过 | 中 | 异步任务绕过 mfa | 设计约束：需 mfa 的操作禁止异步提交，只能同步 API |
| 生产误开 `XBORDER_AUTH_DISABLED` | 高 | 环境变量误配 | `is_production` 时设置即抛错退出（`settings.py:159` 已有判定） |

---

## 12. 预计修改文件清单（C1-C5，当前均未修改）

### 12.1 新增文件

| 文件 | 用途 |
|---|---|
| `app/auth/__init__.py` / `jwt.py` / `passwords.py` / `dependencies.py` / `context.py` | 认证实现与 AuthContext |
| `app/api/auth_routes.py` | 认证与用户管理接口 |
| `app/services/tenant_service.py` | 默认租户、租户创建 |
| `migrations/versions/0005_auth_rbac.py` / `0006_tenant_columns.py` / `0007_rls_policies.py` | 三个迁移 |
| `tests/test_auth.py` / `test_rbac.py` / `test_tenant_isolation.py` / `test_c0_migrations.py` | 四组新测试 |
| `config/auth_settings.py`（或并入 `settings.py`） | JWT 密钥/TTL、mfa 开关 |

### 12.2 需修改的现有文件（按代码位置）

| 文件 | 关键位置 | 改动 |
|---|---|---|
| `requirements.txt` | 全文 | + PyJWT、argon2-cffi、cryptography |
| `app/api/main.py` | `:60-76` app 与中间件 | 挂认证中间件/异常 handler；`:80-382` 全部路由挂依赖（§7） |
| `app/db/models.py` | 23 个类 | A/D 类加 tenant_id；B 类冗余 tenant_id + 复合 FK；新增 10 张认证表类 |
| `app/db/session.py` | `:71-82` `session_scope()` | 增加 `tenant_scope()` 封装与 `set_config` |
| `app/agents/base.py` | `:96-106` `call_tool()`、`:118-145` `run()` | set/reset AuthContext ContextVar；工具调用前校验权限 |
| `app/agents/tools.py` | `:15-39` `ToolSpec`、`:95-96` `call()` | 加 `required_permission`；白名单默认拒绝；注入 tenant |
| `app/agents/master.py` | `:126-153` dispatch/_run | 传递 ctx；synthesize 前复核 tool_call 权限 |
| `app/agents/specialists.py` | 12 个 `tools = [...]` | 如工具新增权限位，声明各 Agent 可用工具白名单 |
| `app/queue/dispatcher.py` | `:40-65` submit、`:81-96` cancel | 接收 ctx、写 `auth_json`、按 tenant 过滤任务 |
| `app/queue/jobstore.py` | `:34-45` create_job、`:101-108` list_recent | 新增 auth_json 字段与 tenant 过滤 |
| `app/queue/tasks.py` | `:23-49` run_job、`:52-90` _dispatch | 恢复 ctx + tenant_scope；kind×权限复核 |
| `app/adapters/factory.py` | `:45-75` get/set_mode | tenant_id 参数、租户级模式配置 |
| `app/adapters/sandbox_source.py` | `:227-228`、`:282-288` | 凭证按租户取、日志带 tenant/request_id |
| `app/adapters/live_source.py` | `:43-49` | 凭证按租户取；LIVE 权限检查 |
| `app/services/business_flow.py` | `:54-55` `_DEMO_STATE` | 按 tenant/batch 分状态；写操作走 ctx |
| `app/services/inventory_service.py` | 四原语 | WHERE 加 tenant 条件 |
| `app/services/analytics.py` / `reconciler.py` | 全部查询 | 加 tenant 过滤 |
| `config/settings.py` | `:133-193`、`:195-209` | + auth 配置、凭证主密钥、`is_production` 强制校验 |
| `web/src/lib/api/client.ts` | `:44-45` | 注入 Authorization、刷新逻辑 |
| `web/src/App.tsx`（或路由入口） | 全文 | 路由守卫与按钮禁用（体验层，非安全边界） |
| `tests/conftest.py` | fixture 区 | + auth_client / tenant_a / tenant_b fixture |
| `README.md` | 启动说明 | 认证配置、默认管理员、迁移步骤 |

---

## 13. 仍然存在的安全风险（本设计未覆盖 / 无法消除）

1. **无公开自助注册与邮件服务**：密码重置的交付依赖管理员读取一次性链接（`§3.4`），在 C2 接入邮件服务前，这不是完整的自助流程。不引入邮件服务是"不引入不必要服务"的取舍，但必须在产品文案里如实说明。
2. **JWT 密钥即最高权限**：一旦 `XBORDER_JWT_SECRET` 泄露，攻击者可伪造任意 tenant_id / role 的 token。RLS 能挡住"不存在的租户"，但挡不住"伪造 platform_admin + BYPASSRLS 角色"的路径（若用 policy 分支而非角色级 BYPASSRLS，可缓解但仍需保护密钥）。
3. **前端 Token 存储**：若采用 localStorage，XSS 可直接窃取 token；设计推荐 httpOnly Cookie + CSRF，但 Cookie 方案要求把 `allow_credentials=False`（`main.py:71`）改为 True 并严格管理白名单，这削弱了 Batch A 的部分止血，需要在 C5 单独评审。
4. **弱关联字段无法数据库级保证租户一致**：`finance_txns.ref_id`（`models.py:406`）与 `agent_runs.task_no`（`:438`）不是 FK，即使加了 tenant_id，也只能靠代码保证 ref 与 tenant 一致；未来若出现错配，对账能发现但数据库不拦。
5. **C 类共享表的数据污染**：`fx_rates`（汇率）全局共享，任一租户管理员若获得 `platform_admin` 误授权，可改全局汇率影响所有人；需把汇率维护权限单独锁给平台。
6. **SANDBOX / LIVE 凭证的租户化需要真实平台配合**：`tenant_credentials` 表设计完成前，多租户共用环境变量凭证（§1.8）；即便表建好，Amazon SP-API 的 OAuth 回调、店铺授权流程也需要真实的平台注册信息，本设计未包含与平台侧签约/回调地址配置的操作。
7. **Celery 结果_backend 残留**：`result_expires=24h`（`celery_app.py`），即使上下文不放消息体，历史任务结果仍在 broker/backend 留存 24 小时；生产需确认 backend 的访问控制。
8. **`agent_runs.input_json` / `task_jobs.result_json` 的内容脱敏**：当前把完整 task 与结果写库（`base.py:153-156`、`jobstore.py:76-79`），租户化后仍可能含敏感业务数据；需增加字段级脱敏规则，本设计只规定了访问隔离，未规定内容脱敏。
9. **本阶段未做验证的事项**：未执行任何迁移、未起 worker、未做真实并发/渗透测试、未验证 RLS 在 PG 16.15 上的性能。所有性能与兼容性结论均为设计判断，需在 C1-C5 的每一批实测后回填证据。

---

## 14. 交付结论与验收自检

| 任务书验收标准 | 本阶段状态 | 证据 |
|---|---|---|
| 不修改任何业务代码 | ✅ | 本阶段只新建本报告 1 个文件；`app/` `config/` `scripts/` `web/` 均未改动 |
| 不执行数据库迁移 | ✅ | 只读取 `information_schema` / `pg_constraint`，未执行任何 DDL；真实库仍是 `0004_domain_check_constraints`、28 表 |
| 架构设计必须能映射到当前实际代码 | ✅ | §1 九项审查逐条给出文件行号；§4/§7/§12 的每一项改造都指向真实位置 |
| 不允许用 CORS 代替身份认证 | ✅ | §0.2 / §2 S-11 / §7.7 明确 CORS 只是浏览器侧补充；认证依赖在 §3 |
| 不允许只在前端实现权限控制 | ✅ | §4.2 三处默认拒绝 + §7 后端逐路由依赖；前端守卫明确标为"体验层，非安全边界" |
| 不允许依赖 Agent 自觉遵守权限 | ✅ | §5.3 三道硬约束把校验放在函数签名与 ToolRegistry/数据层，Agent 无绕过路径 |
| 完成后提交报告，等待审核，再进入 C1 | ✅ | 本报告即为提交物；**不启动 C1，等待审核** |

**下一步**：等待对 `docs/PHASE2_BATCH_C0_ARCHITECTURE.md` 的审核意见；审核通过后再进入 C1（认证地基）。本阶段不自动推进 C1。

---

*本报告中标注为"设计 / 待实现 / C1-C5"的内容均未落在当前代码或数据库中；标注为"实测 / 证据"的内容均来自本次只读审查的真实命令输出与源码行号。*

---

# 15. v2 修订：C0 审核后的架构补正（2026-11-29）

> 修订依据：`docs/PHASE2_BATCH_C0_REVIEW.md` 对 v1 的审核结论——4 项架构级 FAIL（F-01 Refresh 并发 / F-02 JWT iss+aud+生产密钥 / F-03 RLS 超级用户 / F-04 Tool 直接调用绕过）+ 6 项 CONDITIONAL。
> **本节只修订设计文档，未修改任何业务代码、未执行任何数据库迁移。** 修订后的设计仍需重新审核才能放行 C1；详见审核报告 §8 前置条件。

## 15.1 F-01 Refresh 并发刷新：条件更新 + 令牌族（替换 §3.4 的 read-then-write）

v1 §3.4 的"查 hash → 判定 → 轮换并更新"是 read-then-write，并发下会产生两个有效会话。替换为：

- `sessions` 表增列：`family_id`（UUID）、`rotated_at`、`revoked_at`、`replaced_by`（新 session id）。
- 新增 `session_token_history` 表：`(id, family_id, refresh_hash, consumed_at, session_id)`，保存轮换链，供重放检测与族撤销。
- **刷新原子化**（单事务内一条条件 UPDATE，借鉴 Batch B `inventory_service` 已被 PG 双连接验证的 `rowcount` 模式）：

```sql
UPDATE sessions
   SET refresh_hash = :new_hash, expires_at = :new_exp,
       rotated_at = now(), replaced_by = :new_session_id
 WHERE id = :sid AND refresh_hash = :old_hash
   AND revoked = false AND expires_at > now();
-- rowcount == 1：本次请求胜出，签发新 access，返回新 refresh
-- rowcount == 0：并发或重放。再查 session_token_history：
--   若 :old_hash 已 consumed 且 consumed_by == 当前 family → 判定并发刷新：
--     返回"刷新已完成"错误，不签发第二个有效会话；
--   若 :old_hash 已被别的 family 消费 → 判定重放：撤销该 family 全部 sessions。
```

- 令牌族撤销：`POST /api/auth/revoke-family` → `UPDATE sessions SET revoked=true WHERE family_id=:fid`。
- 全部设备退出：`POST /api/auth/logout-all` → 按 `user_id` 批量置 `revoked`，并把未过期 access `jti` 写 `token_denylist`。
- 单设备退出：`DELETE /api/auth/logout` 保持 v1 设计。
- 测试：`tests/test_refresh_concurrency.py` 必须用真实 PG + `threading.Barrier`，同 token 双线程刷新，断言**只有一个返回有效新 refresh**，另一个返回错误，且 DB 中只有一条 active session。

## 15.2 F-02 JWT：iss/aud/算法白名单/生产密钥/轮换（补 §3.1/§3.4）

- claims 增补 `iss = "xborder-api"`、`aud = "xborder-web"`；保留 `sub/tenant_id/role/permissions/jti/request_id/iat/exp`；**不签发 `nbf`**，并在文档中写明"不校验 nbf"。
- `decode` 固定参数：

```python
jwt.decode(token, key, algorithms=["HS256"],           # 白名单，拒绝 alg=none 及非对称算法混淆
           issuer="xborder-api", audience="xborder-web",
           options={"require": ["exp", "iat", "iss", "aud", "sub"]})
```

- **生产缺密钥拒绝启动**：`Settings.jwt_secret` 从 `XBORDER_JWT_SECRET` 读；`is_production and not jwt_secret` → 启动时抛 `ValueError`，**不提供任何默认密钥**；开发环境也需显式配置或从 `.env` 读，不硬编码。密钥长度 ≥ 32 字节。
- 密钥轮换：token 头带 `kid`；`Settings` 维护 `jwt_secret_current` + `jwt_secret_previous` 两个值，验证时按 kid 选密钥；`token_denylist` 保留到 `max(access_ttl, previous_key_window)`。
- `argon2-cffi` 加入 `requirements.txt`（实测当前环境 `argon2` 缺失、`bcrypt/passlib` 已装）；若部署环境缺 argon2 wheel，允许明确记录理由后回退 bcrypt，但不得静默回退。

## 15.3 F-03 RLS：非特权应用账号 + 启动断言 + 管理员独立通道（补 §6.3/§9.2）

**这是 v1 最严重的架构错误**：真实库 `pg_roles` 显示 `current_user = postgres, rolsuper=True, rolbypassrls=True`， postgres 同时是库 owner。超级用户与 `BYPASSRLS` 角色**不受 RLS 约束，即使 `FORCE ROW LEVEL SECURITY`**。按 v1 设计建好 policy 后，应用用 postgres 连接时隔离完全失效。

修订方案：

1. 新增角色（写入 `0006` 前置步骤）：

```sql
CREATE ROLE xborder_app LOGIN PASSWORD :'app_password' NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
GRANT USAGE ON SCHEMA public TO xborder_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO xborder_app;
-- 迁移专用账号 xborder_migrate（可 DDL、可绕过 RLS 做历史回填），与运行账号分离
```

2. 应用 DSN 用 `xborder_app`；Alembic 迁移用 `xborder_migrate`。
3. **启动期断言**（`app/db/session.py` 建引擎后、`lifespan` 内）：

```sql
SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user;
```

任一为 true 且 `settings.is_production` → 拒绝启动并打印明确错误（不得静默放行）。

4. 12 处 `get_engine()` 直连逐条分类：
   - 运维路径（`bootstrap.py`、`scripts/check_schema_drift.py`、`scripts/queue_maintenance.py`、`session.py:94/108` 的 health/driver）→ 声明为"平台内部路径"，使用 `xborder_migrate`，记运维审计。
   - API 路径 `app/queue/dispatcher.py:137`（`queue_health` 读 kombu 表）→ 改走 `tenant_scope` 或明确"只读 broker 元数据、不含租户数据"，并在测试中断言其不返回任何业务表内容。

5. 管理员跨租户：新增 `platform_scope()`，使用独立 `xborder_admin` 角色（可读跨租户数据）+ 写 `admin_audit_log(actor, tenant, action, request_id, at)`；**不靠 `app.is_platform_admin` GUC 分支**作为唯一控制（GUC 可被任何拿到 DB 连接的代码设置）。

6. 保留 `FORCE ROW LEVEL SECURITY`（对 `xborder_app` 生效），policy 继续用 `current_setting(..., true)::int` fail-closed；补充"无法解析租户上下文时让异常冒泡，不静默放行"。

## 15.4 F-04 Tool：代理化注册表 + 服务层治理 + 并发身份测试（补 §1.5/§5.3）

真实取证：`from app.agents.tools import get_business_overview; get_business_overview(window=1)` **成功返回 15 个键**——`@registry.tool` 返回原函数（`tools.py:77-81`），23 个工具都是模块级公开函数，可直接 import 绕过 `registry.call` 的全部权限校验。

修订方案：

1. `@registry.tool` 装饰器不再返回原函数本体，改为返回**受控代理**：

```python
def tool(self, *, name=None, required_permission: str):
    def deco(fn):
        impl_name = f"_{fn.__name__}__impl"
        globals()[impl_name] = fn                    # 真实实现改为模块私有
        proxy = ToolProxy(name or fn.__name__, required_permission, fn)
        self._tools[proxy.name] = proxy              # registry 持有唯一入口
        return proxy                                 # 模块级名字变成代理，直调也走校验
    return deco
```

2. `ToolProxy.__call__` 内部强制从 ContextVar 取 `AuthContext`，缺 ctx 或无 `required_permission` → 抛 `PermissionError`；**不存在"无 ctx 的 system 免检调用"**（v1 §5.3 的"兼容期 system 上下文只读 MOCK"删除，旧脚本必须显式持 API Key）。
3. `app/services/*` 中会被 Agent/工具调用的公开函数增加必填 `ctx` 参数，缺失即拒绝；`app/api/main.py` 路由不直接 import 服务函数（当前 38 路由直接 import 是 v1 的现状，C3 挂载权限时一并治理）。
4. 测试（`tests/test_tool_proxy.py`）：断言 `tools.get_pnl()` 无 ctx 抛 `PermissionError`；断言每个注册工具都有非空 `required_permission`；并发身份测试复用 PG 双连接 + `threading.Barrier`，两线程各带不同 `tenant_id` 的 AuthContext 调 `agent.run()`，断言 tool_call 审计里的 `tenant_id` 与各自 ctx 一致、不串台。

## 15.5 CONDITIONAL 项补正

- **F-05 弱关联/字符串编号**（§6.1/§13）：`finance_txns` 增 `ref_tenant_id`，`agent_runs` 增 `task_tenant_id`；`inventory_moves.ref_no`/`inventory_reservations.ref_no`/`shipments.tracking_no`/`order_items.sku` 增 `(tenant_id, ref_no)` 复合唯一约束；所有改造后的复合 FK 一律 `ON DELETE RESTRICT`，**禁止 CASCADE 跨租户传播**，写入迁移测试断言。
- **F-06 Celery**（§8）：worker `_dispatch` 前增加身份复核——查 `users.status=active`、`sessions.revoked=false`、`auth_time` 未超过上限，否则 `mark_finished(failed)` 且不执行；`params` 内的资源 ID 必须校验属于 `auth_json.tenant_id`；`retry`/`beat` 从 `task_jobs.auth_json` 恢复 ctx 并复核身份，定时任务用固定 `system` 身份 + 显式白名单；新增 `task_audit_log`。
- **F-07 session 绕过**（§11.2）：12 处直连按 §15.3 第 4 点分类，纳入 drift/审计测试。
- **F-08 并发身份**（§10）：新增 `tests/test_agent_context_isolation.py`（见 §15.4 第 4 点）。
- **F-09 依赖**：`requirements.txt` 增 `argon2-cffi>=1.3`、`PyJWT>=2.8`、`cryptography>=42`；当前环境实测已装 `jwt/bcrypt/passlib/cryptography`，缺 `argon2`，C1 实施时安装。
- **F-10 管理员通道**（§4.1/§9.7）：按 §15.3 第 5 点改为独立角色 + 审计日志，GUC 分支降级为"辅助开关"，不作为唯一控制。

## 15.6 修订后的实施顺序调整

`0005_auth_rbac`（认证表，**C1**）之前必须先有 `0004a_app_role`（创建 `xborder_app`/`xborder_migrate`/`xborder_admin` 三角色与权限，**C1 前置**）。原 §9.1 的 `0005/0006/0007` 顺延为 `0006/0007/0008`，版本号在 C1 实施时按 Alembic 实际 head 确定，不在文档中硬编码。

**修订后仍未验证的事项**：所有 F-01/F-03/F-04 的新设计都未在真实 PG 上跑过并发/RLS 实验；按审核报告 §8，C1 需在这些方案重新审核通过后才可启动。

---

*v2 修订结束。本节所有内容为设计补正，未落代码、未落数据库。*

