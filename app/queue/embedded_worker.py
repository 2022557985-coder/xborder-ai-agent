"""随 API 进程常驻的内嵌 Celery worker。

为什么不再要求手动 start_worker.bat
------------------------------------
之前 worker 必须单独开一个终端跑，用户经常只启动 API，结果是：
接口能提交任务（broker 写成功），但没人消费，任务一直挂着，
/queue/health 里 worker_count=0 —— 看起来像系统坏了。

这里在 API 的 lifespan 里把 worker 作为守护线程拉起，API 在 worker 就在。
Windows 上用 solo 池（prefork 依赖 fork 语义，不可用），实测在线程里能正常启动。
不额外起进程、不改 Celery 配置，所以任务执行与手动启动的 worker 完全等价。

生产环境默认不开：正式部署应该用独立的 worker 进程，
避免 API 重启时中断正在执行的长任务。用 XBORDER_EMBEDDED_WORKER=false 关闭。
"""

from __future__ import annotations

import logging
import threading

logger = logging.getLogger(__name__)

_started = False
_lock = threading.Lock()
_thread: threading.Thread | None = None


def _run_worker() -> None:
    try:
        from config.settings import get_settings
        from app.queue import heartbeat
        from app.queue.celery_app import celery_app

        # 心跳线程必须在写库前启动：health 接口只认 queue_workers 表里的在线记录。
        heartbeat.start_beat_thread()
        heartbeat._upsert("online")
        celery_app.worker_main([
            "worker", "--loglevel=warning", "--pool=solo", "--concurrency=1",
            "-Q", get_settings().queue_name,
        ])
    except Exception as exc:  # noqa: BLE001 - worker 起不来不能把 API 带崩
        logger.error("内嵌 worker 启动失败：%s: %s", type(exc).__name__, exc)


def reap_stale_workers(max_age_sec: float = 120.0) -> int:
    """把久未心跳的 worker 标为 offline。

    之前手动开过的 worker 进程退出后不会写 offline，queue_workers 里留下一堆
    last_seen 很旧的 online 行，/queue/health 会据此误报「有 N 个 worker 在跑」。
    health 判定本身按 30 秒窗口，这里再清理一次让表与事实一致。
    """
    from datetime import datetime, timedelta

    from sqlalchemy import update

    from app.db.models import QueueWorker
    from app.db.session import session_scope

    cutoff = datetime.now() - timedelta(seconds=max_age_sec)
    try:
        with session_scope() as s:
            result = s.execute(
                update(QueueWorker)
                .where(QueueWorker.status == "online", QueueWorker.last_seen < cutoff)
                .values(status="offline")
            )
            return int(result.rowcount or 0)
    except Exception as exc:  # noqa: BLE001 - 清理失败不能挡住启动
        logger.warning("清理过期 worker 心跳失败：%s: %s", type(exc).__name__, exc)
        return 0


def start_embedded_worker() -> bool:
    """启动随 API 常驻的 worker。返回是否真的启动了（幂等）。"""
    global _started, _thread
    with _lock:
        if _started:
            return False
        reaped = reap_stale_workers()
        if reaped:
            logger.info("已将 %d 个过期 worker 心跳标记为 offline", reaped)
        _started = True
        _thread = threading.Thread(target=_run_worker, name="xborder-embedded-worker", daemon=True)
        _thread.start()
        logger.info("内嵌 Celery worker 已启动（solo 池，随 API 进程常驻）")
        return True


def embedded_worker_thread() -> threading.Thread | None:
    return _thread
