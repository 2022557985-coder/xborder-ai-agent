"""C0.3 阶段 B：Refresh Token 真实 PostgreSQL 并发刷新实验。

输出 data/_c03_backup/refresh_concurrency.json：
- 两个线程同时刷新同一个 token
- 记录成功数 / 重放拒绝数
- 记录数据库中该令牌族的最终状态
- 清理本次创建的测试用户与会话，不碰历史业务数据
"""

from __future__ import annotations

import json
import sys
import threading
import uuid
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import delete, select

from app.auth.password import hash_password
from app.auth.tokens import create_session, rotate_refresh_token
from app.db.models import AuthSession, AuthTokenHistory, AuthUser
from app.db.session import session_scope
from config.settings import get_settings

OUT = PROJECT_ROOT / "data" / "_c03_backup" / "refresh_concurrency.json"


def main() -> int:
    if not get_settings().is_postgres:
        print("跳过：并发安全必须在真实 PostgreSQL 上验证")
        return 2

    email = f"c03-concurrency-{uuid.uuid4().hex}@example.test"
    with session_scope() as s:
        u = AuthUser(email=email, password_hash=hash_password("probe"), role="viewer", tenant_id=1)
        s.add(u)
        s.flush()
        uid = int(u.id)

    session = create_session(uid, device_label="concurrency-probe")
    token = session["refresh_token"]
    family = session["family_id"]
    barrier = threading.Barrier(2)
    outcomes: list[dict] = []

    def worker(idx: int) -> None:
        barrier.wait()
        try:
            result = rotate_refresh_token(token)
            outcomes.append({"thread": idx, "status": "ok", "new_token_prefix": result["refresh_token"][:12]})
        except Exception as exc:  # noqa: BLE001
            outcomes.append({"thread": idx, "status": type(exc).__name__, "detail": str(exc)})

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    with session_scope() as s:
        rows = s.execute(
            select(AuthSession.id, AuthSession.revoked_at, AuthSession.revoke_reason)
            .where(AuthSession.family_id == family)
        ).all()
        final_sessions = [
            {"id": int(r[0]), "revoked": r[1] is not None, "reason": r[2] or ""} for r in rows
        ]
        consumed = s.scalar(
            select(AuthTokenHistory.id).where(AuthTokenHistory.family_id == family)
        )

    # C0.4：清理属于管理操作，必须使用迁移连接
    from app.db.session import get_migration_engine

    with get_migration_engine().begin() as conn:
        conn.execute(delete(AuthTokenHistory).where(AuthTokenHistory.user_id == uid))
        conn.execute(delete(AuthSession).where(AuthSession.user_id == uid))
        conn.execute(delete(AuthUser).where(AuthUser.id == uid))

    winners = [o for o in outcomes if o["status"] == "ok"]
    replays = [o for o in outcomes if "Replay" in o["status"]]
    ok = (
        len(outcomes) == 2
        and len(winners) <= 1
        and len(replays) >= 1
        and final_sessions
        and all(r["revoked"] for r in final_sessions)
        and consumed is not None
    )
    report = {
        "database": get_settings().db_summary(),
        "outcomes": outcomes,
        "final_sessions": final_sessions,
        "history_consumed_recorded": consumed is not None,
        "checks": {
            "at_most_one_winner": len(winners) <= 1,
            "replay_detected": len(replays) >= 1,
            "whole_family_revoked": bool(final_sessions) and all(r["revoked"] for r in final_sessions),
            "history_recorded": consumed is not None,
        },
        "result": "PASS" if ok else "FAIL",
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"写入: {OUT}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
