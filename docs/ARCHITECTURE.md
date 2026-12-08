# 架构说明

## 1. 分层

```
┌──────────────────────────────────────────────────────┐
│ 表现层   Streamlit 21 页后台  │  FastAPI 30+ 接口      │
├──────────────────────────────────────────────────────┤
│ 编排层   Master Agent (LangGraph)                     │
│          12 个专业 Agent（工具调用 + 确定性计算）      │
│          工具注册表（26 个工具，带 JSON Schema）       │
├──────────────────────────────────────────────────────┤
│ 业务层   商品 / 供应商 / 订单 / 利润 / 经营分析        │
│          对账 / 业务闭环 / 压力测试                    │
├──────────────────────────────────────────────────────┤
│ 适配层   MOCK │ PUBLIC │ SANDBOX │ LIVE               │
│          统一 DTO + 10 个标准接口                      │
├──────────────────────────────────────────────────────┤
│ 存储层   PostgreSQL 16（19 张表，外键+连接池）         │
│ 队列     Celery + Redis（task_jobs 状态落库）          │
└──────────────────────────────────────────────────────┘
```

关键约束：**上层只能依赖下层**。Agent 不写 SQL（只能调工具），工具只调服务，服务只调适配层或 ORM。因此换数据源不触碰业务代码。

## 2. 数据模型（19 张表）

主数据：`suppliers` `products` `competitors` `customers` `reviews`
交易数据：`orders` `order_items` `purchase_orders` `purchase_items` `refunds`
库存：`inventory` `inventory_moves`
履约：`shipments` `shipment_events`
营销：`ad_campaigns` `ad_metrics`
财务：`finance_txns` `fx_rates`
系统：`agent_runs` `data_source_config`

一致性设计：
- 库存 `on_hand` 必须等于该 SKU 全部 `inventory_moves.qty` 之和（含采购入库、销售出库、退款回库）。
- 订单金额 `total = items + shipping - discount`，原始币种保留，记账折算 USD。
- 每条财务流水都有 `txn_type + ref_type + ref_id`，可回溯到订单/退款/采购单/广告月结。
- 广告归因订单与订单表同源（`orders.channel='ad'`），因此 CTR/CVR/ROAS 可核算，不是另造一份数据。

## 3. 模拟数据引擎

按时间轴推演（`2026-05-25 ~ 2026-11-20`）：

1. 生成 50 家供应商、500 SKU（其中 40 个真正上架在售，其余为选品库）。
2. 为在售 SKU 按 MOQ 下期初采购单，到货入库。
3. 逐日生成订单：按 (评论数^0.9 × 评分) 加权抽样，库存不足时先替代、无替代则记缺货流失。
4. 库存低于补货点时自动下采购单，到货日才入库（真实提前期）。
5. 订单按市场时效推进状态，生成物流单与轨迹；配送延迟按 8% 概率。
6. 已签收订单按 6% 概率产生退款，退款回库并按比例冲销收入。
7. 广告按日投放，花费由预算与消耗率决定，点击由 CPC 反推，曝光由 CTR 反推，归因订单来自真实广告订单。

固定种子（默认 42）→ 完全可复现（有测试对比两次生成的指纹）。

## 4. 统一数据契约

所有 DTO 必带 8 个元字段：

```
data_id, data_source, data_type, collected_at, updated_at, confidence, is_mock, market
```

四种模式的差异只体现在 `data_source / is_mock / confidence`：
- MOCK：`is_mock=True, confidence=1.0`（模拟库内部一致，但对真实世界零可信度）
- PUBLIC：`is_mock=False, confidence=0.85~0.95`，并标注数据截止时间
- SANDBOX：`is_mock=False, confidence=1.0`（真实 API，仅沙箱环境）
- LIVE：未授权，调用即抛 `NotAvailableError`

## 5. Agent 设计

```
AgentResult = {agent, status, summary, data, evidence[], recommendations[], tool_calls[], llm_used, duration_ms, run_no}
```

- `evidence` 必须是可核对的事实（金额、单量、比率），不允许写“表现良好”这类空话。
- `tool_calls` 记录工具名、入参、耗时、结果摘要，写入 `agent_runs`，后台可查。
- 异常统一捕获 → `status=failed` + `error`，不中断整个编排。
- `llm_used` 显式标记本轮是否真的调用了模型，避免“看起来像 AI”的错觉。

Master 的 LangGraph 三节点：

```
classify  ── 关键词打分 → 多领域命中可并行调度；关键词失效且有大模型时用模型分类
dispatch  ── 顺序执行专业 Agent；全流程模式下把选品结果接力给供应商/利润/文案
synthesize ── 汇总各 Agent 结论 + 去重建议 + 可选模型成稿
```

## 6. 已知技术债

1. ~~SQLite 写并发弱~~ → 已换 PostgreSQL 16 + psycopg3 连接池；迁移中修掉一处隐式 GROUP BY（SQLite 放行、PG 报错）。
2. ~~长任务未做异步队列~~ → 已接 Celery + Redis，闭环/压测/Agent 协同/对账/数据重建均可入队，作业状态落 `task_jobs` 表。
3. 表结构仍由 `create_all` 创建，未生成 Alembic 版本化迁移，改表要手工处理。
4. `datetime.utcnow()` 在新版 Python 有弃用警告，待统一为带时区时间。
5. 广告/物流的部分参数是行业经验值，未接入真实平台口径校准。
6. 单 worker（solo 池）意味着同一时刻只跑一个长任务；要多并发需起多个 worker 进程或换 Linux。
