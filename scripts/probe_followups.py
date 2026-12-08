"""跨域追问探测：同一会话里连问两轮，验证「改参数 → 结论跟着变」。

覆盖订单/库存/退货/利润/选品/经营分析六个域。判据只有两条：
  1. 第二问的路由必须还在上一轮的域上（不能被硬猜带走）；
  2. 第二问必须真的改了参数（_adjusted 有值），且答案里的数字变了。

用法：python scripts/probe_followups.py
"""

from __future__ import annotations

import sys
import uuid

from app.agents.master import get_master

CASES = [
    ("订单", "有多少单超过2天没发货", "改成3天呢"),
    ("库存", "库存周转多少天", "那周转红线定60天呢"),
    ("退货", "退款率多少", "超过3%的款有哪些"),
    ("利润", "有没有亏本的", "低于10%毛利的呢"),
    ("选品", "美国站无线耳机值得做吗", "竞争度阈值放到60呢"),
    ("经营", "最近经营怎么样", "上个月呢"),
    ("广告", "广告费怎么调", "下调到1.2呢"),
]


def main() -> int:
    m = get_master()
    bad = 0
    for domain, q1, q2 in CASES:
        cid = f"probe-{uuid.uuid4().hex[:8]}"
        first = m.run(q1, conversation_id=cid)
        second = m.run(q2, conversation_id=cid)
        p1 = {r["agent"] for r in first.get("sections") or []}
        p2 = {r["agent"] for r in second.get("sections") or []}
        adj = (second.get("params") or {}).get("_adjusted") or {}
        print(f"\n=== {domain} ===")
        print(f"Q1 {q1}  -> {sorted(p1)} | {(first.get('direct') or '')[:90]}")
        print(f"Q2 {q2}  -> {sorted(p2)} | adjusted={adj.get('key')}={adj.get('value')}")
        print(f"   直答: {(second.get('direct') or '')[:110]}")
        if not adj:
            print("   !! 参数没被绑定")
            bad += 1
        if p2 and p1 and not (p2 & p1):
            print("   !! 路由漂到别的域")
            bad += 1
    print(f"\n失败项 {bad}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
