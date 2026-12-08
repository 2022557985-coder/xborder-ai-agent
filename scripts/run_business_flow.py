"""跑完整的 13 步模拟业务闭环，并复核数据一致性。

python scripts/run_business_flow.py
python scripts/run_business_flow.py --cleanup
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from app.services.business_flow import cleanup_demo, run_full_flow  # noqa: E402


def main() -> int:
    if "--cleanup" in sys.argv:
        print("清理结果:", cleanup_demo())
        return 0

    t0 = time.time()
    out = run_full_flow()
    print("=" * 80)

    # 闭环不再保证成功：库存不足等前置条件不满足时会提前中止，此时没有
    # reconciliation / final_recommendations，必须先分支再读字段。
    if not out.get("ok"):
        print(f"业务流程中止于第 {out.get('failed_step', '?')} 步：{out.get('error') or '未知原因'}")
        print("=" * 80)
        for st in out.get("steps", []):
            flag = "✗" if st.get("status") == "failed" else " "
            print(f"{flag} 第 {st['step']:>2} 步 · {st['name']}  [{st['agent']}]")
            print(f"    {st['summary']}")
        print("=" * 80)
        print(f"耗时 {time.time() - t0:.1f}s")
        return 1

    print(f"完整业务闭环：{out['market']} 站 {out['category']}（SKU {out.get('sku')}）")
    print("=" * 80)
    for st in out["steps"]:
        print(f"\n第 {st['step']:>2} 步 · {st['name']}  [{st['agent']}]")
        print(f"  {st['summary']}")
        for ev in st["evidence"][:2]:
            print(f"    - {ev}")
    print("\n" + "=" * 80)
    rec = out["reconciliation"]
    print(f"闭环后数据对账: {'全部通过' if rec['passed'] else '存在失败'} "
          f"({rec['total'] - len(rec['failed'])}/{rec['total']})")
    if rec["failed"]:
        print("  失败项:", rec["failed"])
    print(f"耗时 {time.time() - t0:.1f}s")
    print("\n最终建议:")
    for r in out["final_recommendations"][:5]:
        print(f"  → {r}")
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    # C0.4：脚本入口显式携带可信系统身份，不关闭任何授权闸门
    from app.security.context import system_context, use_context

    with use_context(system_context(source="script")):
        raise SystemExit(main())
