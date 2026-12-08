# C0.4 安全边界整改：最终报告（阶段 A–E）

日期：2026-11-29
性质：C0.3 独立验收（`REJECTED`）后的整改交付，为下一轮 C0 独立验收准备真实证据。
纪律：本轮不实现完整认证 API、不做全面 RBAC、不给业务表加 `tenant_id`、不启用完整 RLS；
不删除 Docker volume、不清空/重建业务库、不修改历史业务数据、不执行 LIVE 操作。
**本任务完成不自动批准 C1，必须重新独立审核。**

---

## 0. 五阶段闸门总览

| 阶段 | 主题 | 结论 | 证据文件 |
|---|---|---|---|
| A | Tool 安全边界重构 | **PASS** | `PHASE2_C04_TOOL_SECURITY_REMEDIATION.md` |
| B | PostgreSQL 身份与权限整改 | **PASS** | `PHASE2_C04_DATABASE_SECURITY_REMEDIATION.md` |
| C | RLS 连接池验证 | **PASS** | `PHASE2_C04_RLS_POOL_VALIDATION.md` |
| D | JWT 与 Refresh Token 加固 | **PASS**（含 NOT VERIFIED） | `PHASE2_C04_TOKEN_SECURITY_REMEDIATION.md` |
| E | 迁移完整性与全量回归 | **PASS** | 本报告 §2–§5 |

五个阶段全部达到闸门要求，无架构级 FAIL 阻断，允许进入下一轮独立验收。

---

## 1. 独立验收问题的修复状态对照

来源：`docs/PHASE2_C03_INDEPENDENT_ACCEPTANCE.md`（最终 `REJECTED`，1 项架构级 FAIL）。

| # | 独立验收发现 | 修复动作 | 状态 |
|---|---|---|---|
| 1 | `registry.func` / `__wrapped__` / `_IMPLEMENTATIONS` 可拿到原始函数绕过授权 | 阶段 A：删除 `_IMPLEMENTATIONS`，注册即套 `require_permission`，不生成 `__wrapped__`，授权下沉到 service 执行点 | 已修复 |
| 2 | API 直接调用 service，绕过 Tool 边界 | 阶段 A：所有工具对应的 service 函数在真实执行点加 `@require_permission` | 已修复（威胁模型见 A 报告） |
| 3 | Alembic 默认仍用 `postgres`，`xborder_migrate` 形同虚设 | 阶段 B：`bootstrap.py` / `env.py` 改用 `migrate_db_url`，生产缺 `XBORDER_MIGRATE_DB_URL` 拒绝启动 | 已修复 |
| 4 | `xborder_app` 对认证表过多写权限 | 阶段 B：`c04_restrict_auth_privileges.py` 收回 DELETE/TRUNCATE，保留必要 INSERT/SELECT/UPDATE | 已修复 |
| 5 | 生产配置 SQLite 可跳过身份断言 | 阶段 B：`assert_environment_database()` 生产+SQLite 直接拒绝；生产不允许跳过身份断言 | 已修复 |
| 6 | RLS 连接池复用与异常回滚清理未验证 | 阶段 C：`c04_rls_pool_lab.py` 真实 QueuePool 7/7 PASS | 已修复（业务表 RLS 未启用，见风险） |
| 7 | JWT 无密钥强度下限、无 kid 轮换 | 阶段 D：`jwt_min_secret_length=32`、keyring + `kid` header、未知 kid 不回退 | 已修复 |
| 8 | Refresh 族撤销失败无故障注入 | 阶段 D：同事务撤销 + 进程级隔离 + 故障注入测试 | 已修复（跨进程隔离 NOT VERIFIED） |
| 9 | 认证表状态字段缺 DB CHECK | 阶段 E：隔离库取证 + 候选 CHECK 可行性验证；真实库未落迁移（见 §4.3 / 风险） | 部分处理（如实记录） |
| 10 | 空库升级 / 重复升级缺少本轮真实验证 | 阶段 E：隔离库五场景全部真实执行 | 已修复 |

---

## 2. 阶段 E：隔离库迁移完整性（真实执行）

脚本：`scripts/c04_migration_integrity.py`
结果：`data/_c03_backup/c04_migration_integrity.json` → **5/5 PASS**
隔离库：`xborder_c04_mig_lab`（与业务库 `xborder` 完全分离），迁移账号：`xborder_migrate`。
全程未连接业务库执行任何 DDL/DML。

| 场景 | 实测结果 | 状态 |
|---|---|---|
| 空库 `0001 → 0005` | revision=`0005_auth_security`，27 张表，drift=0，Alembic rc=0 | PASS |
| 重复 `upgrade head` | revision、表数（27→27）不变，drift=0，rc=0（幂等） | PASS |
| `0004` 存量 + 业务数据 → head | revision 从 `0004` 升到 `0005`；`fx_rates` 行数 1→1 保留；三张 auth 表新建且为空；drift=0 | PASS |
| 失败恢复 | 在 `0003` 插入非法 `rate=0`，`upgrade head` 因 `ck_fx_rate_pos` 违反真实失败（rc=1）；revision 停在 `0003`、`ck_fx_rate_pos` 未残留（事务原子回滚）；修正数据后升级到 `0005`、约束存在、drift=0 | PASS |
| 认证表约束审计 | 唯一约束 / 索引齐全；候选状态 CHECK 在隔离库事务内验证（合法写入通过、3/3 非法写入被拒）后回滚，不留痕 | PASS |

关键证据——失败恢复是**真实的 CHECK 违反**，不是人为返回码：

```text
sqlalchemy.exc.IntegrityError: (psycopg.errors.CheckViolation)
check constraint "ck_fx_rate_pos" of relation "fx_rates" is violated by some row
[SQL: ALTER TABLE fx_rates ADD CONSTRAINT ck_fx_rate_pos CHECK (rate > 0)]
```

这证明：PG 的 `ADD CONSTRAINT` 在 Alembic 事务内失败会整条回滚，版本不前进、不留半成品约束；
修正历史数据后可继续升级。这正是 Batch B 迁移失败恢复策略的真实落地。

---

## 3. 全量回归

- 测试总数：**171** 项（原 113 + C0.3 新增 + C0.4 新增安全测试）。
- 结果：**171 passed，0 failed**（`XBORDER_LLM_DISABLED=1`，确定性模板路径）。
- 13/13 业务对账：`总项 13 / 通过 13 / 失败 0 / 全过 True`（真实库）。
- `check_schema_drift.py`：真实库 PostgreSQL，ORM 26 表，表/列/类型/nullable/默认值/CHECK **全部对齐（drift=0）**。

### 3.1 一处测试适配（未删除、未降低断言）

`tests/test_cors_security.py::test_mode_switch_is_blocked_when_not_allowed` 在阶段 B 加固后失败：
它用 `XBORDER_ENV=production` + SQLite 模拟生产，而阶段 B 起生产+SQLite 在 lifespan 直接拒绝启动
（`DatabaseIdentityError: 生产环境禁止使用 SQLite`），无法进入 TestClient。

这是 fail-closed 的**预期结果**，不是业务回归。修正方式：触发条件由"隐式依赖生产默认关开关"
改为 `development` + 显式 `XBORDER_ALLOW_MODE_SWITCH=0`，等价验证同一契约；
四条断言（403、"身份认证" 文案、数据模式未变、CORS 白名单）**原样保留，一条未删未放宽**。
生产+SQLite 拒绝启动由 `scripts/c04_startup_matrix.py` 与 `tests/test_c03_database_identity.py`
独立覆盖，无需在此重复。修正后该测试文件 10/10 PASS，全量 171 PASS。

---

## 4. 认证表约束复核（§任务书阶段 E）

### 4.1 0005 现有约束真实清单（隔离库，与真实库结构同源）

| 表 | CHECK | 唯一约束 | 索引 |
|---|---|---|---|
| `auth_users` | `ck_auth_users_role`（6 角色枚举） | `auth_users_email_key` | pkey / email_key / `ix_auth_users_email` |
| `auth_sessions` | 无 | `auth_sessions_refresh_hash_key` | pkey / refresh_hash_key / `ix_auth_sessions_family` / `ix_auth_sessions_refresh_hash` / `ix_auth_sessions_user` |
| `auth_token_history` | 无 | `auth_token_history_token_hash_key` | pkey / token_hash_key / `ix_auth_token_history_family` / `ix_auth_token_history_token_hash` |

唯一约束、`family`/`user`/`refresh_hash`/`token_hash` 必要索引、role 枚举 CHECK 均存在且正确。

### 4.2 候选状态 CHECK 可行性（隔离库事务内，已回滚）

验证三条候选约束：`expires_at > created_at`、`revoke_reason ∈ ('','replay','logout','logout_all')`、
`revoked_at 与 revoke_reason 一致性`。结果：合法写入成功，3/3 非法写入被数据库拒绝。
技术上完全可行。

### 4.3 未落地说明（纪律约束）

任务书阶段 E 明确"不得在真实业务库执行迁移、不得修改业务数据"，且全量回归要求真实库
`drift=0`。若把这三条 CHECK 加进 ORM/迁移链而不在真实库执行，会导致 ORM 与真实库结构不一致
（drift≠0），反而破坏验收基线。因此本轮选择：**取证 + 隔离库可行性验证 + 如实列为剩余风险**，
不擅自修改真实库结构。候选约束的正式落地留待下一轮维护窗口（新增 `0006` 迁移）处理。

---

## 5. 数据完整性证据（全部操作后）

真实业务库 `xborder`（revision `0005_auth_security`）计数与独立验收报告基线逐项一致：

| 表 | 行数 | 表 | 行数 |
|---|---|---|---|
| products | 500 | order_items | 2952 |
| orders | 2952 | inventory_moves | 3155 |
| finance_txns | 11898 | refunds | 161 |
| inventory | 40 | customers | 2000 |
| suppliers | 50 | alembic_version | 0005_auth_security |

未删除 Docker volume，未重建/清空业务库，未修改历史订单/库存/财务数据，未执行 LIVE 店铺操作。

---

## 6. 修改文件清单（C0.4 全阶段）

| 文件 | 阶段 | 变更摘要 |
|---|---|---|
| `app/agents/tools.py` | A | 删除 `_IMPLEMENTATIONS`，注册即套权限，不生成 `__wrapped__` |
| `app/security/guard.py` | A | `check_permission` / `require_permission`，不使用 `functools.wraps` |
| `app/security/context.py` | A | `no_context()`；`_secret()` 直读 `XBORDER_ENV` |
| `app/services/{analytics,product_service,profit,supplier_service,order_service}.py` | A | service 执行点加 `@require_permission` |
| `config/settings.py` | B/D | `migrate_db_url`、`is_test_environment`、JWT 强度、keyring/kid |
| `app/db/session.py` | B | `get_migration_engine()`；drop/reset 走迁移连接 |
| `app/db/identity.py` | B | `assert_environment_database()`；生产 SQLite 拒绝 |
| `app/db/bootstrap.py` | B | `_alembic_config()` 用 `migrate_db_url`；生产强制显式配置 |
| `migrations/env.py` | B | 回退 URL 改 `migrate_db_url` |
| `app/auth/jwt.py` | D | header 写 `kid`，未知/缺 kid 拒绝，固定算法白名单 |
| `app/auth/tokens.py` | D | 同事务族撤销、撤销失败进程隔离 |
| `app/auth/{config,__init__}.py` | D | 生产密钥环校验、导出 `RefreshRevocationError` |
| `.env.example` | D | JWT 轮换配置说明 |
| `scripts/c04_restrict_auth_privileges.py` | B | 收紧认证表应用权限 |
| `scripts/c04_startup_matrix.py` | B | 四场景启动闸门 |
| `scripts/c04_rls_pool_lab.py` | C | 真实 QueuePool RLS 验证 |
| `scripts/c04_migration_integrity.py` | E | 隔离库迁移五场景（本轮新增） |
| `tests/test_c04_tool_attack.py` | A | 工具攻击/授权回归 |
| `tests/test_c04_jwt.py` / `test_c04_jwt_rotation.py` | D | JWT 正负向 + 轮换 |
| `tests/test_c04_refresh.py` / `test_c04_refresh_fault.py` | D | Refresh 生命周期 + 故障注入 |
| `tests/test_cors_security.py` | E | 一处启动闸门适配（断言未降） |
| `tests/conftest.py` | A | autouse 可信内部上下文（未关闭授权闸门） |

数据库结构：**本轮未新增迁移**，真实库仍为 `0005_auth_security`；隔离库验证不落地。

---

## 7. 剩余风险与 NOT VERIFIED

| 项 | 状态 | 说明 |
|---|---|---|
| 业务表 `tenant_id` 与 RLS | 未解决 | 23 张业务表无 `tenant_id`、无 RLS policy；多租户隔离尚未开始 |
| API 路由认证依赖 | 未解决 | 38 条唯一路径仍 0 个 `Depends`；C1 需逐批分类加依赖 |
| Celery worker 身份上下文传递 | NOT VERIFIED | 未实现/未验证 |
| 管理员跨租户审计通道 | NOT VERIFIED | 未实现 |
| Refresh 撤销失败跨进程隔离 | NOT VERIFIED | 仅进程级隔离名单，多 worker 场景需影子表 |
| 认证表状态字段 DB CHECK | 部分处理 | 隔离库可行性已证，真实库未落迁移（§4.3） |
| 业务表 owner 仍为 postgres | 未处理 | 本轮禁止批量转移；隔离库已验证 owner/FORCE RLS 行为 |
| 生产真实密钥管理（HSM/KMS） | NOT VERIFIED | 仍为环境变量注入 |
| 历史 `rag_user` 仍是 superuser | 未收敛 | 非应用连接账号，不在本轮范围 |

---

## 8. 最终结论

- C0.4 五个阶段（A–E）全部达到闸门：**PASS**。
- 隔离库迁移完整性：**5/5 PASS**；全量回归：**171/171 PASS**；13/13 对账：**PASS**；真实库 drift=**0**；业务数据基线未变。
- 独立验收发现的架构级 FAIL（Tool 原始函数绕过）及主要 CONDITIONAL 项已逐项修复或如实记录。
- 上表 §7 的未解决/NOT VERIFIED 项多在 C1 及多租户专项范围，本轮按任务边界未越界实现。

**本任务完成不自动批准 C1。必须依据本报告重新进行独立审核，由该审核作出 C1 放行判定。**
