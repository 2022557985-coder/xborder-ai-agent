"""补齐剩余领域的端到端实测：market_research / product_selection / logistics /
finance / customer_service / full_flow，外加两条路由边界用例。

用法：python scripts/probe_remaining.py
"""

from __future__ import annotations

import json
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

API = "http://127.0.0.1:8000/api/agents/master/run"
OUT = Path("/tmp/agent_probe_remaining.json")

CASES = [
    ("市场调研", "美国站无线耳机这个品类还有机会吗"),
    ("智能选品", "帮我推荐几个值得做的选品"),
    ("物流", "哪个承运商的时效最差"),
    ("财务", "这个月的回款情况怎么样"),
    ("客服售后", "这个月退款最多的原因是什么"),
    ("全流程", "我想从零开一家新店，帮我走完整流程"),
    ("边界-多意图", "库存有多少，广告又花了多少"),
    ("边界-单SKU", "XB-00239 这个 SKU 的利润怎么样"),
]


def call(q: str) -> dict:
    body = json.dumps({"query": q}).encode()
    req = urllib.request.Request(API, data=body, headers={"Content-Type": "application/json"})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=900) as r:
            data = json.loads(r.read().decode())
    except Exception as exc:
        return {"query": q, "error": f"{type(exc).__name__}: {exc}", "elapsed": round(time.time() - t0, 1)}
    ans = data.get("answer") or {}
    if ans.get("rows"):
        ans = {**ans, "row_count": len(ans["rows"]), "rows": ans["rows"][:4]}
    return {
        "query": q,
        "intent": data.get("intent"),
        "answer_kind": data.get("answer_kind"),
        "answer": ans,
        "agents_used": data.get("agents_used"),
        "sections": [
            {"agent": s.get("agent"), "status": s.get("status"), "summary": (s.get("summary") or "")[:160]}
            for s in (data.get("sections") or [])
        ],
        "final_report": (data.get("final_report") or "")[:800],
        "failed": data.get("failed"),
        "elapsed": round(time.time() - t0, 1),
    }


def main() -> int:
    results: list[dict] = []
    with ThreadPoolExecutor(max_workers=3) as pool:
        for tag, res in zip([c[0] for c in CASES], pool.map(call, [c[1] for c in CASES])):
            res["tag"] = tag
            results.append(res)
            print(f"[{tag}] {res.get('elapsed')}s intent={res.get('intent')} kind={res.get('answer_kind')}", flush=True)

    OUT.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n已写入 {OUT}")
    for r in results:
        print("=" * 90)
        print(f"{r['tag']} / {r['query']}  ({r.get('elapsed')}s, intent={r.get('intent')}, kind={r.get('answer_kind')})")
        print("agents:", r.get("agents_used"), "failed:", r.get("failed"), "err:", r.get("error"))
        ans = r.get("answer") or {}
        if ans:
            print("answer:", ans.get("kind"), "|", ans.get("title"), "| rows:", ans.get("row_count"))
            print("cols:", ans.get("columns"))
            for row in (ans.get("rows") or [])[:3]:
                print("   ", row)
            print("facts:", ans.get("facts"))
        for s in r.get("sections") or []:
            print(f"  - {s['agent']} [{s['status']}] {s['summary'][:120]}")
        print("final:", (r.get("final_report") or "").replace("\n", " ")[:300])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
