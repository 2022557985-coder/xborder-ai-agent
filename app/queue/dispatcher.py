"""任务提交与队列健康检查。

约定：
- 队列不可用（Redis 连不上 / 没有 worker）时不静默降级成同步执行，而是如实报错，
  避免出现「以为是异步」实际是阻塞调用的假象。
- 想单机同步跑，把 XBORDER_QUEUE_ENABLED=false 显式关掉，状态同样写 task_jobs。
"""

from __future__ import annotations

import time
from typing import Any

from config.settings import get_settings

from app.queue import jobstore

_settings = get_settings()

SUPPORTED_KINDS = {
    "business_flow": "13 步业务闭环",
    "stress_suite": "10 场景压力测试",
    "master_agent": "Master Agent 多 Agent 协同",
    "specialist_agent": "专业 Agent 执行",
    "reconcile": "数据对账（13 项）",
    "seed_data": "模拟数据重建",
}


class QueueUnavailable(RuntimeError):
    """broker 不可达或没有可用 worker。"""


def _redis():
    import redis

    return redis.Redis.from_url(_settings.redis_url, socket_connect_timeout=2, socket_timeout=3, protocol=2)


def submit(kind: str, params: dict[str, Any] | None = None) -> dict:
    """提交任务，立即返回 job_no；调用方用 job_status 轮询。"""
    params = params or {}
    if kind not in SUPPORTED_KINDS:
        raise ValueError(f"不支持的任务类型: {kind}（可用：{', '.join(SUPPORTED_KINDS)}）")

    job = jobstore.create_job(kind, params, queue=_settings.queue_name)

    # 显式关闭队列：单机同步执行，仍然落状态
    if not _settings.queue_enabled:
        from app.queue.tasks import run_job

        run_job(job["job_no"], kind, params)
        return {**jobstore.get_job(job["job_no"], with_result=False), "execution": "inline",
                "note": "XBORDER_QUEUE_ENABLED=false，任务在本进程同步执行"}

    try:
        from app.queue.tasks import TASK_MAP

        async_result = TASK_MAP[kind].apply_async(
            args=[job["job_no"], params], queue=_settings.queue_name
        )
        jobstore.attach_celery_id(job["job_no"], async_result.id)
        job["celery_task_id"] = async_result.id
        job["execution"] = "celery"
        return job
    except Exception as exc:
        jobstore.mark_finished(job["job_no"], "failed", error=f"提交队列失败: {type(exc).__name__}: {exc}")
        raise QueueUnavailable(
            f"任务队列不可用（Redis {_settings.redis_url}）：{type(exc).__name__}: {exc}"
        ) from exc


def job_status(job_no_or_id: str, with_result: bool = True) -> dict | None:
    return jobstore.get_job(job_no_or_id, with_result=with_result)


def list_jobs(limit: int = 50, kind: str = "", status: str = "") -> list[dict]:
    return jobstore.list_recent(limit=limit, kind=kind, status=status)


def retry_job(job_no: str) -> dict:
    """重试失败任务：用原来的 kind + params 重新提交一个新任务。

    只允许重试 failed 的任务：
    - queued / running 的重试会造成同一次业务跑两遍（压力测试、数据重建尤其危险）；
    - success 的重试没有意义，要再跑一次应该新建任务。
    原任务不变（历史就是历史），新任务通过 task_retries 指回原任务。
    """
    job = jobstore.get_job(job_no, with_result=False)
    if not job:
        raise ValueError(f"任务不存在: {job_no}")
    if job["status"] != "failed":
        raise ValueError(f"只有失败的任务可以重试，{job_no} 当前状态为 {job['status']}")

    kind = job["kind"]
    params = job.get("params") or {}
    new = submit(kind, params)
    jobstore.link_retry(new["job_no"], job_no, reason=f"重试 {job_no}")
    new["retry_of"] = job_no
    return new


def cancel_job(job_no: str) -> dict:
    """撤销：队列里的直接 revoke；已完成的不能撤。"""
    job = jobstore.get_job(job_no, with_result=False)
    if not job:
        raise ValueError(f"任务不存在: {job_no}")
    if job["status"] in ("success", "failed"):
        return {"ok": False, "reason": f"任务已结束（{job['status']}），无需撤销"}
    try:
        from app.queue.celery_app import celery_app

        if job.get("celery_task_id"):
            celery_app.control.revoke(job["celery_task_id"], terminate=False)
        jobstore.mark_finished(job_no, "failed", error="用户撤销")
        return {"ok": True, "job_no": job_no, "status": "failed", "reason": "已撤销"}
    except Exception as exc:
        raise QueueUnavailable(f"撤销失败: {type(exc).__name__}: {exc}") from exc


def queue_health() -> dict:
    """如实报告 broker / worker / 积压。"""
    broker = _settings.queue_broker
    info: dict[str, Any] = {
        "enabled": _settings.queue_enabled,
        "broker_kind": broker["kind"],
        "broker": broker["broker"],
        "backend": broker["backend"],
        "broker_note": broker["note"],
        "queue": _settings.queue_name,
        "redis_url": _settings.redis_url,
        "broker_ok": False,
        "workers": [],
        "worker_count": 0,
        "queued_messages": None,
        "jobs": jobstore.counts_by_status(),
    }

    # 1) broker 连通性与积压
    if broker["kind"] == "redis":
        try:
            r = _redis()
            info["broker_ok"] = bool(r.ping())
            try:
                info["queued_messages"] = int(r.llen(_settings.queue_name))
            except Exception:
                info["queued_messages"] = None
            if not info["broker_ok"]:
                info["broker_error"] = "Redis ping 失败"
        except Exception as exc:
            info["broker_error"] = f"{type(exc).__name__}: {exc}"
    else:
        # PostgreSQL broker：直接查 kombu 的队列表（首次使用前表可能不存在）
        try:
            from sqlalchemy import text

            from app.db.session import get_engine

            with get_engine().connect() as conn:
                exists = conn.execute(text("select to_regclass('kombu_message')")).scalar()
                info["broker_ok"] = True
                if exists:
                    # visible=true 才是「还没被 worker 取走」的待处理消息
                    info["queued_messages"] = int(
                        conn.execute(
                            text(
                                "select count(*) from kombu_message m "
                                "join kombu_queue q on q.id = m.queue_id "
                                "where q.name = :qn and m.visible"
                            ),
                            {"qn": _settings.queue_name},
                        ).scalar()
                        or 0
                    )
                    info["broker_messages_total"] = int(
                        conn.execute(text("select count(*) from kombu_message")).scalar() or 0
                    )
                else:
                    info["queued_messages"] = 0
                    info["broker_note"] += "；队列表尚未创建，提交首个任务后自动建表"
        except Exception as exc:
            info["broker_error"] = f"{type(exc).__name__}: {exc}"

    if not info["broker_ok"]:
        info["healthy"] = False
        info["note"] = "broker 不可达，无法入队；请检查配置或用 XBORDER_QUEUE_ENABLED=false 单机同步执行"
        return info

    # 2) worker 存活：优先读心跳表（与 broker 类型无关），Redis 下再叠加 inspect
    from app.queue.heartbeat import list_workers

    hb = list_workers(online_within_sec=30)
    info["worker_heartbeats"] = hb
    info["workers"] = [w["name"] for w in hb if w["online"]]
    info["worker_count"] = len(info["workers"])

    if broker["kind"] == "redis":
        try:
            from app.queue.celery_app import celery_app

            t0 = time.time()
            replies = celery_app.control.inspect(timeout=1.5).ping() or {}
            info["inspect_workers"] = sorted(replies.keys())
            info["ping_ms"] = int((time.time() - t0) * 1000)
            # inspect 成功时以它为准（能看到更细的并发/池信息）
            if replies:
                info["workers"] = sorted(replies.keys())
                info["worker_count"] = len(replies)
        except Exception as exc:
            info["worker_error"] = f"{type(exc).__name__}: {exc}"

    info["healthy"] = bool(info["broker_ok"] and info["worker_count"] > 0)
    if not info["healthy"]:
        info["note"] = (
            "broker 正常但没有存活 worker，任务会一直排队；"
            "请在另一个终端执行 python scripts/run_worker.py"
        )
    else:
        info["note"] = f"{broker['kind']} broker 正常，{info['worker_count']} 个 worker 在线"
    return info
