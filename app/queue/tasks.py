"""Celery 任务定义。

每个任务都带 job_no：开工先把 task_jobs 置 running，结束写 success/failed 与结果。
任务体内部只做业务动作，不关心 HTTP。
"""

from __future__ import annotations

import json
import os
import socket
import traceback
from typing import Any

from app.queue.celery_app import celery_app
from app.queue.jobstore import mark_finished, mark_running


def _worker_name() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


def run_job(job_no: str, kind: str, params: dict[str, Any]) -> dict[str, Any]:
    """统一的任务包装：状态流转 + 异常兜底。

    任务失败时把异常写进 task_jobs.error，同时在 result 里带上 traceback 尾部，
    方便在后台页面直接看到失败原因，而不是只显示一个 failed。

    开工前先看作业表：如果已被用户撤销，直接跳过。
    原因是 sqla(PostgreSQL) broker 上的 revoke 只是尽力而为，消息可能仍在队列里，
    真正保证「撤销即不执行」的是这道前置检查。
    """
    from app.queue import jobstore

    existing = jobstore.get_job(job_no, with_result=False)
    if existing and existing["status"] == "failed" and "撤销" in (existing.get("error") or ""):
        return {"ok": False, "job_no": job_no, "kind": kind, "error": "任务已撤销，跳过执行"}

    mark_running(job_no, worker=_worker_name())
    try:
        result = _dispatch(kind, params, job_no)
        ok = result.get("ok", True) if isinstance(result, dict) else True
        mark_finished(job_no, "success" if ok else "failed", result=result,
                      error="" if ok else str(result.get("error", ""))[:2000])
        return {"ok": ok, "job_no": job_no, "kind": kind}
    except Exception as exc:
        tb = traceback.format_exc()[-1500:]
        mark_finished(job_no, "failed", result=None, error=f"{type(exc).__name__}: {exc}")
        return {"ok": False, "job_no": job_no, "kind": kind, "error": str(exc), "traceback": tb}


def _dispatch(kind: str, params: dict[str, Any], job_no: str = "") -> Any:
    if kind == "business_flow":
        from app.services.business_flow import run_full_flow

        return run_full_flow(
            market=params.get("market", "US"),
            category=params.get("category", "无线耳机"),
            quantity=int(params.get("quantity", 100)),
            budget=float(params.get("budget", 6.0)),
        )

    if kind == "stress_suite":
        from app.services.stress import run_all as run_stress

        return {"ok": True, "scenarios": run_stress()}

    if kind == "master_agent":
        from app.agents.master import get_master
        from app.queue import jobstore

        # 每推进一步写一条进度：前端轮询任务状态时能看到「正在取供应商数据」，
        # 而不是盯着一个转圈等两三分钟不知道卡在哪。
        def on_stage(ev: dict) -> None:
            jobstore.add_progress(job_no, ev.get("stage", ""), ev.get("label", ""),
                                  ev.get("agent", ""))

        return get_master().run(
            params.get("query", ""),
            history=params.get("history") or [],
            conversation_id=str(params.get("conversation_id") or ""),
            on_stage=on_stage,
        )

    if kind == "specialist_agent":
        from app.agents.specialists import SPECIALISTS

        name = params.get("agent", "")
        agent = SPECIALISTS.get(name)
        if not agent:
            raise ValueError(f"未知 Agent: {name}")
        return agent.run(params.get("params", {})).to_dict()

    if kind == "reconcile":
        from app.services.reconciler import run_all as run_reconcile

        return run_reconcile().to_dict()

    if kind == "seed_data":
        return _seed(params)

    raise ValueError(f"未知任务类型: {kind}")


def _seed(params: dict[str, Any]) -> dict:
    from app.db.bootstrap import bootstrap_database, reset_database_and_seed
    from app.db.generator import SIM_END, SIM_START
    from app.db.models import Product, Supplier
    from app.db.session import session_scope

    reset = bool(params.get("reset", False))
    seed = int(params.get("seed", 42))
    n_products = int(params.get("products", 500))
    n_orders = int(params.get("orders", 3000))
    seed_kwargs = {"seed": seed, "n_products": n_products, "n_orders": n_orders}

    # 与 API / Docker 启动同一条引导路径，避免 create_all 与 Alembic 两套逻辑打架
    if reset:
        summary = reset_database_and_seed(**seed_kwargs)
    else:
        summary = bootstrap_database(seed=True, seed_kwargs=seed_kwargs)

    if not summary.get("seed", {}).get("seeded"):
        return {"ok": False, "error": summary.get("seed", {}).get("reason", "未灌数")}

    with session_scope() as s:
        counts = {"suppliers": s.query(Supplier).count(), "products": s.query(Product).count()}
    return {
        "ok": True,
        "seed": seed,
        "window": [str(SIM_START), str(SIM_END)],
        "action": summary["action"],
        "revision": summary["revision"],
        "counts": counts,
    }


@celery_app.task(bind=True, name="xborder.business_flow")
def task_business_flow(self, job_no: str, params: dict) -> dict:
    return run_job(job_no, "business_flow", params)


@celery_app.task(bind=True, name="xborder.stress_suite")
def task_stress_suite(self, job_no: str, params: dict) -> dict:
    return run_job(job_no, "stress_suite", params)


@celery_app.task(bind=True, name="xborder.master_agent")
def task_master_agent(self, job_no: str, params: dict) -> dict:
    return run_job(job_no, "master_agent", params)


@celery_app.task(bind=True, name="xborder.specialist_agent")
def task_specialist_agent(self, job_no: str, params: dict) -> dict:
    return run_job(job_no, "specialist_agent", params)


@celery_app.task(bind=True, name="xborder.reconcile")
def task_reconcile(self, job_no: str, params: dict) -> dict:
    return run_job(job_no, "reconcile", params)


@celery_app.task(bind=True, name="xborder.seed_data")
def task_seed_data(self, job_no: str, params: dict) -> dict:
    return run_job(job_no, "seed_data", params)


TASK_MAP = {
    "business_flow": task_business_flow,
    "stress_suite": task_stress_suite,
    "master_agent": task_master_agent,
    "specialist_agent": task_specialist_agent,
    "reconcile": task_reconcile,
    "seed_data": task_seed_data,
}


def dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)
