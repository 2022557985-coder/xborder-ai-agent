"""Agent 验收：13 个 Agent 单独跑 + Master 多 Agent 协同跑。

python scripts/run_agents.py              # 全量（有 Key 时真的调大模型）
python scripts/run_agents.py --no-llm     # 只跑确定性路径（不调用大模型）
python scripts/run_agents.py --llm-check  # 只验证大模型通道 + 单个 Agent 的成稿质量
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

if "--no-llm" in sys.argv:
    # 显式禁用，覆盖 qwen / deepseek / virtaicloud 任意通道
    os.environ["XBORDER_LLM_DISABLED"] = "1"

from app.agents.llm import get_llm  # noqa: E402
from app.agents.master import get_master, list_agents  # noqa: E402
from app.agents.specialists import SPECIALISTS  # noqa: E402
from app.db.models import Order, Product  # noqa: E402
from app.db.session import session_scope  # noqa: E402

CASES = [
    ("market_research", {"market": "US", "category": "无线耳机"}),
    ("product_selection", {"market": "US", "category": "无线耳机", "top_n": 10}),
    ("supplier", {"quantity": 200}),
    ("profit", {"target_margin": 0.15}),
    ("listing", {}),
    ("marketing", {"limit": 20}),
    ("order", {}),
    ("inventory", {}),
    ("logistics", {}),
    ("customer_service", {"message": "Hi, my order has not arrived yet, it is 10 days late. Where is it?",
                          "language": "en"}),
    ("finance", {}),
    ("business_analyst", {}),
]


def llm_check() -> int:
    """只验证大模型通道：连通性 + 一个真实 Agent 的成稿。"""
    llm = get_llm()
    info = llm.settings.llm_summary()
    print("=" * 80)
    print("大模型通道自检")
    print("=" * 80)
    print(f"provider={info['provider']} channel={info['channel']} model={info['model']}")
    print(f"base_url={info['base_url']}")
    print(f"api_key_set={info['api_key_set']} | {info['note']}")
    if not llm.available:
        print("[FAIL] 没有可用通道，Agent 只会走确定性模板")
        return 1

    t0 = time.time()
    r = llm.chat([{"role": "user", "content": "用一句话说明 ACOS 的含义。"}], max_tokens=120)
    dur = int((time.time() - t0) * 1000)
    if not r.ok:
        print(f"[FAIL] {dur}ms | {r.error}")
        return 1
    print(f"[OK  ] {dur}ms tokens={r.prompt_tokens}+{r.completion_tokens}")
    print(f"回答: {r.content[:300]}")

    with session_scope() as s:
        pid = s.query(Product).filter(Product.listing_status == "live").first().id
    agent = SPECIALISTS["profit"]
    t0 = time.time()
    res = agent.run({"product_id": pid, "target_margin": 0.15})
    dur = int((time.time() - t0) * 1000)
    print(f"\n利润 Agent（product_id={pid}）: status={res.status} llm_used={res.llm_used} {dur}ms")
    print(f"结论: {res.summary[:400]}")
    return 0 if res.llm_used else 1


def main() -> int:
    if "--llm-check" in sys.argv:
        return llm_check()

    llm = get_llm()
    print("=" * 80)
    print(f"大模型状态: {'可用' if llm.available else '不可用（走确定性降级）'} | {llm.settings.llm_summary()}")
    print("=" * 80)
    with session_scope() as s:
        pid = s.query(Product).filter(Product.listing_status == "live").first().id
        order_no = s.query(Order).filter(Order.status == "in_transit").first().order_no
    print(f"演示商品 product_id={pid}，演示订单 {order_no}\n")

    passed = failed = 0
    for name, params in CASES:
        agent = SPECIALISTS[name]
        p = dict(params)
        p.setdefault("product_id", pid)
        if name == "customer_service":
            p["order_no"] = order_no
        t0 = time.time()
        r = agent.run(p)
        dur = int((time.time() - t0) * 1000)
        flag = "OK  " if r.status == "success" else "FAIL"
        if r.status == "success":
            passed += 1
        else:
            failed += 1
        print(f"[{flag}] {agent.display_name:<16} {dur:>5}ms tools={len(r.tool_calls)} llm={r.llm_used} "
              f"| {r.summary[:100] if r.summary else r.error[:100]}")
        for rec in r.recommendations[:2]:
            print(f"         · {rec[:110]}")
        if r.status != "success":
            print(f"         ! {r.error}")

    print("\n" + "=" * 80)
    print("Master Agent 多 Agent 协同")
    print("=" * 80)
    for q in [
        "帮我分析美国站无线耳机市场，并选出 10 个候选商品",
        f"给商品 {pid} 算一下利润，看看定价多少合适",
        "整体经营情况怎么样？给我一份诊断报告",
    ]:
        t0 = time.time()
        out = get_master().run(q)
        print(f"\n问: {q}")
        print(f"意图: {out['intent']} | Agent: {out['agents_used']} | "
              f"耗时 {int((time.time() - t0) * 1000)}ms | 大模型: {out['llm_used']}")
        print(f"结论: {out['final_report'][:400]}")
        for rec in out["recommendations"][:3]:
            print(f"  → {rec[:110]}")
        if out["failed"]:
            print(f"  失败: {out['failed']}")

    print(f"\n单独 Agent 执行: 成功 {passed} / 失败 {failed} / 共 {len(CASES)}")
    print(f"已注册 Agent: {[a['name'] for a in list_agents()]}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    # C0.4：脚本入口显式携带可信系统身份，不关闭任何授权闸门
    from app.security.context import system_context, use_context

    with use_context(system_context(source="script")):
        raise SystemExit(main())
