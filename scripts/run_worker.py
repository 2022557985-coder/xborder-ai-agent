"""启动 Celery worker。

用法：
    python scripts/run_worker.py                 # solo 池，处理 xborder 队列
    python scripts/run_worker.py --loglevel DEBUG

Windows 必须用 solo 池（celery 的 prefork 在 Windows 上依赖 fork 语义，会报错），
本脚本已默认带 --pool=solo。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from config.settings import get_settings  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--loglevel", default="info")
    ap.add_argument("--concurrency", type=int, default=1)
    ap.add_argument("--pool", default="solo")
    args = ap.parse_args()

    settings = get_settings()
    print("=" * 62)
    print("跨境出海 AI Agent · Celery Worker")
    print("=" * 62)
    broker = settings.queue_broker
    print(f"broker ({broker['kind']}) : {broker['broker']}")
    print(f"backend        : {broker['backend']}")
    print(f"说明           : {broker['note']}")
    print(f"queue          : {settings.queue_name}")
    print(f"database       : {settings.db_summary()['url']}")
    print(f"pool           : {args.pool}   concurrency={args.concurrency}")
    print("-" * 62)

    from app.queue.celery_app import celery_app

    argv = [
        "worker",
        f"--loglevel={args.loglevel}",
        f"--pool={args.pool}",
        f"--concurrency={args.concurrency}",
        "-Q", settings.queue_name,
    ]
    # 心跳线程：让 /api/queue/health 能真实看到 worker 存活
    from app.queue import heartbeat

    heartbeat.start_beat_thread()
    heartbeat._upsert("online")
    print("[ok] 心跳线程已启动（每 10s 写 queue_workers）")
    print("-" * 62)

    celery_app.worker_main(argv)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
