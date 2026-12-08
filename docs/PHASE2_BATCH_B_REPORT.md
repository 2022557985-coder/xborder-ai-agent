# Batch B 交付报告：数据库完整性与库存并发安全专项

> 执行日期：2026-11-28
> 目标库：真实 PostgreSQL 16.15 `127.0.0.1:5433/xborder`（**未删除 Docker volume、未重建/清空业务库、未执行任何 LIVE 店铺操作**）
> 空库与失败恢复演练使用**另建的独立临时库** `xborder_batchb_verify`，验证完已 DROP，最终 `pg_database` 中只剩 `xborder`
> 测试解释器：`/e/soft/miniconda/python.exe`；pytest 通过 `XBORDER_LLM_DISABLED=1` 走确定性模板，不调用外部大模型
> 上游依据：`docs/AUDIT_PHASE2.md`、`docs/PHASE2_BATCH_A_REPORT.md`、`docs/PHASE2_BATCH_B_PLAN.md`

---

## 0. 结论先行

| 问题 | 状态 | 一句话证据 |
|---|---|---|
| **P1-01** 库存原子扣减 / `reserved` / CHECK | **已解决** | 真实 PG 落地 `0002`；6 个 **PG 双连接并发用例** + 16 个生命周期用例通过；40 条 CHECK 中 6 条库存约束；13 项对账 13/13、13 步闭环后仍 13/13、无负库存 |
| **P1-15** Float → Numeric | **已解决（有边界，见 10.2）** | 真实 PG 落地 `0003`，21 列 `double precision → numeric`，迁移前后 `count/sum/md5` **21/21 完全一致**；金额计算改 Decimal、容差统一 0.01；损益三组加总精确平衡、API 金额仍是 JSON number |
| **P1-12** 字段 CHECK 约束 | **已解决（有边界，见 10.3）** | 真实 PG 落地 `0004`，CHECK 从 8 条增至 **40 条**；32 条逐条非法写入被数据库拒绝；合法历史数据可读写；迁移失败恢复演练通过 |

**最终结论：三个问题均已解决。** 依据是真实数据库迁移 + 真实并发测试 + 全量回归，不是「代码已改、单测通过」。
本批**未做 / 无法验证**的事项在 §10 逐条列明，其中最重要的是：**系统没有复式记账，无法验证「财务双分录平衡」**（P1-11 未做），已改为验证流水汇总、利润计算、损益加总与 13 项对账。

---

## 1. 三个问题的原始根因

### 1.1 P1-01 库存扣减无并发保护

| 位置（改造前） | 代码 | 问题 |
|---|---|---|
| `business_flow.py:82-93` | `_require_stock()` 只 `select` 校验 | 检查与写入之间有窗口 |
| `business_flow.py:119` | `inv.on_hand -= qty` | Python 层读改写，两个事务可读到同一 `on_hand` |
| `business_flow.py:225` | `inv.on_hand += quantity` | 采购入库，同上 |
| `business_flow.py:345` | `inv.on_hand += 2` | 退款回库，同上且**硬编码 2** 而非 `qty` |
| `business_flow.py:432` | `inv.on_hand -= mv.qty` | `cleanup_demo()` 反向冲销，同上 |
| 全项目 | `grep -rn "with_for_update\|FOR UPDATE"` → **0 处** | 无行锁 |
| `models.py:155-166` | `inventory` 只有 `on_hand/inbound/reorder_point/safety_stock` | **无 `reserved`**，已下单未发货的货仍算可售 |
| `models.py` | `grep -c "CheckConstraint"` → **0** | 数据库不拦负数 |

后果：并发闭环 → lost update → `on_hand != sum(inventory_moves.qty)` → 对账从 13/13 掉下来；已下单库存可被二次售出；负库存可落库。

### 1.2 P1-15 金额全浮点

`models.py` 中 `Float` 32 处，审计点名 21 个金额/汇率字段，实测数据库列全部 `double precision`（无一个 `numeric`）。误差量级 1e-9，当前规模不构成「算错钱」，真正的问题是结构性的：

1. 无精确小数能力，无法做 `==` 判定；
2. **对账容差实测不是审计报告写的 0.05**：`check_order_amount` 0.05，`check_sales_txn_reconcile` **1.0**、`check_refund_txn_reconcile` **1.0**、`check_ad_spend_reconcile` **2.0**、`check_purchase_reconcile` **1.0**。1.99 美元的广告差异也会判「通过」；
3. 写入侧靠 `round(x + 1e-9, 2)` 补丁（`business_flow.py:50`、`generator.py:143`）；
4. `generator.py:513-520` **两次独立四舍五入**：先算 USD `total_usd`，再对本地币种各字段分别 `/ fx` 并 round，导致非美元站点 32 行订单 `items + shipping - discount` 与 `total` 差 0.0100；
5. 复式记账（P1-11，未做）要求借贷精确相等，浮点做不到。

### 1.3 P1-12 数据库层零 CHECK 约束

`grep -c "CheckConstraint" app/db/models.py` → **0**。现有约束只有 `UniqueConstraint` 3 处、`ForeignKey` 18 处、`index=True` 50 处。任何直连 SQL 都能绕过 Python 校验写入负数、非法状态、非正汇率。

---

## 2. 修改文件清单

### 2.1 新建（12 个）

| 文件 | 作用 |
|---|---|
| `docs/PHASE2_BATCH_B_PLAN.md` | 实施设计与迁移方案（改代码前输出，含 6 个决策点与方案自检） |
| `docs/PHASE2_BATCH_B_REPORT.md` | 本报告 |
| `app/db/money.py` | Decimal 统一入口：`dec / to_unit / to_money / to_rate / as_float / money_str`，`ROUND_HALF_UP` |
| `app/services/inventory_service.py` | 库存四原语 `reserve_stock / commit_reservation / release_reservation / restock_return` + `available_of` |
| `migrations/versions/0002_inventory_reserved.py` | `inventory.reserved` + 6 条库存 CHECK + `inventory_reservations` 表 |
| `migrations/versions/0003_money_numeric.py` | 21 列 `double precision → numeric` |
| `migrations/versions/0004_domain_check_constraints.py` | 32 条业务域 CHECK |
| `scripts/check_schema_drift.py` | ORM ↔ 库结构一致性校验（退出码 0/1/2） |
| `tests/test_reservation_lifecycle.py` | 预留生命周期 16 例（SQLite） |
| `tests/test_inventory_concurrency.py` | 并发 6 例（**PG 独立 schema + Barrier**） |
| `tests/test_money_precision.py` | 精度 / Decimal / API 契约 10 例 |
| `tests/test_check_constraints.py` | CHECK 约束 4 例 |

### 2.2 修改（本批，13 个）

| 文件 | 改动 |
|---|---|
| `app/db/models.py` | `Inventory.reserved` + `available` property；新增 `InventoryReservation`；21 列 `Float → Numeric(18,4)/(18,6)`；14 个表补 32 条 `CheckConstraint`；`inventory_reservations.status` 补 `server_default` |
| `app/services/business_flow.py` | 下单改 `reserve_stock → commit_reservation`；新增 `cancel_order()`；第 6 步入库改原子 UPDATE；第 11 步回库用 `qty`；`cleanup_demo()` 删除预留记录并重算库存；金额改 Decimal；修双重 round；第 7 步投放模拟修 Decimal/float 混算 |
| `app/db/generator.py` | `_money` 改 `to_unit`；修双重 round（`total_local` 由本地币种加减得到）；所有 `Decimal * float` 归一化；`Inventory` 初始化补 `reserved=0` |
| `app/services/reconciler.py` | 5 个金额检查改 `Decimal` 精确比较，容差统一 **0.01**；`check_sales_txn_reconcile` 由「比总额」改为**逐笔核对** |
| `app/services/profit.py` | 金额运算全程 Decimal，出口收敛 4 位 float（比率保持 float） |
| `app/services/analytics.py` | `pnl()` 流水/COGS/库存金额改 Decimal，出口 `as_float()` 收敛成 2 位 JSON number；9 个分析出口全部无 Decimal 泄漏 |
| `app/api/main.py` | `carriers()` 的 `freight` 累加先归一化 float，避免 `float + Decimal` |
| `app/agents/specialists.py` | 选品 Agent 分析层把 `price_usd/cost_usd` 收敛 float |
| `app/services/supplier_service.py` | `reference_cost` 归一化 float，避免 `Decimal * float` |
| `app/services/stress.py` | `_live_products()` 归一化 float，10 个压力场景恢复 |
| `tests/conftest.py` | 新增 `alembic_head_revision()` |
| `tests/test_bootstrap.py` | 版本断言改动态 head、表数改 `len(Base.metadata.tables)`、新增 broker 表误判用例 |
| `tests/test_cors_security.py` | 版本断言改动态 head |
| `tests/test_inventory_concurrency.py` | `_seed()` 零库存时不写 `qty=0` 流水（适配 `ck_move_qty_nonzero`，非降低断言） |

> Batch A 已改的 `README.md`、`streamlit_app.py`、`scripts/run_business_flow.py`、`tests/test_stock_guard.py` 不在本批重复列出。

---

## 3. 数据库迁移版本及内容

| 版本 | 内容 | 真实 PG 结果 |
|---|---|---|
| `0001_initial_schema` | Batch A 基线（22 表） | 起点 |
| `0002_inventory_reserved` | `inventory.reserved`（`Integer NOT NULL default 0`）、6 条库存 CHECK、新表 `inventory_reservations`（含 2 条 CHECK + 唯一键 + 3 个索引） | 27 表 → **28 表**；历史行数 / `on_hand` 合计 / md5 不变 |
| `0003_money_numeric` | 21 列 `double precision → numeric(18,4)` / `numeric(18,6)`；PG 用 `postgresql_using=col::numeric(p,s)`，SQLite 走 `batch_alter_table` | 21/21 列 `count/sum/md5` 指纹**完全一致** |
| `0004_domain_check_constraints` | 32 条 CHECK：金额非负 18、数量/勾稽 4、汇率 3、状态枚举 7 | CHECK 数 **8 → 40**；28 表行数不变；21 列指纹仍一致 |

当前真实 PG：`version = 0004_domain_check_constraints`，28 表，40 条 CHECK，21 个 `numeric` 列。

### 3.1 迁移安全验证（任务书六项，全部执行）

| 场景 | 方法 | 结果 |
|---|---|---|
| 全新空数据库初始化 | 另建 PG 库 `xborder_batchb_verify` → `upgrade head`；另用 SQLite `data/_b0004.db` → `upgrade head` | PG：24 表 / 40 CHECK / 21 numeric 列 / version 0004；SQLite：24 表 / 40 CHECK |
| 现有数据库升级 | 真实 `xborder` 库 0001 → 0002 → 0003 → 0004 | 全部成功，逐次记录基线并比对 |
| 重复执行升级 | 真实 PG 与临时 PG 库各再跑一次 `upgrade head` | 无 `Running upgrade` 输出；版本、CHECK 数、行数三者不变 |
| 迁移失败恢复 | 临时库 `downgrade 0003` → 插入 `status='__BAD__'` 的 orders 行 → `upgrade head` | **EXIT=1**，`CheckViolation: ck_orders_status`；PG 事务性 DDL 整条回滚：版本仍 `0003_money_numeric`、CHECK 数回到 8、脏行原样保留、库仍可查询。按报错定位并删除脏行后重跑 → 成功回到 0004 / 40 CHECK |
| 升级后历史数据完整性 | 升级前后逐表 `count(*)` + 21 列 `count/sum/md5` | 表行数无变化（唯一例外见 7.3）；21 列指纹一致 |
| ORM ↔ 库一致 | `scripts/check_schema_drift.py` 逐列比对类型/nullable/默认值/CHECK 名 | PG 退出码 **0**，SQLite 退出码 **0**；故意 `downgrade 0003` 后能检出 32 条「缺约束」差异，证明脚本有效 |

补充：**完整 downgrade/upgrade 往返**在 SQLite 独立库上验证 `0004 → 0003 → 0002 → 0001 → base → head`，每一级版本/表数/CHECK 数符合预期，回到 head 后结构一致性仍为 0 差异。

> `alembic check` 在本项目会报 FAILED，原因是 Celery/kombu 运行时表（`celery_taskmeta`、`celery_tasksetmeta`、`kombu_message`、`kombu_queue`）不在业务 ORM metadata 里，autogenerate 想生成 `remove_table`。**这不是业务 schema 漂移**，所以验收依据是 `scripts/check_schema_drift.py`（显式排除运行时表），而不是 `alembic check`。

---

## 4. 每个数据库字段迁移前后的类型

严格按 `AUDIT_PHASE2.md` P1-15 的 21 个字段，不增不减（审计原文写 `exchange_rates.rate`，实际表名是 `fx_rates`，按实际执行）。「迁移前 SUM」来自 `data/_pg_money_baseline.json`，迁移后逐列 re-算 `count/sum/md5` 全部一致。

| # | 表.字段 | 迁移前 | 迁移后 | 迁移前 SUM |
|---|---|---|---|---|
| 1 | `products.price_usd` | `double precision` | `numeric(18,4)` | 25713.3100 |
| 2 | `products.cost_usd` | `double precision` | `numeric(18,4)` | 6578.7500 |
| 3 | `orders.fx_rate_usd` | `double precision` | `numeric(18,6)` | 2748.582300 |
| 4 | `orders.items_amount` | `double precision` | `numeric(18,4)` | 1685490.3200 |
| 5 | `orders.shipping_fee` | `double precision` | `numeric(18,4)` | 84554.7200 |
| 6 | `orders.discount` | `double precision` | `numeric(18,4)` | 8656.0200 |
| 7 | `orders.total_amount` | `double precision` | `numeric(18,4)` | 1761389.1000 |
| 8 | `order_items.unit_price` | `double precision` | `numeric(18,4)` | 113691.5200 |
| 9 | `order_items.unit_cost` | `double precision` | `numeric(18,4)` | 29510.2700 |
| 10 | `shipments.freight_cost_usd` | `double precision` | `numeric(18,4)` | 10864.7700 |
| 11 | `ad_campaigns.daily_budget` | `double precision` | `numeric(18,4)` | 45.7500 |
| 12 | `ad_metrics.spend` | `double precision` | `numeric(18,4)` | 5668.9600 |
| 13 | `ad_metrics.attributed_sales` | `double precision` | `numeric(18,4)` | 24156.1800 |
| 14 | `purchase_orders.total_cost_usd` | `double precision` | `numeric(18,4)` | 57212.3000 |
| 15 | `purchase_items.unit_cost` | `double precision` | `numeric(18,4)` | 1106.6600 |
| 16 | `purchase_items.line_total` | `double precision` | `numeric(18,4)` | 57212.3000 |
| 17 | `refunds.amount` | `double precision` | `numeric(18,4)` | 7176.4700 |
| 18 | `finance_txns.amount` | `double precision` | `numeric(18,4)` | 1761673.9000 |
| 19 | `finance_txns.fx_rate_usd` | `double precision` | `numeric(18,6)` | 11709.831500 |
| 20 | `finance_txns.amount_usd` | `double precision` | `numeric(18,4)` | 247695.4100 |
| 21 | `fx_rates.rate` | `double precision` | `numeric(18,6)` | 1127.008800 |

**明确不改**：`competitors.price_usd`（审计清单外，按用户确认的保守默认保留 `Float`）、`suppliers.rating / cost_index / on_time_rate / defect_rate`、`products.length_cm / width_cm / height_cm / rating`、`competitors.rating` 等非金额 Float。

**精度与舍入规则**：金额/单价 `numeric(18,4)` 存 4 位，汇率 `numeric(18,6)` 存 6 位；`ROUND_HALF_UP`（不是 Python 默认的银行家舍入）；展示/JSON 出口 `quantize(0.01)` 到 2 位。比率（`margin / roi / vat_rate / commission_rate`）不是金额，保持 float。

**Python 侧边界**：写账本的路径（`generator.py`、`business_flow.py`）、对账（`reconciler.py`）、损益汇总（`analytics.py`）、利润模型内部（`profit.py`）全部走 Decimal；分析/评分/展示层收敛回 float，保证 `Decimal` 与 `competitors.price_usd` 等遗留 Float 不混算，也保证 JSON 输出是 number。

---

## 5. 库存并发控制机制

### 5.1 字段定义（定死，代码注释与实现一致）

| 字段 | 定义 | 谁写 |
|---|---|---|
| `on_hand` | 实物在库数量，必须等于 `sum(inventory_moves.qty)` | 采购入库 `+`、发货出库 `-`、退款回库 `+` |
| `reserved` | 已被订单占用、尚未出库的数量（货还在仓库，但已承诺） | 下单 `+`、履约 `-`、取消 `-` |
| `available` | 可售数量 = `on_hand - reserved`，**不落库**，由前两者推导 | 只读 property / 查询表达式 |

不变式：`on_hand == sum(inventory_moves.qty)`、`reserved >= 0`、`reserved <= on_hand`、`available >= 0`。
`reserved` 不写进 `inventory_moves`，因为预留不搬动实物，写进去会破坏账实恒等式。

### 5.2 条件 UPDATE + `rowcount`，不用 `SELECT FOR UPDATE`

三个原语都是**单条原子 UPDATE**，条件写在 `WHERE` 里由数据库判定：

```sql
-- 预留：可售足够才占位
UPDATE inventory SET reserved = reserved + :qty, updated_at = now()
 WHERE product_id=:pid AND warehouse=:wh AND on_hand - reserved >= :qty;
-- rowcount == 0 → 库存不足（不先 SELECT 再判空，避免退回读改写）

-- 履约出库：预留转真实出库，同时写一条 sale_out 流水保证账实一致
UPDATE inventory SET on_hand = on_hand - :qty, reserved = reserved - :qty
 WHERE product_id=:pid AND warehouse=:wh AND reserved >= :qty AND on_hand >= :qty;

-- 释放：取消订单归还占位
UPDATE inventory SET reserved = reserved - :qty
 WHERE product_id=:pid AND warehouse=:wh AND reserved >= :qty;
```

`rowcount == 0` 抛 `StockInsufficient` / `ReservationError` 让事务回滚；并发 `commit/release` 的重入分支用 `s.expire_all()` 重读状态，返回 `already_committed` / `already_released`，保证幂等。
PG 在 `READ COMMITTED` 下 `UPDATE` 遇到并发修改会重新求值 `WHERE`，天然正确，少一次往返且无需管理锁生命周期。

### 5.3 真实并发验证（不是单线程模拟）

`tests/test_inventory_concurrency.py` 在 PG 上建随机临时 schema、`search_path` 隔离、`threading.Barrier` 制造真实竞争，两端独立连接：

| 用例 | 断言要点 |
|---|---|
| `test_two_threads_race_for_last_unit` | 恰好 1 成功 1 失败，`available` 最终 0，绝不为负 |
| `test_ten_threads_compete_for_five_units` | 10 线程抢 5 件，成功恰好 5 次 |
| `test_concurrent_insufficient_never_writes` | 不足时不写任何流水/预留 |
| `test_concurrent_commit_does_not_double_deduct` | 并发提交不重复扣减 |
| `test_transaction_failure_leaves_pg_consistent` | 注入异常后 `on_hand/reserved/moves` 全部复原 |
| `test_database_rejects_negative_stock_in_pg` | 数据库层拒绝负库存 |

**SQLite 不适合并发验证**（全局写锁串行化），精度同理（`NUMERIC` 亲和性退化为 `REAL`），所以这两类证据全部来自 PG。

---

## 6. `reserved` 生命周期

```
        下单                    发货/履约                  完成
  ─────────────►  reserved+qty  ─────────►  reserved-qty / on_hand-qty
        │              │                              │
        │ 未发货取消     │ 事务失败                      │ 已出库退货
        ▼              ▼                              ▼
   reserved-qty    rollback：reserved 自动复原      on_hand+qty
  （on_hand 不变）  （库存/流水/预留记录一起回滚）   （reserved 已是 0，不再减）
```

| 函数 | 动作 | 幂等机制 |
|---|---|---|
| `reserve_stock` | `reserved += qty` | `inventory_reservations` 唯一键 `(ref_no, product_id, warehouse)`；重复返回 `already_exists` |
| `commit_reservation` | `reserved -= qty; on_hand -= qty` + `sale_out` 流水 | 状态 `active → committed`，重复返回 `already_committed` |
| `release_reservation` | `reserved -= qty`（`on_hand` 不变） | 状态 `active → released`，重复返回 `already_released` |
| `restock_return` | `on_hand += qty` + `refund_in` 流水 | 退货总是允许 |

`inventory_reservations.status ∈ {active, committed, released}`（数据库 CHECK 强制）。
事务边界：所有原语只操作传入的 session、不内部 commit，由 `session_scope()` 统一提交/回滚。下单事务 = `reserve` → 建 `Order` → 建 `OrderItem` → `commit_reservation` → 写财务流水，同一事务；任何一步抛异常，库存、流水、预留记录一起复原。
`cancel_order()` 按「是否存在 `sale_out` 事实」区分未发货取消（`release`）与已出库退款（`restock_return`），按保守默认**只做服务层函数，未暴露 API**。

闭环第 8 步按用户确认采用「`reserve` 后立即 `commit`（同事务）」，对外 `on_hand` 立即减 2，与 Batch A 行为一致，无需改既有断言。

---

## 7. 历史数据迁移统计

### 7.1 迁移前异常扫描（真实 PG，29 项，结果保存于 `data/_pg_check_scan.json`）

| 类别 | 项数 | 违规行数 |
|---|---|---|
| 待加的 25 条数值/勾稽约束 | 25 | **0** |
| 待加的 7 个状态枚举（历史值 ∪ 代码写入值） | 7 | **0** |
| 已登记、不加约束的历史异常 | 2 | 见下 |

7 个枚举表的历史 distinct 值全部落在允许集合内：`orders` 5 种、`shipments` 4 种、`products.listing_status` 2 种、`refunds` 2 种、`purchase_orders` 2 种、`task_jobs` 2 种、`agent_runs` 1 种。枚举集合额外包含代码会写入但历史未出现的值（如 `orders.cancelled`）。

### 7.2 两类已登记异常（不删除、不改写任何历史行）

| 异常 | 数量 | 成因 | 处理建议 |
|---|---|---|---|
| `orders` 金额不勾稽 | **32 行**（DE 7 / JP 14 / UK 11，偏差恰好 ±0.0100） | `generator.py` 双重 round，仅非美元站点 | 保留原样；新数据已修掉双重 round，严格勾稽；对账容差收到 0.01 恰好能容纳（Decimal `<=` 成立） |
| `refunds.amount > orders.total_amount` | **52 行**（DE 25 / UK 27） | `refunds.amount` 记 USD、`orders.total_amount` 记本地币种，比例恰等于 EUR/GBP 汇率（如 46.45 GBP × 1.27 = 58.9915） | **合法数据**，不是脏数据；明确口径，绝不加「退款不超过订单金额」的 CHECK |

### 7.3 迁移前后数据对比

| 指标 | 0002 前 | 0003 前 | 0004 前 | 0004 后 / 最终 |
|---|---|---|---|---|
| alembic 版本 | `0001_initial_schema` | `0002_inventory_reserved` | `0003_money_numeric` | `0004_domain_check_constraints` |
| 表数 | 27 | 28 | 28 | 28 |
| CHECK 数 | 0 | 8 | 8 | **40** |
| 21 列金额指纹 | — | 21/21 一致（0003 验证） | 21/21 一致 | **21/21 一致** |
| `orders` / `finance_txns` / `products` 行数 | 2952 / 11898 / 500 | 不变 | 不变 | 2952 / 11898 / 500 |
| `inventory.on_hand` 合计 / md5 | 1970 / `a5a7845…` | 不变 | 不变 | 不变 |

唯一表行数变化：`agent_runs` 396 → 561（+165）。这是**全量回归跑 Agent 时写入的运行时记录**，不是业务数据被迁移改写；21 列金额指纹完全一致、所有业务表行数不变，可以佐证。

### 7.4 关于销售流水总体差的排查结论

改造中发现真实 PG 上 `sale` 流水合计 `130718.1600` 与订单折算合计 `130717.8824270000` 相差 `-0.2775730000`。排查结果：

- 不是重复 `ref_id`（0 组）、不是 `ref_id IS NULL`（0 条）、不是 DEMO 流水（0 条）、不是悬空订单引用（0 条）；
- **逐单偏差 max 0.005，> 0.01 的 0 笔**，2811 笔各自的历史舍入残差累积成 0.2776 的总差。

因此把 `check_sales_txn_reconcile` 从「比总额」改为「**逐笔核对**」：既符合它原本的语义（「每笔销售流水都能对上订单金额」），又比总额比较更严格（能抓出两笔互相抵消的错账），且不需要改写一行历史数据。逐笔核对后 13 项对账在 0.01 容差下 13/13。

---

## 8. 新增测试和完整测试结果

### 8.1 新增专项测试（36 个）

| 文件 | 用例数 | 环境 | 覆盖 |
|---|---|---|---|
| `tests/test_reservation_lifecycle.py` | 16 | SQLite | 库存充足 / 刚好满足 / 不足 / 零库存 / 重复执行幂等 / 预留后取消 / 事务失败 / 回滚后账实一致 / CHECK 拒绝负库存 / 履约出库 / 退货回库 |
| `tests/test_inventory_concurrency.py` | 6 | **PG 独立 schema + Barrier** | 两线程争最后一件、10 线程抢 5 件、并发不足不写、并发提交不重复扣减、事务失败一致、DB 拒绝负库存 |
| `tests/test_money_precision.py` | 10 | 混合 | `dec()` 不用二进制尾数、`ROUND_HALF_UP`、21 列 ORM 类型、非金额 Float 保持、DB numeric、容差恰 0.01、sales 逐笔而非总额、pnl 三组加总、API JSON number |
| `tests/test_check_constraints.py` | 4 | SQLite | 40 条约束齐全且与迁移对齐、32 条逐条拒绝非法值、合法历史读写、禁止的约束未被添加 |

### 8.2 完整测试结果

```
$ /e/soft/miniconda/python.exe -m pytest tests -q --no-header
113 passed in 55.59s
```

各文件分布：`test_adapters` 11、`test_agent_run_isolation` 5、`test_agents` 20、`test_bootstrap` 8、`test_check_constraints` 4、`test_cors_security` 10、`test_data_consistency` 4、`test_inventory_concurrency` 6、`test_money_precision` 10、`test_profit` 9、`test_reservation_lifecycle` 16、`test_stock_guard` 10。

**113 = 原有 77 + 新增 36**，无跳过（PG 可用，并发用例未 skip）。

### 8.3 其它验收脚本

| 命令 | 结果 |
|---|---|
| `python scripts/validate_data.py` | 13/13 全部通过；销售额 130,718.16 USD，净利润 35,453.59 USD |
| `python scripts/validate_data.py --json` | EXIT=0，8470 字节，`json.loads` 成功，无 nan/inf |
| `python scripts/check_schema_drift.py`（PG / SQLite） | 均退出 0，「结构一致」 |
| `python scripts/run_business_flow.py`（`XBORDER_LLM_DISABLED=1`） | 13 步全走通，闭环后对账 13/13；随后 `--cleanup` 清理，DEMO 订单/流水/预留记录残留均为 0，`reserved` 合计 0 |
| FastAPI `TestClient` 6 个端点 | `/api/health`、`/api/finance/pnl`、`/api/logistics/carriers`、`/api/analytics/products`、`/api/analytics/ads`、`/api/inventory/alerts` 全部 200，金额均为 float number，无字符串化、无 nan |
| 10 个压力场景 `stress.run_all()` | 每个场景 3 条建议，`demand_spike` 等全部正常产出 |

---

## 9. 77 个原有测试的回归结果

原有 77 个测试**一个未删、断言未降低**，全部通过（113 passed 中的 77 个）。重点回归项：

| 回归项 | 结果 |
|---|---|
| 13 个 Agent / Master Agent | `test_agents.py` 20 例通过，含 `test_master_full_flow_relay`（`failed == []`） |
| 24 个工具 | `test_adapters.py` 11 例 + `test_agents.py` 覆盖 |
| 13 项对账 | `test_data_consistency.py::test_reconciliation_all_pass` + `validate_data.py` 13/13 |
| 13 步业务闭环 | `test_business_flow_keeps_integrity`：`len(steps) == 13`、闭环后 13/13、清理后仍 13/13 |
| 财务双分录 | **无法验证**（系统无复式记账），改为验证 4 项流水对账 + pnl 三组加总精确平衡，见 §10.1 |
| 库存流水 | `check_inventory_balance`、`check_no_negative_stock` 通过 |
| 订单取消与库存释放 | `test_reservation_lifecycle.py` 的 cancel / release / restock 用例通过 |
| API 响应契约 | `test_cors_security.py` 10 例 + 6 个端点 TestClient 验证 |
| Batch A 的 P0-3 库存不足保护 | `test_stock_guard.py` 10 例通过，含失败返回字段契约断言 |

**适配而非降级的断言**（3 处，均在报告/代码注释中写明原因）：

1. `test_bootstrap.py` / `test_cors_security.py` 的版本断言从硬编码 `0001_initial_schema` 改为 `alembic_head_revision()`，表数改为 `len(Base.metadata.tables)` —— 新增迁移后仍能正确断言，不是放宽。
2. `test_inventory_concurrency.py::_seed()` 零库存时不再写 `qty=0` 的 `purchase_in` 流水 —— 新 CHECK `qty <> 0` 的正确适配，`on_hand == sum(moves)` 仍成立（0 = 空集求和）。
3. `test_profit.py` 未改：profit 对外字段保持 4 位 float（内部 Decimal 计算），9 个原有断言全部原样通过。

---

## 10. 未解决的问题和剩余风险

### 10.1 本批明确无法验证

- **财务双分录平衡**：`finance_txns` 是单边现金流台账（`direction in/out`，无借贷配对科目），系统没有复式记账（审计 P1-11 明确列为未做）。所以无法验证「借贷平衡」，本批改为验证：4 项流水汇总 = 订单/退款/采购/广告金额（13 项对账中的第 5-8 项）、`pnl()` 三组加总在 Decimal 下精确成立、13 项对账 13/13。**不把这一点写成已验证。**
- **真实 Docker volume 删除后的冷启动验收**：任务书禁止删除 Docker volume，本批未执行。空库验证用的是另建的独立 PG 库与临时 SQLite 库。

### 10.2 P1-15 的边界

- **SQLite 的 `Numeric` 不生效**：底层退化为 `REAL`，ORM 读回 float。精度与并发的真实验证只能在 PG 做；SQLite 测试只验证「值在 4 位内正确 + 功能正确」。
- **展示/分析层仍用 float**：`profit.py` 对外字段、Agent 评分、压力场景、JSON 出口是 float。这些是比率、评分与对外 number，不是账本计算；`Decimal` 与遗留 `Float`（如 `competitors.price_usd`）混算已在入口归一化消除。
- **`competitors.price_usd` 未纳入 Numeric**：审计清单外，按用户确认的保守默认保留 `Float`。
- **32 行历史 1 分差未改写**：按「不得篡改历史业务数据」保留，对账容差 0.01 恰好容纳。若将来要求严格相等，需要单独的数据修复批次。
- **`0003` 的 downgrade 是安全的但不回到原语义**：数值不丢，但回滚后 ORM 读回 float，代码靠 `dec()` 归一化仍能跑，只是失去 Decimal 精度优势。

### 10.3 P1-12 的边界（3 条约束按方案不加）

| 约束 | 不加的理由 |
|---|---|
| `orders.total_amount = items_amount + shipping_fee - discount` | 32 行历史恰好差 0.0100，加了会误杀合法历史数据；改由 `reconciler.check_order_amount` 在 0.01 容差下守 |
| `refunds.amount <= orders.total_amount` | 跨表 CHECK 不支持；且两者币种口径不同（USD vs 本地币种），52 行是合法数据 |
| `finance_txns.direction IN ('in','out')` | 扫描 0 违规，但审计 P1-12 只点名 status 枚举、未列 direction 字段；按「禁止猜测审计报告中没有列出的字段和约束」不纳入 |

另外：`ck_orders_items_nonneg` 与 `ck_orders_disc_le_items` 在 `orders` 表上逻辑重叠——任何负的 `items_amount` 会同时让 `discount <= items_amount` 失败，PG 先报后者。真实 PG 逐条验证时 **31/32 条**能在报错里看到自己的约束名，第 32 条通过 `pg_constraint.convalidated = True`（ADD CONSTRAINT 时已全表校验通过）确认已生效。这不是约束失效，已在测试结果与本节如实记录。

### 10.4 不属于本批的遗留项

- **P0-2 仍未解决**：认证、授权、`tenant_id` 隔离都未做。Batch A 只收紧了 CORS，CORS 不是身份认证。
- `cancel_order()` 按保守默认只做服务层函数，未暴露 API。
- `alembic check` 因 Celery/kombu 运行时表报 FAILED（非业务漂移），需要时用 `scripts/check_schema_drift.py` 判定。
- SQLite 的 `batch_alter_table` 是**非事务性 DDL**，若迁移中途进程被杀理论可能留下 `_alembic_tmp_*` 表；本次失败恢复演练在 PG 上完成（PG 事务性 DDL 已验证整条回滚），SQLite 该场景未单独演练。
- 全量回归产生 21,495 条 `datetime.utcnow()` DeprecationWarning（既有代码，非本批引入），不影响结果。

---

## 11. 每个问题的解决状态及实际证据

### 11.1 不能用「代码已改、测试通过」代替的真实数据库迁移证据

| 证据 | 数值 |
|---|---|
| 真实 PG 迁移链 | `0001 → 0002 → 0003 → 0004`，四次 `alembic upgrade head` 均 EXIT=0 |
| 0002 升级 | 27 表 → 28 表；新增 `inventory_reservations`；`on_hand` 合计 1970 / md5 不变 |
| 0003 升级 | 21 列 `information_schema` 抽样为 `numeric(18,4)` / `numeric(18,6)`；21/21 `count/sum/md5` 指纹一致 |
| 0004 升级 | `version = 0004_domain_check_constraints`；CHECK 8 → 40；28 表行数不变；21 列指纹仍一致 |
| 重复升级 | 真实 PG 与临时 PG 库二次 `upgrade head` 均无操作，版本/CHECK/行数不变 |
| 失败恢复 | 临时 PG 库制造脏数据 → `upgrade head` EXIT=1（`ck_orders_status`）→ 整条 DDL 回滚（版本 0003、CHECK 8、脏行保留、库可查询）→ 清脏行后重跑成功（0004 / 40 CHECK） |
| 空库初始化 | 独立 PG 库 24 表 / 40 CHECK / 21 numeric 列；独立 SQLite 库 24 表 / 40 CHECK |
| 往返 | SQLite `0004 → 0003 → 0002 → 0001 → base → head`，回到 head 后 drift 0 差异 |
| ORM ↔ 库 | `check_schema_drift.py` PG / SQLite 均退出 0；故意 downgrade 后能检出 32 条差异 |
| 最终业务库状态 | 13/13 对账；DEMO 残留 0；`inventory_reservations` 0 行；`sum(reserved) = 0`；`orders = 2952` |

### 11.2 P1-01：已解决

- 结构：`inventory.reserved` 落库、`available` property、`inventory_reservations` 表、6 条库存 CHECK（含 `reserved <= on_hand`）。
- 代码：四原语条件 UPDATE + `rowcount`，无「先查后更新」；下单/履约/取消/退款/清理全部走事务一致的原子路径；`cancel_order()`、幂等、回滚语义齐备。
- 测试：PG 并发 6 例（两线程争最后一件、10 线程抢 5 件等）+ SQLite 生命周期 16 例；零库存、刚好满足、不足、重复执行、事务失败、回滚账实一致全部覆盖；所有用例断言不出现负库存与重复扣减。
- 回归：13 项对账 13/13、13 步闭环后 13/13、Batch A P0-3 的 10 个用例通过。

### 11.3 P1-15：已解决（边界见 10.2）

- 结构：21 列真实 PG `double precision → numeric`，指纹 21/21 一致，未改写任何数值。
- 代码：`app/db/money.py` 统一 `Decimal(str(x))` + `ROUND_HALF_UP`；写账本、对账、损益、利润内部计算全部 Decimal；修掉 `generator.py` 双重 round，新生成订单严格勾稽（偏差 > 0.0001 的订单数 0）。
- 容差：5 个金额检查从 0.05/1.0/1.0/2.0/1.0 统一到 **0.01**；sales 改逐笔核对。真实 PG 上 `refund/ad/purchase` 三项差值精确为 `0.0000`，订单勾稽 32 行恰好 ±0.0100 通过，sales 逐单 max 0.005 通过 → 13/13。
- 计算验证：`pnl()` 三组加总（`revenue-refunds-cogs`、`opex` 分项、`gross_profit-opex`）在 Decimal 下精确相等；9 个 analytics 出口 `json.dumps` 直接通过、零 Decimal 泄漏；6 个 API 端点金额是 JSON number 且 ≤2 位。
- 未验证项如实记录：复式记账平衡（系统无此结构）。

### 11.4 P1-12：已解决（边界见 10.3）

- 迁移前扫描 29 项，待加的 32 条约束全部 0 违规；7 个状态枚举历史值全部在允许集合内。
- `0004` 落地 32 条 CHECK，库内 CHECK 总数 40（含 0002 的 8 条），约束名与 `models.py` 逐一对齐（drift 0 差异）。
- 真实 PG 上 32 条逐条 UPDATE 非法值：31 条报错直接含对应约束名，第 32 条因约束重叠报同表另一条约束，但 `convalidated=True` 证明已挂载生效；所有非法写入均被 `IntegrityError` 拒绝，全部 rollback，业务数据一行未改。
- 合法历史数据读写 13 次成功；PG `pg_constraint` 中 orders 的 7 条 CHECK 全部 `validated=True`。
- 不加的 3 条约束有明确依据，且 `test_no_forbidden_constraints_were_added` 用断言防止以后误加。

---

## 12. 交付物与临时文件

### 12.1 保留的结构化证据（`data/` 下，供复核）

| 文件 | 内容 |
|---|---|
| `_pg_baseline.json` | 0002 升级前 27 表行数、版本、`inventory.on_hand` 合计/md5 |
| `_pg_money_baseline.json` | 0003 升级前 21 列 `count/sum/md5` |
| `_pg_check_scan.json` | 0004 迁移前 29 项异常扫描结果（含 32/52 行已登记异常） |
| `_pg_pre0004.json` | 0004 升级前 28 表行数、8 条 CHECK、21 列指纹 |

### 12.2 临时探针文件（交付收尾时已清理）

`data/_b0002.db`、`data/_b0003.db`、`data/_b0004.db`、`data/_drift_probe.db`、`data/_validate_final.json`、`data/_validate_final.err` 均为验证过程中的临时产物；报告已自包含全部数值与复现命令，这 6 个文件已在交付收尾时删除，不影响交付。`data/` 下保留的只有 §12.1 的 4 个结构化证据文件与业务库文件；§3 表格中提到的 `data/_b0004.db` 是当时的空库验证记录，如需复现请按 §12.3 新建临时库。

### 12.3 复现命令

```bash
PY=/e/soft/miniconda/python.exe
export XBORDER_DB_URL=postgresql+psycopg://postgres@127.0.0.1:5433/xborder

$PY -m pytest tests -q --no-header                     # 113 passed
$PY scripts/validate_data.py                           # 13/13
$PY scripts/check_schema_drift.py                      # exit 0
$PY -m alembic -c alembic.ini upgrade head             # 重复执行无操作
$PY scripts/check_schema_drift.py --json               # 机器可读
```

---

*本报告中所有「通过 / 一致 / 拒绝」均有实际命令输出支撑；未执行的验收（Docker volume 删除、LIVE 操作、复式记账平衡）已明确标注，未写成完成。*
