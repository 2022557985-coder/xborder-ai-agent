# C0.3 阶段 B 报告：JWT / Refresh Token / Argon2id

日期：2026-11-29
范围：C0.3 阶段 B（认证核心安全模块）
结论：**阶段 B 闸门 PASS**，允许进入阶段 C（真实环境安全验证与全量回归）。
说明：本阶段不是 C1，没有注册/登录 API、没有 RBAC 路由改造、没有多租户 RLS。

---

## 1. 阻断项处理结论

| 阻断项 | 本阶段结论 | 证据 |
|---|---|---|
| F-02 JWT 安全边界 | **PASS** | 固定 HS256 白名单；iss/aud/exp/iat/sub 必校验；篡改/错签/错 issuer/错 audience/alg=none/HS512/过期全部拒绝；生产缺密钥抛错 |
| F-01 Refresh 原子刷新 | **PASS** | SHA-256 存哈希；family_id；单条条件 UPDATE + rowcount；真实 PG 双线程 1 成功 1 重放拒绝，家族全撤销 |
| Argon2id | **PASS** | `$argon2id$v=19$...`；正确密码验证、错误密码拒绝、盐值不同、空密码拒绝 |
| 生产密钥闸门 | **PASS** | `XBORDER_JWT_SECRET` / `XBORDER_CONTEXT_SECRET` 缺失时生产启动抛 `AuthConfigurationError` |

---

## 2. Alembic 迁移

新增 `migrations/versions/0005_auth_security.py`，`down_revision = 0004_domain_check_constraints`。

真实执行结果：

```text
Running upgrade 0004_domain_check_constraints -> 0005_auth_security
bootstrap: action=upgraded revision=0005_auth_security tables=31
check_schema_drift.py: 结构一致（ORM 26 表，表/列/类型/nullable/默认值/CHECK 全部对齐）
```

新增三张表（未改任何历史业务表）：

| 表 | 关键字段 | 约束 |
|---|---|---|
| `auth_users` | id, email, password_hash, role, tenant_id(nullable), is_active, created_at | email 唯一；role 六值 CHECK |
| `auth_sessions` | id, user_id FK→auth_users(id) ON DELETE CASCADE, family_id, refresh_hash, device_label, created_at, expires_at, last_used_at, revoked_at, revoke_reason | refresh_hash 唯一；family/user 索引 |
| `auth_token_history` | id, token_hash, family_id, user_id, consumed_at, created_at | token_hash 唯一；family 索引 |

`tenant_id` 暂可为空：C1 多租户迁移时统一归属，本阶段不擅自给业务表加租户列。

---

## 3. JWT 模块

文件：`config/settings.py`、`app/auth/jwt.py`、`app/auth/config.py`

### 3.1 实现要点

- `ALLOWED_ALGORITHMS = ("HS256",)`，`jwt.decode(..., algorithms=["HS256"], issuer=..., audience=..., options={"require": ["exp","iat","iss","aud","sub"]})`
- `iss` / `aud` 可配置：`XBORDER_JWT_ISSUER`（默认 `xborder-ai`）、`XBORDER_JWT_AUDIENCE`（默认 `xborder-clients`）
- Payload 只含 sub/iss/aud/iat/exp/jti/role/permissions/tenant_id/request_id，不放密码、Refresh Token 或密钥
- `XBORDER_JWT_SECRET` 生产必配；开发环境用进程级随机值（重启即失效，不落盘、不进源码）
- `context_from_access_token()` 把已校验 JWT 转成带 HMAC 的 `ToolContext`，供 C1 依赖注入
- `assert_auth_configuration()` 挂在 API lifespan，生产缺密钥直接拒绝启动

### 3.2 负向测试（真实执行）

```text
test_issue_and_decode_roundtrip      PASS
test_tampered_token_rejected         PASS
test_wrong_signature_rejected        PASS
test_expired_token_rejected          PASS
test_wrong_issuer_rejected           PASS
test_wrong_audience_rejected         PASS
test_alg_none_rejected               PASS
test_unsupported_algorithm_rejected  PASS
test_context_bridge_can_authorize_tool PASS
test_production_without_jwt_secret_refuses_startup PASS
```

---

## 4. Refresh Token 原子刷新

文件：`app/auth/tokens.py`

### 4.1 实现要点

1. `secrets.token_urlsafe(48)` 生成明文；数据库只存 `hashlib.sha256(token)` 的十六进制串。
2. `create_session()` 为每台设备建独立 `family_id`。
3. `rotate_refresh_token()` 用**单条**条件 UPDATE：

   ```sql
   UPDATE auth_sessions
      SET refresh_hash = :new_hash, last_used_at = :now
    WHERE id = :id AND refresh_hash = :old_hash
      AND revoked_at IS NULL AND expires_at > :now
   ```

   以 `rowcount == 1` 判定成功；不做 read-then-write。
4. 成功轮换时写入 `auth_token_history(token_hash=旧哈希, consumed_at=now)`。
5. 旧 token 再次出现 → 重放检测命中历史 → `revoke_family()` 撤销整族（含新签发的 token）。
6. 并发失败者同样触发族撤销，抛 `RefreshReplayError`。
7. `revoke_session()` / `revoke_all_sessions()` 支持单设备与全部设备退出。

### 4.2 真实 PostgreSQL 并发实验

脚本：`scripts/c03_refresh_concurrency.py`
证据：`data/_c03_backup/refresh_concurrency.json`

```json
{
  "outcomes": [
    {"thread": 1, "status": "ok", "new_token_prefix": "gbwrFLr8UfHp"},
    {"thread": 0, "status": "RefreshReplayError",
     "detail": "检测到 Refresh Token 重放，令牌族已撤销"}
  ],
  "final_sessions": [{"id": 8, "revoked": true, "reason": "replay"}],
  "history_consumed_recorded": true,
  "checks": {
    "at_most_one_winner": true,
    "replay_detected": true,
    "whole_family_revoked": true,
    "history_recorded": true
  },
  "result": "PASS"
}
```

这不是 Mock/SQLite：脚本连接 `postgresql+psycopg://.../xborder`，两个线程用 `threading.Barrier(2)` 同时刷新同一个 token，随后查库得到最终状态。

### 4.3 生命周期测试

`tests/test_c04_refresh.py`（6 项，真实 PG）：

- 数据库只存哈希，明文不落库
- 正常轮换 + 旧 token 重放撤销整族
- 已撤销 token 不能刷新
- 已过期 token 不能刷新
- 多设备会话隔离，单设备退出与全部设备退出
- 双线程并发刷新最多一个成功

测试用户使用随机邮箱，结束时只删除本次创建的认证记录；不触碰历史订单、库存、财务数据。

---

## 5. Argon2id

文件：`app/auth/password.py`、`requirements.txt`（`argon2-cffi>=23.3`、`PyJWT>=2.8`）

```text
test_hash_is_argon2id         PASS  ($argon2id$v=19$m=65536,t=3,p=4$...)
test_correct_password_verifies PASS
test_wrong_password_is_rejected PASS
test_salt_makes_hashes_different PASS
test_empty_password_rejected   PASS
test_invalid_hash_requires_rehash PASS
```

---

## 6. 测试与回归

### 6.1 新增测试 22 项

- `tests/test_c04_password.py`：6 项
- `tests/test_c04_jwt.py`：10 项
- `tests/test_c04_refresh.py`：6 项

### 6.2 全量回归

```text
$ python -m pytest -q
148 passed in 70.46s
```

原有 113 项 + 阶段 A 13 项 + 阶段 B 22 项 = 148。

### 6.3 两处旧测试的必要调整（未降低断言）

1. `tests/test_check_constraints.py`：原断言硬编码"CHECK 总数 = 40"。新增 `auth_users.role` CHECK 后改为
   "0004 的 32 条必须原样存在 + 全部 ORM CHECK 必须在库中 + 总数等于 ORM 数量"。约束集合从 40 变成 41，
   没有删除或放宽任何一条原有断言。
2. `tests/test_cors_security.py::test_mode_switch_is_blocked_when_not_allowed`：模拟生产环境时必须按新的
   生产密钥闸门提供测试专用 JWT/Context 密钥，否则服务按设计拒绝启动。原有 403 断言与数据不变断言保留。

### 6.4 结构 / 数据 / 对账

```text
check_schema_drift.py: 结构一致（ORM 26 表）
13 项对账: 13/13 PASS
数据基线: counts_equal=True, sums_equal=True（orders=2952，金额合计 1761389.1000）
```

---

## 7. 修改文件清单

| 文件 | 变更 |
|---|---|
| `config/settings.py` | JWT 密钥/issuer/audience/TTL、生产缺密钥拒绝、app_db_url（阶段 A） |
| `app/auth/__init__.py`, `password.py`, `jwt.py`, `tokens.py`, `config.py` | 新增认证核心 |
| `app/db/models.py` | 新增 AuthUser / AuthSession / AuthTokenHistory |
| `migrations/versions/0005_auth_security.py` | 新增三张认证表 |
| `app/api/main.py` | lifespan 增加生产密钥断言；health 暴露 auth_config |
| `.env.example` | 增加 JWT / Context 密钥与 TTL 配置 |
| `requirements.txt` | 声明 argon2-cffi / PyJWT |
| `scripts/c03_refresh_concurrency.py` | 新增真实 PG 并发实验 |
| `tests/test_c04_password.py`, `test_c04_jwt.py`, `tests/test_c04_refresh.py` | 新增 22 项 |
| `tests/test_check_constraints.py`, `tests/test_cors_security.py` | 适配新增约束与生产密钥闸门（未降断言） |

---

## 8. 未解决 / 未验证事项

1. **没有注册/登录 API**：本阶段只建立安全模块，不能据此宣称系统已认证。
2. **JWT 密钥轮换（kid）未实现**：当前只有单一密钥；C1 需要时再加密钥环。
3. **Refresh Token 未接入任何 API 路由**：轮换函数可直接调用验证，但尚无可 HTTP 访问的 `/api/auth/refresh`。
4. **登录失败限制、密码重置、二次验证**：均属 C1 范围。
5. **JWT 与 Celery / 多租户上下文传递未打通**：`context_from_access_token()` 只是桥接函数，尚未挂到 FastAPI 依赖。
6. **Refresh 过期时间依赖数据库 `expires_at`**：未使用 JWT 类 short-lived 双令牌结构；设计上明确由会话表控制。

---

## 9. 阶段闸门判定

- F-02 JWT：**PASS**（含全部负向测试）
- F-01 Refresh 并发：**PASS**（真实 PG 双线程 + 最终库状态）
- Argon2id：**PASS**
- 迁移：**PASS**（0005，结构一致，历史数据未变）
- 回归：**PASS**（148 passed）

**无架构级 FAIL，允许进入 C0.3 阶段 C。**
C1 放行状态不变：本阶段只证明底层安全机制可用，不等于身份认证系统已上线。
