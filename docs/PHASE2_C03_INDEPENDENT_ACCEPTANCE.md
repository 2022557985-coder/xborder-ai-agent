# C0.3 安全基础设施独立验收与 C1 放行审核

日期：2026-11-29
审核性质：独立复核，不修改业务代码、不执行迁移、不修改业务数据、不删除 volume、不执行 LIVE 操作。
审核对象：三份 C0.3 阶段报告、当前全部实际代码、PostgreSQL 16.15 真实库、Alembic 迁移、完整测试代码。

---

## 1. 总体审核结论

| 专项 | 状态 | 一句话结论 |
|---|---|---|
| A. PostgreSQL 数据库安全 | **CONDITIONAL** | 应用账号非特权、无法 SET ROLE 提权、无法改角色/DDL；但 Alembic 默认仍用 `postgres`，app 对认证表有完整 DML，生产可用 SQLite 跳过断言 |
| B. RLS 实验可信度 | **CONDITIONAL** | 隔离库用真实非特权账号，8/8 可复现；连接池复用与异常回滚清理未测；业务表 RLS 仍未启用 |
| C. Tool 权限安全 | **FAIL** | 23 工具均有权限且未认证/伪造/未知权限被拒；但原始函数通过 `ToolSpec.func`、`__wrapped__`、`_IMPLEMENTATIONS` 可直接调用，API/脚本也未走统一边界 |
| D. JWT 安全 | **CONDITIONAL** | 算法白名单与 claims 校验完整，负向测试全通过；密钥强度无下限、无 kid 轮换方案 |
| E. Refresh Token 安全 | **CONDITIONAL** | 原子条件 UPDATE、并发 1 成功、重放撤族均真实通过；缺故障注入测试，`revoke_family` 失败路径未验证 |
| F. Argon2id | **PASS** | 依赖声明、全新环境安装、异常输入、无弱哈希回退、无明文日志全部通过 |
| G. 迁移与数据完整性 | **CONDITIONAL** | 当前库 revision=0005、13/13、drift=0、数据未变；状态字段无 DB 约束，全新库升级本次未复现 |

**架构级 FAIL：1 项（C. Tool 原始函数可绕过）。**

阶段报告中的多项"统一安全执行边界"表述与真实代码不符：代理只覆盖了模块级名字，
没有覆盖 `ToolSpec.func` / `__wrapped__` / `_IMPLEMENTATIONS` 三条反射路径，
也没有覆盖直接调用业务服务的 API 路由。因此不能判定 C1 所需的工具权限边界为 PASS。

---

## 2. PostgreSQL 权限审核

### 2.1 角色真实属性（真实 SQL）

```text
postgres     login=True super=True  bypassrls=True  createdb=True  createrole=True replication=True inherit=True
rag_user     login=True super=True  bypassrls=False createdb=False createrole=False replication=False inherit=True
xborder_app  login=True super=False bypassrls=False createdb=False createrole=False replication=False inherit=False
xborder_migrate  login=True super=False bypassrls=False createdb=False createrole=False replication=False inherit=False
xborder_admin    login=True super=False bypassrls=False createdb=False createrole=False replication=False inherit=False

pg_auth_members 中 member='xborder_app' 的记录: []（空）
pg_has_role('xborder_app','xborder_migrate','USAGE') = False
pg_has_role('xborder_app','postgres','USAGE') = False
```

结论：三角色均无 SUPERUSER / BYPASSRLS / CREATEDB / CREATEROLE / REPLICATION，无继承、无角色成员关系。**PASS**。

需要单独提示：历史角色 `rag_user` 仍是 `rolsuper=true`，但它不是应用连接账号，且 `xborder_app` 与它没有成员关系。

### 2.2 提权路径实测（真实连接）

```text
SET ROLE xborder_migrate  -> InsufficientPrivilege
SET ROLE xborder_admin    -> InsufficientPrivilege
SET ROLE postgres         -> InsufficientPrivilege
SET ROLE rag_user         -> InsufficientPrivilege
CREATE ROLE evil LOGIN    -> InsufficientPrivilege
ALTER ROLE xborder_app SUPERUSER -> InsufficientPrivilege
ALTER TABLE auth_users ADD COLUMN x int -> InsufficientPrivilege
DROP TABLE auth_users -> InsufficientPrivilege
```

业务表/序列 owner 分布仍为 `postgres: 61`，`xborder_app` 不拥有任何对象。**PASS**。
即：不能通过直接 SQL、间接授权或角色继承取得表 owner 权限。

### 2.3 认证表可写性（重要发现）

```
has_table_privilege('xborder_app','auth_users',    SELECT/INSERT/UPDATE/DELETE) = True/True/True/True
has_table_privilege('xborder_app','auth_sessions', SELECT/INSERT/UPDATE/DELETE) = True/True/True/True
has_table_privilege('xborder_app','auth_token_history', SELECT/INSERT/UPDATE/DELETE) = True/True/True/True
has_schema_privilege('xborder_app','public','CREATE') = False
has_database_privilege('xborder_app','xborder','CREATE') = False
```

`xborder_app` 可以 **DELETE/UPDATE 认证表**（用户角色、密码哈希、会话撤销状态），
虽然不能 DDL、不能改角色。C1 会用它执行注册/登录/会话写入，因此具备 DML 是必要的；
但必须明确：这不是"认证数据与业务数据隔离"，任何拿到应用连接的调用方都能绕过认证服务直接改表。
C1 前置条件：要么拆出独立 `xborder_auth` 写账号，要么把 `auth_users` 的 DML 从 app 角色收回并只经审计服务写入。

### 2.4 连接池与迁移账号

运行时真实 URL：

```text
settings.db_url     = postgresql+psycopg://postgres@127.0.0.1:5433/xborder
settings.app_db_url = postgresql+psycopg://xborder_app@127.0.0.1:5433/xborder
get_engine().url    = postgresql+psycopg://xborder_app@.../xborder
get_maintenance_engine().url = postgresql+psycopg://postgres@.../xborder
```

`app/db/session.py` 的 `get_engine()` 使用 `app_db_url`，业务连接池确实全是 `xborder_app`。**PASS**。

`app/db/bootstrap.py:82`：`cfg.set_main_option("sqlalchemy.url", get_settings().db_url)`。
`migrations/env.py:45` 同样回落到 `get_settings().db_url`。
因此 **Alembic 默认仍使用 `postgres` 超级用户**，`xborder_migrate` 角色虽然存在但未被迁移链路使用。**FAIL（子项 7）**。
这不会让普通业务连接获得迁移权限，但不符合"迁移账号与应用账号职责分离"的原始要求。

### 2.5 启动断言绕过面

`app/api/main.py:54-60` 调用 `assert_app_database_identity()`，异常在 `except` 中 `raise`，未吞掉。**PASS**。
代码中不存在 `SKIP_IDENTITY` / `DISABLE_CHECK` 之类开关。

但 `app/db/identity.py:76-77`：

```python
if not settings.is_postgres:
    return {"ok": True, "skipped": True, "reason": "SQLite 单机模式无 RLS 边界"}
```

`is_postgres` 由 `db_url` 决定，生产环境把 `XBORDER_DB_URL` 配成 SQLite 即可让身份断言被"跳过"；
`assert_auth_configuration()` 只检查密钥与算法，不要求生产必须 PostgreSQL。
这是一条**配置层面的绕过路径**，不能声称"任何情况下都无法绕过"。**CONDITIONAL**。

---

## 3. RLS 隔离实验审核

证据：`scripts/c03_rls_lab.py`、`data/_c03_backup/rls_lab_results.json`（8/8 PASS）。

| 审核点 | 结论 | 证据 |
|---|---|---|
| 真正使用独立非特权应用角色 | PASS | 脚本 DSN 为 `dbname=xborder_c03_lab user=xborder_app`；该角色 `super=False/bypassrls=False`（cluster 级真实角色） |
| 不同租户数据隔离 | PASS | tenant=1 / tenant=2 各读到 1 行 |
| 事务结束后的上下文清理 | PASS | 同会话 `set_config(...,true)` 后 `RESET`，可见行数 1 → 0 |
| 连接池复用残留 | **NOT VERIFIED** | `_count()` 每次 `psycopg.connect()` 新建连接，没有 SQLAlchemy 池复用实验 |
| 异常回滚后上下文清理 | **NOT VERIFIED** | 脚本没有"事务抛异常 → rollback → 再查"的用例 |
| 超级用户绕过 | PASS | postgres 无上下文读到 2 行 |
| owner 绕过 / FORCE RLS | PASS | `xborder_admin` 作 owner 无 FORCE 读到 2 行；FORCE 后 0 行；显式 tenant=1 读到 1 行 |
| 是否用测试账号模拟应用账号 | PASS（否） | 使用真实 `xborder_app` 角色，不是伪造/模拟账号 |

**必须明确区分的三件事：**

1. 隔离实验库 RLS 机制验证通过（8/8）。
2. 业务库 23 张业务表**没有** `tenant_id`，**没有**启用任何 RLS policy。
3. 当前业务系统**尚未完成多租户数据隔离**。

把第 1 项写成第 3 项属于误报，本报告不作此表述。整体状态 **CONDITIONAL**。

---

## 4. Tool 权限审核清单

重新统计：实际注册工具数 **23**（不是沿用报告数字，现场 `len(registry.names())` 得到 23）。
23 个工具的 `required_permission` 均落在白名单内，缺失数 0。

| # | 工具 | required_permission | 未认证拒绝 | 原始函数可绕 |
|---|---|---|---|---|
| 1 | get_business_overview | analytics:read | PASS | **FAIL** |
| 2 | get_pnl | finance:read | PASS | **FAIL** |
| 3 | get_market_breakdown | analytics:read | PASS | **FAIL** |
| 4 | get_daily_sales | analytics:read | PASS | **FAIL** |
| 5 | search_products | product:read | PASS | **FAIL** |
| 6 | get_product_detail | product:read | PASS | **FAIL** |
| 7 | get_listing_checklist | product:read | PASS | **FAIL** |
| 8 | compute_unit_economics | pricing:read | PASS | **FAIL** |
| 9 | suggest_price | pricing:read | PASS | **FAIL** |
| 10 | list_suppliers | supplier:read | PASS | **FAIL** |
| 11 | compare_suppliers | supplier:read | PASS | **FAIL** |
| 12 | purchase_advice | supplier:read | PASS | **FAIL** |
| 13 | get_order_stats | order:read | PASS | **FAIL** |
| 14 | get_inventory_alerts | inventory:read | PASS | **FAIL** |
| 15 | get_product_performance | analytics:read | PASS | **FAIL** |
| 16 | get_ad_performance | analytics:read | PASS | **FAIL** |
| 17 | get_supplier_scorecard | supplier:read | PASS | **FAIL** |
| 18 | get_competitors | market:read | PASS | **FAIL** |
| 19 | get_reviews | market:read | PASS | **FAIL** |
| 20 | get_shipments | order:read | PASS | **FAIL** |
| 21 | get_orders | order:read | PASS | **FAIL** |
| 22 | find_order | order:read | PASS | **FAIL** |
| 23 | get_order_anomalies | order:read | PASS | **FAIL** |

"原始函数可绕"指同一个实现可通过公开对象拿到，不经 `_invoke_checked`。

### 4.1 原始绕过案例复测

```python
from app.agents.tools import get_business_overview
get_business_overview(window=1)
```

结果：`ToolPermissionError: 工具 get_business_overview 拒绝未认证调用`。**PASS**。

未认证调用全量复测：23/23 被拒，0 个允许。**PASS**。
权限不足（仅 `product:read` 调 analytics 工具）被拒、**PASS**；伪造签名上下文被拒、**PASS**；
`required_permission=tool:unknown` 默认拒绝、**PASS**；授权上下文可正常返回真实数据、**PASS**。
不存在"全部工具无条件报错"。

### 4.2 三条反射绕过路径（FAIL）

现场实测：

```text
tool_count = 23
missing_permission = []
registry.get('get_business_overview').func is _IMPLEMENTATIONS['get_business_overview'] = True
get_business_overview.__wrapped__ is _IMPLEMENTATIONS['get_business_overview'] = True
'get_business_overview' in _IMPLEMENTATIONS = True
raw = registry.get('get_business_overview').func
raw(window=1) -> 15 个键的真实经营数据（未认证、未经 _invoke_checked）
```

代码位置：

- `app/agents/tools.py:29` `_IMPLEMENTATIONS` 模块级私有字典；
- `app/agents/tools.py:111` `ToolSpec.func=func` 仍指向原始函数；
- `app/agents/tools.py:123` `@functools.wraps(fn)` 自动生成 `__wrapped__` 指向原始函数；
- `app/agents/tools.py:116-133` 代理只替换模块级名字。

Python 的"私有"只是命名约定，`_IMPLEMENTATIONS` 可被任何模块 `from app.agents.tools import _IMPLEMENTATIONS` 导入。
因此"禁止原始工具函数绕过安全代理直接执行敏感业务逻辑"未达成。**FAIL**。

### 4.3 其他入口

`app/api/main.py` 直接调用 `analytics.*` / `product_service.*` / `order_service.*`（如 :111-114、:211、:236 等），
脚本也直接调服务函数，均未经过 Tool 执行边界。
C0.3 报告声称"统一处理 API、Master、Agent、脚本等调用入口"与代码不符。**FAIL**。

HMAC 密钥：`app/security/context.py:68` 从 `XBORDER_CONTEXT_SECRET` 读取，未配置时进程随机；
无硬编码生产密钥。**PASS**。但多 worker 各自随机会导致上下文跨 worker 失效，属 CONDITIONAL 风险。

整体状态：**FAIL**。

---

## 5. JWT 安全审核

代码：`app/auth/jwt.py`、`app/auth/config.py`、`config/settings.py`。

| 审核点 | 状态 | 证据 |
|---|---|---|
| 固定算法白名单 | PASS | `ALLOWED_ALGORITHMS=("HS256",)`，`decode` 显式 `algorithms=["HS256"]` |
| iss / aud / exp / iat / sub 必校验 | PASS | `options={"require": [...]}`，现场 decode 正常 token 含全部 claims |
| alg=none | PASS | 实测 `AccessTokenError` |
| HS512 未授权算法 | PASS | 实测 `AccessTokenError` |
| 错误签名 / 篡改 / 错 issuer / 错 audience / 过期 | PASS | 各一项独立负向测试，全部拒绝 |
| 未来 iat | PASS | 独立构造 `iat=now+3600` → `AccessTokenError` |
| nbf | PASS | PyJWT 2.15.1 默认校验：未来 nbf 拒绝，过去 nbf 接受；代码未关闭该校验 |
| 算法混淆 | PASS | 无 JWKS、无 `kid` 选键、无公钥当 HMAC 密钥路径 |
| 生产缺密钥拒绝启动 | PASS | 子进程实测 `STARTUP_REJECTED AuthConfigurationError` |
| 开发密钥进入生产 | CONDITIONAL | 只在生产检查"是否设置"，不检查长度/熵；误把开发短字符串配到生产不会被识别 |
| 密钥轮换策略 | CONDITIONAL | 当前仅单密钥、无 `kid`、无 keyring；阶段报告只写"C1 需要时再加密钥环"，不是可执行方案 |

C1 必须补齐的轮换方案（可后续实施，但需先写明）：`kid` claim + 多密钥 keyring + 生效/失效时间 + 发布新密钥与撤销旧密钥的顺序 + 泄露应急撤销流程。整体状态 **CONDITIONAL**。

---

## 6. Refresh Token 并发审核

代码：`app/auth/tokens.py:109-170`；证据 `data/_c03_backup/refresh_concurrency.json`。

| 审核点 | 状态 | 证据 |
|---|---|---|
| 只存 SHA-256 | PASS | `hash_refresh_token()`；实测 DB `refresh_hash` 为 64 位十六进制，明文不落库 |
| family_id 关联 | PASS | `create_session` 每设备独立 family；history 也带 family_id |
| 原子条件 UPDATE 在事务内 | PASS | `session_scope()` 内 `update(AuthSession).where(id, refresh_hash, revoked_at IS NULL, expires_at > now)` |
| 检查 rowcount | PASS | `int(result.rowcount or 0) != 1` 判失败 |
| 并发最多一个成功 | PASS | 真实 PG 双线程 Barrier：thread1 ok、thread0 `RefreshReplayError` |
| 第二个请求触发重放检测 | PASS | 失败分支检查 history `consumed_at`，命中后撤销 family |
| 令牌族整体撤销 | PASS | DB 最终 `revoked=true, reason=replay`；胜出的新 token 再刷新被拒 |
| 旧 Token 无法继续刷新 | PASS | history 命中 → 族撤销 |
| 已撤销 / 已过期 Token | PASS | 条件 UPDATE 分别拦截，测试通过 |
| 多设备隔离 | PASS | 两个 family 独立轮换；单设备/全部设备退出测试通过 |
| 测试是否靠线程顺序伪造并发 | PASS（否） | 测试代码使用 `threading.Barrier(2)`，两线程同时进入轮换 |
| 失败分支事务回滚导致族未撤销 | PASS（设计上） | `tokens.py:167` 在 `session_scope` 退出后另起事务 `revoke_family()`，不在会被回滚的 with 内抛出 |
| DB 异常故障注入 | **NOT VERIFIED** | 未测试 `revoke_family()` 自身失败、提交后连接中断等场景；此时旧 token 已重放但族可能未撤销 |

整体状态 **CONDITIONAL**。核心并发机制证据充分，但故障注入缺口使"数据库异常时不可能产生两个有效 Token"不能被独立证实。

---

## 7. Argon2id 审核

- `requirements.txt:25-26` 声明 `argon2-cffi>=23.3`、`PyJWT>=2.8`。**PASS**
- 新建独立 venv 后从阿里云镜像安装成功，hash 以 `$argon2id$v=19$` 开头、错误密码拒绝、PyJWT 2.15.1。**PASS**
- 正确密码验证、错误密码拒绝、两次 hash 不同（盐）。**PASS**
- 空密码与 `None` → `ValueError`；10000 字符、中文+emoji 均可 hash/verify；错误长密码拒绝。**PASS**
- `app/auth/password.py` 仅使用 `argon2`；全仓检索无 `md5/sha1/bcrypt/passlib/crypt` 回退路径。**PASS**
- 日志检索未发现 password / 密码被打印或写入 logger。**PASS**

状态：**PASS**。

---

## 8. Alembic 迁移审核

- `migrations/versions/0005_auth_security.py`：`down_revision=0004_domain_check_constraints`，创建 `auth_users`、`auth_sessions`、`auth_token_history` 三表，含 email/refresh_hash/token_hash 唯一约束与 family/user 索引。**PASS**
- 当前真实库 `alembic_version = 0005_auth_security`。**PASS**
- 现场索引复核：`auth_users_email_key`、`auth_sessions_refresh_hash_key`、`ix_auth_sessions_family/user`、`auth_token_history_token_hash_key`、`ix_auth_token_history_family` 均存在。**PASS**
- 状态字段约束：只有 `ck_auth_users_role` 一条 CHECK；`expires_at > created_at`、`revoke_reason` 枚举、撤销状态一致性都只在应用层，无数据库约束。**CONDITIONAL**
- 全新空库 0001→0005 升级：本次独立审核**未重新执行**（任务禁止执行迁移）；仅有阶段报告与临时库执行记录。**NOT VERIFIED**
- 0004 存量库升级到 0005、重复升级：当前库 revision 可作为升级结果证据，但"重复执行安全性"本次未复现。**NOT VERIFIED**

状态：**CONDITIONAL**。未执行任何新迁移。

---

## 9. 业务数据完整性审核

现场只读运行：

```text
13 项对账: 13/13 PASS
check_schema_drift.py: 结构一致（ORM 26 表，表/列/类型/nullable/默认值/CHECK 全对齐）
counts_equal = True   # products 500 / orders 2952 / order_items 2952 / inventory 40 /
                      # inventory_moves 3155 / finance_txns 11898 / refunds 161 /
                      # customers 2000 / suppliers 50
sums_equal   = True   # orders 1761389.1000 / finance_txns 247695.4100 / inventory 1970
```

未修改历史订单、库存、财务数据；未删除 Docker volume；未重建或清空数据库；未执行 LIVE 操作。
状态：**PASS**。

---

## 10. C1 实施边界及兼容性审核

现场统计：`app.api.main.app` 实际 **39 个路由对象 / 38 个唯一路径**，`Depends(...)` 数量 **0**。
C1 若只新增注册/登录/刷新/当前用户接口，**不会自动保护这 38 条旧路径**；旧 API 仍处于无认证状态。

必须明确：
- 旧 API 可以暂时兼容，但不得在文档或接口描述中称为"已认证/已授权"。
- C1 应先做路由分类（公开 / 认证 / 暂时兼容 / 后续 RBAC 敏感），逐批加依赖，而不是一次性全局中间件。
- 开发环境兼容开关必须与生产严格隔离；生产缺密钥/缺上下文必须 fail-closed。
- 当前 `BaseAgent.run()` 在非生产自动签发 `system` 上下文，生产无上下文不放行；这条兼容逻辑可保留，但 C1 必须让 API 把 JWT 转成的 `ToolContext` 显式传入 Agent，避免 Agent 以系统身份执行用户请求。
- 由于第 4 节工具反射绕过未修复，C1 即使加了认证依赖，仍可被 `spec.func` / `__wrapped__` / `_IMPLEMENTATIONS` 绕过。这是架构级阻断。

状态：**CONDITIONAL**（有可实施路径，但必须先修工具绕过并明确旧 API 分类）。

---

## 11. NOT VERIFIED 项目

1. RLS 连接池复用残留（真实池化连接跨租户复用）。
2. RLS 异常回滚后的上下文清理。
3. Refresh Token 数据库故障注入；`revoke_family()` 失败时的族撤销完整性。
4. 全新空库 0001→0005 迁移在本次独立审核中未复现。
5. 0004 存量库重复升级幂等性在本次独立审核中未复现。
6. 生产环境真实 JWT/Context 密钥的熵与轮换策略（未见配置，未验证）。
7. 业务表 RLS 与 tenant_id 迁移效果（表上尚无 tenant_id，无法验证）。
8. Celery worker 身份上下文传递。
9. 管理员跨租户独立审计通道。
10. 多 worker 下 HMAC 进程随机密钥的一致性。

---

## 12. 剩余风险

- **工具原始函数反射绕过**可直接执行任意工具实现，是当前最高优先级风险。
- API/脚本直连业务服务，完全绕开工具权限边界。
- `xborder_app` 可 DML 认证表，认证数据与服务层隔离不足。
- Alembic 仍用 `postgres` 超级用户；`xborder_migrate` 形同虚设。
- 生产可用 SQLite 配置跳过数据库身份断言。
- 业务表 RLS 未启用，多租户隔离尚未开始。
- JWT 无 kid/密钥轮换；密钥无强度要求。
- Refresh 族撤销失败路径无故障注入证据。
- 认证表缺状态类 DB CHECK 约束。
- 历史 `rag_user` 仍是 superuser（未被应用使用，但应收敛）。

---

## 13. C1 放行判定

C1 放行前置条件逐项核对：

| 条件 | 结果 |
|---|---|
| 1. PostgreSQL 应用账号隔离 PASS | 未满足（CONDITIONAL：migration 账号未分离、认证表 DML、SQLite 跳过断言） |
| 2. Tool 权限边界 PASS | **未满足（FAIL）** |
| 3. JWT 安全 PASS | 未满足（CONDITIONAL：密钥强度与轮换方案） |
| 4. Refresh Token 安全 PASS | 未满足（CONDITIONAL：故障注入未验证） |
| 5. Argon2id PASS | 满足 |
| 6. 迁移安全 PASS | 未满足（CONDITIONAL：全新库/重复升级未复现，状态约束缺失） |
| 7. 不存在架构级 FAIL | **未满足（Tool 反射绕过）** |
| 8. 认证 API 不得使旧业务 API 被误认为已安全 | 未满足（0 个认证依赖，需先分类与声明） |

存在 1 项架构级 FAIL，且多项关键前置为 CONDITIONAL / NOT VERIFIED。

**最终结论：REJECTED：不允许启动 C1**
