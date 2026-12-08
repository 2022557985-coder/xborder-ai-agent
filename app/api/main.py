"""FastAPI 接口层。

启动：uvicorn app.api.main:app --port 8000
文档：http://127.0.0.1:8000/docs

所有接口都基于统一数据适配层与业务服务，返回 JSON。
写操作只有两类：模拟发布/下架、演示业务闭环；都不会调用任何生产环境接口。
耗时任务（闭环 / 压测 / Agent 协同）支持两种调用方式：
- 同步接口：直接返回结果（适合本地调试）
- 异步接口 /api/tasks/*：入 Celery 队列，返回 job_no，用 /api/tasks/{job_no} 轮询
"""

from __future__ import annotations

import logging
import threading
from contextlib import asynccontextmanager
from datetime import date
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.adapters import data_overview, get_adapter, get_current_mode, platform_status, set_mode
from app.auth.config import AuthConfigurationError, assert_auth_configuration
from app.security.context import current_context, system_context, use_context
from app.security.guard import AuthorizationError
from app.agents.master import get_master, list_agents
from app.agents.specialists import SPECIALISTS
from app.db.bootstrap import BootstrapError, bootstrap_database
from app.db.identity import (
    DatabaseIdentityError,
    assert_app_database_identity,
    assert_environment_database,
)
from app.db.models import AgentRun, Inventory
from app.db.session import db_health, session_scope
from app.queue import (QueueUnavailable, cancel_job, job_status, list_jobs, queue_health,
                       retry_job, submit)
from app.services import analytics, inventory_service, profit, stress
from app.services.business_flow import run_full_flow
from app.services.order_service import anomaly_scan, find_order, recent_orders
from app.services.product_service import (
    ListingBlocked,
    get_detail,
    listing_checklist,
    publish_history,
    publish_product,
    search_products,
)
from app.services.reconciler import run_all
from app.services.supplier_service import compare_suppliers, list_suppliers, purchase_advice
from config.settings import get_settings

logger = logging.getLogger("xborder.api")
_settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """启动时做一次数据库引导（P0-1）。

    只在这里执行：请求处理路径里绝不建表/迁移。
    失败时不"带病启动"，而是抛出异常让 uvicorn 直接退出——
    空库 + 服务"看似健康"比启动失败更难排查。
    """
    try:
        app.state.environment_db = assert_environment_database()
        summary = bootstrap_database()
        app.state.bootstrap = summary
        # C0.3：迁移完成后校验业务连接身份。postgres/超级用户/表 owner 一律拒绝启动。
        app.state.db_identity = assert_app_database_identity()
        app.state.auth_config = assert_auth_configuration()
    except (BootstrapError, DatabaseIdentityError, AuthConfigurationError) as exc:
        logger.error("数据库启动闸门失败，服务不会启动：%s", exc)
        raise
    # 意图分类器预热：首次推理要加载 400MB 编码器（约 2 秒）。不预热的话这笔开销
    # 会落在第一个真实用户身上，而且首个并发批次会一起卡在加载锁上。
    # 放后台线程，不拖慢启动；加载失败也不影响服务起来，路由会明确报模型未就绪。
    def _warm_up() -> None:
        try:
            from app.agents.intent_clf import get_classifier

            clf = get_classifier()
            if clf.available:
                logger.info("意图分类器已就绪：%s", clf.info.get("test_intent_acc"))
            else:
                logger.warning("意图分类器加载失败：%s", clf.error)
        except Exception as exc:  # noqa: BLE001 - 预热失败不能影响启动
            logger.warning("意图分类器预热异常：%s", exc)

    threading.Thread(target=_warm_up, name="intent-clf-warmup", daemon=True).start()
    # 内嵌 worker：API 起来任务就有人消费，不再依赖手动 start_worker.bat。
    # 生产默认关闭（独立 worker 进程），开发环境默认开启。
    if _settings.queue_enabled and _settings.embedded_worker:
        try:
            from app.queue.embedded_worker import start_embedded_worker

            start_embedded_worker()
        except Exception as exc:  # noqa: BLE001 - worker 起不来不影响 API 本身
            logger.warning("内嵌 worker 启动异常：%s: %s", type(exc).__name__, exc)
    yield


app = FastAPI(title="跨境出海 AI Agent 系统", version="0.2.0",
              description="MOCK / PUBLIC / SANDBOX / LIVE 四模式，13 个 Agent，完整电商闭环，PostgreSQL + Celery 异步队列",
              lifespan=lifespan)

# P0-2 止血：不再 allow_origins=["*"]。
# 白名单来自 XBORDER_CORS_ORIGINS，开发环境默认只有本机前端地址，
# 生产环境必须显式配置，且拒绝 "*"（见 Settings.cors_origins）。
_CORS_ORIGINS = _settings.cors_origins
app.add_middleware(
    CORSMiddleware,
    allow_origins=_CORS_ORIGINS,
    allow_credentials=False,          # 没有 Cookie 鉴权，不开 credentials 减少攻击面
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "X-Request-ID", "X-Requested-With"],
    expose_headers=["X-Request-ID"],
    max_age=600,                      # 预检结果缓存 10 分钟
)


@app.middleware("http")
async def bind_internal_context(request, call_next):
    """C0.4：API 直连 service 的旧路由也必须经过统一授权边界。

    非生产环境显式绑定内部系统身份，保留 MOCK / 本地开发流程；
    生产环境不注入任何身份，service 层授权闸门默认拒绝（fail-closed），
    等待 C1 的认证依赖提供真实调用者上下文。
    """
    if _settings.is_production:
        return await call_next(request)
    ctx = system_context(source="api-dev", request_id=request.headers.get("x-request-id", ""))
    with use_context(ctx):
        return await call_next(request)


@app.exception_handler(AuthorizationError)
async def _authorization_error(_request, exc: AuthorizationError):
    return JSONResponse(status_code=403, content={"detail": str(exc)})


# ---------------------------------------------------------------- 基础
@app.get("/api/health", tags=["系统"])
def health() -> dict[str, Any]:
    from app.agents.llm import get_llm

    llm = get_llm()
    return {
        "status": "ok",
        "env": _settings.environment,
        "data_mode": get_current_mode().value,
        "mode_switch_allowed": _settings.allow_mode_switch,
        "cors_origins": _CORS_ORIGINS,
        "bootstrap": getattr(app.state, "bootstrap", None),
        "environment_db": getattr(app.state, "environment_db", None),
        "db_identity": getattr(app.state, "db_identity", None),
        "auth_config": getattr(app.state, "auth_config", None),
        "llm": llm.settings.llm_summary(),
        "llm_available": llm.available,
        "db": db_health(),
        "queue": _settings.queue_summary(),
        "agents": len(list_agents()),
        "date": date.today().isoformat(),
    }


@app.get("/api/overview", tags=["经营"])
def overview(window: int = 30) -> dict[str, Any]:
    return {
        "kpi": analytics.business_overview(window=window),
        "daily": analytics.daily_sales(days=window),
        "markets": analytics.market_breakdown(),
        "orders": analytics.order_stats(),
    }


# ---------------------------------------------------------------- 商品
@app.get("/api/products", tags=["商品"])
def products(keyword: str = "", category: str = "", market: str = "", status: str = "",
             limit: int = 50, offset: int = 0) -> dict[str, Any]:
    return search_products(keyword, category, market, status, limit, offset)


@app.get("/api/products/{product_id}", tags=["商品"])
def product_detail(product_id: int) -> dict[str, Any]:
    d = get_detail(product_id)
    if not d:
        raise HTTPException(404, "商品不存在")
    return d


class PublishBody(BaseModel):
    status: str = Field("live", description="live / paused / draft")
    confirm_simulated: bool = Field(True, description="必须确认这是模拟上架")
    note: str = Field("", description="发布备注，写入审计")


@app.post("/api/products/{product_id}/publish", tags=["商品"])
def publish(product_id: int, body: PublishBody) -> dict[str, Any]:
    """模拟上架/下架。

    置为 live 时后端会先跑资料检查，有 error 级问题直接 409 并列出阻塞项；
    每次成功变更都会写一条 publish_events（前后状态、检查结果、模式）。
    """
    if not body.confirm_simulated:
        raise HTTPException(400, "必须显式确认模拟上架（confirm_simulated=true）")
    try:
        out = publish_product(product_id, body.status, note=body.note,
                              actor=current_context().user_id or "")
    except ListingBlocked as exc:
        raise HTTPException(409, exc.to_dict()) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if out is None:
        raise HTTPException(404, "商品不存在")
    return out


@app.get("/api/products/{product_id}/publish-history", tags=["商品"])
def product_publish_history(product_id: int, limit: int = 20) -> list[dict]:
    return publish_history(product_id, limit=limit)


@app.get("/api/products/{product_id}/listing-check", tags=["商品"])
def check_listing(product_id: int) -> dict[str, Any]:
    return listing_checklist(product_id)


# ---------------------------------------------------------------- 供应商
@app.get("/api/suppliers", tags=["供应商"])
def suppliers(category: str = "", limit: int = 50) -> list[dict]:
    return list_suppliers(category, limit=limit)


@app.get("/api/suppliers/compare", tags=["供应商"])
def supplier_compare(category: str, quantity: int = 100) -> list[dict]:
    return compare_suppliers(category, quantity)


@app.get("/api/suppliers/advice/{product_id}", tags=["供应商"])
def supplier_advice(product_id: int, quantity: int = 100) -> dict:
    return purchase_advice(product_id, quantity)


# ---------------------------------------------------------------- 利润
@app.get("/api/profit/{product_id}", tags=["利润"])
def profit_calc(product_id: int, ad_rate: float = 0.10, return_rate: float = 0.06,
                target_margin: float = 0.15) -> dict[str, Any]:
    e = profit.product_economics(product_id, ad_rate=ad_rate, return_rate=return_rate)
    if not e:
        raise HTTPException(404, "商品不存在")
    from app.db.models import Product

    with session_scope() as s:
        p = s.get(Product, product_id)
        sug = profit.suggest_price(p, target_margin=target_margin) if p else {}
    return {"economics": e, "price_suggestion": sug}


@app.get("/api/profit", tags=["利润"])
def profit_list(limit: int = 30, market: str = "", sort_by: str = "net_margin") -> list[dict]:
    return profit.list_economics(limit=limit, market=market or None, sort_by=sort_by)


# ---------------------------------------------------------------- 订单/库存/物流
@app.get("/api/orders", tags=["订单"])
def orders(limit: int = 50, status: str = "", market: str = "") -> list[dict]:
    return recent_orders(limit, status, market)


@app.get("/api/orders/{order_no}", tags=["订单"])
def order_detail(order_no: str) -> dict:
    d = find_order(order_no)
    if not d:
        raise HTTPException(404, "订单不存在")
    return d


@app.get("/api/orders-anomalies", tags=["订单"])
def order_anomalies(stale_days: int = 2) -> dict:
    return anomaly_scan(stale_days)


@app.get("/api/inventory/alerts", tags=["库存"])
def inventory_alerts(limit: int = 50) -> list[dict]:
    return analytics.inventory_alerts(limit)


# 注意：静态路径必须声明在 /api/inventory/{product_id} 之前，否则 "alerts"
# 会被当作 product_id 去解析成 int 而返回 422。
@app.get("/api/inventory", tags=["库存"])
def inventory_ledger(keyword: str = "", warehouse: str = "", risk_only: bool = False,
                     limit: int = 100, offset: int = 0) -> dict[str, Any]:
    """库存台账：全部建过档的 SKU，含实物/占用/可售/在途。"""
    return inventory_service.list_inventory(keyword=keyword, warehouse=warehouse,
                                            risk_only=risk_only, limit=limit, offset=offset)


class AdjustBody(BaseModel):
    kind: str = Field("loss", description="receive 收货入库 / loss 盘亏报损 / recount 账实修正")
    qty: int = Field(..., description="数量；receive 与 loss 传正数由 kind 决定方向，recount 可带符号")
    warehouse: str = Field("", description="留空时自动使用该商品唯一的仓库")
    reason: str = Field("", description="调整原因，会随流水一起留存")


@app.get("/api/inventory/{product_id}", tags=["库存"])
def inventory_detail(product_id: int, warehouse: str = "") -> dict[str, Any]:
    """单个 SKU 的库存明细 + 最近流水 + 调整单。"""
    try:
        moves = inventory_service.inventory_moves(product_id, warehouse=warehouse, limit=60)
    except inventory_service.AdjustError as exc:
        # 没有库存行 / 多仓库未指定都属于「查不到这一个 SKU 的确定口径」，
        # 不是服务端故障，按 404 / 400 返回结构化原因，前端好直接展示。
        status = 404 if exc.code == "no_inventory_row" else 400
        raise HTTPException(status, exc.to_dict()) from exc
    wh = moves["warehouse"]
    adjustments = inventory_service.inventory_adjustments(product_id, warehouse=wh, limit=20)
    with session_scope() as s:
        inv = s.scalar(select(Inventory).where(Inventory.product_id == product_id,
                                              Inventory.warehouse == wh))
    return {
        "product_id": product_id, "sku": moves["sku"], "warehouse": wh,
        "on_hand": int(inv.on_hand) if inv else 0,
        "reserved": int(inv.reserved) if inv else 0,
        "available": int(inv.available) if inv else 0,
        "inbound": int(inv.inbound) if inv else 0,
        "reorder_point": int(inv.reorder_point) if inv else 0,
        "safety_stock": int(inv.safety_stock) if inv else 0,
        "moves": moves["items"], "move_total": moves["total"],
        "move_summary": moves["summary"], "end_balance": moves["end_balance"],
        "adjustments": adjustments,
    }


@app.post("/api/inventory/{product_id}/adjust", tags=["库存"])
def inventory_adjust(product_id: int, body: AdjustBody) -> dict[str, Any]:
    """盘点调整：写一条流水 + 一张调整单，并同步 on_hand。

    保证两件事：结存 = 流水求和（对账会校验），已占用的货不会被盘亏吃掉。
    """
    try:
        return inventory_service.adjust_inventory(
            product_id, kind=body.kind, qty=body.qty, warehouse=body.warehouse,
            reason=body.reason, actor=current_context().user_id or "",
        )
    except inventory_service.AdjustError as exc:
        raise HTTPException(409, exc.to_dict()) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc



@app.get("/api/logistics/carriers", tags=["物流"])
def carriers() -> dict[str, Any]:
    ships = get_adapter().get_shipments(limit=500)
    agg: dict[str, dict] = {}
    for s in ships:
        a = agg.setdefault(s.carrier, {"carrier": s.carrier, "shipments": 0, "delayed": 0, "freight": 0.0})
        a["shipments"] += 1
        a["delayed"] += 1 if s.is_delayed else 0
        # P1-15：PG 上 Numeric 读回是 Decimal，SQLite 是 float。这里累加器是 float，
        # 直接 += Decimal 会 TypeError，统一先归一化成 float（金额收敛在最后的 round）。
        a["freight"] += float(s.freight_cost_usd or 0)
    rows = [{**v, "delay_rate_pct": round(v["delayed"] / v["shipments"] * 100, 2),
             "avg_freight_usd": round(v["freight"] / v["shipments"], 2)} for v in agg.values()]
    rows.sort(key=lambda x: -x["shipments"])
    return {"carriers": rows, "stats": analytics.order_stats()}


# ---------------------------------------------------------------- 财务/分析
@app.get("/api/finance/pnl", tags=["财务"])
def pnl(start: str = "", end: str = "") -> dict[str, Any]:
    s = date.fromisoformat(start) if start else None
    e = date.fromisoformat(end) if end else None
    return analytics.pnl(s, e)


@app.get("/api/analytics/products", tags=["分析"])
def product_perf(limit: int = 20, order_by: str = "revenue") -> list[dict]:
    return analytics.product_performance(limit=limit, order_by=order_by)


@app.get("/api/analytics/ads", tags=["分析"])
def ad_perf(limit: int = 20) -> list[dict]:
    return analytics.ad_performance(limit=limit)


@app.get("/api/analytics/suppliers", tags=["分析"])
def supplier_score(limit: int = 10) -> list[dict]:
    return analytics.supplier_scorecard(limit)


@app.get("/api/reconciliation", tags=["系统"])
def reconciliation() -> dict[str, Any]:
    return run_all().to_dict()


# ---------------------------------------------------------------- Agent
class AgentTask(BaseModel):
    params: dict[str, Any] = Field(default_factory=dict)


class MasterTask(BaseModel):
    query: str
    # 会话 id：同一会话内的追问共用一份上下文（「那第二个呢」「换成 UK 站」）
    conversation_id: str = ""
    # 最近几轮问答：给成稿环节提供上文，前端只传裁剪过的 {query, answer}
    history: list[dict[str, Any]] = []


@app.get("/api/agents", tags=["Agent"])
def agents() -> list[dict]:
    return list_agents()


@app.post("/api/agents/master/run", tags=["Agent"])
def run_master(body: MasterTask) -> dict[str, Any]:
    """Master Agent：自然语言任务 → 多 Agent 协同 → 汇总报告（注意：必须注册在 {name} 之前）"""
    return get_master().run(body.query, history=body.history,
                            conversation_id=body.conversation_id)


@app.post("/api/agents/{name}/run", tags=["Agent"])
def run_agent(name: str, body: AgentTask) -> dict[str, Any]:
    agent = SPECIALISTS.get(name)
    if not agent:
        raise HTTPException(404, f"未知 Agent: {name}")
    return agent.run(body.params).to_dict()


@app.get("/api/agents/runs", tags=["Agent"])
def agent_runs(limit: int = 50, agent: str = "") -> list[dict]:
    with session_scope() as s:
        # 过滤必须在 limit 之前：SQLAlchemy 2.x 不允许对已加 LIMIT 的 Query 再 filter
        q = s.query(AgentRun)
        if agent:
            q = q.filter(AgentRun.agent_name == agent)
        q = q.order_by(AgentRun.id.desc()).limit(max(1, min(limit, 500)))
        return [{"run_no": r.run_no, "agent": r.agent_name, "status": r.status,
                 "duration_ms": r.duration_ms, "created_at": r.created_at.isoformat(sep=" "),
                 "error": r.error, "summary": (r.output_json or "")[:300],
                 "tools": (r.input_json or "")[:200]} for r in q.all()]


# ---------------------------------------------------------------- 数据源
class ModeBody(BaseModel):
    mode: str
    note: str = ""


@app.get("/api/data-sources", tags=["数据源"])
def data_sources() -> dict[str, Any]:
    return data_overview()


@app.get("/api/data-sources/platforms", tags=["数据源"])
def platforms() -> list[dict]:
    return platform_status()


@app.post("/api/data-sources/mode", tags=["数据源"])
def switch_mode(body: ModeBody) -> dict[str, Any]:
    # P0-2 止血：该接口没有身份认证，生产环境默认关闭。
    # 这不等于解决 P0-2——真正的修复是加认证与权限（见审计报告 P0-2）。
    if not _settings.allow_mode_switch:
        raise HTTPException(
            403,
            "当前环境禁止切换数据模式：该接口尚未接入身份认证，"
            "生产环境默认关闭。如需临时放开，请设置 XBORDER_ALLOW_MODE_SWITCH=1。",
        )
    try:
        return set_mode(body.mode, body.note)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


# ---------------------------------------------------------------- 闭环 / 压测（同步）
@app.post("/api/business-flow/run", tags=["流程"])
def business_flow(market: str = "US", category: str = "无线耳机") -> dict[str, Any]:
    return run_full_flow(market=market, category=category)


@app.get("/api/stress-test", tags=["流程"])
def stress_test() -> list[dict]:
    return stress.run_all()


# ---------------------------------------------------------------- 异步任务队列
class TaskSubmit(BaseModel):
    kind: str = Field(..., description="business_flow / stress_suite / master_agent / "
                                       "specialist_agent / reconcile / seed_data")
    params: dict[str, Any] = Field(default_factory=dict)


@app.get("/api/queue/health", tags=["任务队列"])
def queue_status() -> dict[str, Any]:
    """broker / worker / 积压如实上报。healthy=false 时不要以为任务在跑。"""
    return queue_health()


@app.post("/api/tasks", tags=["任务队列"], status_code=202)
def submit_task(body: TaskSubmit) -> dict[str, Any]:
    """提交异步任务，立即返回 job_no；用 GET /api/tasks/{job_no} 轮询结果。"""
    try:
        return submit(body.kind, body.params)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except QueueUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc


@app.get("/api/tasks", tags=["任务队列"])
def tasks(limit: int = 50, kind: str = "", status: str = "") -> list[dict]:
    return list_jobs(limit=limit, kind=kind, status=status)


@app.get("/api/tasks/{job_no}", tags=["任务队列"])
def task_detail(job_no: str, with_result: bool = True) -> dict[str, Any]:
    job = job_status(job_no, with_result=with_result)
    if not job:
        raise HTTPException(404, f"任务不存在: {job_no}")
    return job


@app.post("/api/tasks/{job_no}/cancel", tags=["任务队列"])
def task_cancel(job_no: str) -> dict[str, Any]:
    try:
        return cancel_job(job_no)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    except QueueUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc


@app.post("/api/tasks/{job_no}/retry", tags=["任务队列"], status_code=202)
def task_retry(job_no: str) -> dict[str, Any]:
    """重试失败任务：沿用原 kind + params 提交新任务，并记录重试来源。"""
    try:
        return retry_job(job_no)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except QueueUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
