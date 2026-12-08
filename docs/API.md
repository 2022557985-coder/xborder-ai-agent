# API 文档

启动：`uvicorn app.api.main:app --port 8000`
在线调试：http://127.0.0.1:8000/docs （Swagger UI）

所有响应为 JSON。写操作仅限「模拟发布」与「演示闭环」，不会触碰任何生产平台。

## 系统

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 健康检查：数据模式、模型状态、Agent 数量 |
| GET | `/api/reconciliation` | 13 项数据一致性对账结果 |
| GET | `/api/data-sources` | 四模式状态、数据资产计数、平台授权 |
| GET | `/api/data-sources/platforms` | Amazon/Shopify/eBay/TikTok 授权状态 |
| POST | `/api/data-sources/mode` | 切换数据模式 `{"mode":"MOCK"}` |

## 经营与分析

| 方法 | 路径 | 参数 |
|---|---|---|
| GET | `/api/overview` | `window=30` 近 N 天 |
| GET | `/api/finance/pnl` | `start=2026-05-25&end=2026-11-20` |
| GET | `/api/analytics/products` | `limit=20&order_by=revenue\|profit\|units\|margin` |
| GET | `/api/analytics/ads` | `limit=20` |
| GET | `/api/analytics/suppliers` | `limit=10` |

`/api/overview` 返回示例：

```json
{
  "kpi": {"revenue_usd": 32395.93, "net_profit_usd": 8215.81, "net_margin_pct": 25.36,
          "orders": 717, "aov_usd": 45.18, "inventory_value_usd": 19160.6,
          "inventory_turnover_days": 69.8, "pending_orders": 87, "low_stock_skus": 1},
  "daily": [{"date": "2026-10-22", "orders": 21, "revenue_usd": 934.2}],
  "markets": [{"market": "US", "orders": 1612, "revenue_usd": 70783.21}],
  "orders": {"by_status": {"delivered": 2556, "in_transit": 145}, "delay_rate_pct": 8.97}
}
```

## 商品

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/products` | `keyword&category&market&status&limit&offset` |
| GET | `/api/products/{id}` | 详情：供应商、库存、单位经济、评论、竞品 |
| GET | `/api/products/{id}/listing-check` | 上架资料检查（error/warn/info） |
| POST | `/api/products/{id}/publish` | 模拟上架，必须 `confirm_simulated=true` |

```bash
curl -X POST http://127.0.0.1:8000/api/products/41/publish \
  -H "Content-Type: application/json" \
  -d '{"status":"live","confirm_simulated":true}'
# {"ok":true,"publish_mode":"SIMULATED","note":"仅修改本地状态，未调用 Amazon 生产接口"}
```

## 供应商

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/suppliers` | `category&limit` |
| GET | `/api/suppliers/compare` | `category&quantity` → 单价/交期/次品率/评分/风险 |
| GET | `/api/suppliers/advice/{product_id}` | 首选 + 备选供应商、预计到货 |

## 利润

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/profit/{product_id}` | `ad_rate&return_rate&target_margin` → 拆解 + 定价建议 |
| GET | `/api/profit` | `limit&market&sort_by` 批量排行 |

```json
{
  "economics": {"selling_price_usd": 42.27, "net_profit_usd": 13.83, "net_margin_pct": 32.71,
                "cogs_usd": 9.43, "head_freight_usd": 3.32, "referral_fee_usd": 6.34,
                "fulfillment_usd": 4.30, "ad_cost_usd": 4.23, "return_loss_usd": 0.82,
                "breakeven_price_usd": 23.61, "breakeven_ad_rate_pct": 42.71},
  "price_suggestion": {"target_margin_pct": 15.0, "suggested_price_usd": 29.60, "delta_usd": -12.67}
}
```

## 订单 / 库存 / 物流

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/orders` | `limit&status&market` |
| GET | `/api/orders/{order_no}` | 详情 + 物流轨迹 + 退款 |
| GET | `/api/orders-anomalies` | `stale_days=2` 超时未发/延迟/待退款 |
| GET | `/api/inventory/alerts` | 断货/低库存/积压 + 补货建议 |
| GET | `/api/logistics/carriers` | 承运商延迟率、平均运费 |

## Agent

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/agents` | 13 个 Agent 的职责与工具 |
| POST | `/api/agents/{name}/run` | `{"params": {...}}` 跑单个 Agent |
| POST | `/api/agents/master/run` | `{"query":"..."}` 自然语言 → 多 Agent |
| GET | `/api/agents/runs` | `limit&agent` 执行日志 |

Agent 名称：`market_research` `product_selection` `supplier` `profit` `listing` `marketing`
`order` `inventory` `logistics` `customer_service` `finance` `business_analyst`

```bash
curl -X POST http://127.0.0.1:8000/api/agents/master/run \
  -H "Content-Type: application/json" \
  -d '{"query":"分析美国站无线耳机市场，选出 10 个候选商品并算利润"}'
```

响应结构：

```json
{
  "task_no": "TASK-XXXXXXXXXX", "intent": "product_selection",
  "agents_used": ["product_selection", "market_research"],
  "sections": [{"agent": "product_selection", "title": "智能选品 Agent",
                "summary": "...", "evidence": ["..."], "recommendations": ["..."]}],
  "recommendations": ["..."], "final_report": "...", "llm_used": false,
  "failed": [], "duration_ms": 607
}
```

## 闭环与压测（同步）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/business-flow/run` | `market&category` 跑 13 步闭环（写 DEMO 单据） |
| GET | `/api/stress-test` | 10 个压力场景的量化影响与建议 |

同步接口会阻塞请求直到跑完（压测约十几秒到数十秒），本地调试方便；
线上请用下面的异步任务接口。

## 异步任务队列

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/queue/health` | Redis 连通性、worker 列表、队列积压、各状态作业数 |
| POST | `/api/tasks` | 提交任务，202 返回 `job_no` |
| GET | `/api/tasks` | 最近作业列表（`limit` / `kind` / `status` 过滤） |
| GET | `/api/tasks/{job_no}` | 单作业详情，含结果 JSON |
| POST | `/api/tasks/{job_no}/cancel` | 撤销排队中的作业 |

`POST /api/tasks` 请求体：

```json
{
  "kind": "business_flow",
  "params": {"market": "US", "category": "无线耳机", "quantity": 100, "budget": 6.0}
}
```

`kind` 取值：

| kind | 说明 | params |
|---|---|---|
| `business_flow` | 13 步业务闭环 | market / category / quantity / budget |
| `stress_suite` | 10 场景压力测试 | 无 |
| `master_agent` | Master 多 Agent 协同 | query |
| `specialist_agent` | 单个专业 Agent | agent / params |
| `reconcile` | 13 项数据对账 | 无 |
| `seed_data` | 模拟数据重建 | reset / seed / products / orders |

响应示例：

```json
{"job_no": "JOB-20261128-A1B2C3D4", "kind": "business_flow", "status": "queued",
 "queue": "xborder", "celery_task_id": "6f1c...", "execution": "celery"}
```

查询作业：

```json
{"job_no": "JOB-20261128-A1B2C3D4", "kind_label": "13 步业务闭环", "status": "success",
 "worker": "HOST:12345", "duration_ms": 18432, "result": {...}, "error": ""}
```

状态机：`queued → running → success | failed`。队列不可用时提交返回 **503**，
不会静默改成同步执行。

## 错误码约定

| 状态码 | 场景 |
|---|---|
| 202 | 任务已入队 |
| 400 | 参数非法（如未确认模拟上架、kind 不支持） |
| 404 | 商品/订单/Agent/作业不存在 |
| 503 | Redis 不可达 / 任务无法入队 |
| 500 | 未预期异常（Agent 内部异常会被捕获并返回 status=failed，不会 500） |

数据源类异常不会返回 200 假数据：`NotConfiguredError`（缺凭证）、`NotAvailableError`（模式未启用）会被明确暴露。
