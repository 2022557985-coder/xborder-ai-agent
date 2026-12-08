# Batch C1：认证 API 与身份传递：完整开发任务书

状态：**待分阶段实施**（C0.4 独立验收 `APPROVED：允许启动 C1` 后制定）
依据：`docs/PHASE2_C04_INDEPENDENT_ACCEPTANCE.md`（APPROVED）、`docs/PHASE2_C04_FINAL_REPORT.md`
性质：本文件是任务书，不含实现。按 A→B→C→D→E 分阶段，**每阶段提交代码、测试和证据，
阶段验收通过后才继续下一阶段**，不允许一次性把五项全部做完。

---

## 0. 已完成基础（不要再重复造轮子）

C0.3 / C0.4 已交付、且经独立验收的真实基础：

| 能力 | 位置 | 状态 |
|---|---|---|
| Argon2id 哈希 | `app/auth/password.py` | 已完成 |
| JWT 签发/校验（HS256、kid、iss/aud/exp/iat/sub、生产缺密钥拒绝） | `app/auth/jwt.py`、`config/settings.py` | 已完成 |
| Refresh 会话（SHA-256 存储、family_id、原子条件 UPDATE、并发/重放/族撤销、故障注入） | `app/auth/tokens.py` | 已完成 |
| 认证表迁移 | `migrations/versions/0005_auth_security.py`（auth_users / auth_sessions / auth_token_history） | 已完成 |
| JWT→ToolContext 桥接函数 | `app/auth/jwt.py: context_from_access_token()` | 已有函数，**尚未接入 API** |
| 授权闸门（下沉到 service 执行点） | `app/security/guard.py`、`app/services/*` | 已完成 |
| DB 身份分离（app/migrate/admin）、启动闸门 | `app/db/*`、`scripts/c04_startup_matrix.py` | 已完成 |

C1 是在这些基础上**接入 API 与前端、改造路由、验证身份传递**，不是重做认证内核。

---

## 1. 三项停止条件（最高优先级，任何阶段违反即停）

1. **不得为了让 `/api/overview` 返回 200 而绕过 service 授权。**
   必须走"JWT 验证 → 建立可信 ToolContext → service 层检查权限"的完整链路。
   禁止：直接关闭 `@require_permission`、给 service 传一个系统身份跳过检查、
   在生产中间件无条件注入 system_context、加一个绕过闸门的新入口。
   当前生产 `/api/overview` 返回 403 是 fail-closed 的正确行为，C1 的修法是建立可信身份，
   不是消除授权检查。

2. **不得遗漏旧 API。**
   39 个路由对象必须有完整分类清单（见 §5），逐一标注：公开 / 需登录 / 需权限 / 暂时禁用。
   不能只保护新开发的认证接口，也不能留下"未分类"的业务接口。

3. **不得把 C1 完成等同于多租户安全完成。**
   以下必须保留风险标记，不得在 C1 报告中宣称已解决：
   业务表 `tenant_id`、业务表 RLS、`Celery` 身份传递、管理员跨租户审计。
   C1 身份里的 `tenant_id` 目前来自 JWT claim，业务表尚无该列，不构成数据隔离。

---

## 2. 注册策略设计决定（提前明确）

个人开发阶段：**默认关闭公开自助注册**。

- `POST /api/auth/register` 默认返回 403（功能存在但关闭），由配置开关控制：
  `XBORDER_ALLOW_PUBLIC_REGISTER`（默认 false；生产环境即便配置 true 也必须显式二次确认）。
- 用户创建走**受控通道**：管理员用 `scripts/c1_create_user.py` 创建，或未来做邀请注册。
- 脚本创建用户必须：走 Argon2id 哈希、强制初始密码强度、写入 `auth_users`、
  审计日志只记 email 与 role，不记明文密码。
- 未来开放 SaaS 自助注册时，只需翻配置开关 + 补齐邀请/风控，不改表结构。
- 验收要同时覆盖：默认关闭时 register 403、显式开启时按策略允许、脚本创建用户可登录。

---

## 3. 五阶段任务与验收标准

### C1-A：认证 API 后端

**范围**：登录、当前用户、Refresh、Logout、受控注册策略；不改路由授权（那是 C1-C）。

实现：
1. `app/auth/schemas.py`：请求/响应模型（LoginIn、TokenPair、UserOut、RefreshIn、LogoutIn）。
2. `app/api/auth.py`（或 `app/api/routes/auth.py`）：
   - `POST /api/auth/login`：email + password → access_token + refresh_token + user；
   - `GET /api/auth/me`：从 access token 取当前用户（需登录）；
   - `POST /api/auth/refresh`：refresh_token → 新 token 对，走 `rotate_refresh_token()`；
   - `POST /api/auth/logout`：单设备退出（`revoke_session`）；
   - `POST /api/auth/logout-all`：全部设备退出（`revoke_all_sessions`）；
   - `POST /api/auth/register`：默认 403，配置开启时按策略创建。
3. 登录失败不泄露"用户是否存在"（统一错误文案）；密码与 Token 不写日志。
4. 错误映射：认证失败 401、权限不足 403、参数错误 422、令牌重放/撤销 401。
5. `scripts/c1_create_user.py`：管理员建用户（受控通道）。

验收标准：
- 正确密码登录成功、错误密码/不存在用户统一 401 且不泄露存在性；
- 重复 email 处理符合策略；非法参数 422；
- refresh 正常轮换、旧 token 重放被拒并撤族、已撤销 token 拒绝；
- logout / logout-all 后对应会话不可刷新；
- register 默认 403；开启后按策略允许；脚本建用户可登录；
- 新增测试 ≥ 15 项，全部通过；原有 171 项回归不降低、不删除。

禁止：使用明文/弱哈希、在日志打印密码或 Token、把 JWT 明文存库、
把注册默认打开、为图方便在登录接口注入 system 上下文。

交付：`docs/PHASE2_C1_A_AUTH_API.md` + 代码 + 测试 + 实测输出。

**闸门**：A 通过后才进入 B。

---

### C1-B：JWT → ToolContext 身份传递

**范围**：建立统一认证依赖，把已验证 JWT 转成可信 ToolContext，贯穿 API→Service→Tool。

实现：
1. `app/auth/deps.py`：FastAPI 依赖
   - `get_current_context()`：从 `Authorization: Bearer <token>` 解析 JWT，
     `decode_access_token()` 校验后调用 `context_from_access_token()` 生成 ToolContext；
     失败抛统一 401；
   - `require_permissions(*perms)`：在 ToolContext 上二次校验权限，不足 403。
2. API 层注入：把 `use_context(ctx)` 绑定到**每个请求**生命周期（middleware 或依赖），
   使 service 层 `@require_permission` 能读到真实调用者；
   **生产环境不得再有"无条件 system_context"分支**。
3. 移除/收敛 `app/api/main.py` 中的 `bind_internal_context` 开发环境自动 system 身份逻辑：
   开发环境也要显式登录或用测试专用受控身份，不能默认放行。
4. 处理异步与线程池：ContextVar 传播要在 FastAPI 同步/异步路径都正确，不串号。

验收标准（必须真实 HTTP 请求，不能只测函数）：
- 带合法 token 的 `/api/overview` 返回 200（且数据来自 service 正常授权路径）；
- 无 token / 篡改 token / 过期 token / 错 audience / 错 issuer → 401；
- token 合法但权限不足（如 viewer 调需 finance:read 的接口）→ 403；
- 两个并发请求携带不同用户 token，各自只能拿到自己权限范围内的数据，不串身份；
- service 层授权仍生效：直接调 service 无上下文仍被拒（复用 C0.4 攻击脚本）。
- 禁止事项 §1-1 逐条核对为"未违反"。

禁止：关闭 service 授权、在生产注入 system 身份、把 token 内容当可信权限直接用
（必须经 `verify_context` 校验的 ToolContext）、用 CORS 代替认证。

交付：`docs/PHASE2_C1_B_CONTEXT_BRIDGE.md` + 代码 + 测试 + 真实 HTTP 证据。

**闸门**：B 通过后才进入 C。

---

### C1-C：39 个旧 API 路由改造

**范围**：逐路由分类并加认证/权限，不留未分类接口。

现状（真实统计）：39 个路由对象 / 38 唯一路径，其中 34 个 `/api/*` 业务路由 +
框架默认路由（`/docs`、`/redoc`、`/openapi.json`、`/openapi.json` 等）。
完整清单见 §5——**实施时以 `app.api.main.app.routes` 现场枚举为准，不得照抄旧数字**。

分类标签（每条路由必须落到其中一类）：
- `PUBLIC`：无需登录（health、文档、登录接口本身）；
- `AUTH`：需登录即可（如当前用户、只读概览）；
- `PERMISSION:<perm>`：需特定权限（财务、订单、库存写操作、Agent 执行、数据模式切换）；
- `DISABLED`：生产环境暂时禁用（高风险且未完成 RBAC 的接口），返回 403/404 并记原因。

验收标准：
- 39 个路由逐条有分类表，字段：路径、方法、分类、所需权限、依据、改造后状态码；
- 生产环境：PUBLIC 外全部需要认证，未认证请求 401/403，无遗漏；
- 数据模式切换 `/api/data-sources/mode` 必须 `PERMISSION` 级（不能只靠 `allow_mode_switch`）；
- Agent 执行、财务、订单、库存相关接口全部 `PERMISSION` 级；
- 原有业务回归：带合适 token 时 13 步闭环、13/13 对账、财务双分录、库存流水仍正常；
- 不得删除旧测试或降低断言；旧测试若因认证依赖变化，需补充等价的带 token 测试并说明。

禁止：一次性全局中间件放行所有旧 API、把未认证接口标为"安全"、
为通过回归测试而在测试环境关闭全局授权（测试要用真实 token 或受控测试身份）。

交付：`docs/PHASE2_C1_C_ROUTE_CLASSIFICATION.md` + 39 行分类表 + 代码 + 测试 + 证据。

**闸门**：C 通过后才进入 D。

---

### C1-D：前端认证接入

**范围**：React 前端（web/src）与 Streamlit（streamlit_app.py）的登录态、Token 管理、刷新、错误处理。

实现：
1. `web/src/lib/api/client.ts`：请求自动带 `Authorization: Bearer`；
   统一 401 处理：先尝试 refresh，失败则清 token 跳登录页；403 显示无权限提示。
2. `web/src/lib/auth.tsx`（或等价）：AuthProvider、login/logout/me、token 存储（localStorage 或内存）、
   token 刷新队列（避免并发刷新风暴）。
3. 登录页 + 路由守卫：`App.tsx` / `AppShell.tsx` 接入，未登录跳转。
4. Streamlit 端：登录态与 token 存储（session_state），401 重新登录提示。
5. endpoints.ts 补充 auth 接口定义；types.ts 补 TokenPair/UserOut 类型。

验收标准：
- 未登录访问受保护页跳转登录；登录后能正常访问原页面；
- token 过期自动 refresh 成功续用；refresh 失败清态跳转；
- 401/403 有明确用户提示，不显示原始堆栈；
- 退出登录清除本地 token 且服务端会话失效（调用 logout）；
- 前端构建通过（`npm run build`），关键流程手动或自动化验证有截图/日志证据。

禁止：把 token 写进 URL、localStorage 永久明文存储且不清理、忽略 403、
在前端做权限判断替代后端授权（前端只做展示，后端才是闸门）。

交付：`docs/PHASE2_C1_D_FRONTEND_AUTH.md` + 代码 + 构建/流程证据。

**闸门**：D 通过后才进入 E。

---

### C1-E：独立验收

**范围**：对 A–D 全部实施做独立复核，不复用阶段报告结论。

必须真实验证：
1. 真实 PostgreSQL（非 SQLite、非 Mock）全流程；
2. 真实 HTTP 请求（TestClient 或实际 uvicorn），不是直接调函数；
3. 未认证攻击：无 token / 伪造 token / 错签 / 过期 / alg=none / 错 iss/aud；
4. 权限不足：低权限用户访问高权限接口；
5. Token 重放、会话撤销、refresh 并发（Barrier）；
6. 39 路由分类表逐条核对，生产环境无未分类放行；
7. 业务回归：171 项原有测试、13/13 对账、13 步闭环、财务双分录、库存流水；
8. 真实库 drift=0、数据基线未变、revision 正确；
9. 前端 401/403/刷新/退出流程证据。
10. 三个停止条件逐条核对"未违反"。

判定：每项 PASS / CONDITIONAL / FAIL / NOT VERIFIED；末尾 `APPROVED` 或 `REJECTED`。
C1 完成**不等于**多租户安全完成，风险标记按 §1-3 保留。

交付：`docs/PHASE2_C1_INDEPENDENT_ACCEPTANCE.md`。

---

## 4. 完整禁止事项（全流程适用）

- 不删除 Docker volume、不重建/清空业务库、不改历史订单/库存/财务数据；
- 不在真实 LIVE 店铺执行任何操作；
- 不关闭/绕过 service 层 `@require_permission`；
- 不用"无条件 system_context"让生产 API 返回 200；
- 不把 CORS、前端权限、Agent 自觉当作认证/授权；
- 不删除旧测试、不降低断言、不跳过失败测试；
- 不把 NOT VERIFIED 写成 PASS，不把设计当实现；
- 不宣称多租户隔离已完成（见 §1-3）；
- 不在生产使用默认密钥或弱密钥；
- 认证相关日志不打印密码、Token、密钥。

---

## 5. 39 路由分类清单（实施时现场枚举核对）

下表是制定任务书时从 `app.api.main.app.routes` 现场枚举的真实清单。
分类列是**建议起点**，C1-C 必须逐条复核确认，可调整但必须记录依据。

| # | 方法 | 路径 | 建议分类 | 说明 |
|---|---|---|---|---|
| 1 | GET | /api/health | PUBLIC | 健康检查，含安全姿态展示，不含业务数据 |
| 2 | GET | /api/overview | AUTH | 经营概览（当前生产 403，C1-B 后需登录可读） |
| 3 | GET | /api/products | AUTH | 商品列表 |
| 4 | GET | /api/products/{product_id} | AUTH | 商品详情 |
| 5 | POST | /api/products/{product_id}/publish | PERMISSION:product:write | 发布商品，敏感写 |
| 6 | GET | /api/products/{product_id}/listing-check | AUTH | Listing 检查 |
| 7 | GET | /api/suppliers | AUTH | 供应商列表 |
| 8 | GET | /api/suppliers/compare | PERMISSION:supplier:read | 供应商对比 |
| 9 | GET | /api/suppliers/advice/{product_id} | PERMISSION:supplier:read | 采购建议 |
| 10 | GET | /api/profit/{product_id} | PERMISSION:finance:read | 单品利润 |
| 11 | GET | /api/profit | PERMISSION:finance:read | 利润汇总 |
| 12 | GET | /api/orders | PERMISSION:order:read | 订单列表 |
| 13 | GET | /api/orders/{order_no} | PERMISSION:order:read | 订单详情 |
| 14 | GET | /api/orders-anomalies | PERMISSION:order:read | 订单异常 |
| 15 | GET | /api/inventory/alerts | PERMISSION:inventory:read | 库存告警 |
| 16 | GET | /api/logistics/carriers | AUTH | 物流承运商（静态） |
| 17 | GET | /api/finance/pnl | PERMISSION:finance:read | 损益表 |
| 18 | GET | /api/analytics/products | PERMISSION:analytics:read | 商品分析 |
| 19 | GET | /api/analytics/ads | PERMISSION:analytics:read | 广告分析 |
| 20 | GET | /api/analytics/suppliers | PERMISSION:supplier:read | 供应商分析 |
| 21 | GET | /api/reconciliation | PERMISSION:finance:read | 对账结果 |
| 22 | GET | /api/agents | AUTH | Agent 列表 |
| 23 | POST | /api/agents/master/run | PERMISSION:agent:run | Master Agent 执行，敏感 |
| 24 | POST | /api/agents/{name}/run | PERMISSION:agent:read | 专业 Agent 执行，敏感 |
| 25 | GET | /api/agents/runs | AUTH | Agent 运行记录 |
| 26 | GET | /api/data-sources | AUTH | 数据源状态 |
| 27 | GET | /api/data-sources/platforms | AUTH | 平台状态 |
| 28 | POST | /api/data-sources/mode | PERMISSION:system:mode | 数据模式切换，敏感 |
| 29 | POST | /api/business-flow/run | PERMISSION:workflow:run | 业务闭环执行，敏感 |
| 30 | GET | /api/stress-test | PERMISSION:system:ops | 压力测试，敏感 |
| 31 | GET | /api/queue/health | AUTH | 队列健康 |
| 32 | POST | /api/tasks | PERMISSION:task:write | 创建任务 |
| 33 | GET | /api/tasks | AUTH | 任务列表 |
| 34 | GET | /api/tasks/{job_no} | AUTH | 任务详情 |
| 35 | POST | /api/tasks/{job_no}/cancel | PERMISSION:task:write | 取消任务 |
| 36-39 | — | 框架默认路由 | PUBLIC | /docs、/redoc、/openapi.json 等（现场枚举确认实际 4 个） |

注：C1 新增的 `/api/auth/*` 路由不在这 39 个旧路由内，单独分类（login/refresh PUBLIC，
me/logout/logout-all AUTH，register 受控）。

权限名如 `product:write`、`agent:run`、`system:mode`、`workflow:run`、`task:write` 目前
不在 `ALL_PERMISSIONS` 白名单（`app/security/context.py`），C1-C 需按实际需要扩充白名单
并同步 RBAC 角色映射；扩权限必须显式登记，不能默认放行。

---

## 6. 分阶段闸门与交付汇总

| 阶段 | 交付报告 | 闸门 |
|---|---|---|
| C1-A | `docs/PHASE2_C1_A_AUTH_API.md` | A 通过后进 B |
| C1-B | `docs/PHASE2_C1_B_CONTEXT_BRIDGE.md` | B 通过后进 C |
| C1-C | `docs/PHASE2_C1_C_ROUTE_CLASSIFICATION.md` | C 通过后进 D |
| C1-D | `docs/PHASE2_C1_D_FRONTEND_AUTH.md` | D 通过后进 E |
| C1-E | `docs/PHASE2_C1_INDEPENDENT_ACCEPTANCE.md` | 独立判定 APPROVED/REJECTED |

每阶段必须包含：实际修改文件清单、测试命令与结果、真实证据（HTTP/SQL/截图/日志）、
未验证事项、对现有业务的影响、风险标记。**任一阶段出现 FAIL，停止后续阶段，先修复再复核。**

---

## 7. 数据保护与纪律（复述，必须遵守）

- 所有认证表结构变更走 Alembic；本轮优先复用 0005，若新增迁移必须在隔离库验证后再上；
- 不删除 Docker volume，不重建业务库，不改历史业务数据；
- 测试用隔离库或真实库只读/受控写入，并发/会话测试要清理测试数据；
- 不把 Mock 结果当真实 PG 验证，不把单测通过当生产安全；
- 生产缺密钥、缺身份断言必须拒绝启动（C0.4 已实现，不得回退）。

**开工顺序：C1-A → 验收 → C1-B → 验收 → C1-C → 验收 → C1-D → 验收 → C1-E 独立验收。**
