# 跨境电商 AI Agent 系统 · 设计方案与实现记录

> 本文档描述系统**当前代码的真实设计**，所有数字均可对照源码核对。
> 数据全部来自本地模拟库（MOCK），不代表真实经营业绩。

---

## 一、设计目标与约束

### 1.1 起点约束

开发时没有 Amazon 卖家账号、没有真实店铺数据、没有供应商资源。这类系统最容易滑向两个坑：

1. 只交一份架构方案，代码跑不起来；
2. 用硬编码的假数据假装已经接通 API，界面看起来很完整，其实全是常量。

因此设计上先定了三条硬约束：

| 约束 | 落地方式 |
|---|---|
| 没账号也要能跑完整业务 | 自建模拟数据引擎，固定随机种子，任何人重跑结果一致 |
| 假数据必须显式标注 | 全局 `data_mode` 贯穿接口与界面；MOCK 时顶栏常驻警告徽标 + 页面横幅 |
| 不许假装接通过外部系统 | 未配置凭证的平台直接抛 `NotConfiguredError` 拒绝，不返回占位数据 |

### 1.2 架构选型的分歧点

最初考虑过"纯 LLM Agent"（把问题丢给模型，让模型自己调工具、自己算）。否决原因：

- 数字会漂：同一份数据两次运行给出不同利润，对账无法通过；
- 成本与时延不可控：一次经营分析要串行调十几次模型；
- 无法验收：说不清"这个数字为什么是这个数字"。

最终采用**三段式**：

```
工具取数（确定性 SQL） → 规则/公式计算（纯 Python，可单测） → 模型成文（只负责措辞）
```

模型只在最后一段出现，且失败时自动退回确定性模板。这决定了后面所有设计。

---

## 二、总体分层

```
┌─────────────────────────────────────────────────────────┐
│  web/  React 18 + TS + Vite         27 页，8 个分组        │
└───────────────┬─────────────────────────────────────────┘
                │ /api（Vite 代理）
┌───────────────▼─────────────────────────────────────────┐
│  app/api/main.py   FastAPI   35 个路由                    │
└───────┬─────────────────────────────┬───────────────────┘
        │                             │
┌───────▼──────────────┐   ┌──────────▼──────────────────┐
│  app/agents/         │   │  app/queue/  Celery 5.7     │
│  12 专业 + 1 总控      │   │  6 个任务 + 心跳 + 状态机     │
│  24 个工具（注册表）    │   └──────────┬──────────────────┘
└───────┬──────────────┘              │
        │                             │
┌───────▼─────────────────────────────▼───────────────────┐
│  app/services/  确定性业务逻辑（利润/分析/对账/压测/闭环）   │
└───────┬─────────────────────────────────────────────────┘
        │
┌───────▼─────────────────────────────────────────────────┐
│  app/adapters/  四模式适配层（MOCK/PUBLIC/SANDBOX/LIVE）   │
└───────┬─────────────────────────────────────────────────┘
        │
┌───────▼─────────────────────────────────────────────────┐
│  PostgreSQL 16（22 张表） / SQLite（可选）                │
└─────────────────────────────────────────────────────────┘
```

依赖方向单向向下：页面不碰 SQL，Agent 不碰 ORM，服务层不碰 HTTP。

---

## 三、Agent 层设计

### 3.1 BaseAgent 契约

`app/agents/base.py` 定义了统一契约，所有 Agent 只实现 `execute(task) -> dict`：

| 方法 | 职责 |
|---|---|
| `run(task)` | 外层壳：生成 `run_no`、计时、捕获异常、写 `agent_runs` 日志，**永远返回结构化的 `AgentResult`，不向上抛异常** |
| `execute(task)` | 子类实现，返回 `{summary, data, evidence, recommendations, llm_used}` |
| `call_tool(name, **kw)` | 调工具并记录 `ToolCallRecord`（工具名、参数、耗时、成功与否、结果前 300 字符） |
| `safe_call(name, default)` | 可选工具，失败降级为默认值，不让整条链路挂掉 |
| `narrate(facts, fallback)` | 把已算好的事实交给模型写成中文结论；模型不可用直接返回 `fallback`，且 `llm_used=False` |

`AgentResult` 统一字段：`agent / status / summary / evidence / recommendations / data / tool_calls / llm_used / duration_ms / error / run_no`。前端所有 Agent 展示都只依赖这套字段。

**关键约定**：`evidence` 必须是可核对的数字（如"30 天营收 $32,395.93"），不允许写"数据表现良好"这类无法验证的话。

### 3.2 13 个 Agent

12 个专业 Agent（`app/agents/specialists.py`）+ 1 个总控（`master.py`）：

| # | Agent | 职责 | 工具数 |
|---|---|---|---|
| 1 | market_research 市场调研 | 站点规模、需求、竞争强度、价格带、品类机会 | 4 |
| 2 | product_selection 智能选品 | 按需求/竞争/利润/风险四维加权打分（40/25/20/15 + 风险扣分） | 4 |
| 3 | supplier 供应商 | 比价、交付与质量风险、采购建议 | 5 |
| 4 | profit 利润计算 | 成本拆解、净利率、保本价、定价建议、敏感性分析 | 4 |
| 5 | listing 商品内容 | 标题/五点/关键词/多语言，上架资料检查 | 4 |
| 6 | marketing 营销广告 | CTR/CVR/ROAS 分析、预算重分配 | 2 |
| 7 | order 订单 | 订单状态结构、异常识别 | 2 |
| 8 | inventory 库存 | 可售天数、断货/低库存/积压分级 | 2 |
| 9 | logistics 物流 | 承运商时效、延迟率、切换建议 | 2 |
| 10 | customer_service 客服售后 | 问题归类、退款政策、回复草稿 | 3 |
| 11 | finance 财务 | 损益、费用结构、单位经济 | 3 |
| 12 | business_analyst 经营分析 | 环比、集中度、周转、综合诊断 | 4 |
| 13 | master 总控 | 理解需求、拆解、调度、汇总 | 复用上述 |

### 3.3 24 个工具（`app/agents/tools.py`）

工具层是 Agent 与数据的唯一通道，用注册表装饰器声明，自动从类型注解生成 JSON Schema（为 function calling 预留）：

```
取数类    get_business_overview / get_pnl / get_market_breakdown / get_daily_sales /
         search_products / get_product_detail / list_suppliers / get_competitors /
         get_reviews / get_order_stats / get_shipments / get_inventory_alerts /
         get_product_performance / get_ad_performance / get_supplier_scorecard
计算类    compute_unit_economics / suggest_price / compare_suppliers / purchase_advice
检查类    get_listing_checklist
```

计算类工具内部调用 `app/services/profit.py` 的纯函数，与页面直接调 API 走的是同一份公式——**同一口径只有一处实现**。

### 3.4 Master 编排

用 LangGraph 编三个节点（`master.py::_build_graph`）：

```
classify（理解与拆解） → dispatch（调度执行） → synthesize（汇总）
```

**节点 1 · classify**
- 命中 `FLOW_KEYWORDS` → `intent=full_flow`，走全流程接力；
- 否则对 12 个 Agent 的关键词表打分，**取前 3 名一起跑**（多 Agent 协同，而不是只跑最高分）；
- 关键词全不命中且模型可用 → 让模型做一次意图分类（输出 JSON，最多 3 个 Agent）；
- 模型也不可用 → 兜底 `business_analyst`。

**参数抽取**（`_extract_params`）用正则从自然语言取：站点（US/DE/UK/JP）、10 个品类之一、`商品 123` / `#123` 形式的 product_id、`20 个` 这类数量（同时映射 `top_n` 与 `quantity`）。

**节点 2 · dispatch**
- 普通多 Agent：串行执行，共享 params；
- `full_flow`：`市场调研 → 选品`，把选品结果里第一个候选的 `product_id` **自动传给后续** `supplier → profit → listing`，形成接力。

**节点 3 · synthesize**
汇总各 Agent 的 summary/evidence/建议，输出统一结构给前端三栏工作台渲染。

### 3.5 降级与不造假

三层降级，每层都在返回里留痕：

| 层 | 触发条件 | 表现 |
|---|---|---|
| 模型不可用 | 无 Key / `XBORDER_LLM_DISABLED=1` | `llm_used=false`，summary 用确定性模板，界面标「规则回退 / 模板生成」 |
| 工具失败 | 单工具异常 | `safe_call` 返回默认值，其余结论照常产出，`tool_calls` 里该条记 `ok=false` |
| 业务异常 | `execute` 抛异常 | `status=failed` + `error`，日志入库，绝不返回编造内容 |

---

## 四、数据层设计

### 4.1 四模式适配层

`DataSource` 是 ABC，定义 10 个取数方法与 `status()`。四个实现：`mock_source / public_source / sandbox_source / live_source`，由 `factory.py` 做模式切换与状态回落。

所有 DTO 继承 `DataMeta`，强制携带 `source / collected_at / confidence / is_mock / market`——**前端每个卡片都能回答"这块数据哪来的"**。

| 模式 | 实现 | 未配置时的行为 |
|---|---|---|
| MOCK | 本地模拟库 | 默认模式，可用 |
| PUBLIC | Amazon Reviews 2023 流式读取 + Olist CSV | 未下载 → 标未配置，仅用于商品与评价样本 |
| SANDBOX | SP-API 客户端（LWA + SigV4 + 限流 + 日志） | 缺 `SPAPI_*` → 抛 `NotConfiguredError`，不返回伪造数据 |
| LIVE | 四平台授权占位 | 无授权 → 强制禁用 |

### 4.2 数据表（22 张）

`suppliers · products · competitors · reviews · customers · orders · order_items ·
inventory · inventory_moves · shipments · shipment_events · ad_campaigns · ad_metrics ·
purchase_orders · purchase_items · refunds · finance_txns · fx_rates · agent_runs ·
data_source_config · task_jobs · queue_workers`

关键设计：库存用**流水表**（`inventory_moves`）而非只存当前库存，因此可以对"任意历史时点库存是否为负"做校验；财务用**双分录流水**（`finance_txns`），使订单/退款/广告/采购四条链路都能与流水对上。

### 4.3 数据库

PostgreSQL 16 + psycopg3。方言分流在 `app/db/session.py`：PG 用连接池（`pool_size=10, max_overflow=20, pool_recycle=1800, pool_pre_ping`），SQLite 走 WAL + 单连接避免并发写锁。迁移后序列用 `setval(pg_get_serial_sequence(...))` 回填，避免自增主键冲突。

---

## 五、服务层（确定性计算）

| 文件 | 职责 | 为什么不用模型 |
|---|---|---|
| `profit.py` | 单件经济：采购/头程/佣金/履约/广告/退货/税费 → 净利、保本价、ROI、保本广告费率 | 公式必须可复算，能单测 |
| `analytics.py` | 产品/广告/供应商三张分析表 | 聚合口径要能与 SQL 对账 |
| `reconciler.py` | 13 项勾稽校验 | 校验本身必须确定 |
| `stress.py` | 10 个冲击场景 | 静态估算，需要可解释的中间量 |
| `business_flow.py` | 13 步闭环（真实写库） | 写库必须幂等、可回滚 |

### 5.1 13 项对账

1. 库存结存 = 流水求和
2. 库存不为负（含历史时点）
3. 订单金额勾稽 `total = items + shipping - discount`
4. 订单-商品市场一致
5. 销售流水 = 订单收入
6. 退款流水 = 退款单
7. 广告流水 = 广告日报花费
8. 采购流水 = 已入库采购单
9. 订单-物流覆盖
10. 退款完成 → 订单状态
11. 广告漏斗合理（曝光 ≥ 点击 ≥ 订单）
12. 采购成本低于售价
13. 无悬空外键

这 13 条同时跑在迁移后验收与 13 步闭环后校验里——**闭环跑完对账仍然 13/13 通过**，是这套数据模型自洽的核心证据。

### 5.2 13 步业务闭环

市场调研 → 商品选品 → 供应商筛选 → 利润计算 → 商品创建 → 商品发布（模拟）→ 营销推广（模拟投放）→ 订单生成 → 订单处理 → 物流跟踪（模拟）→ 售后服务 → 财务核算 → 经营分析。

中间步骤真实写库（采购单、库存流水、订单、物流单、退款单、财务流水），DEMO 单据以 `DEMO-` 前缀标记，支持一键清理。

### 5.3 10 个压力测试场景

爆单（需求×5/14 天）· 采购成本 +20% · 国际运费 +30% · 广告 CVR −50% · 退货率 6%→12% · 供应商断货 · 库存不足 · 汇率变化 · 订单延迟率翻倍 · 商品利润转负。

每个场景输出 `impact`（结构化金额/件数）、`detail`（逐 SKU 或逐承运商）、`evidence`、`recommendations`，前端可展开看中间量。

---

## 六、异步队列设计

`app/queue/` 六个文件，解决四件事：

1. **broker 自动选型**（`celery_app.py`）：探测 Redis 版本，`>=5` 用 Redis，否则回退 `sqla+postgresql`。本机 Redis 3.0 不支持 Lua `TIME` 后写，实测会失败，因此自动降级——这不是配置偏好，是被环境逼出来的健壮性。
2. **任务状态机**（`jobstore.py`）：`queued → running → success/failed`，落 `task_jobs` 表，前端轮询。
3. **撤销**（`tasks.py::run_job`）：开工前二次检查状态，已撤销则直接退出；不依赖 broker 的 revoke。
4. **Worker 心跳**（`heartbeat.py`）：自建 `queue_workers` 表，每 10 秒写入，30 秒内有心跳判在线。**与 broker 解耦**——即使 Celery inspect 查不到，也能判断 Worker 是否活着。

6 个任务：`business_flow / stress_suite / master_agent / specialist_agent / reconcile / seed_data`。

Windows 下 `worker_pool="solo"`（Celery 的 prefork 在 Windows 不可用），因此并发为 1，这是已知限制。

---

## 七、API 设计（35 路由）

| 分组 | 路由 |
|---|---|
| 系统 | `/api/health`（含 db/queue/llm 三段健康）、`/api/reconciliation` |
| 经营 | `/api/overview` |
| 商品 | 列表/详情/上架/上架检查（4） |
| 供应商 | 列表/比价/采购建议（3） |
| 利润 | 列表/单商品测算（2） |
| 订单 | 列表/详情/异常（3） |
| 库存物流 | 库存预警/承运商（2） |
| 财务分析 | 损益/产品/广告/供应商分析（4） |
| Agent | 清单/总控运行/单 Agent 运行/运行日志（4） |
| 数据源 | 状态/平台/切换模式（3） |
| 流程 | 闭环/压测（2） |
| 队列 | 健康/提交/列表/详情/撤销（5） |

约定：所有写操作走 POST 且带确认语义（如上架必须传 `confirm_simulated=true`），避免误触。

---

## 八、前端设计（27 页）

### 8.1 视觉与结构

深色侧栏（248px，可折叠到 68px）+ 浅色内容区（`#f6f7f9`）+ 白卡片 + 1px 细边框。品牌色 indigo `#4F46E5`，语义四色（success/warning/danger/info）。设计 token 走 CSS 变量，颜色不硬编码在组件里。

字号刻度（`tailwind.config.js`）整体上调一档：`2xs 12px / xs 13px / sm 14px / base 15px`，保证最小可读字号 12px。

### 8.2 8 组 27 页

工作台（总览/AI 助手/任务中心）· 市场与选品（市场/竞品/选品/商品库）· 供应链（供应商/采购/成本）· 商品管理（列表/Listing/发布）· 营销（广告/营销分析/关键词）· 订单履约（订单/库存/物流/售后）· 经营分析（财务/利润/报表）· 系统管理（数据源/Agent/模型/设置）。

### 8.3 三个重点页面

- **Dashboard**：6 张 KPI 卡（带环比与迷你趋势）→ 双轴销售趋势（日/周/月）→ 订单状态环形图 → 销售额/利润双排行 → 广告 ROAS → AI 经营建议（7 条规则，每条带判断阈值）→ 最近任务（running 显示实时计时）。
- **AI 助手**：左会话列表 / 中对话（Markdown + 表格渲染）/ 右 Agent 执行链（编号连线、工具调用、数据来源、历史运行）。
- **Listing 工作台**：左选品 / 中生成结果与上架检查 / 右 Agent 状态与证据，三栏同时可见。

### 8.4 数据真实性在界面上的体现

- 顶栏常驻 `ModeBadge`，MOCK 用警告色 + 呼吸点，Hint 明写"不代表真实业绩"；
- Dashboard 在 MOCK 下加黄色横幅，链接到数据源页；
- 未接入的能力（关键词搜索量、平台实时出价）直接写"未接入"，**不填占位数字**；
- 每个统计卡片带 `Hint` 说明口径（分子分母、是否含退款、时间边界）；
- 口径冲突如实说明：日序列剔除已退款订单，故合计单量低于 KPI 订单数，脚注写清楚而不是抹平。

### 8.5 工程约定

- 请求只走 `lib/api/endpoints.ts`，页面不出现 `fetch`，不出现 `any`；
- 类型按真实响应手写（`lib/api/types.ts`），发现契约不符就改类型与用法，不改后端去迁就前端；
- 交互必须真实：筛选/排序/分页/抽屉/确认弹窗/Toast/状态持久化/加载-错误-空态齐备；
- `PageErrorBoundary` 兜底单页崩溃，侧栏仍可用。

---

## 九、可验证性

| 维度 | 证据 |
|---|---|
| 数据自洽 | 13 项对账全绿；闭环后再跑仍全绿 |
| 单位经济 | `tests/test_profit.py` 纯函数单测 |
| 四模式行为 | 未配置时抛错而非返回假数据，单测覆盖 |
| Agent | `scripts/run_agents.py` 跑通 12 专业 + 总控 |
| 压测 | `/api/stress-test` 返回 10 场景完整结构 |
| 前端 | 27 路由逐页浏览器验证、`tsc --noEmit` 0 错误、390px 零横向溢出、控制台 0 error |
| 队列 | `/api/queue/health` 显示 broker/worker/积压；任务状态可轮询、可撤销 |

---

## 十、我实际做了什么

### 10.1 交付物

| 类别 | 内容 | 规模 |
|---|---|---|
| 后端 | 适配层 6 文件、Agent 层 5 文件、服务层 8 文件、队列 6 文件、API 1 文件 | Python 51 文件 / 9,531 行 |
| 数据 | 22 张表 + 模拟数据引擎（500 SKU / 3000 订单 / 11898 流水） | 固定种子可复现 |
| 前端 | 27 页 + 组件库（原语/覆盖层/表格/图表/领域组件）+ 布局 | 58 文件 / 16,160 行 |
| 脚本 | init_db / validate_data / run_agents / run_business_flow / run_stress / run_worker / queue_maintenance / demo_phase4 | 8 个 |
| 测试 | conftest + test_profit / test_data_consistency / test_adapters / test_agents | 5 文件，pytest |
| 文档 | README / ARCHITECTURE / API / DEPLOY / ACCEPTANCE / DATA_MODES / QUEUE_AND_DB / FRONTEND | 8 份 |

### 10.2 三轮推进

**第一轮 · 从零到跑通**
搭数据模型 → 模拟数据引擎 → 适配层四模式 → 24 个工具 → 12 专业 Agent → Master 编排 → 13 步闭环 → 13 项对账 → 10 个压测场景 → Streamlit 后台（21 页）→ API。

**第二轮 · 换生产级底座**
按"用 Qwen、换 PostgreSQL、上异步队列"三项要求改造：
- 模型通道改为 Qwen，并做四级优先级解析（显式覆盖 → DashScope → 中转 → 降级）；
- SQLite → PostgreSQL 16 + psycopg3 连接池，迁移后序列回填，对账仍 13/13；
- 引入 Celery 5.7，探测到本机 Redis 3.0 不兼容后自动回退 PostgreSQL broker，另建 `queue_workers` 心跳表解决"worker 是否活着"的问题。

**第三轮 · 商业级前端**
React + TS + Vite + Tailwind + Recharts，8 组 27 页，先做整体视觉与 Dashboard，再逐模块铺开，最后逐页浏览器验证。Streamlit 后台保留未删。

### 10.3 期间修掉的真实缺陷（页面实测暴露，非推测）

| 缺陷 | 根因 | 修复 |
|---|---|---|
| `/api/agents/runs?agent=x` 必 500 | SQLAlchemy 2.x 不允许对已加 `LIMIT` 的 Query 再 `filter()` | 过滤前置，limit 夹取 1~500 |
| 订单详情抽屉崩溃、整页白屏 | 前端按嵌套结构写（`detail.order.*`），实际接口是扁平结构（`total_usd`、`items[].unit_price_usd`、`shipment.events`） | 按真实响应重写类型与组件，轨迹改用 `shipment.events` |
| 订单页异常清单崩溃 | `(data?.x ?? []).map` 无数组兜底 | 加 `asArr()` 类型守卫 |
| 库存预警卡全空 | 后端返回中文 `level`（断货/低库存/积压），前端按 `critical/warning/overstock` 判断 | 统一中文枚举，文案写清阈值 |
| 趋势图订单折线不显示 | `AreaChart` 会忽略 `Line` 子节点 | 改用 `ComposedChart` |
| 财务页上期整列 `$0.00` | 上期区间落在数据范围外，接口返回全 0，被当成"上期真的没做生意" | 判 `prevEmpty` 后留空并说明原因 |
| 单页报错整站白屏 | 无错误边界 | `PageErrorBoundary` |
| 移动端 5 处横向溢出 | StatStrip 固定列宽、DataTable 缺 `min-w-0`、环形图不限宽、竞品表无滚动容器 | 逐一修复，26 路由复测零溢出 |

### 10.4 已知不足（不粉饰）

- 没有真实店铺授权，SANDBOX/LIVE 只到"配置齐了才放行"的程度，未跑通真实下单；
- Redis 3.0 环境只能走 PostgreSQL broker，吞吐有限；
- Windows 下 Celery 只能 `solo` 池，并发 1，长任务（闭环/压测）需排队；
- 大模型单次调用 50~90 秒（中转通道），前端有计时但体验受通道质量影响；
- 关键词搜索量、广告平台实时出价等需要第三方数据的能力未接入，界面显式标注而非占位；
- 前端 27 页已逐页验证功能，但没有自动化 E2E（Playwright 脚本未沉淀为 CI）。

---

## 十一、如果继续做

1. **真实平台接入**：SP-API 沙箱跑通一次真实拉单，把 `sandbox_source` 从骨架变成可用；
2. **E2E 回归**：把现有手工验证固化成 Playwright 用例，覆盖 27 页关键交互；
3. **并发与限流**：worker 池化（Linux 部署）+ 模型调用加并发闸门与重试退避；
4. **口径中心化**：把分散在各页的指标定义收敛成一份 `metrics.yaml`，前端与后端共用；
5. **写操作审计**：上架/发布等动作补审计日志与回滚入口。
