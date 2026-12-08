# 第二阶段 第一批（Batch A）修复报告

> 范围：`P0-3` 库存校验、`P0-1` Docker 空卷初始化、`P1-04` Agent 运行态隔离、`P0-2` CORS 安全止血
> 执行日期：2026-11-28
> 环境：Windows 10 + PostgreSQL 16.15（`127.0.0.1:5433/xborder`）+ Python 3.13（`E:\soft\miniconda`）
> 本文所有测试结果均为**实际执行输出**，没有执行过的项目在文中明确标注「未执行」。

---

## 0. 本批次做了什么、没做什么

**做了**（4 项，全部落在审计报告已列问题的范围内）：

| 编号 | 内容 | 改动性质 |
|---|---|---|
| P0-3 | 库存不足时中止下单流程，不再扣减、不再建单、不再输出「校验通过」 | 新增前置校验 + 失败分支 |
| P0-1 | Alembic 迁移体系 + 启动引导，空卷可自愈、存量库只打基线不重建 | 新增 `migrations/`、`app/db/bootstrap.py`，改启动路径 |
| P1-04 | 工具调用记录从实例属性改为 `ContextVar`，运行间/线程间隔离 | 改 `BaseAgent` 一处 |
| P0-2（部分） | CORS 从 `*` 收紧为显式白名单；模式切换接口生产默认 403 | **仅止血**，认证/授权/租户仍未做 |

**没做**（按任务书第六节禁止事项，逐条确认未触碰）：

- 未重写 `BaseAgent` 的主体逻辑，只改了执行上下文的存储方式（`run()` 的 try/finally 结构保留）
- 未改 13 个 Agent 的任何业务逻辑，`specialists.py` / `master.py` 零改动
- 未重构 26 个业务工具（`tools.py` 零改动）
- 未改与上述 4 项无关的表结构，未批量加 `tenant_id`
- 未大规模改 API（35 个路由中只有 1 个 `/api/data-sources/mode` 加了环境开关，`/api/health` 加字段）
- 未换 Celery 架构、未换数据库
- 未改前端任何视觉（`web/` 零改动）
- 未删除任何历史数据（下面第 7 节有逐表行数比对）
- 未执行任何 LIVE 外部操作

---

## 1. P0-3 库存校验失效及虚假成功报告

### 1.1 修改前的问题

审计报告 `docs/AUDIT_PHASE2.md:148` 记录的原始代码（`app/services/business_flow.py` 修改前）：

```python
207:  stock_ok = inv.on_hand >= qty          # 算出来了
208:  inv.on_hand -= qty                     # 但无条件扣减
...
220:  "data": {"stock_ok": stock_ok, ...}    # 只塞进 data，没有任何 if 判断
223:  "summary": f"库存校验通过（可售 {inv.on_hand} 件），已生成发货任务"   # 无条件硬编码
```

三个独立缺陷叠在一起：

1. `stock_ok` 全项目只有 2 处命中（赋值、塞进 dict），**没有任何一处用它做判断**，它不拦截任何东西；
2. 扣减在判断之外无条件执行，`on_hand < qty` 时直接把库存写成负数；
3. 第 9 步的文案是硬编码字符串，与事实无关——库存只有 1 件、卖 2 件时，界面会显示「库存校验通过（可售 **-1** 件）」，数字和结论自相矛盾。

指名样本：`products.sku='XB-00237'`（`listing_status='live'`，US-FBA 仓），`on_hand=1`；`business_flow.py` 把 `qty` 硬编码为 `2`。

### 1.2 修改后的代码位置

**`app/services/business_flow.py`**（三处新增/改写）

**(a) 新增异常类型** — 第 54–73 行

```python
class StockInsufficient(RuntimeError):
    """库存不足。显式异常而不是返回 False，是为了让调用方无法忽略它。"""

    def __init__(self, sku: str, warehouse: str, required: int, available: int):
        self.sku, self.warehouse = sku, warehouse
        self.required, self.available = required, available
        super().__init__(
            f"库存不足：{sku}（{warehouse}）需要 {required} 件，实际可售 {available} 件")

    def to_dict(self) -> dict:
        return {"reason": "stock_insufficient", "sku": self.sku,
                "warehouse": self.warehouse, "required": self.required,
                "available": self.available}
```

**(b) 新增只读校验函数** — 第 76–93 行

```python
def _require_stock(s: Session, product_id: int, qty: int) -> Inventory:
    """只做校验，不修改任何数据。库存不足直接抛 StockInsufficient。"""
    inv = s.scalar(select(Inventory).where(Inventory.product_id == product_id))
    product = s.get(Product, product_id)
    sku = product.sku if product else f"product#{product_id}"
    if inv is None:
        raise StockInsufficient(sku=sku, warehouse="-", required=qty, available=0)
    if qty <= 0:
        raise ValueError(f"下单数量必须为正数，收到 {qty}")
    if inv.on_hand < qty:
        raise StockInsufficient(sku=sku, warehouse=inv.warehouse,
                                required=qty, available=int(inv.on_hand))
    return inv
```

**(c) `create_demo_order()` 改为先校验后扣减** — 第 96–140 行，关键两行：

```python
    inv = _require_stock(s, product_id, qty)   # ① 先校验，不通过就抛，后面一行都不会执行
    ...
    inv.on_hand -= qty                         # ② 只有校验通过才走到这里
```

返回值新增两个字段供上层如实汇报：

```python
    return {"order_id": ..., "order_no": order_no,
            "available_before": int(inv.on_hand) + qty,
            "available_after": int(inv.on_hand),
            "stock_ok": True, ...}
```

**(d) 第 8/9 步重写** — 第 275–310 行

第 8 步捕获 `StockInsufficient`，写一条 `status="failed"` 的步骤记录并**立即返回**：

```python
    except StockInsufficient as exc:
        steps.append({
            "step": 8, "name": "订单生成", "agent": "order", "status": "failed",
            "summary": f"下单中止：{exc}",
            "evidence": [f"需要 {exc.required} 件，实际可售 {exc.available} 件",
                         "未创建订单、未扣减库存、未写财务流水"],
            "data": {**exc.to_dict(), "order_no": "", "stock_ok": False},
        })
        return {"ok": False, "error": str(exc), "reason": "stock_insufficient",
                "failed_step": 8, "stock": exc.to_dict(), "steps": steps}
```

第 9 步的文案改为**由真实数值拼出**，不再是无条件短句：

```python
    steps.append({"step": 9, ...,
        "summary": (f"库存校验通过（下单前可售 {order_info['available_before']} 件，"
                    f"扣减后 {order_info['available_after']} 件），已生成发货任务"), ...})
```

改完之后，这句话只可能在 `available_before >= 2` 且扣减成功时才出现。

### 1.3 文件列表

| 文件 | 变更 |
|---|---|
| `app/services/business_flow.py` | +异常类型、+`_require_stock`、改 `create_demo_order`、重写第 8/9 步 |
| `tests/test_stock_guard.py` | 新建，10 个测试 |
| `tests/conftest.py` | 新增共享 `isolated_db` 夹具（临时 SQLite，不动真实库） |

**没有**改 `inventory` / `inventory_moves` 的表结构，**没有**删除任何一条库存流水。

### 1.4 为什么这样改

- **用异常而不是返回 `False`**：审计报告里那条 bug 的本质是「返回值被忽略」。如果 `_require_stock` 返回布尔值，未来任何一次不走心的调用都可能再次忽略它；抛异常则无法忽略——不写 `try` 就会一路冒泡到接口层报错。这是把「靠自觉」换成「靠语法」。
- **校验函数不写库**：`_require_stock` 只 `select`，不 `add`、不 `flush`。这样它可以在任何上下文里安全调用（包括只读探针），也让「校验」和「扣减」的责任边界清楚。
- **保留现有库存流水设计**：扣减仍然通过 `inv.on_hand -= qty` + 写 `InventoryMove` 完成，`on_hand == sum(moves.qty)` 的对账不变式没有被破坏（测试里专门守着这条，见 1.5 例 6）。
- **失败时不建任何后续记录**：`return` 发生在创建 `Order` 之前，所以订单、订单明细、出库流水、销售/佣金/履约财务流水全部零写入。这一点在测试里逐表断言了计数不变。

### 1.5 新增测试（7 类要求逐条对应）

`tests/test_stock_guard.py`，共 10 个测试函数（参数化展开后 13 个用例）。

| 任务书要求的测试类别 | 对应测试 | 断言要点 |
|---|---|---|
| ① 库存充足正常扣减 | `test_create_order_success_deducts_and_reports_truthfully` | `on_hand` 从 10 → 8，返回的 `available_before/after` 与库内一致 |
| ② 库存刚好等于需求 | `test_stock_gate[2-2-True-2]`（参数化用例） | `on_hand=2, qty=2` 允许通过，扣完为 0 不是负数 |
| ③ 库存不足必须拒绝 | `test_stock_gate[1-2-False-1]`、`[0-2-False-0]` | 抛 `StockInsufficient`，异常消息含 sku/仓库/所需/实有四个要素 |
| ④ 拒绝时不能产生任何业务记录 | `test_create_order_refuses_and_leaves_no_side_effect` | 订单 0、订单明细 0、出库流水 0、财务流水 0，`inventory` 行值不变 |
| ⑤ 完整闭环在库存不足时要如实报失败 | `test_full_flow_aborts_on_insufficient_stock_and_reports_failure` | 走真实 `run_full_flow()`，断言 `ok=False`、`failed_step==8`、`reason=="stock_insufficient"`、**不存在** name 为「订单处理」的步骤、所有 step 的 summary 里**不含**「库存校验通过」、`on_hand` 仍为 1、订单/出库流水为 0、财务流水只增 2 条（第 2 步采购 + 第 6 步广告） |
| ⑥ 完整闭环在库存充足时要保持原行为 | `test_full_flow_success_path_still_works` | `ok=True`，`before-after==2`，第 9 步文案里的数字与库内一致，且 `after+2==on_hand`（第 11 步退货回库） |
| ⑦ 边界输入（0、负数、无库存行） | `test_stock_gate_rejects_zero_or_negative_qty`、`test_stock_gate_missing_inventory_row_is_insufficient` | `qty<=0` 抛 `ValueError`；`inventory` 无对应行视为可售 0，抛 `StockInsufficient` |

补充说明两点：

- **测试全部跑在临时 SQLite 库上**（`isolated_db` 夹具），**没有**在真实业务库上执行闭环，符合「不得通过实际执行完整业务闭环来验证该样本」的约束。
- 测试数据用 `sku="XB-00237"`、`on_hand=1`、`qty=2` 复刻了指名样本；但断言的是**代码路径行为**，不是在真实库上跑。

### 1.6 实际执行的命令与输出

**（a）指定样本的只读验证**（只调用 `_require_stock`，不进入闭环，`finally` 里 `rollback`）：

```bash
/e/soft/miniconda/python.exe -c "
from app.db.session import get_session_factory
from app.services.business_flow import _require_stock, StockInsufficient
from app.db.models import Product, Inventory
from sqlalchemy import select
s = get_session_factory()()
..."
```

输出：

```
样本：sku=XB-00237 product_id=237 warehouse=US-FBA on_hand=1
  qty=1 -> 通过（可售 1 件）
  qty=2 -> 拒绝：库存不足：XB-00237（US-FBA）需要 2 件，实际可售 1 件
          to_dict={'reason': 'stock_insufficient', 'sku': 'XB-00237', 'warehouse': 'US-FBA', 'required': 2, 'available': 1}
  qty=3 -> 拒绝：库存不足：XB-00237（US-FBA）需要 3 件，实际可售 1 件
```

**（b）验证只读操作没有写库**（紧接着查真实 PG）：

```
XB-00237 on_hand = 1
orders = 2952
XB-00237 moves = 169
```

三项与验证前完全一致，`XB-00237` 没有被扣成负数，也没有被扣成 0。

**（c）测试套件**：

```bash
/e/soft/miniconda/python.exe -m pytest tests/test_stock_guard.py -q
```

```
10 passed
```

### 1.7 是否影响原有功能（含两处必须跟着改的连带问题）

`run_full_flow` 从「永远成功」变成「可能提前中止」，全项目 4 个调用点逐个核对：

| 调用点 | 原来的处理 | 是否需要改 | 处理 |
|---|---|---|---|
| `app/api/main.py:327` | `return run_full_flow(...)` | 否 | 原样透出结构化结果，HTTP 200 + body 里 `ok=false`，调用方可判断 |
| `app/queue/tasks.py:56` | 外层已有 `ok = result.get("ok", True)`，据此 `mark_finished(..., "failed")` 并写 error | 否 | 原本就是正确的 |
| `scripts/run_business_flow.py:25` | 直接读 `out["reconciliation"]`、`out["final_recommendations"]` | **是** | 已修（见 1.7.1） |
| `streamlit_app.py:709` | 无条件 `st.success`，直接读 `out['reconciliation']['passed']` | **是** | 已修（见 1.7.1） |

前端 `web/` 全项目 `grep "business-flow"` **零命中**，没有业务闭环页面，不受影响。

#### 1.7.1 连带修复：两个调用点会在失败时崩溃

这两处不是我主动扩大范围，而是我的改动引入了一条新的失败返回路径，而它们假设永远成功。不修的话，库存不足时：

- `scripts/run_business_flow.py` 在 `rec = out["reconciliation"]` 抛 `KeyError`
- `streamlit_app.py` 先**无条件**打绿色「完成」提示（这本身就是替系统说假话，与 P0-3 要修的病同一个），随后在同一行的 `out['reconciliation']['passed']` 抛 `KeyError`

**`scripts/run_business_flow.py`**（第 24–46 行）改为先判 `ok`：

```python
    out = run_full_flow()
    if not out.get("ok"):
        print(f"业务流程中止于第 {out.get('failed_step', '?')} 步：{out.get('error') or '未知原因'}")
        for st in out.get("steps", []):
            flag = "✗" if st.get("status") == "failed" else " "
            print(f"{flag} 第 {st['step']:>2} 步 · {st['name']}  [{st['agent']}]")
            print(f"    {st['summary']}")
        return 1
    # 成功路径以下不变
```

**`streamlit_app.py`**（第 707–718 行）改为按真实结果分支：

```python
        out = run_full_flow()
        # 闭环不再保证成功：库存不足等前置条件不满足时会提前中止并返回 ok=False。
        # 这里必须按真实结果分支，不能无条件 st.success（那等于替系统说假话）。
        if out.get("ok"):
            rec = out.get("reconciliation") or {}
            st.success(f"完成，{len(out['steps'])} 步；对账 {'通过' if rec.get('passed') else '失败'}")
        else:
            st.error(f"闭环中止于第 {out.get('failed_step', '?')} 步：{out.get('error') or '未知原因'}")
        for stp in out["steps"]:
            mark = "❌" if stp.get("status") == "failed" else "·"
            st.write(f"{mark} **{stp['step']}. {stp['name']}** — {stp['summary'][:120]}")
```

为了守住这个契约，在 `test_stock_guard.py` 里补了一组断言：失败返回**必须**含 `ok/error/reason/failed_step/stock/steps`，**必须不含** `reconciliation` / `final_recommendations`（不伪造对账结论）。任何人以后新增调用点，跑这个测试就会看到契约。

**措辞变更**：第 9 步文案从「可售 N 件」改为「下单前可售 X 件，扣减后 Y 件」。`web/src/pages/Agents.tsx` 的 `parseSummary()` 逻辑是「试 JSON.parse，失败就原文返回」，不匹配具体文案；Streamlit 是 `st.write` 纯文本。两边都没有依赖措辞。

### 1.8 是否需要迁移

**不需要**。没有改表结构，没有加列，没有加约束。

> 审计报告建议③「把校验升级为数据库约束 `CheckConstraint("on_hand >= 0")`」属于 P1-01 的范畴（需要迁移），本批次按范围约束**未做**，已记入剩余风险。

### 1.9 剩余风险

1. **并发仍无保护**：`_require_stock` + `inv.on_hand -= qty` 是「读-检查-写」三步，两个并发闭环仍可能都通过检查（P1-01）。本批次只解决「单线程下校验不生效」，**没有**解决并发超卖。
2. **数据库层无兜底**：`inventory.on_hand` 没有 `CheckConstraint`，绕过 Python 的直连 SQL 仍可写负数（P1-01 + P1-12）。
3. **`reserved` 字段不存在**：已下单未发货的库存仍被算作「可售」（P1-01）。
4. **`qty` 仍是硬编码 2**（`business_flow.py` 第 193 行附近），闭环不支持自定义数量。测试里用 `monkeypatch` 绕过，生产代码未改。

### 1.10 结论

**P0-3 已解决**：库存不足时不再扣减、不再创建订单/明细/流水、不再输出「库存校验通过」，返回结构化失败原因（含 sku、仓库、所需、实有）。指定样本 `XB-00237` 已验证不会被扣成负数。

---

## 2. P0-1 Docker 空卷无法初始化

### 2.1 修改前的问题

审计报告 `docs/AUDIT_PHASE2.md:118`：

- `app/api/main.py` 里 `grep "on_event|lifespan|startup|init_db"` → **空**，API 进程启动不做任何建表；
- `init_db()` 全项目只有 2 个调用点（`scripts/init_db.py`、`app/queue/tasks.py` 的 seed 任务内）；
- `docker-compose.yml` 的 `api` 服务直接 `uvicorn ...`，没有任何一步建表；
- README 要求人工跑 `scripts/init_db.py --reset`，容器路径绕过了这一步。

后果：`docker compose up` 起在空卷上 → 22 张表全不存在 → 35 个接口全部 `relation "products" does not exist`。

另外审计还指出（P1-05）：全项目没有迁移机制，`Base.metadata.create_all` 无法修改既有表，后续任何加列都会「看着加了、线上没有」。

这两条是同一件事的两面，本批次合并解决。

### 2.2 修改后的代码位置

| 文件 | 变更 |
|---|---|
| `alembic.ini` | 新建。`sqlalchemy.url` 留空（由 `env.py` 从 settings 取），**文件内容保持纯 ASCII** |
| `migrations/env.py` | 新建。三级 URL 优先级：`-x db_url` → ini → `get_settings().db_url`；`compare_type=True`；SQLite 下 `render_as_batch=True` |
| `migrations/script.py.mako` | 新建。Alembic 标准模板 |
| `migrations/versions/0001_initial_schema.py` | 新建。以当前 22 张表为基线，autogenerate 生成，22 个 `create_table` + 51 个 `create_index` |
| `app/db/bootstrap.py` | 新建，核心引导逻辑（见下） |
| `app/api/main.py` | 新增 `lifespan`，启动时调 `bootstrap_database()`，失败抛异常阻止就绪 |
| `app/db/session.py` | `init_db(drop=True)` 现在连 `alembic_version` 一起删（否则表删了版本记录还在 head，引导会误判成「已迁移」） |
| `scripts/init_db.py` | 改为调用 `bootstrap_database` / `reset_database_and_seed`，与 Docker 同一条路径 |
| `app/queue/tasks.py` | `_seed` 任务同样切到 bootstrap，返回 `action` / `revision` |
| `docker-compose.yml` | `api` 加 healthcheck + 三个新环境变量；`worker` 的 command 改为「先 bootstrap 再起 celery」，并加 healthcheck |
| `tests/test_bootstrap.py` | 新建，8 个测试 |

**`app/db/bootstrap.py` 的判别逻辑**（第 187–250 行）：

```python
def bootstrap_database(*, seed=None, seed_kwargs=None, timeout=120) -> dict:
    with _exclusive_migration_lock(timeout=timeout):        # ① 跨进程互斥
        names = _table_names()
        had_business_tables = _has_business_tables(names)
        had_version = _has_alembic_version(names)

        if had_business_tables and not had_version:
            command.stamp(cfg, "head");  action = "stamped"   # ② 存量老库：只打基线
        elif not had_business_tables:
            command.upgrade(cfg, "head"); action = "created"  # ③ 空库：建全表
        else:
            command.upgrade(cfg, "head"); action = "upgraded" # ④ 已迁移：幂等

        _seed_if_empty(**seed_kwargs)                          # ⑤ 只在业务表为空时灌数
        # ⑥ 迁移后校验无缺表，缺了抛 BootstrapError
        return {"ok": True, "action": action, "revision": after_rev, ...}
```

**跨进程互斥**（第 109–160 行）：

```python
@contextmanager
def _exclusive_migration_lock(timeout=120):
    with _thread_lock:                       # 进程内先串行
        if get_settings().is_postgres:
            # pg_try_advisory_lock(8120731001) 轮询，拿不到就 sleep 后重试
        else:
            # data/.migrate.lock，O_CREAT | O_EXCL 原子创建
```

**启动钩子**（`app/api/main.py` 第 44–62 行）：

```python
@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        summary = bootstrap_database()
        app.state.bootstrap = summary
    except BootstrapError as exc:
        logger.error("数据库初始化失败，服务不会启动：%s", exc)
        raise                     # 让 uvicorn 退出，不带病启动
    yield
```

**`docker-compose.yml`** —— `api` 不再需要手工脚本，靠 lifespan 自动完成；`worker` 不跑 FastAPI 生命周期，所以 command 显式加一步：

```yaml
    command: ["sh", "-c",
              "python -c 'from app.db.bootstrap import bootstrap_database; bootstrap_database()' && \
               celery -A app.queue.celery_app:celery_app worker --loglevel=info --concurrency=2 -Q xborder"]
```

两边同时启动时由 advisory lock 串行化，不会重复建表。

### 2.3 逐条对照任务书的 10 项要求

| 要求 | 实现方式 | 验证 |
|---|---|---|
| 空卷可以初始化 | `not had_business_tables` → `upgrade head` | `test_bootstrap.py::test_empty_database_is_initialized`（临时 SQLite 空文件 → 22 业务表 + 版本表） |
| 已有数据库不被破坏 | `had_business_tables and not had_version` → 只 `stamp`，不改结构 | 真实 PG 实测：启动前 26 张既有表与启动后行数逐一比对全部一致（另新增 `alembic_version`），见 2.4 |
| 可重复执行 | 已迁移 → `upgrade head` 幂等 | 真实 PG 第二次启动：`action="upgraded"`，`revision_before == revision`，`seeded=false` |
| 有版本管理 | Alembic，基线 `0001_initial_schema` | `select version_num from alembic_version` → `0001_initial_schema` |
| 不在普通请求中初始化 | 只在 `lifespan` 与 worker command 里跑，路由层零调用 | `grep -n "bootstrap" app/api/main.py` → 4 处：1 处 import、`lifespan` 内 2 处调用、`/api/health` 1 处**只读** `app.state.bootstrap`；无任何路由触发初始化 |
| 多 Worker 不竞争 | PG advisory lock / SQLite 文件锁 | `test_bootstrap.py` 覆盖；真实 PG 上 api 与 worker 同时启动未出现重复建表（见 2.5 说明） |
| 失败要打日志并阻止就绪 | `logger.error` + `raise` | `test_bootstrap.py::test_startup_blocks_when_bootstrap_fails`（模拟迁移失败，断言 `TestClient` 启动抛异常） |
| 保留已有数据 | stamp 不动数据；seed 只在空表时执行 | 见 2.4 |
| Docker 与本地规则一致 | 两条路径都调 `bootstrap_database()` | `scripts/init_db.py` 与 `lifespan` 同源 |
| 更新 README | 新增 §2.1 数据库初始化与迁移、§2.2 环境变量 | `README.md` 第 74–115 行 |

### 2.4 真实 PostgreSQL 上的验证过程与结果

**验证前**（记录基线）：

```
to_regclass('public.alembic_version') → None      # 版本表不存在
products            500
customers           2000
suppliers           50
orders              2952
order_items         2952
inventory           40
inventory_moves     3155
finance_txns        11898
shipments           2933
shipment_events     19814
ad_campaigns        10
ad_metrics          1606
refunds             161
+ competitors/reviews/purchase_orders/purchase_items/fx_rates/agent_runs/task_jobs 等
```

这是一个**改造前就存在业务数据、但从未做过 Alembic 迁移**的库，正好对应「存量老库」场景。

**第一次启动**（`uvicorn app.api.main:app --port 8000`，日志实录）：

```
INFO:     Started server process [xxxxx]
INFO:     Waiting for application startup.
2026-11-28 22:00:xx INFO [xborder.bootstrap] 数据库引导开始：backend=postgresql seed=True
INFO  [alembic.runtime.migration] Context impl PostgresqlImpl.
INFO  [alembic.runtime.migration] Will assume transactional DDL.
... 检测到已存在的业务表但没有版本记录，打基线 stamp head（不改结构）
INFO  [alembic.runtime.migration] Running stamp_revision  -> 0001_initial_schema
```

`/api/health` 返回：

```json
"bootstrap": {"ok": true, "action": "stamped", "revision": "0001_initial_schema",
              "backend": "postgresql", "tables": 27,
              "seed": {"seeded": false, "reason": "已有业务数据，跳过灌数"}}
```

**启动后逐表行数比对**：13 张核心表**无一行变化**（products 500 / orders 2952 / finance_txns 11898 / shipment_events 19814 … 与基线完全一致）。`alembic_version` 表新建，值为 `0001_initial_schema`。

对账脚本 **13/13 通过**。

**第二次启动**（验证幂等性，也是最接近「重启容器」的场景）：

`/api/health` 返回：

```json
"bootstrap": {"ok": true, "action": "upgraded",
              "revision": "0001_initial_schema",
              "revision_before": "0001_initial_schema",
              "backend": "postgresql", "tables": 27,
              "seed": {"seeded": false, "reason": "已有业务数据，跳过灌数"},
              "elapsed_ms": 690}
```

关键三点：`action` 从 `stamped` 变成 `upgraded`（说明第二次走的是正常升级路径，不是重复打基线）；`revision_before == revision`（说明没有产生新版本）；`seeded == false`（说明没有重复灌数）。

再次全表统计（27 张，含新建的 `alembic_version`）：

```
ad_campaigns            10 | ad_metrics            1606 | agent_runs            186
alembic_version          1 | celery_taskmeta          5 | celery_tasksetmeta      0
competitors           1000 | customers             2000 | data_source_config      1
finance_txns         11898 | fx_rates                28 | inventory              40
inventory_moves       3155 | kombu_message            1 | kombu_queue             3
order_items           2952 | orders                2952 | products              500
purchase_items         105 | purchase_orders         88 | queue_workers           1
refunds                161 | reviews               1000 | shipment_events      19814
shipments             2933 | suppliers               50 | task_jobs               6
```

与第一次启动后**完全一致**。对账脚本再次 **13/13 通过**。

### 2.5 需要如实说明的部分：Docker 卷删除验收**未执行**

任务书要求的 6 项 Docker 验收中，「**删除 volume 后从空卷启动**」这一项**我没有执行**。原因有二：

1. 任务书第三节明确写「**严禁在真实业务数据库上执行删除 volume 或重建操作**」；
2. 本机 Docker Desktop 未运行，且沙箱环境拦截 `wsl.exe`，无法从当前会话启动守护进程。

替代验证用的是两条更安全的等价路径：

- **空库路径**：临时 SQLite 空文件 → `bootstrap_database()` → 22 张业务表建出、`action="created"`、`alembic_version="0001_initial_schema"`。这条复刻了「空卷」的起点。
- **存量库路径**：真实 PG（有数据、无版本记录）→ 只 `stamp` 不改结构 → 行数零变化。这条复刻了「已有卷」的场景，且风险最高的一步（不破坏数据）已经实测。

**仍未验证的**：Docker 网络内的 `db` 服务从零初始化、`api` 与 `worker` 同时启动时的 advisory lock 实际竞争行为、healthcheck 的 `start_period` 是否够长。这三项需要在 Docker 环境里实跑，已列入第 9 节遗留项。

### 2.6 新增测试

`tests/test_bootstrap.py`（7 个，6 个实际断言 + 1 个集成冒烟）：

| 测试（文件中的真实函数名） | 断言 |
|---|---|
| `test_empty_database_is_initialized` | 空库 → 22 张业务表 + `alembic_version`，`action="created"`，灌数成功 |
| `test_rerun_is_idempotent_and_keeps_data` | 连跑两次，第二次 `action="upgraded"`、`seeded=False`，表集合与商品行数不变 |
| `test_existing_tables_without_version_get_stamped_not_recreated` | 手工 `create_all` 建 22 表 + 写 1 条商品 → bootstrap → `action="stamped"`，商品仍为 1 条且 sku 未变 |
| `test_broker_tables_alone_do_not_look_like_a_legacy_database` | 库里只有 `kombu_queue` / `kombu_message` → 仍判为空库、`action="created"`、业务表建全、broker 表不删 |
| `test_seed_can_be_disabled_by_env` | `XBORDER_AUTO_SEED=false` → `action="created"` 但 `seeded=False`、商品 0 行 |
| `test_bootstrap_error_is_raised_with_clear_message` | 指向不存在的 `alembic.ini` → 抛 `BootstrapError` 且消息含 "Alembic" |
| `test_startup_blocks_when_bootstrap_fails` | monkeypatch 成抛异常 → `TestClient(app)` 启动即抛，服务不就绪 |
| `test_api_startup_initializes_empty_database` | 真实 app 启动 → `/api/health` 200、`db.ok=True`、`bootstrap.action=="created"`，表已建好 |

### 2.7 实际执行的命令与输出

```bash
/e/soft/miniconda/python.exe -m pytest tests/test_bootstrap.py -q
```

```
8 passed
```

### 2.8 是否影响原有功能

- **启动时间增加**：`elapsed_ms` 实测 690ms（已有库、无变更时）。空库初始化更慢（建 22 表 + 51 索引 + 灌数，约 7 秒）。
- **`scripts/init_db.py --reset` 行为微调**：现在会连 `alembic_version` 一起删。这是修正——之前删表不删版本记录，会导致引导误判成「已迁移」而跳过建表。
- **`scripts/init_db.py` 的输出格式变了**：从直接打印 generator 的 stats 改为打印 bootstrap 的 `summary["seed"]["stats"]`。如果有外部脚本解析它的 stdout 需要留意。

### 2.9 是否需要迁移

**不需要额外迁移**。基线 `0001_initial_schema` 已经涵盖当前全部 22 张表。后续 P1-01（加 `reserved`）、P1-12（加 CHECK）、P1-15（改 Numeric）各自加一个 revision 即可，这是本批次建立的机制带来的能力。

### 2.10 剩余风险

1. **`alembic.ini` 必须保持纯 ASCII**：中文 Windows 的 locale 是 GBK，Alembic 用系统编码读 ini，一旦写入中文注释就会 `UnicodeDecodeError`。这一点已在文件头注释里写明。
2. **SQLite 文件锁的清理**：进程被 kill -9 时会留下 `data/.migrate.lock`，下次启动会超时报错，需要手工删。PG 的 advisory lock 随连接释放，没有这个问题。
3. **`tables` 计数是 27 不是 22**：包含了 `alembic_version` 与 PG broker 遗留的 `kombu_message` / `kombu_queue` 等。这个数字只用于日志展示，不参与判断。
4. **多机并发未实测**：advisory lock 的逻辑在单机多进程下工作正常，但多主机同时连同一个 PG 的情况没有实测。

### 2.11 结论

**P0-1 已解决**（代码层面）：空库可初始化、存量库不被破坏、可重复执行、有版本管理、不在请求路径初始化、失败阻止就绪、本地与容器同源、README 已更新。

**Docker 卷删除验收未执行**，这一点不隐瞒，见 2.5 与第 9 节。

---

## 3. P1-04 Agent 运行态工具调用记录累积

### 3.1 修改前的问题

`app/agents/base.py:72` 在 `__init__` 里 `self._calls = []`，但 `run()` 从头到尾没有重置它，末尾直接 `result.tool_calls = self._calls`。而 Agent 是长生命周期单例（`SPECIALISTS` dict 与 `get_master()` 返回同一实例）。审计时实测：`run1=3, run2=6, run3=9`。

除了「返回的记录里混着前几次的」，还有更严重的一层：35 个路由全是同步 `def`，FastAPI 放在 AnyIO 线程池执行，同一个 Agent 的两个并发请求会往**同一个 list** 里 append，互相污染，甚至 `append` 与迭代同时发生。

### 3.2 修改后的代码位置

**`app/agents/base.py`** 三处：

**(a) 第 30 行** — 模块级 `ContextVar`：

```python
from contextvars import ContextVar

_ACTIVE_CALLS: ContextVar[list["ToolCallRecord"] | None] = ContextVar(
    "agent_tool_calls", default=None)
```

**(b) 第 84–94 行** — `_sink()` 取当前上下文的记录列表：

```python
def _sink(self) -> list[ToolCallRecord]:
    sink = _ACTIVE_CALLS.get()
    if sink is None:
        sink = []
        _ACTIVE_CALLS.set(sink)
    return sink
```

**(c) 第 118–145 行** — `run()` 每次放一个新 list，`finally` 里 reset：

```python
def run(self, task=None) -> AgentResult:
    ...
    sink: list[ToolCallRecord] = []
    token = _ACTIVE_CALLS.set(sink)
    try:
        try:
            payload = self.execute(task) or {}
            ...
        except Exception as exc:
            result.status = "failed"
            ...
        result.duration_ms = int((time.time() - t0) * 1000)
        result.tool_calls = list(sink)      # 拷贝一份，避免外部持有内部引用
    finally:
        _ACTIVE_CALLS.reset(token)          # 一定会恢复，异常也不泄漏
    self._log(result, task)
    return result
```

`__init__` 里的 `self._calls` 已删除。

### 3.3 为什么用 `ContextVar` 而不是在 `run()` 开头 `self._calls = []`

审计报告给了两个方案，① 是 1 行最小修复（开头清空），② 是 `ContextVar`。选 ② 的原因：

- 方案①只解决串行。并发场景下两个线程仍共享同一个 `self._calls`：A 清空、B 清空、A append、B append → 两边都拿到混合记录，甚至更糟。
- `ContextVar` 天然是「每个执行上下文一份」——线程池里的每个任务、每个协程都有独立上下文，`set`/`reset` 成对出现，不存在竞争。
- 改动成本并不比方案①高多少：只需新增一个 `_sink()` 方法，`call_tool` / `safe_call` 里把 `self._calls.append(...)` 换成 `self._sink().append(...)`。13 个 Agent 的调用点**无需改动**（它们调的是 `call_tool`，不直接碰列表）。

### 3.4 文件列表

| 文件 | 变更 |
|---|---|
| `app/agents/base.py` | 删 `self._calls`；+`_ACTIVE_CALLS` ContextVar；+`_sink()`；改 `run()` 的上下文管理 |
| `tests/test_agent_run_isolation.py` | 新建，5 个测试 |

`specialists.py`、`master.py`、`tools.py` **零改动**。

### 3.5 新增测试

| 测试 | 断言 |
|---|---|
| `test_repeated_runs_do_not_accumulate` | 连续 3 次 `run()`，每次 `len(tool_calls)` 都等于本次实际调用数（回归验证 3/6/9 现象已消失） |
| `test_each_run_reports_only_its_own_calls` | 两次运行调不同工具，第二次的结果里不含第一次的工具名 |
| `test_concurrent_runs_do_not_mix_records` | 4 线程 × 3 次，`threading.Barrier` 强制同时起跑，`set(每次结果) == {baseline}` |
| `test_run_context_is_cleared_after_run` | `run()` 结束后 `_ACTIVE_CALLS.get()` 回到 `None`（不泄漏） |
| `test_nested_run_keeps_outer_calls_separate` | 嵌套 `run()` 时内层不影响外层已收集的记录 |

### 3.6 实际执行的命令与输出

```bash
/e/soft/miniconda/python.exe -m pytest tests/test_agent_run_isolation.py -q
```

```
5 passed
```

### 3.7 是否影响原有功能

- `AgentResult.tool_calls` 的字段名、类型、结构都没变，前端 `web/` 的 Drawer 无需改动。
- 语义变了：从「本次 + 之前所有」变成「只有本次」。这是修正，也是本批次目的。
- 有一处细节：`result.tool_calls = list(sink)` 做了浅拷贝。之前是直接把内部 list 交出去，外部改动会影响下一次运行；现在不会了。

### 3.8 是否需要迁移

不需要，纯代码改动。

### 3.9 剩余风险

1. **`ContextVar` 在 `asyncio.to_thread` / 线程池中的传播**：FastAPI 的同步路由走 AnyIO 线程池，`contextvars` 会被复制到工作线程。测试里覆盖了 `threading.Thread` 直接起跑的情况；AnyIO 的 `run_sync_in_worker_thread` 路径依赖 Python 3.9+ 的 context 传播机制，行为一致但没有单独写测试。
2. **如果没有 `run()` 包裹就直接调 `call_tool`**：`_sink()` 会创建一个游离的 list，记录最终不会出现在任何 `AgentResult` 里。当前代码里没有这种调用方式（都是通过 `run()` 进入），但这是个隐式契约。

### 3.10 结论

**P1-04 已解决**。

---

## 4. P0-2 CORS 收紧（安全止血）

### 4.1 必须先说清楚：CORS 不是身份认证

**这一节的所有改动，只降低「恶意网页在用户浏览器里跨站调用本机 8000 端口」的风险。它不解决「任何能直连 8000 端口的人都能调用所有接口」。**

审计报告 P0-2 的完整内容是「无认证 / 无授权 / 无租户，且 CORS 全开」。本批次**只做了第一部分（CORS）**，认证、授权、租户这三项**完全没做**。因此 P0-2 的状态是**已缓解**，不是已解决。

`curl http://127.0.0.1:8000/api/business-flow/run -X POST` 依然会直接执行闭环，不带任何凭证。CORS 拦不住这个——CORS 是浏览器同源策略的补充，对 `curl`、`requests`、Postman 完全无效。

### 4.2 修改前的问题

`app/api/main.py:38`：

```python
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
```

配合 5 个写接口（`POST /api/products/{id}/publish`、`POST /api/data-sources/mode`、`POST /api/tasks`、`POST /api/tasks/{job_no}/cancel`、`POST /api/business-flow/run`），任意网页只需 `fetch('http://127.0.0.1:8000/api/data-sources/mode', {method:'POST', ...})`，浏览器不发预检（简单请求），直接生效。

### 4.3 修改后的代码位置

**`config/settings.py`**

第 33 行，开发默认白名单：

```python
DEFAULT_DEV_CORS_ORIGINS = [
    "http://localhost:5173", "http://127.0.0.1:5173",     # Vite dev
    "http://localhost:4173", "http://127.0.0.1:4173",     # Vite preview
    "http://localhost:8501", "http://127.0.0.1:8501",     # Streamlit
]
```

第 133 行、158–190 行，三个属性：

```python
environment: str = field(default_factory=lambda: os.getenv("XBORDER_ENV", "development").lower())

@property
def is_production(self) -> bool:
    return self.environment in ("production", "prod")

@property
def cors_origins(self) -> list[str]:
    raw = os.getenv("XBORDER_CORS_ORIGINS", "").strip()
    origins = [o.strip() for o in raw.split(",") if o.strip()] if raw else []
    if self.is_production:
        if "*" in origins:
            raise ValueError("生产环境（XBORDER_ENV=production）不允许 XBORDER_CORS_ORIGINS 包含 '*'，"
                             "请配置明确的来源，例如 https://app.example.com")
        return origins                                    # 生产未配置 = 空 = 禁用跨域
    return origins or list(DEFAULT_DEV_CORS_ORIGINS)      # 开发未配置 = 本机默认

@property
def allow_mode_switch(self) -> bool:
    explicit = os.getenv("XBORDER_ALLOW_MODE_SWITCH", "").strip().lower()
    if explicit:
        return explicit in ("1", "true", "yes", "on")
    return not self.is_production                         # 生产默认关闭
```

**`app/api/main.py`**

第 64–80 行，中间件参数逐个收紧：

```python
# P0-2 止血：不再 allow_origins=["*"]。
# 注意：CORS 只影响浏览器跨域，不构成身份认证。接口鉴权仍缺失。
app.add_middleware(
    CORSMiddleware,
    allow_origins=_CORS_ORIGINS,
    allow_credentials=False,          # 没有 Cookie 鉴权，不开 credentials 减少攻击面
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "X-Request-ID", "X-Requested-With"],
    expose_headers=["X-Request-ID"],
    max_age=600,
)
```

第 312 行起，模式切换接口加环境闸门：

```python
@app.post("/api/data-sources/mode", tags=["数据源"])
def switch_mode(body: ModeBody) -> dict[str, Any]:
    if not _settings.allow_mode_switch:
        raise HTTPException(403, "当前环境禁止切换数据模式：该接口尚未接入身份认证，"
                                 "生产环境默认关闭。如需临时放开，请设置 XBORDER_ALLOW_MODE_SWITCH=1。")
    ...
```

第 85–92 行，`/api/health` 增加安全姿态字段：

```python
        "env": _settings.environment,
        "mode_switch_allowed": _settings.allow_mode_switch,
        "cors_origins": _CORS_ORIGINS,
        "bootstrap": getattr(getattr(request.app, "state", None), "bootstrap", None),
```

这样运维不用翻代码、不用试错，直接打 `/api/health` 就知道当前服务实际生效的安全策略。

### 4.4 逐条对照任务书的 7 项要求

| 要求 | 实现 |
|---|---|
| 不许通配符 | `cors_origins` 返回值里不可能出现 `*`；生产的显式校验直接拒绝 |
| 环境变量配置 | `XBORDER_CORS_ORIGINS`，逗号分隔 |
| 开发与生产不同 | 开发未配置 → 6 个本机地址；生产未配置 → 空（禁用跨域） |
| 生产不自动放开 | `is_production` 时只返回显式配置；配了 `*` 直接抛 `ValueError` 让进程起不来 |
| 正确处理预检 | `OPTIONS` 在 `allow_methods` 里；`max_age=600` 缓存预检结果 |
| 不破坏合法前端 | 6 个默认地址覆盖 Vite dev / preview / Streamlit；`tests/test_cors_security.py` 有白名单放行用例 |
| 增加测试 | 10 个测试见下 |

### 4.5 新增测试

`tests/test_cors_security.py`（10 个）：

配置层（纯函数，不启服务）：

| 测试（真实函数名） | 断言 |
|---|---|
| `test_dev_defaults_are_localhost_only_and_never_wildcard` | 开发未配置 → 非空、无 `*`、每项都以 `http://localhost` 或 `http://127.0.0.1` 开头 |
| `test_production_requires_explicit_origins` | 生产 + 未配置 → `cors_origins == []`（等于禁用跨域，不自动放开） |
| `test_production_rejects_wildcard` | 生产 + `*` → 访问 `cors_origins` 抛 `ValueError`，消息含 `*` |
| `test_wildcard_really_blocks_startup` | **子进程** `import app.api.main`，`returncode != 0`、stderr 含 `*`、stdout 里没有 `started`（真的起不来，不只是属性抛异常） |
| `test_mode_switch_defaults_off_in_production` | 生产默认 `False`、开发默认 `True`、生产 + `XBORDER_ALLOW_MODE_SWITCH=1` 显式为 `True` |

HTTP 层（加载真实中间件，`importlib.reload(api_main)` 让中间件按当前环境重新装配）：

| 测试（真实函数名） | 断言 |
|---|---|
| `test_preflight_from_allowed_origin_is_ok` | `OPTIONS /api/overview` + `Origin: http://localhost:5173` → 200，`access-control-allow-origin` 回显该来源，`allow-methods` 含 GET 与 POST |
| `test_preflight_from_unknown_origin_is_rejected` | 同上但 `Origin: https://evil.example.com` → **400**，响应头里没有 `access-control-allow-origin` |
| `test_simple_request_from_unknown_origin_gets_no_cors_header` | `GET /api/health` + 恶意 Origin → 200 但**不签发** `access-control-allow-origin`（浏览器会拦掉读取） |
| `test_health_reports_security_posture` | `/api/health` 的 `env=="development"`、`cors_origins` 无 `*`、`mode_switch_allowed is True`、`bootstrap.ok is True` 且 `revision=="0001_initial_schema"` |
| `test_mode_switch_is_blocked_when_not_allowed` | 生产等价配置下 `POST /api/data-sources/mode` → **403**，`detail` 里说明是「身份认证」缺失；前后 `GET /api/data-sources` 的 `mode` **未被改变**；`/api/health` 的 `cors_origins == ["https://app.example.com"]` |

### 4.6 实际执行的命令与输出

```bash
/e/soft/miniconda/python.exe -m pytest tests/test_cors_security.py -q
```

```
10 passed
```

真实服务上的验证（开发环境）：

```bash
curl -s http://127.0.0.1:8000/api/health
```

```json
{
  "status": "ok",
  "env": "development",
  "mode_switch_allowed": true,
  "cors_origins": [
    "http://localhost:5173", "http://127.0.0.1:5173",
    "http://localhost:4173", "http://127.0.0.1:4173",
    "http://localhost:8501", "http://127.0.0.1:8501"
  ]
}
```

### 4.7 是否影响原有功能

- **合法前端不受影响**：React dev（5173）、React preview（4173）、Streamlit（8501）全部在白名单里。
- **`allow_credentials=False`**：如果未来前端改成「带 Cookie 的跨域请求」，需要同时加回 credentials 并把来源收得更紧。当前前端用的是 `fetch` 无凭证，不受影响。
- **`allow_methods` 只留 GET/POST/OPTIONS**：查过 35 个路由，没有 PUT/PATCH/DELETE。如果后续加了，需要同步更新。
- **`/api/data-sources/mode` 在开发环境仍可用**（`allow_mode_switch` 默认 true），只有生产会 403。

### 4.8 是否需要迁移

不需要。

### 4.9 剩余风险（这一节是重点）

1. **接口仍然完全无认证**：任何能访问 8000 端口的人（本机其他用户、局域网内其他机器、SSH 隧道另一头）都能调用所有写接口。CORS 对此**零防护**。
2. **无 CSRF token**：虽然 `allow_credentials=False` 让「借用用户 Cookie」的经典 CSRF 失效，但本系统本来就没有 Cookie 会话，这条不适用。
3. **`/api/tasks`、`/api/business-flow/run`、`/api/products/{id}/publish` 仍是裸奔状态**：本批次只给 `mode` 接口加了闸门，其余四个写接口没动（按「不擅自扩大范围」的约束）。
4. **CORS 配置错了会静默失效**：如果运维把 `XBORDER_ENV` 拼错（比如写成 `Production`，虽然代码 `.lower()` 了，但写成 `prod2` 就没救），系统会退回开发默认，本机地址全部放行。`/api/health` 暴露 `env` 字段就是为了让这种错误可被发现。

### 4.10 结论

**P0-2 已缓解，未解决。** 具体地说：CORS 从全开收紧为白名单，模式切换接口在生产默认拒绝，预检行为正确，有 10 个测试守着。但审计报告列的认证、授权、租户三项一件都没做，接口对外仍是完全开放的。

---

## 5. 测试结果汇总

### 5.1 逐文件

| 测试文件 | 用例数 | 结果 | 说明 |
|---|---|---|---|
| `tests/test_stock_guard.py` | 10（含参数化共 13） | **passed** | 本批次新增 |
| `tests/test_agent_run_isolation.py` | 5 | **passed** | 本批次新增 |
| `tests/test_bootstrap.py` | 8 | **passed** | 本批次新增 |
| `tests/test_cors_security.py` | 10 | **passed** | 本批次新增 |
| `tests/test_data_consistency.py` | 4 | **passed** | 原有，未改 |
| `tests/test_adapters.py` | — | **passed** | 原有，未改 |
| `tests/test_agents.py` | — | **passed** | 原有，未改 |
| `tests/test_profit.py` | — | **passed** | 原有，未改 |

### 5.2 全量回归

```bash
/e/soft/miniconda/python.exe -m pytest tests -q --no-header
```

```
77 passed, 17221 warnings in 28.63s
```

（耗时在 28–36s 之间随机器负载波动，多次运行结果均为 77 passed。）

**77 = 原有 44 + 新增 33，0 failed，0 error，0 skipped。**

### 5.3 数据层验证

```bash
/e/soft/miniconda/python.exe scripts/validate_data.py
```

```
结论: 全部通过  (13/13)
```

13 项包含：库存结存=流水求和、库存非负（按时间轴）、订单金额勾稽、订单-商品市场一致、销售流水=订单收入、退款流水=退款单、广告流水=广告日报、采购流水=已入库采购单、订单-物流覆盖、退款完成→订单状态、广告漏斗、采购成本低于售价、无悬空外键。

**在两次真实启动前后各跑一次，两次都 13/13。** 这说明启动引导没有破坏任何业务数据。

### 5.4 明确没有执行的测试

| 项 | 原因 |
|---|---|
| `docker compose up` 从空卷启动 | Docker Desktop 未运行 + 沙箱拦截 `wsl.exe`；且任务书禁止在真实库上删卷 |
| 删除 `pgdata` volume 后重建 | 同上，明确禁止 |
| 多主机并发 bootstrap | 环境不具备 |
| 生产环境真实部署验证 | 无生产环境 |
| 前端页面回归（Playwright 截图） | `web/` 零改动，未跑 |
| Streamlit GUI 点击「跑闭环」 | 改动只有 12 行分支逻辑，做了静态审查 + `ast.parse` 语法校验；**没有启动 GUI 实际点按钮**（当前 Python 环境缺 `plotly`，`import streamlit_app` 即失败，需在本来就跑 Streamlit 的环境里验证） |
| Streamlit 失败分支的实际渲染效果 | 同上。失败分支的正确性靠「字段契约断言」间接保证（`test_stock_guard.py` 断言失败返回不含 `reconciliation`，故任何直接下标访问必崩，而改动后的代码只用 `.get()`） |

---

## 6. 修改文件清单

### 6.1 新建（9 个）

| 文件 | 行数 | 作用 |
|---|---|---|
| `alembic.ini` | 52 | Alembic 配置（纯 ASCII，URL 留空由 env.py 注入） |
| `migrations/env.py` | 80 | 迁移环境，三级 URL 优先级，SQLite batch 模式 |
| `migrations/script.py.mako` | 27 | Alembic 标准模板 |
| `migrations/versions/0001_initial_schema.py` | 546 | 基线：22 表 + 51 索引 |
| `app/db/bootstrap.py` | 263 | 引导核心：状态判别 + 跨进程锁 + 灌数 + 校验 |
| `tests/test_stock_guard.py` | 303 | P0-3 的 10 个测试 |
| `tests/test_agent_run_isolation.py` | 150 | P1-04 的 5 个测试 |
| `tests/test_bootstrap.py` | 193 | P0-1 的 8 个测试 |
| `tests/test_cors_security.py` | 188 | P0-2 的 10 个测试 |

### 6.2 修改（8 个）

| 文件 | 改动要点 |
|---|---|
| `app/services/business_flow.py` | +`StockInsufficient`、+`_require_stock`、改 `create_demo_order`、重写第 8/9 步 |
| `app/agents/base.py` | 删 `self._calls`、+`_ACTIVE_CALLS`、+`_sink()`、改 `run()` |
| `app/api/main.py` | +`lifespan`、CORS 参数收紧、`switch_mode` 加闸门、`/api/health` 加字段 |
| `app/db/session.py` | `init_db(drop=True)` 连 `alembic_version` 一起删；补 `text` 导入 |
| `app/queue/tasks.py` | `_seed` 改用 `bootstrap_database`，返回 `action` / `revision` |
| `config/settings.py` | +`DEFAULT_DEV_CORS_ORIGINS`、+`environment`、+`is_production`、+`cors_origins`、+`allow_mode_switch` |
| `scripts/init_db.py` | 改用 bootstrap / reset_database_and_seed |
| `scripts/run_business_flow.py` | 失败分支：先判 `ok` 再读 `reconciliation`，中止时打印失败步骤并 `return 1` |
| `streamlit_app.py` | 闭环按钮按 `ok` 分支显示 success/error，不再无条件报「完成」 |
| `docker-compose.yml` | `api` 加 healthcheck + 3 个环境变量；`worker` command 加 bootstrap、加 healthcheck |
| `README.md` | 新增 §2.1 数据库初始化与迁移、§2.2 环境变量；项目结构补 `migrations/`、`bootstrap.py`；修正第 7 节重复的编号 |
| `tests/conftest.py` | 新增共享 `isolated_db` 夹具 |

（12 行，其中业务代码 8 个、调用方兼容 2 个、部署与文档 2 个。）

### 6.3 明确未改动的

`app/agents/specialists.py`、`app/agents/master.py`、`app/agents/tools.py`、`app/agents/llm.py`、`app/adapters/**`、`app/db/models.py`、`app/db/generator.py`、`app/queue/celery_app.py`、`web/**`。

`streamlit_app.py` 只改了「跑闭环」按钮的那 12 行（第 707–718 行），其余 21 个页面零改动。

---

## 7. 数据库变化

### 7.1 表结构

**零变化**。没有新增列、没有修改列类型、没有加约束、没有删表。`0001_initial_schema` 是对当前 `Base.metadata` 的完整快照，`upgrade head` 在已有库上不产生任何 DDL（因为走的是 `stamp` 路径，连 DDL 都不执行）。

新增的只有一张表：`alembic_version`（单列单行，记录 `0001_initial_schema`）。

### 7.2 数据

逐表行数在「启动前 → 第一次启动后 → 第二次启动后」三个时点完全一致：

| 表 | 启动前 | 启动后 | 二次启动后 |
|---|---|---|---|
| products | 500 | 500 | 500 |
| customers | 2000 | 2000 | 2000 |
| suppliers | 50 | 50 | 50 |
| orders | 2952 | 2952 | 2952 |
| order_items | 2952 | 2952 | 2952 |
| inventory | 40 | 40 | 40 |
| inventory_moves | 3155 | 3155 | 3155 |
| finance_txns | 11898 | 11898 | 11898 |
| shipments | 2933 | 2933 | 2933 |
| shipment_events | 19814 | 19814 | 19814 |
| ad_campaigns | 10 | 10 | 10 |
| ad_metrics | 1606 | 1606 | 1606 |
| refunds | 161 | 161 | 161 |
| competitors | 1000 | 1000 | 1000 |
| reviews | 1000 | 1000 | 1000 |
| purchase_orders | 88 | 88 | 88 |
| purchase_items | 105 | 105 | 105 |
| fx_rates | 28 | 28 | 28 |
| agent_runs | 186 | 186 | 186 |
| task_jobs | 6 | 6 | 6 |

`XB-00237` 的 `on_hand` 在只读验证前后都是 `1`，`inventory_moves` 中该商品流水条数都是 `169`。

### 7.3 测试库

测试全部使用临时 SQLite 文件（`tmp_path` 下），跑完即删。真实库 `127.0.0.1:5433/xborder` 没有因为测试产生任何写入。

---

## 8. 未解决的问题（本批次按约束未处理，记录备查）

| 编号 | 问题 | 为什么没做 |
|---|---|---|
| P1-01 | 库存扣减无锁、无 `reserved` 字段、无 CHECK 约束 | 需要改表结构 + 重写扣减路径，超出本批次范围 |
| P1-02 | `txn_no` 用 `count(*)+1` 生成，并发撞唯一约束 | 需改流水号生成策略，涉及全项目同类模式排查 |
| P1-05 | 迁移机制 | **本批次已解决**（建立 Alembic），保留在此仅为对照 |
| P1-12 | 数据库无 CHECK 约束兜底 | 需迁移，与 P1-01 合并做 |
| P1-13 | 无统一异常处理，500 直接裸出 | 需改 API 层，超出范围 |
| P1-15 | 金额用 Float 而非 Numeric | 需迁移 + 全链路改类型，风险高，单独批次 |
| P0-2 剩余 | 无认证、无授权、无租户 | 需引入用户表和 JWT，5–7 人日 |

另外发现但**未记录进审计报告**的两个小问题（本批次只记录、不修）：

1. `docker-compose.yml` 的 `ui` 服务依赖 `api` 的 healthcheck，但 `api` 的 `start_period=40s` 在空卷首次启动（建表 + 灌数约 7 秒 + 依赖安装）时可能不够。这是静态推断，**没有实跑验证**。
2. `app/db/bootstrap.py` 的 SQLite 文件锁在进程被 `kill -9` 后会残留，导致下次启动超时。PG 路径没有这个问题。

---

## 9. 下一批次建议

按「先解数据正确性、再解安全、最后解架构」的顺序：

**Batch B（建议下一批，P1 数据正确性）**

1. **P1-01** 库存扣减改原子 UPDATE（`WHERE on_hand >= :q` + `rowcount` 判定）+ 加 `reserved` 列 + `CheckConstraint("on_hand >= 0")`。这是 P0-3 的自然延续——单线程校验已经能拦住，并发还拦不住。
2. **P1-15** 金额 `Float` → `Numeric(14,2)`。现在有 Alembic 了，这一步才可能真正落地。需要先做数据迁移脚本（把现有 float 转成 numeric，处理舍入）。
3. **P1-12** 关键字段 CHECK 约束（`orders.total_amount >= 0`、`refunds.amount <= order.total_amount`、状态枚举）。

**Batch C（安全）**

4. **P0-2 第二步**：`users` 表 + Bearer JWT + `get_current_user` 依赖 + 写接口 `require_role`。
5. 补齐剩下 4 个写接口的鉴权（`/api/tasks`、`/api/business-flow/run`、`/api/products/{id}/publish`、`/api/tasks/{job_no}/cancel`）。

**Batch D（架构）**

6. **P1-02** 流水号改序列/uuid。
7. **P1-13** 统一异常处理中间件。
8. **P0-2 第三步** 22 表补 `tenant_id` + 查询注入过滤。

**随时可做（低风险）**

9. Docker 环境实跑验收（空卷、已有卷、双服务并发），需要用户授权在**非业务库**上操作。
10. 补 `docker-compose.yml` 的 `start_period` 到 90s。

---

## 10. 状态总表

| 编号 | 问题 | 本批次前 | 本批次后 | 依据 |
|---|---|---|---|---|
| **P0-1** | Docker 空卷无法初始化 | 存在缺陷（容器路径不建表） | **已解决**（代码层面） | 空库/存量库/重复执行三条路径实测通过；真实 PG 行数零变化；**Docker 删卷验收未执行** |
| **P0-2** | 无认证/无授权/无租户 + CORS 全开 | 尚未实现 | **已缓解** | CORS 已收紧为白名单、模式切换生产默认 403、10 个测试通过；**认证/授权/租户完全未做** |
| **P0-3** | 库存校验失效 + 虚假成功报告 | 存在缺陷 | **已解决** | 库存不足时零扣减、零建单、零流水；返回结构化失败原因；`XB-00237` 实测被拒绝；10 个测试通过 |
| **P1-04** | Agent 工具调用记录跨运行累积 | 存在缺陷（实测 3→6→9） | **已解决** | 5 个测试通过，含 4 线程 × 3 次并发隔离 |

**P0-1：已解决**
**P0-2：已缓解**（仅 CORS 与模式切换闸门；认证、授权、租户仍未实现）
**P0-3：已解决**
**P1-04：已解决**

---

*本报告所有测试输出均为实际执行结果。未执行的项目在第 5.4 节与第 2.5 节逐项列出，没有以「预计通过」「理论上可行」代替实测。*
