"""worker 心跳。

为什么需要它：Celery 的 `inspect().ping()` 走 broker 的 pidbox 广播，
在 `sqla`（PostgreSQL）传输下收不到回复，接口会误判「没有 worker」。
所以由 worker 进程自己按固定间隔把心跳写进 `queue_workers` 表，
接口按 `last_seen` 判在线，与 broker 类型无关。
"""

from __future__ import annotations

import os
import socket
import threading
import time
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.db.models import QueueWorker
from app.db.session import session_scope
from config.settings import get_settings

_settings = get_settings()

# 心跳写入节流：celery 每 2 秒发一次 heartbeat_sent，没必要每次都打库
_THROTTLE_SEC = 10.0
_last_write = 0.0
_done_counter = {"n": 0}
_LOCK = threading.Lock()


def worker_identity() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


def _upsert(status: str = "online", _retry: bool = True) -> None:
    """写一行心跳。主线程与心跳线程会并发调用，用锁 + 冲突重试保证幂等。"""
    name = worker_identity()
    host = socket.gethostname()
    pid = os.getpid()
    with _LOCK:
        try:
            with session_scope() as s:
                row = s.execute(select(QueueWorker).where(QueueWorker.name == name)).scalar_one_or_none()
                if row is None:
                    s.add(QueueWorker(name=name, hostname=host, pid=pid, queue=_settings.queue_name,
                                      status=status, last_seen=datetime.now()))
                else:
                    row.status = status
                    row.last_seen = datetime.now()
                    row.queue = _settings.queue_name
                    row.hostname = host
                    row.pid = pid
                    row.tasks_done = _done_counter["n"]
        except IntegrityError:
            # 并发首次插入撞唯一键：下一拍会走 update 分支
            if _retry:
                _upsert(status, _retry=False)
        except Exception as exc:  # 心跳失败不能拖垮 worker，但第一次要留痕迹
            global _first_error
            if _first_error is None:
                _first_error = f"{type(exc).__name__}: {exc}"
                import sys

                print(f"[heartbeat] 写入失败（仅提示一次）: {_first_error}", file=sys.stderr, flush=True)


_first_error: str | None = None


def last_error() -> str | None:
    return _first_error


def connect_signals() -> None:
    """在 celery_app 导入时调用一次，注册信号。"""
    from celery.signals import heartbeat_sent, task_postrun, worker_ready, worker_shutdown

    @worker_ready.connect
    def _on_ready(sender=None, **_):  # noqa: ANN001
        _upsert("online")

    @worker_shutdown.connect
    def _on_shutdown(sender=None, **_):  # noqa: ANN001
        _upsert("offline")

    @heartbeat_sent.connect
    def _on_heartbeat(sender=None, **_):  # noqa: ANN001
        global _last_write
        now = time.time()
        if now - _last_write < _THROTTLE_SEC:
            return
        _last_write = now
        _upsert("online")

    @task_postrun.connect
    def _on_task_done(sender=None, **_):  # noqa: ANN001
        global _last_write
        _done_counter["n"] += 1
        _last_write = 0.0  # 任务结束后立刻刷新一次心跳
        _upsert("online")


def list_workers(online_within_sec: int = 30) -> list[dict]:
    cutoff = datetime.now() - timedelta(seconds=online_within_sec)
    try:
        with session_scope() as s:
            rows = s.execute(select(QueueWorker).order_by(QueueWorker.id.desc()).limit(20)).scalars().all()
            return [
                {
                    "name": r.name,
                    "hostname": r.hostname,
                    "pid": r.pid,
                    "queue": r.queue,
                    "status": r.status,
                    "tasks_done": r.tasks_done,
                    "online": r.status == "online" and r.last_seen >= cutoff,
                    "last_seen": r.last_seen.isoformat(sep=" ", timespec="seconds"),
                    "seconds_since": int((datetime.now() - r.last_seen).total_seconds()),
                }
                for r in rows
            ]
    except Exception:
        return []


_thread_started = False


def start_beat_thread(interval: float = 10.0) -> None:
    """在 worker 进程内起一个守护线程定期写心跳。

    为什么不只依赖 Celery 的 heartbeat/worker_ready 信号：实测在
    `celery_app.worker_main([...])` 这条启动路径下，信号已注册但不会被回调
    （而 `celery -A ... worker` 命令行方式会）。线程方式与启动方式无关，最稳。
    """
    global _thread_started
    if _thread_started:
        return
    _thread_started = True

    def _loop() -> None:
        while True:
            _upsert("online")
            time.sleep(interval)

    threading.Thread(target=_loop, name="xborder-heartbeat", daemon=True).start()
