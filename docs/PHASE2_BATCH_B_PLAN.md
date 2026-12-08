# Batch B 实施设计与迁移方案（待确认，未改任何代码）

> 状态：**设计阶段**。本文件只描述现状、方案与风险，**尚未修改任何代码**。
> 调研时间：2026-11-28
> 数据源：真实 PostgreSQL 16.15 `127.0.0.1:5433/xborder`（27 张表，含 Batch A 引入的 `alembic_version`）

---

## 0. 调研结论先行：三处与审计报告不一致的地方

这三条会直接改变实施方案，所以放在最前面。审计报告的结论我不否定，但**实测数据与它的描述有偏差**，必须按实测来。

### 0.1 「对账容差 0.05」低估了实际松紧度

审计 P1-15 写「`reconciler.py:67` 对账 `_approx(tol=0.05)`」。实测 13 项检查的实际容差：

| 检查项 | 实际容差 | 代码位置 |
|---|---|---|
| `check_order_amount` | 0.05 | `reconciler.py:118` |
| `check_sales_txn_reconcile` | **1.0** | `reconciler.py:151` |
| `check_refund_txn_reconcile` | **1.0** | `reconciler.py:165` |
| `check_ad_spend_reconcile` | **2.0** | `reconciler.py:175` |
| `check_purchase_reconcile` | **1.0** | `reconciler.py:186` |

`_approx` 的默认参数是 0.05，但**四个金额类检查各自传了 1.0~2.0**。也就是说：真实发生 1.99 美元的广告流水差异时，对账照样判"通过"。

**影响**：光改 `_approx` 默认值没有意义，必须逐个调用点改。

### 0.2 历史数据里有两类"异常"，成因完全不同，处理方式必须分开

我在 PG 上做了 29 项数值域扫描，只有两项不干净：

**(a) 32 行订单金额不勾稽，偏差恰好都是 0.01**

```
market=DE  n=7   偏差 0.0100000000
market=JP  n=14  偏差 0.0100000000
market=UK  n=11  偏差 0.0100000000
```

根因不是 float 误差，是 `generator.py:513-520` 的**两次独立四舍五入**：

```python
total_usd   = _money(items_usd + shipping_usd - discount_usd)   # 先在 USD 侧 round
items_local = _money(items_usd / fx)                            # 再各自除汇率 round 一次
total_local = _money(total_usd / fx)                            # 再各自除汇率 round 一次
```

USD 侧勾稽成立，但 `items_local + shipping_local - discount_local` 与 `total_local` 因两次独立 round 相差 1 分。**只在非美元站点出现，因为 fx≠1**。

这条很关键：**如果按审计建议把容差收到 0.005，13 项对账立刻变 12/13**。所以收紧容差必须与"修掉双重 round"同时做，且容差取值要能容纳这 32 行历史数据。

**(b) 52 行「退款金额 > 订单金额」，不是脏数据，是字段口径不一致**

```
market=DE cur=EUR  n=25  ratio 1.080（= EUR 汇率）
market=UK cur=GBP  n=27  ratio 1.270（= GBP 汇率）
```

抽样：`RF000004` UK，`order.total_amount=46.45 GBP`，`refund.amount=58.99`，而 `46.45 × 1.27 = 58.9915`。

即：**`refunds.amount` 记 USD，`orders.total_amount` 记本地币种**。这 52 行完全正确。

**影响**：审计 P1-12 把「`refunds.amount` 可大于订单金额」列为要修的问题。**这条约束绝对不能加**——加了会误杀 52 条合法数据。正确处理是明确口径并在文档/注释里写清，跨表断言只能靠触发器，本批不做。

### 0.3 Numeric 在 SQLite 上不生效，精度与并发的真实验证只能在 PG 做

实测（同一段代码，两个后端）：

| 后端 | 写入 `Decimal("123.4567")` 后读回 | `pg_typeof` / `typeof` | `0.1+0.2` |
|---|---|---|---|
| **PostgreSQL** | `Decimal('123.4567')` | `numeric` | `Decimal('0.3000')` 精确 |
| **SQLite** | `float 123.4567` | `real` | 退化为 REAL |

SQLite 没有真正的 DECIMAL 类型，`Numeric(18,4)` 只是一句声明。**测试库是 SQLite**，所以：

- "金额精度"必须**在 PG 上单独验证**，SQLite 测试只能验证"值在 4 位内正确"
- "并发不超卖"必须在 **PG 上用两个真实连接**验证，SQLite 的全局写锁会把并发串行化，测不出竞争
- 代码里所有金额入口必须做类型归一化：`Decimal / float / int / str` 都能吃（因为 SQLite 读回来是 float）

另一个实测坑：SQLite 下用 `text()` 原生 SQL 插 `Decimal` 会直接报 `sqlite3.ProgrammingError: type 'decimal.Decimal' is not supported`，只有 ORM / `Table` 的 typed insert 才走类型处理器。迁移脚本里若用裸 SQL 需要注意。

---

## 1. 三个问题的原始根因

### P1-01 库存扣减无并发保护

| 位置 | 代码 | 问题 |
|---|---|---|
| `business_flow.py:82-93` | `_require_stock()` 只 `select` 校验 | 检查与写入之间有窗口 |
| `business_flow.py:119` | `inv.on_hand -= qty` | Python 层读改写，两个事务可同时读到同一 `on_hand` |
| `business_flow.py:225` | `inv.on_hand += quantity` | 采购入库同上 |
| `business_flow.py:345` | `inv.on_hand += 2` | 退款回库同上，且**硬编码 2** 而非 `qty` |
| `business_flow.py:432` | `inv.on_hand -= mv.qty` | `cleanup_demo()` 反向冲销，同上 |
| `generator.py:465/523/662` | `inv.on_hand += / -= it.qty` | 灌数路径，同上 |
| 全项目 | `grep -rn "with_for_update\|FOR UPDATE"` → **0 处** | 无行锁 |
| `models.py:155-166` | `inventory` 只有 `on_hand/inbound/reorder_point/safety_stock` | **无 `reserved`**，已下单未发货的货仍算可售 |
| `models.py` | `grep -c "CheckConstraint"` → **0** | 数据库不拦负数 |

后果：两并发闭环 → lost update → `on_hand != sum(inventory_moves.qty)` → 对账从 13/13 掉下来。

### P1-15 金额全浮点

`models.py` 中 `Float` 32 处，审计点名 21 个金额/汇率字段，实测数据库列全部是 `double precision`（无一个 `numeric`）。

实测误差量级（审计已测）：1e-9，当前规模不构成"算错钱"。**真正的问题是结构性的**：

1. 无精确小数能力，无法做 `==` 判定
2. 对账容差 1.0~2.0（见 0.1），校验器形同虚设
3. 写入侧靠 `round(x + 1e-9, 2)` 补丁（`business_flow.py:50`、`generator.py:143`）
4. 复式记账（P1-11，未做）要求借贷精确相等，浮点做不到

### P1-12 零 CHECK 约束

`grep -c "CheckConstraint" app/db/models.py` → 0。现有约束只有 `UniqueConstraint` 3 处、`ForeignKey` 18 处、`index=True` 50 处。

---

## 2. P1-01 设计：库存并发安全

### 2.1 字段语义定义（这三个词必须定死，否则实现必然错）

| 字段 | 定义 | 谁写 |
|---|---|---|
| `on_hand` | **实物在库数量**。物理上躺在仓库里的件数 | 采购入库 `+`、发货出库 `-`、退款回库 `+`、盘点调整 `±` |
| `reserved` | **已被订单占用、尚未出库的数量**。货还在仓库，但已承诺给别人 | 下单 `+`、发货出库 `-`、订单取消 `-` |
| `available` | **可售数量** = `on_hand - reserved` | 不落库，由前两者推导 |

**不变式**（必须同时成立）：

```
I1:  on_hand  == sum(inventory_moves.qty)          # 账实一致，现有对账已校验
I2:  reserved >= 0
I3:  reserved <= on_hand                            # 不能把不存在的货预留出去
I4:  available == on_hand - reserved >= 0           # 由 I2/I3 推出
```

**为什么 `reserved` 不写进 `inventory_moves`**：`inventory_moves` 记录的是**实物移动**，`qty` 参与 `I1` 求和。预留不搬动物理货物，写进去会破坏 `I1`。所以 `reserved` 是挂在 `inventory` 行上的独立计数。

**为什么 `available` 不落库**：它是 `on_hand - reserved` 的函数，落库就有两个真相来源。方案用 Python 层 property + 查询时用表达式，不新增列。（备选：PG 生成列 `GENERATED ALWAYS AS (on_hand - reserved) STORED`，但 SQLite 3.31+ 才支持且 Alembic 处理麻烦，收益不抵成本。）

### 2.2 并发控制：条件 UPDATE + `rowcount`，不用 `SELECT FOR UPDATE`

三个原语，全部是**单条原子 UPDATE**，不先读后写：

```python
# ① 预留：available 足够才占位
UPDATE inventory
   SET reserved = reserved + :qty, updated_at = now()
 WHERE product_id = :pid AND warehouse = :wh
   AND on_hand - reserved >= :qty          -- ← 条件在数据库里判定
-- rowcount == 0 → 库存不足（或行不存在）
```

```python
# ② 履约出库：把预留转成真实出库
UPDATE inventory
   SET on_hand = on_hand - :qty,
       reserved = reserved - :qty,
       updated_at = now()
 WHERE product_id = :pid AND warehouse = :wh
   AND reserved >= :qty AND on_hand >= :qty
-- 同时写一条 sale_out 的 inventory_moves(qty=-qty)，保证 I1
```

```python
# ③ 释放：取消订单时把占位还回去
UPDATE inventory
   SET reserved = reserved - :qty, updated_at = now()
 WHERE product_id = :pid AND warehouse = :wh
   AND reserved >= :qty
```

**为什么不用 `SELECT ... FOR UPDATE`**：
- 条件更新把"判断"交给数据库的行锁 + 重读（PG 的 `UPDATE` 在 `READ COMMITTED` 下遇到并发修改会重新求值 `WHERE`），天然正确
- 少一次往返，少一个必须显式管理的锁生命周期
- `rowcount == 0` 是唯一可信的失败信号——它由数据库返回，不是应用推断

**关键约束**：`rowcount == 0` 时必须抛异常让事务回滚，**不能**先 `select` 再判空（那就退回读改写了）。

### 2.3 reserved 生命周期

```
        下单                    发货                    完成
  ─────────────►  reserved+qty  ────────►  reserved-qty / on_hand-qty
                        │                              │
                        │ 取消                          │ 退货
                        ▼                              ▼
                 reserved-qty                    on_hand+qty
                （订单 cancelled）              （reserved 不变，已出过库）

                        │ 事务失败/异常
                        ▼
                    rollback：reserved 自动回到原值（不需要补偿逻辑）
```

四个状态转移对应四个函数（`app/services/inventory_service.py` 新建）：

| 函数 | 动作 | 失败条件 |
|---|---|---|
| `reserve_stock(s, pid, wh, qty, ref_no)` | `reserved += qty` | `available < qty` → `StockInsufficient` |
| `commit_reservation(s, pid, wh, qty, ref_no)` | `reserved -= qty; on_hand -= qty` + 写 `sale_out` 流水 | `reserved < qty` → `ReservationError` |
| `release_reservation(s, pid, wh, qty, ref_no)` | `reserved -= qty` | `reserved < qty` → `ReservationError` |
| `restock_return(s, pid, wh, qty, ref_no)` | `on_hand += qty` + 写 `refund_in` 流水 | 无（退货总是允许） |

**取消订单的两种情况必须分开**（这是最容易做错的地方）：

- **未发货取消**（reserved 还在）：只 `release_reservation`，`on_hand` 不变，说明货没出库
- **已发货后取消/退款**（reserved 已转出库）：`restock_return`，`on_hand += qty`，写 `refund_in` 流水。此时 `reserved` 已是 0，不能再减

判断依据不是 `order.status`，而是 `inventory_moves` 里有没有这条 `sale_out`（或用一个 `order_stock_state` 字段）。**推荐用流水是否存在来判断**，因为它就是事实。

### 2.4 幂等

| 场景 | 机制 |
|---|---|
| 同一 `order_no` 重复下单 | `orders.order_no` 唯一约束 → `IntegrityError` → 捕获后返回 `{"already_exists": True, "order_no": ...}`，不重复扣减 |
| 同一 `ref_no` 重复 reserve | 需要判断"这个 ref_no 预留过没有" → **这是唯一需要额外存储的地方**（见 7.1 决策点） |
| 闭环重复执行 | `run_full_flow()` 开头 `cleanup_demo()` 先清场（现有行为，保留） |
| 迁移重复执行 | Alembic 版本号幂等（已有机制） |

### 2.5 事务边界

- 所有原语**只操作传入的 session，不 commit**，由 `session_scope()` 统一提交/回滚（现有约定，`session.py:71-82`）
- 下单事务 = `reserve` → 建 `Order` → 建 `OrderItem` → `commit_reservation` → 写财务流水，**同一事务**
- 任何一步抛异常 → `session_scope` 回滚 → `reserved` 与 `on_hand` 一起复原，不留半成品
- **禁止在事务内调用跨 session 的函数**（现有 `create_demo_order` 已经是单 session，保持）

### 2.6 CHECK 约束（与 P1-12 合并落地）

```sql
ALTER TABLE inventory ADD CONSTRAINT ck_inventory_on_hand_nonneg  CHECK (on_hand >= 0);
ALTER TABLE inventory ADD CONSTRAINT ck_inventory_reserved_nonneg CHECK (reserved >= 0);
ALTER TABLE inventory ADD CONSTRAINT ck_inventory_reserved_le_onhand CHECK (reserved <= on_hand);
ALTER TABLE inventory ADD CONSTRAINT ck_inventory_inbound_nonneg CHECK (inbound >= 0);
```

`reserved <= on_hand` 是**业务定义约束**（不能预留不存在的货）。有了它，任何绕过 Python 的直连 SQL 也无法制造 `available < 0`。

---

## 3. P1-15 设计：Float → Numeric

### 3.1 字段清单（迁移前后类型）

**A. 审计报告点名的 21 个字段**（严格按清单，不擅自增删）：

| 表 | 字段 | 迁移前 | 迁移后 | 类别 |
|---|---|---|---|---|
| `products` | `price_usd` | `double precision` | `numeric(18,4)` | 单价 |
| `products` | `cost_usd` | `double precision` | `numeric(18,4)` | 单价 |
| `orders` | `fx_rate_usd` | `double precision` | `numeric(18,6)` | 汇率 |
| `orders` | `items_amount` | `double precision` | `numeric(18,4)` | 金额 |
| `orders` | `shipping_fee` | `double precision` | `numeric(18,4)` | 金额 |
| `orders` | `discount` | `double precision` | `numeric(18,4)` | 金额 |
| `orders` | `total_amount` | `double precision` | `numeric(18,4)` | 金额 |
| `order_items` | `unit_price` | `double precision` | `numeric(18,4)` | 单价 |
| `order_items` | `unit_cost` | `double precision` | `numeric(18,4)` | 单价 |
| `shipments` | `freight_cost_usd` | `double precision` | `numeric(18,4)` | 金额 |
| `ad_campaigns` | `daily_budget` | `double precision` | `numeric(18,4)` | 金额 |
| `ad_metrics` | `spend` | `double precision` | `numeric(18,4)` | 金额 |
| `ad_metrics` | `attributed_sales` | `double precision` | `numeric(18,4)` | 金额 |
| `purchase_orders` | `total_cost_usd` | `double precision` | `numeric(18,4)` | 金额 |
| `purchase_items` | `unit_cost` | `double precision` | `numeric(18,4)` | 单价 |
| `purchase_items` | `line_total` | `double precision` | `numeric(18,4)` | 金额 |
| `refunds` | `amount` | `double precision` | `numeric(18,4)` | 金额 |
| `finance_txns` | `amount` | `double precision` | `numeric(18,4)` | 金额 |
| `finance_txns` | `fx_rate_usd` | `double precision` | `numeric(18,6)` | 汇率 |
| `finance_txns` | `amount_usd` | `double precision` | `numeric(18,4)` | 金额 |
| `fx_rates` | `rate` | `double precision` | `numeric(18,6)` | 汇率 |

> 审计原文写的是 `exchange_rates.rate(303)`，实际表名是 `fx_rates`。按实际表名执行。

**B. 审计清单未覆盖、但我认为应纳入的 1 个**：

| 表 | 字段 | 理由 |
|---|---|---|
| `competitors` | `price_usd` | 竞品售价，参与价格带分析；审计的「24 处金额」统计里疑似漏列 |

**这一条我不擅自动手**，列在决策点 7.4 等你确认。

**C. 明确不改的 11 个 Float**（非金额，改了没意义）：

`suppliers.rating / cost_index / on_time_rate / defect_rate`、`products.length_cm / width_cm / height_cm / rating`、`competitors.rating`、`reviews` 无 Float、`products.weight_g` 是 Integer。

> 尺寸（cm）与评分是测量值/无量纲比率，不需要"精确到分"。

### 3.2 精度与舍入规则

| 类别 | 类型 | 规则 |
|---|---|---|
| 金额（USD 记账） | `numeric(18,4)` | 存 4 位，**展示/对外输出时 `quantize(Decimal("0.01"), ROUND_HALF_UP)` 到 2 位** |
| 单价 | `numeric(18,4)` | 同上 |
| 汇率 | `numeric(18,6)` | 6 位（JPY 1 USD ≈ 149.25，6 位够；KRW/VND 级别才需更多） |
| 比率（margin/roi/vat_rate） | **保持 float** | 比率不是金额，不参与精确相等判定；输出时 `round(x, 4)` |
| 数量（qty/on_hand） | `Integer` | 不变 |

**为什么金额存 4 位而不是 2 位**：多币种折算 `amount_local × fx_rate` 的中间值需要比 2 位更高的精度，先存 4 位再在展示层收 2 位，避免"先收 2 位再乘汇率"引入二次误差。这是审计建议（`Numeric(18,4)`）的原意。

**舍入统一用 `ROUND_HALF_UP`**（商业惯例），不用 Python 默认的 `ROUND_HALF_EVEN`（银行家舍入）。这一点必须显式写，否则 `Decimal("0.005")` 会变成 0.00 而不是 0.01。

### 3.3 Python 侧 Decimal 使用边界

**必须用 Decimal**（金额路径）：

| 文件 | 位置 | 改法 |
|---|---|---|
| `business_flow.py` | `_money()` | `round(x + 1e-9, 2)` → `to_money(x)` 返回 `Decimal` 四位 |
| `business_flow.py` | 第 108-126 行订单金额、`_txn()` | 全部改 Decimal 运算 |
| `generator.py` | `_money()`、第 513-536 行、`add_txn()` | 同上；**并修掉双重 round 缺陷**（见 3.4） |
| `profit.py` | `compute_unit_economics()` | 金额项改 Decimal；`margin/roi` 等比率保留 float |
| `analytics.py` | `pnl()` 的 `txn_sum` 与 8 项加减 | `float()` → Decimal，出口量化到 2 位 |
| `reconciler.py` | 5 个金额检查 | 改 Decimal 精确比较 |

**可以留 float**（非金额）：

- `profit.py` 的 `net_margin` / `roi_on_cost` / `breakeven_ad_rate`（比率）
- `analytics.py` 的 `gross_margin_pct` / `net_margin_pct`（百分比展示）
- 所有 `round(x, 2)` 的**展示型**输出（已是最终结果）

**统一入口**（新建 `app/db/money.py`）：

```python
from decimal import Decimal, ROUND_HALF_UP

CENT = Decimal("0.01")
UNIT = Decimal("0.0001")

def dec(x) -> Decimal:
    """任何数值归一化为 Decimal。SQLite 读回来是 float，必须走这里。"""
    if isinstance(x, Decimal):
        return x
    if x is None:
        return Decimal("0")
    return Decimal(str(x))          # str() 避免 float 的二进制尾数

def to_unit(x) -> Decimal:          # 入库：4 位
    return dec(x).quantize(UNIT, rounding=ROUND_HALF_UP)

def to_money(x) -> Decimal:         # 展示：2 位
    return dec(x).quantize(CENT, rounding=ROUND_HALF_UP)
```

`Decimal(str(x))` 而不是 `Decimal(x)`：后者对 float 会把二进制尾数带进来，`Decimal(0.1)` = `0.1000000000000000055511151231257827...`。

### 3.4 修掉双重 round（否则容差收不紧）

`generator.py:513-520` 与 `business_flow.py:108-114` 都有同一个毛病：先算 USD 再各自除汇率 round。

**改法**：本地币种金额直接由本地币种推：

```python
# 旧：两次独立 round，差 1 分
items_local = to_money(items_usd / fx)
total_local = to_money(total_usd / fx)

# 新：先定 items_local，total_local 由本地币种加减得出，勾稽天然成立
items_local = to_money(items_usd / fx)
shipping_local = to_money(shipping_usd / fx)
discount_local = to_money(discount_usd / fx)
total_local = items_local + shipping_local - discount_local      # 减法不引入新舍入
```

**效果**：新写入的订单 `items + shipping - discount == total` 严格成立，容差可以收到 0.005。

### 3.5 历史 32 行怎么处理（关键决策）

三个选项，我推荐 **C**：

| 选项 | 做法 | 评价 |
|---|---|---|
| A | 保留 32 行原样，容差维持 0.05 | 等于不修，审计指出的"校验器太松"没解决 |
| B |  UPDATE 那 32 行的 `total_amount` 使其勾稽 | **篡改历史业务数据，明确禁止** |
| **C** | 保留 32 行原样，容差收到 **0.01**（`<= 0.01` 判过），在报告里逐行列明这 32 条 | 新数据严格勾稽；历史数据不动；容差从 0.05 收紧 5 倍，且不再是"能藏 4 分钱" |

选 C 的依据：偏差恰好是 0.01（不是 0.04），`<= 0.01` 能容纳；同时比 0.05 严格 5 倍，且报告里留痕，不装作没有。

其余 4 个检查（sales/refund/ad/purchase）从 1.0~2.0 收到 **0.01**——迁移后 Decimal 精确，不需要 1 块钱的宽容度。

> 这一项列在决策点 7.5 等你确认。

### 3.6 SQLite / PG 差异（必须写进报告，不能含糊）

| 项目 | PostgreSQL | SQLite |
|---|---|---|
| 列类型 | `numeric` | `real`（NUMERIC 亲和性退化） |
| ORM 读回 | `Decimal` | `float` |
| 精度验证 | **真实有效** | **无效，只能验证值域** |
| 并发验证 | **真实有效** | 全局写锁串行化，测不出竞争 |
| 裸 SQL 插 Decimal | 可以 | **报错**，必须走 typed insert |

所以交付报告里的"精度验证"与"并发验证"章节，证据必须来自 PG，SQLite 结果只能作为"功能正确"的补充。

---

## 4. P1-12 设计：CHECK 约束

### 4.1 约束清单（严格按审计 P1-12 的字段范围）

审计原文的字段清单是：「库存非负（`on_hand>=0`、`reserved>=0`、`inbound>=0`）、金额非负、`qty>0`、`discount<=items_amount`、状态枚举用 `CHECK (status IN (...))`、`fx_rate_usd>0`」。

拆解成具体 DDL：

**A. 库存（审计明确点名）**

```sql
ALTER TABLE inventory ADD CONSTRAINT ck_inventory_on_hand_nonneg   CHECK (on_hand >= 0);
ALTER TABLE inventory ADD CONSTRAINT ck_inventory_reserved_nonneg  CHECK (reserved >= 0);
ALTER TABLE inventory ADD CONSTRAINT ck_inventory_reserved_le_onhand CHECK (reserved <= on_hand);
ALTER TABLE inventory ADD CONSTRAINT ck_inventory_inbound_nonneg   CHECK (inbound >= 0);
ALTER TABLE inventory ADD CONSTRAINT ck_inventory_reorder_nonneg   CHECK (reorder_point >= 0);
ALTER TABLE inventory ADD CONSTRAINT ck_inventory_safety_nonneg    CHECK (safety_stock >= 0);
```

**B. 金额非负（审计泛指，按 3.1 的 21 个字段落地）**

```sql
ALTER TABLE products        ADD CONSTRAINT ck_products_price_pos    CHECK (price_usd > 0);
ALTER TABLE products        ADD CONSTRAINT ck_products_cost_nonneg  CHECK (cost_usd >= 0);
ALTER TABLE orders          ADD CONSTRAINT ck_orders_items_nonneg   CHECK (items_amount >= 0);
ALTER TABLE orders          ADD CONSTRAINT ck_orders_ship_nonneg    CHECK (shipping_fee >= 0);
ALTER TABLE orders          ADD CONSTRAINT ck_orders_disc_nonneg    CHECK (discount >= 0);
ALTER TABLE orders          ADD CONSTRAINT ck_orders_total_nonneg   CHECK (total_amount >= 0);
ALTER TABLE order_items     ADD CONSTRAINT ck_items_price_nonneg    CHECK (unit_price >= 0);
ALTER TABLE order_items     ADD CONSTRAINT ck_items_cost_nonneg     CHECK (unit_cost >= 0);
ALTER TABLE shipments       ADD CONSTRAINT ck_ship_freight_nonneg   CHECK (freight_cost_usd >= 0);
ALTER TABLE ad_campaigns    ADD CONSTRAINT ck_camp_budget_nonneg    CHECK (daily_budget >= 0);
ALTER TABLE ad_metrics      ADD CONSTRAINT ck_ad_spend_nonneg       CHECK (spend >= 0);
ALTER TABLE ad_metrics      ADD CONSTRAINT ck_ad_sales_nonneg       CHECK (attributed_sales >= 0);
ALTER TABLE purchase_orders ADD CONSTRAINT ck_po_cost_nonneg        CHECK (total_cost_usd >= 0);
ALTER TABLE purchase_items  ADD CONSTRAINT ck_pi_cost_nonneg        CHECK (unit_cost >= 0);
ALTER TABLE purchase_items  ADD CONSTRAINT ck_pi_total_nonneg       CHECK (line_total >= 0);
ALTER TABLE refunds         ADD CONSTRAINT ck_refund_amount_nonneg  CHECK (amount >= 0);
ALTER TABLE finance_txns    ADD CONSTRAINT ck_txn_amount_nonneg     CHECK (amount >= 0);
ALTER TABLE finance_txns    ADD CONSTRAINT ck_txn_amount_usd_nonneg CHECK (amount_usd >= 0);
```

`price_usd > 0`（严格大于）而不是 `>= 0`：0 元商品在业务上无意义，且 `check_cost_below_price` 隐含要求 `cost < price`。

**C. 数量与勾稽（审计点名）**

```sql
ALTER TABLE order_items     ADD CONSTRAINT ck_items_qty_pos        CHECK (qty > 0);
ALTER TABLE purchase_items  ADD CONSTRAINT ck_pi_qty_pos           CHECK (qty > 0);
ALTER TABLE inventory_moves ADD CONSTRAINT ck_move_qty_nonzero     CHECK (qty <> 0);
ALTER TABLE orders          ADD CONSTRAINT ck_orders_disc_le_items CHECK (discount <= items_amount);
ALTER TABLE orders          ADD CONSTRAINT ck_orders_total_link    CHECK (total_amount = items_amount + shipping_fee - discount);
```

`ck_orders_total_link` 是**加严项**（审计只说 `discount<=items_amount`）。迁移前必须确认 32 行历史数据能过——**过不了**，所以这条**不能加**。见 4.3。

**D. 汇率（审计点名 `fx_rate_usd>0`）**

```sql
ALTER TABLE orders       ADD CONSTRAINT ck_orders_fx_pos    CHECK (fx_rate_usd > 0);
ALTER TABLE finance_txns ADD CONSTRAINT ck_txn_fx_pos       CHECK (fx_rate_usd > 0);
ALTER TABLE fx_rates     ADD CONSTRAINT ck_fx_rate_pos      CHECK (rate > 0);
```

**E. 状态枚举（审计点名，但没给字段清单）**

| 表.字段 | 枚举集合（历史实际值 ∪ 代码写入值） | 历史实际出现 |
|---|---|---|
| `orders.status` | `pending, processing, in_transit, delivered, refunded, cancelled` | 5 种（无 cancelled） |
| `shipments.status` | `shipped, in_transit, delivered, returned` | 4 种，全出现 |
| `products.listing_status` | `draft, live, paused` | 2 种（无 paused，但代码有） |
| `refunds.status` | `requested, approved, rejected, completed` | 2 种 |
| `purchase_orders.status` | `issued, received, cancelled` | 2 种 |
| `task_jobs.status` | `queued, running, success, failed` | 2 种 |
| `agent_runs.status` | `running, success, failed` | 1 种 |

审计点名的是 `TaskJob.status` / `Shipment.status` / `Product.listing_status` 三个；`orders/refunds/purchase_orders/agent_runs` 是我按同一原则扩展的，**请确认是否纳入**（决策点 7.6）。

**F. 不加的约束，及理由**

| 审计提到的 | 为什么不加 |
|---|---|
| `refunds.amount <= orders.total_amount` | 跨表，CHECK 不支持；且口径不同（USD vs 本地币种），加了误杀 52 行 |
| 复式记账借贷平衡 | 系统没有复式记账（`finance_txns` 是单边流水），P1-11 未做 |

### 4.2 迁移前历史异常扫描（已完成，结果如下）

29 项扫描，2 项不干净（详见 0.2）：

| 检查 | 异常行数 | 结论 |
|---|---|---|
| `inventory.on_hand < 0` | 0 | 可以加约束 |
| `inventory.inbound < 0` | 0 | 可以加 |
| `inventory.reorder_point/safety_stock < 0` | 0 | 可以加 |
| `orders.*` 任一金额 < 0 | 0 | 可以加 |
| `orders.discount > items_amount` | 0 | 可以加 |
| `orders.fx_rate_usd <= 0` | 0 | 可以加 |
| **`orders` 金额不勾稽（tol 0.01）** | **32** | **不加 `total = items+ship-disc` 约束** |
| `order_items.qty <= 0` | 0 | 可以加 |
| `order_items.unit_price/unit_cost < 0` | 0 | 可以加 |
| `products.price_usd <= 0` | 0 | 可以加 |
| `products.cost_usd < 0` | 0 | 可以加 |
| `refunds.amount < 0` | 0 | 可以加 |
| **`refunds.amount > order.total_amount`** | **52** | **口径问题，不加约束**（见 0.2b） |
| `finance_txns.amount_usd < 0` | 0 | 可以加 |
| `finance_txns.direction not in (in,out)` | 0 | 可以加 |
| `ad_metrics.spend < 0` | 0 | 可以加 |
| `purchase_items.qty <= 0` | 0 | 可以加 |
| `fx_rates.rate <= 0` | 0 | 可以加 |
| 其余 11 项 | 0 | 可以加 |

**处理建议**：不删除、不改写任何历史行。32 行 1 分差与 52 行口径差都**只记录、不处理**，在报告里逐类列明行数与成因。

### 4.3 关于 `ck_orders_total_link` 的取舍

想加 `total_amount = items_amount + shipping_fee - discount` 这条最有力的约束，但 32 行历史数据过不了。

三个选择：

1. **不加**（推荐）：保持数据不动，用对账（容差 0.01）在应用层守住；`discount <= items_amount` 仍然加
2. 加 `NOT VALID`（PG 特性）：新数据强制，老数据不校验。**但 SQLite 不支持 `NOT VALID`**，会导致 SQLite 测试库与 PG 行为不一致
3. 先修 32 行再加：违反"不得篡改历史数据"

推荐 1。这条列在决策点 7.5。

---

## 5. 迁移方案

### 5.1 版本规划

| 版本 | 内容 | 可独立回滚 |
|---|---|---|
| `0002_inventory_reserved_and_stock_checks` | 加 `inventory.reserved` 列 + 库存 CHECK（含 `reserved <= on_hand`） | 是 |
| `0003_money_to_numeric` | 21（+1）个金额/汇率列 `double precision` → `numeric` | 是（有精度损失风险，见 5.4） |
| `0004_domain_check_constraints` | 金额非负、qty>0、状态枚举 | 是 |

**为什么拆三个而不是一个**：出问题时能定位到"是库存改坏了"还是"是金额改坏了"，回滚粒度更细。三个版本都只做 DDL，不做数据改写。

### 5.2 DDL 生成方式

PG 上 `ALTER COLUMN TYPE numeric(18,4)` 会**自动做 `USING col::numeric(18,4)`**，即按 4 位四舍五入。Alembic 的 `op.alter_column(type_=sa.Numeric(18,4))` 在 PG 上生成的 DDL 不带 `USING`，需要显式：

```python
op.alter_column("orders", "total_amount", type_=sa.Numeric(18, 4),
                existing_type=sa.Float(),
                postgresql_using="total_amount::numeric(18,4)")
```

SQLite 不支持 `ALTER COLUMN TYPE`，Alembic 会走 `batch_alter_table`（`env.py` 已配 `render_as_batch=True`），实际是「建新表 → 拷数据 → 删旧表 → 改名」。**SQLite 上 numeric 仍退化为 real**，这一步只是让 ORM 声明与库一致。

### 5.3 迁移失败时的恢复策略

| 失败点 | 现象 | 恢复 |
|---|---|---|
| CHECK 校验失败（有脏数据） | `ALTER TABLE ... ADD CONSTRAINT` 报错，整条事务回滚 | 库结构不变，服务仍可用；按报错里的 `violates check constraint` 定位行，处理后重跑 |
| 类型转换溢出 | 值超出 `numeric(18,4)` 范围（整数位超过 14 位） | 已扫：最大 `total_amount` 约 1.2e6，远小于 1e14，不会溢出 |
| 迁移中途进程被杀 | 版本表停在旧版本，DDL 部分执行 | PG 的 DDL 在事务内，自动回滚；SQLite 的 batch 模式可能留下 `_alembic_tmp_xxx` 临时表，需手工清理（写进报告） |
| 迁移后 ORM 与库不一致 | `column does not exist` | 有 `0004` 后的结构一致性校验脚本（见 5.5） |

### 5.4 回滚的精度损失（必须写清楚）

`0003` 的 `downgrade()` 把 `numeric(18,4)` 改回 `double precision`：

- 数值本身不会丢（4 位小数在 float64 里能精确表示到约 15 位有效数字）
- 但**回滚后再升级**，`numeric` 会重新量化到 4 位，值不变
- 真正的风险是：回滚后代码仍是 Decimal 逻辑，ORM 读回 float，`dec()` 归一化能处理 → 不会崩，但精度优势丢失

**结论**：downgrade 是安全的（不丢数据），但只是"代码能跑"，不是"回到 Batch A 的精度语义"。报告里会写明。

### 5.5 三态验证

| 场景 | 验证方法 |
|---|---|
| 全新空库 | 临时 SQLite 文件 + 临时 PG database（`xborder_batchb_verify`，**新建独立库，不碰 xborder**）→ `upgrade head` → 22 表 + 新列 + 新约束齐全 |
| 现有库升级 | 真实 `xborder` 库 → 升级前后逐表行数比对 + 对账 13/13 + 抽样金额值比对 |
| 重复执行 | 连跑两次 `upgrade head`，第二次无操作，版本号不变 |
| ORM ↔ 库一致 | 新脚本 `scripts/check_schema_drift.py`：用 `Base.metadata` 与 `inspect(engine)` 逐列比对类型/nullable/默认值，输出差异；差异非空则退出码 1 |

**不删 Docker volume、不重建 `xborder` 库**。空库验证用**另建的临时库**（PG 上 `createdb xborder_batchb_verify`），验证完 DROP。这一点在批次开始前会明确告知。

### 5.6 ORM 改动

```python
# inventory 加列
reserved: Mapped[int] = mapped_column(Integer, default=0, server_default="0")

@property
def available(self) -> int:
    return int(self.on_hand) - int(self.reserved)
```

金额列 `Float` → `Numeric(18, 4)` / `Numeric(18, 6)`，`Mapped[Decimal]`。

`__table_args__` 补 `CheckConstraint(...)`，与迁移里的约束名逐一对齐（名字必须一致，否则 `alembic check` 会报 drift）。

---

## 6. 测试方案

### 6.1 P1-01 必测 9 类（对应任务书）

| # | 场景 | 预期 | 测试环境 |
|---|---|---|---|
| 1 | 库存充足 | reserve 成功，available 减少 qty | SQLite |
| 2 | 刚好满足 | `available == qty` 时成功，之后 available=0 | SQLite |
| 3 | 库存不足 | 抛 `StockInsufficient`，`reserved` 与 `on_hand` 都不变 | SQLite |
| 4 | 零库存 | 抛 `StockInsufficient` | SQLite |
| 5 | **两个并发请求争最后一件** | 恰好 1 个成功、1 个抛 `StockInsufficient`；`available` 最终为 0，**绝不为负** | **PG，两个独立连接 + Barrier** |
| 6 | 同一请求重复执行 | 第二次返回 `already_exists`，`on_hand/reserved` 不再变化 | SQLite |
| 7 | 预留后取消订单 | `reserved` 归零，`on_hand` 不变，订单 `cancelled` | SQLite |
| 8 | 扣减过程中事务失败 | 注入异常 → 回滚 → `on_hand`/`reserved`/`moves` 三者与事务前完全一致 | SQLite |
| 9 | 事务回滚后账实一致 | `on_hand == sum(moves)` 且 `reserved == 0` | SQLite |

**并发测试（#5）的具体做法**：

```python
# 不是"多线程跑一遍看结果"，而是可控地制造竞争
with engine.connect() as c1, engine.connect() as c2:
    barrier = threading.Barrier(2)
    # 两端都先 BEGIN，都读完 available=1，再同时 UPDATE
    # 依赖 PG 的行锁：一个 UPDATE 成功 rowcount=1，另一个 rowcount=0
```

必须断言：**成功数 == 1**，失败数 == 1，`available >= 0`，`reserved == 1`（或 0 视 commit 策略）。

另外补一个"批量压测"：10 线程 × 抢 5 件，断言成功恰好 5 次。

### 6.2 P1-15 必测

| # | 断言 |
|---|---|
| 1 | **PG 上**：写入 `Decimal("0.1")+Decimal("0.2")` 读回 `Decimal("0.3000")`，`==` 成立 |
| 2 | 21 个字段的 `information_schema` 类型全是 `numeric`，`numeric_precision=18` |
| 3 | ORM 声明与库一致（`check_schema_drift.py` 退出码 0） |
| 4 | 迁移前后每列 `SUM` 差值为 0（PG 上 `sum(float_col)` vs `sum(numeric_col)` 逐列比对，先备份到临时表） |
| 5 | 对账 13 项在容差 0.01 下仍全通过 |
| 6 | `pnl()` 的 8 项加总在 Decimal 下精确等于 `net_profit` |
| 7 | API 响应里金额仍是 JSON number（不是字符串），且小数位 ≤ 2 |

### 6.3 P1-12 必测

| # | 断言 |
|---|---|
| 1 | 每条约束都有"插入非法值被数据库拒绝"的用例（`IntegrityError`，且错误信息含约束名） |
| 2 | 合法历史数据仍可读、可更新（抽样 100 行做 update 后回滚） |
| 3 | 约束数量与 4.1 清单一一对应（查 `pg_constraint` / `sqlite_master`） |
| 4 | 迁移前的 29 项扫描在迁移后仍然全 0（除已登记的 32/52 行） |

### 6.4 回归范围

原有 **77 个** 测试全部保留，一个不删、断言不降。另外重点回归：

- 13 个 Agent（`test_agents.py` 20 个用例）
- Master Agent（同上）
- 24 个工具（`test_agents.py` 覆盖）
- 13 项对账（`test_data_consistency.py` + `validate_data.py`）
- 13 步闭环（`test_stock_guard.py` 的 full_flow 用例）
- 库存流水（`test_data_consistency.py`）
- Batch A 的 P0-3 保护（`test_stock_guard.py` 10 个用例）

**已知会被迫调整的断言**（不是降低，是适配新语义，会在报告里逐条说明）：

| 测试 | 原断言 | 新断言 | 原因 |
|---|---|---|---|
| `test_create_order_success_deducts_and_reports_truthfully` | `on_hand` 10→8 | `on_hand` 10→8 **且** `reserved` 回到 0 | 新增字段 |
| `test_full_flow_success_path_still_works` | `after+2==on_hand` | 同上，另加 `reserved==0` | 同上 |
| `test_profit.py` 的金额断言 | 直接比 `float` | 比 `Decimal`（`== Decimal("12.34")`） | 类型变了 |

**关于「财务双分录平衡」**：这套系统**没有复式记账**，`finance_txns` 是单边现金流台账（`direction in/out`，无借贷配对科目）。审计 P1-11 明确列为未做项。所以本批**无法验证"双分录平衡"**，只能验证「流水汇总 = 订单/退款/采购/广告金额」这 4 项对账。这一点会在报告里如实写明，不会假装做了。

---

## 7. 需要你确认的决策点

### 7.1 reserved 的幂等追踪：要不要新增 `inventory_reservations` 表？

**问题**：只靠 `inventory.reserved` 一个计数，无法回答"这个 `ref_no` 预留过没有""该释放多少"。

| 方案 | 做法 | 优点 | 缺点 |
|---|---|---|---|
| **A（推荐）** | 新增表 `inventory_reservations(id, product_id, warehouse, qty, ref_no, status, created_at, updated_at)`，`status ∈ active/committed/released` | 幂等天然成立（`ref_no` 唯一）；能查"谁占了多少"；取消/发货时按记录精确释放 | 多一张表，多 1 个迁移 |
| B | 不加表，幂等靠 `orders.order_no` 唯一约束 | 改动最小 | 只能保证"重复下单"幂等；预留/释放的幂等无法保证；无法回答"该释放多少" |

**我推荐 A**，因为任务书明确要求「订单创建、库存预留、库存扣减、库存释放必须具备事务一致性」「重复执行必须幂等」「订单取消、失败和履约必须正确处理预留库存」——这三条没有记录表就做不到。

### 7.2 闭环第 8 步的语义

| 方案 | 第 8 步 | 对外行为 | Batch A 测试 |
|---|---|---|---|
| **A（推荐）** | `reserve` → 立即 `commit`（同事务） | `on_hand` 立即减 2，与现在完全一致 | 全部通过，无需改断言 |
| B | 只 `reserve`，第 10 步发货时 `commit` | 第 8 步后 `on_hand` 不变、`reserved=+2` | `test_full_flow_success_path_still_works` 需改断言 |

推荐 A：闭环是"演示全流程"，下单即出库符合演示意图；同时 `reserve`/`commit` 两个原语都真实走了一遍，不是"写了没调用"。

### 7.3 要不要实现 `cancel_order()`

任务书要求「订单取消、失败和履约必须正确处理预留库存」。系统目前**没有订单取消功能**（`order_service.py` 只读）。

- **需要新增** `cancel_order(order_no)`：未出库 → `release`；已出库 → `restock_return` + 写 `refund_in`
- 是否要暴露成 API `POST /api/orders/{order_no}/cancel`？**建议不暴露**（无鉴权，且会扩大 API 面），只做服务层函数 + 测试

### 7.4 `competitors.price_usd` 是否纳入 Numeric

审计清单 21 个字段里没有它，但它确实是竞品售价（当前 1000 行，全部 `double precision`）。

- 纳入：一致性更好，价格带分析精确
- 不纳入：严格遵循"审计清单"

**我倾向纳入**，但它超出审计清单，按你的指令「禁止猜测审计报告中没有列出的字段」，所以我**默认不纳入**，等你确认。

### 7.5 32 行 1 分差：对账容差取 0.01 还是保持 0.05

见 3.5。推荐 0.01（能容纳现有 32 行，比 0.05 严格 5 倍）。另一个选择是 0.02/0.005——0.005 会让 13 项变 12 项。

### 7.6 状态枚举 CHECK 覆盖范围

审计点名 3 个（`task_jobs.status`、`shipments.status`、`products.listing_status`）。我建议扩到 7 个（+`orders`、`refunds`、`purchase_orders`、`agent_runs`）。

风险：以后新增状态必须改迁移。若你希望保守，就只做审计点名的 3 个。

---

## 8. 方案自检

| 任务书要求 | 方案是否覆盖 | 说明 |
|---|---|---|
| P1-01 原子扣减，不用先查后更新 | ✅ | 2.2 三条条件 UPDATE + rowcount |
| P1-01 增加 reserved | ✅ | 2.1，`Integer default 0` |
| P1-01 明确 available/on_hand/reserved 定义 | ✅ | 2.1 表格 + 4 条不变式 |
| P1-01 条件更新防超卖 | ✅ | 2.2，条件写在 `WHERE` 里 |
| P1-01 事务一致性 | ✅ | 2.5，单 session、不内部 commit |
| P1-01 幂等 | ✅ | 2.4 + 决策点 7.1 |
| P1-01 取消/失败/履约处理预留 | ✅ | 2.3 状态机 + 7.3 |
| P1-01 CHECK 约束 | ✅ | 2.6 |
| P1-01 必须验证并发 | ✅ | 6.1 #5，#9 用 PG 双连接 |
| P1-15 确定字段（以审计为准） | ✅ | 3.1 A 表 21 个；超出清单的 1 个列在 7.4 待确认 |
| P1-15 检查 ORM/库/Python/API | ✅ | 3.1 + 3.3 + 6.2 #7 |
| P1-15 Decimal，不用 float 算金额 | ✅ | 3.3 边界表 |
| P1-15 Alembic 真实迁移 | ✅ | 5.1 `0003` |
| P1-15 精度与舍入规则 | ✅ | 3.2，`ROUND_HALF_UP` |
| P1-15 历史数据迁移前后差异 | ✅ | 6.2 #4 |
| P1-15 验证利润/流水/对账 | ✅ | 6.2 #5#6；**双分录无法验证，已说明** |
| P1-12 按审计字段清单 | ✅ | 4.1 A-E，扩展项列在 7.6 |
| P1-12 迁移前扫描异常 | ✅ | 4.2（29 项已扫完） |
| P1-12 输出异常数量与建议 | ✅ | 4.2 + 0.2 |
| P1-12 不删/不改历史 | ✅ | 4.2 明确 |
| P1-12 验证非法数据被拒 | ✅ | 6.3 #1 |
| P1-12 验证合法数据可读写 | ✅ | 6.3 #2 |
| 迁移安全（空库/升级/重复/失败恢复/完整性/ORM 一致） | ✅ | 5.3-5.5 |
| 不删 volume、不重建库 | ✅ | 5.5 用另建临时库 |
| 回归 77 个测试 | ✅ | 6.4，含 3 条需调整的断言（已列明原因） |
| 不冒充 LIVE | ✅ | 全程 MOCK/本地 PG |

**自检发现的缺口（诚实列出）**：

1. **并发测试在 SQLite 上无效**，必须 PG。若你不用 PG 环境，这项只能降级为"单线程 + 条件更新语义验证"，那就不满足"不能只测试单线程"。**这是本方案最大的外部依赖**。
2. **`ck_orders_total_link` 加不了**（32 行历史数据），只能靠对账守。这是妥协，已写明。
3. **复式记账平衡无法验证**（系统没有）。
4. **`inventory_reservations` 表是否新增尚未确定**（7.1），这会影响 2.4 幂等与 2.3 释放的实现复杂度。

---

## 9. 预计改动范围（供你判断工作量）

| 类型 | 文件 | 说明 |
|---|---|---|
| 新建 | `app/db/money.py` | Decimal 归一化与舍入 |
| 新建 | `app/services/inventory_service.py` | reserve/commit/release/restock 四原语 |
| 新建 | `migrations/versions/0002_*.py` | `inventory.reserved` + 库存 CHECK |
| 新建 | `migrations/versions/0003_*.py` | 21 列 Float→Numeric |
| 新建 | `migrations/versions/0004_*.py` | 金额/qty/状态 CHECK |
| 新建 | `scripts/check_schema_drift.py` | ORM ↔ 库一致性校验 |
| 新建 | `tests/test_inventory_concurrency.py` | 并发（PG） |
| 新建 | `tests/test_money_precision.py` | 精度（PG + SQLite） |
| 新建 | `tests/test_check_constraints.py` | 约束拒绝非法值 |
| 新建 | `tests/test_reservation_lifecycle.py` | 预留生命周期 |
| 修改 | `app/db/models.py` | 22 列类型 + `reserved` + CheckConstraint |
| 修改 | `app/services/business_flow.py` | `_money`、双重 round、第 8 步走 reserve+commit、第 11 步回库用 qty |
| 修改 | `app/services/reconciler.py` | 5 个容差 + Decimal 比较 |
| 修改 | `app/services/profit.py` | 金额改 Decimal |
| 修改 | `app/services/analytics.py` | `pnl()` 改 Decimal |
| 修改 | `app/db/generator.py` | `_money`、双重 round |
| 修改 | `app/services/order_service.py` | 加 `cancel_order()`（若 7.3 确认） |
| 修改 | `app/services/product_service.py` / `analytics.py` | 读取 available |

**不动**：`app/agents/**`、`app/api/main.py` 的路由签名、`web/**`、`streamlit_app.py`、Celery 架构、数据库选型。

---

*本方案未修改任何代码。等你确认第 7 节的 6 个决策点后，我会按 0002 → 0003 → 0004 的顺序落地，每一步先迁移再改代码再跑测试，一步一报。*
