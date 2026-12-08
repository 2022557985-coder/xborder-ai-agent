# 跨境出海 AI Agent 运营系统

一套可本地独立运行的跨境电商全流程 AI 运营系统：从市场调研、选品、供应商、利润测算，到上架、广告、订单、库存、物流、客服、财务、经营分析，由 13 个 Agent 协同完成。

**当前状态：没有 Amazon 卖家账号、没有真实店铺数据，系统 100% 运行在模拟数据上。所有经营数字都是模拟生成的，不代表真实业绩。**

---

## 1. 这套系统能做什么

| 能力 | 实现方式 | 是否可验证 |
|---|---|---|
| 500 个 SKU / 3000 笔订单的完整业务环境 | 固定随机种子的模拟数据引擎 | 可重复生成，13 项对账校验 |
| 统一数据适配层（MOCK/PUBLIC/SANDBOX/LIVE） | 10 个标准取数接口 + 统一 DTO | 单元测试覆盖四模式行为 |
| 13 个 Agent（12 专业 + 1 总控） | 工具调用 + 确定性计算 + 可选大模型文案 | `scripts/run_agents.py` |
| 单位经济与定价 | 纯 Python 确定性公式，可复算 | `tests/test_profit.py` |
| 13 步业务闭环 | 真实写库（采购→上架→广告→订单→物流→退款→财务） | 闭环后对账仍 13/13 通过 |
| 10 个压力测试场景 | 基于真实数据施加冲击 | `scripts/run_stress.py` |
| 商业级前端（React） | React 18 + TS + Vite + Tailwind，27 个页面，深色侧栏 + 浅色内容区 | `web/` 独立工程，`npm run dev` |
| 中文管理后台（保留） | Streamlit，21 个页面 | 与前端并存，未被替换 |
| REST API | FastAPI，30+ 接口 | `/docs` 在线文档 |
| 生产级数据库 | PostgreSQL 16 + psycopg3 连接池 | 迁移后对账仍 13/13，读数与 SQLite 一致 |
| 异步任务队列 | Celery 5.7，broker 自动选 Redis(>=5)/PostgreSQL | `/api/tasks` 提交与轮询；`queue_health` 按心跳判 worker 存活 |

## 2. 快速开始（Windows 本地）

```bash
# 0) 前置服务：PostgreSQL 16（本机监听 5433，库名 xborder）+ Redis（6379）
#    没有 PG 也行：把 .env 里 XBORDER_DB_URL 改成 sqlite:///data/xborder.db

# 1) 依赖（Python 3.10+，已在 3.13 验证）
pip install -r requirements.txt     # 含 psycopg / celery / redis / alembic

# 2) 配置（密钥只放 .env，不进代码）
copy .env.example .env
#    大模型默认 qwen：配 DASHSCOPE_API_KEY 走官方，没有则回退 virtaicloud 中转
#    都不配也能跑：Agent 会走确定性降级路径

# 3) 建库 + 生成模拟数据（约 7 秒）
#    说明：API / worker 启动时会自动执行数据库引导（Alembic 迁移 + 按需灌数），
#    空库可直接跳过这一步。这里手动执行只是为了显式重建一份干净数据。
python scripts/init_db.py --reset

# 4) 数据一致性对账（13 项）
python scripts/validate_data.py

# 5) 业务模块演示（商品/供应商/利润/模式切换）
python scripts/demo_phase4.py

# 6) Agent 验收（12 个专业 Agent + Master 协同）
python scripts/run_agents.py

# 7) 13 步业务闭环（会写 DEMO 单据，可 --cleanup 清理）
python scripts/run_business_flow.py

# 8) 压力测试
python scripts/run_stress.py

# 9) 异步 worker（长任务：闭环/压测/Agent 协同）
python scripts/run_worker.py

# 10) 前端（React，推荐入口）
cd web && npm install && npm run dev   # http://localhost:5173，/api 已代理到 8000

# 10b) 管理后台（Streamlit，保留）
streamlit run streamlit_app.py        # http://localhost:8501

# 11) API
uvicorn app.api.main:app --port 8000  # http://127.0.0.1:8000/docs
#     前端 dev server 需要它在线，否则页面会显示「无法连接后端」

# 12) 测试
pytest tests -q
```

> **模型权重不进仓库。** `models/intent_clf/model.pt` 等权重（92MB/个）已被 `.gitignore` 排除。
> 权重缺失时意图分类器会降级：`IntentClassifier.available=False`，总控退到规则路由——**功能可用，但分类准确率下降**。
> 要跑完整能力，先训练一次：`python scripts/train_intent_clf.py`（训练数据 `data/intent/train.jsonl` 已入库）。
> 训练指标保留在 `models/intent_clf/metrics.json`，可直接查看，不需要权重也能核对。

### 2.1 数据库初始化与迁移

建表与灌数不再靠手工脚本，而是由 **Alembic 迁移 + 启动引导** 统一完成，Docker 与本地走同一条路径（`app/db/bootstrap.py`）：

| 库的现状 | 引导行为 |
|---|---|
| 空库 | `alembic upgrade head` 建出全部表，再按 `XBORDER_AUTO_SEED` 决定是否灌模拟数据 |
| 有业务表但没有 `alembic_version`（改造前的存量库） | 只执行 `alembic stamp head` 打基线，**不改任何表结构、不动一行数据** |
| 已经迁移过的库 | `alembic upgrade head` 幂等执行，无变更即跳过 |

几个约束：

- API 的 `lifespan` 与 Celery worker 启动时各跑一次引导；**普通请求路径里不会建表**。
- 多进程/多机同时启动时，通过 PostgreSQL 咨询锁 `pg_try_advisory_lock` 串行化（SQLite 后端退化为 `data/.migrate.lock` 文件锁），避免并发 DDL 竞争。
- 引导失败会写日志并抛异常阻止服务就绪，不会「带病启动」。
- 单独执行引导或重建：`python scripts/init_db.py`（引导）/ `python scripts/init_db.py --reset`（删表重建并灌数）。

### 2.2 环境变量

密钥只放 `.env`，仓库里只提交 `.env.example`。

| 变量 | 默认值 | 作用 |
|---|---|---|
| `XBORDER_DB_URL` | `sqlite:///data/xborder.db` | 数据库地址；PostgreSQL 示例见 `.env.example` |
| `XBORDER_ENV` | `development` | 运行环境。设为 `production`/`prod` 时进入生产安全姿态 |
| `XBORDER_CORS_ORIGINS` | 开发环境为 6 个本机地址 | 允许跨域的前端来源，逗号分隔。**生产环境不允许 `*`，配了会直接启动失败** |
| `XBORDER_ALLOW_MODE_SWITCH` | 开发 `true` / 生产 `false` | 是否允许 `POST /api/data-sources/mode` 切数据模式（该接口尚无鉴权，生产默认关闭） |
| `XBORDER_AUTO_SEED` | `true` | 库为空时是否自动灌模拟数据；生产建议 `false` |

`GET /api/health` 会返回当前 `env` / `cors_origins` / `mode_switch_allowed` / `bootstrap` 摘要，可用于确认服务实际生效的安全姿态。

## 3. 项目结构

```
xborder_ai/
├── app/
│   ├── adapters/          统一数据适配层
│   │   ├── base.py        统一 DTO（含来源/采集时间/可信度/is_mock/市场）+ 10 个接口
│   │   ├── mock_source.py     MOCK：读本地模拟库
│   │   ├── public_source.py   PUBLIC：Amazon Reviews 2023 流式读取 + Olist CSV 导入
│   │   ├── sandbox_source.py  SANDBOX：SP-API 客户端（LWA + SigV4 + 限流 + 日志）
│   │   ├── live_source.py     LIVE：四平台授权占位（未授权即拒绝）
│   │   └── factory.py     模式管理与切换
│   ├── agents/
│   │   ├── base.py        Agent 基类（工具记录、异常兜底、执行日志）
│   │   ├── tools.py       26 个业务工具（含 JSON Schema，可用于 function calling）
│   │   ├── llm.py         模型网关（OpenAI 兼容，可换供应商）
│   │   ├── specialists.py 12 个专业 Agent
│   │   └── master.py      Master Agent（LangGraph：classify→dispatch→synthesize）
│   ├── db/
│   │   ├── models.py      19 张业务表（含 task_jobs 异步作业表）
│   │   ├── bootstrap.py   启动引导：Alembic 迁移 + 空库判别 + 灌数 + 跨进程锁
│   │   ├── generator.py   模拟数据引擎（时间轴推演）
│   │   └── session.py     会话管理（PG 连接池 / SQLite pragma 自动分流）
│   ├── queue/             Celery + Redis 异步队列
│   │   ├── celery_app.py    应用与配置（Windows 固定 solo 池）
│   │   ├── tasks.py         6 类任务：闭环/压测/Master/专业 Agent/对账/数据重建
│   │   ├── jobstore.py      task_jobs 状态机落库
│   │   └── dispatcher.py    submit / status / queue_health
│   ├── services/          商品/供应商/订单/利润/分析/对账/闭环/压力测试
│   └── api/main.py        FastAPI
├── config/settings.py     配置（环境变量 / .env）
├── migrations/            Alembic 迁移（env.py + versions/0001_initial_schema.py）
├── scripts/               可直接运行的验收脚本
├── tests/                 pytest（数据一致性、利润、适配层、库存闸门、CORS、引导）
├── docs/                  设计方案、架构、API、数据模式、验收、部署
└── streamlit_app.py       21 页中文后台
```

## 4. 数据模式：没有真实数据也能开发

| 模式 | 数据来源 | 当前状态 |
|---|---|---|
| MOCK | 本地 PostgreSQL 模拟库（500 SKU / 3000 订单 / 11800+ 财务流水） | 默认启用，完整可用 |
| PUBLIC | Amazon Reviews 2023（流式 JSONL）+ Olist 巴西电商 CSV | 已实现，需自行下载数据文件 |
| SANDBOX | Amazon SP-API（LWA + SigV4 + 令牌桶限流 + 请求日志） | 已实现，缺凭证时**直接报错不伪造** |
| LIVE | Amazon / Shopify / eBay / TikTok Shop | 未授权，**已按设计禁用** |

切换模式只改变取数适配器，不改动业务表，切换前后经营读数一致（有测试保证）。

## 5. 13 个 Agent

| # | Agent | 职责 | 主要工具 |
|---|---|---|---|
| 1 | 市场调研 | 需求/竞争/价格带/机会评分 | 站点拆分、竞品、评论 |
| 2 | 智能选品 | 需求×利润×竞争×风险打分 | 商品检索、单位经济 |
| 3 | 供应商 | 比价、交付与质量风险、采购建议 | 供应商评分、采购建议 |
| 4 | 利润 | 成本拆解、保本价、定价、敏感性 | 单位经济、定价建议 |
| 5 | 商品内容 | 标题/五点/关键词/多语言 | 详情、上架检查 |
| 6 | 营销广告 | CTR/CVR/ROAS/ACOS 与预算重分配 | 广告报表 |
| 7 | 订单 | 状态分布、超时未发、异常 | 订单、异常扫描 |
| 8 | 库存 | 断货/低库存/积压、补货量 | 库存预警、采购建议 |
| 9 | 物流 | 承运商延迟率、运费、时效 | 物流单、订单统计 |
| 10 | 客服售后 | 问题分类、多语言回复草稿 | 订单详情、评论 |
| 11 | 财务 | 损益、费用结构、回款、多币种 | 损益表、订单 |
| 12 | 经营分析 | 增长、集中度、亏损与积压预警 | 总览、商品表现、损益 |
| 13 | Master | 意图识别、任务拆解、调度、汇总 | LangGraph 编排 |

设计原则：**算数不让模型做**。所有金额、比率都来自确定性 Python 工具；大模型只负责把事实组织成中文结论，无 Key 时自动降级为模板，不会编造数字。

## 6. 真实验证结果（可复现）

- 数据对账：**13/13 通过**（库存账实、订单金额勾稽、销售/退款/广告/采购流水、物流覆盖、广告漏斗、无负库存、无悬空外键）；在 PostgreSQL 上复跑同样 13/13
- 自动化测试：**pytest 全绿**（含生成器确定性、适配层四模式、利润公式、Agent 与 Master 编排）
- 业务闭环：13 步全部执行，闭环写库后对账仍 **13/13**
- 后台：21 个页面逐页渲染验证，无异常
- 数据库迁移：PG 与 SQLite 的营收/成本/广告/退款读数完全一致（130,718.16 / 52,786.70 / 5,668.96 / 6,425.76）
- 大模型：默认通道为 Qwen。`run_agents.py --llm-check` 实测：连通性 22 秒，利润 Agent 成稿 54.7 秒且 `llm_used=True`，结论里的成本/保本价与确定性计算一致；DeepSeek 账户余额不足返回 402 时系统降级且如实提示，未伪造文案
- 异步队列：`/api/queue/health` 能如实区分「Redis 不通」「Redis 通但无 worker」「worker 在线」三种状态，提交的作业在 `task_jobs` 表可查完整生命周期
- 库存闸门（Batch A）：库存不足时闭环**中止于第 8 步**，不建单、不扣库存、不写财务流水，返回 `reason=stock_insufficient` 与所需/实际数量；样本 SKU `XB-00237`（`on_hand=1`，需求 2）只读验证被拒绝，`on_hand` 保持 1
- 启动引导（Batch A）：空库 `action=created`、存量库 `action=stamped`（行数零变化）、重复启动 `action=upgraded`（`seeded=false`），真实 PG 上 27 张表逐一行数比对一致，对账仍 13/13
- 自动化测试规模：**77 passed**（含库存闸门 10、引导 8、Agent 隔离 5、CORS 10）

## 7. 明确的能力边界与限制

1. **没有真实 Amazon 账号**：SP-API 只有客户端与错误处理，未产生任何真实调用；Sandbox 也需要开发者账号凭证，未配置时全部拒绝。
2. **模拟数据不是市场事实**：竞品价格、BSR、评论均按分布生成，只用于验证流程与算法，不能用于真实选品决策。
3. **广告数据是模拟投放**：转化归因与订单表一致（同源生成），但不代表真实广告平台口径。
4. **大模型通道限制**：当前落的是 Qwen 中转通道（无官方 DashScope Key），单次约 90 秒；官方通道代码路径存在但未实测。余额/网络异常时系统降级，功能仍可用但文案质量下降。
5. **未做真实支付/结算**：财务为内部记账口径，未对接 Amazon 结算报告。
6. **部署形态**：本机 PG 单实例 + 单 worker（solo 池，单并发）；未做多租户、鉴权、读写分离与并发压测。
7. **队列 broker 不是 Redis**：本机 Redis 是微软移植版 3.0.504，Celery 5.x 的 Lua 脚本在其上直接报错，
   因此实际使用 PostgreSQL 作 broker（kombu sqla 传输）。换成 Redis >= 5 后自动切回，代码不用改。
8. **solo 池单并发**：worker 跑闭环（内含多次 Qwen 调用，单次 50-90 秒）时，其它任务会排队等待。
9. **Docker compose 未实跑**：本机 Docker Desktop 未运行，`docker-compose.yml`（db/redis/api/worker/ui 五服务）只做了语法校验。空卷初始化逻辑改用临时 SQLite 库 + 真实 PG 存量库两条路径分别验证过，但「删卷重建」这一步没有在真实数据卷上执行。

## 8. 文档

- **设计方案与实现记录（Agent 架构 / 编排 / 交付清单）**：`docs/AGENT_DESIGN.md`
- 前端说明（27 页 / 设计 token / 交互约定）：`docs/FRONTEND.md`
- **第一阶段审计**：`docs/AUDIT_PHASE2.md`（24 个问题 / P0-P2 / 每项含证据与修改建议）
- **第二阶段第一批修复报告（库存闸门 / 启动引导 / Agent 隔离 / CORS 止血）**：`docs/PHASE2_BATCH_A_REPORT.md`
- 架构与数据模型：`docs/ARCHITECTURE.md`
- API 接口：`docs/API.md`
- 数据模式接入指南：`docs/DATA_MODES.md`
- 生产化改造（PG / Qwen / 异步队列）：`docs/QUEUE_AND_DB.md`
- 阶段验收报告：`docs/ACCEPTANCE.md`
- 部署说明（本地/Docker/Linux）：`docs/DEPLOY.md`
