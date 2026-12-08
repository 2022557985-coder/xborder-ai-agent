"""金额与汇率的数值处理（P1-15）。

为什么需要这一层
================
改造前所有金额都是 Python `float`，靠 `round(x + 1e-9, 2)` 掩盖误差。
改造后列类型是 `numeric(18,4)` / `numeric(18,6)`，但两种后端行为不同：

    PostgreSQL  写入 Decimal → 读回 Decimal   （精度真实生效）
    SQLite      写入 Decimal → 读回 float     （NUMERIC 亲和性退化为 REAL）

测试库是 SQLite，所以任何金额入口都**必须**能吃 float / int / str / Decimal
四种输入，否则同一段代码在两种后端上行为不一致。

舍入规则
========
金额统一 `ROUND_HALF_UP`（商业惯例四舍五入），不用 Python 默认的
`ROUND_HALF_EVEN`（银行家舍入，会让 0.005 变成 0.00）。

    UNIT  = Decimal("0.0001")  入库精度，对应 numeric(18,4)
    CENT  = Decimal("0.01")    展示/对外精度
    RATE  = Decimal("0.000001") 汇率精度，对应 numeric(18,6)

边界：**比率不是金额**。margin / roi / vat_rate / commission_rate 这类
无量纲比率保持 float，只有"能记进账本的数"才走 Decimal。
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

UNIT = Decimal("0.0001")
CENT = Decimal("0.01")
RATE = Decimal("0.000001")
ZERO = Decimal("0")


def dec(x) -> Decimal:
    """把任意数值归一化成 Decimal。

    用 `Decimal(str(x))` 而不是 `Decimal(x)`：后者会把 float 的二进制尾数带进来，
    `Decimal(0.1)` 会得到 0.1000000000000000055511151231257827...
    """
    if isinstance(x, Decimal):
        return x
    if x is None:
        return ZERO
    if isinstance(x, bool):          # bool 是 int 的子类，单独挡掉避免 True→1
        return Decimal(int(x))
    if isinstance(x, (int, str)):
        try:
            return Decimal(x)
        except InvalidOperation:
            return ZERO
    if isinstance(x, float):
        return Decimal(str(x))
    # numpy 标量等：先转 float 再走字符串
    return Decimal(str(float(x)))


def to_unit(x) -> Decimal:
    """入库精度（4 位），用于写入 numeric(18,4) 的金额/单价。"""
    return dec(x).quantize(UNIT, rounding=ROUND_HALF_UP)


def to_money(x) -> Decimal:
    """展示精度（2 位），用于对外输出、文案与 JSON 序列化前的收敛。"""
    return dec(x).quantize(CENT, rounding=ROUND_HALF_UP)


def to_rate(x) -> Decimal:
    """汇率精度（6 位），用于 fx_rate_usd / fx_rates.rate。"""
    return dec(x).quantize(RATE, rounding=ROUND_HALF_UP)


def as_float(x) -> float:
    """把 Decimal 收敛成 2 位后再转 float，专供 JSON 输出。

    直接 float(Decimal) 会把 4 位小数原样带出去（例如 12.3456），
    前端期望的是 12.35 这种金额形态。
    """
    return float(to_money(x))


def money_str(x, digits: int = 2) -> str:
    """金额格式化，供 f-string 使用（Decimal 直接格式化也支持，这个更明确）。"""
    q = to_money(x) if digits == 2 else dec(x).quantize(
        Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP)
    return f"{q:,.{digits}f}"
