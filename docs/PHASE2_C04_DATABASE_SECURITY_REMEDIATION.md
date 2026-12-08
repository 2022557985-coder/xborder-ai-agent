# C0.4 阶段 B：PostgreSQL 身份与权限整改报告

日期：2026-11-29
状态：**PASS**（阶段闸门）
范围：Alembic 账号、生产 fail-closed、认证表最小权限、业务表 owner 迁移方案。

---

## 1. Alembic 使用独立迁移账号

### 1.1 修改

- `config/settings.py`：新增 `migrate_db_url`，默认沿用 `db_url` 的 host/port/dbname，用户换成 `xborder_migrate`；可显式 `XBORDER_MIGRATE_DB_URL` 覆盖。
- `app/db/bootstrap.py:82`：`_alembic_config()` 改用 `get_settings().migrate_db_url`。
- `migrations/env.py:45`：回退 URL 改用 `get_settings().migrate_db_url`。
- `app/db/session.py`：新增 `get_migration_engine()`；`init_db(drop=True)` 与 `reset_database_and_seed()` 改用它。
- `app/db/bootstrap.py`：`bootstrap_database()` 在生产环境要求显式配置 `XBORDER_MIGRATE_DB_URL`，否则抛 `BootstrapError`。

### 1.2 真实验证

```text
get_engine().url     = postgresql+psycopg://xborder_app@127.0.0.1:5433/xborder
get_migration_engine().url = postgresql+psycopg://xborder_migrate@127.0.0.1:5433/xborder
alembic sqlalchemy.url = postgresql+psycopg://xborder_migrate@127.0.0.1:5433/xborder
xborder_migrate 属性 (rolsuper, rolbypassrls, rolc createdb, rolcreaterole) = (False, False, False, False)
```

应用连接池与迁移连接已分离；迁移账号无超级用户/BYPASSRLS。没有把 postgres 改名充当迁移账号。

---

## 2. 生产环境 fail-closed

新增 `app/db/identity.py::assert_environment_database()`：

- 生产 + 非 PostgreSQL → `DatabaseIdentityError`，拒绝启动；
- `assert_app_database_identity()` 在生产环境不再返回 `skipped=True`；
- API lifespan 最先调用环境断言，再执行 bootstrap；
- 环境判断来自部署环境变量 `XBORDER_ENV`，不受请求参数影响。

`scripts/c04_startup_matrix.py` 用独立子进程执行四种场景：

```text
[PASS] production_postgres_allowed      expect_start=True  started=True  rc=0
[PASS] production_sqlite_rejected       expect_start=False started=False rc=1
       DatabaseIdentityError: 生产环境禁止使用 SQLite
[PASS] production_postgres_user_rejected expect_start=False started=False rc=1
       DatabaseIdentityError: 业务连接账号是 superuser / BYPASSRLS / owner / postgres
[PASS] test_sqlite_allowed              expect_start=True  started=True  rc=0
```

测试环境 SQLite 仍按原配置工作；生产环境 SQLite 与 postgres 业务连接均被拒绝。

---

## 3. 认证表最小权限

脚本：`scripts/c04_restrict_auth_privileges.py`（只改权限，不改数据/owner）。

真实 SQL 结果（`has_table_privilege('xborder_app', ...)`）：

| 表 | SELECT | INSERT | UPDATE | DELETE | TRUNCATE |
|---|---|---|---|---|---|
| auth_users | True | True | False | False | False |
| auth_sessions | True | True | True | False | False |
| auth_token_history | True | True | False | False | False |

业务理由：

- `auth_users`：注册写入、登录读取；不允许应用直接改角色或删用户。
- `auth_sessions`：Refresh 轮换必须 UPDATE；禁止 DELETE，撤销走受控 UPDATE。
- `auth_token_history`：只追加与读取，禁止 UPDATE/DELETE。
- 全局 DEFAULT PRIVILEGES 去掉 DELETE，避免未来新表自动获得删除权。

迁移账号 `xborder_migrate` 被授予三张认证表的 SELECT/INSERT/UPDATE/DELETE 与 `alembic_version` 的 SELECT，以承担迁移与清理职责。

回归：`tests/test_c04_refresh.py` 16 passed（Refresh 事务未被权限收紧破坏）；测试与并发脚本的清理改用迁移连接。

---

## 4. 业务表 owner 迁移方案（未执行）

本任务不批量修改业务表 owner。当前 61 个对象（28 表 + 27 序列 + 3 认证表 + 其他）owner 仍为 postgres。

方案要点（单独评审后执行）：

1. **对象范围**：`public` 下的业务表、序列、视图；排除 Celery/kombu 运行时表。
2. **目标 owner**：`xborder_migrate`（或未来引入的 `xborder_owner` 角色），应用账号永不拥有表。
3. **序列与函数**：同步 `ALTER SEQUENCE ... OWNER TO`；迁移账号需 USAGE/SELECT，应用账号保留 USAGE/SELECT。
4. **Alembic 兼容性**：迁移账号成为 owner 后才能 ALTER 存量表；迁移前后验证 revision 与结构一致。
5. **RLS/FORCE**：owner 默认绕过 RLS；切换 owner 后所有业务表必须 `ALTER TABLE ... ENABLE ROW LEVEL SECURITY; FORCE ROW LEVEL SECURITY;`，否则新 owner 可绕过。
6. **回滚**：记录迁移前 owner 列表到 JSON；回滚脚本按清单恢复；保留逻辑备份 `data/_c03_backup/xborder_pre_c03.dump`。
7. **数据影响**：仅改元数据 owner，不改行数据；执行前后跑 13/13 对账与数据基线比对。
8. **窗口**：低峰期维护窗口执行，先隔离库演练。

本次只形成方案，未执行任何所有权转移。

---

## 5. 修改文件清单

| 文件 | 变更 |
|---|---|
| `config/settings.py` | `migrate_db_url`、`is_test_environment` |
| `app/db/session.py` | `get_migration_engine()`，drop/reset 走迁移连接 |
| `app/db/bootstrap.py` | Alembic URL 改迁移账号；生产强制显式迁移 URL |
| `migrations/env.py` | URL 回退改迁移账号 |
| `app/db/identity.py` | 环境断言；生产跳过分支移除 |
| `app/api/main.py` | lifespan 先做环境断言；health 暴露 environment_db |
| `scripts/c04_restrict_auth_privileges.py` | 权限收紧脚本 |
| `scripts/c04_startup_matrix.py` | 四场景启动矩阵 |
| `tests/test_c04_refresh.py`、`scripts/c03_refresh_concurrency.py` | 清理改走迁移连接 |

---

## 6. 未验证 / 限制

1. 生产真实部署账号（密码、证书、连接池参数）未验证；本机使用 trust 连接。
2. `xborder_migrate` 仍不能 ALTER 存量表（owner 是 postgres）；所有权转移未执行。
3. 迁移账号密码/密钥管理由部署环境负责，本项目未定义。
4. 生产启动矩阵在 localhost 子进程执行，未覆盖容器/K8s 部署差异。

---

## 7. 阶段闸门

- Alembic 独立迁移账号：**PASS**
- 生产 SQLite 拒绝启动：**PASS**
- postgres 业务连接拒绝启动：**PASS**
- 认证表最小权限且 Refresh 不破坏：**PASS**
- owner 迁移方案：**已形成，未执行（符合任务要求）**

**阶段 B PASS，允许进入阶段 C。**
