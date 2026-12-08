"""队列维护：清理残留消息与过期 worker 心跳。

为什么需要：
kombu 的 sqlalchemy（PostgreSQL）传输会把消息行留在 `kombu_message` 表里，
消费后只把 visible 置 false，不主动删除。跑久了表会长，队列统计也会失真。
本脚本做两件事：删掉已消费且超过 N 小时的消息行；删掉很久没心跳的 worker 记录。

用法：
    python scripts/queue_maintenance.py              # 清理 24 小时前的已消费消息
    python scripts/queue_maintenance.py --hours 1
    python scripts/queue_maintenance.py --dry-run
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import text  # noqa: E402

from app.db.session import get_engine  # noqa: E402
from config.settings import get_settings  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=int, default=24, help="清理多少小时前的已消费消息")
    ap.add_argument("--worker-days", type=int, default=7, help="清理多少天前的离线 worker 记录")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    settings = get_settings()
    broker = settings.queue_broker
    print("=" * 62)
    print("队列维护")
    print("=" * 62)
    print(f"broker ({broker['kind']}) : {broker['broker']}")
    print(f"queue          : {settings.queue_name}")

    if broker["kind"] != "postgres":
        print("\n当前 broker 不是 PostgreSQL，无需清理 kombu 消息表。")
    else:
        with get_engine().begin() as conn:
            has_table = conn.execute(text("select to_regclass('kombu_message')")).scalar()
            if not has_table:
                print("\n[kombu_message] 表还不存在，跳过。")
            else:
                stale = conn.execute(
                    text(
                        "select count(*) from kombu_message m "
                        "join kombu_queue q on q.id = m.queue_id "
                        "where q.name = :qn and m.visible = false"
                    ),
                    {"qn": settings.queue_name},
                ).scalar()
                print(f"\n[kombu_message] 已消费残留 : {stale} 行")
                if stale and not args.dry_run:
                    deleted = conn.execute(
                        text(
                            "delete from kombu_message m using kombu_queue q "
                            "where q.id = m.queue_id and q.name = :qn "
                            "and m.visible = false "
                            "and m.timestamp < now() - (:h || ' hours')::interval"
                        ),
                        {"qn": settings.queue_name, "h": args.hours},
                    ).rowcount
                    print(f"[kombu_message] 已清理     : {deleted} 行（{args.hours} 小时前）")
                elif stale:
                    print("[kombu_message] dry-run，未删除")

    with get_engine().begin() as conn:
        has_workers = conn.execute(text("select to_regclass('queue_workers')")).scalar()
        if has_workers:
            # status 只有优雅退出才会变 offline；被 kill 的 worker 只能靠 last_seen 判定
            stale = conn.execute(
                text("select count(*) from queue_workers "
                     "where last_seen < now() - (:d || ' days')::interval"),
                {"d": args.worker_days},
            ).scalar()
            print(f"\n[queue_workers] 过期记录  : {stale} 行（超过 {args.worker_days} 天无心跳）")
            if stale and not args.dry_run:
                deleted = conn.execute(
                    text(
                        "delete from queue_workers "
                        "where last_seen < now() - (:d || ' days')::interval"
                    ),
                    {"d": args.worker_days},
                ).rowcount
                print(f"[queue_workers] 已清理    : {deleted} 行（超过 {args.worker_days} 天）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
