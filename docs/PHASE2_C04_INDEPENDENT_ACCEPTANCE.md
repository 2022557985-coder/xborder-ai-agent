# C0.4 安全边界整改：独立验收与 C1 放行审核

日期：2026-11-29
性质：独立复核，不修改业务代码、不执行业务库迁移、不修改历史业务数据、不删除 volume、不执行 LIVE 操作。
审核对象：`docs/PHASE2_C04_FINAL_REPORT.md` 及阶段 A–E 四份报告、当前全部实际代码、
PostgreSQL 16.15 真实库、Alembic 迁移、完整测试代码。

**独立原则**：阶段报告的 PASS 只当作"待验证的声明"，不作为证据。本报告所有结论来自本轮
重新执行的真实命令、SQL、子进程与攻击脚本，证据文件写在 `data/_c04_audit/` 与重跑后的
`data/_c03_backup/`。

---

## 1. 总体审核结论

| 专项 | 状态 | 一句话结论 |
|---|---|---|
| A. PostgreSQL 数据库安全 | **PASS** | 三角色非特权、无提权路径、认证表权限收紧、DDL 无权、迁移/应用账号分离、启动闸门 4/4；业务表 owner 仍 postgres 已如实标注为风险 |
| B. RLS 连接池 | **PASS** | 真实 QueuePool 同连接跨租户复用、提交/回滚/失效后上下文清理 7/7；业务表 RLS 未启用已明确区分 |
| C. Tool 权限边界 | **PASS** | 独立攻击 12/12：反射/闭包/别名/service 直调/伪造上下文全被拒，授权对照返回真实数据；上次架构级 FAIL 已关闭 |
| D. JWT 安全 | **PASS** | 算法白名单、claims 必校、kid 强度与轮换、未知 kid 拒绝、生产缺密钥拒绝启动均实测 |
| E. Refresh Token 安全 | **PASS**（进程内） | 真实 PG 双线程 Barrier 并发 1 成功/1 重放/全族撤销；故障注入通过；跨进程隔离 NOT VERIFIED |
| F. Argon2id | **PASS** | 正确密码 True、错误 False、空/None 拒绝、无弱哈希回退 |
| G. 迁移完整性 | **PASS** | 隔离库五场景独立重跑 5/5，失败恢复真实触发 CHECK 违反并原子回滚；真实库 drift=0、数据基线未变 |
| H. C1 边界与兼容性 | **CONDITIONAL** | 安全边界足以支撑 C1，但生产业务 API 当前 403（无 JWT→ToolContext 传递）、38 路径 0 认证依赖，C1 必须处理 |

**架构级 FAIL：0 项**（上次唯一 FAIL——Tool 反射绕过——已关闭并独立复验）。

---

## 2. Tool 权限边界审核（上次架构级 FAIL 的关闭验证）

证据：`scripts/c04_audit_tool_boundary.py` → `data/_c04_audit/tool_boundary.json`（**12/12 PASS**）。
本轮独立编写攻击脚本，不复用阶段 A 测试。

| 攻击向量 | 实测结果 | 状态 |
|---|---|---|
| 工具数/权限 | 23 个工具，unknown 权限 0 | PASS |
| `from app.agents.tools import get_business_overview; get_business_overview(window=1)` | `AuthorizationError: 拒绝未认证调用` | PASS |
| `registry.get(...).func(...)` | 拒绝未认证 | PASS |
| `__wrapped__` 属性 | `hasattr=False`（不使用 functools.wraps） | PASS |
| `_IMPLEMENTATIONS` 模块字典 | `hasattr=False`（已删除） | PASS |
| **闭包反射取原始 fn 再调用** | `AuthorizationError: business_overview 拒绝未认证调用` | PASS |
| 别名导入调用 | 拒绝未认证 | PASS |
| service 直调 `analytics.business_overview` / `pnl` | 拒绝未认证 | PASS |
| 伪造 ToolContext（signature=deadbeef 强行注入 ContextVar） | 拒绝未认证 | PASS |
| 未知权限默认拒绝 | `UNKNOWN_PERMISSION=tool:unknown` | PASS |
| 合法授权对照 | 返回真实经营数据（8 键：revenue_usd / net_profit_usd 等） | PASS |

关键结论：上次报告的反射绕过路径（`registry.func` / `__wrapped__` / `_IMPLEMENTATIONS`）已全部失效。
更重要的是，**闭包反射拿到原始函数后仍被 service 层闸门拦截**——证明授权确实下沉到执行点，
而不是只靠包装器。不存在"让全部工具无条件报错"的假 PASS（授权对照返回真实数据）。

威胁模型：进程内任意反射/RCE 无法仅靠 Python 封装阻止（阶段 A 已明确声明）。本报告验证的是
"常规绕过路径 + 直接调用 service + 伪造上下文"全部失效，符合任务书定义的边界。

---

## 3. PostgreSQL 数据库安全审核（真实 SQL）

### 3.1 角色属性（`pg_roles` 真实查询）

```text
postgres        super=t bypassrls=t createdb=t createrole=t replication=t inherit=t
rag_user        super=t bypassrls=f createdb=f createrole=f replication=f inherit=t
xborder_app     super=f bypassrls=f createdb=f createrole=f replication=f inherit=f
xborder_migrate super=f bypassrls=f createdb=f createrole=f replication=f inherit=f
xborder_admin   super=f bypassrls=f createdb=f createrole=f replication=f inherit=f
```

三应用角色均无 SUPERUSER / BYPASSRLS / CREATEDB / CREATEROLE / REPLICATION / INHERIT。**PASS**。
历史 `rag_user` 仍是 superuser，但非应用连接账号，与三角色无成员关系。

### 3.2 提权路径实测（`xborder_app` 连接）

```text
SET ROLE xborder_migrate  -> 权限不足
SET ROLE xborder_admin    -> 权限不足
SET ROLE postgres         -> 权限不足
SET ROLE rag_user         -> 权限不足
```

### 3.3 认证表最小权限（真实 `has_table_privilege`）

```text
auth_users          SELECT=t INSERT=t UPDATE=f DELETE=f TRUNCATE=f
auth_sessions       SELECT=t INSERT=t UPDATE=t DELETE=f TRUNCATE=f
auth_token_history  SELECT=t INSERT=t UPDATE=f DELETE=f TRUNCATE=f
has_schema_privilege(app, public, CREATE)=f   has_database_privilege(app, xborder, CREATE)=f
```

DELETE/TRUNCATE 已收回（上次 CONDITIONAL 已修复）；sessions 保留 UPDATE 供原子刷新，合理。

### 3.4 连接账号分离

```text
app_db_url     = postgresql+psycopg://xborder_app@127.0.0.1:5433/xborder
migrate_db_url = postgresql+psycopg://xborder_migrate@127.0.0.1:5433/xborder
业务表 owner 分布: postgres:61（app 不拥有任何表）
```

启动闸门 4/4 PASS（`c04_startup_matrix.py` 独立重跑）：
production+正确PG 允许 / production+SQLite 拒绝 / production+postgres 拒绝 / test+SQLite 允许。

整体 **PASS**。业务表 owner 仍为 postgres（批量所有权转移未执行，任务书明确本轮禁止），列为风险非 FAIL。

---

## 4. RLS 连接池审核（`scripts/c04_rls_pool_lab.py` 独立重跑，7/7 PASS）

```text
[PASS] pool_different_tenants   tenant1=['t1-secret'], tenant2=['t2-secret']
[PASS] commit_context_cleaned  提交后无 tenant 读到 []
[PASS] same_pool_connection_reused  dbapi 连接 id: [291..., 291..., 291...]（同一连接）
[PASS] rollback_context_cleaned 回滚前 ['t1-secret']，回滚后 []
[PASS] invalidated_connection_recycled  连接失效后新 checkout 读到 []
[PASS] set_local_not_persist    事务内 ['t2-secret']，事务后 []
[PASS] no_tenant_default_deny   未设置 tenant 读到 []
```

脚本使用真实 `create_engine(..., pool_size=1, max_overflow=0)` + checkout 事件记录连接 id，
不是每次新建连接。上次 NOT VERIFIED 的"连接池复用残留"与"异常回滚清理"已关闭。

**必须明确区分**：隔离库 RLS 机制验证通过；业务库 23 张表**没有** tenant_id、**没有** RLS policy；
当前业务系统**尚未完成多租户隔离**。整体 **PASS**（机制层），业务表隔离未做列为风险。

---

## 5. JWT / Refresh / Argon2id 审核

### 5.1 JWT（PASS）

独立核对 `app/auth/jwt.py` 与重跑 `test_c04_jwt.py` + `test_c04_jwt_rotation.py`：
header 写 kid；无 kid / 未知 kid 拒绝且不回退默认密钥；`ALLOWED_ALGORITHMS=("HS256",)`；
`options={"require": ["exp","iat","iss","aud","sub"]}`；密钥强度下限 32；生产缺密钥子进程 rc=1
（`AuthConfigurationError: 生产环境缺少必需密钥...`）。JWT+Refresh 测试合计 **24 passed**。

### 5.2 Refresh Token（PASS，进程内）

独立重跑 `scripts/c03_refresh_concurrency.py`（真实 PG，`threading.Barrier(2)` 同步起跑，
非靠线程顺序伪造并发）：

```text
thread0: ok / thread1: RefreshReplayError
final_sessions: [{revoked: true, reason: "replay"}]
history_consumed_recorded: true
at_most_one_winner / replay_detected / whole_family_revoked: true
result: PASS
```

故障注入 `test_c04_refresh_fault.py` 通过：撤销失败时同事务回滚 + 进程级隔离，不返回成功。
**NOT VERIFIED**：跨进程撤销失败隔离（仅进程级名单，多 worker 需影子表）——如实保留，不判 PASS。

### 5.3 Argon2id（PASS）

独立实测（纠正参数顺序 `verify_password(stored_hash, password)` 后）：
`$argon2id$v=19$...` 前缀、正确密码 True、错误密码 False、空/None 拒绝；
`app/auth/` 与 `config/` 无 md5/sha1/bcrypt/crypt 弱哈希回退。

---

## 6. 迁移完整性审核（`scripts/c04_migration_integrity.py` 独立重跑，5/5 PASS）

不信旧 JSON，本轮自己执行脚本，隔离库 `xborder_c04_mig_lab`，迁移账号 `xborder_migrate`：

| 场景 | 结果 | 状态 |
|---|---|---|
| 空库 0001→0005 | 27 表、drift=0、rc=0 | PASS |
| 重复 upgrade head | revision/表数不变 | PASS |
| 0004 存量+数据→head | fx_rates 行数 1→1、auth 表新建、drift=0 | PASS |
| **失败恢复** | 0003 插 rate=0 → `ck_fx_rate_pos` 真实 CHECK 违反（rc=1）→ revision 停 0003、约束无残留 → 修正后恢复 0005、约束存在、drift=0 | PASS |
| 认证表约束审计 | 唯一/索引齐全；候选状态 CHECK 隔离库事务内 3/3 非法被拒后回滚 | PASS |

失败恢复是本轮最有说服力的证据——它是**真实的 `IntegrityError: CheckViolation`**，
证明 PG 的 `ALTER TABLE ADD CONSTRAINT` 在 Alembic 事务内失败会原子回滚，版本不前进、无半成品约束。

真实库复核：`check_schema_drift.py` 结构一致（ORM 26 表，drift=0）；
数据基线 products 500 / orders 2952 / order_items 2952 / inventory 40 / inventory_moves 3155 /
finance_txns 11898 / refunds 161 / customers 2000 / suppliers 50；revision `0005_auth_security`——
与上次独立验收逐项一致，本轮实验未污染业务数据。

**观察项（轻微）**：`auth_users`/`auth_sessions`/`auth_token_history` 有 8/9/4 行残留，
均为 `c03-...@example.test` 测试用户及其会话（并发/生命周期测试遗留），非历史业务数据。
C0.3 并发脚本清理了本次会话，但未清理更早测试遗留。不判 FAIL，列为数据卫生改进项。

---

## 7. C1 边界与兼容性审核（CONDITIONAL）

### 7.1 关键实测：生产环境业务 API 返回 403

生产环境（真实 PG + 正确账号 + 完整密钥）子进程实测：

```text
/api/health    -> env=production, db_identity.ok=True, auth_config.ok=True（启动闸门全过）
/api/overview  -> 403
```

根因：API 路由无认证依赖（39 路由对象 / 38 唯一路径 / 0 个 `Depends`），
生产中间件不绑定 ToolContext，而 service 层已加 `@require_permission` → 授权闸门拒绝。

这是 **fail-closed 的正确行为**（未认证不得访问业务数据），不是安全缺陷；
但它意味着：**C0.4 完成后生产业务 API 当前不可用**。C1 必须实现
JWT → ToolContext 的显式传递（把 API 请求身份注入上下文），否则业务接口全部 403。

### 7.2 C1 放行前置条件逐项核对

| 条件（来自上次独立验收 §13） | 结果 |
|---|---|
| 1. PostgreSQL 应用账号隔离 PASS | **满足**（本轮 PASS） |
| 2. Tool 权限边界 PASS | **满足**（本轮 12/12 PASS，架构级 FAIL 关闭） |
| 3. JWT 安全 PASS | **满足**（本轮 PASS） |
| 4. Refresh Token 安全 PASS | **满足**（进程内 PASS；跨进程 NOT VERIFIED 已如实记录） |
| 5. Argon2id PASS | **满足** |
| 6. 迁移安全 PASS | **满足**（本轮 5/5 PASS，drift=0，数据未变） |
| 7. 不存在架构级 FAIL | **满足**（0 项） |
| 8. 认证 API 不得使旧业务 API 被误认为已安全 | **CONDITIONAL**：38 路径仍 0 认证依赖，旧 API 未分类；本报告明确其未被保护 |

---

## 8. NOT VERIFIED 项目（本轮仍未验证，不伪装成 PASS）

1. 业务表 RLS 与 tenant_id 迁移效果（表上无 tenant_id，无法验证）。
2. Celery worker 身份上下文传递（未实现/未验证）。
3. Refresh 撤销失败的跨进程隔离（仅进程级名单，多 worker 场景未验证）。
4. 管理员跨租户独立审计通道（未实现）。
5. 生产真实密钥管理（HSM/KMS）——仍为环境变量注入。
6. 多 worker 下 HMAC 进程随机密钥一致性（生产需显式配置 XBORDER_CONTEXT_SECRET，已由启动闸门约束；运行期一致性未实测）。
7. JWT 密钥泄露的真实应急演练（仅配置层模拟）。

---

## 9. 剩余风险

- 生产业务 API 当前 403，C1 必须实现 JWT→ToolContext 传递（§7.1）。
- 38 条旧 API 路径无认证依赖，C1 需逐批分类（公开/认证/兼容/RBAC 敏感），不得称其已安全。
- 业务表 RLS / tenant_id 未启用，多租户隔离尚未开始。
- 业务表 owner 仍 postgres；批量所有权转移方案已形成但未执行。
- Refresh 跨进程撤销失败隔离未验证。
- 认证表状态字段缺 DB CHECK（隔离库已验证可行，真实库未落迁移）。
- auth 表测试遗留数据 8/9/4 行（数据卫生）。
- 历史 `rag_user` 仍 superuser（非应用账号）。

---

## 10. C1 放行判定

上次（C0.3 独立验收）唯一架构级 FAIL 为 **Tool 原始函数反射绕过**，本轮经独立攻击脚本
12/12 复验证实已彻底关闭；其余关键项（数据库身份、RLS 池化、JWT、Refresh、Argon2id、迁移）
均有本轮真实证据支撑。8 项放行前置条件中 7 项满足，第 8 项（旧 API 分类）为 CONDITIONAL，
属于 C1 本身必须完成的工作，不是 C1 的阻断项。

NOT VERIFIED 项均为 C1 之后的多租户/Celery/密钥管理范围，不构成本阶段安全基础设施的阻断。

结论：C0.4 安全边界整改达到独立验收标准，允许启动 C1。C1 必须同时落实 §7.1 的
JWT→ToolContext 传递与 §7.2 第 8 项的旧 API 分类，否则生产业务接口不可用。

**APPROVED：允许启动 C1**
