"""库存原语：预留 / 履约出库 / 释放 / 退货回库 / 盘点调整（P1-01）。

文件分两段：
  上半段「原语」——接收 Session、不 commit、靠条件 UPDATE + rowcount 判定；
  下半段「服务」——自己开 session_scope、带权限闸门，供 API / Tool 调用。

设计要点（改动前务必读完）
=========================
1. **全部使用单条条件 UPDATE + rowcount 判定**，不做「先 SELECT 再改」。
   条件写在 WHERE 里由数据库求值：PostgreSQL 在 READ COMMITTED 下遇到并发
   修改会重新求值 WHERE 子句，所以两个事务同时抢最后一件时，必然只有一个
   rowcount=1，另一个 rowcount=0。
2. **rowcount == 0 就抛异常**，让外层 session_scope 回滚。绝不"查一下再说"。
3. **函数内部不 commit**，事务边界交给调用方的 session_scope。
4. 字段语义：
      on_hand  实物在库   reserved  已占用未出库   available = on_hand - reserved
   预留（reserve）只动 reserved；履约（commit）同时动 reserved 与 on_hand；
   释放（release）只动 reserved；退货回库（restock）只动 on_hand；
   盘点调整（adjust）只动 on_hand，正负都写一条流水。
   只有真实货物移动才写 inventory_moves，保证 on_hand == sum(moves.qty)。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.db.models import (Inventory, InventoryAdjustment, InventoryMove,
                           InventoryReservation, Product, Supplier)
from app.db.session import session_scope
from app.security.guard import require_permission


class ReservationError(RuntimeError):
    """预留状态异常（重复提交、释放已释放的预留、数量超过已预留）。"""


class StockInsufficient(RuntimeError):
    """可售库存不足。携带结构化字段，便于接口/界面如实展示差额。"""

    def __init__(self, sku: str, warehouse: str, required: int, available: int):
        self.sku = sku
        self.warehouse = warehouse
        self.required = required
        self.available = available
        super().__init__(
            f"库存不足：{sku}（{warehouse}）需要 {required} 件，实际可售 {available} 件"
        )

    def to_dict(self) -> dict:
        return {"reason": "stock_insufficient", "sku": self.sku, "warehouse": self.warehouse,
                "required": self.required, "available": self.available}


def _check_qty(qty: int) -> int:
    qty = int(qty)
    if qty <= 0:
        raise ValueError(f"库存操作数量必须为正整数，收到 {qty}")
    return qty


class AdjustError(RuntimeError):
    """盘点调整被拒绝。

    和 StockInsufficient 一样携带结构化字段：前端要能把「为什么不让改」
    直接展示出来，而不是只看到一个 400。
    """

    def __init__(self, message: str, *, code: str = "adjust_rejected",
                 detail: dict[str, Any] | None = None):
        self.code = code
        self.detail = detail or {}
        super().__init__(message)

    def to_dict(self) -> dict[str, Any]:
        return {"reason": self.code, "message": str(self), **self.detail}



def _inv_row(s: Session, product_id: int, warehouse: str) -> Inventory | None:
    return s.scalar(select(Inventory).where(Inventory.product_id == product_id,
                                            Inventory.warehouse == warehouse))


def _sku_of(s: Session, product_id: int) -> str:
    from app.db.models import Product

    p = s.get(Product, product_id)
    return p.sku if p else f"product#{product_id}"


def reserve_stock(s: Session, *, product_id: int, warehouse: str, qty: int,
                  ref_no: str) -> InventoryReservation:
    """预留 qty 件：reserved += qty，条件 on_hand - reserved >= qty。

    幂等：同一 (ref_no, product_id, warehouse) 已经预留过，直接返回既有记录，
    不再重复占用。并发下由唯一约束兜底（IntegrityError -> 回查后返回）。
    """
    qty = _check_qty(qty)

    existing = s.scalar(select(InventoryReservation).where(
        InventoryReservation.ref_no == ref_no,
        InventoryReservation.product_id == product_id,
        InventoryReservation.warehouse == warehouse))
    if existing is not None:
        if existing.status == "active":
            return existing          # 重复请求，直接复用
        raise ReservationError(
            f"预留 {ref_no} 已处于 {existing.status} 状态，不能重复预留")

    # 关键：条件写进 WHERE，由数据库原子判定
    result = s.execute(
        update(Inventory)
        .where(Inventory.product_id == product_id,
               Inventory.warehouse == warehouse,
               Inventory.on_hand - Inventory.reserved >= qty)
        .values(reserved=Inventory.reserved + qty, updated_at=datetime.now())
    )
    if result.rowcount == 0:
        inv = _inv_row(s, product_id, warehouse)
        available = int(inv.available) if inv else 0
        raise StockInsufficient(sku=_sku_of(s, product_id), warehouse=warehouse,
                                required=qty, available=available)

    res = InventoryReservation(product_id=product_id, warehouse=warehouse, qty=qty,
                               ref_no=ref_no, status="active",
                               created_at=datetime.now(), updated_at=datetime.now())
    s.add(res)
    s.flush()
    return res


def commit_reservation(s: Session, *, product_id: int, warehouse: str, qty: int,
                       ref_no: str, move_time: datetime | None = None) -> dict:
    """履约出库：reserved -= qty 且 on_hand -= qty，并写一条 sale_out 流水。

    只对 active 的预留生效。已 committed 的重复调用直接返回既有结果（幂等）。
    """
    qty = _check_qty(qty)
    res = s.scalar(select(InventoryReservation).where(
        InventoryReservation.ref_no == ref_no,
        InventoryReservation.product_id == product_id,
        InventoryReservation.warehouse == warehouse))
    if res is None:
        raise ReservationError(f"找不到预留记录 {ref_no}，不能直接出库")
    if res.status == "committed":
        return {"ref_no": ref_no, "qty": res.qty, "already_committed": True}
    if res.status != "active":
        raise ReservationError(f"预留 {ref_no} 当前为 {res.status}，不能出库")
    if res.qty != qty:
        raise ReservationError(f"预留数量 {res.qty} 与实际出库 {qty} 不一致")

    result = s.execute(
        update(Inventory)
        .where(Inventory.product_id == product_id,
               Inventory.warehouse == warehouse,
               Inventory.reserved >= qty,
               Inventory.on_hand >= qty)
        .values(on_hand=Inventory.on_hand - qty,
                reserved=Inventory.reserved - qty,
                updated_at=datetime.now())
    )
    if result.rowcount == 0:
        # 可能是「另一个事务刚刚完成了这笔记账」，也可能是真的数据异常。
        # 在 READ COMMITTED 下重新读一次就能分辨，避免把幂等场景报成错误。
        s.expire_all()
        fresh = s.scalar(select(InventoryReservation).where(
            InventoryReservation.ref_no == ref_no,
            InventoryReservation.product_id == product_id,
            InventoryReservation.warehouse == warehouse))
        if fresh is not None and fresh.status == "committed":
            return {"ref_no": ref_no, "qty": fresh.qty, "already_committed": True}
        inv = _inv_row(s, product_id, warehouse)
        raise ReservationError(
            f"出库失败：{ref_no} 需要 {qty} 件，"
            f"当前 reserved={getattr(inv, 'reserved', 0)} on_hand={getattr(inv, 'on_hand', 0)}")

    s.add(InventoryMove(product_id=product_id, warehouse=warehouse, move_type="sale_out",
                        qty=-qty, ref_type="order", ref_no=ref_no,
                        created_at=move_time or datetime.now()))
    res.status = "committed"
    res.updated_at = datetime.now()
    s.flush()
    inv = _inv_row(s, product_id, warehouse)
    return {"ref_no": ref_no, "qty": qty, "on_hand": int(inv.on_hand),
            "reserved": int(inv.reserved), "available": int(inv.available),
            "already_committed": False}


def release_reservation(s: Session, *, ref_no: str, product_id: int,
                        warehouse: str) -> dict:
    """取消订单（货未出库）：reserved -= 预留量，只归还占用，不动 on_hand。"""
    res = s.scalar(select(InventoryReservation).where(
        InventoryReservation.ref_no == ref_no,
        InventoryReservation.product_id == product_id,
        InventoryReservation.warehouse == warehouse))
    if res is None:
        raise ReservationError(f"找不到预留记录 {ref_no}，无法释放")
    if res.status == "released":
        return {"ref_no": ref_no, "qty": res.qty, "already_released": True}
    if res.status == "committed":
        raise ReservationError(
            f"预留 {ref_no} 已出库（committed），不能用 release 释放；"
            f"应用 restock_return 把货退回库存")

    result = s.execute(
        update(Inventory)
        .where(Inventory.product_id == product_id,
               Inventory.warehouse == warehouse,
               Inventory.reserved >= res.qty)
        .values(reserved=Inventory.reserved - res.qty, updated_at=datetime.now())
    )
    if result.rowcount == 0:
        # 并发释放时另一个事务可能已经归还了占用，重新读一次以保持幂等
        s.expire_all()
        fresh = s.scalar(select(InventoryReservation).where(
            InventoryReservation.ref_no == ref_no,
            InventoryReservation.product_id == product_id,
            InventoryReservation.warehouse == warehouse))
        if fresh is not None and fresh.status == "released":
            return {"ref_no": ref_no, "qty": fresh.qty, "already_released": True}
        raise ReservationError(f"释放失败：{ref_no} 的 reserved 不足以扣减 {res.qty}")

    res.status = "released"
    res.updated_at = datetime.now()
    s.flush()
    return {"ref_no": ref_no, "qty": res.qty, "already_released": False}


def restock_return(s: Session, *, product_id: int, warehouse: str, qty: int,
                   ref_no: str, move_time: datetime | None = None) -> dict:
    """退货回库：on_hand += qty，写一条 refund_in 流水。reserved 不变（货已出过库）。"""
    qty = _check_qty(qty)
    result = s.execute(
        update(Inventory)
        .where(Inventory.product_id == product_id, Inventory.warehouse == warehouse)
        .values(on_hand=Inventory.on_hand + qty, updated_at=datetime.now())
    )
    if result.rowcount == 0:
        raise ReservationError(f"回库失败：商品 {product_id} 在 {warehouse} 没有库存行")
    s.add(InventoryMove(product_id=product_id, warehouse=warehouse, move_type="refund_in",
                        qty=qty, ref_type="refund", ref_no=ref_no,
                        created_at=move_time or datetime.now()))
    s.flush()
    inv = _inv_row(s, product_id, warehouse)
    return {"ref_no": ref_no, "qty": qty, "on_hand": int(inv.on_hand),
            "reserved": int(inv.reserved), "available": int(inv.available)}


def available_of(s: Session, product_id: int, warehouse: str | None = None) -> int:
    """查询可售数量。没有库存行视为 0，不抛异常。"""
    stmt = select(Inventory).where(Inventory.product_id == product_id)
    if warehouse:
        stmt = stmt.where(Inventory.warehouse == warehouse)
    inv = s.scalar(stmt)
    return int(inv.available) if inv else 0


# ==================================================================
# 盘点调整原语
# ==================================================================
# 业务动作 → 流水类型。收货入库是真货进来（purchase_in），
# 盘盈/盘亏/报损都是账实核对后的修正（adjust），两者都不能动 reserved。
ADJUST_KINDS: dict[str, str] = {
    "receive": "purchase_in",   # 收货入库（正数）
    "loss": "adjust",           # 盘亏 / 报损（负数）
    "recount": "adjust",        # 盘盈 / 账实修正（正负均可）
}
MOVE_LABELS: dict[str, str] = {
    "purchase_in": "采购入库",
    "sale_out": "销售出库",
    "refund_in": "退货回库",
    "adjust": "盘点调整",
}
KIND_LABELS: dict[str, str] = {
    "receive": "收货入库",
    "loss": "盘亏报损",
    "recount": "账实修正",
}


def _manual_ref(now: datetime) -> str:
    """手工凭证号：MAN-年月日时分秒。同一秒内多次调整由流水 id 区分，不依赖唯一约束。"""
    return f"MAN-{now:%Y%m%d%H%M%S}"


def adjust_stock(s: Session, *, product_id: int, warehouse: str, delta: int,
                 move_type: str = "adjust", reason: str = "", ref_no: str | None = None,
                 kind: str = "recount", actor: str = "",
                 create_if_missing: bool = False,
                 move_time: datetime | None = None) -> dict[str, Any]:
    """盘点调整：on_hand += delta（delta 可正可负），写一条流水 + 一张调整单。

    为什么仍然走「条件 UPDATE + rowcount」：
      负向调整等价于「从可售里拿走 need 件」，条件是 available >= need。
      写成 WHERE 由数据库判定，两个人同时盘亏同一 SKU 时不会把 reserved
      的货吃掉（那会直接撞 reserved <= on_hand 的 CHECK）。

    不变式：on_hand == sum(inventory_moves.qty)。
      delta 同时进 on_hand 和流水 qty，两边同步变动，对账项「库存结存 = 流水求和」恒成立。
    调整单另存原因与前后数量，是因为流水表只回答"账怎么走的"，
    回答不了"谁因为什么改的账"。
    """
    delta = int(delta)
    if delta == 0:
        raise AdjustError("调整数量不能为 0", code="zero_delta")
    if move_type not in ("purchase_in", "adjust"):
        raise AdjustError(f"不支持的调整流水类型 {move_type}，只能是 purchase_in / adjust",
                          code="bad_move_type")
    if move_type == "purchase_in" and delta < 0:
        raise AdjustError("采购入库只能增加库存，数量必须为正", code="bad_direction")
    if kind not in ADJUST_KINDS:
        raise AdjustError(f"未知的调整类型 {kind}，只能是 {sorted(ADJUST_KINDS)}", code="bad_kind")

    now = move_time or datetime.now()

    inv = _inv_row(s, product_id, warehouse)
    if inv is None:
        if delta < 0 or not create_if_missing:
            raise AdjustError(
                f"商品 {product_id} 在 {warehouse} 还没有库存行，无法调整；"
                f"先做一次入库（create_if_missing）或用采购入库建档",
                code="no_inventory_row",
                detail={"product_id": product_id, "warehouse": warehouse},
            )
        on_hand_before = 0
        s.add(Inventory(product_id=product_id, warehouse=warehouse, on_hand=0, reserved=0,
                        inbound=0, reorder_point=20, safety_stock=10, updated_at=now))
        s.flush()
    else:
        on_hand_before = int(inv.on_hand)

    if delta > 0:
        result = s.execute(
            update(Inventory)
            .where(Inventory.product_id == product_id, Inventory.warehouse == warehouse)
            .values(on_hand=Inventory.on_hand + delta, updated_at=now)
        )
    else:
        need = -delta
        # 条件与 CHECK 约束同源：不能把已承诺给订单的货扣掉
        result = s.execute(
            update(Inventory)
            .where(Inventory.product_id == product_id,
                   Inventory.warehouse == warehouse,
                   Inventory.on_hand - Inventory.reserved >= need)
            .values(on_hand=Inventory.on_hand - need, updated_at=now)
        )

    if result.rowcount == 0:
        s.expire_all()
        cur = _inv_row(s, product_id, warehouse)
        on_hand = int(cur.on_hand) if cur else 0
        reserved = int(cur.reserved) if cur else 0
        raise AdjustError(
            f"调整被拒绝：{_sku_of(s, product_id)}（{warehouse}）实物 {on_hand} 件、"
            f"已占用 {reserved} 件，可动用的只有 {on_hand - reserved} 件，本次需扣减 {-delta} 件",
            code="reserved_block",
            detail={"product_id": product_id, "warehouse": warehouse, "on_hand": on_hand,
                    "reserved": reserved, "available": on_hand - reserved, "need": -delta},
        )

    sku = _sku_of(s, product_id)
    move = InventoryMove(product_id=product_id, warehouse=warehouse, move_type=move_type,
                         qty=delta, ref_type="manual", ref_no=ref_no or _manual_ref(now),
                         created_at=now)
    s.add(move)
    s.flush()
    s.add(InventoryAdjustment(product_id=product_id, warehouse=warehouse, kind=kind,
                              delta=delta, move_id=int(move.id),
                              on_hand_before=on_hand_before,
                              on_hand_after=on_hand_before + delta,
                              reason=reason[:200], actor=actor, created_at=now))
    s.flush()
    s.expire_all()
    cur = _inv_row(s, product_id, warehouse)
    return {"product_id": product_id, "sku": sku, "warehouse": warehouse,
            "delta": delta, "move_type": move_type, "kind": kind, "reason": reason,
            "move_id": int(move.id), "on_hand_before": on_hand_before,
            "on_hand": int(cur.on_hand), "reserved": int(cur.reserved),
            "available": int(cur.available)}


# ==================================================================
# 服务层：自己开事务、带权限闸门（API / Tool 调用这一层）
# ==================================================================
def _resolve_warehouse(s: Session, product_id: int, warehouse: str) -> str:
    """仓库留空时自动定位：该商品只有一行库存就用它，多行必须显式指定。"""
    if warehouse:
        return warehouse
    whs = [w for (w,) in s.execute(
        select(Inventory.warehouse).where(Inventory.product_id == product_id)).all()]
    if not whs:
        raise AdjustError(f"商品 {product_id} 还没有任何库存行，请先指定仓库做首次入库",
                          code="no_inventory_row", detail={"product_id": product_id})
    if len(whs) > 1:
        raise AdjustError(f"商品 {product_id} 分布在多个仓库 {sorted(whs)}，请明确指定仓库",
                          code="warehouse_required", detail={"warehouses": sorted(whs)})
    return whs[0]


@require_permission("inventory:read", target="list_inventory")
def list_inventory(keyword: str = "", warehouse: str = "", risk_only: bool = False,
                   limit: int = 100, offset: int = 0) -> dict[str, Any]:
    """库存台账：所有建过档的 SKU，含实物/占用/可售/在途/再订货点。

    和 /api/inventory/alerts 的区别：预警只返回「有问题」的 SKU，
    台账返回全部，并给出 reserved 与 available——判断能不能卖要看 available。
    """
    limit = max(1, min(int(limit), 500))
    with session_scope() as s:
        stmt = (select(Product.id, Product.sku, Product.title, Product.category, Product.market,
                       Product.cost_usd, Product.listing_status,
                       Inventory.warehouse, Inventory.on_hand, Inventory.reserved,
                       Inventory.inbound, Inventory.reorder_point, Inventory.safety_stock,
                       Inventory.updated_at,
                       Supplier.name, Supplier.lead_time_days)
                .join(Inventory, Inventory.product_id == Product.id)
                .outerjoin(Supplier, Supplier.id == Product.supplier_id))
        if warehouse:
            stmt = stmt.where(Inventory.warehouse == warehouse)
        if keyword:
            # 品类也是检索字段：用户问「库存里有没有玩具」时，英文字段 title 里根本
            # 不会有「玩具」两个字，只有 category 是中文。不匹配 category，
            # 这类问题永远返回空，只能靠「没查到」来兜。
            like = f"%{keyword}%"
            stmt = stmt.where((Product.sku.like(like)) | (Product.title.like(like))
                              | (Product.category.like(like)))
        rows = s.execute(stmt.order_by(Inventory.on_hand.asc(), Product.id)).all()
        # 品类枚举独立于 keyword 取：没查到时要用它回答「现有的是哪些品类」，
        # 查到时也要用它说明口径覆盖范围。
        categories = [c for (c,) in s.execute(
            select(Product.category).distinct().order_by(Product.category)).all() if c]

    items = []
    for (pid, sku, title, category, market, cost, status, wh, on_hand, reserved, inbound,
         rop, safety, updated, sup_name, lead) in rows:
        on_hand, reserved, inbound = int(on_hand), int(reserved), int(inbound)
        available = on_hand - reserved
        if on_hand <= 0:
            health = "断货"
        elif available <= 0:
            health = "全部占用"
        elif on_hand <= (safety or 0):
            health = "低于安全库存"
        elif on_hand <= (rop or 0):
            health = "低于再订货点"
        else:
            health = "正常"
        if risk_only and health == "正常":
            continue
        items.append({
            "product_id": pid, "sku": sku, "title": title, "category": category,
            "market": market,
            "warehouse": wh, "on_hand": on_hand, "reserved": reserved, "available": available,
            "inbound": inbound, "reorder_point": int(rop or 0), "safety_stock": int(safety or 0),
            "health": health, "listing_status": status,
            "cost_usd": float(cost or 0),
            "inventory_value_usd": round(float(cost or 0) * on_hand, 2),
            "supplier": sup_name or "", "lead_time_days": int(lead or 0),
            "updated_at": updated.isoformat(sep=" ", timespec="seconds") if updated else "",
        })
    total = len(items)
    return {"items": items[offset:offset + limit], "total": total,
            "warehouses": sorted({i["warehouse"] for i in items}),
            # 品类枚举与 keyword 无关：「库存里有没有玩具」查不到东西时，
            # 用户真正需要的是「那到底有哪些品类」，这一条就是答案的另一半。
            "categories": categories}


@require_permission("inventory:read", target="inventory_moves")
def inventory_moves(product_id: int, warehouse: str = "", limit: int = 60,
                    offset: int = 0) -> dict[str, Any]:
    """库存流水：按时间正序累计结存，再倒序返回（最新的在最上面）。

    结存必须按时间正序累加才有意义，所以这里一次取该 SKU 该仓库的全部流水，
    在内存里做前缀和。单个 SKU 的流水量级在百条以内，代价可忽略；
    真到了需要分页的量级，应该改成窗口函数 SQL，而不是在这里猜。
    """
    limit = max(1, min(int(limit), 500))
    offset = max(0, int(offset))
    with session_scope() as s:
        wh = _resolve_warehouse(s, product_id, warehouse)
        base = (InventoryMove.product_id == product_id, InventoryMove.warehouse == wh)
        moves = s.scalars(select(InventoryMove).where(*base)
                          .order_by(InventoryMove.created_at, InventoryMove.id)).all()
        agg = dict(s.execute(select(InventoryMove.move_type, func.sum(InventoryMove.qty))
                             .where(*base).group_by(InventoryMove.move_type)).all())
        sku = _sku_of(s, product_id)

    # 正序前缀和 → 每笔变动之后的结存
    ledger: list[dict[str, Any]] = []
    running = 0
    for m in moves:
        running += int(m.qty)
        ledger.append({"id": m.id, "move_type": m.move_type,
                       "move_label": MOVE_LABELS.get(m.move_type, m.move_type),
                       "qty": int(m.qty), "balance": running, "ref_type": m.ref_type,
                       "ref_no": m.ref_no,
                       "created_at": m.created_at.isoformat(sep=" ", timespec="seconds")})
    total = len(ledger)
    # 倒序后分页：offset 从最新一笔开始数
    items = list(reversed(ledger))[offset:offset + limit]
    return {"product_id": product_id, "sku": sku, "warehouse": wh, "items": items,
            "total": total, "offset": offset, "limit": limit,
            "summary": {k: int(v or 0) for k, v in agg.items()},
            "end_balance": running}


@require_permission("inventory:write", target="adjust_inventory")
def adjust_inventory(product_id: int, *, kind: str = "loss", qty: int = 0,
                     warehouse: str = "", reason: str = "",
                     actor: str = "") -> dict[str, Any]:
    """盘点调整对外的唯一入口。

    kind: receive（收货入库，必须正数）/ loss（盘亏报损）/ recount（盘盈或账实修正）
    qty : 统一传正数，方向由 kind 决定；recount 允许 qty 为负表示减少。
    """
    if kind not in ADJUST_KINDS:
        raise AdjustError(f"未知的调整类型 {kind}，只能是 {sorted(ADJUST_KINDS)}",
                          code="bad_kind")
    qty = int(qty)
    if kind == "receive":
        delta = abs(qty)
    elif kind == "loss":
        delta = -abs(qty)
    else:
        delta = qty
    if delta == 0:
        raise AdjustError("调整数量不能为 0", code="zero_delta")

    with session_scope() as s:
        wh = _resolve_warehouse(s, product_id, warehouse)
        out = adjust_stock(s, product_id=product_id, warehouse=wh, delta=delta,
                           move_type=ADJUST_KINDS[kind], reason=reason, kind=kind,
                           actor=actor, create_if_missing=(kind == "receive"))
    return out


@require_permission("inventory:read", target="inventory_adjustments")
def inventory_adjustments(product_id: int, warehouse: str = "", limit: int = 20) -> list[dict]:
    """调整单列表：谁在什么时候因为什么把库存改了多少。"""
    limit = max(1, min(int(limit), 200))
    with session_scope() as s:
        stmt = select(InventoryAdjustment).where(
            InventoryAdjustment.product_id == product_id)
        if warehouse:
            stmt = stmt.where(InventoryAdjustment.warehouse == warehouse)
        rows = s.scalars(stmt.order_by(InventoryAdjustment.id.desc()).limit(limit)).all()
        return [{"id": a.id, "warehouse": a.warehouse, "kind": a.kind,
                 "kind_label": KIND_LABELS.get(a.kind, a.kind),
                 "delta": int(a.delta), "move_id": a.move_id,
                 "on_hand_before": int(a.on_hand_before),
                 "on_hand_after": int(a.on_hand_after),
                 "reason": a.reason, "actor": a.actor,
                 "created_at": a.created_at.isoformat(sep=" ", timespec="seconds")}
                for a in rows]

