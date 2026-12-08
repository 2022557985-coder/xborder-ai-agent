"""Celery 应用。

broker / backend 由 `Settings.queue_broker` 决定：
- Redis >= 5 时用 Redis（业界默认）
- Redis 版本过旧或不可达时自动改用同一个 PostgreSQL（kombu sqla 传输）

任务执行结果统一写 `task_jobs` 表，因此这里关掉 Celery 的结果存储，避免两份真相。
Windows 下 worker 必须用 solo 池启动（见 scripts/run_worker.py）。
"""

from __future__ import annotations

from celery import Celery

from config.settings import get_settings

_settings = get_settings()
_broker = _settings.queue_broker

celery_app = Celery(
    "xborder",
    broker=_broker["broker"],
    backend=_broker["backend"],
    include=["app.queue.tasks"],
)

from app.queue import heartbeat  # noqa: E402

heartbeat.connect_signals()

celery_app.conf.update(
    task_default_queue=_settings.queue_name,
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="Asia/Shanghai",
    enable_utc=False,
    task_track_started=True,
    worker_prefetch_multiplier=1,
    task_time_limit=_settings.queue_task_timeout,
    task_soft_time_limit=_settings.queue_task_timeout - 60,
    result_expires=24 * 3600,
    broker_connection_retry_on_startup=True,
    worker_send_task_events=False,
    task_send_sent_event=False,
    # Windows 默认 prefork 会因 spawn 语义出问题，统一走 solo
    worker_pool="solo",
    # sqla 传输不支持 broker_transport_options（会被当成 create_engine 参数），
    # 因此早确认：任务失败靠 task_jobs 记录，不依赖可见性超时重投
    task_acks_late=_broker["kind"] != "postgres",
)
