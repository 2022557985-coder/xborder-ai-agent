"""PUBLIC 公开数据模式。

支持两类公开数据集，全部按「历史公开数据」处理，不冒充实时数据：

1. Amazon Reviews 2023（McAuley Lab）
   https://huggingface.co/datasets/McAuley-Lab/Amazon-Reviews-2023
   - 按品类分文件，JSONL 格式，单文件可达数 GB
   - 本模块只做「流式逐行读取」，永远不整文件加载进内存
   - 支持本地文件（推荐）与 HF 直连流式下载两种方式

2. Olist Brazilian E-Commerce（Kaggle）
   https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce
   - CSV，多表关联（orders / order_items / products / customers）
   - 自动识别字段、清洗、统一转换成本系统标准订单结构
   - 注意：这是巴西电商历史数据，不是 Amazon 数据

两类数据都带 collected_at / is_mock=False / confidence，并在 detail 中标注数据截止时间。
"""

from __future__ import annotations

import csv
import gzip
import io
import json
import os
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Iterator

import httpx
from pydantic import BaseModel, Field

from app.adapters.base import (
    DataSource,
    NotAvailableError,
    NotConfiguredError,
    OrderDTO,
    OrderItemDTO,
    ReviewDTO,
    SourceMode,
    SourceStatus,
)
from app.adapters.mock_source import MockDataSource

PROJECT_ROOT = Path(__file__).resolve().parents[2]
PUBLIC_DIR = Path(os.getenv("XBORDER_PUBLIC_DIR", PROJECT_ROOT / "data" / "public"))
PUBLIC_DIR.mkdir(parents=True, exist_ok=True)

HF_REPO = "McAuley-Lab/Amazon-Reviews-2023"
HF_URL_TEMPLATE = "https://huggingface.co/datasets/{repo}/resolve/main/raw/review_categories/{category}.jsonl"

# Olist 实际汇率长期区间约 1 BRL = 0.17~0.21 USD，这里取固定近似值并明确标注
BRL_TO_USD = 0.19


class _RawStream(io.RawIOBase):
    """把 httpx 的分块字节流包装成可 read() 的文件对象，供 gzip 解压。"""

    def __init__(self, chunks):
        self._chunks = chunks
        self._buf = b""

    def read(self, size: int = -1) -> bytes:  # type: ignore[override]
        while len(self._buf) < size or size < 0:
            try:
                self._buf += next(self._chunks)
            except StopIteration:
                break
            if size < 0:
                size = len(self._buf)
        out, self._buf = self._buf[:size], self._buf[size:]
        return out


class DatasetInfo(BaseModel):
    dataset: str
    category: str = ""
    path: str = ""
    downloaded_at: datetime | None = None
    rows_read: int = 0
    note: str = ""


class ImportReport(BaseModel):
    dataset: str
    source_files: list[str] = Field(default_factory=list)
    column_mapping: dict[str, str] = Field(default_factory=dict)
    rows_in: int = 0
    rows_out: int = 0
    rows_dropped: int = 0
    drop_reasons: dict[str, int] = Field(default_factory=dict)
    currency: str = "BRL"
    fx_to_usd: float = BRL_TO_USD
    note: str = ""


class AmazonReviewsReader:
    """Amazon Reviews 2023 流式读取器（逐行 JSONL，不整文件加载）。"""

    name = "amazon_reviews_2023"

    def __init__(self, data_dir: Path | None = None):
        self.data_dir = Path(data_dir) if data_dir else PUBLIC_DIR
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.last_info = DatasetInfo(dataset=self.name)

    def local_path(self, category: str) -> Path | None:
        for suffix in (".jsonl", ".jsonl.gz"):
            p = self.data_dir / f"{category}{suffix}"
            if p.exists():
                return p
        return None

    def _iter_lines(self, category: str) -> Iterator[str]:
        path = self.local_path(category)
        if path:
            opener = gzip.open if path.suffix == ".gz" else open
            with opener(path, "rt", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    yield line
            return
        # 没有本地文件时，走 HF 直连流式读取（只读取到 limit 为止，不落盘）
        url = HF_URL_TEMPLATE.format(repo=HF_REPO, category=category)
        with httpx.stream("GET", url, follow_redirects=True, timeout=120) as resp:
            if resp.status_code == 404:
                raise NotConfiguredError(
                    f"HuggingFace 上找不到品类 {category} 的评论文件。\n"
                    f"可用品类示例: Electronics / Books / Home_and_Kitchen / Toys_and_Games\n"
                    f"也可先手动下载到 {self.data_dir}，文件名形如 {category}.jsonl"
                )
            resp.raise_for_status()
            if url.endswith(".gz"):
                f = gzip.GzipFile(fileobj=_RawStream(resp.iter_raw()))
                for line in f:
                    yield line.decode("utf-8", "ignore")
            else:
                buf = b""
                for chunk in resp.iter_raw():
                    buf += chunk
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        yield line.decode("utf-8", "ignore")

    def iter_reviews(self, category: str = "Electronics", limit: int | None = None,
                     chunk_size: int = 5000) -> Iterator[ReviewDTO]:
        """逐条产出评论。chunk_size 只影响内部批量处理节奏，不影响内存上限。"""
        n = 0
        batch: list[ReviewDTO] = []
        for line in self._iter_lines(category):
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            asin = rec.get("asin") or rec.get("parent_asin") or ""
            rating = rec.get("rating")
            if not asin or not isinstance(rating, (int, float)):
                continue
            ts = rec.get("timestamp")
            rdate = None
            if isinstance(ts, (int, float)):
                try:
                    rdate = datetime.fromtimestamp(ts / 1000, tz=timezone.utc).date()
                except (OverflowError, ValueError, OSError):
                    rdate = None
            text = (rec.get("text") or "")[:1200]
            title = (rec.get("title") or "")[:200]
            batch.append(ReviewDTO(
                data_id=f"amz_review:{asin}:{n}",
                data_source=self.name,
                data_type="review",
                collected_at=datetime.now(),
                updated_at=datetime.now(),
                confidence=0.85,
                is_mock=False,          # 真实公开数据
                market="US",            # Amazon Reviews 2023 以美国站为主
                id=f"{asin}:{n}",
                asin=asin,
                rating=int(rating),
                title=title,
                body=text,
                verified=bool(rec.get("verified_purchase")),
                helpful_votes=int(rec.get("helpful_vote") or 0),
                review_date=rdate,
                sentiment="positive" if rating >= 4 else ("neutral" if rating == 3 else "negative"),
            ))
            n += 1
            if len(batch) >= chunk_size:
                yield from batch
                batch = []
            if limit and n >= limit:
                break
        if batch:
            yield from batch
        self.last_info = DatasetInfo(
            dataset=self.name, category=category,
            path=str(self.local_path(category) or f"hf://{HF_REPO}"),
            downloaded_at=datetime.now(), rows_read=n,
            note="Amazon Reviews 2023 为历史公开数据，评论时间跨度早于采集时间，不代表当前实时市场",
        )

    def info(self) -> DatasetInfo:
        return self.last_info


class OlistImporter:
    """Olist 巴西电商 CSV 导入器：自动识别字段 + 清洗 + 转标准订单结构。"""

    name = "olist_brazilian_ecommerce"

    ORDER_ALIASES = {
        "order_id": ["order_id", "orderid", "订单号"],
        "customer_id": ["customer_id", "customerid"],
        "status": ["order_status", "status", "订单状态"],
        "purchased_at": ["order_purchase_timestamp", "purchase_date", "order_date"],
        "delivered_at": ["order_delivered_customer_date", "delivered_date"],
        "estimated": ["order_estimated_delivery_date", "estimated_delivery_date"],
    }
    ITEM_ALIASES = {
        "order_id": ["order_id"],
        "product_id": ["product_id"],
        "qty": ["order_item_id", "quantity", "qty"],
        "price": ["price", "unit_price"],
        "freight": ["freight_value", "freight"],
    }

    STATUS_MAP = {
        "delivered": "delivered", "shipped": "in_transit", "invoiced": "processing",
        "processing": "processing", "created": "pending", "approved": "processing",
        "unavailable": "cancelled", "canceled": "cancelled", "cancelled": "cancelled",
    }

    @staticmethod
    def _norm(s: str) -> str:
        return s.strip().lower().replace(" ", "_")

    def _map_header(self, header: list[str], aliases: dict[str, list[str]]) -> dict[str, str]:
        norm = {self._norm(h): h for h in header}
        mapping = {}
        for std, cands in aliases.items():
            for c in cands:
                if c in norm:
                    mapping[std] = norm[c]
                    break
        return mapping

    def _find_file(self, data_dir: Path, keyword: str) -> Path | None:
        cands = [p for p in data_dir.glob("*.csv") if keyword in p.name.lower()]
        return cands[0] if cands else None

    def import_dir(self, data_dir: str | Path, limit: int | None = None) -> tuple[list[OrderDTO], ImportReport]:
        d = Path(data_dir)
        if not d.exists():
            raise NotConfiguredError(f"目录不存在: {d}")
        orders_file = self._find_file(d, "orders")
        items_file = self._find_file(d, "items")
        if not orders_file:
            raise NotConfiguredError(
                f"{d} 下没有找到 Olist 订单 CSV（文件名应包含 orders）。\n"
                "请从 Kaggle 下载 olistbr/brazilian-ecommerce，解压后把 CSV 放到该目录。"
            )

        report = ImportReport(dataset=self.name, source_files=[orders_file.name])
        if items_file:
            report.source_files.append(items_file.name)

        # 1) 订单主表：带列名映射 + 流式读取
        with open(orders_file, "r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            omap = self._map_header(reader.fieldnames or [], self.ORDER_ALIASES)
            if "order_id" not in omap:
                raise NotAvailableError(f"订单表缺少 order_id 列，实际列: {reader.fieldnames}")
            report.column_mapping = {f"order.{k}": v for k, v in omap.items()}
            rows = []
            for row in reader:
                if limit and len(rows) >= limit:
                    break
                rows.append(row)
        report.rows_in = len(rows)

        # 2) 明细表：按 order_id 聚合
        items_by_order: dict[str, list[OrderItemDTO]] = {}
        if items_file:
            with open(items_file, "r", encoding="utf-8-sig", newline="") as f:
                reader = csv.DictReader(f)
                imap = self._map_header(reader.fieldnames or [], self.ITEM_ALIASES)
                report.column_mapping.update({f"item.{k}": v for k, v in imap.items()})
                if "order_id" in imap and "price" in imap:
                    for row in reader:
                        try:
                            oid = row[imap["order_id"]]
                            price = float(row[imap["price"]] or 0)
                        except (KeyError, ValueError):
                            continue
                        items_by_order.setdefault(oid, []).append(OrderItemDTO(
                            sku=f"OLIST-{row.get(imap.get('product_id', ''), '')[:12]}",
                            product_id=None, qty=1,
                            unit_price_usd=round(price * BRL_TO_USD, 2),
                            unit_cost_usd=0.0,
                        ))

        # 3) 清洗 + 转换
        out: list[OrderDTO] = []
        drops: dict[str, int] = {}
        for row in rows:
            def g(key: str) -> str:
                col = omap.get(key)
                return (row.get(col) or "").strip() if col else ""

            oid = g("order_id")
            if not oid:
                drops["缺少 order_id"] = drops.get("缺少 order_id", 0) + 1
                continue
            pdate = _parse_dt(g("purchased_at"))
            if pdate is None:
                drops["下单时间缺失或无法解析"] = drops.get("下单时间缺失或无法解析", 0) + 1
                continue
            items = items_by_order.get(oid, [])
            if not items:
                drops["无订单明细"] = drops.get("无订单明细", 0) + 1
                continue
            total = sum(i.unit_price_usd * i.qty for i in items)
            status_raw = self._norm(g("status")) or "unknown"
            out.append(OrderDTO(
                data_id=f"olist:{oid}",
                data_source=self.name,
                data_type="order",
                collected_at=datetime.now(),
                updated_at=datetime.now(),
                confidence=0.95,
                is_mock=False,
                market="BR",
                order_no=oid,
                customer_id=None,
                status=self.STATUS_MAP.get(status_raw, "unknown"),
                order_date=pdate,
                currency="BRL",
                total_usd=round(total, 2),  # 已按 BRL_TO_USD 折算
                items=items,
            ))
        report.rows_out = len(out)
        report.rows_dropped = sum(drops.values())
        report.drop_reasons = drops
        report.note = (
            "Olist 为巴西电商 2016-2018 历史公开数据，已按 1 BRL≈0.19 USD 折算，"
            "仅用于订单/物流/售后流程测试，不代表 Amazon 业务"
        )
        return out, report


def _parse_dt(raw: str) -> date | None:
    if not raw:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(raw[:19], fmt).date()
        except ValueError:
            continue
    return None


class PublicDataSource(DataSource):
    """PUBLIC 模式：业务主数据仍取本地库，研究数据（评论/公开订单）取公开数据集。

    这样切换模式不会让运营类页面突然失效，也不会把历史公开数据混进真实经营口径。
    """

    mode = SourceMode.PUBLIC
    name = "public_dataset"

    def __init__(self):
        self.core = MockDataSource()
        self.reviews_reader = AmazonReviewsReader()
        self.olist = OlistImporter()
        self.review_category = os.getenv("XBORDER_REVIEW_CATEGORY", "Electronics")
        self._detail = ""

    def status(self) -> SourceStatus:
        local = self.reviews_reader.local_path(self.review_category)
        olist_dir = PUBLIC_DIR / "olist"
        olist_ok = olist_dir.exists() and any(olist_dir.glob("*.csv"))
        parts = [
            f"Amazon Reviews 2023[{self.review_category}]: " + ("已就绪" if local else "未下载，可用流式直连"),
            f"Olist: " + ("已导入目录" if olist_ok else f"未导入（放置到 {olist_dir}）"),
            "业务主数据: 本地模拟库（公开数据集不参与经营口径）",
        ]
        self._detail = " | ".join(parts)
        return SourceStatus(mode=self.mode, available=True, configured=bool(local or olist_ok),
                            detail=self._detail)

    # 业务实体委托本地库
    def get_products(self, market=None, category=None, limit: int = 100, offset: int = 0):
        return self.core.get_products(market, category, limit, offset)

    def get_product_details(self, product_id: int):
        return self.core.get_product_details(product_id)

    def get_competitors(self, category=None, market=None, limit: int = 100):
        return self.core.get_competitors(category, market, limit)

    def get_suppliers(self, category=None, limit: int = 100):
        return self.core.get_suppliers(category, limit)

    def get_inventory(self, market=None, limit: int = 200):
        return self.core.get_inventory(market, limit)

    def get_shipments(self, status=None, limit: int = 200):
        return self.core.get_shipments(status, limit)

    def get_advertising_data(self, start=None, end=None, limit: int = 2000):
        return self.core.get_advertising_data(start, end, limit)

    def get_financial_data(self, start=None, end=None, limit: int = 2000):
        return self.core.get_financial_data(start, end, limit)

    # 研究实体取公开数据集
    def get_reviews(self, product_id=None, limit: int = 100):
        try:
            return list(self.reviews_reader.iter_reviews(self.review_category, limit=limit))
        except (NotConfiguredError, httpx.HTTPError) as exc:
            self._detail = f"公开评论不可用({exc})，已回退本地模拟评论"
            return self.core.get_reviews(product_id, limit)

    def get_orders(self, market=None, status=None, start=None, end=None, limit: int = 200):
        """公开订单：优先 Olist 导入结果，未导入时回退本地库并说明。"""
        olist_dir = PUBLIC_DIR / "olist"
        if olist_dir.exists() and any(olist_dir.glob("*.csv")):
            try:
                orders, _ = self.olist.import_dir(olist_dir, limit=limit)
                if market:
                    orders = [o for o in orders if o.market == market.upper()]
                if status:
                    orders = [o for o in orders if o.status == status]
                return orders[:limit]
            except (NotConfiguredError, NotAvailableError):
                pass
        return self.core.get_orders(market, status, start, end, limit)
