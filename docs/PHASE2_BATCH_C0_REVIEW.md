# Batch C0 架构专项审核报告

> 执行日期：2026-11-29
> 审核对象：`docs/PHASE2_BATCH_C0_ARCHITECTURE.md`（998 行 / 15 节，全文逐节阅读，非摘要）
> 审核方式：**只读代码审查 + 真实数据库只读取证**。本阶段未修改业务代码、未执行 DDL、未启动 worker、未访问任何 LIVE 店铺。
> 判定口径：审核对象是"设计能否落地"，因此证据 = C0 报告的设计描述 + 当前真实代码/数据库对该设计的约束或反驳。
> 状态取值仅限：`PASS` / `CONDITIONAL` / `FAIL` / `NOT VERIFIED`。`NOT VERIFIED` 不写成 `PASS`。

---

## 0. 审核门槛结论（先行）

| 门槛（任务书第二阶段） | 结果 | 证据 |
|---|---|---|
| C0 审核报告已生成 | ✅ 满足 | 本文件 |
| 六项安全审核无未解决的架构级 FAIL | ❌ **不满足** | 4 项 FAIL：Refresh 并发、JWT iss/aud+生产密钥、RLS 超级用户、Tool 直接调用绕过（见 §3） |
| RLS / Celery / Agent 权限设计无明显冲突 | ❌ **不满足** | RLS 设计与真实账号权限直接冲突（F-03）；Agent 权限设计存在未封堵的绕过入口（F-04） |
| C1 实施方案明确 | ✅ 满足 | C0 §11.1 有 C1 范围 |
| 不破坏现有 MOCK 开发流程 | ⚠️ 未验证到设计层 | C0 §9.6 有设计，但 `XBORDER_AUTH_DISABLED` 与 MOCK 的组合缺真实验证 |

### **最终判定：C1 不允许启动。**

原因：存在 **4 项未解决的架构级 FAIL**。任务书明确要求"发现架构级 FAIL 停止第二阶段，只提交审核结果和修订建议"。本次**只提交审核报告 + 修订 C0 架构报告，不修改任何业务代码、不执行任何迁移、不实现 C1**。修订后的 C0 报告须重新过一次门槛审核，才能放行 C1。

> 关于任务书"七个方面"与实际条目数：任务书正文第二章至第六章列出 **6 个**具名审核项（Refresh、JWT、RLS、外键、Celery、Agent/Tool）；"七个方面"应含第一章"审核基本要求"。本报告逐项审核这 6 项（编号 A1–A6），并把整体评价单列于 §1，不臆造第七个安全维度。

---

## 1. C0 架构整体评价

**整体评价：CONDITIONAL（方向基本正确，但不能据此直接进入 C1）。**

值得肯定的部分（有真实证据）：

1. **现状取证扎实**。C0 §1 的九项审查逐条给出文件行号；本次审核抽查 `main.py:60/68/112/131/266/272/310/314/327/350/366/374`、`tools.py:95-96`、`dispatcher.py:59-61`、`settings.py:195-197`，**行号全部准确**。运行时数字（39 路由对象 / 38 唯一路径 / 0 个 `Depends` / 23 表 / 12+1 Agent / 23 工具）经本次复核一致。
2. **没有把 CORS 当认证、没有把前端权限当安全边界、没有依赖 Agent 自觉**（C0 §0.2 / §4.2 / §5.3 / §14），这三条底线守住了。
3. **三道防线的思路正确**（C0 §6.2）：API 依赖 → ORM 过滤 → PG RLS，且明确"ORM 过滤不是 RLS 的替代品"。
4. **23 表分类自洽**：A10 / B8 / C1 / D2 / E2 = 23，与 `Base.metadata` 实测一致；B 类冗余 `tenant_id` 的论证（避免逐层嵌套 policy）成立。

必须指出的问题：

- C0 把"设计写出来了"当成"可落地"。但建筑设计若不核对**当前真实数据库账号权限**、不核对**现有代码的绕过入口**，就是纸面设计。本次审核在真实环境里找到 4 个会让设计失效的硬事实（§3）。
- C0 §14 的"验收自检 7 条全绿"是**对自己流程的自检**，不是对设计安全性的审核；不能作为放行 C1 的依据。

---

## 2. 审核证据基准（真实环境）

| 取证项 | 命令/位置 | 结果 |
|---|---|---|
| C0 报告全文 | 逐节 Read，行 1–998 | 完整阅读 |
| JWT iss/aud/nbf/algorithms/alg=none | `grep -niE "\biss\b\|issuer\|签发者"` 等 | **0 命中**（`iss:20`/`aud:2` 均为 `permissions`/`audit` 的子串误命中，已逐行核对） |
| Refresh 并发方案 | `grep -ci "条件更新\|rowcount\|FOR UPDATE\|family"` | **全部 0** |
| Celery 重试/定时任务 | `grep -ci "重试\|定时任务"` | **全部 0** |
| 级联删除 | grep "级联" | **0** |
| 应用数据库账号权限 | `select rolname,rolsuper,rolbypassrls from pg_roles where rolname=current_user` | `('postgres', True, True)` — 超级用户 + 绕过 RLS |
| 数据库 owner | `select datname, pg_get_userbyid(datdba)` | `('xborder', 'postgres')` |
| 当前 RLS 状态 | `pg_class.relrowsecurity` / `pg_policies` | 0 表启用 / 0 policy |
| 绕过 `session_scope` 的直连 | `grep -rn "get_engine()\|create_engine("` | 12 处（bootstrap 4、session 自身 4、dispatcher 1、脚本 3） |
| 工具函数直接调用 | `from app.agents.tools import get_business_overview; get_business_overview(window=1)` | **成功返回 15 个键**，完全绕过 registry |
| 权限代码是否存在 | `grep -rn "AuthContext\|required_permission\|require_permission" app/` | 0 命中（全为待实现） |
| 认证依赖 | `importlib.util.find_spec` | `jwt/bcrypt/passlib/cryptography` 已装，**`argon2` 缺失**；`requirements.txt` 未声明任何认证依赖 |

---

## 3. 七方面详细审核结果

### A1. Refresh Token 安全性 —— `FAIL`

对应 C0 章节：§3.1（选型表）、§3.2（架构图）、§3.3（`sessions` 表）、§3.4（Refresh 流程）、§10.1（认证测试）。
对应代码/数据位置：`app/api/main.py`（当前无 `/api/auth/*`）；`models.py` 无 `sessions` 表（全为待实现）。

| 审核点 | 状态 | 证据与判断 |
|---|---|---|
| 安全随机数生成机制 | CONDITIONAL | C0 §3.1 仅写"不透明随机串 + 库内 SHA-256 摘要"，**未指定 `secrets.token_urlsafe(32)` 或 CSPRNG 来源**。方向对，规格缺失。 |
| 只存 SHA-256 | PASS | §3.1/§3.2/§3.4 三处明确"仅存 SHA-256 / 库内只存 SHA-256(key)"。 |
| Refresh 轮换 | PASS | §3.4 "轮换新 refresh 并更新哈希"。 |
| 旧 Token 刷新后立即撤销 | CONDITIONAL | §3.4 靠"更新哈希"使旧 token 失效，**未明确旧记录的 `revoked` 标记时机**。 |
| 已撤销 Token 重复使用检测 | PASS | §3.4 "若命中已撤销记录则判定为令牌重用，撤销该用户全部会话"。 |
| 令牌族撤销 | CONDITIONAL | C0 无 `family_id`/令牌族概念，只有"撤销该用户全部会话"。是"按用户全撤"，不是"按族撤销"；作为等效可保留，但需明确。 |
| 单设备退出 | PASS | §3.4 `sessions.revoked=True` + 当前 access `jti` 入 denylist。 |
| 全部设备退出 | CONDITIONAL | §3.4 只在"重用检测"里提到全撤，**没有独立的"登出所有设备"接口/流程**。任务书 C1 范围明确要求多设备会话管理。 |
| **并发刷新（重点）** | **FAIL** | §3.4 的流程是 `查 sessions.refresh_hash → 判定 → 轮换并更新哈希`，典型 **read-then-write**。`grep "条件更新/rowcount/FOR UPDATE" = 0`。两个并发请求会同时读到同一有效 hash、各自签发新 token、各自更新哈希：先写者成功但客户端拿到的是失效 token，后写者把先写者的 token 作废，且都没有报错。任务书明确要求"同一个 Refresh Token 同时发起两个刷新请求，不能产生两个都有效的新会话"并要"明确的事务、锁或条件更新方案"——C0 **完全没有该方案**。 |
| 过期 Token / 异常会话 | CONDITIONAL | `expires_at`/`revoked` 有设计；但 `users.status=disabled`、会话被管理员吊销等异常态在 refresh 路径未处理。 |

**必须修正（架构级 F-01）**：Refresh 刷新改为**单条条件更新 + `rowcount` 判定**，与 Batch B `inventory_service` 已验证的并发写法一致：

```sql
-- 在同一事务内，先原子占位，再签发
UPDATE sessions
   SET refresh_hash = :new_hash, expires_at = :new_exp, rotated_at = now()
 WHERE id = :sid
   AND refresh_hash = :old_hash
   AND revoked = false
   AND expires_at > now();
-- rowcount == 0 → 判定为并发/重放：若该 old_hash 已不在库中且新 hash 属于同一 family，
-- 则按令牌族全撤；不要签发第二个有效会话。
```

补充要求：`sessions` 增加 `family_id`、`rotated_at`，轮换保留旧 hash 到 `token_denylist`（或 `sessions_history`）以支持族撤销检测；并发刷新测试必须用真实 PG 双连接 + `threading.Barrier`（复用 `tests/test_inventory_concurrency.py` 已被证明可行的模式），不能用 SQLite。

---

### A2. JWT 安全性 —— `FAIL`

对应 C0 章节：§3.1（选型：PyJWT/HS256）、§3.2（claims 图）、§3.4（claims 清单）、§11.2（密钥风险登记）。

| 审核点 | 状态 | 证据与判断 |
|---|---|---|
| 明确指定允许签名算法 | CONDITIONAL | §3.1/§3.4 写"HS256"，但 `grep "algorithms" = 0`。**未写出 `jwt.decode(..., algorithms=["HS256"])` 白名单**，仅在叙述中提到算法名，不构成校验设计。 |
| 拒绝 `alg=none` | NOT VERIFIED | `grep "alg=none" = 0`。设计未覆盖。**不写成 PASS**——虽然 PyJWT 传了 algorithms 白名单后默认拒绝 none，但 C0 没写出这一点，无法判定。 |
| 验证签发者 `iss` | **FAIL** | 词边界 `iss`/`issuer`/`签发者` **0 命中**。claims 清单（§3.4）无 `iss`，验证设计不存在。任务书明确要求。 |
| 验证受众 `aud` | **FAIL** | 词边界 `aud`/`audience`/`受众` **0 命中**（`aud:2` 来自 `audit`）。claims 清单无 `aud`。任务书明确要求。 |
| 验证过期 `exp` | PASS | §3.4 "15 分钟过期"，§10.1 "过期 Token → 401"。 |
| 验证签发时间 `iat` | CONDITIONAL | claims 含 `iat`，但**没有验证逻辑**（如拒绝 `iat` 在未来、防时钟回拨）。 |
| 合理处理 `nbf` | NOT VERIFIED | `grep "nbf" = 0`。设计完全未提。可接受做法是"不签发 nbf 且不校验"，但必须写明；当前是空白。 |
| 密钥轮换机制 | CONDITIONAL | §11.2 仅一句"定期轮换 + denylist"，**无 `kid`/双密钥并行/轮换窗口设计**。`token_denylist` 只能撤销单 token，不能平滑换密钥。 |
| 避免敏感信息写入 payload | PASS | claims = `sub/tenant_id/role/permissions/jti/request_id/iat/exp`，无密码、无 refresh 原文。注意：`permissions` 全量塞入导致权限变更需靠 denylist 强制失效（§3.4 自述），属于已知权衡，可接受。 |
| 安全密钥配置方式 | PASS | §11.2 "环境变量 `XBORDER_JWT_SECRET`，不落库不进日志"。 |
| **生产缺密钥拒绝启动** | **FAIL** | `grep "拒绝启动" = 0`。§9.4 只写了 `XBORDER_AUTH_DISABLED` 生产报错，**没有写 `JWT_SECRET` 缺失时拒绝启动**；反而 §3.1 的"bcrypt 可回退"式表述容易让人以为可以有默认回退值。任务书"重点要求：生产环境如果缺少 JWT 密钥，必须拒绝启动，而不是自动生成固定默认密钥"——C0 **未设计**。 |

**必须修正（架构级 F-02）**：
1. claims 增补 `iss = "xborder-api"`、`aud = "xborder-web"`；`decode` 固定 `algorithms=["HS256"], issuer=..., audience=..., options={"require": ["exp","iat","iss","aud","sub"]}`；显式写明不签发/不校验 `nbf`，或给出校验规则。
2. `Settings` 增 `jwt_secret`：`is_production and not jwt_secret` → 启动时 `ValueError`，**不生成任何默认密钥**；仅开发环境允许从 `.env` 读取；密钥长度下限 32 字节。
3. 增加 `kid` 头 + 双密钥（`current`/`previous`）轮换设计，denylist 保留到 `max(token_ttl, previous_key_window)`。

---

### A3. PostgreSQL RLS 与连接池隔离 —— `FAIL`（本次最重要）

对应 C0 章节：§6.2（三道防线）、§6.3（RLS 方案与 SQL）、§9.2（迁移）、§9.3（回滚）、§10.3（fail-closed 测试）、§11.2（风险登记）。

| 审核点 | 状态 | 证据与判断 |
|---|---|---|
| 使用 `SET LOCAL` | PASS | §6.3 `set_config('app.current_tenant_id', :tid, true)`，`true` = `is_local`，设计正确。 |
| 确保在事务内部执行 | PASS | §6.3 "只在事务内生效，与 `session_scope()` 的事务边界契合"。 |
| 业务 SQL 与上下文同事务 | CONDITIONAL | `tenant_scope` `yield s` 后用同一个 `s` 执行，设计成立；但**真实代码有 12 处绕过 `session_scope` 直连**（`bootstrap.py:101/119/258`、`session.py:94/108`、`dispatcher.py:137`、`queue_maintenance.py:47/75`、`check_schema_drift.py:140` 等）。其中 `dispatcher.py:137` 位于 **API 请求路径** `/api/queue/health` 内。C0 §11.2 只写"tenant_scope 封装所有 session"，**未逐条处置这 12 处**。 |
| 提交/回滚后清理上下文 | PASS | `SET LOCAL` 事务结束自动失效，无需手动清理。 |
| 连接池复用无残留 | PASS | `SET LOCAL` 不跨事务；理论上不会污染下一个请求。设计正确。 |
| 所有访问入口经统一 `session_scope` | CONDITIONAL | 同上 12 处直连。多数是运维/引导路径，可接受为"平台内部路径"，但 C0 未分类声明，属于设计缺口。 |
| **表所有者绕过 RLS** | PASS（设计层） | §6.3 明确写了 `ALTER TABLE ... FORCE ROW LEVEL SECURITY`——设计上覆盖了 owner 绕过。 |
| **应用账号是否 superuser / BYPASSRLS** | **FAIL** | 真实取证：`pg_roles` 中 `current_user = postgres`，`rolsuper = True`，`rolbypassrls = True`，且是库 owner。**PostgreSQL 中超级用户与 `BYPASSRLS` 角色不受 RLS 约束，即使 `FORCE ROW LEVEL SECURITY` 也无效。** C0 §6.3 讨论 BYPASSRLS 时只说"角色级不能按请求切换""迁移建议用 BYPASSRLS 角色"，**从未指出当前应用连接账号本身就是超级用户**，也没有"创建非特权应用账号"的迁移设计。结果：按 C0 建好 policy 后，应用用 postgres 连接时**所有租户隔离形同虚设**。这是架构级致命冲突。 |
| 未设置 tenant_id 默认拒绝 | PASS | §6.2/§6.3 policy 用 `current_setting('app.current_tenant_id', true)::int`；未设置返回 NULL，`tenant_id = NULL` 求值为 NULL（非 true）→ 拒绝，fail-closed 成立。 |
| 无法解析租户上下文默认拒绝 | CONDITIONAL | 未明确 `current_setting` 得到非法字符串（如 `'abc'::int` 抛错）时的处理。应让异常冒泡为 500/401，不能静默放行。 |
| 事务外执行租户 SQL 必须失败 | CONDITIONAL | `SET LOCAL` 在事务外被 PG 忽略并告警；此时 `current_setting(...,true)` 为 NULL → policy 拒绝读，INSERT 被 `WITH CHECK` 拒。行为上 fail-closed，但 C0 未写明"事务外必须失败"的显式约束与测试。 |
| 管理员跨租户独立可审计机制 | CONDITIONAL | §4.1/§6.3/§9.7 给了 `BYPASSRLS 角色` 或 `app.is_platform_admin` GUC 两条路，但**未设计独立连接、独立审计日志、GUC 防伪造（只能服务端设置）的落点**。管理员跨租户是"最高危操作"，不能只靠一个 GUC 分支。 |

**必须修正（架构级 F-03）**：
1. 新增迁移 `0006` 前置步骤：创建非特权应用角色 `xborder_app`（`NOLOGIN` → 授予 `LOGIN` 但 **NO SUPERUSER / NOBYPASSRLS**），仅授予业务表 `SELECT/INSERT/UPDATE/DELETE`，`FORCE ROW LEVEL SECURITY` 对它生效；应用 DSN 改为 `xborder_app`。**迁移/Alembic 用另一个 `xborder_migrate` 角色**，与运行时账号分离。
2. 明确"应用账号禁止 superuser/BYPASSRLS"为**启动期断言**：连接后 `select rolsuper, rolbypassrls from pg_roles where rolname=current_user`，两者任一为 true 且 `environment == production` → 拒绝启动。
3. 对 12 处 `get_engine()` 直连逐条分类：运维路径（bootstrap/drift/queue_maintenance）显式标注"平台内部，可绕过 RLS 但必须用 xborder_migrate 且记审计"；`dispatcher.py:137` 的 API 路径改为 `tenant_scope` 或移出租户数据访问。
4. 管理员跨租户改为**独立通道**：`platform_scope()` 使用 `xborder_admin` 角色（可跨租户）+ 写 `admin_audit_log`，不走业务账号的 GUC 分支。

---

### A4. 多租户外键和数据关联 —— `CONDITIONAL`

对应 C0 章节：§1.3（23 表 FK 清单）、§6.1（A/B/C/D/E 分类）、§6.2（复合 FK）、§9.2（唯一约束重建）、§13（弱关联残留风险）。

| 审核点 | 状态 | 证据与判断 |
|---|---|---|
| A/B/C/D/E 分类合理 | PASS | 逐表核对 `models.py` 行号与 FK：23 表分类自洽，统计 10+8+1+2+2=23 与运行时一致。 |
| B 类冗余 `tenant_id` 有必要 | PASS | §6.2 论证（逐表 policy 统一、避免 `EXISTS` 嵌套）成立，且 `models.py` 中 B 类确有单列 FK 可升级为复合 FK。 |
| 唯一约束正确包含 `tenant_id` | PASS | §9.2 明确 `products_sku_key → UNIQUE(tenant_id, sku)`，并对 `email/order_no/po_no/campaign_no/txn_no/refund_no/tracking_no/run_no/job_no/name` 同类处理。 |
| 外键能阻止跨租户关联 | CONDITIONAL | §6.2/§9.2 设计 `(tenant_id, 子列) → 父(tenant_id, id)`，方向正确；但**弱关联字段未纳入**：`finance_txns.ref_type/ref_id`（`models.py:405-406`）、`agent_runs.task_no`（`:438`）是非 FK 弱关联，C0 §13 自己承认"只能靠代码保证"，未给数据库级方案。 |
| 字符串业务编号的跨租户引用 | CONDITIONAL | 任务书点名"订单通过字符串、业务编号等非外键字段关联库存、财务或商品"。真实代码：`inventory_moves.ref_no`（`models.py:266`）、`inventory_reservations.ref_no`（`:247`，值为订单号）、`shipments.tracking_no`（`:281`）、`order_items.sku`（`:173`）均为字符串。C0 §6.1 #9 提到 `ref_no=订单号` 但**未评估其跨租户引用风险**，只靠 `product_id` 继承租户。A 租户可用 B 的订单号写 `ref_no`，虽不改库存数量，但污染审计与对账。 |
| 关联查询跨租户泄漏 | CONDITIONAL | §6.2 的 ORM 过滤 + RLS 覆盖有 `tenant_id` 的表；弱关联表因无 tenant_id 约束仍有理论泄漏面。 |
| 级联删除误删其他租户 | NOT VERIFIED | `grep "级联" = 0`，C0 **完全未讨论** `ON DELETE CASCADE` 风险。真实 `models.py` 当前未声明 `ondelete`（默认 NO ACTION），但迁移改造复合 FK 时必须明确"禁止跨租户级联删除"。**不写成 PASS**。 |
| 历史数据迁移归属 | PASS | §9.2 `tenant_id INTEGER NOT NULL DEFAULT 1`，2952 订单等历史全部归默认租户，不删除数据。 |

**必须修正（架构级 F-05）**：为 `finance_txns`/`agent_runs` 增加 `(tenant_id, ref_type, ref_id)` 与 `(tenant_id, task_no)` 的校验触发器或改为显式复合 FK；对字符串业务编号增加"编码内嵌租户前缀"或 `(tenant_id, ref_no)` 复合唯一约束；迁移设计补充"复合 FK 一律 `ON DELETE RESTRICT`，禁止 CASCADE 跨租户传播"的显式规则与测试。

---

### A5. Celery 后台任务安全 —— `CONDITIONAL`

对应 C0 章节：§1.7（现状）、§8.1–§8.4（上下文传递/权限映射/撤销）、§9.5（旧脚本）、§11.2（风险登记）。
对应代码位置：`app/queue/dispatcher.py:40-65`、`app/queue/tasks.py:23-90`、`app/queue/jobstore.py:34-108`、`app/db/models.py:457-483`（`task_jobs`）。

| 审核点 | 状态 | 证据与判断 |
|---|---|---|
| 创建任务绑定 `tenant_id` | PASS | §8.2 `jobstore.create_job(..., auth_json={user_id, tenant_id, ...})`，设计有。 |
| 绑定合法发起用户/系统身份 | PASS | §8.2 `source` 字段区分 `jwt/api_key/system`；§9.5 脚本用 API Key。 |
| worker 重新验证任务身份 | CONDITIONAL | §8.3 "worker 侧复核权限"，但**只复核权限点、不复核身份是否仍有效**（用户是否 disabled、session 是否 revoked）。快照 `auth_json` 提交后永久有效。 |
| 阻止伪造 `tenant_id` | CONDITIONAL | §8.2 身份来自服务端 ctx 而非消息体，方向对；但 `params` 仍用户可控（如 `product_id`），worker 未校验 params 内 ID 是否属于 `auth_json.tenant_id`。 |
| 避免过期/已撤销身份执行敏感任务 | CONDITIONAL | 设计缺"执行前查 `users.status` + `sessions.revoked` + token 有效期"的步骤。任务书明确要求。 |
| **任务重试保留上下文** | **NOT VERIFIED** | `grep "重试" = 0`。C0 完全未提 Celery `retry`/`autoretry_for` 时 `auth_json` 如何复用。**不写成 PASS**。 |
| **定时任务独立系统身份** | **NOT VERIFIED** | `grep "定时任务" = 0`。无 beat/periodic task 设计，无独立 system 身份。 |
| 防止后台任务绕过 RLS | PASS | §8.2 worker `with tenant_scope(ctx.tenant_id)` + `set_current_context(ctx)`，设计覆盖。 |
| 任务执行审计记录 | CONDITIONAL | `task_jobs` 记录 status/worker/result，但无"谁以何身份在何时执行了什么"的独立审计日志；`auth_json` 是身份快照，不是执行审计。 |

**必须修正**：补"执行前身份复核"步骤（查 `user.status`/`session.revoked`/`auth_time` 上限，失败则 `mark_finished(failed)` 且不执行 `_dispatch`）；补 `params` 内资源 ID 的租户归属校验；为 `retry`/`beat` 明确规定从 `task_jobs.auth_json` 恢复上下文并刷新身份，定时任务使用固定 `system` 身份且只授予显式白名单权限；增加 `task_audit_log`。

---

### A6. Agent / Tool 权限安全 —— `FAIL`

对应 C0 章节：§1.4/§1.5/§1.6（现状）、§5.1–§5.4（AuthContext/传递/硬约束/敏感操作）、§11.2（风险登记）。
对应代码位置：`app/agents/base.py:30-32,96-106,118-145`、`app/agents/tools.py:15-39,95-96,105-267`、`app/agents/master.py:126-153`、`app/api/main.py:266-277`。

| 审核点 | 状态 | 证据与判断 |
|---|---|---|
| ContextVar 生命周期 | CONDITIONAL | §5.1/§5.2 说 run 内 set/reset，方向正确；但未写 `try/finally` 保证、`token` 管理细节（Batch A 的 `_ACTIVE_CALLS` 已有 `set/reset(token)` 先例可复用）。 |
| 异步任务/线程池上下文传播 | CONDITIONAL | §11.2 风险登记称"Batch A 已验证同线程隔离"。但 FastAPI 同步路由运行在 AnyIO 线程池，依赖与路由同线程时可用；**agent 内部若再起线程则 ContextVar 丢失**。C0 未给出 `copy_context().run()` 方案，也未禁止 agent 内起线程。 |
| 并发 Agent 共享错误身份 | CONDITIONAL | 机制与 `_ACTIVE_CALLS` 同源，合理；但 C0 §10 的测试方案**没有并发身份串台用例**（只有工具记录隔离测试），无法证明"A 的请求不会拿到 B 的 AuthContext"。 |
| Tool 自行检查权限 | PASS（设计层） | §5.2 `registry.call()` 校验 `required_permission`、白名单默认拒绝（§4.2）。 |
| Agent 绕过 Tool 权限 | PASS（设计层） | §5.3 三道硬约束把校验放在 registry/数据层，不靠 prompt。 |
| **直接调用工具函数的绕过入口** | **FAIL** | 真实取证：`from app.agents.tools import get_business_overview; get_business_overview(window=1)` **成功返回 15 个键**。`@registry.tool` 装饰器（`tools.py:77-81`）**返回原函数**，23 个工具都是模块级公开函数，任何代码（包括 Agent `execute()`、脚本、第三方 import）都能直接调用，**完全绕过 `registry.call` 的权限校验**。C0 §1.5/§5.3 只设计了"registry.call 强制带 ctx"，**没有识别这个绕过入口**。任务书明确要求"是否存在直接调用工具函数的绕过入口"——答案是存在，且设计未封堵。这是架构级 FAIL。 |
| 未注册工具执行敏感操作 | CONDITIONAL | registry 白名单保证未注册工具不可经 registry 调用；但直接 `from app.services import analytics; analytics.pnl()` 同样绕过。需把"服务层直连"纳入同一治理。 |
| 系统级/租户级工具边界 | PASS（设计层） | §5.4 六类敏感操作 + §9.5 `system` 上下文禁止 `data_mode:switch/credential:manage/task:seed`，边界清楚。 |

**必须修正（架构级 F-04）**：
1. `@registry.tool` 装饰器改为**返回代理对象**（或把原函数改为模块私有 `_impl`，registry 内只暴露 `registry.call`），使 `tools.get_pnl(...)` 调用必然经过权限校验；用测试断言"模块级直接调用抛 `PermissionError`"。
2. 所有 `app/services/*` 的直接 import 调用纳入治理：敏感服务入口加 `ctx` 必填参数，缺失即拒绝。
3. 补并发身份测试：复用 PG 双连接 + `threading.Barrier`，两线程各带不同 `AuthContext` 调 `agent.run()`，断言工具调用记录的 `tenant_id` 不串台。

---

## 4. 发现的问题与风险等级汇总

| 编号 | 问题 | 审核项 | 等级 | 原报告章节 | 真实证据 |
|---|---|---|---|---|---|
| F-01 | Refresh 并发刷新无事务/锁/条件更新方案 | A1 | **架构级 FAIL / 高** | §3.4 | `grep "条件更新/rowcount/FOR UPDATE" = 0` |
| F-02 | JWT 无 `iss`/`aud` 验证；生产缺密钥不拒绝启动 | A2 | **架构级 FAIL / 高** | §3.1/§3.4/§9.4 | 词边界 grep 0；"拒绝启动" 0 |
| F-03 | 应用账号是超级用户+BYPASSRLS，RLS 设计失效 | A3 | **架构级 FAIL / 极高** | §6.2/§6.3/§9.2 | `pg_roles: ('postgres', True, True)` |
| F-04 | 工具函数可直接 import 调用，绕过权限校验 | A6 | **架构级 FAIL / 高** | §1.5/§5.3 | 直接调用 `get_business_overview()` 成功 |
| F-05 | 弱关联/字符串业务编号无租户约束；级联删除未设计 | A4 | CONDITIONAL / 中高 | §6.1/§13 | `models.py:405-406,438,247,266,281`；"级联" 0 |
| F-06 | Celery 身份快照不复核失效；重试/定时任务未设计 | A5 | CONDITIONAL / 中高 | §8.2-§8.4 | "重试/定时任务" 0 |
| F-07 | 12 处绕过 `session_scope` 直连未分类处置 | A3 | CONDITIONAL / 中 | §11.2 | grep 结果 12 处，含 API 路径 `dispatcher.py:137` |
| F-08 | 并发 Agent 身份串台缺测试；ContextVar 传播未明确 | A6 | CONDITIONAL / 中 | §5.1/§10 | §10 测试方案无并发身份用例 |
| F-09 | `argon2` 未安装且 `requirements.txt` 未声明认证依赖 | A2/C1 前置 | CONDITIONAL / 中 | §3.1/§12.2 | `find_spec('argon2')=None` |
| F-10 | 管理员跨租户通道未设计独立账号与审计 | A3 | CONDITIONAL / 中高 | §4.1/§6.3/§9.7 | 仅 GUC 分支，无独立连接/日志 |

---

## 5. 必须修正的架构问题（修 C0 报告，不动业务代码）

按优先级，本轮已在 `docs/PHASE2_BATCH_C0_ARCHITECTURE.md` 中修订以下内容（新增 §15）：

1. **F-03 最高优先**：非特权应用角色 + 启动期权限断言 + 管理员独立通道 + 12 处直连分类。
2. **F-01**：Refresh 条件更新（rowcount）+ 令牌族 + 并发测试方案。
3. **F-02**：`iss`/`aud`/`algorithms` 白名单/生产密钥拒绝启动/密钥轮换。
4. **F-04**：工具代理化 + 服务层入口治理 + 并发身份测试。
5. F-05/F-06/F-07/F-08/F-09/F-10 按 CONDITIONAL 项补设计说明与前置条件。

修订只改文档。修订后 C0 报告版本号标记 v2，审核结论需要在**重新审核**后更新——本报告的 FAIL 状态是对 v1 的审核结果，不因修订自动变 PASS。

---

## 6. 可以保留的架构设计

| 设计 | 理由 |
|---|---|
| 三道防线（API 依赖 / ORM 过滤 / RLS）分层 | 方向正确，RLS 作为最后一道 fail-closed |
| 23 表 A/B/C/D/E 分类与 B 类冗余 `tenant_id` | 实测自洽，论证成立 |
| Refresh 只存 SHA-256、轮换、重用检测、按用户全撤 | 除并发外的基本安全属性齐备 |
| JWT 用环境变量密钥、不写 payload 敏感信息、15min 短 TTL | 可接受 |
| 不引入外部 IdP / Redis 会话 / 微服务 | 符合项目规模与任务书约束 |
| CORS 只作浏览器侧补充，不作为认证 | 底线正确 |
| 前端权限只作体验，后端默认拒绝 | 底线正确 |
| 不靠 LLM prompt 约束 Agent | 底线正确 |
| 历史数据归默认租户、不删数据、Alembic 迁移 | 符合 Batch A/B 已建立的安全惯例 |
| 旧脚本用 API Key / system 上下文 | 方向正确，需补身份失效校验 |

---

## 7. C1 是否允许启动

**不允许。** 判定依据：

- 任务书："如果存在架构级 FAIL，停止第二阶段，只提交审核结果和修订建议。"
- 本次发现 **4 项架构级 FAIL**（F-01 / F-02 / F-03 / F-04），其中 F-03（超级用户使 RLS 失效）是"设计与真实环境直接冲突"，F-04（工具绕过）是"权限体系可被直接绕过"。
- 即使 C1 只做认证、不碰 RLS，F-01（Refresh 并发）和 F-02（JWT iss/aud + 生产密钥）**本身就是 C1 的核心交付内容**，带着 FAIL 的方案实施等于直接把缺陷写进生产代码。

**本阶段实际动作**：只新增本审核报告 + 修订 C0 架构报告；**未创建任何 `app/auth/*` 文件、未写任何认证代码、未执行任何迁移、未运行任何 C1 测试**。数据库保持 `0004_domain_check_constraints`、28 表、0 policy、0 认证表。

---

## 8. C1 开发前置条件（全部满足后需重新审核）

| # | 前置条件 | 对应 FAIL | 验证方式 |
|---|---|---|---|
| 1 | C0 v2（含 §15 修订）重新审核，F-01～F-04 的设计方案被确认可落地 | 全部 | 新一轮审核报告 |
| 2 | Refresh 条件更新 + 令牌族 + PG 双连接并发刷新测试设计写入 C0 | F-01 | 文档 + 测试用例清单 |
| 3 | `iss`/`aud`/`algorithms` 白名单、生产缺密钥拒绝启动、密钥轮换写入 C0 | F-02 | 文档 + `Settings` 设计 |
| 4 | 非特权应用角色 `xborder_app` 迁移设计 + 启动期 `rolsuper/rolbypassrls` 断言 | F-03 | 文档 + 迁移步骤 |
| 5 | 工具代理化（直接调用必须被拒）设计写入 C0 | F-04 | 文档 + 测试断言 |
| 6 | `argon2-cffi` 加入 `requirements.txt`（或明确用已装的 bcrypt 并说明取舍） | F-09 | 依赖清单 |
| 7 | Celery 身份复核/重试/定时任务/审计补齐设计 | F-06 | 文档 |
| 8 | 保留现有 113 测试与 MOCK 流程的兼容方案经复核 | 门槛 4 | 复核 C0 §9.6 |

> 前置条件 1 是总闸：修订后的 C0 必须由审核方重新确认，不能由实施方自行判定通过。

---

## 9. 本阶段边界自检

| 约束 | 状态 | 证据 |
|---|---|---|
| 完整阅读 C0 报告 | ✅ | 逐节 Read 行 1–998，引用了 §3.4/§6.3/§8.2 等细节 |
| 对照真实代码/数据库取证 | ✅ | pg_roles / grep / 直接调用实验，结果见 §2 |
| 每个审核项只用四种状态 | ✅ | A1 FAIL、A2 FAIL、A3 FAIL、A4 CONDITIONAL、A5 CONDITIONAL、A6 FAIL；子项含 PASS/CONDITIONAL/FAIL/NOT VERIFIED |
| 不把 NOT VERIFIED 写成 PASS | ✅ | `alg=none`、`nbf`、Celery 重试/定时任务、级联删除均标 NOT VERIFIED |
| 每项标注原报告章节 | ✅ | A1–A6 逐项列出 |
| 每项标注实际代码位置 | ✅ | A1–A6 逐项列出，§2 有真实命令输出 |
| 发现问题只修订架构报告，不修改业务代码 | ✅ | 仅新增本报告 + 修订 C0 文档；`app/` 未动 |
| 不执行数据库迁移 | ✅ | 真实库仍 `0004`，0 policy，0 认证表 |
| 架构级 FAIL 时停止 C1 | ✅ | 未启动 C1，未写认证代码 |

---

*本报告的 FAIL 是对 C0 v1 的审核判定。修订 C0 报告不自动改变这些判定；放行 C1 需要重新审核。*
