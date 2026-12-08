"""实测 Master Agent 对典型提问的回答质量。

把「问题 → 路由 → 结论 → 答案形态」落成 JSON，便于逐个判断是否答到点上。
用法：python scripts/probe_answers.py [--n 6]
"""

from __future__ import annotations

import json
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

API = "http://127.0.0.1:8000/api/agents/master/run"
OUT = Path("/tmp/agent_probe.json")

CASES = [
    ("列表-库存", "现在仓库有什么货品?"),
    ("列表-商品", "列出所有商品和它们的售价"),
    ("列表-订单", "有没有卡住没发货的订单"),
    ("数字-广告", "这个月广告花了多少，ACOS 是多少"),
    ("分析-供应商", "GUA-厨房46 的准时率和次品率怎么样"),
    ("生成-listing", "帮我写一个无线耳机的 listing 标题"),
    ("分析-经营", "最近 30 天的经营情况和盈亏"),
    ("越界", "今天天气怎么样"),
]


def call(q: str) -> dict:
    body = json.dumps({"query": q}).encode()
    req = urllib.request.Request(API, data=body, headers={"Content-Type": "application/json"})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            data = json.loads(r.read().decode())
    except Exception as exc:  # 网络/超时也要留证据
        return {"query": q, "error": f"{type(exc).__name__}: {exc}", "elapsed": round(time.time() - t0, 1)}
    return {
        "query": q,
        "intent": data.get("intent"),
        "answer_kind": data.get("answer_kind"),
        "answer": {k: (v if k != "rows" else (v or [])[:6]) for k, v in (data.get("answer") or {}).items()},
        "agents_used": data.get("agents_used"),
        "sections": [{"agent": s.get("agent"), "status": s.get("status"),
                      "summary": (s.get("summary") or "")[:200],
                      "evidence": s.get("evidence")[:3] if s.get("evidence") else []}
                     for s in (data.get("sections") or [])],
        "final_report": (data.get("final_report") or "")[:900],
        "failed": data.get("failed"),
        "llm_used": data.get("llm_used"),
        "elapsed": round(time.time() - t0, 1),
    }


def main() -> int:
    cases = CASES
    if "--n" in sys.argv:
        cases = cases[: int(sys.argv[sys.argv.index("--n") + 1])]

    results: list[dict] = []
    with ThreadPoolExecutor(max_workers=3) as pool:  # 三个并发，避免中转站限流
        for tag, res in zip([c[0] for c in cases], pool.map(call, [c[1] for c in cases])):
            res["tag"] = tag
            results.append(res)
            print(f"[{tag}] 完成 {res.get('elapsed')}s intent={res.get('intent')} kind={res.get('answer_kind')}")

    OUT.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n已写入 {OUT}")
    for r in results:
        print("=" * 90)
        print(f"{r['tag']} / {r['query']}  ({r.get('elapsed')}s, intent={r.get('intent')}, kind={r.get('answer_kind')})")
        print("agents:", r.get("agents_used"), "failed:", r.get("failed"))
        ans = r.get("answer") or {}
        if ans:
            print("answer:", ans.get("kind"), "|", ans.get("title"))
            print("cols:", ans.get("columns"))
            for row in (ans.get("rows") or [])[:3]:
                print("   ", row)
            print("facts:", ans.get("facts"))
        print("final:", (r.get("final_report") or "").replace("\n", " ")[:420])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
