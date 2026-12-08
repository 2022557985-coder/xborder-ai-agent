# C0.3 阶段 A 报告：数据库与 Tool 安全边界

日期：2026-11-29
范围：C0.3 阶段 A（数据库角色分离 / RLS 隔离实验 / Tool 统一安全执行边界）
结论：**阶段 A 闸门 PASS**，允许进入阶段 B（JWT / Refresh Token / Argon2id）。
说明：本报告不等于 C1 放行；C1 仍需独立审核。

---

## 1. 阶段目标与判定口径

| 目标 | 对应阻断项 | 本阶段结论 |
|---|---|---|
| 应用运行账号不是 superuser、无 BYPASSRLS、不拥有业务表 | F-03 | 已修复并真实验证 |
| 启动期权限断言，不符合即拒绝启动 | F-03 | 已实现并真实验证 |
| 隔离库中真实 RLS fail-closed 与租户隔离 | F-03 | 已验证（8/8 PASS） |
| 业务表真实 RLS 生效 | F-03 | **未实施**：23 张业务表没有 `tenant_id`，属于 C1 多租户迁移范围 |
| 23 个工具纳入统一安全执行边界 | F-04 | 已实现并真实验证 |
| 直接 `import get_business_overview` 不能再执行 | F-04 | 已修复并真实验证 |

判定原则：不把"角色创建了"等同于"RLS 有效"，不把"registry 有权限字段"等同于"工具无法绕过"。

---

## 2. 实施前保护证据

### 2.1 数据库所有权基线（实施前）

真实 SQL 查询结果：

```text
库: ('xborder', 'postgres')
业务表 owner 分布: [('postgres', 28)]
public schema owner: ('public', 'pg_database_owner')
序列 owner 分布: [('postgres', 27)]
现有角色: postgres(superuser=true, bypassrls=true), rag_user(superuser=true)
current_user: postgres
```

### 2.2 逻辑备份

```bash
"/c/Program Files/PostgreSQL/16/bin/pg_dump.exe" -h 127.0.0.1 -p 5433 -U postgres -d xborder -Fc \
  -f data/_c03_backup/xborder_pre_c03.dump
```

结果：退出码 0，文件 682K。

### 2.3 数据基线（实施前）

`data/_c03_backup/pre_c03_baseline.json`：

```text
products=500 orders=2952 order_items=2952 inventory=40 inventory_moves=3155
finance_txns=11898 refunds=161 customers=2000 suppliers=50
orders.sum(total_amount)=1761389.1000
finance_txns.sum(amount_usd)=247695.4100
inventory.sum(on_hand)=1970
13 项对账: 13/13 PASS
```

---

## 3. 数据库角色与权限

### 3.1 三个新角色（真实 pg_roles 结果）

脚本：`scripts/c03_grant_runtime_privileges.py`
结果文件：`data/_c03_backup/runtime_grants.json`

```text
xborder_app:      superuser=False bypassrls=False createdb=False createrole=False
xborder_migrate:  superuser=False bypassrls=False createdb=False createrole=False
xborder_admin:    superuser=False bypassrls=False createdb=False createrole=False
owner 分布: [['postgres', 55]]  # 28 表 + 27 序列，未变更
```

### 3.2 授权范围

| 角色 | 授予 | 明确未授予 |
|---|---|---|
| `xborder_app` | CONNECT、USAGE(public)、全部表 SELECT/INSERT/UPDATE/DELETE、序列 USAGE/SELECT | DDL、CREATE、BYPASSRLS、SUPERUSER、迁移角色成员身份 |
| `xborder_migrate` | CONNECT、USAGE + CREATE(public)、DML、序列 USAGE/SELECT | SUPERUSER、BYPASSRLS；存量表 owner 未变更 |
| `xborder_admin` | CONNECT、USAGE、SELECT only | 任何 DML / DDL |

未撤销任何现有账号权限，未修改任何业务表 owner，未删除业务数据。

### 3.3 真实权限行为验证

```text
xborder_app  select count(*) from orders -> 2952
xborder_app  create table c03_probe ...   -> InsufficientPrivilege
xborder_migrate create table c03_probe ... -> 成功（随后已 drop）
xborder_admin select count(*) from orders -> 2952
xborder_admin nextval('products_id_seq') -> InsufficientPrivilege
```

### 3.4 连接配置拆分

- `config/settings.py`
  - `db_url`：Alembic / 维护连接，仍是 `postgres@.../xborder`；
  - `app_db_url`：**业务请求连接**，默认 `xborder_app@.../xborder`，可由 `XBORDER_APP_DB_URL` 覆盖；SQLite 回退时两者相同。
- `app/db/session.py`
  - `get_engine()` → `app_db_url`；
  - 新增 `get_maintenance_engine()` → `db_url`，只供 bootstrap / `--reset` / DDL 使用；
  - `init_db(drop=True)` 改走维护连接。
- `app/db/bootstrap.py`
  - `reset_database_and_seed()` 的 drop_all 改走维护连接；业务灌数仍走应用账号。
- `.env.example` 增加 `XBORDER_APP_DB_URL` 说明。

### 3.5 启动期身份断言

新增 `app/db/identity.py::assert_app_database_identity()`，检查：

1. `current_user` 的 `rolsuper` / `rolbypassrls` / `rolcreatedb` / `rolcreaterole`；
2. 是否拥有任何业务表（按 `Base.metadata.tables` 逐表比对 `pg_class.relowner`）；
3. 是否隶属任何 superuser / BYPASSRLS 角色；
4. 是否仍为 `postgres`。

违规抛 `DatabaseIdentityError`，`app/api/main.py` lifespan 捕获后拒绝启动。

真实运行结果：

```text
app_db_url = postgresql+psycopg://xborder_app@127.0.0.1:5433/xborder
identity = {user: xborder_app, superuser: False, bypassrls: False,
            createdb: False, createrole: False, owned_business_tables: 0,
            privileged_memberships: 0, ok: True, violations: []}
维护连接(postgres)断言 -> DatabaseIdentityError:
  业务连接账号是 PostgreSQL superuser；具有 BYPASSRLS；具有 CREATEDB/CREATEROLE；
  拥有 23 张业务表；业务连接仍使用 postgres 账号
```

真实 API 启动（`uvicorn --port 8137`）：

```text
/api/health: status=ok, db.ok=True, db_identity.user=xborder_app,
db_identity.violations=[], bootstrap.action=upgraded
```

---

## 4. 隔离库 RLS 实验

脚本：`scripts/c03_rls_lab.py`（`--reset` 只删 `xborder_c03_lab`，不碰 `xborder`）
结果：`data/_c03_backup/rls_lab_results.json`

实验使用真实 PostgreSQL 16 与真实 `xborder_app` / `xborder_admin` 账号：

| 实验 | 结果 |
|---|---|
| 未设置 `app.current_tenant_id` 时应用账号读到 0 行 | PASS |
| tenant=1 / tenant=2 各只读到自己的 1 行 | PASS |
| 同一会话 `RESET` 后回到 0 行（连接池无残留） | PASS |
| postgres 超级用户无上下文仍读到 2 行 | PASS（证明必须换账号） |
| 非超级用户 owner 未 FORCE 时读到 2 行 | PASS（证明 owner 也需约束） |
| `FORCE ROW LEVEL SECURITY` 后 owner 无上下文读到 0 行 | PASS |
| FORCE 后 owner 显式 tenant=1 读到 1 行 | PASS |
| 三角色均非 superuser、无 BYPASSRLS | PASS |

合计 **8/8 PASS**。

### 4.1 关键限制（不得误读）

业务库 23 张表当前没有 `tenant_id`，因此本阶段**没有**在业务表上启用 RLS policy。
上面的实验只证明"机制可用且账号边界正确"，不证明"业务数据已隔离"。
业务表 RLS 属于 C1 多租户迁移，届时必须在事务内 `SET LOCAL app.current_tenant_id`，
并让所有 SQL 走统一 `session_scope`。

---

## 5. Tool 统一安全执行边界（F-04）

### 5.1 实现

新增：

- `app/security/context.py`
  - `ToolContext`（user_id / tenant_id / role / permissions / request_id / source / signature）；
  - `issue_context()` 用 HMAC-SHA256 与服务端密钥签名，未知权限被剔除；
  - `current_context()` 只返回**已校验**上下文，未设置或篡改一律匿名；
  - `use_context()` ContextVar 绑定，退出自动恢复。
- `app/security/__init__.py`

修改：

- `app/agents/tools.py`
  - `ToolSpec.required_permission`，默认 `tool:unknown`（默认拒绝）；
  - 23 个工具全部声明白名单权限（analytics/finance/pricing/product/supplier/order/inventory/market 共 8 类）；
  - 原始实现移入私有 `_IMPLEMENTATIONS`，模块级名字是 `@registry.tool` 返回的**受控代理**；
  - `ToolSpec.call()` / `registry.call()` / 代理函数全部走唯一 `_invoke_checked()`。
- `app/agents/base.py`
  - `BaseAgent.run()` 绑定上下文；已有上下文沿用不提权；本地开发无上下文时显式签发
    `system` 内部身份；生产无上下文不放行。

### 5.2 任务书指定绕过案例复测

```python
from app.agents.tools import get_business_overview
get_business_overview(window=1)
```

实测：

```text
DIRECT_CALL_DENIED ToolPermissionError: 工具 get_business_overview 拒绝未认证调用
```

授权后正常返回：

```text
with use_context(issue_context(... permissions=('analytics:read',) ...)):
    get_business_overview(window=1) -> dict（15 个键，含真实经营数据）
```

权限不足：

```text
permissions=('product:read',) -> ToolPermissionError: 需要 analytics:read
伪造上下文（signature='deadbeef'）-> 拒绝
未知权限 ToolSpec -> ToolPermissionError: 默认拒绝
工具内部异常场景 -> 先拒绝权限，不执行原始实现
```

### 5.3 未破坏原有功能

- 23 个工具仍在 `registry.schemas()` 中，schema 契约未变；
- 12 个专业 Agent + Master 的原有调用链可用（本地开发签发内部身份）；
- 全量回归 126 passed（其中原 113 项全部通过）。

---

## 6. 测试与回归

### 6.1 新增测试

- `tests/test_c03_database_identity.py`：4 项（应用账号非特权、postgres 被拒、无 DDL、启动阻断）
- `tests/test_c03_tool_boundary.py`：9 项（23 工具权限声明、默认拒绝、直接 import、registry、权限不足、伪造上下文、授权成功、异常不绕过、Agent 兼容）

### 6.2 全量回归

```text
$ python -m pytest -q
126 passed in 68.81s
```

原 113 项未删除、未降低断言；新增 13 项。

### 6.3 结构 / 数据 / 对账

```text
check_schema_drift.py: 结构一致（表/列/类型/nullable/默认值/CHECK 全部对齐）
13 项对账: 13/13 PASS
数据基线: counts_equal=True, sums_equal=True（2952 订单未变化）
```

---

## 7. 修改文件清单

| 文件 | 变更 |
|---|---|
| `config/settings.py` | 拆分 `db_url` / `app_db_url`，新增默认应用用户 |
| `app/db/session.py` | 业务连接改用 `app_db_url`；新增 `get_maintenance_engine()`；drop 走维护连接 |
| `app/db/bootstrap.py` | reset 的 DDL 走维护连接 |
| `app/db/identity.py` | 新增启动期数据库身份断言 |
| `app/api/main.py` | lifespan 增加身份闸门；`/api/health` 暴露 `db_identity` |
| `app/security/__init__.py`, `app/security/context.py` | 新增权限上下文与 HMAC 签名校验 |
| `app/agents/tools.py` | 权限字段 + 代理化 + 统一 `_invoke_checked` |
| `app/agents/base.py` | Agent 执行绑定上下文 |
| `.env.example` | 增加 `XBORDER_APP_DB_URL` |
| `requirements.txt` | 声明 `argon2-cffi`、`PyJWT` |
| `scripts/c03_rls_lab.py` | 新增隔离库 RLS 实验 |
| `scripts/c03_grant_runtime_privileges.py` | 新增业务库最小权限授权 |
| `tests/test_c03_database_identity.py` | 新增 4 项 |
| `tests/test_c03_tool_boundary.py` | 新增 9 项 |

数据库结构迁移：**无**（本阶段未执行 Alembic 新迁移，未改变任何业务表结构）。

---

## 8. 未解决 / 未验证事项

1. **业务表 RLS 未启用**：没有 `tenant_id`，无法在 C0.3 落地；C1 必须先做多租户迁移。
2. **存量表 owner 仍是 postgres**：`xborder_migrate` 能建新对象但不能 ALTER 存量表；
   完整所有权转移需要单独评审，本阶段为避免破坏系统未执行。
3. **API 路由尚未认证**：生产环境下 Agent 路由会因无上下文被工具默认拒绝，
   这是有意 fail-closed；C1 需要把认证依赖注入上下文。
4. **ContextVar 到 Celery worker 的传递未实现**：属于 C1/Celery 身份链范围。
5. **工具权限目前只做读类划分**：写操作（订单/库存/财务）尚不作为工具暴露；
   一旦新增必须显式声明权限并走同一代理。

---

## 9. 阶段闸门判定

- 阶段 A 数据库身份边界：**PASS**（真实 PG 与真实 API 启动验证）
- 阶段 A RLS 机制实验：**PASS**（8/8，隔离库）
- 阶段 A Tool 安全边界：**PASS**（9/9，含任务书指定绕过案例）
- 全量回归：**PASS**（126 passed）
- 数据保护：**PASS**（基线一致，13/13）

**无架构级 FAIL，允许进入 C0.3 阶段 B。**
F-03 仍未完全关闭（业务表 RLS 待 C1 多租户迁移），因此本阶段不修改 C1 放行状态。
