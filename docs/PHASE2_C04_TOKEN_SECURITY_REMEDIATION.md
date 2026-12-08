# C0.4 阶段 D：JWT 与 Refresh Token 加固报告

日期：2026-11-29
状态：**PASS**（阶段闸门，含明确限制）
范围：JWT 密钥强度、kid 轮换、Refresh 撤销故障注入。

---

## 1. JWT 密钥强度与轮换

### 1.1 修改

- `config/settings.py`
  - `jwt_min_secret_length = 32`；
  - `jwt_keys`：`XBORDER_JWT_KEYS` JSON 密钥环（kid → secret），或 `XBORDER_JWT_SECRET` 单密钥；
  - `jwt_active_kid`：`XBORDER_JWT_ACTIVE_KID`，默认 `default`；
  - 短密钥直接 `ValueError`；生产缺密钥直接拒绝；活跃 kid 不在环中拒绝。
- `app/auth/jwt.py`
  - `issue_access_token()` 在 JWT header 写 `kid`；
  - `decode_access_token()` 先读未验证 header，**无 kid / 未知 kid 一律拒绝，不回退默认密钥**；
  - 算法白名单仍是 `["HS256"]`，token 不能自行指定算法。
- `app/auth/config.py`：生产配置校验接受密钥环，并校验活跃 kid 存在。
- `.env.example`：新增 `XBORDER_JWT_KEYS` / `XBORDER_JWT_ACTIVE_KID` 说明。

### 1.2 轮换测试

`tests/test_c04_jwt_rotation.py`（6 项）：

```text
test_short_secret_is_rejected                         PASS
test_kid_rotation_accepts_old_then_rejects_after_retirement PASS
test_unknown_kid_is_rejected_without_default_fallback PASS
test_missing_kid_is_rejected                          PASS
test_active_kid_not_in_ring_is_rejected               PASS
test_production_accepts_keyring_configuration         PASS
```

实测行为：

1. k1 活跃时签发 token，header `kid=k1`；
2. 切到 k2 活跃且 k1/k2 都在环中 → 旧 token 仍被接受；
3. 从环中移除 k1 → 旧 token 立即拒绝，k2 签发的新 token 仍接受；
4. `kid=unknown-kid` 的 token 被拒，且不会回退默认密钥；
5. 无 kid 的 token 被拒；
6. 活跃 kid 不在环中时启动配置被拒。

应急失效策略：把泄露的 kid 从 `XBORDER_JWT_KEYS` 删除并切换 `XBORDER_JWT_ACTIVE_KID`，
该 kid 签发的 token 立即失效；无需等待 exp。

---

## 2. Refresh Token 撤销故障注入

### 2.1 修改

`app/auth/tokens.py`

- 新增 `_revoke_family_in_session(s, family_id, reason)`，把族撤销放进**同一个事务**；
- `rotate_refresh_token()` 中重放/并发检测命中后，直接在同一事务调用族撤销；
- 撤销异常时事务回滚，并把 family 加入进程级 `_QUARANTINED_FAMILIES`；
- 后续任何属于该 family 的 token 在 `rotate_refresh_token()` 入口即被拒绝，抛 `RefreshRevocationError`；
- `revoke_family()` 复用同一个内部函数，避免两套逻辑。

代码位置：`tokens.py:31-52`（隔离名单与内部撤销）、`tokens.py:128-210`（轮换主流程）。

### 2.2 测试结果

`tests/test_c04_refresh_fault.py`（2 项）+ `tests/test_c04_refresh.py`（6 项）+ 并发脚本：

```text
test_revocation_failure_quarantines_whole_family PASS
test_revoke_family_db_error_propagates            PASS
scripts/c03_refresh_concurrency.py -> result: PASS
  thread1 ok / thread0 RefreshReplayError
  final_sessions [{revoked: true, reason: "replay"}]
  history_consumed_recorded: true
```

关键场景验证：

- 重放被检测到，但 `revoke_family` 中途抛错 → 不返回成功，抛 `RefreshRevocationError`；
- 该令牌族中所有 token（包括刚轮换出的新 token）随后都被拒绝；
- 数据库层因事务回滚可能仍是未撤销状态，但进程内不再接受该族；
- 并发刷新仍最多一个成功，失败者触发族撤销。

### 2.3 限制（必须保留）

进程级隔离名单只在当前 Python 进程有效。若发生撤销失败的同一时刻存在多个 worker，
其他进程仍可能接受该族 token，直到数据库层 `revoked_at` 被成功写入或进程重启。

完整跨进程 fail-closed 需要新增 `auth_family_revocations` 影子表（family_id 主键），
并在每次刷新入口先查该表；本次未新增该表以避免在真实库执行迁移。
该项列为阶段 D 的 NOT VERIFIED / 剩余风险。

---

## 3. 修改文件清单

| 文件 | 变更 |
|---|---|
| `config/settings.py` | 密钥强度、kid 密钥环、活跃 kid |
| `app/auth/jwt.py` | header kid、未知 kid 拒绝、固定算法白名单 |
| `app/auth/config.py` | 生产密钥环校验 |
| `app/auth/tokens.py` | 同事务族撤销、撤销失败进程隔离 |
| `app/auth/__init__.py` | 导出 `RefreshRevocationError` |
| `.env.example` | JWT 轮换配置说明 |
| `tests/test_c04_jwt_rotation.py` | 6 项轮换/强度测试 |
| `tests/test_c04_refresh_fault.py` | 2 项故障注入测试 |

---

## 4. 未验证事项

1. 跨进程撤销失败隔离（见 2.3）。
2. 真实 HSM / 密钥管理服务接入（当前仍是环境变量注入）。
3. JWT 密钥泄露的真实应急演练（只做配置层模拟）。
4. 网络分区导致的 commit 成功但响应丢失场景。

---

## 5. 阶段闸门

- JWT 密钥强度下限：**PASS**
- kid 轮换 / 新旧并行 / 退役 / 应急失效：**PASS**
- 未知 kid / 无 kid / 算法混淆：**PASS**
- Refresh 并发与重放：**PASS**
- 撤销失败 fail-closed（进程内）：**PASS**
- 跨进程撤销失败隔离：**NOT VERIFIED（剩余风险）**

**阶段 D PASS，允许进入阶段 E。**
