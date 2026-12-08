# C0 v2 架构重新审核与 C1 放行判定报告

> 执行日期：2026-11-29
> 审核对象：`docs/PHASE2_BATCH_C0_ARCHITECTURE.md`（v2，1120 行，含 §15 修订）、`docs/PHASE2_BATCH_C0_REVIEW.md`（v1 审核，312 行）、当前项目实际代码、真实 PostgreSQL 16.15 `127.0.0.1:5433/xborder`。
> 任务性质：C1 的唯一放行审核关卡。**只审核与判定，不启动 C1、不写认证代码、不执行迁移、不改业务数据。**
> 验证纪律：不修改业务代码；不执行 DDL；不删 Docker volume；不重建/清空业务库；不执行 LIVE；不用 Mock 冒充 PG；不用 grep 命中代替行为验证；不把 NOT VERIFIED 写成 PASS；不降低断言。

---

## 1. 审核结论摘要

C0 v2 的 §15 对四项 FAIL 都写下了**方向正确的修正方案**，但 v2 文档自己的 §15.6 明确写着：

> "所有 F-01/F-03/F-04 的新设计都未在真实 PG 上跑过并发/RLS 实验；按审核报告 §8，C1 需在这些方案重新审核通过后才可启动。"

本次审核在真实环境中逐项验证后确认：**四项修正方案全部停留在设计文档，业务代码与数据库均未发生任何对应变更**。这不是"设计有缺陷"，而是"设计尚未落地，无法验证其可落地性"。按任务书"关键安全机制不能仅凭文档描述判定通过"，四项均不能判 PASS。

| 阻断项 | 状态 | 一句话证据 |
|---|---|---|
| F-01 Refresh 并发 | **NOT VERIFIED**（阻塞：代码不存在） | `sessions` / `session_token_history` 表不存在，`family_id`、条件 UPDATE、并发测试文件 0 命中；无法执行并发实验 |
| F-02 JWT 安全 | **NOT VERIFIED**（阻塞：代码不存在） | `app/auth/` 不存在，`jwt.encode/decode`、`jwt_secret`、`algorithms=` 全 0 命中；无法执行负向测试 |
| F-03 RLS 权限边界 | **FAIL** | 真实 SQL：应用账号仍是 `postgres`，`rolsuper=true / rolbypassrls=true` / 库 owner；三个分离角色 0 个存在；启动断言代码 0 命中 |
| F-04 Tool 绕过 | **FAIL** | 重跑任务书指定案例：`get_business_overview(window=1)` **仍成功返回 15 键**；23 工具中 16 个可无凭证直调；`ToolSpec` 仍无 `required_permission` |

**数据库版本**：PostgreSQL 16.15；Alembic `0004_domain_check_constraints`（未变）；public 28 表；RLS 启用表 0、policy 0；认证相关表 0。

**最终判定见 §11：REJECTED：不允许启动 C1。**

---

## 2. F-01 Refresh Token 并发刷新 —— NOT VERIFIED（阻塞）

对应 v2 章节：§15.1；原问题：v1 审核 F-01 / A1。

### 2.1 验证要求 vs 实际情况

| 任务书验证点 | 验证方式 | 结果 |
|---|---|---|
| 1. 使用原子条件更新，避免 read-then-write | 代码检索 `UPDATE sessions ... WHERE refresh_hash=`、`rowcount`、`FOR UPDATE` | **0 命中**。v2 §15.1 只有 SQL 伪代码写在文档里，无实现 |
| 2. 并发双请求最多一个成功 | `tests/test_refresh_concurrency.py` | **文件不存在**，无法执行 |
| 3. 重复刷新触发令牌族重放检测 | `session_token_history` 表、`family_id` | 表和字段均不存在 |
| 4. 已撤销令牌不能刷新 | `sessions.revoked` | 表不存在 |
| 5. 令牌族撤销覆盖后续令牌 | `/api/auth/revoke-family` | 路由不存在 |
| 6. 多设备会话隔离 | `sessions` 表 | 不存在 |
| 7. 并发实验用真实 PostgreSQL | 需要 1–6 的前提 | **阻塞：无代码、无表，无法构造实验** |

### 2.2 真实数据库取证

```
public 表数: 28
认证相关表: 无 —— users/sessions/session_token_history 等全部未创建
```

### 2.3 判定说明

按验证纪律第 9 条"不允许将 NOT VERIFIED 写成 PASS"、第 10 条"不允许为通过审核降低断言"，以及任务书第六节"任何一项阻断问题没有真实验证，最终结论必须是 C1 不允许启动"——F-01 判 **NOT VERIFIED**，且因它是四项阻断问题之一，直接导致 REJECTED。

> 注意：这里不是判 FAIL（没有证据证明方案错误），而是 NOT VERIFIED（没有实现可验证）。两者都不满足放行条件。

---

## 3. F-02 JWT 安全边界 —— NOT VERIFIED（阻塞）

对应 v2 章节：§15.2；原问题：v1 审核 F-02 / A2。

### 3.1 验证要求 vs 实际情况

| 任务书验证点 | 验证方式 | 结果 |
|---|---|---|
| 1. 算法白名单 | 检索 `algorithms=["HS256"]` | **0 命中**（仅 v2 文档代码片段） |
| 2. 校验 iss | 检索 `issuer=` / `iss` claim | **0 命中** |
| 3. 校验 aud | 检索 `audience=` / `aud` claim | **0 命中** |
| 4. 校验 exp | 检索 decode options require | **0 命中** |
| 5. 错误算法/签名/issuer/audience 拒绝 | 负向测试用例 | `tests/test_auth.py` **不存在**，无法执行 |
| 6. 生产缺密钥拒绝启动 | 检索 `XBORDER_JWT_SECRET` / `Settings.jwt_secret` | **0 命中** |
| 7. 无硬编码生产密钥/静默默认 | 检索代码 | 无实现，无法验证 |
| 8. 开发/生产密钥策略区分 | 检索 `is_production` 与密钥关系 | `settings.py` 有 `is_production`（CORS 用），但与 JWT 无关 |

补充取证：`app/auth/` 目录不存在；`app/api/main.py` 无 `/api/auth/*` 路由；`requirements.txt` 无 `PyJWT` 声明（虽然环境预装了 `jwt` 包，但没有代码使用它）。

### 3.2 判定说明

无代码即无法执行任何负向测试，F-02 判 **NOT VERIFIED**。这是四项阻断问题之一，直接导致 REJECTED。

---

## 4. F-03 PostgreSQL RLS 权限边界 —— FAIL

对应 v2 章节：§15.3；原问题：v1 审核 F-03 / A3。这是本次审核**唯一能用真实行为直接验证**的数据库级阻断项。

### 4.1 真实 PostgreSQL SQL 查询及结果

```sql
-- 查询 1：当前应用连接账号
select current_user, usesuper from pg_user where usename=current_user;
-- 结果: ('postgres', True)

-- 查询 2：角色属性
select rolname, rolsuper, rolbypassrls, rolcreatedb, rolcreaterole
  from pg_roles where rolname=current_user;
-- 结果: ('postgres', True, True, True, True)

-- 查询 3：库 owner
select datname, pg_get_userbyid(datdba) from pg_database where datname=current_database();
-- 结果: ('xborder', 'postgres')

-- 查询 4：v2 设计的三账号是否创建
select rolname, rolsuper, rolbypassrls from pg_roles
 where rolname in ('xborder_app','xborder_migrate','xborder_admin');
-- 结果: 无（三个角色都不存在）

-- 查询 5：RLS 实际状态
select count(*) from pg_class c join pg_namespace n on n.oid=c.relnamespace
 where n.nspname='public' and c.relrowsecurity;   -- 结果: 0
select count(*) from pg_policies where schemaname='public';  -- 结果: 0
```

### 4.2 逐条验证结果

| 任务书验证点 | 验证方式 | 结果 |
|---|---|---|
| 1. 应用账号不是 superuser | 查询 2 | **FAIL**：`rolsuper=true` |
| 2. 应用账号没有 BYPASSRLS | 查询 2 | **FAIL**：`rolbypassrls=true` |
| 3. 不是业务表 owner，或正确 FORCE RLS | 查询 3 + 5 | **FAIL**：是库 owner 且 0 表启用 RLS |
| 4. 迁移/运行/只读审计三账号分离 | 查询 4 | **FAIL**：三账号均不存在 |
| 5. 启动时执行真实权限断言 | 代码检索 `rolsuper/rolbypassrls/xborder_app` on `app/` `config/` `migrations/` | **FAIL**：0 命中 |
| 6. 断言失败拒绝启动 | 同上 | **FAIL**：无断言代码，无从拒绝 |
| 7. 不允许 postgres 超级用户连接业务请求 | 查询 1 + 代码检索 | **FAIL**：当前 DSN 默认即 `postgres@...`（`settings.py:29`），无任何拦截 |

### 4.3 判定说明

F-03 是**明确 FAIL**，不只是未验证：真实环境状态与 v2 设计目标（非特权运行账号）**直接相反**，且没有启动断言防止误用。即使把 v2 的 RLS policy 建起来，用当前 postgres 账号连接时全部失效（超级用户与 BYPASSRLS 不受 RLS 约束）。这是放行 C1 的绝对阻断项。

---

## 5. F-04 Tool 权限绕过 —— FAIL

对应 v2 章节：§15.4；原问题：v1 审核 F-04 / A6。

### 5.1 任务书指定原始案例重跑

```python
from app.agents.tools import get_business_overview
r = get_business_overview(window=1)
```

**实际输出：**

```
直接调用 get_business_overview(window=1) 结果: 成功, 返回 15 个键
样例键: ['window_days', 'period', 'revenue_usd', 'net_profit_usd', 'net_margin_pct']
>>> 未抛 PermissionError，绕过成功 → F-04 仍 FAIL
```

### 5.2 23 个工具全量直调结果

```
可无凭证直接调用的工具数: 16
被拒绝数: 7
可直调清单: get_business_overview, get_pnl, get_market_breakdown, get_daily_sales,
  search_products, list_suppliers, get_order_stats, get_inventory_alerts,
  get_product_performance, get_ad_performance, get_supplier_scorecard,
  get_competitors, get_reviews, get_shipments, get_orders, get_order_anomalies
被拒样例: get_product_detail / get_listing_checklist / compute_unit_economics /
  suggest_price —— 均为 TypeError(missing required positional argument)，不是权限拒绝
```

**纪律说明**：7 个"被拒"是缺参数的 `TypeError`，**不是**权限检查拒绝。按"不允许降低断言""不允许把 NOT VERIFIED 写成 PASS"，不能把这 7 个算作"权限保护生效"。给足参数后可直调（v1 审核已验证 `get_pnl()` 带默认参数可直接调用返回数据）。

### 5.3 ToolSpec 结构

```
ToolSpec 字段: ['name', 'description', 'func', 'params']
有 required_permission: False
```

### 5.4 逐条验证结果

| 任务书验证点 | 验证方式 | 结果 |
|---|---|---|
| 1. 23 工具不能 import 绕过 | 原始案例 + 全量直调 | **FAIL**：16 个无凭证直调成功 |
| 2. 不能仅在 registry 层检查 | `ToolSpec` 结构 + 装饰器返回值 | **FAIL**：`tools.py:77-81` 装饰器仍返回原函数 |
| 3. 不能直调原始函数执行敏感操作 | 全量直调 | **FAIL**：原始函数即模块级公开函数 |
| 4. 统一安全执行边界 | `tests/test_tool_proxy.py` | **FAIL**：文件不存在，无代理化实现 |
| 5. 每次敏感执行重新验证身份权限 | 代码检索 `required_permission`/`AuthContext` | **FAIL**：0 命中 |
| 6. 未认证/权限不足/伪造上下文必须失败 | 直调实验 | **FAIL**：未认证调用成功 |
| 7. 工具异常不能跳过权限检查 | 代码检索 | **FAIL**：无权限检查，无从谈跳过 |

### 5.5 判定说明

F-04 判 **FAIL**，是唯一一项在 v2 后**行为可直接验证且明确未修复**的阻断项。任务书第三节明确："如果直接调用仍能成功执行受保护操作，则 F-04 继续判定 FAIL。"本次原始案例仍成功，故维持 FAIL。

---

## 6. 原有 CONDITIONAL 项逐项复核

| 项 | 原始问题 | v2 修正方案（章节） | 实际验证方式 | 验证结果 | 影响 C1 |
|---|---|---|---|---|---|
| F-05 弱关联/字符串编号 | `finance_txns.ref_id`、`agent_runs.task_no`、库存/运单 ref_no 非 FK，跨租户引用无约束 | §15.5：`ref_tenant_id`/`task_tenant_id`、复合唯一约束、`ON DELETE RESTRICT` | 检索 `models.py`+`migrations/`；检查是否已有 `tenant_id` 列 | **NOT VERIFIED**：0 命中；字段未加、约束未建。此项属 C2 多租户范围 | 不影响 C1（C1 不加业务表 tenant_id），但须在 C2 前解决 |
| F-06 Celery 身份复核/重试/定时 | 快照身份不复核；`retry`/`beat` 上下文未设计 | §15.5：worker 复核 `users.status`/`session.revoked`、`task_audit_log`、定时任务 system 身份 | 检索 `app/queue/` 中 `auth_json`/`task_audit_log`/身份复核 | **NOT VERIFIED**：0 命中；`task_jobs` 无身份字段 | 不影响 C1（C1 不改造 Celery），但 `task:seed` 清库风险在认证后仍存在，须在 C4 前解决 |
| F-07 12 处 `session_scope` 直连 | 绕开统一事务，`SET LOCAL` 租户上下文失效 | §15.3 第 4 点分类：运维路径用 migrate 账号；API 路径 `dispatcher.py:137` 走 tenant_scope 或声明不含租户数据 | 读 `dispatcher.py:131-152` + 检索 `tenant_scope` | **部分 NOT VERIFIED**：`dispatcher.py:137` 现状仍是 `get_engine().connect()` 直读 kombu 元数据（不含业务表）；`tenant_scope` 0 命中。当前该路径不返回租户数据，风险可控，但分类未落地 | 不影响 C1；须在 C2 RLS 启用前完成分类 |
| F-08 并发 Agent 身份串台 | ContextVar 生命周期/线程池传播缺测试 | §15.4 第 4 点：`tests/test_agent_context_isolation.py` | 检查测试文件 | **NOT VERIFIED**：文件不存在 | 不影响 C1；C4 前必须补 |
| F-09 Argon2id 依赖 | 环境缺 argon2，requirements 未声明 | §15.5：`argon2-cffi>=1.3`、`PyJWT>=2.8` 入 requirements | `grep -i argon2 requirements.txt` + `find_spec('argon2')` | **NOT VERIFIED（已确认阻塞）**：requirements 无声明；环境 `argon2` 缺失、`bcrypt/passlib/cryptography/jwt` 已装 | **直接影响 C1**：C1 要写密码哈希，须先安装 argon2 或明确用 bcrypt 并记录理由 |
| F-10 管理员跨租户独立审计 | 仅 GUC 分支，无独立通道/审计 | §15.3 第 5 点：`xborder_admin` 角色 + `admin_audit_log` | 检索 `platform_scope`/`admin_audit_log` | **NOT VERIFIED**：0 命中 | 不影响 C1；C2/C3 前解决 |

CONDITIONAL 项统计：共 **6 项**，其中 1 项（F-09）直接影响 C1 前置，5 项不影响 C1 但须在后续批次前解决；**6 项全部无实现代码，均标 NOT VERIFIED**，没有一项可以凭文档判 PASS。

---

## 7. 真实 PostgreSQL 实验记录汇总

| # | 实验 | 命令 | 结果 |
|---|---|---|---|
| 1 | 应用账号权限 | `select current_user, usesuper from pg_user ...` | `('postgres', True)` |
| 2 | superuser/BYPASSRLS 属性 | `select rolname,rolsuper,rolbypassrls,... from pg_roles ...` | `('postgres', True, True, True, True)` |
| 3 | 库 owner | `select datname, pg_get_userbyid(datdba) ...` | `('xborder', 'postgres')` |
| 4 | 三账号分离 | `select ... where rolname in (...)` | 无行 |
| 5 | RLS 启用/policy | `pg_class.relrowsecurity` / `pg_policies` count | 0 / 0 |
| 6 | 认证表存在性 | `pg_tables where schemaname='public'` 过滤认证表名 | 无 |
| 7 | 版本 | `select version()` | PostgreSQL 16.15 |
| 8 | Alembic 版本 | `alembic current` | `0004_domain_check_constraints (head)` |

所有实验均为**只读 SELECT**，未执行任何 DDL/DML，未修改业务数据。

---

## 8. 并发测试结果（F-01）

**未执行 —— 阻塞。** 阻塞原因：

1. `sessions` / `session_token_history` 表在数据库中不存在；
2. `family_id`、Refresh 条件更新、轮换逻辑在代码中不存在；
3. `tests/test_refresh_concurrency.py` 文件不存在。

按验证纪律第 10 条"如果当前环境缺少必要条件，明确记录阻塞原因，不得伪造实验结果"，本报告**不提供任何并发测试数据**，也不以 SQLite 或 Mock 结果代替。结论：F-01 NOT VERIFIED。

---

## 9. JWT 负向测试结果（F-02）

**未执行 —— 阻塞。** 阻塞原因：`app/auth/` 不存在、`jwt.encode/decode` 调用 0 命中、`Settings.jwt_secret` 0 命中、`tests/test_auth.py` 不存在。无被测对象，无法执行"错误算法/错误签名/错误 issuer/错误 audience/生产缺密钥"等负向测试。结论：F-02 NOT VERIFIED。

---

## 10. Tool 直接调用绕过测试结果（F-04）

执行结果见 §5，摘要：

- 任务书原始案例 `get_business_overview(window=1)` → **成功返回 15 键，绕过成功**；
- 23 工具中 16 个可无凭证直调；
- `ToolSpec` 无 `required_permission` 字段；
- v2 §15.4 的"代理化注册表"设计未实现（`tests/test_tool_proxy.py` 不存在）。

结论：F-04 **FAIL**。

---

## 11. 代码位置与架构章节对应表

| 问题 | v2 架构章节 | 期望代码位置 | 实际状态 |
|---|---|---|---|
| F-01 | §15.1 | `app/auth/sessions.py`、`tests/test_refresh_concurrency.py`、`migrations` 的 sessions 表 | 全部不存在 |
| F-02 | §15.2 | `app/auth/jwt.py`、`config/settings.py:jwt_secret`、`tests/test_auth.py` | 全部不存在 |
| F-03 | §15.3 | `app/db/session.py` 启动断言、`0004a_app_role` 迁移、三角色 | 全部不存在；真实账号仍 postgres 超级用户 |
| F-04 | §15.4 | `app/agents/tools.py` 代理化、`tests/test_tool_proxy.py` | 未改；`tools.py:77-81` 仍返回原函数 |
| F-05 | §15.5 | `app/db/models.py` 新字段、迁移约束 | 不存在 |
| F-06 | §15.5 | `app/queue/tasks.py`、`task_audit_log` | 不存在 |
| F-07 | §15.3 第 4 点 | `app/queue/dispatcher.py:137` | 现状未改（直读 kombu 元数据） |
| F-08 | §15.4 第 4 点 | `tests/test_agent_context_isolation.py` | 不存在 |
| F-09 | §15.5 | `requirements.txt` | 无 argon2/PyJWT 声明 |
| F-10 | §15.3 第 5 点 | `platform_scope()`、`admin_audit_log` | 不存在 |

---

## 12. 未验证事项

1. F-01 全部并发刷新行为（无代码/无表，阻塞）。
2. F-02 全部 JWT 签发与负向校验行为（无代码，阻塞）。
3. F-03 启动断言的"失败即拒绝启动"行为（无代码，无法执行）。
4. v2 设计的 RLS policy 在 PG 16.15 上对 `xborder_app` 是否真的 fail-closed（角色和 policy 均未创建，无法实验）。
5. F-04 代理化后是否能真正阻断直调（代理未实现）。
6. F-05/F-06/F-08/F-10 的全部 CONDITIONAL 修正（均无实现）。
7. F-09 argon2 在目标部署环境的 wheel 可用性（未安装，未验证安装）。

---

## 13. 剩余风险

1. **当前系统对能连到 8000 端口的任何人完全开放**：38 唯一路径、0 个 `Depends` 鉴权（v1 审核已取证，本次未变化）。
2. **`seed_data` 任务可清库**：任何人可 `POST /api/tasks` 提交 `reset=True`，无需身份。
3. **RLS 即使建好也无效**：除非先建非特权运行账号并改 DSN，当前 postgres 超级用户会绕过一切 policy。
4. **工具层零权限校验**：敏感操作一旦加入工具注册表，任何调用者可直调。
5. **v2 设计的可落地性未获任何实证**：四项修正都是纸面方案，可能存在未预见的 PG 行为（如 `set_config` 与连接池的交互、条件 UPDATE 在 READ COMMITTED 下的语义），需实施时真实验证。
6. **审核与实施分离**：本次审核不修改代码，不降低断言；任何"先放行 C1 再补安全"的做法都会把已知缺陷写进生产代码。

---

## 14. 最终判定

| 项目 | 结论 |
|---|---|
| F-01 Refresh 并发 | **NOT VERIFIED**（阻塞：无代码/无表/无测试，无法执行并发实验） |
| F-02 JWT 安全 | **NOT VERIFIED**（阻塞：无代码/无测试，无法执行负向测试） |
| F-03 RLS 权限边界 | **FAIL**（真实 SQL：postgres 仍 superuser+bypassrls+owner；三账号不存在；断言代码 0 命中） |
| F-04 Tool 绕过 | **FAIL**（原始案例仍成功返回 15 键；16 工具可无凭证直调） |
| CONDITIONAL 项数量及处理 | 6 项（F-05～F-10），全部 NOT VERIFIED；F-09（argon2 依赖）直接影响 C1 前置，其余 5 项不影响 C1 但须在 C2–C4 前解决 |
| NOT VERIFIED 项数量 | **8 项**（F-01、F-02、F-05、F-06、F-07、F-08、F-09、F-10；其中 F-01/F-02 为阻断项） |
| 数据库版本 | PostgreSQL 16.15；Alembic `0004_domain_check_constraints (head)`，未变 |
| 是否修改业务代码 | **否**（仅新增本报告；`app/` `config/` `scripts/` `web/` `migrations/` 未改） |
| 是否执行迁移 | **否**（无 DDL；public 28 表、0 policy、0 认证表，与审核前一致） |
| 是否修改业务数据 | **否**（全部为只读 SELECT 与只读 Python 查询） |

### 放行条件核对（任务书第六节）

- F-01 PASS？否（NOT VERIFIED）
- F-02 PASS？否（NOT VERIFIED）
- F-03 PASS？否（FAIL）
- F-04 PASS？否（FAIL）
- 无影响 C1 安全边界的未解决架构级 FAIL？否（F-03/F-04 均为架构级 FAIL）
- CONDITIONAL 项已说明是否影响 C1 及前置条件？是（§6）
- 关键安全机制非仅凭文档判定？是（本次全部以真实 SQL / 行为实验 / 文件存在性取证，文档描述不作为 PASS 依据）

### 最终结论

## REJECTED：不允许启动 C1

理由：四项阻断问题中 F-03、F-04 为明确 FAIL（真实行为证据），F-01、F-02 为 NOT VERIFIED（代码不存在，无法真实验证）。按任务书"任何一项阻断问题没有真实验证，最终结论必须是 C1 不允许启动"，判定 REJECTED。

**本任务到此为止**：不启动 C1、不写认证业务代码、不执行迁移。待四项阻断问题在真实 PG 上完成实现与验证后，重新提交放行审核。

---

*本报告所有"结果"均来自本次真实命令输出；未执行的项目明确标注阻塞原因，未伪造数据、未降低断言。*
