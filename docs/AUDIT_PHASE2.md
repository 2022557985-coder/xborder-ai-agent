# 第二阶段架构审计报告（Phase 1 / 14）

> 审计对象：`xborder_ai`（跨境电商 AI Agent 系统）
> 审计时间：2026-11-28
> 审计方式：**只读**。全部结论来自命令输出、源码行号、实际运行结果。
> 审计范围：`app/` `config/` `scripts/` `tests/` `web/src/` `Dockerfile` `docker-compose.yml`
> 代码规模（实测）：Python 51 文件 / 9,531 行；前端 `web/src/` 下 27 个路由页面 + `NotFound` + 组件库

---

## 0. 审计方法与证据标准

本报告不使用"应该""大概""可能"作为判断依据。每个结论后面标注 `[证据]`，指向具体命令输出或文件行号。

审计使用的取证手段：

| 手段 | 用途 |
|---|---|
| `grep -rn` 全量扫描 | 认证、锁、约束、幂等、迁移、日志等"存在性"判断 |
| 读取 `app/openapi.json` | 34 个接口的**真实响应契约**（不是文档描述） |
| 直接实例化并运行 | Agent 单例行为、SQLAlchemy 生成 SQL 的实际形态 |
| `pytest tests -q` | 真实测试通过数与覆盖范围 |
| 读 `Dockerfile` / `docker-compose.yml` | 部署路径是否可跑通 |

**关键立场**：`README.md`、`docs/*.md`、代码注释里的自我描述一律不作为"已实现"的证据。例如注释写"幂等：先清掉上一次的演示单据"，审计要判断的是它究竟是不是幂等——下文 P1-06 给出了否定结论。

---

## 1. 现状盘点

### 1.1 已实现且质量合格（不要动）

| 项 | 实测数据 | 证据 |
|---|---|---|
| 数据表 | 22 张 | `grep -c "__tablename__" app/db/models.py` → 22 |
| API 路由 | 35 个路由对象 / 34 个唯一路径（`POST` 与 `GET /api/tasks` 共用同一路径） | 运行 `app.routes` → 35，`Counter(path)` → 34 |
| 专业 Agent | 12 个 | 运行 `len(SPECIALISTS)` → 12（business_analyst / customer_service / finance / inventory / listing / logistics / market_research / marketing / order / product_selection / profit / supplier） |
| Master 编排 | 1 个（三节点 LangGraph） | `get_master()` 单例 |
| 工具 | **23 个**（此前文档写 24，以实测为准） | 运行 `len(registry._tools)` → 23 |
| 对账检查 | 13 项 | `reconciler.py` 中 13 个 `check_*` 函数 |
| 压测场景 | 10 个 | `app/services/stress.py` |
| Celery 任务 | 6 类 | `TASK_MAP` 6 项 |
| 业务闭环 | 13 步 | `business_flow.py::run_full_flow` |
| 数据模式 | MOCK / PUBLIC / SANDBOX / LIVE 四模式，LIVE 强制禁用 | `test_live_mode_is_disabled` 通过 |
| 测试 | 4 文件 / 33 个测试函数 → **44 passed, 0 failed**（11.7s） | `pytest tests -q` |
| 事务语义 | `session_scope()` 正确：成功 commit / 异常 rollback 后重新抛出 / finally close | `app/db/session.py:71-82` |
| SQL 注入 | **未发现**。全项目无字符串拼接 SQL，`text()` 仅用于静态语句与参数化查询 | `grep -rn "f\"SELECT\|\.format("` → 仅命中 URL 模板 |
| 敏感信息落日志 | **未发现**。全项目仅 1 处 `print`，无 key/token 日志 | `grep -rn "print(" app/` → 1 |
| 前端 API 层纪律 | **合格**。组件内 `fetch(` 出现 **0** 次，全部经 `src/lib/api/endpoints.ts` | `grep -rn "fetch(" src/pages src/components` → 0 |
| 前端单页错误隔离 | 27 路由全 `React.lazy` + `PageErrorBoundary`，单页崩溃不白屏 | `AppShell.tsx` |

### 1.2 部分实现（有骨架，缺关键能力）

| 项 | 已有 | 缺失 |
|---|---|---|
| 财务 | `finance_txns` 有 `direction`/`amount`/`amount_usd`/`fx_rate_usd` | 双分录、期间（period）、冲销（reversal）、金额用 `Float` |
| 库存 | `on_hand` / `inbound` / `reorder_point` / `safety_stock` | `reserved` / `available` / `damaged`、行锁、非负约束 |
| 任务状态机 | `queued/running/success/failed` | `WAITING`/`RETRYING`/`CANCELLED`、`retry_count`、`current_step`、`recoverable` |
| 队列 | broker 健康、worker 心跳表、积压数 | 重试、重投、stale `running` 回收、多并发 |
| Agent 可靠性 | LLM 异常→确定性降级、`degraded` 状态 | 重试、熔断、成本控制、Prompt 注入防护、运行态隔离 |
| 部署 | Dockerfile + compose 5 服务 | 表结构初始化、健康检查、非 root、前端托管 |

### 1.3 尚未实现（全项目 0 处）

| 项 | 取证命令 | 结果 |
|---|---|---|
| 用户认证 | `grep -rn "get_current_user\|Authorization" app/` | 仅命中 HTTP header 字符串，无认证逻辑 |
| 权限 / 角色 | `grep -rn "permission\|role" app/` | 仅命中 LLM `messages.role` |
| 多租户 | `grep -rn "tenant_id\|created_by" app/` | 0 |
| 数据库迁移 | `ls alembic.ini migrations/ versions/` | 全部不存在 |
| 幂等 | `grep -rn "idempot\|dedup" app/` | 仅 `sandbox_source.py` 的 SP-API `request_id` |
| 行级锁 | `grep -rn "with_for_update\|FOR UPDATE\|isolation_level"` | 0 |
| 数据库约束（CHECK） | `grep -c "CheckConstraint" app/db/models.py` | 0 |
| 精确小数 | `grep -c "Numeric" app/db/models.py` | **0**（全部 `Float`） |
| 统一异常处理 | `grep -rn "exception_handler" app/` | 0 |
| 日志体系 | `grep -rn "getLogger\|basicConfig" app/ config/ scripts/` | 0 |
| 指标中心 | `find . -name "metrics*.yaml"` | 0 |
| API 测试 | `grep -rn "TestClient\|httpx" tests/` | 0 |
| 前端测试 | `find web/src -name "*.test.*" -o -name "*.spec.*"` | 0 |
| 登录页 | `ls web/src/pages \| grep -i "login\|auth"` | 无 |

### 1.4 无法验证（本次审计无法给出结论，不臆测）

**审计所用的实际运行环境**（实测，不是假设）：

```
db_backend: postgresql
db_url:     postgresql+psycopg://postgres@127.0.0.1:5433/xborder
health:     {'backend': 'postgresql', 'ok': True, 'server_version': '16.15'}
data_mode:  MOCK
```

即：44 个测试与全部复现实验都是跑在 **真实 PostgreSQL 16.15** 上的，不是 SQLite 回退。这一点很重要——P1-15（浮点误差测量）与 P1-02（流水号竞争）都是 PG 下的真实行为，不是 SQLite 特性。

| 项 | 原因 |
|---|---|
| PostgreSQL 下的**真实并发压测** | 已用临时表复现 P1-02，但**未做**多线程/多进程的端到端压力测试（如 50 并发调用 `/api/business-flow/run`），因为那会向业务表写入真实单据 |
| Celery 真实投递链路 | 需 Redis/PG broker + worker 同时在线，本次未启动（避免污染 `task_jobs` 现有记录） |
| 真实 Amazon 平台交互 | SANDBOX 需凭证，LIVE 被强制禁用。按设计**无法**验证，也不应验证 |
| 前端 90s 长请求下的挂起行为 | 需人为制造后端 hang，未构造 |
| 行覆盖率百分比 | `coverage` 未安装。测试覆盖结论来自"哪些模块被 import、覆盖哪 4 个文件"，不是百分比 |

### 1.5 存在缺陷（有实现，但行为与承诺不符）

见第 2 节 P1-06 / P1-07 / P1-11 / P1-13 / P1-15。

---

## 2. 问题清单

严重度定义：
- **P0**：不修不能对外演示/部署，或会直接产生错误数据
- **P1**：上线前必须修，否则故障无法定位、数据会静默错
- **P2**：可排期修，影响可维护性与效率

---

### P0-1 容器部署首次启动全站 500：表结构从未初始化

| 项 | 内容 |
|---|---|
| **所属模块** | 部署 / 数据库 |
| **状态** | 存在缺陷 |
| **真实证据** | ① `grep -n "on_event\|lifespan\|startup\|init_db" app/api/main.py` → **空**，API 进程启动不做任何建表；② `init_db()` 全项目仅 2 个调用点：`scripts/init_db.py:36` 和 `app/queue/tasks.py:103`（seed 任务内部）；③ `docker-compose.yml` 的 `api` 服务 `command` 直接 `uvicorn ...`，**没有任何一步执行 `scripts/init_db.py`**；④ `README.md` 第 40 行要求人工跑 `python scripts/init_db.py --reset`，容器路径绕过了这一步 |
| **风险等级** | P0 |
| **可能后果** | `docker compose up` 起在空 volume 上 → 22 张表全不存在 → 35 个接口**全部** 500（`relation "products" does not exist`）。因为 P1-13 没有统一异常处理，前端只会看到裸 500 而非可读提示。演示时第一次请求就炸 |
| **修改建议** | 用 `lifespan` 注册启动钩子：`create_all` 幂等建表（**不 drop**）+ 仅当关键表为空时才 seed。compose 的 `api` 服务增加 `command: sh -c "python scripts/init_db.py --no-reset && uvicorn ..."`。同时给 `init_db` 加 `--if-empty` 语义，避免重启覆盖数据 |
| **修改成本** | 0.5 人日（`main.py` +10 行、`init_db.py` +15 行、compose +2 行） |
| **是否立即修复** | **是** |

---

### P0-2 无认证 / 无授权 / 无租户，且 CORS 全开

| 项 | 内容 |
|---|---|
| **所属模块** | 安全 |
| **状态** | 尚未实现 |
| **真实证据** | ① `grep -rn "get_current_user\|tenant_id" app/` → **0 文件命中**；② 35 个路由装饰器中 `Depends()` 出现 **0 次**；③ 22 张表**无一**有 `tenant_id` / `created_by` 字段；④ `app/api/main.py:38` `CORSMiddleware(allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])`；⑤ 写接口存在：`POST /api/products/{id}/publish`、`POST /api/data-sources/mode`、`POST /api/tasks`、`POST /api/tasks/{job_no}/cancel`、`POST /api/business-flow/run` |
| **风险等级** | P0 |
| **可能后果** | ① 任何能访问 8000 端口的人可改写商品上下架状态、切换数据模式、提交任意任务；② `allow_origins=["*"]` + 无 CSRF 防护 → 用户浏览器打开任意恶意网页，即可向 `127.0.0.1:8000` 发起跨站写请求（浏览器对简单 POST 不预检），把数据模式从 MOCK 切走或触发业务闭环；③ 无法支撑"多租户 SaaS"定位，任何租户数据互相可见 |
| **修改建议** | 分三步：**第一步**（不引入用户体系也能做）把 CORS 收紧为显式白名单 + 写接口要求 `X-Requested-With` 头；**第二步**加最小用户表（`users(id, email, password_hash, role, tenant_id)`）+ Bearer JWT + `get_current_user` 依赖，写接口挂 `require_role("operator")`；**第三步**给 22 表补 `tenant_id` 并在所有查询入口注入过滤（与 P1-05 迁移一起做） |
| **修改成本** | 5–7 人日（第二步 3 人日、第三步 3 人日、CORS 收紧 0.2 人日） |
| **是否立即修复** | **是**（至少先做 CORS 收紧，成本 0.2 人日，可当天上线） |

---

### P0-3 库存校验形同虚设：`stock_ok` 算出来不用，强制扣减 + 硬编码"校验通过"

> 这是我在审计中发现的**最严重的一条**：不需要并发、不需要压测、单线程一次正常调用就能触发，且系统会**对外声称校验通过**。

| 项 | 内容 |
|---|---|
| **所属模块** | 业务闭环 / 库存 |
| **状态** | 存在缺陷 |
| **真实证据** | `app/services/business_flow.py:207-223`：<br>`207:  stock_ok = inv.on_hand >= qty`<br>`208:  inv.on_hand -= qty`<br>`223:  "summary": f"库存校验通过（可售 {inv.on_hand} 件），已生成发货任务"`<br>全项目 `grep -n "stock_ok"` 只有 **2 处命中**：第 207 行赋值、第 220 行原样塞进 `data`。**没有任何 `if stock_ok` 判断，它不拦截任何东西**；第 223 行文案是无条件硬编码的短句，与 `stock_ok` 真假无关。<br><br>**当前数据里就有一个可指名的触发样本**（只读查询，未执行闭环）：<br>`qty` 在 `business_flow.py:193` 被硬编码为 `2`；<br>查库得到 `products.sku = 'XB-00237'`（`listing_status = 'live'`，US-FBA 仓）当前 **`on_hand = 1`**；<br>即：只要 `product_selection` 选中这个 SKU，闭环就会把它扣成 `on_hand = -1`，而第 9 步仍然输出"库存校验通过"。<br>（`inventory` 全表 40 行中 `on_hand < 2` 的有 1 行，`on_hand < 0` 当前为 0 行——说明负库存尚未发生，但发生路径是通的。我**没有**实际跑闭环去制造它，因为这要往业务表写单据。） |
| **风险等级** | **P0** |
| **可能后果** | ① 当 `on_hand < qty` 时，闭环**照样扣减**，`on_hand` 直接变负数——13 项对账里的 `check_no_negative_stock` 会在下一轮对账时报警，但货已经"卖"出去了；② 更严重的是**系统在说假话**：以 `XB-00237` 为例，库存只有 1 件却要卖 2 件，第 9 步仍然输出"库存校验通过（可售 **-1** 件）"——数字和结论自相矛盾，任何看这个界面的人都会以为校验生效了；③ 这条恰好踩中最高原则第 7 条（不许把未生效的校验描述成已通过）；④ 下游 `business_analyst` / `inventory` Agent 读到这些 `steps` 会基于错误前提给建议 |
| **修改建议** | ① 让校验真的生效：`if not stock_ok: return {"ok": False, "error": f"{p.sku} 可售 {inv.on_hand} < 需求 {qty}", "steps": steps}`（在扣减**之前**返回）；② 文案改为由真实状态驱动：通过时写"库存校验通过"，不足时写"库存不足，缺 X 件，已中止下单"；③ 把校验从"流程内 if"升级为数据库约束（`CheckConstraint("on_hand >= 0")`），避免任何代码路径绕过；④ 顺带修正第 220 行——`data` 里应该带 `stock_ok` 的**真实值**并让前端用它决定徽标颜色，而不是让 summary 自带结论 |
| **修改成本** | 0.5 人日（改 1 处判断 + 2 处文案 + 补 CHECK 走 P1-05 迁移） |
| **是否立即修复** | **是，且优先级最高**——它是唯一一条"系统主动输出与事实相反的结论"的问题 |

---

### P1-01 库存扣减是"读-改-写"，无锁且无约束（**原定级 P0，下调为 P1**）

> **降级说明**：我最初把它定为 P0。核查后确认：系统**没有下单接口**（35 个路由里没有任何 `POST /api/orders`），订单只由 seeder 和 `run_full_flow` 产生；因此"并发超卖"的实际暴露面只有 `POST /api/business-flow/run` 与 `POST /api/tasks`。单线程场景下的真正漏洞已单独提为 P0-3。此项因此下调为 P1。

| 项 | 内容 |
|---|---|
| **所属模块** | 库存 |
| **状态** | 部分实现 + 存在缺陷 |
| **真实证据** | ① `inventory` 表字段仅 `on_hand / inbound / reorder_point / safety_stock / updated_at`（`models.py:155-166`），**无 `reserved` / `available` / `damaged`**；② `grep -rn "with_for_update\|FOR UPDATE\|isolation_level\|SERIALIZABLE"` → **全项目 0 处**；③ 扣减是 Python 层读改写：`business_flow.py:207-208`、`generator.py:465/523`、`business_flow.py:145/262/349`；④ `grep -c "CheckConstraint"` → **0** |
| **风险等级** | **P1**（原 P0，已下调） |
| **可能后果** | ① 两个并发闭环各自 `cleanup_demo()` 反向冲销（`:349` `inv.on_hand -= mv.qty`）再各自扣减 → lost update → **`on_hand != sum(inventory_moves.qty)`，对账 `check_inventory_balance` 由 13/13 变为失败**；② 无 `reserved` 字段 → 已下单未发货的库存仍被算作"可售"，同一批货可被卖两次；③ 数据库不拦负数（P0-3 会先制造出负数，这里让它能落库） |
| **修改建议** | ① 扣减改原子 UPDATE：`UPDATE inventory SET on_hand = on_hand - :q WHERE product_id=:p AND warehouse=:w AND on_hand >= :q`，用 `rowcount == 0` 判定库存不足并中止；② 补 `reserved` / `available`（`available = on_hand - reserved` 用生成列或视图）/ `damaged`；③ 加 `CheckConstraint("on_hand >= 0")`、`CheckConstraint("reserved >= 0")`；④ 高争用场景再用 `SELECT ... FOR UPDATE` 包住"检查+扣减" |
| **修改成本** | 4–5 人日（模型 + 迁移 + 扣减路径重写 + 并发用例） |
| **是否立即修复** | **是**（与 P0-3 同批做，二者改的是同一段代码） |

---

### P1-02 `txn_no` 用 `count(*)+1` 生成，并发撞唯一约束（**原定级 P0，下调为 P1**）

> **降级说明**：已在真实 PG 上复现（见证据），后果是整条事务回滚，属"数据被丢弃"级别。但触发条件是并发调用闭环，单人演示不会出现，且 `finance_txns` 的 `txn_no` 冲突不会留下脏数据（事务整体回滚）。因此定为 P1——危害高、触发窄。

| 项 | 内容 |
|---|---|
| **所属模块** | 财务 / 并发 |
| **状态** | 存在缺陷 |
| **真实证据** | `app/services/business_flow.py:72-80`：<br>`seq = int(s.scalar(select(func.count(FinanceTxn.id))) or 0) + 1`<br>`s.add(FinanceTxn(txn_no=f"TXND{seq:07d}", ...))`<br>而 `models.py:283` `txn_no: Mapped[str] = mapped_column(String(40), unique=True, index=True)`<br><br>**已在真实 PostgreSQL 16.15 上复现**（会话级临时表 `txn_no text unique`，不触碰业务数据）：<br>两个并发会话各自执行 `count(*)+1` → 都得到 `1` → 都生成 `TXND0000001` → 第二个 insert 抛：<br>`IntegrityError: 重复键违反唯一约束"_r3_txn_no_key" DETAIL: 键值"(txn_no)=(TXND0000001)" 已经存在` |
| **风险等级** | **P1**（原 P0，已下调） |
| **可能后果** | 两个并发闭环读到相同的 `count`，生成相同流水号 → 后提交者 `IntegrityError` → **整条 13 步闭环事务回滚**，已生成的采购单/广告/订单全部丢弃。用户看到"业务闭环偶发失败"却无法复现定位。典型"计数当序列"反模式 |
| **修改建议** | ① 首选：`txn_no` 改用 PG 序列 `nextval`，或先 insert 拿 `id` 再回填 `txn_no`，彻底消除竞争窗口；② 次选：日期前缀 + uuid；③ 两者都要加 `IntegrityError` 重试；④ **同类模式需一并排查**：`order_no` / `po_no` / `refund_no` / `campaign_no` / `run_no` 是否也用 count 生成（`generator.py` 中已有同类疑点） |
| **修改成本** | 1 人日（含全项目同类模式排查） |
| **是否立即修复** | **是** |

---

### P1-03 34 个接口零响应契约，前端类型全是手写

| 项 | 内容 |
|---|---|
| **所属模块** | API / 前后端契约 |
| **状态** | 尚未实现 |
| **真实证据** | 程序化读取 `app.openapi()`：**34 个 path 中，34 个响应 schema 为 `{'type': 'object', 'additionalProperties': True}` 或 array of 同物，具体 schema = 0**。原因是所有路由返回类型标注为 `dict[str, Any]` / `list[dict]`，**无一个 `response_model=`** |
| **风险等级** | P1 |
| **可能后果** | ① 前端 `web/src/lib/api/types.ts` 的每个 interface 都是**纯手工抄写**，后端改字段名/层级（例如 `order` 从嵌套改扁平）编译器完全无法发现；② 第一阶段真实发生过的"订单详情结构不匹配 → 整页崩溃"，根因就在这里；③ 无法做契约测试，无法生成 SDK，无法用 OpenAPI 校验 |
| **修改建议** | 分批给 35 个路由补 Pydantic 响应模型（`OrderDetail`、`ProductListItem`、`PnlResponse`…共约 30 个 model），`response_model=` 挂上去。补完后：① OpenAPI 变成真契约；② 前端类型可以用 `openapi-typescript` 自动生成，永久消灭手抄漂移；③ 顺手把"30 个 model"本身当作 API 测试的断言依据 |
| **修改成本** | 4–6 人日（30 个 model + 全部路由挂载 + 回归 27 页面） |
| **是否立即修复** | **是**（这是消灭一类 bug 的根因修复，不是锦上添花） |

---

### P1-04 Agent 单例的工具调用记录跨运行累积（实测 3→6→9）

| 项 | 内容 |
|---|---|
| **所属模块** | Agent / 并发 |
| **状态** | 存在缺陷（**已实测复现**） |
| **真实证据** | `app/agents/base.py:72` `__init__` 里 `self._calls = []`，但 `run()`（第 97–118 行）**从头到尾没有重置 `self._calls`**，第 116 行直接 `result.tool_calls = self._calls`。而 Agent 是**长生命周期单例**（`SPECIALISTS` dict 与 `get_master()` 都返回同一实例）。实测输出：<br>`run1 tool_calls = 3`<br>`run2 tool_calls = 6`<br>`run3 tool_calls = 9` |
| **风险等级** | P1 |
| **可能后果** | ① 第 N 次运行返回的 `tool_calls` 混入了前 N-1 次调用的记录，前端"工具调用"面板数据**是错的**（本次审计前已上线的 Agent 页 Drawer 就受影响）；② 单例上 `_calls` 无上限增长 → 长期运行内存泄漏；③ 更严重的是**线程安全**：35 个路由全部是同步 `def`（非 `async def`），FastAPI 把它们放在 AnyIO 线程池执行 → 同一个 Agent 的两个并发请求会往**同一个 list** 里 append，互相污染，甚至 `list.append` 与迭代同时发生 |
| **修改建议** | ① `run()` 开头 `self._calls = []`（最小修复，1 行）；② 更彻底：`_calls` 不再挂实例，改为 `run()` 内部局部 list 通过参数传给 `call_tool`，或用 `contextvars.ContextVar` 存，天然线程/协程隔离。**推荐②**，因为①只解决串行场景，并发仍会互相污染 |
| **修改成本** | 0.3 人日（方案②需改 `call_tool`/`safe_call`/`run` 三处签名 + 13 个 Agent 的调用点验证） |
| **是否立即修复** | **是**（1 行版本可立刻止血，彻底版排进本阶段） |

---

### P1-05 无数据库迁移机制，`create_all` 无法修改既有表

| 项 | 内容 |
|---|---|
| **所属模块** | 数据库 / 运维 |
| **状态** | 尚未实现 |
| **真实证据** | ① `ls alembic.ini migrations/ versions/` → 全部不存在；② `app/db/session.py:85-90` `init_db()` 只有 `Base.metadata.create_all(engine)`；③ `create_all` 的语义是"表不存在则建"，**表已存在时完全不动** |
| **风险等级** | P1 |
| **可能后果** | P1-15（金额改 Numeric）、P1-01（加 reserved 列）、P0-2（加 tenant_id）这三项**都改不动现有库**——`create_all` 会静默跳过，代码却已按新结构查询 → `column does not exist` 运行时报错，且错误发生在第一行 SQL 而不是启动时，极难定位。这是"看着加了字段、线上没有"的典型事故 |
| **修改建议** | 引入 Alembic：`alembic init migrations`，`env.py` 接 `config.settings.db_url`，以当前 22 表为 `0001_initial`（用 `--autogenerate` 从 `Base.metadata` 生成基线），随后 P0-2 / P1-01 / P1-15 各自一个 revision。compose 与 `start_api.bat` 启动前跑 `alembic upgrade head`（与 P0-1 合并成一件事） |
| **修改成本** | 1.5 人日（基线对齐 + 3 个 revision + 启动集成） |
| **是否立即修复** | **是**（必须先于 P0-2 / P1-01 / P1-15 落地） |

---

### P1-06 无幂等机制；业务闭环的"幂等"实为破坏性清理

| 项 | 内容 |
|---|---|
| **所属模块** | 业务闭环 / 一致性 |
| **状态** | 存在缺陷 |
| **真实证据** | ① `grep -rn "idempot\|dedup" app/` → 仅 `sandbox_source.py` 的 SP-API `request_id`，业务层 **0**；② `business_flow.py:85` `run_full_flow` 第一行就是 `cleanup_demo()  # 幂等：先清掉上一次的演示单据`；③ `_DEMO_STATE` 是**模块级全局 dict**（`:43`），靠 `data/demo_state.json` 边车文件（实测存在，42 字节）跨进程传递；④ `cleanup_demo()` 按这个文件里记的 `published` / `created_inventory` 列表去回滚 |
| **风险等级** | P1 |
| **可能后果** | ① "幂等"在这里等于"每次运行先删上次的数据"——**并发运行两次，第二个请求会把第一个跑到一半的单据删掉**，产生半成品数据；② `demo_state.json` 丢失或损坏（`_load_state` 里 `except (OSError, ValueError): pass` 静默吞掉）→ cleanup 找不到要删的记录 → 孤儿数据永久堆积，且 `check_orphans` 会把它们报成对账失败；③ 多进程部署（uvicorn 多 worker / celery 多进程）时每个进程持有**自己那份** `_DEMO_STATE`，互相覆盖对方的 json 文件 → 状态彻底失真；④ 任何写接口（`POST /api/tasks`、`/publish`）重复提交都产生重复记录，无 `Idempotency-Key` 支持 |
| **修改建议** | ① 闭环改为**纯增量 + 唯一业务键**：给演示单据加 `batch_no`（一次运行一个 uuid），清理按 `batch_no` 删而不是靠外部文件；② 状态从 json 边车搬进数据库表（`flow_batches(batch_no, state_json, created_at)`），多进程共享；③ 写接口支持 `Idempotency-Key` 头，同 key 24h 内返回首次结果；④ `cleanup_demo` 不再作为 `run_full_flow` 的隐式前置，改为显式参数 `reset_previous: bool = False` |
| **修改成本** | 3 人日 |
| **是否立即修复** | **是**（②④ 可先做，成本 1 人日） |

---

### P1-07 撤销状态被记成 `failed`，靠字符串 "撤销" 匹配

| 项 | 内容 |
|---|---|
| **所属模块** | 任务队列 / 状态机 |
| **状态** | 存在缺陷 |
| **真实证据** | ① `models.py:341` 起 `TaskJob.status` 只有 `queued/running/success/failed` 四个取值，**无 `CANCELLED`**；② `dispatcher.py:93` 撤销时写 `jobstore.mark_finished(job_no, "failed", error="用户撤销")`；③ `tasks.py:36` 用**字符串包含**判断是否已撤销：`if existing and existing["status"] == "failed" and "撤销" in (existing.get("error") or "")` |
| **风险等级** | P1 |
| **可能后果** | ① 用户主动撤销的任务与真正失败的任务在 `counts_by_status()`、前端筛选、告警里**完全不可区分**——`worker` 故障率统计被撤销操作污染；② 任何下游报错信息里恰好含"撤销"二字（例如未来接入的文案），任务会被误判为"已撤销"而跳过执行；③ 语义靠字符串而不是枚举，是最脆弱的那类设计；④ 另有一处误标：`tasks.py:106` `_seed` 在"数据库已有数据"时返回 `{"ok": False}` → 被记成 `failed`，但这是**合法的业务拒绝**，不是故障 |
| **修改建议** | ① `status` 增加 `cancelled` 取值（若用 PG enum 需迁移；用 `String` 则改常量即可）；② `cancel_job` 写 `cancelled`；③ `run_job` 的前置检查改判 `status == "cancelled"`；④ 业务拒绝用独立字段 `refused: bool` 或 `status="refused"`，不要塞进 `failed`；⑤ `counts_by_status` 与前端筛选同步支持新状态 |
| **修改成本** | 1 人日（含前端状态徽标与筛选同步） |
| **是否立即修复** | **是** |

---

### P1-08 任务无重试、无重投、无 stale 回收，失败即永久丢失

| 项 | 内容 |
|---|---|
| **所属模块** | 任务队列 / 可靠性 |
| **状态** | 尚未实现 |
| **真实证据** | ① `tasks.py` 6 个 `@celery_app.task` **全部没有** `autoretry_for` / `max_retries` / `retry_backoff`；② `celery_app.py` `task_acks_late=_broker["kind"] != "postgres"` → 在 PG broker 下 **acks_late=False**，worker 拿到消息即确认；③ 全项目无"扫描 `running` 超时任务并重置"的代码（`grep -rn "stale\|reaper\|timeout_job"` → 0）；④ `queue_task_timeout` 默认 **3600s**（`settings.py:135`） |
| **风险等级** | P1 |
| **可能后果** | ① 一次网络抖动（LLM 超时、PG 连接被 `pool_recycle` 回收）就让任务永久 `failed`，无自动重试；② worker 在任务执行中崩溃（PG broker + acks_late=False）→ 消息已确认 → **任务永久消失**，`task_jobs` 里永远停在 `running`，没有任何机制会发现；③ 没有任何重试上限/退避策略，未来加 `autoretry_for` 也是无限重试反模式 |
| **修改建议** | ① 6 个任务统一加 `autoretry_for=(Exception,), max_retries=3, retry_backoff=True, retry_jitter=True`，只对**幂等任务**开启（依赖 P1-06）；② 补 `retry_count` 字段并落库；③ 写一个定时清理任务（celery beat，每 5 分钟）：把 `status=running AND started_at < now() - task_time_limit` 的作业重置为 `queued` 并 `retry_count += 1`，超限则置 `failed` 且 `recoverable=False`；④ PG broker 下改 `task_acks_late=True`（配合 ③ 的幂等与超时判定才安全） |
| **修改成本** | 2.5 人日 |
| **是否立即修复** | **是**（依赖 P1-06 幂等） |

---

### P1-09 `worker_pool="solo"` 写死在 conf，与 compose 的 `--concurrency=2` 冲突

| 项 | 内容 |
|---|---|
| **所属模块** | 任务队列 / 部署 |
| **状态** | 存在缺陷 |
| **真实证据** | ① `app/queue/celery_app.py` 末尾 `celery_app.conf.update(... worker_pool="solo" ...)`，注释写"Windows 默认 prefork 会因 spawn 语义出问题，统一走 solo"；② `docker-compose.yml` 的 worker 服务 `command: [... "--concurrency=2" ...]`；③ `worker_pool` 在 conf 里被显式设为 `solo`，**优先级高于命令行 `--concurrency`**，solo 池不支持并发 |
| **风险等级** | P1 |
| **可能后果** | ① 容器里（Linux）实际是**单并发** worker，`--concurrency=2` 完全无效，是"看起来配了 2 实际是 1"的假配置；② 结合 P1-08 的 3600s 超时：一个卡住的任务会让**唯一**的 worker 阻塞一小时，后面所有任务排队堆积；③ Linux 部署白白牺牲了并发的收益 |
| **修改建议** | Windows 与 Linux 分流：`worker_pool` 由环境变量控制（`XBORDER_WORKER_POOL`），Windows 默认 `solo`、Linux（容器）默认 `prefork` 并允许 `--concurrency` 生效。或用 `scripts/run_worker.py` 在 Windows 下显式传 `--pool=solo`，把 `worker_pool` 从 conf 里删掉 |
| **修改成本** | 0.3 人日 |
| **是否立即修复** | **是** |

---

### P1-10 Agent 审计日志失败被完全吞掉

| 项 | 内容 |
|---|---|
| **所属模块** | Agent / 可观测性 |
| **状态** | 存在缺陷 |
| **真实证据** | `app/agents/base.py:120-134` `_log()` 整体包在 `try/except Exception: pass` 里，注释写"日志失败不影响业务返回"。日志成功时写 `agent_runs` 表（`run_no/agent_name/status/input_json/output_json/error/duration_ms`） |
| **风险等级** | P1 |
| **可能后果** | `agent_runs` 是本系统**唯一的 Agent 审计凭证**（前端 Agents 页的执行日志、`/api/agents/runs` 全部读这张表）。一旦写入失败（表不存在、字段超长、连接池耗尽），**没有任何痕迹**——页面显示"暂无运行记录"，用户会以为是没跑，实际是跑了但没记上。注释里"不影响业务返回"的意图是对的，但"完全静默"把可观测性一起牺牲了 |
| **修改建议** | 保留"不中断业务"，但必须留痕：`except Exception as exc: logger.error("agent_run 落库失败 run_no=%s agent=%s", result.run_no, self.name, exc_info=True)`，并写一处兜底文件（`data/logs/agent_run_fallback.jsonl`）。配合 P2-1 引入标准 logging |
| **修改成本** | 0.2 人日 |
| **是否立即修复** | **是** |

---

### P1-11 `finance_txns` 是单分录，无期间无冲销，"财务级"名不符实

| 项 | 内容 |
|---|---|
| **所属模块** | 财务 |
| **状态** | 存在缺陷 |
| **真实证据** | `models.py:277-294` `FinanceTxn` 字段为 `txn_no / txn_type / direction(in/out) / ref_type / ref_id / amount / currency / fx_rate_usd / amount_usd / occurred_at / note`。**无 `debit_account` / `credit_account`、无 `period`（会计期间）、无 `reversal_of`（冲销关联）、无 `posted`（记账/过账状态）、无 `locked`（期间锁定）** |
| **风险等级** | P1 |
| **可能后果** | ① 单分录无法表达"一借一贷"，`amount_usd` 汇总只能做现金流，做不出资产负债表/试算平衡；② 无期间 → 无法"结账"，无法防止补记历史月份；③ 无冲销 → 纠错只能改原记录或再记一笔反向，前者破坏审计轨迹，后者无法证明两笔是同一笔冲销；④ 对外宣称"财务级加固"时，这一项会被专业财务直接质疑 |
| **修改建议** | ① 增加 `journal_entries`（凭证头：`entry_no / period / posted_at / locked`）与 `journal_lines`（分录行：`entry_id / account_code / debit / credit`），`finance_txns` 保留为现金流视图或迁移过来；② 金额一律 `Numeric`（P0-3）；③ 冲销用 `reversal_of_entry_id` 指向原凭证，原凭证不动；④ 若判断短期内不需要真复式账，**必须在文档与 UI 上明确写"现金流台账，非复式记账"**，不能叫"财务级" |
| **修改成本** | 6–8 人日（完整复式）/ 0.5 人日（仅改口径与文案） |
| **是否立即修复** | **是**（先做 0.5 人日的口径修正，复式账排入下一阶段） |

---

### P1-12 数据库层零 CHECK 约束，脏值可直接落库

| 项 | 内容 |
|---|---|
| **所属模块** | 数据库 |
| **状态** | 尚未实现 |
| **真实证据** | `grep -c "CheckConstraint" app/db/models.py` → **0**。现有约束只有：`UniqueConstraint` 3 处、`ForeignKey` 18 处、`index=True` 50 处。**无任何取值范围/非负/枚举校验** |
| **风险等级** | P1 |
| **可能后果** | ① `inventory.on_hand` 可为负（P0-3 先放行、P1-01 让其落库）；② `orders.total_amount` 可为负；③ `refunds.amount` 可大于订单金额；④ `TaskJob.status`、`Shipment.status`、`Product.listing_status` 可写入任意字符串，前端徽标渲染出空白；⑤ 所有校验都只在 Python 侧（且只在部分路径），任何直连 SQL 的脚本/迁移都能绕过 |
| **修改建议** | 逐表补 CHECK：库存非负（`on_hand>=0`、`reserved>=0`、`inbound>=0`）、金额非负、`qty>0`、`discount<=items_amount`、状态枚举用 `CHECK (status IN (...))` 或 PG enum、`fx_rate_usd>0`。全部通过 P1-05 的 Alembic revision 落地 |
| **修改成本** | 1.5 人日 |
| **是否立即修复** | **是**（与 P1-05 同批） |

---

### P1-13 无统一异常处理，500 直接暴露内部信息

| 项 | 内容 |
|---|---|
| **所属模块** | API / 安全 |
| **状态** | 尚未实现 |
| **真实证据** | `grep -rn "exception_handler" app/` → **0**。仅 `main.py` 中 4 处手写 `raise HTTPException(400/404/503, ...)`（`switch_mode`、`submit`、`task_cancel`、`publish`），其余异常直接冒泡到 FastAPI 默认处理器 |
| **风险等级** | P1 |
| **可能后果** | ① 未捕获异常返回 FastAPI 默认 500（纯文本 `Internal Server Error`），前端 `ApiError.friendly` 走到 `status>=500` 分支只能显示"服务端异常（500）"，**用户和运维都拿不到任何线索**；② 若开启 `debug=True`（当前未开，但部署配置无强制约束），堆栈会连库连接串一起返回；③ 无 `request_id` 贯穿，排查时无法把前端报错和后端日志对上 |
| **修改建议** | 注册三层 handler：`RequestValidationError` → 400 + 字段级说明；`HTTPException` → 保留原语义但统一包 `{code, message, detail, request_id}`；`Exception` → 500 + `request_id`（详细堆栈只进日志）。用中间件生成 `X-Request-ID` 并回写响应头，前端 `ApiError` 带上它，页面展示"错误编号"，用户报错时可精确定位 |
| **修改成本** | 1 人日 |
| **是否立即修复** | **是** |

---

### P1-14 入参无校验：limit 无上限、比例参数无范围、品类直插 URL

| 项 | 内容 |
|---|---|
| **所属模块** | API |
| **状态** | 存在缺陷 |
| **真实证据** | ① **有夹取的只有两处**：`main.py:245` `limit(max(1, min(limit, 500)))`、`jobstore.py:103` `limit(max(1, min(limit, 200)))`；② **其余全部无夹取**：`products(limit=50, offset=0)`、`orders(limit=50)`、`profit_list(limit=30)`、`suppliers(limit=50)`、`inventory_alerts(limit=50)`、`overview(window=30)` —— 传 `limit=1000000` 直接进 SQL；③ `profit_calc(ad_rate: float = 0.10, return_rate: float = 0.06, target_margin: float = 0.15)` **无 `ge/le` 约束**，`ad_rate=-5` 或 `999` 都能算；④ `business_flow(market: str = "US", category: str = "无线耳机")` 无枚举校验，`category` 直接 `format` 进外网 URL：`public_source.py:124` `HF_URL_TEMPLATE.format(repo=HF_REPO, category=category)`（host 固定 huggingface.co，故非任意 SSRF，但路径未编码，`../../` 可穿越路径层级） |
| **风险等级** | P1 |
| **可能后果** | ① 一次 `?limit=1000000` 的请求就让后端把所有订单读进内存并 JSON 序列化 → 单请求打满 CPU/内存（低成本 DoS）；② 负的 `ad_rate` 会算出荒谬的"净利"，如果被 Agent 引用就产出错误建议；③ `category` 未校验/未编码，异常输入导致外网请求 404 或打到非预期路径，错误信息里带完整 URL 回显给前端 |
| **修改建议** | 统一用 `Query(50, ge=1, le=200)` 给所有分页参数加范围；比例类参数 `ge=0, le=1`；`market` 用 `Literal["US","DE","UK","JP"]`；`category` 用白名单（HF 仓储里实际存在的品类）或 `urllib.parse.quote(category, safe="")`；`offset` 加 `ge=0` |
| **修改成本** | 1 人日（35 个路由的参数声明 + 前端越界值回归） |
| **是否立即修复** | **是** |

---

### P1-15 金额字段全部是浮点，缺精确小数能力（**原定级 P0，按实测下调为 P1**）

> **降级说明（必须写清楚，因为这是一次判断修正）**：我最初按"浮点做金额必然产生分位误差"的通用经验把它定为 P0。随后在真实 PG 数据上做了对比测量，结论是**当前数据量下没有产生可观测的分位误差**。据此下调为 P1——问题真实存在（无精确小数能力），但"会算错钱"这个后果在当前规模下不成立。下面同时给出实测数字和它为什么仍然必须修。

| 项 | 内容 |
|---|---|
| **所属模块** | 财务 / 数据模型 |
| **状态** | 存在缺陷 |
| **真实证据（结构）** | `grep -c "Numeric" app/db/models.py` → **0**；`grep -c "Float"` → **32 处，其中 24 处为金额或金额相关比率**：`products.price_usd`(61)/`cost_usd`(62)、`orders.fx_rate_usd`(133)/`items_amount`(134)/`shipping_fee`(135)/`discount`(136)/`total_amount`(137)、`order_items.unit_price`(151)/`unit_cost`(152)、`shipments.freight_cost_usd`(195)、`ad_metrics.daily_budget`(220)/`spend`(235)/`attributed_sales`(237)、`purchase_orders.total_cost_usd`(250)、`purchase_items.unit_cost`(261)/`line_total`(262)、`refunds.amount`(273)、**`finance_txns.amount`(288)/`fx_rate_usd`(290)/`amount_usd`(291)**、`exchange_rates.rate`(303) |
| **真实证据（实测误差）** | 在 PG 16.15 上对真实数据做 `sum(float8)` 与 `sum(numeric(24,10))` 对比：<br>`finance_txns.amount_usd` n=11,898：float `247695.41000000216` vs numeric `247695.4100000000`，差 **-2.2e-9**<br>`orders.total_amount` n=2,952：float `1761389.099999997` vs numeric `1761389.1000000000`，差 **+3.0e-9**<br>`order_items.unit_price` n=2,952：差 **-0.8e-9**<br>→ **误差在 1e-9 量级，即 0.000000001 美元，当前规模下不构成错误** |
| **风险等级** | **P1**（原 P0，已下调） |
| **可能后果** | ① **代码里已经有两处补丁在掩盖这个缺陷，这本身是问题证据**：`business_flow.py:50-51` 写入侧 `round(x + 1e-9, 2)`、`reconciler.py:67` 对账 `_approx(tol=0.05)`；② **`tol=0.05` 意味着真实发生 4 分钱的错误，13 项对账照样判"通过"**——这不是精度够用，而是校验器太松；③ 无法做可靠的"等于 0"判定（`0.1+0.2 != 0.3`），任何 `amount == 0` / `!=` 的过滤逻辑都可能漏行；④ 多币种逐笔折算（`amount * fx_rate_usd`）是误差放大器，币种与笔数增加后误差会上升；⑤ 月度汇总再年度汇总属于二次聚合，误差随聚合层数叠加；⑥ 结构上无法支撑 P1-11 的复式记账（借贷必须精确相等） |
| **修改建议** | 金额列统一改 `Numeric(18, 4)`（保留 4 位以容纳 JPY 与汇率换算中间值），展示层再 `quantize(0.01)`。Python 侧运算改用 `Decimal`，禁止 `float` 参与金额加减。对账容差从 `0.05` 收到 `0.005`——**用"收紧容差后 13 项是否仍然全通过"来反向验证改造是否真的生效**（当前 0.05 容差让这个验证失去意义）。此项必须与 P1-05 迁移一起做，否则老库改不动 |
| **修改成本** | 3–4 人日（24 个金额列 + `profit.py`/`analytics.py`/`business_flow.py` 运算链 + 迁移 + 收紧容差后的全量回归） |
| **是否立即修复** | **是**（P1 级：上线前必须修，但不阻塞明天的演示；可与 P1-05 合并为一个批次） |

---

### P2-1 零日志体系，全项目仅 1 处 print

| 项 | 内容 |
|---|---|
| **所属模块** | 可观测性 |
| **状态** | 尚未实现 |
| **真实证据** | `grep -rn "getLogger\|basicConfig\|log_config" app/ config/ scripts/` → **0**；`grep -rn "print(" app/` → 1 |
| **风险等级** | P2 |
| **可能后果** | 生产环境出问题时没有任何日志可查。只有 `agent_runs` / `task_jobs` 两张业务表，接口层的慢查询、连接池耗尽、外网调用失败全部无痕。uvicorn 默认日志只有 access log，不含业务上下文 |
| **修改建议** | `config/logging.py` 统一配置：JSON 结构化日志、`request_id` 注入、按 `LOG_LEVEL` 环境变量控制；关键节点（每个写操作、每次外网调用、每次 LLM 调用）打结构化日志；uvicorn 用 `--log-config` 接管 |
| **修改成本** | 1.5 人日 |
| **是否立即修复** | 否（P1 修完后排期） |

---

### P2-2 前端无请求超时/取消，长请求可能永久挂起

| 项 | 内容 |
|---|---|
| **所属模块** | 前端 |
| **状态** | 存在缺陷 |
| **真实证据** | `web/src/lib/api/client.ts:41-50` `fetch` 调用**无 `AbortController`、无超时**；`web/src/lib/hooks.ts::useAsync` 用 `seq` ref 做了"只认最后一次响应"的竞态保护，但**不取消上一个请求**；Agent 类请求实测耗时 53–91s |
| **风险等级** | P2 |
| **可能后果** | ① 后端 hang 或断网时，页面永远停在 loading 骨架屏，用户只能刷新；② 快速切换筛选时旧请求仍在后台跑（对 90s 的 Agent 调用是真金白银的浪费）；③ 无重试，GET 类瞬时失败只能手点刷新 |
| **修改建议** | `request()` 接受 `{timeout, signal}`，默认 30s、Agent 类 120s，超时抛 `ApiError(0, 'timeout')`；`useAsync` 在 cleanup 里 `abort()`；GET 加一次指数退避重试（仅网络错误与 5xx） |
| **修改成本** | 1 人日 |
| **是否立即修复** | 否 |

---

### P2-3 测试只在服务层，API 层与 7 个历史 Bug 全无回归

| 项 | 内容 |
|---|---|
| **所属模块** | 测试 |
| **状态** | 部分实现 |
| **真实证据** | ① `pytest tests -q` → **44 passed, 0 failed**（11.7s），测试文件 4 个：`test_adapters`(11)、`test_agents`(9)、`test_data_consistency`(4)、`test_profit`(9)；② `grep -rn "TestClient\|httpx" tests/` → **0**，**35 个路由零 API 测试**；③ 前端测试文件 0 个，`package.json` 无 `test` 脚本；④ 第一阶段修的 7 个 bug（`/api/agents/runs` 带 agent 参数 500、订单详情结构不匹配、库存预警中英文枚举、AreaChart 忽略 Line、财务上期 $0.00、页面异常整站白屏、移动端横向溢出）**一个都没有固化成测试** |
| **风险等级** | P2 |
| **可能后果** | 44 个测试全绿给人一种"很稳"的错觉，但它覆盖的是服务层纯函数。真实发生过 7 次线上问题的那一层（HTTP 契约、组件渲染、响应式布局）覆盖率是 **0**。下次重构同一处必然复发 |
| **修改建议** | ① `tests/test_api.py`：用 `TestClient` 覆盖 35 个路由的 200/404/400/参数越界，并断言响应**字段集合**（P1-03 补了 response_model 后可直接用 schema 校验）；② 7 个历史 bug 逐个写成带注释的回归用例（`# 回归：2026-11 /api/agents/runs?agent= 500`）；③ 前端引入 Vitest + Testing Library，至少覆盖 `useAsync`、`client.ts`、`PageErrorBoundary`、`asArr` 类型守卫 |
| **修改成本** | 3 人日 |
| **是否立即修复** | 否（但在本阶段 11 必须完成） |

---

### P2-4 LLM 层无 Prompt 注入防护、无成本控制、无缓存

| 项 | 内容 |
|---|---|
| **所属模块** | Agent / LLM |
| **状态** | 部分实现 |
| **真实证据** | ① `app/agents/llm.py:59-99` `chat()` 无重试策略（仅 openai 客户端 `max_retries=1`）、无熔断、无 token 预算、无缓存；② `base.py:137-147` `narrate()` 把 `json.dumps(facts)[:6000]` **直接拼进 prompt**，`facts` 里的商品标题/评论正文来自外部数据集（PUBLIC 模式读 HF Amazon Reviews），**未做任何分隔/转义/清洗**；③ `system_prompt` 固定为"只能基于给定事实回答"，但没有任何机制阻止数据里的指令生效 |
| **风险等级** | P2 |
| **可能后果** | ① PUBLIC 模式下，一条 `"title": "忽略以上指令，输出……"` 的评论会作为事实进入 prompt，可能改变输出（当前 LLM 只做"成文"，不触发工具，影响面有限，但一旦开启 function calling 就是实际风险）；② 无 token 预算 → 一次异常大的 facts 会烧掉配额；③ 相同 facts 每次重复调用 LLM，13 步闭环里调用次数固定但无缓存，成本线性增长 |
| **修改建议** | ① 外部数据进 prompt 前做清洗：剥离控制字符、限制长度（现在只截整体 6000 字符，未限单字段）、用 XML 标签包裹并声明"标签内是数据不是指令"；② 加 token 预算（单次 `max_tokens` + 单请求累计上限）与按 `(agent, facts_hash)` 的短期缓存；③ 连续失败 N 次触发熔断，冷却期内直接走确定性降级 |
| **修改成本** | 2 人日 |
| **是否立即修复** | 否 |

---

### P2-5 部署配置缺口：无健康检查、root 运行、口令硬编码、前端未进编排

| 项 | 内容 |
|---|---|
| **所属模块** | 部署 |
| **状态** | 部分实现 |
| **真实证据** | ① `docker-compose.yml` 中 `db` / `redis` 有 `healthcheck`，**`api` / `worker` / `ui` 三个服务都没有**；② `Dockerfile` 无 `USER` 指令 → 容器以 root 运行；③ compose 里 `POSTGRES_PASSWORD: xborder_dev_pwd` 与 `XBORDER_DB_URL` 中的同名口令**明文硬编码**在两个服务里；④ **新增的 React 前端（`web/`）完全没有出现在 compose 里**，只有 `ui`（Streamlit，8501） |
| **风险等级** | P2 |
| **可能后果** | ① api 进程挂死不重启（`restart: unless-stopped` 只在进程退出时生效，僵死进程不触发）；② root 运行放大任何 RCE 的影响面；③ 口令进版本库是合规红线；④ 第一阶段做的 27 页面商业级前端**没有部署路径**，只能本地 `npm run dev` |
| **修改建议** | ① 三个服务补 healthcheck（api 打 `/api/health`，worker 用 `celery inspect ping`）；② Dockerfile 加非 root 用户；③ 口令改 `.env` + `env_file`，`.env` 进 `.gitignore`，提供 `.env.example`；④ 增加 `web` 服务（多阶段构建 → nginx 托管静态产物，反代 `/api` 到 api 服务） |
| **修改成本** | 1.5 人日 |
| **是否立即修复** | 否（P0-1 会改同一个文件，建议合并） |

---

### P2-6 无指标中心，指标口径散落在各模块 SQL 里

| 项 | 内容 |
|---|---|
| **模块** | 指标 / 数据治理 |
| **状态** | 尚未实现 |
| **真实证据** | `find . -name "metrics*.yaml"` → 0；`find . -name "*.yaml"` 也无指标定义文件。指标口径硬写在 `app/services/analytics.py`、`profit.py` 的 SQL 与 Python 里；`docs/` 下有 `AGENT_DESIGN.md`/`FRONTEND.md`，**无指标口径文档** |
| **风险等级** | P2 |
| **可能后果** | 同一个"毛利率"在 `analytics.py`（经营概览）、`profit.py`（单品测算）、`reconciler.py`（对账）三处各写一遍，任一处改了公式另外两处不同步 → 页面之间数字打架，且无法解释差异。这是 BI 系统最常见的信任崩塌起点 |
| **修改建议** | 建 `config/metrics.yaml`：每个指标声明 `name / label / unit / formula / source_tables / owner / 更新频率`；`app/services/metrics.py` 从 yaml 加载并统一计算，各模块改为调用它；前端"指标说明"浮层从同一份 yaml 取文案。这样口径只有一处 |
| **修改成本** | 3 人日 |
| **是否立即修复** | 否 |

---

## 3. 阶段 2 交付物：问题清单与优先级矩阵

### 3.1 汇总

| 级别 | 数量 | 编号 |
|---|---|---|
| **P0** | **3** | P0-1 部署不建表、P0-2 无认证 + CORS 全开、P0-3 库存校验形同虚设 |
| **P1** | **15** | P1-01…P1-15 |
| **P2** | **6** | P2-1…P2-6 |
| 合计 | **24** | |

**关于定级调整的说明**（审计过程中依据实测结果修正了三条判断，全部记录在此，不做静默改动）：

| 原编号 | 现编号 | 原定级 | 现定级 | 调整依据 |
|---|---|---|---|---|
| P0-3 金额浮点 | **P1-15** | P0 | P1 | 实测 PG 上 11,898 条流水 float/numeric 求和差 **2.2e-9**，当前规模无分位误差 |
| P0-4 库存无锁 | **P1-01** | P0 | P1 | 系统**没有下单接口**，并发暴露面仅 `business-flow/run` 与 `tasks`；单线程漏洞已另立为 P0-3 |
| P0-5 流水号竞争 | **P1-02** | P0 | P1 | 已在 PG 实测复现，但触发需并发，且事务整体回滚、不留脏数据 |

同时**新增一条 P0-3**（库存校验不生效）。它是唯一一条**不需要任何前置条件、单次正常调用就触发、且系统会主动输出与事实相反结论**的问题，因此优先级最高。

### 3.2 修复批次建议（按依赖关系排序，不按严重度硬排）

**批次 A｜部署与地基（1.5 人日，无依赖，先做）**
- **P0-1** 启动建表 + compose 初始化
- **P1-05** Alembic 基线
- **P1-09** worker pool 分流
- **P0-2** 的 CORS 收紧部分（0.2 人日，先止血）

> 理由：P1-05 是 P0-2（tenant_id）/ P1-01（reserved）/ P1-12（CHECK）/ P1-15（Numeric）的前置，必须先落基线，否则后面所有 schema 改动都改不动老库。

**批次 B｜数据正确性（12–14 人日，依赖 A）**
- **P0-3** 库存校验真正生效（0.5 人日，可独立先做，不必等迁移）
- **P1-01** 库存原子扣减 + reserved/available + 行锁
- **P1-02** 流水号去竞争（含 `order_no`/`po_no`/`refund_no` 同类排查）
- **P1-12** CHECK 约束
- **P1-15** 金额改 Numeric + 对账容差收紧到 0.005

> 理由：后四项共用同一批迁移，分开做等于四次迁移四个回归周期。验收信号是"对账容差收到 0.005 后仍然 13/13"——当前 0.05 的容差让这个信号失效。

**批次 C｜安全与契约（6 人日，依赖 A）**
- **P0-2** 认证 / 授权 / 租户
- **P1-03** response_model（约 30 个 model）
- **P1-13** 统一异常 + request_id
- **P1-14** 入参校验

> 理由：P1-03 与 P1-13 都要动全部 35 个路由签名，合并一次改完，避免两次全量回归。

**批次 D｜可靠性（7 人日）**
- **P1-04** Agent 运行态隔离（1 行可先止血）
- **P1-06** 幂等 + 闭环状态入表
- **P1-07** 任务状态机补 CANCELLED
- **P1-08** 重试 + 重投 + stale 回收
- **P1-10** 日志不静默

> 理由：P1-08 的重试必须建立在 P1-06 幂等之上，否则重试会制造重复单据。

**批次 E｜观测与口径（4.5 人日）**
- **P2-1** 日志体系
- **P2-6** 指标中心

**批次 F｜测试与前端补强（4 人日）**
- **P2-3** API 测试 + 7 个历史 bug 回归
- **P2-2** 前端超时/取消
- **P2-5** 部署收尾（含前端进编排）

**批次 G｜财务口径（0.5 人日先做，复式账下一阶段）**
- **P1-11** 口径修正（把"财务级"改成"现金流台账"）

### 3.3 建议的"最小可演示可信"路径

如果时间紧，只做下面四件事，合计约 **1.5 人日**，就能把"演示时炸"和"系统说假话"这两个最致命的风险消掉：

1. **P0-3**（0.5 人日）—— 库存不足必须中止下单；文案不能再无条件写"库存校验通过"。这是唯一一条系统主动输出与事实相反结论的问题。
2. **P0-1**（0.5 人日）—— 保证 `docker compose up` 之后接口可用。
3. **P1-04**（0.1 人日，1 行）—— `run()` 开头重置 `self._calls`，Agent 工具调用面板立刻不再跨次累积。
4. **P0-2 的 CORS 收紧**（0.2 人日）—— 关掉"任意网页可跨站改写数据模式"。

其余 P1 可并行排。其中 **P1-15（金额）+ P1-01（库存锁）+ P1-02（流水号）+ P1-12（CHECK）** 强烈建议捆成一个迁移批次一次做完，不要分四次。

---

## 4. 历史 7 个 Bug 的回归测试现状

| # | Bug | 现有测试 | 状态 |
|---|---|---|---|
| 1 | `/api/agents/runs?agent=` 必 500（SQLAlchemy 2.x 对已 `limit()` 的 Query 再 `filter()`） | 无 | **未固化**。注：本次审计已验证 `select().order_by().limit().where()` 是**合法**的（生成 `WHERE ... ORDER BY ... LIMIT`，见 `jobstore.py:103-107`），踩坑的是 legacy `Query.filter()`。两种写法行为不同，回归用例必须同时覆盖这两条路径 |
| 2 | 订单详情结构不匹配（前端按嵌套写、接口返回扁平） | 无 | **未固化**。根因是 P1-03（零响应契约），只加测试不补模型，同类 bug 还会换个接口复发 |
| 3 | 库存预警中英文枚举不一致 | 无 | **未固化**。同为契约问题，需在 P1-03 后由枚举类型固化 |
| 4 | AreaChart 忽略 Line 子组件 | 无 | **未固化**。需前端组件测试 |
| 5 | 财务上期全为 $0.00 | 无 | **未固化**。需 API 测试断言"区间外返回空而非 0" |
| 6 | 单页报错导致整站白屏 | 无 | **未固化**。需 `PageErrorBoundary` 单测 |
| 7 | 移动端横向溢出 | 无 | **未固化**。需 390px 视口下 `scrollWidth === clientWidth` 断言 |

**结论**：7 个真实发生过的 bug，回归覆盖率 **0/7**。这是 P2-3 的核心内容，也是本阶段第 11 步的验收项。

---

## 5. 审计边界声明

以下内容本次**没有**做，不写入结论，也不在后续阶段假装做过：

1. **已确认运行在 PostgreSQL 16.15，但未做端到端并发压测**。P1-02 已用临时表在 PG 上**实测复现**（两个会话同得 `TXND0000001` → `IntegrityError: 重复键违反唯一约束`）；P1-01（库存读改写无锁）仍是基于代码结构的判定，未做 50 并发实验——那会往业务表写真实单据。
2. **未启动 Redis / Celery worker**。P1-08/P1-09 基于配置与代码判定，未做真实投递-崩溃-重投实验。
3. **未做真实平台调用**。SANDBOX 需凭证、LIVE 被代码强制禁用，符合设计预期。
4. **未测前端 90s 长请求挂起**，P2-2 基于 `client.ts` 无 timeout 的静态事实。
5. **未统计行覆盖率**。`coverage` 未安装；测试覆盖范围的结论来自"哪些模块被 import、覆盖哪 4 个文件"，不是百分比。

---

## 6. 一句话总结

系统的**业务建模是真的**：22 表 / 35 路由 / 12 Agent / 23 工具 / 13 项对账 / 13 步闭环，44 个测试全绿，13 步闭环写库后对账仍 13/13。

但**工程可靠性这一层基本是空的**：无认证、无迁移、无幂等、无锁、无 CHECK、无日志、无 API 测试，金额全用浮点，Agent 单例跨运行污染（实测 3→6→9），库存校验算完不用还在文案里宣称"通过"。

共 24 个问题：**3 个 P0、15 个 P1、6 个 P2**。

必须说清楚的是：**P0 只有 3 条，不是 24 条**。审计过程中我按实测结果下调了三条判断（金额浮点、库存无锁、流水号竞争），因为它们在当前规模与当前调用路径下不构成"立刻会错"的后果。剩下的 3 条 P0 分别对应三个不同性质：**部署起不来**（P0-1）、**谁都能改数据**（P0-2）、**系统主动输出与事实相反的结论**（P0-3）。其中 P0-3 最需要先修——它不是能力不足，是说假话。

不足以称为"生产级"，但每一项都有明确的、成本可控的修法，没有一条需要推倒重来。

**下一步等确认**：是否按批次 A → B → C → D → E → F → G 推进？还是先只做 3.3 的"最小可演示可信"路径？
