# C0.3 阶段 C 报告：真实环境安全验证与回归

日期：2026-11-29
范围：C0.3 阶段 C（12 项强制验证 + 全量回归 + 迁移三态）
结论：**阶段 C 闸门 PASS**。**C1 仍未获批**，须提交独立审核。

---

## 1. 12 项强制验证总表

| # | 验证项 | 方法 | 结果 |
|---|---|---|---|
| 1 | PostgreSQL 角色权限检查 | `scripts/c03_grant_runtime_privileges.py` 查 `pg_roles` | PASS |
| 2 | 非特权应用账号连接测试 | `xborder_app` 直连 PG 读 orders=2952、DDL 被拒 | PASS |
| 3 | 启动权限断言失败测试 | `tests/test_c03_database_identity.py`（postgres 引擎被 `DatabaseIdentityError` 拒绝；API lifespan 阻断） | PASS |
| 4 | RLS 实际隔离测试 | `scripts/c03_rls_lab.py --reset`，真实 PG + 真实非特权账号，8/8 | PASS |
| 5 | Tool 直接 import 绕过测试 | `from app.agents.tools import get_business_overview; get_business_overview(window=1)` → `ToolPermissionError` | PASS |
| 6 | Tool 未认证调用测试 | `registry.call("get_business_overview", window=1)` 被拒 | PASS |
| 7 | Tool 权限不足测试 | 只有 `product:read` 时调 analytics 工具被拒 | PASS |
| 8 | JWT 负向测试 | 篡改/错签/过期/错 issuer/错 audience/alg=none/HS512 全拒 | PASS |
| 9 | Refresh Token 并发测试 | 真实 PG 双线程 Barrier，1 成功 1 重放拒绝 | PASS |
| 10 | Refresh Token 重放测试 | 旧 token 再用 → 撤销整个 family（含新 token） | PASS |
| 11 | 多设备会话隔离测试 | 两个 family 独立轮换；单设备/全部设备退出 | PASS |
| 12 | 原有 113 项测试回归 | 全量 pytest 148 passed（原 113 + 新增 35） | PASS |

所有 FAIL 项数为 0。没有用 Mock 或 SQLite 替代 PostgreSQL 并发/RLS 证据。

---

## 2. 关键证据摘录

### 2.1 角色权限（真实 pg_roles）

```text
xborder_app:     superuser=False bypassrls=False createdb=False createrole=False
xborder_migrate: superuser=False bypassrls=False createdb=False createrole=False
xborder_admin:   superuser=False bypassrls=False createdb=False createrole=False
owner 分布: [['postgres', 55]]   # 所有权未变更
xborder_app DDL -> InsufficientPrivilege
xborder_admin nextval -> InsufficientPrivilege
```

### 2.2 启动闸门

```text
应用连接身份: user=xborder_app, owned_business_tables=0, privileged_memberships=0, ok=True
postgres 连接断言: DatabaseIdentityError（superuser / BYPASSRLS / owner / postgres 四项违规）
真实 API: /api/health -> status=ok, db_user=xborder_app, violations=[]
生产缺密钥: STARTUP_REJECTED AuthConfigurationError
   "生产环境缺少必需密钥：XBORDER_JWT_SECRET, XBORDER_CONTEXT_SECRET"
```

生产缺密钥验证在独立子进程中执行，SQLAlchemy 跑完 0001→0005 建表后仍在 lifespan 被拦住，
说明"空库能建表"不等于"能带病启动"。

### 2.3 RLS 隔离（隔离库）

```text
app_no_context_denied               PASS  读到 0 行
app_tenant_isolation                PASS  tenant=1/2 各 1 行
reset_context_no_residue            PASS  1 -> 0
superuser_bypasses_rls              PASS  postgres 读到 2 行
owner_bypasses_rls_without_force    PASS  owner 读到 2 行
force_rls_binds_owner               PASS  FORCE 后 owner 0 行
force_rls_owner_scoped              PASS  FORCE 后 owner tenant=1 读 1 行
roles_not_privileged                PASS
结果 8/8 -> data/_c03_backup/rls_lab_results.json
```

### 2.4 Tool 安全边界

```text
直接 import 调用:  ToolPermissionError 工具 get_business_overview 拒绝未认证调用
未认证 registry:   ToolPermissionError
权限不足:          ToolPermissionError 需要 analytics:read
伪造签名:          拒绝
未知权限 ToolSpec: 默认拒绝
授权调用:          返回真实经营数据（正常业务功能未被破坏）
```

### 2.5 JWT / Refresh

```text
JWT 10 项负向/正向测试全部 PASS
Argon2id 6 项测试全部 PASS
Refresh 生命周期 6 项全部 PASS（真实 PG）
并发实验 data/_c03_backup/refresh_concurrency.json:
  thread 1 -> ok, thread 0 -> RefreshReplayError
  final_sessions [{revoked: true, reason: "replay"}]
  checks: at_most_one_winner / replay_detected / whole_family_revoked / history_recorded 全 true
  result: PASS
```

---

## 3. 迁移三态验证

| 场景 | 方法 | 结果 |
|---|---|---|
| 全新 PostgreSQL 库 | 新建 `xborder_c03_fresh`，`alembic upgrade head` | 0001→0002→0003→0004→0005 全执行；27 表（26 ORM + alembic_version）；revision=`0005_auth_security` |
| 重复升级 | 同一新库再跑一次 `upgrade head` | 无新迁移，不报错 |
| 存量库升级 | 真实 `xborder` 库从 `0004` 升到 `0005` | `action=upgraded`，三张认证表创建，历史业务数据未改 |
| 结构一致性 | `scripts/check_schema_drift.py` | ORM 26 表，表/列/类型/nullable/默认值/CHECK 全部对齐 |
| 临时库清理 | drop `xborder_c03_fresh`、删除生产缺密钥测试用 SQLite 文件 | 完成 |

---

## 4. 全量回归与数据保护

```text
$ python -m pytest -q
148 passed in 70.46s
  原 113 项 + 阶段 A 13 项 + 阶段 B 22 项
```

```text
13 项对账: 13/13 PASS
check_schema_drift.py: 结构一致
数据基线: counts_equal=True, sums_equal=True
  products=500, orders=2952, order_items=2952, inventory=40,
  inventory_moves=3155, finance_txns=11898, refunds=161,
  customers=2000, suppliers=50
  orders.sum(total_amount)=1761389.1000
  finance_txns.sum(amount_usd)=247695.4100
  inventory.sum(on_hand)=1970
```

保护动作核对：

- 未删除 Docker volume；
- 未重建或清空 `xborder` 业务库；
- 未修改历史订单、库存、财务数据；
- 未执行真实 LIVE 店铺操作；
- 未撤销现有账号权限、未改业务表 owner；
- 逻辑备份保留在 `data/_c03_backup/xborder_pre_c03.dump`（682K）。

---

## 5. 完成的三份阶段报告

| 文件 | 内容 |
|---|---|
| `docs/PHASE2_C03_SECURITY_FOUNDATION_REPORT.md` | 阶段 A：数据库角色 / RLS / Tool 边界 |
| `docs/PHASE2_C04_AUTH_CORE_REPORT.md` | 阶段 B：JWT / Refresh / Argon2id / 迁移 |
| `docs/PHASE2_C05_SECURITY_VALIDATION_REPORT.md` | 阶段 C：本报告，12 项验证 + 全量回归 |

---

## 6. 剩余风险与未验证事项

1. **业务表没有 `tenant_id`，真实业务 RLS 未启用**。隔离库证明机制与账号边界正确，不代表数据已多租户隔离。
2. **API 路由仍无认证依赖**。生产环境下 Agent 路径会 fail-closed；这是有意设计，C1 必须注入 JWT → ToolContext。
3. **没有注册/登录/刷新 HTTP 接口**。底层函数已验证，但系统对外未提供认证入口。
4. **JWT 无密钥轮换（kid）**；生产密钥需由运维配置，本项目不生成或保存密钥。
5. **Celery 任务身份上下文未传递**；后台任务仍可能绕过调用者身份。
6. **存量表 owner 仍为 postgres**；`xborder_migrate` 可建新对象但不能 ALTER 存量表，所有权转移需单独评审。
7. **Refresh Token 会话表的过期清理未实现**（无定期 purge 任务）。
8. **生产环境的 JWT/Context 密钥真实性未验证**：本机只做了缺密钥拒绝与开发随机密钥验证。

---

## 7. 最终判定

- 阶段 A：**PASS**
- 阶段 B：**PASS**
- 阶段 C：**PASS**
- 12 项强制验证：**12/12 PASS**
- 全量回归：**148 passed**
- 架构级 FAIL：**0**
- 数据库版本：`0005_auth_security`（迁移前 `0004_domain_check_constraints`）
- 是否修改业务表结构：只新增 3 张认证表，未改历史表
- 是否修改历史业务数据：**否**
- 是否执行 Docker volume / 清库操作：**否**

**C0.3 三个阶段全部完成。**

**C1 放行结论：未批准。** 本任务建立了身份与权限的底层基础设施，但认证 API、
RBAC 路由改造、多租户 RLS、Celery 身份链仍未实施；按任务书要求，C1 必须另行提交独立审核。
