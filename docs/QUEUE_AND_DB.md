# 生产化改造：PostgreSQL + Qwen + 异步队列

本文记录 v0.2.0 的三项生产化改造：数据库换成 PostgreSQL、大模型换成 Qwen、长任务改异步队列。
每条都给出**实际执行的命令与结果**，未验证的部分明确标注。

---

## 1. 数据库：SQLite → PostgreSQL 16

### 1.1 当前配置

```bash
XBORDER_DB_URL=postgresql+psycopg://postgres@127.0.0.1:5433/xborder
```

- 驱动：`psycopg` 3.3.9（psycopg3，不是老的 psycopg2）
- 本机 PostgreSQL 16.15 监听 **5433**（不是默认 5432），库 `xborder`，编码 UTF8
- 没有密码：本机 `pg_hba` 为 trust，生产部署时务必加密码并改 `.env`

### 1.2 方言差异处理（`app/db/session.py`）

| 项目 | SQLite | PostgreSQL |
|---|---|---|
| 连接参数 | `check_same_thread=False` | 无（改走连接池） |
| 连接池 | 不适用 | `pool_size=10 / max_overflow=20 / pool_recycle=1800 / pool_timeout=30` |
| 断线保护 | 无 | `pool_pre_ping=True` |
| 初始化 | `PRAGMA foreign_keys=ON` + `journal_mode=WAL` | 无需 pragma，外键天然由约束保证 |
| 附加标识 | 无 | `application_name=xborder_ai`（便于在 `pg_stat_activity` 里定位） |

`_db_url()` 还会把 `postgresql://` / `postgres://` 前缀统一升级成 `postgresql+psycopg://`，
所以直接粘贴 pgAdmin 给的连接串也能用。

### 1.3 迁移到 PG 时暴露并修掉的真问题

**`GroupingError`：字段必须出现在 GROUP BY 中**

- 位置：`app/services/reconciler.py::check_inventory_balance`
- 原因：SQLite 允许 SELECT 未聚合列（取任意一行值），PostgreSQL 严格禁止
- 修复：把 `Inventory.on_hand` 加入 `GROUP BY`（该表有 `(product_id, warehouse)` 唯一约束，结果集不放大）
- 影响：迁移后这一项从 FAIL 恢复 PASS，对账回到 13/13

这类问题在 SQLite 上永远不会暴露，是换库的真实收益之一。

### 1.4 迁移后的验证

```bash
python scripts/init_db.py --reset      # 在 PG 上建表 + 生成数据
python scripts/validate_data.py        # 13 项对账
```

结果（PG 与 SQLite 完全一致，说明随机种子与生成逻辑不依赖方言）：

| 指标 | SQLite | PostgreSQL |
|---|---|---|
| 销售额 | 130,718.16 | 130,718.16 |
| 采购成本 | 52,786.70 | 52,786.70 |
| 广告花费 | 5,668.96 | 5,668.96 |
| 退款 | 6,425.76 | 6,425.76 |
| 订单数 | 2,952 | 2,952 |
| 对账 | 13/13 | 13/13 |

数据量：50 供应商 / 500 商品 / 1000 竞品 / 2000 客户 / 1000 评论 / 2952 订单 /
3155 库存流水 / 2933 物流单 / 1606 广告日报 / 88 采购单 / 11898 财务流水，生成耗时约 6.5 秒。

### 1.5 单机回退

不想装 PG 时，把 `XBORDER_DB_URL` 改成 `sqlite:///data/xborder.db` 即可，代码自动切 pragma 路径。
`tests/test_data_consistency.py` 里的确定性与外键测试仍然显式使用临时 SQLite 文件，
保证两套方言都能被测试覆盖。

---

## 2. 大模型：换成 Qwen

### 2.1 通道解析顺序

`config/settings.py::Settings.llm_endpoint` 按以下顺序解析，**谁真的可用就用谁**：

1. **显式覆盖**：`XBORDER_LLM_BASE_URL` + `XBORDER_LLM_API_KEY` 同时非空 → `channel=custom`
2. **Qwen 官方**：`DASHSCOPE_API_KEY` 存在 → `channel=dashscope`
   （`https://dashscope.aliyuncs.com/compatible-mode/v1`，默认模型 `qwen-plus`）
3. **Qwen 中转回退**：没有官方 Key，但 `VIRTAICLOUD_API_KEY` + `VIRTAICLOUD_BASE_URL` 存在
   → `channel=qwen-relay`（`https://maas.virtaicloud.com/qwen3.6-27b/v1`，模型 `qwen3.6-27b`）
4. 都没有 → `api_key` 为空，`llm_available=false`，Agent 自动走确定性降级

当前本机实测落到第 3 条（没有 `DASHSCOPE_API_KEY`，有可用的 virtaicloud 凭证），
`/api/health` 会如实返回 `channel=qwen-relay` 和 `note`，不假装在用官方通道。

### 2.2 为什么用 OpenAI 兼容协议而不是 DashScope SDK

- Qwen 的 compatible-mode 与 OpenAI 协议同构，`tools` / `tool_choice` / `usage` 字段一致
- 换供应商只改配置，`app/agents/llm.py` 一行不用动
- 失败时统一返回 `LLMResponse(error=...)`，上层走模板降级，不会抛异常打断 Agent

### 2.3 已知限制

- virtaicloud 中转**延迟约 90 秒/次**（官方 DashScope 通常 2-5 秒），所以长任务已放进异步队列
- 该中转的 `/models` 接口 404（未实现），无法列出可用模型，只能靠配置指定
- 官方通道未验证：没有 `DASHSCOPE_API_KEY`，代码路径存在但未实测

---

## 3. 异步队列：Celery + Redis / PostgreSQL

### 3.1 一个必须先讲清楚的事实：本机 Redis 扛不住 Celery

- 本机 Redis 是微软移植版 **3.0.504**（最后一代 Windows 端口，2015 年）
- Celery 5.7 用的 kombu Redis 传输，队列绑定时执行 Lua 脚本，脚本里 `TIME`（非确定性命令）
  之后还要写数据，Redis 3.0 直接拒绝：

```
ResponseError: Error running script: @user_script: 5:
Write commands not allowed after non deterministic commands
```

结论：**Celery 5.x + Redis 3.0 不可用**，worker 起不来，不是配置问题。

### 3.2 broker 的自动选择

`config/settings.py::_resolve_queue_urls` 按下面顺序决策，结果由 `/api/queue/health` 如实暴露：

1. `XBORDER_QUEUE_BROKER_URL` 显式指定 → 直接用（`kind=custom`）
2. 探测 `XBORDER_REDIS_URL` 的版本，**>= 5.0** → 用 Redis（`kind=redis`）
3. Redis 不可达或版本过旧 → 用**同一个 PostgreSQL** 做 broker（kombu sqla 传输，`kind=postgres`），
   并把原因写进 `broker_note`

本机实际落到第 3 条：

```json
{"broker_kind": "postgres",
 "broker": "sqla+postgresql+psycopg://postgres@127.0.0.1:5433/xborder",
 "backend": "db+postgresql+psycopg://postgres@127.0.0.1:5433/xborder",
 "broker_note": "Redis 版本 3.0 低于 Celery 5.x 要求（>=5.0），已自动改用 PostgreSQL 作为 broker"}
```

kombu 会在库里建 `kombu_queue` / `kombu_message` 两张表，与业务表互不干扰。
换成 Redis 7 容器（`docker compose up redis`，映射 6380）后把 `XBORDER_REDIS_URL` 指过去，
就会自动切回 Redis，代码不用改。

### 3.3 组成

| 文件 | 职责 |
|---|---|
| `app/queue/celery_app.py` | Celery 应用；broker/backend 来自上面的解析结果；Windows 固定 solo 池 |
| `app/queue/tasks.py` | 6 个任务：闭环 / 压测 / Master / 专业 Agent / 对账 / 数据重建 |
| `app/queue/jobstore.py` | `task_jobs` 表读写，状态机 queued→running→success/failed |
| `app/queue/heartbeat.py` | worker 心跳（写 `queue_workers` 表），与 broker 类型无关 |
| `app/queue/dispatcher.py` | `submit` / `job_status` / `list_jobs` / `cancel_job` / `queue_health` |
| `scripts/run_worker.py` | 启动 worker（默认 `--pool=solo`），并在进程内起心跳线程 |

### 3.4 为什么状态落库而不是只靠 result backend

Celery 的 result backend 存的是序列化结果，字段随版本变化，且 `result_expires` 到期就消失。
`task_jobs` 表把作业号、类型、参数、状态、耗时、worker、错误、结果全量落库，
后台「最近任务」和接口查询都只读这张表，**历史可追溯**，Redis 被 flush 也不影响。

### 3.5 为什么还要自己写 worker 心跳

`celery.control.inspect().ping()` 走 broker 的 pidbox 广播：

- `sqla` 传输下收不到回复（实测 2.2 秒超时、返回空），接口会误判「没有 worker」
- Celery 的 `worker_ready` / `heartbeat_sent` 信号在 `celery_app.worker_main([...])` 这条
  启动路径下实测**不会回调**（信号已注册，`len(worker_ready.receivers) == 1`，但 handler 不执行），
  而 `celery -A ... worker` 命令行方式会

所以最终方案是：worker 进程内起一个守护线程，每 10 秒 upsert 一行 `queue_workers`，
接口按 `last_seen` 判定是否在线（阈值 30 秒）。这个方案与 broker 类型、启动方式都无关。

### 3.6 队列不可用时不静默降级

这是刻意设计：

- broker 连不上 → `submit()` 抛 `QueueUnavailable`，API 返回 **503**，并把这次尝试记为 failed
- broker 通但没有 worker → `queue_health()` 返回 `healthy=false`，明确提示「任务会一直排队」
- 想单机同步跑，必须**显式**设 `XBORDER_QUEUE_ENABLED=false`，此时任务在本进程执行，
  状态同样写 `task_jobs`，返回里带 `execution=inline`

不会出现「看起来异步、实际阻塞」的假象。

### 3.7 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/queue/health` | broker 连通性、worker 心跳、队列积压、各状态作业数 |
| POST | `/api/tasks` | body `{kind, params}`，202 返回 `job_no` |
| GET | `/api/tasks?limit=&kind=&status=` | 最近作业列表 |
| GET | `/api/tasks/{job_no}` | 单作业详情，含结果 JSON |
| POST | `/api/tasks/{job_no}/cancel` | 撤销排队中的作业 |

`kind` 取值：`business_flow` / `stress_suite` / `master_agent` / `specialist_agent` /
`reconcile` / `seed_data`。

原来的同步接口（`POST /api/business-flow/run`、`GET /api/stress-test`）保留，便于本地调试。

### 3.8 启动

```bash
# 终端 1：worker（后台处理长任务，同时写心跳）
python scripts/run_worker.py

# 终端 2：API
python -m uvicorn app.api.main:app --port 8000

# 终端 3：中文后台
python -m streamlit run streamlit_app.py --server.port 8501
```

提交任务：

```bash
curl -X POST http://127.0.0.1:8000/api/tasks \
  -H "Content-Type: application/json" \
  -d '{"kind":"business_flow","params":{"market":"US","category":"无线耳机"}}'
# {"job_no":"JOB-20261128-XXXXXXXX","status":"queued",...}

curl http://127.0.0.1:8000/api/tasks/JOB-20261128-XXXXXXXX
```

### 3.9 Windows 注意事项

- Celery 的默认 prefork 池依赖 fork，Windows 不支持，必须 `--pool=solo`（脚本已默认）
- solo 池是**单并发**：worker 在处理闭环（内含多次大模型调用）时，后提交的任务会一直排队。
  实测：`stress_suite` 380ms 完成，`reconcile` 204ms 完成；而 `business_flow` 因每步都调
  Qwen 中转，单次执行可达数分钟，此时其它任务确实在队列里等 —— 这是 solo 池的预期行为，不是卡死
- 要多并发就起多个 worker 进程（心跳表会记录多行），或把 worker 放到 Linux 上用 prefork
- Redis 3.0.504 不可用（见 3.1），本机走 PostgreSQL broker

### 3.10 Docker 化部署

`docker-compose.yml` 已扩成 5 个服务：`db`(postgres:16-alpine) / `redis`(redis:7-alpine) /
`api` / `worker` / `ui`，`api` 与 `worker` 共用同一份 `XBORDER_*` 环境变量。
其中 `redis` 用 `redis:7-alpine`，是能满足 Celery 的版本；容器内 `XBORDER_REDIS_URL`
指向 `redis://redis:6379/0`，因此容器环境会自动走 Redis broker。

**本机 Docker Desktop 未运行，这套 compose 只做了 YAML 语法校验，未实际拉起过容器**，
本地验证以「Windows 直装 PG + 本地 worker（PostgreSQL broker）」为准。

### 3.11 撤销语义与日常维护

**撤销不是「真的从队列删掉」**：sqla broker 上的 `revoke` 只是尽力而为，消息很可能还在队列里。
因此 `tasks.run_job()` 在开工前会先读 `task_jobs`，发现该作业已被用户撤销（status=failed 且
error 含「撤销」）就直接跳过。实测：撤销后 worker 仍收到消息，但立刻返回
`{'ok': False, 'error': '任务已撤销，跳过执行'}`，业务代码一行没跑。

kombu 的 sqlalchemy 传输消费后**不会删除消息行**，只把 `visible` 置为 false。
跑久了 `kombu_message` 会累积，队列统计也会失真。维护脚本：

```bash
python scripts/queue_maintenance.py               # 清理 24 小时前的已消费消息
python scripts/queue_maintenance.py --hours 1 --dry-run
python scripts/queue_maintenance.py --worker-days 7
```

它会删掉已消费的历史消息行，以及超过 N 天没有心跳的 worker 记录（被 kill 的 worker
不会走优雅退出，只能靠 `last_seen` 判断）。建议挂到每日定时任务里。

### 3.12 实测记录（本机）

| 项目 | 结果 |
|---|---|
| `stress_suite` | queued → success，380ms，返回 10 个场景 |
| `reconcile` | queued → success，204ms，13 项检查 |
| `business_flow` | queued → success，**669,742ms（11.2 分钟）**，13 步全部完成，写库后对账仍 13/13 |
| 撤销 | 已排队作业撤销后 worker 收到消息但跳过执行 |
| 同步模式（`XBORDER_QUEUE_ENABLED=false`） | `execution=inline`，133ms 完成 |
| worker 心跳 | 每 10s 写入，`/api/queue/health` 显示 `workers=["hostname:pid"]` |

`business_flow` 慢的原因不在队列：它在 13 步里对 6 个 Agent 各调用一次 Qwen 中转，
单次 50–90 秒，且偶发超时重试。换成官方 DashScope（通常 2–5 秒）后总时长会降到 1 分钟内。
