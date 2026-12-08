"""路由探测：对一批典型提问跑 Master 的 classify 节点，打印意图/分派/抽参。

不执行 Agent，不打数据库，只判断「问题是否被路由到该去的 Agent」。
用法：python scripts/probe_routing.py
"""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from app.agents.master import MasterAgent  # noqa: E402

CASES: list[tuple[str, str]] = [
    # (问题, 期望被打到的 Agent，多个用 + 表示)
    ("现在仓库有什么货品?", "inventory"),
    ("列出所有商品和它们的售价", "inventory|product_selection|profit"),
    ("现在仓库里有多少个 SKU", "inventory"),
    ("哪些商品快断货了", "inventory"),
    ("XB-00121 这个商品一件能赚多少钱", "profit"),
    ("哪个商品净利率最低", "profit|business_analyst"),
    ("帮我找几家宠物用品的供应商", "supplier"),
    ("GUA-厨房46 的准时率和次品率怎么样", "supplier"),
    ("最近的订单发货情况如何", "order|logistics"),
    ("有没有卡住没发货的订单", "order"),
    ("这个月广告花了多少，ACOS 是多少", "marketing"),
    ("最近 30 天的经营情况和盈亏", "finance|business_analyst"),
    ("美国站无线耳机这个品类还有机会吗", "market_research"),
    ("给我推荐 5 个值得做的商品", "product_selection"),
    ("帮我写一个无线耳机的 listing 标题", "listing"),
    ("有个客户要退款怎么办", "customer_service"),
    ("从零开一家新店，走完整流程", "full_flow"),
    ("今天天气怎么样", "任意/应给兜底说明"),
]

AGENTS = [
    "market_research", "product_selection", "supplier", "profit", "listing", "marketing",
    "order", "inventory", "logistics", "customer_service", "finance", "business_analyst",
]


def main() -> int:
    m = MasterAgent()
    print(f"LLM 可用: {m.llm.available}")
    print("=" * 96)
    bad = 0
    for q, expect in CASES:
        st = m.classify({"query": q, "task_no": "PROBE", "results": []})
        intent = st.get("intent")
        agents = st.get("agents", [])
        params = st.get("params", {})
        ok = expect == "任意/应给兜底说明" or any(a in expect for a in agents) or intent in expect
        if not ok:
            bad += 1
        print(f"[{'OK ' if ok else 'MISS'}] {q}")
        print(f"        intent={intent}  agents={agents}  params={params}  期望≈{expect}")
    print("=" * 96)
    print(f"路由不符预期: {bad}/{len(CASES)}")
    print("可用 Agent:", AGENTS)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
