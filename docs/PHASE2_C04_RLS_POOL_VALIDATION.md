# C0.4 阶段 C：RLS 与连接池验证报告

日期：2026-11-29
状态：**PASS**（阶段闸门）
范围：隔离 PostgreSQL 库、真实 `xborder_app` 账号、真实 SQLAlchemy QueuePool。

---

## 1. 实验环境

脚本：`scripts/c04_rls_pool_lab.py`
证据：`data/_c03_backup/rls_pool_validation.json`

- 隔离数据库：`xborder_c04_rls`（脚本创建并在结束时删除，不碰业务库）
- 连接账号：`xborder_app`（`rolsuper=false`、`rolbypassrls=false`）
- 连接池：SQLAlchemy `QueuePool(pool_size=1, max_overflow=0, pool_pre_ping=True)`
- 表：`tenant_docs(id, tenant_id, body)`，owner=postgres，启用 RLS + tenant policy
- 上下文设置：`select set_config('app.current_tenant_id', :t, true)`（`SET LOCAL` 语义，事务内生效）

---

## 2. 结果

| # | 检查项 | 结果 | 实测值 |
|---|---|---|---|
| 1 | 同一连接池连续不同租户请求 | PASS | tenant1=`['t1-secret']`，tenant2=`['t2-secret']` |
| 2 | 事务正常提交后上下文清理 | PASS | 提交后无 tenant 读到 `[]` |
| 3 | 同一物理连接被不同租户复用 | PASS | 连续 checkout 的 dbapi id 三次相同 |
| 4 | 事务异常回滚后上下文清理 | PASS | 回滚前 `['t1-secret']`，回滚后 `[]` |
| 5 | 数据库异常（连接失效）后池回收 | PASS | `invalidate()` 后新连接读到 `[]` |
| 6 | `SET LOCAL` 事务结束后不残留 | PASS | 事务内 `['t2-secret']`，事务后 `[]` |
| 7 | 未设置 tenant_id 默认拒绝 | PASS | 读到 `[]` |

合计 **7/7 PASS**。

关键输出：

```text
[PASS] pool_different_tenants: tenant1=['t1-secret'], tenant2=['t2-secret']
[PASS] commit_context_cleaned: 提交后无 tenant 读到 []
[PASS] same_pool_connection_reused: 连续 checkout 的 dbapi 连接 id: [2997932420752, ...]（三次相同）
[PASS] rollback_context_cleaned: 回滚前 ['t1-secret']，回滚后 []
[PASS] invalidated_connection_recycled: 连接失效后新 checkout 读到 []
[PASS] set_local_not_persist: 事务内 ['t2-secret']，事务后 []
[PASS] no_tenant_default_deny: 未设置 tenant 读到 []
```

---

## 3. 与业务表 RLS 的边界

本次实验**只证明 RLS 机制与连接池上下文隔离正确**，不证明业务系统已多租户隔离：

- 业务库 23 张业务表仍无 `tenant_id`；
- 业务表未启用 RLS policy；
- 业务查询尚未统一通过 `tenant_scope` / `SET LOCAL` 注入租户上下文。

因此：**业务表 RLS：NOT APPLICABLE / 未启用**。不得把本次隔离库结果写成"已完成多租户数据隔离"。

---

## 4. 修改文件 / 未验证事项

修改文件：仅新增 `scripts/c04_rls_pool_lab.py` 与证据 JSON；业务代码未改。

未验证：

1. 多 worker 进程共享同一数据库池（本实验是单进程池）。
2. 异步连接池下的上下文传播（本实验用同步 Engine）。
3. 业务表真正带 tenant_id 后的查询性能与索引设计。
4. Celery worker 的租户上下文传递。

---

## 5. 阶段闸门

- 真实连接池、真实非特权账号：**PASS**
- 提交/回滚/异常/失效后上下文清理：**PASS**
- 同连接跨租户复用无污染：**PASS**
- 未设置租户默认拒绝：**PASS**

**阶段 C PASS，允许进入阶段 D。**
