"""10 个压力测试场景。

python scripts/run_stress.py
"""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from app.services import stress  # noqa: E402


def main() -> int:
    results = stress.run_all()
    print("=" * 84)
    print("压力测试报告（10 个场景，全部基于当前真实数据基线）")
    print("=" * 84)
    for r in results:
        print(f"\n【{r['scenario']}】  严重度: {r['severity']}")
        for k, v in (r.get("impact") or {}).items():
            if isinstance(v, float):
                print(f"    {k:<28}: {v:,.2f}")
            else:
                print(f"    {k:<28}: {v}")
        for ev in r.get("evidence", [])[:2]:
            print(f"    依据: {ev}")
        for rec in r.get("recommendations", [])[:2]:
            print(f"    建议: {rec}")
        if r.get("detail"):
            first = r["detail"][0]
            print(f"    明细示例: {first}")
    print("\n" + "=" * 84)
    print(f"共 {len(results)} 个场景，高风险 {sum(1 for r in results if r['severity'] == '高')} 个")
    return 0


if __name__ == "__main__":
    # C0.4：脚本入口显式携带可信系统身份，不关闭任何授权闸门
    from app.security.context import system_context, use_context

    with use_context(system_context(source="script")):
        raise SystemExit(main())
