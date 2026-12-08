"""数据源工厂与模式管理。

模式切换只影响「取数走哪个适配器」，不会改动、迁移、清空任何业务数据表，
切换后仍可用原模式读回历史数据（数据库里已经写入的业务事实不受影响）。
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from app.adapters.base import DataSource, DataSourceError, SourceMode, SourceStatus
from app.adapters.live_source import PLATFORMS, LiveDataSource
from app.adapters.mock_source import MockDataSource
from app.adapters.public_source import PublicDataSource
from app.adapters.sandbox_source import SandboxDataSource
from app.db.models import DataSourceConfig
from app.db.session import session_scope
from config.settings import get_settings

_ADAPTERS: dict[str, DataSource] = {}


def _build(mode: SourceMode) -> DataSource:
    if mode == SourceMode.MOCK:
        return MockDataSource()
    if mode == SourceMode.PUBLIC:
        return PublicDataSource()
    if mode == SourceMode.SANDBOX:
        return SandboxDataSource()
    if mode == SourceMode.LIVE:
        return LiveDataSource()
    raise ValueError(f"未知数据模式: {mode}")


def get_adapter(mode: str | SourceMode | None = None) -> DataSource:
    if mode is None:
        mode = get_current_mode()
    m = SourceMode(str(mode).upper())
    if m not in _ADAPTERS:
        _ADAPTERS[m] = _build(m)
    return _ADAPTERS[m]


def get_current_mode() -> SourceMode:
    try:
        with session_scope() as s:
            cfg = s.query(DataSourceConfig).order_by(DataSourceConfig.id.desc()).first()
            if cfg:
                return SourceMode(cfg.current_mode)
    except Exception:
        pass
    return SourceMode(get_settings().default_data_mode)


def set_mode(mode: str | SourceMode, note: str = "") -> dict[str, Any]:
    m = SourceMode(str(mode).upper())
    adapter = get_adapter(m)
    st = adapter.status()
    with session_scope() as s:
        cfg = s.query(DataSourceConfig).order_by(DataSourceConfig.id.desc()).first()
        if cfg is None:
            cfg = DataSourceConfig(current_mode=m.value, note=note)
            s.add(cfg)
        else:
            cfg.current_mode = m.value
            cfg.note = note or f"切换于 {datetime.now():%Y-%m-%d %H:%M:%S}"
            cfg.updated_at = datetime.now()
    return {
        "mode": m.value,
        "available": st.available,
        "configured": st.configured,
        "detail": st.detail,
        "business_data_untouched": True,
    }


def all_status() -> list[dict[str, Any]]:
    out = []
    for m in SourceMode:
        try:
            st = get_adapter(m).status()
        except DataSourceError as exc:  # pragma: no cover
            st = SourceStatus(mode=m, available=False, configured=False, detail=str(exc))
        out.append({"mode": m.value, "available": st.available, "configured": st.configured,
                    "detail": st.detail, "active": m == get_current_mode()})
    return out


def platform_status() -> list[dict[str, Any]]:
    return [p.status() for p in PLATFORMS]


def data_overview() -> dict[str, Any]:
    """数据资产概览，给管理后台「数据源管理」页用。"""
    adapter = get_adapter()
    from app.adapters.mock_source import MockDataSource as _M  # noqa: F401

    counts: dict[str, int] = {}
    try:
        with session_scope() as s:
            from app.db import models as M

            for label, model in [
                ("products", M.Product), ("competitors", M.Competitor), ("reviews", M.Review),
                ("suppliers", M.Supplier), ("customers", M.Customer), ("orders", M.Order),
                ("inventory", M.Inventory), ("shipments", M.Shipment),
                ("ad_campaigns", M.AdCampaign), ("purchase_orders", M.PurchaseOrder),
                ("refunds", M.Refund), ("finance_txns", M.FinanceTxn),
            ]:
                counts[label] = s.query(model).count()
    except Exception:
        pass
    return {
        "current_mode": get_current_mode().value,
        "adapter": adapter.name,
        "counts": counts,
        "modes": all_status(),
        "platforms": platform_status(),
        "today": date.today().isoformat(),
    }
