"""内嵌 worker 的行为约束：默认随 API 起、生产默认关、僵尸心跳可清理。"""

from __future__ import annotations

import os

from config.settings import get_settings


def test_embedded_worker_defaults_on_in_development(monkeypatch):
    monkeypatch.setenv("XBORDER_ENV", "development")
    monkeypatch.delenv("XBORDER_EMBEDDED_WORKER", raising=False)
    get_settings.cache_clear()
    assert get_settings().embedded_worker is True


def test_embedded_worker_defaults_off_in_production(monkeypatch):
    monkeypatch.setenv("XBORDER_ENV", "production")
    monkeypatch.delenv("XBORDER_EMBEDDED_WORKER", raising=False)
    get_settings.cache_clear()
    assert get_settings().embedded_worker is False


def test_embedded_worker_explicit_override(monkeypatch):
    monkeypatch.setenv("XBORDER_EMBEDDED_WORKER", "false")
    get_settings.cache_clear()
    assert get_settings().embedded_worker is False
    monkeypatch.setenv("XBORDER_EMBEDDED_WORKER", "true")
    get_settings.cache_clear()
    assert get_settings().embedded_worker is True


def test_reap_stale_workers_marks_old_heartbeat_offline():
    """僵尸 worker 必须被标 offline，否则 health 会误报有人消费任务。"""
    from datetime import datetime, timedelta

    from app.db.models import QueueWorker
    from app.db.session import session_scope
    from app.queue.embedded_worker import reap_stale_workers

    stale_name = "stale-worker-test"
    with session_scope() as s:
        row = s.query(QueueWorker).filter(QueueWorker.name == stale_name).first()
        if row is None:
            s.add(QueueWorker(name=stale_name, hostname="test", pid=0, queue="xborder",
                              status="online", last_seen=datetime.now() - timedelta(hours=2)))
        else:
            row.status = "online"
            row.last_seen = datetime.now() - timedelta(hours=2)

    reaped = reap_stale_workers(max_age_sec=120)

    with session_scope() as s:
        row = s.query(QueueWorker).filter(QueueWorker.name == stale_name).one()
        assert row.status == "offline"
        s.delete(row)
    assert reaped >= 1


def test_start_embedded_worker_is_idempotent():
    """重复调用不能起两个 worker —— 两个 solo worker 会重复消费同一任务。"""
    import app.queue.embedded_worker as ew

    # 不真的启动 Celery，只验证锁的幂等语义
    ew._started = True
    try:
        assert ew.start_embedded_worker() is False
    finally:
        ew._started = False
